#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::time::{Duration, Instant};

use v851se_bench::signals::{install_signal_handlers, stop_requested};

#[test]
fn real_sighup_delivery_sets_stop_flag() {
    install_signal_handlers().unwrap();
    assert!(!stop_requested());

    // SAFETY: sending SIGHUP to our own isolated integration-test process.
    let pid = unsafe { libc::getpid() };
    assert_eq!(unsafe { libc::kill(pid, libc::SIGHUP) }, 0);
    let deadline = Instant::now() + Duration::from_secs(1);
    while !stop_requested() && Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(10));
    }
    assert!(stop_requested(), "SIGHUP did not flip stop_requested()");
}
