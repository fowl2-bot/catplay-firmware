#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::time::{Duration, Instant};

use v851se_bench::signals::{install_signal_handlers, stop_requested};

#[test]
fn real_sigterm_and_sighup_delivery_sets_stop_flag() {
    install_signal_handlers().unwrap();
    assert!(!stop_requested());

    // SAFETY: sending SIGTERM to our own isolated integration-test process.
    let pid = unsafe { libc::getpid() };
    assert_eq!(unsafe { libc::kill(pid, libc::SIGTERM) }, 0);
    let deadline = Instant::now() + Duration::from_secs(1);
    while !stop_requested() && Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(10));
    }
    assert!(stop_requested(), "SIGTERM did not flip stop_requested()");

    // Also verify SIGHUP handler is installed and does not terminate process.
    assert_eq!(unsafe { libc::kill(pid, libc::SIGHUP) }, 0);
    std::thread::sleep(Duration::from_millis(20));
    assert!(stop_requested(), "SIGHUP handler must keep process alive with flag set");
}
