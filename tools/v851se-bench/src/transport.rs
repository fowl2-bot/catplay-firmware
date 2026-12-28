//! Closed RAM-only `xfel` command enum and host/serial/FEL/TCP transport traits
//! plus real Linux implementations.
//!
//! No NAND-writing, NOR-writing, register-writing, reset, or arbitrary `xfel`
//! subcommand is expressible through [`XfelCommand`].

use std::ffi::{CString, OsString};
use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::net::{IpAddr, SocketAddr, TcpStream};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::io::AsRawFd;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::str::FromStr;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use sha2::{Digest, Sha256};

use crate::pins::{
    DeviceCommand, FEL_ADDR_FIT, FEL_ADDR_HANDOFF, FEL_ADDR_PROPER, FEL_ADDR_SPL,
    FEL_ADDR_SRAM_HEADER, FEL_HEADER_LEN, HOST_CMD_TIMEOUT_SECS, LSUSB_TIMEOUT_SECS,
    NCM_DEVICE_IP, NCM_STAGE_PORT, RTCWAKE_SLEEP_SECS, RECOVERY_RTCWAKE_TIMEOUT_SECS,
    STAGE_CONNECT_TIMEOUT_SECS, STAGE_CONNECT_WAIT_SECS, STAGE_EOF_WAIT_SECS,
    STAGE_SEND_TIMEOUT_SECS, SUBPROC_TERM_GRACE_MS, USB_COMPOSITE_VID_PID, USB_FEL_VID_PID,
};
use crate::protocol::{
    has_complete_sh_frame, has_complete_status_line, has_reboot_fel_ack, to_hex,
};
use crate::signals::stop_requested;

/// Closed set of RAM-only `xfel` invocations permitted by this runner.
///
/// By construction, `spinand`, `spinor`, `write32`, `reset`, `jtag`, `sign`,
/// `ddr`, and `extra` cannot be constructed or executed.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum XfelCommand<'a> {
    Version,
    ReadSramHeader { out_path: &'a Path },
    WriteSpl { src_path: &'a Path },
    ReadSpl { len: usize, out_path: &'a Path },
    ExecSpl,
    ReadHandoff { out_path: &'a Path },
    WriteFit { src_path: &'a Path },
    ReadFit { len: usize, out_path: &'a Path },
    WriteProper { src_path: &'a Path },
    ReadProper { len: usize, out_path: &'a Path },
    ExecProper,
}

impl<'a> XfelCommand<'a> {
    /// Convert into exact argv elements passed to the pinned `xfel` binary.
    pub fn to_args(&self) -> Vec<OsString> {
        let hex_u32 = |v: u32| OsString::from(format!("0x{v:x}"));
        let hex_usize = |v: usize| OsString::from(format!("0x{v:x}"));
        match self {
            Self::Version => vec![OsString::from("version")],
            Self::ReadSramHeader { out_path } => vec![
                OsString::from("read"),
                hex_u32(FEL_ADDR_SRAM_HEADER),
                hex_usize(FEL_HEADER_LEN),
                out_path.as_os_str().to_owned(),
            ],
            Self::WriteSpl { src_path } => vec![
                OsString::from("write"),
                hex_u32(FEL_ADDR_SPL),
                src_path.as_os_str().to_owned(),
            ],
            Self::ReadSpl { len, out_path } => vec![
                OsString::from("read"),
                hex_u32(FEL_ADDR_SPL),
                hex_usize(*len),
                out_path.as_os_str().to_owned(),
            ],
            Self::ExecSpl => vec![OsString::from("exec"), hex_u32(FEL_ADDR_SPL)],
            Self::ReadHandoff { out_path } => vec![
                OsString::from("read"),
                hex_u32(FEL_ADDR_HANDOFF),
                hex_usize(FEL_HEADER_LEN),
                out_path.as_os_str().to_owned(),
            ],
            Self::WriteFit { src_path } => vec![
                OsString::from("write"),
                hex_u32(FEL_ADDR_FIT),
                src_path.as_os_str().to_owned(),
            ],
            Self::ReadFit { len, out_path } => vec![
                OsString::from("read"),
                hex_u32(FEL_ADDR_FIT),
                hex_usize(*len),
                out_path.as_os_str().to_owned(),
            ],
            Self::WriteProper { src_path } => vec![
                OsString::from("write"),
                hex_u32(FEL_ADDR_PROPER),
                src_path.as_os_str().to_owned(),
            ],
            Self::ReadProper { len, out_path } => vec![
                OsString::from("read"),
                hex_u32(FEL_ADDR_PROPER),
                hex_usize(*len),
                out_path.as_os_str().to_owned(),
            ],
            Self::ExecProper => vec![OsString::from("exec"), hex_u32(FEL_ADDR_PROPER)],
        }
    }

    pub fn display_summary(&self) -> String {
        self.to_args()
            .into_iter()
            .map(|a| a.to_string_lossy().into_owned())
            .collect::<Vec<_>>()
            .join(" ")
    }
}

/// Result of a bounded serial command exchange.
#[derive(Debug, Clone)]
pub struct SerialExchange {
    pub raw: Vec<u8>,
}

/// Result of a bounded subprocess execution.
#[derive(Debug, Clone)]
pub struct FelOutput {
    pub stdout: Vec<u8>,
    pub stderr: Vec<u8>,
    pub timed_out: bool,
}

/// Error returned by transport operations.
#[derive(Debug, Clone)]
pub enum TransportError {
    Io(String),
    Timeout(String),
    Interrupted,
    ExitStatus { status: i32, stdout: String, stderr: String },
    Precondition(String),
}

impl std::fmt::Display for TransportError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Io(s) => write!(f, "io error: {s}"),
            Self::Timeout(s) => write!(f, "timeout: {s}"),
            Self::Interrupted => f.write_str("interrupted by signal"),
            Self::ExitStatus { status, stdout, stderr } => {
                write!(f, "exit status {status}: stdout={stdout:?} stderr={stderr:?}")
            }
            Self::Precondition(s) => write!(f, "precondition failed: {s}"),
        }
    }
}

impl std::error::Error for TransportError {}

/// Observed host NCM network interface state.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct IfaceSnapshot {
    pub exists: bool,
    pub is_up: bool,
    pub ipv4_output: String,
}

impl IfaceSnapshot {
    pub fn has_ipv4_addr(&self) -> bool {
        self.ipv4_output.lines().any(|l| l.trim_start().starts_with("inet "))
    }
}

/// Parameters for a single bounded serial command exchange.
#[derive(Debug, Clone, Copy)]
pub struct SerialRequest<'a> {
    pub path: &'a Path,
    pub cmd: DeviceCommand,
    pub drain: Duration,
    pub timeout: Duration,
    pub max_bytes: usize,
    pub status_version_needle: Option<&'a str>,
    pub ignore_stop: bool,
}

/// Parameters for a raw `SH ...` wire-line exchange with an `SH_BEGIN`/`SH_END`
/// response frame. Used by runners that extend the closed [`DeviceCommand`] set
/// without changing the existing app-smoke protocol surface.
#[derive(Debug, Clone, Copy)]
pub struct LineRequest<'a> {
    pub path: &'a Path,
    pub line: &'a str,
    pub drain: Duration,
    pub timeout: Duration,
    pub max_bytes: usize,
    pub ignore_stop: bool,
}

/// Serial port transport abstraction.
pub trait SerialTransport {
    fn send_command(&mut self, req: SerialRequest<'_>) -> Result<SerialExchange, TransportError>;

    /// Send one raw `SH ...` line and wait for a complete `SH_BEGIN`/`SH_END`
    /// frame. The default fails closed so existing test transports unchanged.
    fn send_line(&mut self, req: LineRequest<'_>) -> Result<SerialExchange, TransportError> {
        let _ = req;
        Err(TransportError::Io(
            "raw serial line transport not implemented".to_owned(),
        ))
    }
}

/// Closed RAM-only FEL transport abstraction.
pub trait FelTransport {
    fn run_fel(
        &mut self,
        xfel_path: &Path,
        cmd: XfelCommand<'_>,
        timeout: Duration,
    ) -> Result<FelOutput, TransportError>;
}

/// TCP stage archive sender abstraction.
pub trait StageSender {
    fn send_stage_archive(
        &mut self,
        archive_path: &Path,
        iface_name: &str,
        host: &dyn HostOps,
    ) -> Result<u64, TransportError>;
}

/// Host filesystem, USB, network, RTC, and clock operations.
pub trait HostOps {
    fn read_sys_trimmed(&self, path: &Path) -> Result<String, TransportError>;
    fn lsusb_count(&self, vid_pid: &str) -> Result<usize, TransportError>;
    fn path_exists(&self, path: &Path) -> bool;
    fn find_serial_by_needle(&self, dir: &Path, needle: &str) -> Result<Vec<PathBuf>, TransportError>;
    fn file_sha256_and_len(&self, path: &Path) -> Result<(String, u64), TransportError>;
    fn read_file(&self, path: &Path) -> Result<Vec<u8>, TransportError>;
    fn inspect_iface(&self, iface: &str) -> Result<IfaceSnapshot, TransportError>;
    fn iface_set_link_up(&mut self, iface: &str) -> Result<(), TransportError>;
    fn iface_set_link_down(&mut self, iface: &str) -> Result<(), TransportError>;
    fn iface_add_ipv4(&mut self, iface: &str, cidr: &str) -> Result<(), TransportError>;
    fn iface_del_ipv4(&mut self, iface: &str, cidr: &str) -> Result<(), TransportError>;
    fn iface_route_get(&self, ip: &str) -> Result<String, TransportError>;
    fn rtcwake_s3(&mut self, rtc_dev: &str, secs: u64) -> Result<String, TransportError>;
    fn sleep(&self, dur: Duration, ignore_stop: bool) -> Result<(), TransportError>;
    fn now(&self) -> Instant;
    fn unix_ms(&self) -> u64;
}

/// Set an fd to `O_NONBLOCK` using `fcntl`.
fn set_nonblocking(fd: libc::c_int) -> io::Result<()> {
    // SAFETY: valid open fd.
    let flags = unsafe { libc::fcntl(fd, libc::F_GETFL) };
    if flags < 0 {
        return Err(io::Error::last_os_error());
    }
    let rc = unsafe { libc::fcntl(fd, libc::F_SETFL, flags | libc::O_NONBLOCK) };
    if rc < 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

/// Read available bytes from a non-blocking fd, storing up to `max_total` and
/// discarding any excess so a noisy child can never block on a full pipe.
fn drain_nonblocking_discard(
    fd: libc::c_int,
    dst: &mut Vec<u8>,
    max_total: usize,
) -> Result<bool, io::Error> {
    let mut buf = [0u8; 8192];
    let mut eof = false;
    loop {
        // SAFETY: valid fd and writable buffer.
        let n = unsafe { libc::read(fd, buf.as_mut_ptr().cast(), buf.len()) };
        if n > 0 {
            let count = n as usize;
            if dst.len() < max_total {
                let take = (max_total - dst.len()).min(count);
                if let Some(slice) = buf.get(..take) {
                    dst.extend_from_slice(slice);
                }
            }
        } else if n == 0 {
            eof = true;
            break;
        } else {
            let err = io::Error::last_os_error();
            match err.raw_os_error() {
                Some(libc::EAGAIN) | Some(libc::EINTR) => break,
                _ => return Err(err),
            }
        }
    }
    Ok(eof)
}

/// Read available bytes from a non-blocking fd up to `max_total` (stops at cap).
fn drain_nonblocking(
    fd: libc::c_int,
    dst: &mut Vec<u8>,
    max_total: usize,
) -> Result<bool, io::Error> {
    let mut buf = [0u8; 8192];
    let mut eof = false;
    loop {
        if dst.len() >= max_total {
            break;
        }
        let want = (max_total - dst.len()).min(buf.len());
        // SAFETY: valid fd and writable slice of length `want`.
        let n = unsafe { libc::read(fd, buf.as_mut_ptr().cast(), want) };
        if n > 0 {
            if let Some(slice) = buf.get(..n as usize) {
                dst.extend_from_slice(slice);
            }
        } else if n == 0 {
            eof = true;
            break;
        } else {
            let err = io::Error::last_os_error();
            match err.raw_os_error() {
                Some(libc::EAGAIN) | Some(libc::EINTR) => break,
                _ => return Err(err),
            }
        }
    }
    Ok(eof)
}

fn terminate_process_group(
    child: &mut Child,
    pgid: libc::pid_t,
    stdout_pipe: &Option<std::process::ChildStdout>,
    stderr_pipe: &Option<std::process::ChildStderr>,
    stdout_buf: &mut Vec<u8>,
    stderr_buf: &mut Vec<u8>,
) {
    // SAFETY: `pgid` was created exclusively for this child via `setpgid(0, 0)`.
    unsafe {
        let _ = libc::kill(-pgid, libc::SIGTERM);
    }
    let grace_deadline = Instant::now() + Duration::from_millis(SUBPROC_TERM_GRACE_MS);
    let mut reaped = false;
    while Instant::now() < grace_deadline {
        if let Some(ref p) = stdout_pipe {
            let _ = drain_nonblocking_discard(p.as_raw_fd(), stdout_buf, SUBPROC_CAPTURE_CAP);
        }
        if let Some(ref p) = stderr_pipe {
            let _ = drain_nonblocking_discard(p.as_raw_fd(), stderr_buf, SUBPROC_CAPTURE_CAP);
        }
        if let Ok(Some(_)) = child.try_wait() {
            reaped = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    // Always SIGKILL the entire process group to reap any grandchildren that
    // ignored SIGTERM or outlived the leader.
    unsafe {
        let _ = libc::kill(-pgid, libc::SIGKILL);
    }
    if !reaped {
        let _ = child.wait();
    }
    if let Some(ref p) = stdout_pipe {
        let _ = drain_nonblocking_discard(p.as_raw_fd(), stdout_buf, SUBPROC_CAPTURE_CAP);
    }
    if let Some(ref p) = stderr_pipe {
        let _ = drain_nonblocking_discard(p.as_raw_fd(), stderr_buf, SUBPROC_CAPTURE_CAP);
    }
}

const SUBPROC_CAPTURE_CAP: usize = 256 * 1024;

/// Run a subprocess in its own process group with bounded wall-clock timeout,
/// non-blocking bounded pipe capture (draining and discarding excess), and
/// `SIGTERM` grace + `SIGKILL` process-group termination on timeout/interrupt.
pub fn run_command_bounded(
    program: &Path,
    args: &[OsString],
    timeout: Duration,
    ignore_stop: bool,
) -> Result<FelOutput, TransportError> {
    let mut cmd = Command::new(program);
    cmd.args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    // SAFETY: `setpgid(0, 0)` is async-signal-safe and isolates the child and
    // any descendants into a dedicated process group so timeout/interrupt kills
    // never orphan grandchildren.
    unsafe {
        cmd.pre_exec(|| {
            if libc::setpgid(0, 0) != 0 {
                return Err(io::Error::last_os_error());
            }
            Ok(())
        });
    }
    let mut child: Child = cmd
        .spawn()
        .map_err(|e| TransportError::Io(format!("spawn {}: {e}", program.display())))?;
    let pgid = child.id() as libc::pid_t;

    let stdout_pipe = child.stdout.take();
    let stderr_pipe = child.stderr.take();
    if let Some(ref p) = stdout_pipe {
        set_nonblocking(p.as_raw_fd())
            .map_err(|e| TransportError::Io(format!("set nonblock stdout: {e}")))?;
    }
    if let Some(ref p) = stderr_pipe {
        set_nonblocking(p.as_raw_fd())
            .map_err(|e| TransportError::Io(format!("set nonblock stderr: {e}")))?;
    }

    let mut stdout_buf = Vec::new();
    let mut stderr_buf = Vec::new();
    let deadline = Instant::now() + timeout;

    let status = loop {
        if let Some(ref p) = stdout_pipe {
            let _ = drain_nonblocking_discard(p.as_raw_fd(), &mut stdout_buf, SUBPROC_CAPTURE_CAP);
        }
        if let Some(ref p) = stderr_pipe {
            let _ = drain_nonblocking_discard(p.as_raw_fd(), &mut stderr_buf, SUBPROC_CAPTURE_CAP);
        }
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {}
            Err(e) => {
                terminate_process_group(
                    &mut child,
                    pgid,
                    &stdout_pipe,
                    &stderr_pipe,
                    &mut stdout_buf,
                    &mut stderr_buf,
                );
                return Err(TransportError::Io(format!("wait {}: {e}", program.display())));
            }
        }
        if !ignore_stop && stop_requested() {
            terminate_process_group(
                &mut child,
                pgid,
                &stdout_pipe,
                &stderr_pipe,
                &mut stdout_buf,
                &mut stderr_buf,
            );
            return Err(TransportError::Interrupted);
        }
        if Instant::now() >= deadline {
            terminate_process_group(
                &mut child,
                pgid,
                &stdout_pipe,
                &stderr_pipe,
                &mut stdout_buf,
                &mut stderr_buf,
            );
            return Ok(FelOutput {
                stdout: stdout_buf,
                stderr: stderr_buf,
                timed_out: true,
            });
        }
        std::thread::sleep(Duration::from_millis(25));
    };

    if let Some(ref p) = stdout_pipe {
        let _ = drain_nonblocking_discard(p.as_raw_fd(), &mut stdout_buf, SUBPROC_CAPTURE_CAP);
    }
    if let Some(ref p) = stderr_pipe {
        let _ = drain_nonblocking_discard(p.as_raw_fd(), &mut stderr_buf, SUBPROC_CAPTURE_CAP);
    }

    if !status.success() {
        return Err(TransportError::ExitStatus {
            status: status.code().unwrap_or(-1),
            stdout: String::from_utf8_lossy(&stdout_buf).into_owned(),
            stderr: String::from_utf8_lossy(&stderr_buf).into_owned(),
        });
    }

    Ok(FelOutput {
        stdout: stdout_buf,
        stderr: stderr_buf,
        timed_out: false,
    })
}

/// Real Linux serial transport implementing the exact termios/drain/flush/poll
/// protocol from `recover-stage-n1.sh` and `op-17234-ex9eh8`.
pub struct RealSerialTransport;

struct RawFdGuard {
    fd: libc::c_int,
    old_termios: Option<libc::termios>,
}

impl Drop for RawFdGuard {
    fn drop(&mut self) {
        if let Some(ref old) = self.old_termios {
            // SAFETY: fd is still open until after tcsetattr.
            unsafe {
                let _ = libc::tcsetattr(self.fd, libc::TCSANOW, old);
            }
        }
        // SAFETY: owned fd closed exactly once.
        unsafe {
            let _ = libc::close(self.fd);
        }
    }
}

fn poll_readable(fd: libc::c_int, timeout_ms: i32) -> io::Result<bool> {
    let mut pfd = libc::pollfd {
        fd,
        events: libc::POLLIN,
        revents: 0,
    };
    // SAFETY: valid pollfd pointer and count 1.
    let rc = unsafe { libc::poll(&mut pfd, 1, timeout_ms) };
    if rc < 0 {
        let err = io::Error::last_os_error();
        if err.raw_os_error() == Some(libc::EINTR) {
            return Ok(false);
        }
        return Err(err);
    }
    Ok(rc > 0 && (pfd.revents & (libc::POLLIN | libc::POLLHUP | libc::POLLERR)) != 0)
}

fn write_all_bounded(
    fd: libc::c_int,
    bytes: &[u8],
    deadline: Instant,
    ignore_stop: bool,
) -> Result<(), TransportError> {
    let mut off = 0usize;
    while off < bytes.len() {
        if !ignore_stop && stop_requested() {
            return Err(TransportError::Interrupted);
        }
        if Instant::now() >= deadline {
            return Err(TransportError::Timeout("serial write timed out".to_owned()));
        }
        let rem = bytes.get(off..).unwrap_or(&[]);
        // SAFETY: valid fd and readable slice `rem`.
        let n = unsafe { libc::write(fd, rem.as_ptr().cast(), rem.len()) };
        if n > 0 {
            off = off.saturating_add(n as usize);
        } else {
            let err = io::Error::last_os_error();
            match err.raw_os_error() {
                Some(libc::EAGAIN) | Some(libc::EINTR) => {
                    std::thread::sleep(Duration::from_millis(10));
                }
                _ => return Err(TransportError::Io(format!("serial write: {err}"))),
            }
        }
    }
    Ok(())
}

enum SerialExpectation<'a> {
    Status { version_needle: &'a str },
    RebootFelAck,
    ShFrame,
}

fn exchange_serial_line(
    path: &Path,
    wire_line: &str,
    drain: Duration,
    timeout: Duration,
    max_bytes: usize,
    expectation: SerialExpectation<'_>,
    ignore_stop: bool,
) -> Result<SerialExchange, TransportError> {
    let c_path = CString::new(path.as_os_str().as_bytes())
        .map_err(|e| TransportError::Io(format!("invalid serial path: {e}")))?;
    // SAFETY: valid NUL-terminated path string.
    let fd = unsafe {
        libc::open(
            c_path.as_ptr(),
            libc::O_RDWR | libc::O_NOCTTY | libc::O_NONBLOCK | libc::O_CLOEXEC,
        )
    };
    if fd < 0 {
        return Err(TransportError::Io(format!(
            "open {}: {}",
            path.display(),
            io::Error::last_os_error()
        )));
    }

    let mut old: libc::termios = unsafe { std::mem::zeroed() };
    if unsafe { libc::tcgetattr(fd, &mut old) } != 0 {
        let err = io::Error::last_os_error();
        unsafe {
            let _ = libc::close(fd);
        }
        return Err(TransportError::Io(format!("tcgetattr: {err}")));
    }

    let guard = RawFdGuard {
        fd,
        old_termios: Some(old),
    };

    let mut raw_t = old;
    // SAFETY: valid termios struct pointer.
    unsafe { libc::cfmakeraw(&mut raw_t) };
    if unsafe { libc::tcsetattr(guard.fd, libc::TCSANOW, &raw_t) } != 0 {
        return Err(TransportError::Io(format!(
            "tcsetattr raw: {}",
            io::Error::last_os_error()
        )));
    }

    let drain_deadline = Instant::now() + drain;
    let mut discard = Vec::new();
    while Instant::now() < drain_deadline {
        if !ignore_stop && stop_requested() {
            return Err(TransportError::Interrupted);
        }
        match poll_readable(guard.fd, 100) {
            Ok(true) => {
                discard.clear();
                let _ = drain_nonblocking(guard.fd, &mut discard, 65_536);
            }
            Ok(false) => {}
            Err(e) => return Err(TransportError::Io(format!("serial drain poll: {e}"))),
        }
    }

    // SAFETY: valid open tty fd.
    let _ = unsafe { libc::tcflush(guard.fd, libc::TCIFLUSH) };

    let framed = format!("\n{wire_line}\n");
    let write_deadline = Instant::now() + Duration::from_secs(5);
    write_all_bounded(guard.fd, framed.as_bytes(), write_deadline, ignore_stop)?;

    let read_deadline = Instant::now() + timeout;
    let mut data = Vec::new();
    while Instant::now() < read_deadline {
        if !ignore_stop && stop_requested() {
            return Err(TransportError::Interrupted);
        }
        match poll_readable(guard.fd, 200) {
            Ok(true) => match drain_nonblocking(guard.fd, &mut data, max_bytes) {
                Ok(true) => break,
                Ok(false) => {}
                Err(_) => break,
            },
            Ok(false) => {}
            Err(_) => break,
        }

        let done = match expectation {
            SerialExpectation::Status { version_needle } => {
                has_complete_status_line(&data, version_needle)
            }
            SerialExpectation::RebootFelAck => has_reboot_fel_ack(&data),
            SerialExpectation::ShFrame => has_complete_sh_frame(&data),
        };
        if done || data.len() >= max_bytes {
            break;
        }
    }

    Ok(SerialExchange { raw: data })
}

impl SerialTransport for RealSerialTransport {
    fn send_command(&mut self, req: SerialRequest<'_>) -> Result<SerialExchange, TransportError> {
        let expectation = match req.cmd {
            DeviceCommand::Status => SerialExpectation::Status {
                version_needle: req.status_version_needle.unwrap_or("7.2.13"),
            },
            DeviceCommand::RebootFel => SerialExpectation::RebootFelAck,
            _ => SerialExpectation::ShFrame,
        };
        exchange_serial_line(
            req.path,
            req.cmd.wire_line(),
            req.drain,
            req.timeout,
            req.max_bytes,
            expectation,
            req.ignore_stop,
        )
    }

    fn send_line(&mut self, req: LineRequest<'_>) -> Result<SerialExchange, TransportError> {
        exchange_serial_line(
            req.path,
            req.line,
            req.drain,
            req.timeout,
            req.max_bytes,
            SerialExpectation::ShFrame,
            req.ignore_stop,
        )
    }
}

/// Real `xfel` transport invoking `<xfel_path> <closed args>` directly as root
/// after verifying exact FEL USB enumeration (`1f3a:efe8` x1, `1d6b:0104` x0).
pub struct RealFelTransport;

impl FelTransport for RealFelTransport {
    fn run_fel(
        &mut self,
        xfel_path: &Path,
        cmd: XfelCommand<'_>,
        timeout: Duration,
    ) -> Result<FelOutput, TransportError> {
        let host = RealHostOps;
        let fel_count = host.lsusb_count(USB_FEL_VID_PID)?;
        let comp_count = host.lsusb_count(USB_COMPOSITE_VID_PID)?;
        if fel_count != 1 || comp_count != 0 {
            return Err(TransportError::Precondition(format!(
                "unexpected USB enumeration before xfel: fel={fel_count} composite={comp_count}"
            )));
        }

        let args = cmd.to_args();
        run_command_bounded(xfel_path, &args, timeout, false)
    }
}

/// Real TCP sender for step 2 (`10.42.0.2:9002`), checking interface presence
/// and signal flag on every connect retry, write chunk, and peer EOF wait.
pub struct RealStageSender;

/// Stream `archive_path` to `addr`, shut down the write half, and wait (bounded
/// by `eof_wait`) for clean peer EOF so `nc -l` has finished receiving.
pub fn send_stage_archive_to(
    addr: SocketAddr,
    archive_path: &Path,
    iface_name: &str,
    host: &dyn HostOps,
    connect_wait: Duration,
    send_timeout: Duration,
    eof_wait: Duration,
) -> Result<u64, TransportError> {
    let connect_deadline = Instant::now() + connect_wait;

    let mut stream = loop {
        if stop_requested() {
            return Err(TransportError::Interrupted);
        }
        if !host.inspect_iface(iface_name)?.exists {
            return Err(TransportError::Precondition(format!(
                "NCM interface {iface_name} vanished before stage connect"
            )));
        }
        match TcpStream::connect_timeout(&addr, Duration::from_secs(STAGE_CONNECT_TIMEOUT_SECS)) {
            Ok(s) => break s,
            Err(e) => {
                if Instant::now() >= connect_deadline {
                    return Err(TransportError::Timeout(format!(
                        "connect {addr} timed out: {e}"
                    )));
                }
                host.sleep(Duration::from_millis(250), false)?;
            }
        }
    };

    stream
        .set_write_timeout(Some(Duration::from_secs(5)))
        .map_err(|e| TransportError::Io(format!("set_write_timeout: {e}")))?;
    stream
        .set_read_timeout(Some(Duration::from_millis(250)))
        .map_err(|e| TransportError::Io(format!("set_read_timeout: {e}")))?;

    let mut file = File::open(archive_path)
        .map_err(|e| TransportError::Io(format!("open {}: {e}", archive_path.display())))?;
    let send_deadline = Instant::now() + send_timeout;
    let mut buf = [0u8; 16_384];
    let mut total = 0u64;

    loop {
        if stop_requested() {
            return Err(TransportError::Interrupted);
        }
        if Instant::now() >= send_deadline {
            return Err(TransportError::Timeout("stage archive send timed out".to_owned()));
        }
        let n = file
            .read(&mut buf)
            .map_err(|e| TransportError::Io(format!("read stage archive: {e}")))?;
        if n == 0 {
            break;
        }
        let slice = buf
            .get(..n)
            .ok_or_else(|| TransportError::Io("slice bounds error".to_owned()))?;
        stream
            .write_all(slice)
            .map_err(|e| TransportError::Io(format!("TCP write to {addr}: {e}")))?;
        total = total.saturating_add(n as u64);
    }

    stream
        .flush()
        .map_err(|e| TransportError::Io(format!("TCP flush: {e}")))?;
    stream
        .shutdown(std::net::Shutdown::Write)
        .map_err(|e| TransportError::Io(format!("TCP shutdown: {e}")))?;

    // Wait (bounded) for peer EOF so we know `nc -l` received the stream and closed.
    let eof_deadline = Instant::now() + eof_wait;
    let mut sink = [0u8; 512];
    let mut peer_bytes = 0usize;
    loop {
        if stop_requested() {
            return Err(TransportError::Interrupted);
        }
        if !host.inspect_iface(iface_name)?.exists {
            return Err(TransportError::Precondition(format!(
                "NCM interface {iface_name} vanished waiting for peer EOF"
            )));
        }
        match stream.read(&mut sink) {
            Ok(0) => break,
            Ok(n) => {
                peer_bytes = peer_bytes.saturating_add(n);
                if peer_bytes > 4096 {
                    return Err(TransportError::Io(
                        "stage receiver sent unexpected data (>4 KiB) before EOF".to_owned(),
                    ));
                }
            }
            Err(ref e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut | io::ErrorKind::Interrupted
                ) =>
            {
                if Instant::now() >= eof_deadline {
                    return Err(TransportError::Timeout(format!(
                        "stage receiver on {addr} did not send EOF within {}s",
                        eof_wait.as_secs()
                    )));
                }
            }
            Err(e) => {
                return Err(TransportError::Io(format!(
                    "TCP read waiting for EOF from {addr}: {e}"
                )));
            }
        }
    }

    Ok(total)
}

impl StageSender for RealStageSender {
    fn send_stage_archive(
        &mut self,
        archive_path: &Path,
        iface_name: &str,
        host: &dyn HostOps,
    ) -> Result<u64, TransportError> {
        let ip = IpAddr::from_str(NCM_DEVICE_IP)
            .map_err(|e| TransportError::Io(format!("invalid device ip: {e}")))?;
        let addr = SocketAddr::new(ip, NCM_STAGE_PORT);
        send_stage_archive_to(
            addr,
            archive_path,
            iface_name,
            host,
            Duration::from_secs(STAGE_CONNECT_WAIT_SECS),
            Duration::from_secs(STAGE_SEND_TIMEOUT_SECS),
            Duration::from_secs(STAGE_EOF_WAIT_SECS),
        )
    }
}

/// Real Linux host operations implementation (expects root directly; no sudo wrapper).
pub struct RealHostOps;

impl RealHostOps {
    fn run_direct(&self, program: &str, rest: &[&str], timeout: Duration) -> Result<FelOutput, TransportError> {
        let args: Vec<OsString> = rest.iter().map(OsString::from).collect();
        run_command_bounded(Path::new(program), &args, timeout, true)
    }
}

impl HostOps for RealHostOps {
    fn read_sys_trimmed(&self, path: &Path) -> Result<String, TransportError> {
        fs::read_to_string(path)
            .map(|s| s.trim().to_owned())
            .map_err(|e| TransportError::Io(format!("read {}: {e}", path.display())))
    }

    fn lsusb_count(&self, vid_pid: &str) -> Result<usize, TransportError> {
        let out = run_command_bounded(
            Path::new("lsusb"),
            &[OsString::from("-d"), OsString::from(vid_pid)],
            Duration::from_secs(LSUSB_TIMEOUT_SECS),
            true,
        );
        match out {
            Ok(o) => {
                if o.timed_out {
                    return Err(TransportError::Timeout(format!("lsusb -d {vid_pid}")));
                }
                let text = String::from_utf8_lossy(&o.stdout);
                Ok(text.lines().filter(|l| !l.trim().is_empty()).count())
            }
            // lsusb exits 1 when no device matches the VID:PID filter.
            Err(TransportError::ExitStatus { status: 1, stdout, .. }) => {
                let count = stdout.lines().filter(|l| !l.trim().is_empty()).count();
                Ok(count)
            }
            Err(e) => Err(e),
        }
    }

    fn path_exists(&self, path: &Path) -> bool {
        path.exists()
    }

    fn find_serial_by_needle(&self, dir: &Path, needle: &str) -> Result<Vec<PathBuf>, TransportError> {
        if !dir.exists() {
            return Ok(Vec::new());
        }
        let entries = fs::read_dir(dir)
            .map_err(|e| TransportError::Io(format!("read_dir {}: {e}", dir.display())))?;
        let mut matches = Vec::new();
        for entry in entries {
            let entry = entry.map_err(|e| TransportError::Io(format!("dir entry: {e}")))?;
            if entry.file_name().to_string_lossy().contains(needle) {
                matches.push(entry.path());
            }
        }
        matches.sort();
        Ok(matches)
    }

    fn file_sha256_and_len(&self, path: &Path) -> Result<(String, u64), TransportError> {
        let mut file = File::open(path)
            .map_err(|e| TransportError::Io(format!("open {}: {e}", path.display())))?;
        let mut hasher = Sha256::new();
        let mut buf = [0u8; 65_536];
        let mut total = 0u64;
        loop {
            let n = file
                .read(&mut buf)
                .map_err(|e| TransportError::Io(format!("read {}: {e}", path.display())))?;
            if n == 0 {
                break;
            }
            if let Some(slice) = buf.get(..n) {
                hasher.update(slice);
            }
            total = total.saturating_add(n as u64);
        }
        Ok((to_hex(&hasher.finalize()), total))
    }

    fn read_file(&self, path: &Path) -> Result<Vec<u8>, TransportError> {
        fs::read(path).map_err(|e| TransportError::Io(format!("read {}: {e}", path.display())))
    }

    fn inspect_iface(&self, iface: &str) -> Result<IfaceSnapshot, TransportError> {
        let sys_dir = PathBuf::from("/sys/class/net").join(iface);
        if !sys_dir.exists() {
            return Ok(IfaceSnapshot {
                exists: false,
                is_up: false,
                ipv4_output: String::new(),
            });
        }
        let flags_str = fs::read_to_string(sys_dir.join("flags")).unwrap_or_default();
        let flags_val = u32::from_str_radix(flags_str.trim().trim_start_matches("0x"), 16).unwrap_or(0);
        let is_up = (flags_val & 0x1) != 0;

        let out = run_command_bounded(
            Path::new("ip"),
            &[
                OsString::from("-4"),
                OsString::from("addr"),
                OsString::from("show"),
                OsString::from("dev"),
                OsString::from(iface),
            ],
            Duration::from_secs(HOST_CMD_TIMEOUT_SECS),
            true,
        );
        let out = match out {
            Ok(o) => o,
            Err(TransportError::ExitStatus { stderr, .. })
                if stderr.contains("does not exist") || !sys_dir.exists() =>
            {
                return Ok(IfaceSnapshot {
                    exists: false,
                    is_up: false,
                    ipv4_output: String::new(),
                });
            }
            Err(e) => return Err(e),
        };
        if out.timed_out {
            return Err(TransportError::Timeout(format!("ip -4 addr show dev {iface}")));
        }
        Ok(IfaceSnapshot {
            exists: true,
            is_up,
            ipv4_output: String::from_utf8_lossy(&out.stdout).into_owned(),
        })
    }

    fn iface_set_link_up(&mut self, iface: &str) -> Result<(), TransportError> {
        let out = self.run_direct(
            "ip",
            &["link", "set", iface, "up"],
            Duration::from_secs(HOST_CMD_TIMEOUT_SECS),
        )?;
        if out.timed_out {
            return Err(TransportError::Timeout(format!("ip link set {iface} up")));
        }
        Ok(())
    }

    fn iface_set_link_down(&mut self, iface: &str) -> Result<(), TransportError> {
        let out = self.run_direct(
            "ip",
            &["link", "set", iface, "down"],
            Duration::from_secs(HOST_CMD_TIMEOUT_SECS),
        )?;
        if out.timed_out {
            return Err(TransportError::Timeout(format!("ip link set {iface} down")));
        }
        Ok(())
    }

    fn iface_add_ipv4(&mut self, iface: &str, cidr: &str) -> Result<(), TransportError> {
        let out = self.run_direct(
            "ip",
            &["addr", "add", cidr, "dev", iface],
            Duration::from_secs(HOST_CMD_TIMEOUT_SECS),
        )?;
        if out.timed_out {
            return Err(TransportError::Timeout(format!("ip addr add {cidr} dev {iface}")));
        }
        Ok(())
    }

    fn iface_del_ipv4(&mut self, iface: &str, cidr: &str) -> Result<(), TransportError> {
        let out = self.run_direct(
            "ip",
            &["addr", "del", cidr, "dev", iface],
            Duration::from_secs(HOST_CMD_TIMEOUT_SECS),
        )?;
        if out.timed_out {
            return Err(TransportError::Timeout(format!("ip addr del {cidr} dev {iface}")));
        }
        Ok(())
    }

    fn iface_route_get(&self, ip: &str) -> Result<String, TransportError> {
        let out = run_command_bounded(
            Path::new("ip"),
            &[OsString::from("route"), OsString::from("get"), OsString::from(ip)],
            Duration::from_secs(HOST_CMD_TIMEOUT_SECS),
            true,
        )?;
        if out.timed_out {
            return Err(TransportError::Timeout(format!("ip route get {ip}")));
        }
        Ok(String::from_utf8_lossy(&out.stdout).into_owned())
    }

    fn rtcwake_s3(&mut self, rtc_dev: &str, secs: u64) -> Result<String, TransportError> {
        let secs_s = secs.to_string();
        let timeout_secs = if secs == RTCWAKE_SLEEP_SECS {
            RECOVERY_RTCWAKE_TIMEOUT_SECS
        } else {
            secs.saturating_add(60)
        };
        let out = self.run_direct(
            "rtcwake",
            &["-m", "mem", "-s", &secs_s, "-d", rtc_dev],
            Duration::from_secs(timeout_secs),
        )?;
        if out.timed_out {
            return Err(TransportError::Timeout(format!("rtcwake -m mem -s {secs} -d {rtc_dev}")));
        }
        let mut combined = String::from_utf8_lossy(&out.stdout).into_owned();
        if !out.stderr.is_empty() {
            combined.push_str(&String::from_utf8_lossy(&out.stderr));
        }
        Ok(combined)
    }

    fn sleep(&self, dur: Duration, ignore_stop: bool) -> Result<(), TransportError> {
        let deadline = Instant::now() + dur;
        while Instant::now() < deadline {
            if !ignore_stop && stop_requested() {
                return Err(TransportError::Interrupted);
            }
            let rem = deadline.saturating_duration_since(Instant::now());
            std::thread::sleep(rem.min(Duration::from_millis(100)));
        }
        Ok(())
    }

    fn now(&self) -> Instant {
        Instant::now()
    }

    fn unix_ms(&self) -> u64 {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis() as u64)
            .unwrap_or(0)
    }
}
