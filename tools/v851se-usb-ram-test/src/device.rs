//! Device-side helpers shared by the Rust replacements for the former
//! `device-scripts/` shell and C helpers. Everything here uses `std` or an
//! explicit, narrowly scoped `init_module(2)` syscall; no shell is spawned.

use std::env;
use std::ffi::{CString, c_char, c_long, c_void};
use std::fmt;
use std::fs;
use std::io::{self, Write};
use std::net::TcpListener;
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::process::{Command, Output};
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
/// Configfs directories removed deepest-first (root last).
pub const CLEANUP_RMDIRS: [&str; 9] = [
    "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/strings/0x409",
    "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/strings",
    "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1",
    "/sys/kernel/config/usb_gadget/ncm_gadget/strings/0x409",
    "/sys/kernel/config/usb_gadget/ncm_gadget/strings",
    NCM_FUNCTION_DIR,
    ACM_FUNCTION_DIR,
    "/sys/kernel/config/usb_gadget/ncm_gadget/functions",
    NCM_GADGET_DIR,
];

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

/// Removes the configfs gadget tree with Rust fs calls, mirroring
/// `RecoveryGadget::prepare_cleanup()`: symlinks first, then directories
/// deepest-first. `rm -rf` is not used because configfs rejects unlink of
/// attribute files and BusyBox has no `rmdir` applet.
pub fn cleanup_configfs_tree() -> io::Result<()> {
    let mut first_error = None;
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
pub fn restore_catplay_diag(log: &mut Logger, restore_label: &str) {
    log.line(format_args!(
        "{restore_label}={}",
        write_and_rc(CATPLAY_DIAG_UDC, "musb-hdrc.2.auto\n")
    ));
    thread::sleep(Duration::from_secs(1));
    let _ = log_ip(log, "RESTORE_USB0_FLUSH_RC", &["addr", "flush", "dev", "usb0"]);
    let _ = log_ip(
        log,
        "RESTORE_USB0_ADDR_RC",
        &["addr", "add", "10.42.0.2/24", "dev", "usb0"],
    );
    let _ = log_ip(log, "RESTORE_USB0_UP_RC", &["link", "set", "usb0", "up"]);
}

/// Cancels a host-armed timed reboot marker if present, matching the old
/// scripts' `/tmp/<prefix>-reboot.pid` cleanup.
pub fn cancel_reboot_marker(log: &mut Logger, pid_path: &str, log_prefix: &str) {
    if !Path::new(pid_path).exists() {
        return;
    }
    let pid = try_read_trim(pid_path).unwrap_or_default();
    if !pid.is_empty() {
        match busybox(&["kill", &pid]) {
            Ok(output) => {
                log.line(format_args!("{log_prefix}_REBOOT_KILL_RC={}", output_rc(&output)));
            }
            Err(err) => log.line(format_args!("{log_prefix}_REBOOT_KILL_ERR={err}")),
        }
    }
    let _ = fs::remove_file(pid_path);
    log.line(format_args!("{log_prefix}_REBOOT_CANCELLED=1"));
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
