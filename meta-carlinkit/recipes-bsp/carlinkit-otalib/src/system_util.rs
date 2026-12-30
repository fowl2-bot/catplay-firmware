use core::{cmp, time::Duration};

use heapless::{CString, Vec};

use crate::{
    modprobe_util::{ModprobeError, ModprobeUtil},
    nostd::SmallFd,
    println,
};

pub struct SystemUtil;

/// ENOENT means the path is already gone; EINVAL is Linux's error when a
/// privileged `umount2(2)` target is legitimately not a mount point.
fn umount_errno_is_tolerable(errno: libc::c_int) -> bool {
    errno == libc::ENOENT || errno == libc::EINVAL
}

/// A configfs UDC write of "\n" while the gadget is already unbound returns
/// ENODEV from kernel unregister_gadget(). Treat only that unbind operation
/// (and missing path) as already unbound; ordinary writes remain strict.
fn udc_unbind_errno_is_tolerable(errno: libc::c_int) -> bool {
    errno == libc::ENOENT || errno == libc::ENODEV
}

/// Upper bound for any forked userspace command launched during boot or
/// recovery. A hung init script must never leave the device with neither
/// CarPlay nor recovery USB while the watchdog is fed.
pub const DEFAULT_COMMAND_TIMEOUT: Duration = Duration::from_secs(5);

fn monotonic_ms() -> Option<u64> {
    let mut ts = core::mem::MaybeUninit::<libc::timespec>::uninit();
    if unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, ts.as_mut_ptr()) } != 0 {
        return None;
    }
    let ts = unsafe { ts.assume_init() };
    let secs = u64::try_from(ts.tv_sec).ok()?;
    let nanos = u64::try_from(ts.tv_nsec).ok()?;
    secs.checked_mul(1000)?.checked_add(nanos / 1_000_000)
}

#[cfg(test)]
mod umount_test_seam {
    use core::cell::Cell;

    std::thread_local! {
        static FORCED_ERRNO: Cell<Option<libc::c_int>> = const { Cell::new(None) };
    }

    pub fn force_errno(errno: Option<libc::c_int>) {
        FORCED_ERRNO.with(|slot| slot.set(errno));
    }

    pub fn take_errno() -> Option<libc::c_int> {
        FORCED_ERRNO.with(Cell::take)
    }
}

#[cfg(test)]
mod udc_unbind_test_seam {
    use core::cell::Cell;

    std::thread_local! {
        static FORCED_ERRNO: Cell<Option<libc::c_int>> = const { Cell::new(None) };
    }

    pub fn force_errno(errno: Option<libc::c_int>) {
        FORCED_ERRNO.with(|slot| slot.set(errno));
    }

    pub fn take_errno() -> Option<libc::c_int> {
        FORCED_ERRNO.with(Cell::take)
    }
}

pub struct ForkGuard {
    exit_code: libc::c_int,
}

impl ForkGuard {
    pub fn new(exit_code: libc::c_int) -> Self {
        Self { exit_code }
    }
}

impl Drop for ForkGuard {
    fn drop(&mut self) {
        unsafe { libc::_exit(self.exit_code) }
    }
}

impl SystemUtil {
    pub fn write_file(path: &str, value: &str) -> Result<(), &'static str> {
        let fd = SmallFd::open_writeonly_or_create(path)?;
        Self::write_all_to_fd(&fd, value.as_bytes())
    }

    /// Writes an existing file and treats ENOENT as already gone rather than
    /// creating a replacement. Used for configfs UDC unbind on partial trees.
    pub fn write_file_if_exists(path: &str, value: &str) -> Result<(), &'static str> {
        let Some(fd) = SmallFd::open_writeonly_if_exists(path)? else {
            return Ok(());
        };
        Self::write_all_to_fd(&fd, value.as_bytes())
    }

    /// Write the newline unbind value to a configfs UDC attribute, tolerating
    /// ENODEV from an already-unbound gadget (and ENOENT). Does not create a
    /// missing attribute and does not relax any other write path.
    pub fn write_udc_unbind(path: &str) -> Result<(), &'static str> {
        let Some(fd) = SmallFd::open_writeonly_if_exists(path)? else {
            return Ok(());
        };
        #[cfg(test)]
        if let Some(errno) = udc_unbind_test_seam::take_errno() {
            return if udc_unbind_errno_is_tolerable(errno) {
                Ok(())
            } else {
                Err("failed to write to fd")
            };
        }
        match fd.write(b"\n") {
            Ok(1) => Ok(()),
            Ok(0) => Err("failed to fully write to fd"),
            Ok(_) => Err("failed to fully write to fd"),
            Err(_) => {
                let errno = unsafe { *libc::__errno_location() };
                if udc_unbind_errno_is_tolerable(errno) {
                    Ok(())
                } else {
                    Err("failed to write to fd")
                }
            }
        }
    }

    fn write_all_to_fd(fd: &SmallFd, bytes: &[u8]) -> Result<(), &'static str> {
        let mut written = 0usize;
        while written < bytes.len() {
            let n = fd.write(&bytes[written..])?;
            if n == 0 {
                return Err("failed to fully write to fd");
            }
            written += n;
        }
        Ok(())
    }

    pub fn run_shell(command: &str) -> Result<(), &'static str> {
        Self::run_shell_timeout(command, DEFAULT_COMMAND_TIMEOUT)
    }

    pub fn run_shell_timeout(command: &str, timeout: Duration) -> Result<(), &'static str> {
        let pid = Self::spawn_shell(command)?;
        Self::wait_child_bounded(pid, timeout)
    }

    /// Fork `/bin/sh -c command` as an owned child in its own process group,
    /// with stdio on /dev/null and a fixed PATH/HOME environment, and return
    /// its pid without waiting. The caller must reap it (`try_reap_child`).
    pub fn spawn_shell(command: &str) -> Result<libc::pid_t, &'static str> {
        let mut cmd_c = CString::<256>::new();
        if cmd_c.extend_from_bytes(command.as_bytes()).is_err() {
            return Err("command too long");
        }

        let shell = c"/bin/sh";
        let dash_c = c"-c";
        let devnull = c"/dev/null";

        unsafe {
            let pid = libc::fork();
            if pid < 0 {
                return Err("fork failed");
            }

            if pid == 0 {
                let _ = libc::setpgid(0, 0);
                let fd = libc::open(devnull.as_ptr(), libc::O_RDWR);

                if fd >= 0 {
                    libc::dup2(fd, 0);
                    libc::dup2(fd, 1);
                    libc::dup2(fd, 2);

                    if fd > 2 {
                        libc::close(fd);
                    }
                }

                let argv = [
                    shell.as_ptr(),
                    dash_c.as_ptr(),
                    cmd_c.as_ptr(),
                    core::ptr::null(),
                ];

                let path = c"PATH=/usr/sbin:/usr/bin:/sbin:/bin";
                let home = c"HOME=/";
                let envp = [
                    path.as_ptr(),
                    home.as_ptr(),
                    core::ptr::null(),
                ];

                // Pass the PATH/HOME environment constructed above. A null
                // envp previously discarded it, so init scripts and their
                // subprocesses could run without the expected PATH.
                libc::execve(
                    shell.as_ptr() as *const _,
                    argv.as_ptr() as *const _,
                    envp.as_ptr() as *const _,
                );

                libc::_exit(127);
            }

            Ok(pid)
        }
    }

    /// Non-blocking reap of an owned child. `None` while it is still running;
    /// `Some(success)` once it has exited. ECHILD (already reaped, e.g. when
    /// SIGCHLD is SIG_IGN) counts as exited, since a running child would still
    /// be reported as a child with WNOHANG.
    pub fn try_reap_child(pid: libc::pid_t) -> Option<bool> {
        loop {
            let mut status: libc::c_int = 0;
            let ret = unsafe { libc::waitpid(pid, &mut status, libc::WNOHANG) };
            if ret == pid {
                return Some(libc::WIFEXITED(status) && libc::WEXITSTATUS(status) == 0);
            }
            if ret == 0 {
                return None;
            }
            let errno = unsafe { *libc::__errno_location() };
            if errno == libc::EINTR {
                continue;
            }
            return Some(false);
        }
    }

    /// SIGKILL an owned child and its process group (`spawn_shell` calls
    /// setpgid). The child must still be reaped with `try_reap_child`.
    pub fn kill_child_group(pid: libc::pid_t) {
        if pid <= 0 {
            return;
        }
        unsafe {
            libc::kill(-pid, libc::SIGKILL);
            libc::kill(pid, libc::SIGKILL);
        }
    }

    pub fn run_shell_with_env(
        command: &str,
        extra_env: &[(&str, &str)],
    ) -> Result<(), &'static str> {
        Self::run_shell_with_env_timeout(command, extra_env, DEFAULT_COMMAND_TIMEOUT)
    }

    pub fn run_shell_with_env_timeout(
        command: &str,
        extra_env: &[(&str, &str)],
        timeout: Duration,
    ) -> Result<(), &'static str> {
        let mut cmd_c = CString::<256>::new();
        if cmd_c.extend_from_bytes(command.as_bytes()).is_err() {
            return Err("command too long");
        }

        let mut env_strings = Vec::<CString<256>, 16>::new();
        for (key, value) in extra_env {
            let mut entry = heapless::String::<256>::new();
            entry
                .push_str(key)
                .map_err(|_| "environment variable too long")?;
            entry
                .push('=')
                .map_err(|_| "environment variable too long")?;
            entry
                .push_str(value)
                .map_err(|_| "environment variable too long")?;
            let mut c_entry = CString::<256>::new();
            c_entry
                .extend_from_bytes(entry.as_bytes())
                .map_err(|_| "environment variable too long")?;
            env_strings
                .push(c_entry)
                .map_err(|_| "too many environment variables")?;
        }

        let shell = c"/bin/sh";
        let dash_c = c"-c";
        let path = c"PATH=/usr/sbin:/usr/bin:/sbin:/bin";
        let home = c"HOME=/";
        let mut envp = Vec::<*const libc::c_char, 18>::new();
        envp.push(path.as_ptr())
            .map_err(|_| "too many environment variables")?;
        envp.push(home.as_ptr())
            .map_err(|_| "too many environment variables")?;
        for value in &env_strings {
            envp.push(value.as_ptr())
                .map_err(|_| "too many environment variables")?;
        }
        envp.push(core::ptr::null())
            .map_err(|_| "too many environment variables")?;

        unsafe {
            let pid = libc::fork();
            if pid < 0 {
                return Err("fork failed");
            }

            if pid == 0 {
                let _ = libc::setpgid(0, 0);
                let devnull = c"/dev/null";
                let fd = libc::open(devnull.as_ptr(), libc::O_RDWR);
                if fd >= 0 {
                    libc::dup2(fd, 0);
                    libc::dup2(fd, 1);
                    libc::dup2(fd, 2);
                    if fd > 2 {
                        libc::close(fd);
                    }
                }

                let argv = [
                    shell.as_ptr(),
                    dash_c.as_ptr(),
                    cmd_c.as_ptr(),
                    core::ptr::null(),
                ];
                libc::execve(
                    shell.as_ptr() as *const _,
                    argv.as_ptr() as *const _,
                    envp.as_ptr() as *const _,
                );
                libc::_exit(127);
            }

            SystemUtil::wait_child_bounded(pid, timeout)
        }
    }

    pub fn exec(path: &str, args: &[&str]) -> Result<(), &'static str> {
        let path_c = Self::to_cstring::<256>(path)?;
        let mut args_c = Vec::<CString<256>, 16>::new();
        for arg in args {
            args_c.push(Self::to_cstring::<256>(arg)?).map_err(|_| "too many arguments")?;
        }

        let mut argv = Vec::<*const libc::c_char, 18>::new();
        argv.push(path_c.as_ptr()).map_err(|_| "too many arguments")?;
        for arg in &args_c {
            argv.push(arg.as_ptr()).map_err(|_| "too many arguments")?;
        }
        argv.push(core::ptr::null()).map_err(|_| "too many arguments")?;

        unsafe {
            let pid = libc::fork();
            if pid < 0 {
                return Err("fork failed");
            }

            if pid == 0 {
                let _ = libc::setpgid(0, 0);
                let path = c"PATH=/usr/sbin:/usr/bin:/sbin:/bin";
                let home = c"HOME=/";
                let envp = [path.as_ptr(), home.as_ptr(), core::ptr::null()];
                libc::execve(path_c.as_ptr() as *const _, argv.as_ptr() as *const _, envp.as_ptr() as *const _);
                libc::_exit(127);
            }

            SystemUtil::wait_child_bounded(pid, DEFAULT_COMMAND_TIMEOUT)
        }
    }

    fn wait_child_bounded(pid: libc::pid_t, timeout: Duration) -> Result<(), &'static str> {
        let start = monotonic_ms().ok_or("time failed")?;
        let timeout_ms = u64::try_from(timeout.as_millis()).unwrap_or(u64::MAX);
        loop {
            let mut status: libc::c_int = 0;
            let ret = unsafe { libc::waitpid(pid, &mut status, libc::WNOHANG) };
            if ret == pid {
                if libc::WIFEXITED(status) && libc::WEXITSTATUS(status) == 0 {
                    return Ok(());
                }
                return Err("command failed");
            }
            if ret < 0 {
                let errno = unsafe { *libc::__errno_location() };
                if errno == libc::EINTR {
                    continue;
                }
                return Err("waitpid failed");
            }
            let now = monotonic_ms().ok_or("time failed")?;
            if now.saturating_sub(start) >= timeout_ms {
                // Terminate the child (and its process group if setpgid won)
                // then make a short bounded reap attempt; never wait forever.
                unsafe {
                    libc::kill(pid, libc::SIGKILL);
                    libc::kill(-pid, libc::SIGKILL);
                }
                for _ in 0..20 {
                    let mut status: libc::c_int = 0;
                    let r = unsafe { libc::waitpid(pid, &mut status, libc::WNOHANG) };
                    if r == pid || r < 0 {
                        break;
                    }
                    Self::sleep(Duration::from_millis(10));
                }
                return Err("command timed out");
            }
            Self::sleep(Duration::from_millis(10));
        }
    }

    pub fn mkdir_if_missing(path: &str) -> Result<(), &'static str> {
        let c_path = Self::to_cstring::<256>(path)?;
        let ret = unsafe { libc::mkdir(c_path.as_ptr(), libc::S_IRWXU) };
        if ret == 0 {
            return Ok(());
        }

        let errno = unsafe { *libc::__errno_location() };
        if errno == libc::EEXIST { Ok(()) } else { Err("mkdir failed") }
    }

    pub fn path_exists(path: &str) -> Result<bool, &'static str> {
        let c_path = Self::to_cstring::<256>(path)?;
        let ret = unsafe { libc::access(c_path.as_ptr(), libc::F_OK) };
        Ok(ret == 0)
    }

    pub fn ensure_symlink(target: &str, linkpath: &str) -> Result<(), &'static str> {
        Self::unlink_if_exists(linkpath)?;

        let c_target = Self::to_cstring::<256>(target)?;
        let c_link = Self::to_cstring::<256>(linkpath)?;
        let ret = unsafe { libc::symlink(c_target.as_ptr(), c_link.as_ptr()) };
        if ret < 0 {
            return Err("symlink failed");
        }

        Ok(())
    }

    pub fn read_file<const N: usize>(path: &str) -> Result<heapless::String<N>, &'static str> {
        let fd = SmallFd::open_readonly(path)?;
        let mut bytes = [0u8; 256];
        let mut len = 0usize;
        loop {
            if len >= bytes.len() {
                return Err("file too long");
            }
            let n = fd.read(&mut bytes[len..])?;
            if n == 0 {
                break;
            }
            len += n;
        }
        let text = core::str::from_utf8(&bytes[..len]).map_err(|_| "file is not utf8")?;
        let mut out = heapless::String::new();
        out.push_str(text).map_err(|_| "file content too long")?;
        Ok(out)
    }

    pub fn read_file_bytes(path: &str, buf: &mut [u8]) -> Result<usize, &'static str> {
        let fd = SmallFd::open_readonly(path)?;
        let mut len = 0usize;
        loop {
            if len >= buf.len() {
                return Err("file too long");
            }
            let n = fd.read(&mut buf[len..])?;
            if n == 0 {
                return Ok(len);
            }
            len += n;
        }
    }

    /// Parse the state byte from `/proc/<pid>/stat` (`pid (comm) S ...`).
    pub fn proc_stat_state(stat: &[u8]) -> Option<u8> {
        let text = core::str::from_utf8(stat).ok()?;
        let close = text.rfind(')')?;
        text.get(close + 1..)?.trim_start().as_bytes().first().copied()
    }

    pub fn proc_stat_is_live(state: u8) -> bool {
        !matches!(state, b'Z' | b'X' | b'x')
    }

    fn proc_file_path(proc_root: &str, pid: i32, file: &str) -> Result<heapless::String<128>, &'static str> {
        let mut path = heapless::String::<128>::new();
        use core::fmt::Write;
        write!(&mut path, "{proc_root}/{pid}/{file}").map_err(|_| "proc path too long")?;
        Ok(path)
    }

    /// `Some(live)` when `/proc/<pid>/stat` was read, `None` on read failure.
    pub fn proc_pid_is_live(proc_root: &str, pid: i32) -> Option<bool> {
        let path = Self::proc_file_path(proc_root, pid, "stat").ok()?;
        let mut buf = [0u8; 512];
        let n = Self::read_file_bytes(path.as_str(), &mut buf).ok()?;
        let state = Self::proc_stat_state(&buf[..n])?;
        Some(Self::proc_stat_is_live(state))
    }

    pub fn proc_pid_cmdline_matches(
        proc_root: &str,
        pid: i32,
        pred: impl Fn(&[u8]) -> bool,
    ) -> bool {
        let Ok(path) = Self::proc_file_path(proc_root, pid, "cmdline") else {
            return false;
        };
        let mut buf = [0u8; 512];
        let Ok(n) = Self::read_file_bytes(path.as_str(), &mut buf) else {
            return false;
        };
        pred(&buf[..n])
    }

    fn proc_cmdline_first(cmdline: &[u8]) -> Option<&str> {
        let text = core::str::from_utf8(cmdline).ok()?;
        let first = text.split('\0').next()?;
        (!first.is_empty()).then_some(first)
    }

    pub fn proc_cmdline_first_basename_is(cmdline: &[u8], name: &str) -> bool {
        let Some(first) = Self::proc_cmdline_first(cmdline) else {
            return false;
        };
        first.rsplit('/').next() == Some(name)
    }

    pub fn proc_cmdline_has_flag_value(cmdline: &[u8], flag: &str, value: &str) -> bool {
        let Ok(text) = core::str::from_utf8(cmdline) else {
            return false;
        };
        let mut args = text.split('\0');
        while let Some(arg) = args.next() {
            if arg == flag {
                return args.next() == Some(value);
            }
        }
        false
    }

    pub fn proc_cmdline_is_dropbear(cmdline: &[u8], iface: &str) -> bool {
        Self::proc_cmdline_first_basename_is(cmdline, "dropbear")
            && Self::proc_cmdline_has_flag_value(cmdline, "-l", iface)
            && Self::proc_cmdline_has_flag_value(cmdline, "-P", "/var/run/dropbear.pid")
    }

    pub fn proc_cmdline_is_catplay(cmdline: &[u8]) -> bool {
        Self::proc_cmdline_first_basename_is(cmdline, "catplay_c2a")
    }

    pub fn proc_cmdline_is_hostapd(cmdline: &[u8]) -> bool {
        Self::proc_cmdline_first_basename_is(cmdline, "hostapd")
    }

    /// Scan `/proc/<pid>/comm` and the live state; invokes `visit` for each
    /// live matching PID. Read/open failures for `/proc` fail closed.
    fn proc_visit_comm(
        proc_root: &str,
        comm: &str,
        mut visit: impl FnMut(libc::pid_t),
    ) -> Result<usize, &'static str> {
        let mut c_root = CString::<256>::new();
        c_root
            .extend_from_bytes(proc_root.as_bytes())
            .map_err(|_| "proc root too long")?;
        let dir = unsafe { libc::opendir(c_root.as_ptr()) };
        if dir.is_null() {
            return Err("cannot open proc");
        }
        let mut count = 0usize;
        loop {
            let entry = unsafe { libc::readdir(dir) };
            if entry.is_null() {
                break;
            }
            let name = unsafe { core::ffi::CStr::from_ptr((*entry).d_name.as_ptr()) };
            let Ok(name) = name.to_str() else { continue };
            if name.is_empty() || !name.bytes().all(|b| b.is_ascii_digit()) {
                continue;
            }
            let Ok(pid) = name.parse::<i32>() else { continue };
            let Ok(path) = Self::proc_file_path(proc_root, pid, "comm") else {
                unsafe { libc::closedir(dir) };
                return Err("proc path too long");
            };
            let mut buf = [0u8; 32];
            let Ok(n) = Self::read_file_bytes(path.as_str(), &mut buf) else {
                continue;
            };
            let Ok(text) = core::str::from_utf8(&buf[..n]) else {
                continue;
            };
            if text.trim() != comm {
                continue;
            }
            match Self::proc_pid_is_live(proc_root, pid) {
                Some(true) => {}
                Some(false) => continue,
                None => {
                    // Process may exit between comm and stat reads.
                    let Ok(stat_path) = Self::proc_file_path(proc_root, pid, "stat") else {
                        unsafe { libc::closedir(dir) };
                        return Err("proc path too long");
                    };
                    if !Self::path_exists(stat_path.as_str()).unwrap_or(false) {
                        continue;
                    }
                    unsafe { libc::closedir(dir) };
                    return Err("cannot read proc stat");
                }
            }
            visit(pid);
            count += 1;
        }
        unsafe { libc::closedir(dir) };
        Ok(count)
    }

    pub fn proc_count_comm(proc_root: &str, comm: &str) -> Result<usize, &'static str> {
        Self::proc_visit_comm(proc_root, comm, |_| {})
    }

    pub fn proc_signal_comm(
        proc_root: &str,
        comm: &str,
        signal: libc::c_int,
    ) -> Result<usize, &'static str> {
        Self::proc_visit_comm(proc_root, comm, |pid| unsafe {
            libc::kill(pid, signal);
        })
    }

    /// Scan `/proc/<pid>/comm` and the live state; returns live matching PIDs.
    /// Returns an error when more than `out.len()` live matches exist.
    pub fn proc_pids_for_comm(
        proc_root: &str,
        comm: &str,
        out: &mut [libc::pid_t],
    ) -> Result<usize, &'static str> {
        let mut count = 0usize;
        let total = Self::proc_visit_comm(proc_root, comm, |pid| {
            if count < out.len() {
                out[count] = pid;
            }
            count += 1;
        })?;
        if total > out.len() {
            return Err("too many matching processes");
        }
        Ok(total)
    }

    fn proc_net_listen_inode(
        line: &str,
        port_hex: &str,
    ) -> Result<Option<u64>, &'static str> {
        let mut local = "";
        let mut state = "";
        let mut inode = "";
        let mut field_idx = 0usize;
        for field in line.split_ascii_whitespace() {
            match field_idx {
                1 => local = field,
                3 => state = field,
                9 => inode = field,
                _ => {}
            }
            field_idx += 1;
        }
        if field_idx < 10 {
            return Ok(None);
        }
        let Some((_, port)) = local.rsplit_once(':') else {
            return Ok(None);
        };
        if !port.eq_ignore_ascii_case(port_hex) || state != "0A" {
            return Ok(None);
        }
        let inode: u64 = inode.parse().map_err(|_| "invalid socket inode")?;
        Ok(Some(inode))
    }

    /// Parse LISTEN socket inodes for one local port from `/proc/net/tcp{,6}`.
    pub fn proc_net_listen_inodes(
        text: &str,
        port_hex: &str,
        out: &mut [u64],
    ) -> Result<usize, &'static str> {
        let mut count = 0usize;
        for (line_idx, line) in text.lines().enumerate() {
            if line_idx == 0 || line.trim().is_empty() {
                continue;
            }
            if let Some(inode) = Self::proc_net_listen_inode(line, port_hex)? {
                if count < out.len() {
                    out[count] = inode;
                }
                count += 1;
            }
        }
        if count > out.len() {
            return Err("too many listener inodes");
        }
        Ok(count)
    }

    /// Stream `/proc/net/tcp{,6}` line-by-line with carry-over so large tables
    /// never silently drop the whole listener list.
    pub fn proc_net_listen_inodes_file(
        path: &str,
        port_hex: &str,
        out: &mut [u64],
    ) -> Result<usize, &'static str> {
        let fd = SmallFd::open_readonly(path)?;
        let mut chunk = [0u8; 512];
        let mut carry = [0u8; 512];
        let mut carry_len = 0usize;
        let mut first_line = true;
        let mut count = 0usize;
        let mut process_line = |line_bytes: &[u8], first: &mut bool| -> Result<(), &'static str> {
            let line = core::str::from_utf8(line_bytes).map_err(|_| "invalid proc net line")?;
            if *first {
                *first = false;
                return Ok(());
            }
            if line.trim().is_empty() {
                return Ok(());
            }
            if let Some(inode) = Self::proc_net_listen_inode(line, port_hex)? {
                if count < out.len() {
                    out[count] = inode;
                }
                count += 1;
            }
            Ok(())
        };
        loop {
            let n = fd.read(&mut chunk)?;
            if n == 0 {
                break;
            }
            let mut start = 0usize;
            for idx in 0..n {
                if chunk[idx] != b'\n' {
                    continue;
                }
                let segment = &chunk[start..idx];
                if carry_len + segment.len() > carry.len() {
                    return Err("proc net line too long");
                }
                carry[carry_len..carry_len + segment.len()].copy_from_slice(segment);
                let line_len = carry_len + segment.len();
                process_line(&carry[..line_len], &mut first_line)?;
                carry_len = 0;
                start = idx + 1;
            }
            let remainder = &chunk[start..n];
            if carry_len + remainder.len() > carry.len() {
                return Err("proc net line too long");
            }
            carry[carry_len..carry_len + remainder.len()].copy_from_slice(remainder);
            carry_len += remainder.len();
        }
        if carry_len > 0 {
            process_line(&carry[..carry_len], &mut first_line)?;
        }
        if count > out.len() {
            return Err("too many listener inodes");
        }
        Ok(count)
    }

    /// Does a `/proc/<pid>/fd` directory own every given socket inode?
    /// Extra fds to the same socket are fine; any missing inode fails closed.
    pub fn proc_dir_owns_socket_inodes(
        dir_path: &str,
        inodes: &[u64],
    ) -> Result<bool, &'static str> {
        if inodes.is_empty() {
            return Ok(false);
        }
        if inodes.len() > 16 {
            return Err("too many listener inodes");
        }
        let mut seen = [false; 16];
        let mut c_dir = CString::<256>::new();
        c_dir
            .extend_from_bytes(dir_path.as_bytes())
            .map_err(|_| "fd dir path too long")?;
        let dir = unsafe { libc::opendir(c_dir.as_ptr()) };
        if dir.is_null() {
            return Err("cannot open fd dir");
        }
        loop {
            let entry = unsafe { libc::readdir(dir) };
            if entry.is_null() {
                break;
            }
            let name = unsafe { core::ffi::CStr::from_ptr((*entry).d_name.as_ptr()) };
            let Ok(name) = name.to_str() else { continue };
            if name == "." || name == ".." || name.is_empty() {
                continue;
            }
            let mut path = heapless::String::<256>::new();
            use core::fmt::Write;
            if write!(&mut path, "{dir_path}/{name}").is_err() {
                unsafe { libc::closedir(dir) };
                return Err("fd path too long");
            }
            let mut c_path = CString::<256>::new();
            if c_path.extend_from_bytes(path.as_bytes()).is_err() {
                unsafe { libc::closedir(dir) };
                return Err("fd path too long");
            }
            let mut target = [0u8; 64];
            let n = unsafe {
                libc::readlink(
                    c_path.as_ptr(),
                    target.as_mut_ptr().cast(),
                    target.len(),
                )
            };
            if n <= 0 {
                continue;
            }
            let target = &target[..n as usize];
            if let Some(rest) = target.strip_prefix(b"socket:[")
                && let Some(digits) = rest.strip_suffix(b"]")
                && let Ok(text) = core::str::from_utf8(digits)
                && let Ok(inode) = text.parse::<u64>()
                && let Some(idx) = inodes.iter().position(|value| *value == inode)
            {
                seen[idx] = true;
            }
        }
        unsafe { libc::closedir(dir) };
        Ok(inodes.iter().enumerate().all(|(idx, _)| seen[idx]))
    }

    pub fn unlink_if_exists(path: &str) -> Result<(), &'static str> {
        let c_path = Self::to_cstring::<256>(path)?;
        let ret = unsafe { libc::unlink(c_path.as_ptr()) };
        if ret == 0 {
            return Ok(());
        }

        let errno = unsafe { *libc::__errno_location() };
        if errno == libc::ENOENT { Ok(()) } else { Err("unlink failed") }
    }

    pub fn rmdir_if_exists(path: &str) -> Result<(), &'static str> {
        let c_path = Self::to_cstring::<256>(path)?;
        let ret = unsafe { libc::rmdir(c_path.as_ptr()) };
        if ret == 0 {
            return Ok(());
        }

        let errno = unsafe { *libc::__errno_location() };
        if errno == libc::ENOENT { Ok(()) } else { Err("rmdir failed") }
    }

    pub fn path_umount(path: &str) -> Result<(), &'static str> {
        let c_path = Self::to_cstring::<256>(path)?;
        #[cfg(test)]
        if let Some(errno) = umount_test_seam::take_errno() {
            return if umount_errno_is_tolerable(errno) {
                Ok(())
            } else {
                Err("umount failed")
            };
        }
        let ret = unsafe { libc::umount2(c_path.as_ptr(), 0) };
        if ret == 0 {
            return Ok(());
        }
        let errno = unsafe { *libc::__errno_location() };
        if umount_errno_is_tolerable(errno) {
            Ok(())
        } else {
            Err("umount failed")
        }
    }

    pub fn mount_bind(source: &str, target: &str) -> Result<(), &'static str> {
        let c_source = Self::to_cstring::<256>(source)?;
        let c_target = Self::to_cstring::<256>(target)?;
        let ret = unsafe {
            libc::mount(
                c_source.as_ptr(),
                c_target.as_ptr(),
                core::ptr::null(),
                libc::MS_BIND,
                core::ptr::null(),
            )
        };

        if ret == 0 {
            Ok(())
        } else {
            Err("bind mount failed")
        }
    }

    fn to_cstring<const N: usize>(s: &str) -> Result<CString<N>, &'static str> {
        let mut c = CString::<N>::new();
        if c.extend_from_bytes(s.as_bytes()).is_err() {
            return Err("path too long");
        }
        Ok(c)
    }

    pub fn modprobe(module: &str) -> Result<(), ModprobeError> {
        ModprobeUtil::modprobe(module)
    }

    pub fn modprobe_with_params(module: &str, params: &str) -> Result<(), ModprobeError> {
        ModprobeUtil::modprobe_with_params(module, params)
    }

    pub fn wait_file(path: &str, timeout_secs: u32) -> Result<(), &'static str> {
        let start_time = unsafe { libc::time(core::ptr::null_mut()) };
        if start_time < 0 {
            return Err("time failed");
        }

        println!("Waiting for file: {path}");

        loop {
            if Self::path_exists(path)? {
                println!("File arrived: {path}");
                return Ok(());
            }

            if timeout_secs > 0 {
                let now = unsafe { libc::time(core::ptr::null_mut()) };
                if now < 0 {
                    return Err("time failed");
                }

                let elapsed = now - start_time;
                if elapsed >= timeout_secs as libc::time_t {
                    println!("Timed out waiting for: {path}");
                    return Err("wait_file timeout");
                }
            }

            Self::sleep(Duration::from_millis(50));
        }
    }

    #[allow(clippy::field_reassign_with_default)]
    pub fn sleep(duration: Duration) {
        let ms = cmp::min(duration.as_millis(), libc::c_int::MAX as u128) as libc::c_int;
        unsafe {
            libc::poll(core::ptr::null_mut(), 0, ms);
        }
    }

    /// Perform fork; returns true for child and false for parent.
    /// Fork failure is logged and reported as non-child instead of panicking
    /// the boot/recovery process.
    pub fn fork() -> bool {
        let pid = unsafe { libc::fork() };
        match pid {
            0 => true,
            n if n > 0 => false,
            _ => {
                println!("fork failed: {}", unsafe { *libc::__errno_location() });
                false
            }
        }
    }

    /// Perform fork; returns `Ok(Some(guard))` in child, `Ok(None)` in
    /// parent, and `Err(errno)` when fork failed (no child exists). Dropping
    /// the guard exits the child process to avoid falling back into PID1 boot
    /// flow.<br>Never panics.
    pub fn fork_guard_checked() -> Result<Option<ForkGuard>, libc::c_int> {
        let pid = unsafe { libc::fork() };
        match pid {
            0 => Ok(Some(ForkGuard::new(0))),
            n if n > 0 => Ok(None),
            _ => Err(unsafe { *libc::__errno_location() }),
        }
    }

    /// Perform fork; returns a guard in child and None in parent (and on
    /// failure). Dropping the guard exits the child process to avoid falling
    /// back into PID1 boot flow. Never panics: a failed optional fork must not
    /// abort boot and skip recovery.
    pub fn fork_guard() -> Option<ForkGuard> {
        match Self::fork_guard_checked() {
            Ok(guard) => guard,
            Err(errno) => {
                println!("fork_guard failed: {errno}");
                None
            }
        }
    }

    pub fn readahead(p: &str) -> bool {
        let fd = SmallFd::open_readonly(p);
        if let Ok(fd) = fd
            && let Ok(stat) = fd.stat()
        {
            unsafe { libc::posix_fadvise(fd.raw_fd(), 0, 0, libc::POSIX_FADV_WILLNEED) };
            let chunk: i64 = 1 << 20;
            let mut off: i64 = 0;
            while off < stat.st_size {
                let len = cmp::min(chunk, stat.st_size - off);
                unsafe { libc::syscall(libc::SYS_readahead as _, fd.raw_fd(), off, len) };
                off += len;
            }
            true
        } else {
            false
        }
    }

    pub fn set_sched_idle() {
        let mut sp: libc::sched_param = unsafe { core::mem::zeroed() };
        sp.sched_priority = 0;
        unsafe { libc::sched_setscheduler(0, libc::SCHED_IDLE, &sp) };
        let _ = unsafe { libc::setpriority(libc::PRIO_PROCESS, 0, 19) };
    }

    pub fn getpid() -> libc::pid_t {
        unsafe { libc::getpid() }
    }
}

#[cfg(test)]
mod runtime_startup_environment_tests {
    use super::{SystemUtil, monotonic_ms, umount_errno_is_tolerable};
    use core::time::Duration;

    #[test]
    fn shell_init_scripts_receive_minimal_path_and_home() {
        assert_eq!(SystemUtil::run_shell(r#"test "$HOME" = / && test "$PATH" = /usr/sbin:/usr/bin:/sbin:/bin"#), Ok(()));
    }

    #[test]
    fn direct_exec_child_receives_minimal_environment() {
        assert_eq!(SystemUtil::exec("/bin/sh", &["-c", r#"test "$HOME" = / && test "$PATH" = /usr/sbin:/usr/bin:/sbin:/bin"#]), Ok(()));
    }

    #[test]
    fn shell_child_nonzero_status_is_propagated() {
        assert_eq!(SystemUtil::run_shell("exit 7"), Err("command failed"));
    }

    #[test]
    fn read_file_reads_bytes_and_enforces_capacity_bounds() {
        let path = format!("/tmp/carlinkit-read-file-{}.txt", std::process::id());
        std::fs::write(&path, "usb1\n").unwrap();
        let text = SystemUtil::read_file::<16>(&path).unwrap();
        assert_eq!(text.as_str(), "usb1\n");
        assert!(SystemUtil::read_file::<3>(&path).is_err());
        std::fs::write(&path, "x".repeat(300)).unwrap();
        assert!(SystemUtil::read_file::<512>(&path).is_err());
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn shell_with_env_timeout_bounds_hanging_commands() {
        let start = std::time::Instant::now();
        let result = SystemUtil::run_shell_with_env_timeout(
            "sleep 30",
            &[("C2A_TEST", "1")],
            Duration::from_millis(120),
        );
        assert_eq!(result, Err("command timed out"));
        assert!(start.elapsed() < std::time::Duration::from_secs(2));
    }

    #[test]
    fn proc_liveness_rejects_zombies_and_identity_checks_interface() {
        let base = format!("/tmp/carlinkit-proc-fixture-{}", std::process::id());
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir(&base).unwrap();
        let live_dir = format!("{base}/101");
        let zombie_dir = format!("{base}/202");
        std::fs::create_dir(&live_dir).unwrap();
        std::fs::create_dir(&zombie_dir).unwrap();
        std::fs::write(format!("{live_dir}/comm"), "dropbear\n").unwrap();
        std::fs::write(format!("{live_dir}/stat"), "101 (dropbear) S 1 1 1 0 -1\n").unwrap();
        std::fs::write(
            format!("{live_dir}/cmdline"),
            b"/usr/sbin/dropbear\0-P\0/var/run/dropbear.pid\0-r\0/key\0-p\022\0-B\0-l\0usb1\0",
        )
        .unwrap();
        std::fs::write(format!("{zombie_dir}/comm"), "hostapd\n").unwrap();
        std::fs::write(format!("{zombie_dir}/stat"), "202 (hostapd) Z 1 1 1 0 -1\n").unwrap();
        std::fs::write(format!("{zombie_dir}/cmdline"), b"/usr/sbin/hostapd\0/etc/hostapd.conf\0").unwrap();

        assert_eq!(SystemUtil::proc_pid_is_live(&base, 101), Some(true));
        assert_eq!(SystemUtil::proc_pid_is_live(&base, 202), Some(false));
        let mut pids = [0i32; 4];
        assert_eq!(SystemUtil::proc_pids_for_comm(&base, "dropbear", &mut pids), Ok(1));
        assert_eq!(pids[0], 101);
        assert_eq!(SystemUtil::proc_pids_for_comm(&base, "hostapd", &mut pids), Ok(0));
        assert!(SystemUtil::proc_pid_cmdline_matches(&base, 101, |c| {
            SystemUtil::proc_cmdline_is_dropbear(c, "usb1")
        }));
        assert!(!SystemUtil::proc_pid_cmdline_matches(&base, 101, |c| {
            SystemUtil::proc_cmdline_is_dropbear(c, "wlan0")
        }));
        // Reused PID whose cmdline is a shell wrapper is not catplay_c2a.
        assert!(!SystemUtil::proc_cmdline_is_catplay(b"/bin/sh\0-c\0/usr/bin/catplay_c2a\0"));
        assert!(SystemUtil::proc_cmdline_is_catplay(b"/usr/bin/catplay_c2a\0--arg\0"));
        assert!(!SystemUtil::proc_cmdline_is_hostapd(b"vi\0/etc/hostapd.conf\0"));
        assert!(SystemUtil::proc_cmdline_is_hostapd(b"/usr/sbin/hostapd\0/etc/hostapd.conf\0"));
        // Unreadable proc root fails closed (cannot confirm no dropbear).
        assert!(SystemUtil::proc_pids_for_comm("/nonexistent-proc-root", "dropbear", &mut pids).is_err());
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn proc_net_listener_inode_matches_only_owning_pid_fds() {
        let tcp = "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
            .to_string()
            + "   0: 00000000:0016 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 4242 1 0 100 0 0 10 0\n"
            + "   1: 00000000:0016 00000000:0000 01 00000000:00000000 00:00000000 00000000     0        0 9999 1 0 100 0 0 10 0\n"
            + "   2: 00000000:1234 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 5252 1 0 100 0 0 10 0\n";
        let mut inodes = [0u64; 4];
        assert_eq!(SystemUtil::proc_net_listen_inodes(&tcp, "0016", &mut inodes), Ok(1));
        assert_eq!(inodes[0], 4242);
        let base = format!("/tmp/carlinkit-fd-fixture-{}", std::process::id());
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir(&base).unwrap();
        std::os::unix::fs::symlink("socket:[1111]", format!("{base}/3")).unwrap();
        std::os::unix::fs::symlink("pipe:[4242]", format!("{base}/4")).unwrap();
        assert_eq!(SystemUtil::proc_dir_owns_socket_inodes(&base, &[4242]), Ok(false));
        std::os::unix::fs::symlink("socket:[4242]", format!("{base}/5")).unwrap();
        assert_eq!(SystemUtil::proc_dir_owns_socket_inodes(&base, &[4242]), Ok(true));
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn proc_listener_table_streams_large_files_with_listener_last() {
        let path = format!("/tmp/carlinkit-net-tcp-{}", std::process::id());
        let mut table = String::from(
            "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n",
        );
        for i in 0..60u32 {
            table.push_str(&format!(
                "{i:4}: 00000000:{:04X} 00000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 {} 1 0 100 0 0 10 0\n",
                20000 + (i % 1000),
                1000 + i
            ));
        }
        table.push_str("  99: 00000000:0016 00000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 4242 1 0 100 0 0 10 0\n");
        assert!(table.len() > 2048, "table must exceed old fixed buffer: {}", table.len());
        std::fs::write(&path, table).unwrap();
        let mut inodes = [0u64; 4];
        assert_eq!(
            SystemUtil::proc_net_listen_inodes_file(&path, "0016", &mut inodes),
            Ok(1)
        );
        assert_eq!(inodes[0], 4242);
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn proc_count_handles_more_than_eight_and_all_inode_ownership() {
        let base = format!("/tmp/carlinkit-proc-many-{}", std::process::id());
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir(&base).unwrap();
        for pid in 1000..1012 {
            let dir = format!("{base}/{pid}");
            std::fs::create_dir(&dir).unwrap();
            std::fs::write(format!("{dir}/comm"), "dropbear\n").unwrap();
            std::fs::write(format!("{dir}/stat"), format!("{pid} (dropbear) S 1 1 1 0 -1\n")).unwrap();
        }
        assert_eq!(SystemUtil::proc_count_comm(&base, "dropbear"), Ok(12));
        let mut small = [0i32; 8];
        assert!(SystemUtil::proc_pids_for_comm(&base, "dropbear", &mut small).is_err());
        let _ = std::fs::remove_dir_all(&base);

        let fd_base = format!("/tmp/carlinkit-fd-all-{}", std::process::id());
        let _ = std::fs::remove_dir_all(&fd_base);
        std::fs::create_dir(&fd_base).unwrap();
        std::os::unix::fs::symlink("socket:[11]", format!("{fd_base}/3")).unwrap();
        std::os::unix::fs::symlink("socket:[22]", format!("{fd_base}/4")).unwrap();
        assert_eq!(SystemUtil::proc_dir_owns_socket_inodes(&fd_base, &[11, 22]), Ok(true));
        assert_eq!(SystemUtil::proc_dir_owns_socket_inodes(&fd_base, &[11, 33]), Ok(false));
        let _ = std::fs::remove_dir_all(&fd_base);
    }

    #[test]
    fn write_file_if_exists_tolerates_missing_without_creating() {
        let base = format!("/tmp/carlinkit-write-if-exists-{}", std::process::id());
        let existing = format!("{base}.existing");
        let missing = format!("{base}.missing");
        let _ = std::fs::remove_file(&existing);
        let _ = std::fs::remove_file(&missing);

        SystemUtil::write_file_if_exists(&existing, "ignored").unwrap();
        assert!(!std::path::Path::new(&existing).exists());
        std::fs::write(&existing, "").unwrap();
        SystemUtil::write_file_if_exists(&existing, "usb1\n").unwrap();
        assert_eq!(std::fs::read_to_string(&existing).unwrap(), "usb1\n");
        assert!(!std::path::Path::new(&missing).exists());
        let _ = std::fs::remove_file(&existing);
    }

    #[test]
    fn udc_unbind_tolerates_enodev_and_enoent_only_there() {
        use super::udc_unbind_errno_is_tolerable;
        assert!(udc_unbind_errno_is_tolerable(libc::ENOENT));
        assert!(udc_unbind_errno_is_tolerable(libc::ENODEV));
        for errno in [libc::EINVAL, libc::EPERM, libc::EACCES, libc::EBUSY, libc::ENOMEM, libc::EIO] {
            assert!(!udc_unbind_errno_is_tolerable(errno), "errno {errno} must not be tolerated");
        }

        let base = format!("/tmp/carlinkit-udc-unbind-{}", std::process::id());
        let existing = format!("{base}.existing");
        let missing = format!("{base}.missing");
        let _ = std::fs::remove_file(&existing);
        let _ = std::fs::remove_file(&missing);

        // Missing path is already unbound and not created.
        assert_eq!(SystemUtil::write_udc_unbind(&missing), Ok(()));
        assert!(!std::path::Path::new(&missing).exists());

        // Existing path still gets the newline unbind value.
        std::fs::write(&existing, "").unwrap();
        assert_eq!(SystemUtil::write_udc_unbind(&existing), Ok(()));
        assert_eq!(std::fs::read(&existing).unwrap(), b"\n");

        // Ordinary writes must stay strict: /dev/full is not ENODEV.
        if std::path::Path::new("/dev/full").exists() {
            assert!(SystemUtil::write_file_if_exists("/dev/full", "\n").is_err());
            let errno = std::fs::OpenOptions::new()
                .write(true)
                .open("/dev/full")
                .and_then(|mut f| {
                    use std::io::Write;
                    f.write_all(b"\n")
                })
                .unwrap_err()
                .raw_os_error();
            assert_eq!(errno, Some(libc::ENOSPC));
            assert!(SystemUtil::write_udc_unbind("/dev/full").is_err());
        }
        let _ = std::fs::remove_file(&existing);

        use super::udc_unbind_test_seam;
        udc_unbind_test_seam::force_errno(Some(libc::ENODEV));
        let path = format!("{base}.seam");
        std::fs::write(&path, "x").unwrap();
        assert_eq!(SystemUtil::write_udc_unbind(&path), Ok(()));
        udc_unbind_test_seam::force_errno(Some(libc::EINVAL));
        assert_eq!(SystemUtil::write_udc_unbind(&path), Err("failed to write to fd"));
        udc_unbind_test_seam::force_errno(None);
        assert_eq!(udc_unbind_test_seam::take_errno(), None);
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn unlink_and_rmdir_tolerate_missing_paths() {
        let dir = format!("/tmp/carlinkit-missing-cleanup-{}", std::process::id());
        let file = format!("{dir}/absent");
        SystemUtil::unlink_if_exists(&file).unwrap();
        SystemUtil::rmdir_if_exists(&dir).unwrap();
    }

    #[test]
    fn umount_tolerates_only_enoent_and_not_mounted_einval() {
        assert!(umount_errno_is_tolerable(libc::ENOENT));
        assert!(umount_errno_is_tolerable(libc::EINVAL));
        for errno in [libc::EPERM, libc::EACCES, libc::EBUSY, libc::ENOMEM] {
            assert!(!umount_errno_is_tolerable(errno), "errno {errno} is a real failure");
        }
        let missing = format!("/tmp/carlinkit-umount-missing-{}", std::process::id());
        assert_eq!(SystemUtil::path_umount(&missing), Ok(()));
        assert_eq!(SystemUtil::path_umount(&format!("{}/{}", missing, "x".repeat(260))), Err("path too long"));
    }

    #[test]
    fn path_umount_propagates_non_tolerated_errno_and_accepts_tolerated() {
        use super::umount_test_seam;

        let path = format!("/tmp/carlinkit-umount-seam-{}", std::process::id());
        for errno in [libc::EPERM, libc::EACCES, libc::EBUSY, libc::ENOMEM] {
            umount_test_seam::force_errno(Some(errno));
            assert_eq!(
                SystemUtil::path_umount(&path),
                Err("umount failed"),
                "errno {errno} must propagate as a real failure"
            );
        }
        for errno in [libc::ENOENT, libc::EINVAL] {
            umount_test_seam::force_errno(Some(errno));
            assert_eq!(
                SystemUtil::path_umount(&path),
                Ok(()),
                "errno {errno} must remain tolerated"
            );
        }
        umount_test_seam::force_errno(None);
        assert_eq!(umount_test_seam::take_errno(), None, "seam must be consumed");

        let euid = unsafe { libc::geteuid() };
        if euid != 0 && std::path::Path::new("/proc/self/mountinfo").exists() {
            assert_eq!(
                SystemUtil::path_umount("/proc"),
                Err("umount failed"),
                "non-root umount2(2) on a real mount must propagate EPERM"
            );
        }
    }
    #[test]
    fn run_shell_timeout_bounds_hanging_commands() {
        let timeout = Duration::from_millis(150);
        let start = monotonic_ms().unwrap();
        let result = SystemUtil::run_shell_timeout("sleep 30", timeout);
        let elapsed = monotonic_ms().unwrap().saturating_sub(start);
        assert_eq!(result, Err("command timed out"));
        assert!(elapsed < 3000, "timed-out shell must be bounded: {elapsed}ms");
    }

    #[test]
    fn run_shell_timeout_preserves_normal_exit_status() {
        assert_eq!(
            SystemUtil::run_shell_timeout("true", Duration::from_secs(2)),
            Ok(())
        );
        assert_eq!(
            SystemUtil::run_shell_timeout("exit 7", Duration::from_secs(2)),
            Err("command failed")
        );
    }

}
