//! Process signal flag (`SIGINT`, `SIGTERM`, `SIGHUP`) so recovery and host
//! interface cleanup run cleanly on termination signals.

use std::sync::atomic::{AtomicBool, Ordering};

static STOP_REQUESTED: AtomicBool = AtomicBool::new(false);

extern "C" fn handle_stop_signal(_sig: libc::c_int) {
    STOP_REQUESTED.store(true, Ordering::SeqCst);
}

/// Install handlers for `SIGINT`, `SIGTERM`, and `SIGHUP` (async-signal-safe:
/// only sets an `AtomicBool`).
pub fn install_signal_handlers() -> std::io::Result<()> {
    for sig in [libc::SIGINT, libc::SIGTERM, libc::SIGHUP] {
        // SAFETY: `handle_stop_signal` is async-signal-safe (single atomic store),
        // and `sigaction` struct is zero-initialized then populated per POSIX.
        let mut sa: libc::sigaction = unsafe { std::mem::zeroed() };
        sa.sa_sigaction = handle_stop_signal as *const () as usize;
        sa.sa_flags = 0;
        let empty_rc = unsafe { libc::sigemptyset(&mut sa.sa_mask) };
        if empty_rc != 0 {
            return Err(std::io::Error::last_os_error());
        }
        let rc = unsafe { libc::sigaction(sig, &sa, std::ptr::null_mut()) };
        if rc != 0 {
            return Err(std::io::Error::last_os_error());
        }
    }
    Ok(())
}

/// Returns `true` if `SIGINT`, `SIGTERM`, or `SIGHUP` has been received.
pub fn stop_requested() -> bool {
    STOP_REQUESTED.load(Ordering::SeqCst)
}

/// Reset the flag (for tests only).
#[cfg(test)]
pub fn clear_stop_for_test() {
    STOP_REQUESTED.store(false, Ordering::SeqCst);
}
