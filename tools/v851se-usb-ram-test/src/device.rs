//! Device-side helpers shared by the Rust replacements for the former
//! `device-scripts/` shell and C helpers. Everything here uses `std` or an
//! explicit, narrowly scoped `init_module(2)` syscall; no shell is spawned.

use std::env;
use std::ffi::{CString, c_char, c_long, c_void};
use std::fmt;
use std::fs;
use std::io::{self, Read, Write};
use std::net::TcpListener;
use std::os::unix::fs::symlink;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitCode, Output, Stdio};
use std::thread;
use std::time::{Duration, Instant};

/// Captured V851SE Yunlian USB role-switch control path.
pub const ROLE_PATH: &str = "/sys/class/usb_role/4100000.usb-role-switch/role";
/// Captured V851SE Yunlian main UDC state path.
pub const UDC_STATE_PATH: &str = "/sys/class/udc/musb-hdrc.2.auto/state";
/// Stage-N1 diagnostic gadget UDC control path.
pub const CATPLAY_DIAG_UDC: &str = "/sys/kernel/config/usb_gadget/catplay_diag/UDC";
/// Recovery / RAM test gadget root.
pub const NCM_GADGET_DIR: &str = "/sys/kernel/config/usb_gadget/ncm_gadget";
/// Recovery gadget UDC control path.
pub const NCM_UDC: &str = "/sys/kernel/config/usb_gadget/ncm_gadget/UDC";
/// Recovery gadget NCM function directory.
pub const NCM_FUNCTION_DIR: &str = "/sys/kernel/config/usb_gadget/ncm_gadget/functions/ncm.usb0";
/// Recovery gadget NCM interface-name attribute.
pub const NCM_IFNAME: &str = "/sys/kernel/config/usb_gadget/ncm_gadget/functions/ncm.usb0/ifname";
/// Configuration link for the NCM function.
pub const NCM_LINK: &str = "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/ncm.usb0";
/// Configuration link for an optional stale ACM function.
pub const ACM_LINK: &str = "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/acm.usb0";
/// Stale ACM function directory left by older diagnostic layouts.
pub const ACM_FUNCTION_DIR: &str = "/sys/kernel/config/usb_gadget/ncm_gadget/functions/acm.usb0";

/// Configuration symlinks removed before their backing function directories.
pub const CLEANUP_UNLINKS: [&str; 2] = [NCM_LINK, ACM_LINK];
/// Non-default user-created configfs directories removed deepest-first (root
/// last). Configfs default groups (`configs/c.1/strings`, gadget `strings`,
/// and `functions`) are removed automatically with their parent and reject
/// direct rmdir with EPERM.
pub const CLEANUP_RMDIRS: [&str; 6] = [
    "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/strings/0x409",
    "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1",
    "/sys/kernel/config/usb_gadget/ncm_gadget/strings/0x409",
    NCM_FUNCTION_DIR,
    ACM_FUNCTION_DIR,
    NCM_GADGET_DIR,
];

/// Hidden command-line flag used by the self-spawned reboot guard child.
pub const REBOOT_GUARD_FLAG: &str = "--reboot-guard";
/// Deadline for the self-armed reboot safety net. Normal runs finish well
/// inside this; a hang/crash restores Stage-N1 diagnostic USB via reboot.
pub const REBOOT_GUARD_TIMEOUT_SECS: u64 = 120;

/// Log file writer that flushes each line so diagnostics survive serial
/// disconnects and abrupt target reboots.
pub struct Logger {
    file: fs::File,
}

impl Logger {
    /// Creates or truncates the given log file for line-buffered writes.
    pub fn create(path: &str) -> io::Result<Self> {
        fs::File::create(path).map(|file| Self { file })
    }

    /// Writes one formatted line and flushes immediately.
    pub fn line(&mut self, args: fmt::Arguments<'_>) {
        let _ = writeln!(self.file, "{args}");
        let _ = self.file.flush();
    }
}

/// Reads a text file and trims trailing/leading whitespace, returning a
/// printable diagnostic string on error (never panicking).
pub fn read_trim(path: &str) -> String {
    match fs::read_to_string(path) {
        Ok(text) => text.trim().to_string(),
        Err(err) => format!("<error reading {path}: {err}>"),
    }
}

/// Returns a trimmed file value only if the read succeeds.
pub fn try_read_trim(path: &str) -> Option<String> {
    fs::read_to_string(path).ok().map(|text| text.trim().to_string())
}

/// Writes a value to a sysfs/configfs/procfs-like path and returns the shell
/// style return code expected by the former device scripts (0 success, 1
/// failure).
pub fn write_and_rc(path: &str, value: &str) -> i32 {
    match fs::write(path, value) {
        Ok(()) => 0,
        Err(_) => 1,
    }
}

/// Lists directory entries sorted by name, matching the former
/// `ls <dir> 2>&1 | tr '\n' ' '` diagnostics closely enough for logs.
pub fn list_dir_names(path: &str) -> String {
    match fs::read_dir(path) {
        Ok(entries) => {
            let mut names: Vec<String> = entries
                .filter_map(Result::ok)
                .map(|entry| entry.file_name().to_string_lossy().into_owned())
                .collect();
            names.sort();
            if names.is_empty() {
                String::new()
            } else {
                format!("{} ", names.join(" "))
            }
        }
        Err(err) => format!("{err}"),
    }
}

/// Returns true for a Linux interface name accepted by the recovery gadget
/// (1..=15 ASCII bytes, no whitespace or shell metacharacters).
pub fn validate_interface_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= 15
        && name
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-' | b'.'))
}

/// Trims and validates an NCM `ifname` attribute value.
pub fn parse_ifname(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    validate_interface_name(trimmed).then(|| trimmed.to_string())
}

/// Reads and validates the actual NCM network interface name.
pub fn gadget_ifname() -> Result<String, String> {
    let raw = fs::read_to_string(NCM_IFNAME)
        .map_err(|err| format!("failed to read {NCM_IFNAME}: {err}"))?;
    parse_ifname(&raw).ok_or_else(|| format!("invalid gadget ifname {raw:?}"))
}

/// Runs a BusyBox applet directly without a shell.
pub fn busybox(args: &[&str]) -> io::Result<Output> {
    Command::new("/bin/busybox").args(args).output()
}

/// Converts a child exit status to a shell-like status code.
pub fn output_rc(output: &Output) -> i32 {
    output.status.code().unwrap_or(1)
}

/// Combines stderr and stdout for `$(cmd 2>&1)`-style log fields.
pub fn combined_output(output: &Output) -> String {
    let mut text = String::new();
    let stderr = String::from_utf8_lossy(&output.stderr);
    let stdout = String::from_utf8_lossy(&output.stdout);
    if !stderr.trim().is_empty() {
        text.push_str(stderr.trim());
    }
    if !stdout.trim().is_empty() {
        if !text.is_empty() {
            text.push(' ');
        }
        text.push_str(stdout.trim());
    }
    text
}

/// Runs a BusyBox `ip` subcommand and logs its return code.
pub fn log_ip(log: &mut Logger, label: &str, args: &[&str]) -> i32 {
    let mut full = Vec::with_capacity(args.len() + 1);
    full.push("ip");
    full.extend_from_slice(args);
    let rc = match busybox(&full) {
        Ok(output) => output_rc(&output),
        Err(_) => 1,
    };
    log.line(format_args!("{label}={rc}"));
    rc
}

/// Logs stdout/stderr lines from a command output (ignoring empty lines).
pub fn log_output(log: &mut Logger, output: &Output) {
    for line in String::from_utf8_lossy(&output.stdout).lines() {
        log.line(format_args!("{line}"));
    }
    for line in String::from_utf8_lossy(&output.stderr).lines() {
        log.line(format_args!("{line}"));
    }
}

/// Runs `ip addr show <ifname>` and logs its output lines.
pub fn log_ip_addr_show(log: &mut Logger, ifname: &str) {
    if let Ok(output) = busybox(&["ip", "addr", "show", ifname]) {
        log_output(log, &output);
    }
}

/// Finds an executable in the standard device PATH locations without a shell.
pub fn which(program: &str) -> String {
    use std::os::unix::fs::PermissionsExt;
    let mut dirs: Vec<PathBuf> =
        env::split_paths(&env::var_os("PATH").unwrap_or_default()).collect();
    for dir in ["/usr/sbin", "/usr/bin", "/sbin", "/bin"] {
        dirs.push(PathBuf::from(dir));
    }
    for dir in dirs {
        let candidate = dir.join(program);
        let executable = candidate
            .metadata()
            .map(|meta| meta.is_file() && meta.permissions().mode() & 0o111 != 0)
            .unwrap_or(false);
        if executable {
            return candidate.to_string_lossy().into_owned();
        }
    }
    "missing".to_string()
}

/// Filters `/proc/modules` text to iphone/iap2 lines using the same
/// `grep -E 'iphone|iap2' | tr '\n' ';'` shape as the old script.
pub fn filter_modules_text(text: &str) -> String {
    let mut out = String::new();
    for line in text.lines() {
        if line.contains("iphone") || line.contains("iap2") {
            out.push_str(line);
            out.push(';');
        }
    }
    out
}

/// Reads `/proc/modules` and filters it.
pub fn filtered_modules() -> String {
    match fs::read_to_string("/proc/modules") {
        Ok(text) => filter_modules_text(&text),
        Err(err) => format!("<error reading /proc/modules: {err}>"),
    }
}

/// Filters dmesg lines case-insensitively for the USB/gadget keywords used by
/// the former device scripts and returns at most the last `max_lines`.
pub fn filter_dmesg_lines(text: &str, max_lines: usize) -> Vec<String> {
    const TOKENS: [&str; 9] = [
        "iphone", "iap2", "musb", "udc", "role", "gadget", "error", "warn", "fail",
    ];
    let mut lines: Vec<String> = text
        .lines()
        .filter(|line| {
            let lower = line.to_ascii_lowercase();
            TOKENS.iter().any(|token| lower.contains(token))
        })
        .map(ToString::to_string)
        .collect();
    if lines.len() > max_lines {
        lines.drain(..lines.len() - max_lines);
    }
    lines
}

/// Logs a filtered dmesg block delimited by `begin_label`/`end_label`.
pub fn log_filtered_dmesg(log: &mut Logger, begin_label: &str, end_label: &str) {
    log.line(format_args!("{begin_label}"));
    match busybox(&["dmesg"]) {
        Ok(output) => {
            let text = String::from_utf8_lossy(&output.stdout);
            for line in filter_dmesg_lines(&text, 30) {
                log.line(format_args!("{line}"));
            }
        }
        Err(err) => log.line(format_args!("<dmesg error: {err}>")),
    }
    log.line(format_args!("{end_label}"));
}

/// Logs checksums for `<dir>/*.ko` without a shell glob.
pub fn log_sha256sums(log: &mut Logger, dir: &str) {
    let entries = match fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(err) => {
            log.line(format_args!("<sha256sum read_dir error: {err}>"));
            return;
        }
    };
    let mut files: Vec<PathBuf> = entries
        .filter_map(Result::ok)
        .map(|entry| entry.path())
        .filter(|path| path.extension().and_then(|ext| ext.to_str()) == Some("ko"))
        .collect();
    files.sort();
    for path in files {
        let Some(path_str) = path.to_str() else {
            continue;
        };
        match busybox(&["sha256sum", path_str]) {
            Ok(output) => log_output(log, &output),
            Err(err) => log.line(format_args!("<sha256sum {path_str} error: {err}>")),
        }
    }
}

/// Binds a TCP listener on `bind_addr`, waits up to `timeout` for one host
/// connection, writes `message`, and closes the connection. Replaces the old
/// `echo ... | timeout 25 nc -l ...` pipeline without spawning `nc`/`timeout`.
pub fn tcp_greeting(bind_addr: &str, message: &str, timeout: Duration) -> Result<(), String> {
    let listener = TcpListener::bind(bind_addr)
        .map_err(|err| format!("failed to bind {bind_addr}: {err}"))?;
    listener
        .set_nonblocking(true)
        .map_err(|err| format!("failed to set {bind_addr} nonblocking: {err}"))?;
    let deadline = Instant::now() + timeout;
    loop {
        match listener.accept() {
            Ok((mut stream, _peer)) => {
                stream
                    .write_all(message.as_bytes())
                    .map_err(|err| format!("failed to write greeting on {bind_addr}: {err}"))?;
                let _ = stream.flush();
                return Ok(());
            }
            Err(err) if err.kind() == io::ErrorKind::WouldBlock => {
                if Instant::now() >= deadline {
                    return Err(format!("timed out waiting for connection on {bind_addr}"));
                }
                thread::sleep(Duration::from_millis(25));
            }
            Err(err) => return Err(format!("accept failed on {bind_addr}: {err}")),
        }
    }
}

/// Creates the Rust equivalent of the old mock stale `ncm_gadget` tree
/// (`ncm.usb0` + `acm.usb0` symlinks and directories) used to exercise
/// cleanup.
pub fn create_mock_old_ncm_gadget() -> io::Result<()> {
    let dirs = [
        format!("{NCM_GADGET_DIR}/strings/0x409"),
        format!("{NCM_GADGET_DIR}/configs/c.1/strings/0x409"),
        NCM_FUNCTION_DIR.to_string(),
        ACM_FUNCTION_DIR.to_string(),
    ];
    for dir in &dirs {
        fs::create_dir_all(dir)?;
    }
    symlink(NCM_FUNCTION_DIR, NCM_LINK)?;
    symlink(ACM_FUNCTION_DIR, ACM_LINK)?;
    Ok(())
}

/// Kernel configfs returns ENODEV (19) from unregister_gadget() when writing
/// "\n" to an already-unbound UDC. Only UDC unbind writes tolerate it.
pub fn udc_unbind_error_is_already_unbound(err: &io::Error) -> bool {
    err.raw_os_error() == Some(19)
}

/// Unbinds the NCM gadget UDC, tolerating ENOENT when already absent and
/// ENODEV when the gadget is already unbound, without creating a missing
/// attribute file. Ordinary `write_and_rc` remains strict.
fn unbind_ncm_udc() -> io::Result<()> {
    match fs::OpenOptions::new().write(true).open(NCM_UDC) {
        Ok(mut file) => match file.write_all(b"\n") {
            Ok(()) => Ok(()),
            Err(err) if udc_unbind_error_is_already_unbound(&err) => Ok(()),
            Err(err) => Err(err),
        },
        Err(err) if err.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(err) => Err(err),
    }
}

/// Shell-style 0/1 result for NCM UDC unbind, treating already-unbound ENODEV
/// as success for the test logs.
pub fn unbind_ncm_udc_and_rc() -> i32 {
    if unbind_ncm_udc().is_ok() { 0 } else { 1 }
}

/// Removes the NCM configfs gadget tree with Rust fs calls, mirroring
/// `RecoveryGadget::prepare_cleanup()`: unbind UDC, unlink symlinks first,
/// then remove non-default directories deepest-first. `rm -rf` is not used
/// because configfs rejects unlink of attribute files and BusyBox has no
/// `rmdir` applet. The first real error is returned after best-effort cleanup
/// while ENOENT is tolerated for partial/crash trees.
pub fn cleanup_configfs_tree() -> io::Result<()> {
    let mut first_error = None;
    if let Err(err) = unbind_ncm_udc() {
        if err.kind() != io::ErrorKind::NotFound && first_error.is_none() {
            first_error = Some(err);
        }
    }
    for link in CLEANUP_UNLINKS {
        if let Err(err) = fs::remove_file(link) {
            if err.kind() != io::ErrorKind::NotFound && first_error.is_none() {
                first_error = Some(err);
            }
        }
    }
    for dir in CLEANUP_RMDIRS {
        if let Err(err) = fs::remove_dir(dir) {
            if err.kind() != io::ErrorKind::NotFound && first_error.is_none() {
                first_error = Some(err);
            }
        }
    }
    match first_error {
        Some(err) => Err(err),
        None => Ok(()),
    }
}

/// Creates the `ncm_gadget` tree matching `RecoveryGadget::create_ncm_gadget()`.
pub fn create_ncm_gadget_files() -> io::Result<()> {
    let dirs = [
        NCM_GADGET_DIR.to_string(),
        format!("{NCM_GADGET_DIR}/strings/0x409"),
        format!("{NCM_GADGET_DIR}/configs/c.1/strings/0x409"),
        NCM_FUNCTION_DIR.to_string(),
    ];
    for dir in &dirs {
        fs::create_dir_all(dir)?;
    }
    let attrs = [
        (format!("{NCM_GADGET_DIR}/idVendor"), "0x0525\n"),
        (format!("{NCM_GADGET_DIR}/idProduct"), "0xa4a1\n"),
        (format!("{NCM_GADGET_DIR}/bcdUSB"), "0x0200\n"),
        (format!("{NCM_GADGET_DIR}/bDeviceClass"), "0xEF\n"),
        (format!("{NCM_GADGET_DIR}/bDeviceSubClass"), "0x02\n"),
        (format!("{NCM_GADGET_DIR}/bDeviceProtocol"), "0x01\n"),
        (
            format!("{NCM_GADGET_DIR}/strings/0x409/serialnumber"),
            "1234567890\n",
        ),
        (
            format!("{NCM_GADGET_DIR}/strings/0x409/manufacturer"),
            "Carlinkit Recovery Mode\n",
        ),
        (
            format!("{NCM_GADGET_DIR}/strings/0x409/product"),
            "USB NCM Gadget\n",
        ),
        (
            format!("{NCM_GADGET_DIR}/configs/c.1/strings/0x409/configuration"),
            "CDC NCM\n",
        ),
        (format!("{NCM_GADGET_DIR}/configs/c.1/MaxPower"), "250\n"),
        (
            format!("{NCM_FUNCTION_DIR}/host_addr"),
            "02:00:00:00:00:01\n",
        ),
        (
            format!("{NCM_FUNCTION_DIR}/dev_addr"),
            "02:00:00:00:00:02\n",
        ),
        (format!("{NCM_FUNCTION_DIR}/qmult"), "1\n"),
    ];
    for (path, value) in attrs {
        fs::write(path, value)?;
    }
    match fs::remove_file(NCM_LINK) {
        Ok(()) => {}
        Err(err) if err.kind() == io::ErrorKind::NotFound => {}
        Err(err) => return Err(err),
    }
    symlink(NCM_FUNCTION_DIR, NCM_LINK)?;
    Ok(())
}

/// Logs `ip addr flush`, `ip link set up`, and `ip addr add` for the recovery
/// interface, preserving the old `B*_IP_*_RC` fields.
pub fn configure_recovery_interface(
    log: &mut Logger,
    ifname: &str,
    prefix: &str,
) {
    let _ = log_ip(log, &format!("{prefix}_IP_FLUSH_RC"), &["addr", "flush", "dev", ifname]);
    log_ip(log, &format!("{prefix}_IP_UP_RC"), &["link", "set", ifname, "up"]);
    log_ip(
        log,
        &format!("{prefix}_IP_ADDR_RC"),
        &["addr", "add", "192.168.51.2/24", "dev", ifname],
    );
}

trait DiagRestoreOps {
    fn write_udc(&mut self, path: &str, value: &str) -> i32;
    fn run_ip(&mut self, log: &mut Logger, label: &str, args: &[&str]) -> i32;
    fn ip_output(&mut self, args: &[&str]) -> Result<String, String>;
    fn sleep(&mut self, duration: Duration);
}

struct SystemDiagRestoreOps;

impl DiagRestoreOps for SystemDiagRestoreOps {
    fn write_udc(&mut self, path: &str, value: &str) -> i32 {
        write_and_rc(path, value)
    }

    fn run_ip(&mut self, log: &mut Logger, label: &str, args: &[&str]) -> i32 {
        log_ip(log, label, args)
    }

    fn ip_output(&mut self, args: &[&str]) -> Result<String, String> {
        let mut full = Vec::with_capacity(args.len() + 1);
        full.push("ip");
        full.extend_from_slice(args);
        let output = busybox(&full).map_err(|err| format!("failed to run ip: {err}"))?;
        if output.status.success() {
            Ok(String::from_utf8_lossy(&output.stdout).into_owned())
        } else {
            Err(format!("ip {:?} exited {}", args, output.status))
        }
    }

    fn sleep(&mut self, duration: Duration) {
        thread::sleep(duration);
    }
}

fn ip_addr_has_diag_address(output: &str) -> bool {
    output
        .split_whitespace()
        .any(|token| token == "10.42.0.2/24")
}

fn ip_link_is_up(output: &str) -> bool {
    output.lines().any(|line| {
        let Some(start) = line.find('<') else {
            return false;
        };
        let Some(end) = line[start + 1..].find('>') else {
            return false;
        };
        line[start + 1..start + 1 + end]
            .split(',')
            .any(|flag| flag.trim() == "UP")
    })
}

fn restore_catplay_diag_with<O: DiagRestoreOps>(
    log: &mut Logger,
    restore_label: &str,
    ops: &mut O,
) -> Result<(), String> {
    let udc_rc = ops.write_udc(CATPLAY_DIAG_UDC, "musb-hdrc.2.auto\n");
    log.line(format_args!("{restore_label}={udc_rc}"));
    ops.sleep(Duration::from_secs(1));
    let flush_rc = ops.run_ip(log, "RESTORE_USB0_FLUSH_RC", &["addr", "flush", "dev", "usb0"]);
    let addr_rc = ops.run_ip(
        log,
        "RESTORE_USB0_ADDR_RC",
        &["addr", "add", "10.42.0.2/24", "dev", "usb0"],
    );
    let up_rc = ops.run_ip(log, "RESTORE_USB0_UP_RC", &["link", "set", "usb0", "up"]);

    let failure = if udc_rc != 0 {
        Some(format!("catplay_diag UDC restore failed (rc={udc_rc})"))
    } else if flush_rc != 0 {
        Some(format!("usb0 address flush failed (rc={flush_rc})"))
    } else if addr_rc != 0 {
        Some(format!("usb0 address restore failed (rc={addr_rc})"))
    } else if up_rc != 0 {
        Some(format!("usb0 link up failed (rc={up_rc})"))
    } else {
        None
    };
    if let Some(err) = failure {
        log.line(format_args!("RESTORE_USB0_VERIFY_RC=1"));
        log.line(format_args!("RESTORE_USB0_ERR={err}"));
        return Err(err);
    }

    let addr_show = match ops.ip_output(&["addr", "show", "dev", "usb0"]) {
        Ok(output) => output,
        Err(err) => {
            log.line(format_args!("RESTORE_USB0_VERIFY_RC=1"));
            log.line(format_args!("RESTORE_USB0_ERR={err}"));
            return Err(err);
        }
    };
    if !ip_addr_has_diag_address(&addr_show) {
        let err = "usb0 address readback missing 10.42.0.2/24".to_string();
        log.line(format_args!("RESTORE_USB0_VERIFY_RC=1"));
        log.line(format_args!("RESTORE_USB0_ERR={err}"));
        return Err(err);
    }
    let link_show = match ops.ip_output(&["link", "show", "dev", "usb0"]) {
        Ok(output) => output,
        Err(err) => {
            log.line(format_args!("RESTORE_USB0_VERIFY_RC=1"));
            log.line(format_args!("RESTORE_USB0_ERR={err}"));
            return Err(err);
        }
    };
    if !ip_link_is_up(&link_show) {
        let err = "usb0 link readback is not UP".to_string();
        log.line(format_args!("RESTORE_USB0_VERIFY_RC=1"));
        log.line(format_args!("RESTORE_USB0_ERR={err}"));
        return Err(err);
    }
    log.line(format_args!("RESTORE_USB0_VERIFY_RC=0"));
    Ok(())
}

/// Restores Stage-N1 `catplay_diag` plus the diagnostic `usb0` address.
/// Succeeds only when the UDC rebind, all `usb0` `ip` commands, and the
/// address/UP readback are verified.
pub fn restore_catplay_diag(log: &mut Logger, restore_label: &str) -> Result<(), String> {
    restore_catplay_diag_with(log, restore_label, &mut SystemDiagRestoreOps)
}

fn restore_then_disarm<R, D>(
    log: &mut Logger,
    log_prefix: &str,
    restore_label: &str,
    restore: R,
    disarm: D,
) -> Result<(), String>
where
    R: FnOnce(&mut Logger, &str) -> Result<(), String>,
    D: FnOnce(&mut Logger, &str) -> Result<(), String>,
{
    match restore(log, restore_label) {
        Ok(()) => disarm(log, log_prefix),
        Err(err) => {
            log.line(format_args!("{log_prefix}_REBOOT_GUARD_STAYS_ARMED=1"));
            Err(format!("failed to restore catplay_diag: {err}"))
        }
    }
}

/// Restores diagnostic USB, then disarms the reboot guard only when every
/// restore check passed. A failed restore drops the guard handle without
/// disarming, leaving the timed reboot safety net armed.
pub fn restore_catplay_diag_and_disarm(
    log: &mut Logger,
    restore_label: &str,
    guard: RebootGuard,
    log_prefix: &str,
) -> Result<(), String> {
    restore_then_disarm(
        log,
        log_prefix,
        restore_label,
        restore_catplay_diag,
        |log, prefix| guard.disarm(log, prefix),
    )
}

/// A self-armed reboot safety net running in a detached child process.
/// Dropping this handle does not kill the child or remove its marker: if the
/// test binary crashes, hangs, or returns early, the child stays armed and
/// reboots after its deadline. Only [`RebootGuard::disarm`] after verified
/// restoration cancels it.
pub struct RebootGuard {
    marker_path: String,
    child: Child,
}

impl RebootGuard {
    /// Kills the guard child, reaps it, removes its marker, and logs the
    /// legacy cancellation fields. Call only after catplay_diag was restored.
    pub fn disarm(mut self, log: &mut Logger, log_prefix: &str) -> Result<(), String> {
        let kill_ok = match self.child.kill() {
            Ok(()) => true,
            Err(_) => matches!(self.child.try_wait(), Ok(Some(_))),
        };
        let wait_result = self.child.wait();
        log.line(format_args!(
            "{log_prefix}_REBOOT_KILL_RC={}",
            if kill_ok { 0 } else { 1 }
        ));
        if !kill_ok {
            return Err("failed to stop reboot guard child".to_string());
        }
        wait_result.map_err(|err| format!("failed to reap reboot guard child: {err}"))?;
        match fs::remove_file(&self.marker_path) {
            Ok(()) => {
                log.line(format_args!("{log_prefix}_REBOOT_CANCELLED=1"));
                Ok(())
            }
            Err(err) if err.kind() == io::ErrorKind::NotFound => {
                log.line(format_args!("{log_prefix}_REBOOT_MARKER_MISSING=1"));
                Ok(())
            }
            Err(err) => Err(format!(
                "failed to remove reboot guard marker {}: {err}",
                self.marker_path
            )),
        }
    }
}

// Writes a Linux reboot command and detaches the guard session. Kept narrow
// and unsafe-only at the libc wrapper boundary; this is exercised only by the
// detached guard child.
#[allow(unsafe_code)]
unsafe extern "C" {
    fn reboot(howto: i32) -> i32;
    fn sync();
    fn setsid() -> i32;
    fn getsid(pid: i32) -> i32;
    fn getpid() -> i32;
    fn signal(signum: i32, handler: usize) -> usize;
}

const LINUX_REBOOT_CMD_RESTART: i32 = 0x0123_4567;
const SIGHUP: i32 = 1;
const SIGPIPE: i32 = 13;
const SIG_IGN: usize = 1;
const SIG_ERR: usize = usize::MAX;

/// Puts the guard in its own session with no controlling tty and ignores
/// terminal hangup/closed-pipe signals so the deadline still fires after
/// `/dev/ttyACM0` disappears or the parent/session leader exits.
#[allow(unsafe_code)]
fn detach_reboot_guard_session() -> Result<(), String> {
    // SAFETY: `getsid(0)`, `getpid()`, `setsid()` and `signal()` are
    // async-signal-safe libc calls with scalar arguments. Signal disposition
    // applies to this guard process only.
    unsafe {
        let sid = getsid(0);
        if sid < 0 {
            return Err(format!(
                "failed to query guard session: {}",
                io::Error::last_os_error()
            ));
        }
        if sid != getpid() && setsid() < 0 {
            return Err(format!(
                "failed to detach reboot guard session: {}",
                io::Error::last_os_error()
            ));
        }
        for (signum, name) in [(SIGHUP, "SIGHUP"), (SIGPIPE, "SIGPIPE")] {
            if signal(signum, SIG_IGN) == SIG_ERR {
                return Err(format!(
                    "failed to ignore {name} in reboot guard: {}",
                    io::Error::last_os_error()
                ));
            }
        }
    }
    Ok(())
}

#[allow(unsafe_code)]
fn reboot_now() -> Result<(), String> {
    // SAFETY: `reboot(2)` takes an integer command and has no pointer
    // arguments; `sync(2)` takes none. Both are standard libc wrappers.
    unsafe {
        sync();
        if reboot(LINUX_REBOOT_CMD_RESTART) == 0 {
            Ok(())
        } else {
            Err(format!(
                "reboot syscall failed: {}",
                io::Error::last_os_error()
            ))
        }
    }
}

/// Child-side guard loop, parameterized for host tests so no test can issue a
/// real reboot. Writes its PID to the marker with create_new, signals readiness,
/// waits for the timeout, then invokes `reboot` and removes the marker on
/// failure. On real success the kernel restarts and `/tmp` state disappears.
fn run_reboot_guard_with(
    marker_path: &str,
    timeout: Duration,
    ready: &mut dyn Write,
    sleep: impl FnOnce(Duration),
    reboot: impl FnOnce() -> Result<(), String>,
) -> Result<(), String> {
    let pid = std::process::id();
    let mut marker = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(marker_path)
        .map_err(|err| format!("failed to create reboot guard marker {marker_path}: {err}"))?;
    let marker_write = writeln!(marker, "{pid}").and_then(|()| marker.flush());
    drop(marker);
    if let Err(err) = marker_write {
        let _ = fs::remove_file(marker_path);
        return Err(format!(
            "failed to write reboot guard marker {marker_path}: {err}"
        ));
    }
    if let Err(err) = ready
        .write_all(b"ARMED\n")
        .and_then(|()| ready.flush())
    {
        let _ = fs::remove_file(marker_path);
        return Err(format!("failed to signal reboot guard armed: {err}"));
    }
    sleep(timeout);
    let result = match reboot() {
        Ok(()) => Err("reboot syscall returned without restarting".to_string()),
        Err(err) => Err(err),
    };
    let _ = fs::remove_file(marker_path);
    result
}

fn run_reboot_guard_args_with(
    args: &[String],
    ready: &mut dyn Write,
    reboot: impl FnOnce() -> Result<(), String>,
) -> Result<(), String> {
    if args.len() != 2 {
        return Err("usage: --reboot-guard <marker-path> <timeout-seconds>".to_string());
    }
    let timeout_secs = args[1]
        .parse::<u64>()
        .map_err(|err| format!("invalid reboot guard timeout {:?}: {err}", args[1]))?;
    if timeout_secs == 0 {
        return Err("reboot guard timeout must be positive".to_string());
    }
    detach_reboot_guard_session()?;
    run_reboot_guard_with(
        &args[0],
        Duration::from_secs(timeout_secs),
        ready,
        thread::sleep,
        reboot,
    )
}

fn run_reboot_guard_args(args: &[String]) -> Result<(), String> {
    let mut stdout = io::stdout();
    run_reboot_guard_args_with(args, &mut stdout, reboot_now)
}

/// Recognizes the hidden guard child mode before any normal test logic or log
/// truncation runs. Returns `Some` only when invoked as `--reboot-guard`.
pub fn reboot_guard_cli(args: &[String]) -> Option<ExitCode> {
    if args.first().map(String::as_str) != Some(REBOOT_GUARD_FLAG) {
        return None;
    }
    Some(match run_reboot_guard_args(&args[1..]) {
        Ok(()) => ExitCode::from(1),
        Err(err) => {
            let _ = writeln!(io::stderr(), "reboot guard: {err}");
            ExitCode::from(1)
        }
    })
}

fn remove_marker_if_owned_by(marker_path: &str, owner_pid: u32) -> bool {
    let expected = owner_pid.to_string();
    if try_read_trim(marker_path).as_deref() != Some(expected.as_str()) {
        return false;
    }
    fs::remove_file(marker_path).is_ok()
}

fn cleanup_failed_guard(child: &mut Child, marker_path: &str) {
    let child_pid = child.id();
    let _ = child.kill();
    let _ = child.wait();
    let _ = remove_marker_if_owned_by(marker_path, child_pid);
}

#[allow(unsafe_code)]
fn detach_guard_spawn(command: &mut Command) {
    // SAFETY: `setsid()` is async-signal-safe and uses no captured state.
    unsafe {
        command.pre_exec(|| {
            if setsid() < 0 {
                Err(io::Error::last_os_error())
            } else {
                Ok(())
            }
        });
    }
}

/// Spawns the detached reboot guard and waits for its readiness handshake.
/// Refuses to proceed if the marker already exists, spawning fails, or the
/// child does not prove it wrote the matching PID marker. Callers must arm
/// this before unbinding catplay_diag/dropping `/dev/ttyACM0`.
pub fn arm_reboot_guard(marker_path: &str, timeout_secs: u64) -> Result<RebootGuard, String> {
    if timeout_secs == 0 {
        return Err("reboot guard timeout must be positive".to_string());
    }
    if Path::new(marker_path).exists() {
        return Err(format!(
            "refusing to overwrite existing reboot guard marker {marker_path}"
        ));
    }
    let exe = env::current_exe()
        .map_err(|err| format!("failed to locate current binary for reboot guard: {err}"))?;
    let mut command = Command::new(&exe);
    command
        .arg(REBOOT_GUARD_FLAG)
        .arg(marker_path)
        .arg(timeout_secs.to_string())
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    detach_guard_spawn(&mut command);
    let mut child = command
        .spawn()
        .map_err(|err| format!("failed to spawn reboot guard: {err}"))?;
    let mut ready = [0u8; 6];
    let handshake = match child.stdout.as_mut() {
        Some(stdout) => stdout.read_exact(&mut ready),
        None => Err(io::Error::other("missing reboot guard stdout pipe")),
    };
    if let Err(err) = handshake {
        cleanup_failed_guard(&mut child, marker_path);
        return Err(format!("reboot guard did not arm: {err}"));
    }
    let expected = child.id().to_string();
    if ready != *b"ARMED\n" || try_read_trim(marker_path).as_deref() != Some(expected.as_str()) {
        cleanup_failed_guard(&mut child, marker_path);
        return Err("reboot guard handshake or PID marker mismatch".to_string());
    }
    Ok(RebootGuard {
        marker_path: marker_path.to_string(),
        child,
    })
}

/// Unbinds Stage-N1 `catplay_diag` (dropping `/dev/ttyACM0`). The `&RebootGuard`
/// token makes calling this without a verified self-armed reboot guard a
/// compile-time error.
pub fn unbind_catplay_diag(guard: &RebootGuard, log: &mut Logger, label: &str) -> i32 {
    let _ = guard;
    let rc = write_and_rc(CATPLAY_DIAG_UDC, "\n");
    log.line(format_args!("{label}={rc}"));
    rc
}

#[cfg(target_arch = "x86_64")]
const SYS_INIT_MODULE: c_long = 175;
#[cfg(target_arch = "aarch64")]
const SYS_INIT_MODULE: c_long = 105;
#[cfg(target_arch = "arm")]
const SYS_INIT_MODULE: c_long = 128;

#[allow(unsafe_code)]
unsafe extern "C" {
    fn syscall(number: c_long, ...) -> c_long;
}

/// Loads a kernel module with parameters via `init_module(2)`.
///
/// Stage-N1's BusyBox `insmod` ignores extra parameter arguments, so the C
/// `insmod_params` helper was used during the RAM-only test. This Rust port
/// keeps the same syscall boundary without requiring a shell or C toolchain.
#[allow(unsafe_code)]
pub fn init_module(module_path: &Path, params: &str) -> Result<(), String> {
    let image = fs::read(module_path)
        .map_err(|err| format!("open/read({}): {err}", module_path.display()))?;
    if image.is_empty() {
        return Err(format!("module {} is empty", module_path.display()));
    }
    let params_c = CString::new(params).map_err(|err| format!("invalid params: {err}"))?;
    // SAFETY: `image` and `params_c` stay alive and valid for the duration of
    // the syscall; the kernel copies the module image and parameter string.
    let rc = unsafe {
        syscall(
            SYS_INIT_MODULE,
            image.as_ptr() as *const c_void,
            image.len() as c_long,
            params_c.as_ptr() as *const c_char,
        )
    };
    if rc == 0 {
        Ok(())
    } else {
        Err(format!(
            "init_module({}, {:?}): {}",
            module_path.display(),
            params,
            io::Error::last_os_error()
        ))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn udc_unbind_enodev_is_tolerated_only_by_classifier() {
        let enodev = io::Error::from_raw_os_error(19);
        assert!(udc_unbind_error_is_already_unbound(&enodev));
        for code in [2, 1, 5, 13, 16, 22, 28] {
            assert!(!udc_unbind_error_is_already_unbound(&io::Error::from_raw_os_error(code)), "errno={code}");
        }
        assert!(!udc_unbind_error_is_already_unbound(&io::Error::other("not os errno")));
    }

    #[test]
    fn cleanup_order_is_deepest_first_and_root_last() {
        assert_eq!(CLEANUP_RMDIRS.last().copied(), Some(NCM_GADGET_DIR));
        for (index, dir) in CLEANUP_RMDIRS.iter().enumerate() {
            let Some((parent, _)) = dir.rsplit_once('/') else {
                continue;
            };
            if let Some(parent_index) = CLEANUP_RMDIRS.iter().position(|candidate| *candidate == parent)
            {
                assert!(
                    index < parent_index,
                    "child {dir} must be removed before parent {parent}"
                );
            }
        }
        assert!(CLEANUP_UNLINKS.contains(&NCM_LINK));
        assert!(CLEANUP_UNLINKS.contains(&ACM_LINK));
    }

    #[test]
    fn cleanup_does_not_attempt_rmdir_on_configfs_default_groups() {
        let default_groups = [
            "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/strings",
            "/sys/kernel/config/usb_gadget/ncm_gadget/strings",
            "/sys/kernel/config/usb_gadget/ncm_gadget/functions",
        ];
        for dir in CLEANUP_RMDIRS {
            assert!(
                !default_groups.contains(&dir),
                "must not rmdir configfs default group {dir}"
            );
        }
        assert!(CLEANUP_RMDIRS.contains(&"/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/strings/0x409"));
        assert!(CLEANUP_RMDIRS.contains(&"/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1"));
        assert!(CLEANUP_RMDIRS.contains(&"/sys/kernel/config/usb_gadget/ncm_gadget/strings/0x409"));
        assert!(CLEANUP_RMDIRS.contains(&NCM_FUNCTION_DIR));
        assert!(CLEANUP_RMDIRS.contains(&ACM_FUNCTION_DIR));
    }

    #[test]
    fn reboot_guard_writes_marker_signals_ready_then_reboots() {
        let marker = format!("/tmp/v851se-guard-ready-{}.pid", std::process::id());
        let _ = fs::remove_file(&marker);
        let mut ready = Vec::new();
        let observed = std::cell::RefCell::new(None);
        let result = run_reboot_guard_with(
            &marker,
            Duration::from_millis(1),
            &mut ready,
            |_| {},
            || {
                *observed.borrow_mut() = try_read_trim(&marker);
                Err("fake reboot".to_string())
            },
        );
        assert_eq!(result, Err("fake reboot".to_string()));
        assert_eq!(ready.as_slice(), b"ARMED\n");
        let expected_pid = std::process::id().to_string();
        assert_eq!(observed.borrow().as_deref(), Some(expected_pid.as_str()));
        assert!(!Path::new(&marker).exists());
    }

    #[test]
    fn reboot_guard_refuses_existing_marker_and_preserves_it() {
        let marker = format!("/tmp/v851se-guard-existing-{}.pid", std::process::id());
        let _ = fs::write(&marker, "99999\n");
        let mut ready = Vec::new();
        let result = run_reboot_guard_with(
            &marker,
            Duration::from_secs(1),
            &mut ready,
            |_| {},
            || Err("must not reboot".to_string()),
        );
        assert!(result.is_err());
        assert!(ready.is_empty(), "must not signal armed on marker collision");
        assert!(fs::read_to_string(&marker).ok().as_deref() == Some("99999\n"));

        let refused = arm_reboot_guard(&marker, 1);
        assert!(refused.is_err());
        assert!(fs::read_to_string(&marker).ok().as_deref() == Some("99999\n"));
        let _ = fs::remove_file(&marker);
    }

    #[test]
    fn reboot_guard_failure_before_ready_removes_its_marker() {
        struct FailingWriter;
        impl Write for FailingWriter {
            fn write(&mut self, _buf: &[u8]) -> io::Result<usize> {
                Err(io::Error::new(io::ErrorKind::BrokenPipe, "closed"))
            }
            fn flush(&mut self) -> io::Result<()> {
                Ok(())
            }
        }
        let marker = format!("/tmp/v851se-guard-fail-{}.pid", std::process::id());
        let _ = fs::remove_file(&marker);
        let mut writer = FailingWriter;
        let result = run_reboot_guard_with(
            &marker,
            Duration::from_secs(1),
            &mut writer,
            |_| {},
            || Err("must not reboot".to_string()),
        );
        assert!(result.is_err());
        assert!(!Path::new(&marker).exists());
        let _ = fs::remove_file(&marker);
    }

    #[test]
    fn device_binaries_arm_reboot_guard_before_catplay_diag_unbind() {
        let sources = [
            ("test-recovery-gadget", include_str!("bin/test_recovery_gadget.rs")),
            ("test-g-iphone", include_str!("bin/test_g_iphone.rs")),
            ("test-production-recovery", include_str!("bin/test_production_recovery.rs")),
        ];
        for (name, source) in sources {
            let arm = source.find("let guard = arm_reboot_guard(");
            let unbind = source.find("unbind_catplay_diag(&guard,");
            assert!(
                arm.is_some(),
                "{name} must arm the reboot guard before device mutation"
            );
            assert!(
                unbind.is_some(),
                "{name} must use the guarded catplay_diag unbind helper"
            );
            assert!(
                arm.unwrap_or(usize::MAX) < unbind.unwrap_or(0),
                "{name} must arm the reboot guard before unbinding catplay_diag"
            );
            assert!(
                !source.contains("CATPLAY_DIAG_UDC"),
                "{name} must not bypass the guarded unbind helper"
            );
            assert!(
                source.contains("restore_catplay_diag_and_disarm("),
                "{name} must restore and disarm through the verified interlock helper"
            );
            assert!(
                !source.contains("restore_catplay_diag("),
                "{name} must not disarm from an unverified restore result"
            );
            assert!(
                !source.contains("guard.disarm("),
                "{name} must only disarm through the restore interlock"
            );
        }
    }

    #[test]
    fn interface_name_validation_rejects_shell_and_overlong_values() {
        assert_eq!(parse_ifname("usb1\n"), Some("usb1".to_string()));
        assert_eq!(parse_ifname("usb0"), Some("usb0".to_string()));
        assert_eq!(parse_ifname("usb0;reboot"), None);
        assert_eq!(parse_ifname("usb 0"), None);
        assert_eq!(parse_ifname(""), None);
        assert_eq!(parse_ifname("0123456789abcdef"), None);
    }

    #[test]
    fn filters_dmesg_case_insensitively_and_truncates_to_tail() {
        let text = "noise line\nUSB Etat: musb\nrole switched\nanother noise\nERROR gadget fail\n";
        let lines = filter_dmesg_lines(text, 2);
        assert_eq!(lines, vec!["role switched", "ERROR gadget fail"]);
    }

    #[test]
    fn filters_module_lines_in_shell_shape() {
        let text = "g_iphone 123 0 - Live\nfoo 1 0 - Live\niap2_char 4 0 - Live\n";
        assert_eq!(
            filter_modules_text(text),
            "g_iphone 123 0 - Live;iap2_char 4 0 - Live;"
        );
    }

    #[test]
    fn combined_output_prefers_stderr_then_stdout() {
        use std::os::unix::process::ExitStatusExt;
        let output = Output {
            status: std::process::ExitStatus::from_raw(0),
            stdout: b"out\n".to_vec(),
            stderr: b"err\n".to_vec(),
        };
        assert_eq!(combined_output(&output), "err out");
    }

    struct FakeRestoreOps {
        udc_rc: i32,
        flush_rc: i32,
        addr_rc: i32,
        up_rc: i32,
        addr_show: Result<String, String>,
        link_show: Result<String, String>,
        sleep_calls: u32,
        ip_calls: Vec<String>,
    }

    impl FakeRestoreOps {
        fn ok() -> Self {
            Self {
                udc_rc: 0,
                flush_rc: 0,
                addr_rc: 0,
                up_rc: 0,
                addr_show: Ok(
                    "2: usb0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500\n    inet 10.42.0.2/24 scope global usb0\n".to_string(),
                ),
                link_show: Ok(
                    "2: usb0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc pfifo_fast state UP\n".to_string(),
                ),
                sleep_calls: 0,
                ip_calls: Vec::new(),
            }
        }
    }

    impl DiagRestoreOps for FakeRestoreOps {
        fn write_udc(&mut self, _path: &str, _value: &str) -> i32 {
            self.udc_rc
        }

        fn run_ip(&mut self, _log: &mut Logger, label: &str, args: &[&str]) -> i32 {
            self.ip_calls.push(format!("{label}:{}", args.join(" ")));
            match label {
                "RESTORE_USB0_FLUSH_RC" => self.flush_rc,
                "RESTORE_USB0_ADDR_RC" => self.addr_rc,
                "RESTORE_USB0_UP_RC" => self.up_rc,
                _ => 1,
            }
        }

        fn ip_output(&mut self, args: &[&str]) -> Result<String, String> {
            let command = args.join(" ");
            if command.starts_with("addr show") {
                self.addr_show.clone()
            } else {
                self.link_show.clone()
            }
        }

        fn sleep(&mut self, _duration: Duration) {
            self.sleep_calls += 1;
        }
    }

    fn test_log(name: &str) -> Result<(Logger, String), String> {
        let path = format!("/tmp/v851se-usb-test-{name}-{}.log", std::process::id());
        let log = Logger::create(&path).map_err(|err| format!("create {path}: {err}"))?;
        Ok((log, path))
    }

    #[test]
    fn production_recovery_entrypoint_uses_public_start_path_and_guarded_restore() {
        let source = include_str!("bin/test_production_recovery.rs");
        assert!(source.contains("RecoveryGadget::start_with_admission("));
        assert!(source.contains("SystemRecoveryUsbActions"));
        assert!(source.contains("RecoveryAdmission::Allowed"));
        assert!(source.contains("arm_reboot_guard("));
        let arm = source.find("arm_reboot_guard(").unwrap_or(usize::MAX);
        let unbind = source.find("unbind_catplay_diag(&guard").unwrap_or(0);
        assert!(arm < unbind, "production proof must arm guard before unbinding catplay_diag");
        assert!(source.contains("restore_catplay_diag_and_disarm("));
        assert!(!source.contains("guard.disarm("));
    }

    #[test]
    fn restore_catplay_diag_requires_udc_and_all_usb0_ip_commands() {
        let log_result = test_log("restore-fail");
        assert!(log_result.is_ok(), "failed to create restore test log");
        let Ok((mut log, log_path)) = log_result else {
            return;
        };

        let mut failing_cases = Vec::new();
        let mut bad_udc = FakeRestoreOps::ok();
        bad_udc.udc_rc = 1;
        failing_cases.push(("udc", bad_udc));
        let mut bad_flush = FakeRestoreOps::ok();
        bad_flush.flush_rc = 1;
        failing_cases.push(("flush", bad_flush));
        let mut bad_addr = FakeRestoreOps::ok();
        bad_addr.addr_rc = 1;
        failing_cases.push(("addr", bad_addr));
        let mut bad_up = FakeRestoreOps::ok();
        bad_up.up_rc = 1;
        failing_cases.push(("up", bad_up));
        let mut missing_addr = FakeRestoreOps::ok();
        missing_addr.addr_show =
            Ok("2: usb0: <BROADCAST,MULTICAST,UP> mtu 1500\n    inet 10.42.0.3/24 scope global usb0\n".to_string());
        failing_cases.push(("readback-addr", missing_addr));
        let mut link_down = FakeRestoreOps::ok();
        link_down.link_show =
            Ok("2: usb0: <BROADCAST,MULTICAST> mtu 1500 qdisc pfifo_fast state DOWN\n".to_string());
        failing_cases.push(("readback-link", link_down));

        for (name, mut ops) in failing_cases {
            let result = restore_catplay_diag_with(&mut log, "RESTORE_RC", &mut ops);
            assert!(result.is_err(), "{name} failure must fail restore");
            assert_eq!(ops.ip_calls.len(), 3, "{name}: all usb0 ip commands are attempted/logged");
        }

        let mut ok_ops = FakeRestoreOps::ok();
        let result = restore_catplay_diag_with(&mut log, "RESTORE_RC", &mut ok_ops);
        assert_eq!(result, Ok(()));
        assert_eq!(ok_ops.sleep_calls, 1);
        assert_eq!(ok_ops.ip_calls.len(), 3);
        let _ = fs::remove_file(log_path);
    }

    #[test]
    fn reboot_guard_disarms_only_after_verified_restore() {
        let log_result = test_log("restore-interlock");
        assert!(log_result.is_ok(), "failed to create interlock test log");
        let Ok((mut log, log_path)) = log_result else {
            return;
        };

        let mut failing_cases = Vec::new();
        let mut bad_udc = FakeRestoreOps::ok();
        bad_udc.udc_rc = 1;
        failing_cases.push(("udc", bad_udc));
        let mut bad_addr = FakeRestoreOps::ok();
        bad_addr.addr_rc = 1;
        failing_cases.push(("usb0-addr", bad_addr));
        let mut bad_up = FakeRestoreOps::ok();
        bad_up.up_rc = 1;
        failing_cases.push(("usb0-up", bad_up));

        for (name, mut ops) in failing_cases {
            let disarm_calls = std::cell::Cell::new(0);
            let result = restore_then_disarm(
                &mut log,
                "TEST",
                "RESTORE_RC",
                |log, label| restore_catplay_diag_with(log, label, &mut ops),
                |_log, _prefix| {
                    disarm_calls.set(disarm_calls.get() + 1);
                    Ok(())
                },
            );
            assert!(result.is_err(), "{name} failed restore must return Err");
            assert_eq!(disarm_calls.get(), 0, "{name} failed restore must keep guard armed");
        }

        let log_text = fs::read_to_string(&log_path).unwrap_or_default();
        assert!(log_text.contains("TEST_REBOOT_GUARD_STAYS_ARMED=1"));

        let mut ok_ops = FakeRestoreOps::ok();
        let disarm_calls = std::cell::Cell::new(0);
        let result = restore_then_disarm(
            &mut log,
            "TEST",
            "RESTORE_RC",
            |log, label| restore_catplay_diag_with(log, label, &mut ok_ops),
            |_log, _prefix| {
                disarm_calls.set(disarm_calls.get() + 1);
                Ok(())
            },
        );
        assert_eq!(result, Ok(()));
        assert_eq!(disarm_calls.get(), 1);
        let _ = fs::remove_file(log_path);
    }

    #[test]
    fn cleanup_failed_guard_never_removes_another_guards_marker() {
        let foreign_marker = format!("/tmp/v851se-guard-foreign-{}.pid", std::process::id());
        let _ = fs::remove_file(&foreign_marker);
        let write_result = fs::write(&foreign_marker, "99999\n");
        assert!(
            write_result.is_ok(),
            "failed to write foreign marker: {write_result:?}"
        );
        if write_result.is_err() {
            return;
        }
        let child = Command::new("sleep").arg("30").spawn();
        assert!(child.is_ok(), "failed to spawn sleep helper");
        let Ok(mut child) = child else {
            let _ = fs::remove_file(&foreign_marker);
            return;
        };
        cleanup_failed_guard(&mut child, &foreign_marker);
        assert_eq!(
            fs::read_to_string(&foreign_marker).ok().as_deref(),
            Some("99999\n"),
            "cleanup must preserve another guard's marker"
        );
        let _ = fs::remove_file(&foreign_marker);

        let own_marker = format!("/tmp/v851se-guard-own-{}.pid", std::process::id());
        let _ = fs::remove_file(&own_marker);
        let child = Command::new("sleep").arg("30").spawn();
        assert!(child.is_ok(), "failed to spawn sleep helper");
        let Ok(mut child) = child else {
            return;
        };
        let child_pid = child.id();
        let write_own = fs::write(&own_marker, format!("{child_pid}\n"));
        assert!(
            write_own.is_ok(),
            "failed to write own marker: {write_own:?}"
        );
        if write_own.is_err() {
            let _ = child.kill();
            let _ = child.wait();
            return;
        }
        cleanup_failed_guard(&mut child, &own_marker);
        assert!(
            !Path::new(&own_marker).exists(),
            "cleanup must remove the failed child's own marker"
        );
    }

    const GUARD_TEST_ROLE_ENV: &str = "V851SE_GUARD_TEST_ROLE";
    const GUARD_TEST_SCENARIO_ENV: &str = "V851SE_GUARD_TEST_SCENARIO";
    const GUARD_TEST_SLAVE_ENV: &str = "V851SE_GUARD_TEST_SLAVE";
    const GUARD_TEST_MARKER_ENV: &str = "V851SE_GUARD_TEST_MARKER";
    const GUARD_TEST_READY_ENV: &str = "V851SE_GUARD_TEST_READY";
    const GUARD_TEST_PROOF_ENV: &str = "V851SE_GUARD_TEST_PROOF";
    const GUARD_TEST_PARENT_READY_ENV: &str = "V851SE_GUARD_TEST_PARENT_READY";
    const GUARD_SURVIVAL_TEST_NAME: &str =
        "device::tests::reboot_guard_survives_pty_hangup_and_session_leader_exit";

    #[allow(unsafe_code)]
    mod test_posix {
        use std::ffi::CStr;
        use std::fs::File;
        use std::io;
        use std::os::fd::AsRawFd;

        unsafe extern "C" {
            fn setsid() -> i32;
            fn signal(signum: i32, handler: usize) -> usize;
            fn grantpt(fd: i32) -> i32;
            fn unlockpt(fd: i32) -> i32;
            fn ptsname_r(fd: i32, buf: *mut i8, buflen: usize) -> i32;
            fn kill(pid: i32, sig: i32) -> i32;
        }

        const SIGHUP: i32 = 1;
        pub const SIGKILL: i32 = 9;
        const SIG_DFL: usize = 0;

        pub fn setsid_or_err() -> Result<(), String> {
            // SAFETY: setsid takes no pointer arguments.
            if unsafe { setsid() } < 0 {
                Err(format!("setsid failed: {}", io::Error::last_os_error()))
            } else {
                Ok(())
            }
        }

        pub fn default_sighup() -> Result<(), String> {
            // SAFETY: signal sets this process's SIGHUP disposition to default.
            if unsafe { signal(SIGHUP, SIG_DFL) } == usize::MAX {
                Err(format!(
                    "signal(SIGHUP, SIG_DFL) failed: {}",
                    io::Error::last_os_error()
                ))
            } else {
                Ok(())
            }
        }

        pub fn pty_slave_path(master: &File) -> Result<String, String> {
            let fd = master.as_raw_fd();
            // SAFETY: grantpt/unlockpt operate on a live pty master fd.
            if unsafe { grantpt(fd) } != 0 {
                return Err(format!("grantpt failed: {}", io::Error::last_os_error()));
            }
            if unsafe { unlockpt(fd) } != 0 {
                return Err(format!("unlockpt failed: {}", io::Error::last_os_error()));
            }
            let mut buf = [0i8; 256];
            // SAFETY: buf is writable for 256 bytes; ptsname_r NUL-terminates on success.
            if unsafe { ptsname_r(fd, buf.as_mut_ptr(), buf.len()) } != 0 {
                return Err(format!("ptsname_r failed: {}", io::Error::last_os_error()));
            }
            // SAFETY: successful ptsname_r writes a NUL-terminated C string.
            let path = unsafe { CStr::from_ptr(buf.as_ptr()) };
            path.to_str()
                .map(ToString::to_string)
                .map_err(|err| format!("non-UTF8 pty path: {err}"))
        }

        pub fn kill_pid(pid: i32, signal: i32) -> bool {
            // SAFETY: kill takes scalar arguments.
            unsafe { kill(pid, signal) == 0 }
        }
    }

    fn wait_for_file_content(path: &str, expected: &str, timeout: Duration) -> bool {
        let deadline = Instant::now() + timeout;
        loop {
            if let Ok(text) = fs::read_to_string(path) {
                if text == expected {
                    return true;
                }
            }
            if Instant::now() >= deadline {
                return false;
            }
            thread::sleep(Duration::from_millis(20));
        }
    }

    fn wait_for_path_absent(path: &str, timeout: Duration) -> bool {
        let deadline = Instant::now() + timeout;
        loop {
            if !Path::new(path).exists() {
                return true;
            }
            if Instant::now() >= deadline {
                return false;
            }
            thread::sleep(Duration::from_millis(20));
        }
    }

    fn guard_test_role() -> Result<(), String> {
        let marker = env::var(GUARD_TEST_MARKER_ENV)
            .map_err(|err| format!("missing guard marker env: {err}"))?;
        let ready_path = env::var(GUARD_TEST_READY_ENV)
            .map_err(|err| format!("missing guard ready env: {err}"))?;
        let proof_path = env::var(GUARD_TEST_PROOF_ENV)
            .map_err(|err| format!("missing guard proof env: {err}"))?;
        let mut ready = fs::File::create(&ready_path)
            .map_err(|err| format!("failed to create ready file {ready_path}: {err}"))?;
        let args = [marker, "1".to_string()];
        let result = run_reboot_guard_args_with(&args, &mut ready, || {
            fs::write(&proof_path, "REBOOT_STUBBED\n")
                .map_err(|err| format!("failed to write reboot proof: {err}"))?;
            Err("stub reboot".to_string())
        });
        match result {
            Err(err) if err == "stub reboot" => Ok(()),
            other => Err(format!("unexpected guard result: {other:?}")),
        }
    }

    fn scenario_test_parent_role() -> Result<(), String> {
        let scenario = env::var(GUARD_TEST_SCENARIO_ENV)
            .map_err(|err| format!("missing scenario env: {err}"))?;
        let slave_path = env::var(GUARD_TEST_SLAVE_ENV)
            .map_err(|err| format!("missing slave env: {err}"))?;
        let marker = env::var(GUARD_TEST_MARKER_ENV)
            .map_err(|err| format!("missing marker env: {err}"))?;
        let ready = env::var(GUARD_TEST_READY_ENV)
            .map_err(|err| format!("missing ready env: {err}"))?;
        let proof = env::var(GUARD_TEST_PROOF_ENV)
            .map_err(|err| format!("missing proof env: {err}"))?;
        let parent_ready = env::var(GUARD_TEST_PARENT_READY_ENV)
            .map_err(|err| format!("missing parent-ready env: {err}"))?;
        let exe = env::current_exe()
            .map_err(|err| format!("failed to locate test binary: {err}"))?;

        test_posix::setsid_or_err()?;
        test_posix::default_sighup()?;
        // As session leader without a controlling tty, opening the slave
        // acquires the pty as this session's controlling terminal.
        let _slave = fs::OpenOptions::new()
            .read(true)
            .write(true)
            .open(&slave_path)
            .map_err(|err| format!("failed to open pty slave {slave_path}: {err}"))?;

        let mut command = Command::new(&exe);
        command
            .arg("--exact")
            .arg(GUARD_SURVIVAL_TEST_NAME)
            .arg("--nocapture")
            .env(GUARD_TEST_ROLE_ENV, "guard")
            .env(GUARD_TEST_MARKER_ENV, &marker)
            .env(GUARD_TEST_READY_ENV, &ready)
            .env(GUARD_TEST_PROOF_ENV, &proof)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        let mut guard_child = command
            .spawn()
            .map_err(|err| format!("failed to spawn guard role: {err}"))?;

        let result = (|| -> Result<(), String> {
            if !wait_for_file_content(&ready, "ARMED\n", Duration::from_secs(10)) {
                return Err("guard did not signal ARMED".to_string());
            }
            let expected_pid = guard_child.id().to_string();
            if try_read_trim(&marker).as_deref() != Some(expected_pid.as_str()) {
                return Err(format!(
                    "guard marker mismatch: {:?} vs {expected_pid}",
                    try_read_trim(&marker)
                ));
            }
            fs::write(&parent_ready, "READY\n")
                .map_err(|err| format!("failed to signal parent ready: {err}"))?;
            match scenario.as_str() {
                "pty-close" => loop {
                    thread::sleep(Duration::from_secs(1));
                },
                "leader-exit" => Ok(()),
                other => Err(format!("unknown scenario {other:?}")),
            }
        })();
        if result.is_err() {
            let _ = guard_child.kill();
            let _ = guard_child.wait();
        }
        result
    }

    fn run_guard_survival_scenario(scenario: &str) -> Result<(), String> {
        let base = format!("/tmp/v851se-guard-survival-{}-{scenario}", std::process::id());
        let marker = format!("{base}.pid");
        let ready = format!("{base}.ready");
        let proof = format!("{base}.proof");
        let parent_ready = format!("{base}.parent-ready");
        for path in [&marker, &ready, &proof, &parent_ready] {
            let _ = fs::remove_file(path);
        }
        let exe = env::current_exe()
            .map_err(|err| format!("failed to locate test binary: {err}"))?;
        let master = fs::OpenOptions::new()
            .read(true)
            .write(true)
            .open("/dev/ptmx")
            .map_err(|err| format!("failed to open /dev/ptmx: {err}"))?;
        let slave_path = test_posix::pty_slave_path(&master)?;
        let mut master = Some(master);
        let mut scenario_child: Option<Child> = None;

        let outcome = (|| -> Result<(), String> {
            let mut command = Command::new(&exe);
            command
                .arg("--exact")
                .arg(GUARD_SURVIVAL_TEST_NAME)
                .arg("--nocapture")
                .env(GUARD_TEST_ROLE_ENV, "scenario")
                .env(GUARD_TEST_SCENARIO_ENV, scenario)
                .env(GUARD_TEST_SLAVE_ENV, &slave_path)
                .env(GUARD_TEST_MARKER_ENV, &marker)
                .env(GUARD_TEST_READY_ENV, &ready)
                .env(GUARD_TEST_PROOF_ENV, &proof)
                .env(GUARD_TEST_PARENT_READY_ENV, &parent_ready)
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null());
            scenario_child = Some(
                command
                    .spawn()
                    .map_err(|err| format!("failed to spawn scenario role: {err}"))?,
            );
            if !wait_for_file_content(&parent_ready, "READY\n", Duration::from_secs(10)) {
                return Err("scenario did not reach armed trigger".to_string());
            }
            match scenario {
                "pty-close" => {
                    drop(master.take());
                }
                "leader-exit" => {
                    let deadline = Instant::now() + Duration::from_secs(5);
                    loop {
                        let Some(child) = scenario_child.as_mut() else {
                            return Err("scenario child missing".to_string());
                        };
                        match child.try_wait() {
                            Ok(Some(_)) => break,
                            Ok(None) => {
                                if Instant::now() >= deadline {
                                    return Err("session leader did not exit".to_string());
                                }
                                thread::sleep(Duration::from_millis(20));
                            }
                            Err(err) => return Err(format!("scenario wait failed: {err}")),
                        }
                    }
                }
                other => return Err(format!("unknown scenario {other:?}")),
            }
            if !wait_for_file_content(&proof, "REBOOT_STUBBED\n", Duration::from_secs(5)) {
                return Err("guard did not survive to stub reboot deadline".to_string());
            }
            let _ = wait_for_path_absent(&marker, Duration::from_secs(1));
            Ok(())
        })();

        if let Some(mut child) = scenario_child {
            let _ = child.kill();
            let _ = child.wait();
        }
        if let Ok(marker_text) = fs::read_to_string(&marker) {
            if let Ok(pid) = marker_text.trim().parse::<i32>() {
                if pid > 1 {
                    let _ = test_posix::kill_pid(pid, test_posix::SIGKILL);
                }
            }
        }
        drop(master.take());
        for path in [&marker, &ready, &proof, &parent_ready] {
            let _ = fs::remove_file(path);
        }
        outcome
    }

    #[test]
    fn reboot_guard_survives_pty_hangup_and_session_leader_exit() {
        match env::var(GUARD_TEST_ROLE_ENV).as_deref() {
            Ok("guard") => {
                let result = guard_test_role();
                assert!(result.is_ok(), "guard test role failed: {result:?}");
                return;
            }
            Ok("scenario") => {
                let result = scenario_test_parent_role();
                assert!(result.is_ok(), "scenario test role failed: {result:?}");
                return;
            }
            Ok(other) => {
                assert_eq!(other.len(), 0, "unexpected guard test role {other:?}");
                return;
            }
            Err(_) => {}
        }
        for scenario in ["pty-close", "leader-exit"] {
            let result = run_guard_survival_scenario(scenario);
            assert!(result.is_ok(), "scenario {scenario}: {result:?}");
        }
    }
}
