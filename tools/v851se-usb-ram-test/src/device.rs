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

/// Unbinds the NCM gadget UDC, tolerating ENOENT when already absent, without
/// creating a missing attribute file.
fn unbind_ncm_udc() -> io::Result<()> {
    match fs::OpenOptions::new().write(true).open(NCM_UDC) {
        Ok(mut file) => file.write_all(b"\n"),
        Err(err) if err.kind() == io::ErrorKind::NotFound => Ok(()),
        Err(err) => Err(err),
    }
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

/// Restores Stage-N1 `catplay_diag` plus the diagnostic `usb0` address.
/// Returns the catplay_diag UDC bind return code so callers only cancel the
/// reboot safety net after diagnostic USB was actually restored.
pub fn restore_catplay_diag(log: &mut Logger, restore_label: &str) -> i32 {
    let rc = write_and_rc(CATPLAY_DIAG_UDC, "musb-hdrc.2.auto\n");
    log.line(format_args!("{restore_label}={rc}"));
    thread::sleep(Duration::from_secs(1));
    let _ = log_ip(log, "RESTORE_USB0_FLUSH_RC", &["addr", "flush", "dev", "usb0"]);
    let _ = log_ip(
        log,
        "RESTORE_USB0_ADDR_RC",
        &["addr", "add", "10.42.0.2/24", "dev", "usb0"],
    );
    let _ = log_ip(log, "RESTORE_USB0_UP_RC", &["link", "set", "usb0", "up"]);
    rc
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

// Writes a Linux reboot command. Kept narrow and unsafe-only at the libc
// wrapper boundary; this is exercised only by the detached guard child.
#[allow(unsafe_code)]
unsafe extern "C" {
    fn reboot(howto: i32) -> i32;
    fn sync();
}

const LINUX_REBOOT_CMD_RESTART: i32 = 0x0123_4567;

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

fn run_reboot_guard_args(args: &[String]) -> Result<(), String> {
    if args.len() != 2 {
        return Err("usage: --reboot-guard <marker-path> <timeout-seconds>".to_string());
    }
    let timeout_secs = args[1]
        .parse::<u64>()
        .map_err(|err| format!("invalid reboot guard timeout {:?}: {err}", args[1]))?;
    if timeout_secs == 0 {
        return Err("reboot guard timeout must be positive".to_string());
    }
    let mut stdout = io::stdout();
    run_reboot_guard_with(
        &args[0],
        Duration::from_secs(timeout_secs),
        &mut stdout,
        thread::sleep,
        reboot_now,
    )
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
            eprintln!("reboot guard: {err}");
            ExitCode::from(1)
        }
    })
}

fn cleanup_failed_guard(child: &mut Child, marker_path: &str) {
    let _ = child.kill();
    let _ = child.wait();
    let _ = fs::remove_file(marker_path);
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
    let mut child = Command::new(&exe)
        .arg(REBOOT_GUARD_FLAG)
        .arg(marker_path)
        .arg(timeout_secs.to_string())
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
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
}
