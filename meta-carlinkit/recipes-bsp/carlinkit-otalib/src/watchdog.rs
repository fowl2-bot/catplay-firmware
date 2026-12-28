use core::time::Duration;

use crate::{SystemUtil, dmesg, nostd::SmallFd};

/// Written by boot_late (or a successful panic/runtime recovery helper) once
/// the boot has reached a usable state. A hung pre-ready boot stops feeding
/// the hardware watchdog after BOOT_DEADLINE and resets instead of stalling
/// forever with the watchdog fed.
pub const BOOT_READY_PATH: &str = "/tmp/carlinkit_boot_ready";
pub const BOOT_DEADLINE: Duration = Duration::from_secs(60);
const FEED_INTERVAL: Duration = Duration::from_secs(1);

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

pub struct Watchdog {
    fd: SmallFd,
}

impl Watchdog {
    pub fn open() -> Result<Self, &'static str> {
        SmallFd::open_writeonly("/dev/watchdog0").map(|fd| Self { fd })
    }

    pub fn feed(&self) -> Result<(), &'static str> {
        // Any nonempty write feeds the Linux watchdog. Avoid the magic-close byte 'V'.
        loop {
            match self.fd.write(b"\0") {
                Ok(1) => return Ok(()),
                Err(_) if unsafe { *libc::__errno_location() } == libc::EINTR => continue,
                _ => return Err("failed to feed /dev/watchdog0"),
            }
        }
    }

    /// Feed immediately, then transfer ownership to a child feeding once per
    /// second. The child stops feeding after BOOT_DEADLINE unless BOOT_READY_PATH
    /// exists, so a hung finit_module/mount/boot panic cannot be masked forever.
    pub fn run_forked(self) -> Result<libc::pid_t, &'static str> {
        self.run_forked_with(BOOT_DEADLINE, BOOT_READY_PATH, FEED_INTERVAL)
    }

    fn run_forked_with(
        self,
        deadline: Duration,
        ready_path: &str,
        feed_interval: Duration,
    ) -> Result<libc::pid_t, &'static str> {
        if let Err(err) = self.feed() {
            dmesg!("<4>[watchdog] WARN: {err}");
        }

        let pid = unsafe { libc::fork() };
        if pid < 0 {
            return Err("failed to fork watchdog feeder");
        }
        if pid == 0 {
            let start = monotonic_ms().unwrap_or(0);
            let deadline_ms = u64::try_from(deadline.as_millis()).unwrap_or(u64::MAX);
            loop {
                SystemUtil::sleep(feed_interval);
                // Re-check every tick: a PID1 panic/runtime recovery removes the
                // ready marker to fall back to watchdog reset if reboot fails.
                let ready = SystemUtil::path_exists(ready_path).unwrap_or(false);
                if !ready {
                    let now = monotonic_ms().unwrap_or(u64::MAX);
                    if now.saturating_sub(start) >= deadline_ms {
                        dmesg!(
                            "<4>[watchdog] ERROR: boot deadline exceeded without ready marker; stopping feeds to force reset"
                        );
                        // Keep the descriptor open without feeding; the watchdog
                        // expires and resets the SoC. Do not exit (avoid magic-close).
                        loop {
                            SystemUtil::sleep(Duration::from_secs(3600));
                        }
                    }
                }
                if let Err(err) = self.feed() {
                    dmesg!("<4>[watchdog] WARN: {err}");
                }
            }
        }

        // The child retains the open file; close the parent's copy before later forks.
        Ok(pid)
    }

    pub fn start_best_effort() {
        match Self::open() {
            Ok(watchdog) => {
                dmesg!("[watchdog] Opened /dev/watchdog0");
                if let Err(err) = watchdog.run_forked() {
                    dmesg!("<4>[watchdog] WARN: {err}");
                }
            }
            Err(_) => {
                let errno = unsafe { *libc::__errno_location() };
                dmesg!("<4>[watchdog] WARN: cannot open /dev/watchdog0 (errno={errno})");
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::nostd::FdGuard;

    struct FeederGuard(libc::pid_t);

    impl Drop for FeederGuard {
        fn drop(&mut self) {
            unsafe {
                libc::kill(self.0, libc::SIGKILL);
                libc::waitpid(self.0, core::ptr::null_mut(), 0);
            }
        }
    }

    fn pipe_watchdog() -> (FdGuard, Watchdog) {
        let mut pipe = [-1; 2];
        assert_eq!(unsafe { libc::pipe(pipe.as_mut_ptr()) }, 0);
        let reader = FdGuard::new(pipe[0]);
        let writer = FdGuard::new(pipe[1]);
        let path = heapless::format!(64; "/proc/self/fd/{}", writer.fd).unwrap();
        let watchdog = Watchdog {
            fd: SmallFd::open_writeonly(&path).unwrap(),
        };
        drop(writer);
        (reader, watchdog)
    }

    fn read_byte_timeout(fd: libc::c_int, timeout_ms: i32) -> Option<u8> {
        let mut pollfd = libc::pollfd {
            fd,
            events: libc::POLLIN,
            revents: 0,
        };
        if unsafe { libc::poll(&mut pollfd, 1, timeout_ms) } != 1 {
            return None;
        }
        let mut byte = 255u8;
        let n = unsafe { libc::read(fd, (&mut byte as *mut u8).cast(), 1) };
        (n == 1).then_some(byte)
    }

    #[test]
    fn feeds_immediately_and_continues_in_child() {
        let (reader, watchdog) = pipe_watchdog();
        let child = FeederGuard(watchdog.run_forked().unwrap());
        assert!(child.0 > 0);

        for timeout in [0, 3000, 3000] {
            assert_eq!(read_byte_timeout(reader.fd, timeout), Some(0));
        }
    }

    #[test]
    fn stops_feeding_after_boot_deadline_without_ready_marker() {
        let (reader, watchdog) = pipe_watchdog();
        let ready = std::format!("/tmp/carlinkit-watchdog-not-ready-{}", std::process::id());
        let _ = std::fs::remove_file(&ready);
        let child = FeederGuard(
            watchdog
                .run_forked_with(Duration::from_millis(120), &ready, Duration::from_millis(25))
                .unwrap(),
        );
        // Drain initial and pre-deadline feeds.
        std::thread::sleep(Duration::from_millis(250));
        let mut buf = [0u8; 64];
        loop {
            let mut pollfd = libc::pollfd { fd: reader.fd, events: libc::POLLIN, revents: 0 };
            if unsafe { libc::poll(&mut pollfd, 1, 0) } != 1 { break; }
            let n = unsafe { libc::read(reader.fd, buf.as_mut_ptr().cast(), buf.len()) };
            if n <= 0 { break; }
        }
        assert_eq!(read_byte_timeout(reader.fd, 300), None, "must stop feeding after deadline");
        drop(child);
    }

    #[test]
    fn continues_feeding_after_deadline_when_boot_ready_marker_exists() {
        let (reader, watchdog) = pipe_watchdog();
        let ready = std::format!("/tmp/carlinkit-watchdog-ready-{}", std::process::id());
        std::fs::write(&ready, "1\n").unwrap();
        let child = FeederGuard(
            watchdog
                .run_forked_with(Duration::from_millis(80), &ready, Duration::from_millis(25))
                .unwrap(),
        );
        assert_eq!(read_byte_timeout(reader.fd, 300), Some(0));
        std::thread::sleep(Duration::from_millis(150));
        assert_eq!(read_byte_timeout(reader.fd, 300), Some(0), "ready boot must keep feeding");
        drop(child);
        let _ = std::fs::remove_file(&ready);
    }
    #[test]
    fn stops_feeding_when_ready_marker_is_removed_after_boot() {
        let (reader, watchdog) = pipe_watchdog();
        let ready = std::format!("/tmp/carlinkit-watchdog-removed-{}", std::process::id());
        std::fs::write(&ready, "1\n").unwrap();
        let child = FeederGuard(
            watchdog
                .run_forked_with(Duration::from_millis(120), &ready, Duration::from_millis(25))
                .unwrap(),
        );
        assert_eq!(read_byte_timeout(reader.fd, 300), Some(0));
        std::thread::sleep(Duration::from_millis(180));
        // Remove readiness (as PID1 panic does); past the boot deadline the
        // feeder must stop even though it was ready earlier.
        let _ = std::fs::remove_file(&ready);
        let mut buf = [0u8; 64];
        loop {
            let mut pollfd = libc::pollfd { fd: reader.fd, events: libc::POLLIN, revents: 0 };
            if unsafe { libc::poll(&mut pollfd, 1, 0) } != 1 { break; }
            let n = unsafe { libc::read(reader.fd, buf.as_mut_ptr().cast(), buf.len()) };
            if n <= 0 { break; }
        }
        assert_eq!(read_byte_timeout(reader.fd, 300), None, "ready marker removal must stop feeds");
        drop(child);
    }

}
