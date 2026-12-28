use core::time::Duration;

use crate::{SystemUtil, dmesg, nostd::SmallFd};

/// Generous boot / mode-transition grace for the single watchdog supervisor.
///
/// Evidence: a cold V851SE NAND boot reached host USB at ~11.6 s uptime
/// (`tools/v851se-nand-bringup/phase3-flasher/out/evidence/gp2-cold-boot.log`).
/// The bounded healthy boot path can legitimately spend: 5 s persist mount,
/// 5 s CatPlay start command, 1 s startup grace, 5+10 s radio detect/wlan0
/// wait, and repeated 5 s hostapd/udhcpd command timeouts (~25-45 s worst
/// case). 120 s gives wide margin over both observed and bounded worst-case
/// healthy boot, and remains finite so a hung boot/recovery still resets.
pub const SUPERVISION_GRACE: Duration = Duration::from_secs(120);
const SUPERVISION_GRACE_MS: u64 = 120_000;
/// Supervisor tick/feed interval; the watchdog hardware timeout is <=16 s
/// (SUNXI_WDT WDT_MAX_TIMEOUT) so 1 s feeds leave ample margin while healthy.
pub const SUPERVISOR_TICK: Duration = Duration::from_secs(1);

pub(crate) fn monotonic_ms() -> Option<u64> {
    let mut ts = core::mem::MaybeUninit::<libc::timespec>::uninit();
    if unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, ts.as_mut_ptr()) } != 0 {
        return None;
    }
    let ts = unsafe { ts.assume_init() };
    let secs = u64::try_from(ts.tv_sec).ok()?;
    let nanos = u64::try_from(ts.tv_nsec).ok()?;
    Some(secs.checked_mul(1000)?.checked_add(nanos / 1_000_000)?)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SupervisorPhase {
    /// Booting or transitioning mode: feed up to the grace deadline.
    BootOrTransition,
    /// CarPlay+hostapd or verified recovery USB is healthy.
    Healthy,
    /// Unhealthy after grace: one bounded recovery attempt, feeding while it runs.
    RecoveryAttempt,
    /// Unhealthy and recovery failed/timed out: stop feeding so the watchdog resets.
    Stopped,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SupervisorAction {
    Feed,
    AttemptRecovery,
    StopFeeding,
}

/// Pure supervision state machine. One instance owns the decision to feed the
/// hardware watchdog; it never revives from `Stopped` (hardware reset follows).
pub struct SupervisorState {
    phase: SupervisorPhase,
    deadline_ms: u64,
    recovery_attempted: bool,
}

impl SupervisorState {
    pub fn new(now_ms: u64) -> Self {
        Self {
            phase: SupervisorPhase::BootOrTransition,
            deadline_ms: now_ms.saturating_add(SUPERVISION_GRACE_MS),
            recovery_attempted: false,
        }
    }

    pub fn phase(&self) -> SupervisorPhase {
        self.phase
    }

    /// Evaluate observable health at `now_ms`.
    ///
    /// - Healthy at any time before a deadline cancels the grace and feeds.
    /// - Unhealthy at a boot/transition deadline triggers one bounded recovery
    ///   attempt (feed while it runs); no verification before its deadline or
    ///   an explicit failed recovery exits to `Stopped`.
    /// - `Stopped` always returns `StopFeeding`, even if health reappears.
    pub fn step(&mut self, now_ms: u64, healthy: bool) -> SupervisorAction {
        if self.phase == SupervisorPhase::Stopped {
            return SupervisorAction::StopFeeding;
        }
        if healthy {
            self.phase = SupervisorPhase::Healthy;
            self.recovery_attempted = false;
            return SupervisorAction::Feed;
        }
        match self.phase {
            SupervisorPhase::Healthy => {
                self.phase = SupervisorPhase::BootOrTransition;
                self.deadline_ms = now_ms.saturating_add(SUPERVISION_GRACE_MS);
                SupervisorAction::Feed
            }
            SupervisorPhase::BootOrTransition => {
                if now_ms < self.deadline_ms {
                    SupervisorAction::Feed
                } else if !self.recovery_attempted {
                    self.recovery_attempted = true;
                    self.phase = SupervisorPhase::RecoveryAttempt;
                    self.deadline_ms = now_ms.saturating_add(SUPERVISION_GRACE_MS);
                    SupervisorAction::AttemptRecovery
                } else {
                    self.phase = SupervisorPhase::Stopped;
                    SupervisorAction::StopFeeding
                }
            }
            SupervisorPhase::RecoveryAttempt => {
                if now_ms < self.deadline_ms {
                    SupervisorAction::Feed
                } else {
                    self.phase = SupervisorPhase::Stopped;
                    SupervisorAction::StopFeeding
                }
            }
            SupervisorPhase::Stopped => SupervisorAction::StopFeeding,
        }
    }

    /// Called when the single recovery attempt exits without verified health.
    /// Never disarms: an unverified attempt must stop feeding for watchdog reset.
    pub fn recovery_attempt_failed(&mut self) -> SupervisorAction {
        self.phase = SupervisorPhase::Stopped;
        SupervisorAction::StopFeeding
    }
}

/// O_CLOEXEC keeps shell/exec/recovery children from inheriting the watchdog fd.
pub const WATCHDOG_OPEN_FLAGS: libc::c_int = libc::O_WRONLY | libc::O_CLOEXEC;

pub struct Watchdog {
    fd: SmallFd,
}

impl Watchdog {
    pub fn open() -> Result<Self, &'static str> {
        SmallFd::open_with_flags("/dev/watchdog0", WATCHDOG_OPEN_FLAGS).map(|fd| Self { fd })
    }

    pub fn feed(&self) -> Result<(), &'static str> {
        // Any nonempty write feeds the Linux watchdog. Never send the magic
        // close byte 'V': CONFIG_WATCHDOG_NOWAYOUT=y means stopping feeds (or
        // a plain close) leaves the watchdog armed to reset the SoC.
        loop {
            match self.fd.write(b"\0") {
                Ok(1) => return Ok(()),
                Err(_) if unsafe { *libc::__errno_location() } == libc::EINTR => continue,
                _ => return Err("failed to feed /dev/watchdog0"),
            }
        }
    }

    /// Feed once, then fork a detached supervisor child that receives the open
    /// watchdog descriptor. The parent drops its copy and continues boot.
    pub fn spawn_child<F>(self, child_main: F) -> Result<libc::pid_t, &'static str>
    where
        F: FnOnce(&Watchdog) -> core::convert::Infallible,
    {
        if let Err(err) = self.feed() {
            dmesg!("<4>[watchdog] WARN: {err}");
        } else {
            dmesg!("[watchdog] First feed sent");
        }
        let pid = unsafe { libc::fork() };
        if pid < 0 {
            return Err("failed to fork watchdog supervisor");
        }
        if pid == 0 {
            match child_main(&self) {}
        }
        // Parent closes its copy; the supervisor child retains the open fd.
        Ok(pid)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const G: u64 = SUPERVISION_GRACE_MS;
    const TICK: u64 = 1_000;

    #[test]
    fn boot_feeds_during_grace_and_healthy_before_expiry_counts() {
        let mut s = SupervisorState::new(0);
        assert_eq!(s.phase(), SupervisorPhase::BootOrTransition);
        for now in (0..G).step_by(TICK as usize) {
            assert_eq!(s.step(now, false), SupervisorAction::Feed, "now={now}");
        }
        // Becoming healthy one tick before expiry counts and stays healthy.
        assert_eq!(s.step(G - TICK, true), SupervisorAction::Feed);
        assert_eq!(s.phase(), SupervisorPhase::Healthy);
        // Healthy remains fed long past deadlines (recovery session never reset).
        for now in [G, G * 2, G * 10] {
            assert_eq!(s.step(now, true), SupervisorAction::Feed);
        }
    }

    #[test]
    fn healthy_loss_gets_transition_grace_and_can_become_healthy_again() {
        let mut s = SupervisorState::new(0);
        assert_eq!(s.step(1_000, true), SupervisorAction::Feed);
        assert_eq!(s.phase(), SupervisorPhase::Healthy);
        // 0x99-style transition: health drops, grace starts at loss time.
        let lost = 5_000;
        assert_eq!(s.step(lost, false), SupervisorAction::Feed);
        assert_eq!(s.phase(), SupervisorPhase::BootOrTransition);
        assert_eq!(s.step(lost + G - TICK, false), SupervisorAction::Feed);
        // Recovery verifies / health returns before expiry.
        assert_eq!(s.step(lost + G - TICK, true), SupervisorAction::Feed);
        assert_eq!(s.phase(), SupervisorPhase::Healthy);
        assert_eq!(s.step(lost + G + 50_000, true), SupervisorAction::Feed);
    }

    #[test]
    fn expiry_unhealthy_attempts_recovery_once_then_feeds_while_it_runs() {
        let mut s = SupervisorState::new(0);
        assert_eq!(s.step(G, false), SupervisorAction::AttemptRecovery);
        assert_eq!(s.phase(), SupervisorPhase::RecoveryAttempt);
        // While the bounded recovery attempt runs, feeds continue up to its deadline.
        assert_eq!(s.step(G + 1, false), SupervisorAction::Feed);
        assert_eq!(s.step(G + G - TICK, false), SupervisorAction::Feed);
        // Verified recovery at any time before attempt deadline counts as healthy.
        assert_eq!(s.step(G + G - TICK, true), SupervisorAction::Feed);
        assert_eq!(s.phase(), SupervisorPhase::Healthy);
        assert_eq!(s.step(G * 50, true), SupervisorAction::Feed);
    }

    #[test]
    fn recovery_attempt_failure_or_timeout_stops_feeding_permanently() {
        let mut s = SupervisorState::new(0);
        assert_eq!(s.step(G, false), SupervisorAction::AttemptRecovery);
        assert_eq!(s.recovery_attempt_failed(), SupervisorAction::StopFeeding);
        assert_eq!(s.phase(), SupervisorPhase::Stopped);
        // Once stopped, even apparent health cannot resume feeding before reset.
        assert_eq!(s.step(G + 1, true), SupervisorAction::StopFeeding);
        assert_eq!(s.step(G + 100_000, true), SupervisorAction::StopFeeding);

        let mut timed_out = SupervisorState::new(0);
        assert_eq!(timed_out.step(0, false), SupervisorAction::Feed);
        assert_eq!(timed_out.step(G, false), SupervisorAction::AttemptRecovery);
        assert_eq!(timed_out.step(G + G, false), SupervisorAction::StopFeeding);
        assert_eq!(timed_out.phase(), SupervisorPhase::Stopped);
        assert_eq!(timed_out.step(G + G + TICK, false), SupervisorAction::StopFeeding);
    }

    #[test]
    fn unhealthy_episode_allows_one_attempt_and_resets_after_healthy_recovery() {
        let mut s = SupervisorState::new(0);
        // First unhealthy episode: attempt once, then healthy recovery.
        assert_eq!(s.step(G, false), SupervisorAction::AttemptRecovery);
        assert_eq!(s.step(G + 1_000, true), SupervisorAction::Feed);
        // A later independent unhealthy transition gets its own one attempt.
        let lost = G + 2_000;
        assert_eq!(s.step(lost, false), SupervisorAction::Feed);
        assert_eq!(s.step(lost + G, false), SupervisorAction::AttemptRecovery);
        assert_eq!(s.step(lost + G + 1_000, true), SupervisorAction::Feed);
        assert_eq!(s.phase(), SupervisorPhase::Healthy);
    }
    #[test]
    fn stopped_state_never_disarms_even_if_called_after_healthy() {
        let mut s = SupervisorState::new(0);
        assert_eq!(s.step(1_000, true), SupervisorAction::Feed);
        assert_eq!(s.phase(), SupervisorPhase::Healthy);
        // A failed recovery attempt must stop feeding, not return to Healthy/Feed.
        assert_eq!(s.recovery_attempt_failed(), SupervisorAction::StopFeeding);
        assert_eq!(s.phase(), SupervisorPhase::Stopped);
    }

    #[test]
    fn watchdog_open_flags_include_cloexec_and_writeonly() {
        assert_ne!(WATCHDOG_OPEN_FLAGS & libc::O_CLOEXEC, 0);
        assert_ne!(WATCHDOG_OPEN_FLAGS & libc::O_WRONLY, 0);
        assert_eq!(WATCHDOG_OPEN_FLAGS & libc::O_RDWR, 0);
    }

}
