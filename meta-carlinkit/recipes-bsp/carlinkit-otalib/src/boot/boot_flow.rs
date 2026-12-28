use core::time::Duration;

use heapless::String;

use crate::{
    dmesg,
    boot::{
        boot_persist::PersistBacking,
        boot_platform::{
            Boot, BootTarget, ReceiverAdmission, ReceiverDenial, RuntimeConditions,
            decide_receiver_admission,
        },
        diagnostic_probe::{self, is_diagnostic_magic},
        persist_config::{ConfigState, PersistConfig},
        recovery_gadget::RecoveryStartOutcome,
    },
};

/// V851SE Yunlian boot diagnostic window. Five seconds leaves margin for USB
/// enumeration plus a host IPv6 link-local address leaving DAD, while still
/// bounding the cold-boot delay before g_iphone/CatPlay.
pub const DIAGNOSTIC_WINDOW: Duration = Duration::from_secs(5);
pub const DIAGNOSTIC_POLL_INTERVAL: Duration = Duration::from_millis(100);
pub const DIAGNOSTIC_WINDOW_POLLS: usize =
    (DIAGNOSTIC_WINDOW.as_millis() / DIAGNOSTIC_POLL_INTERVAL.as_millis()) as usize;
/// Grace period used to catch a CatPlay process that is spawned successfully
/// but exits immediately (bad config, missing dependency, MFI/selftest failure).
pub const CATPLAY_STARTUP_GRACE: Duration = Duration::from_millis(1000);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DiagnosticsReason {
    ExplicitRecoveryTarget,
    HostContact,
    RecoveryWindowTeardownFailed,
    ConfigDisabled,
    ConfigCorrupt,
    AdmissionDenied(ReceiverDenial),
    GphoneLoadFailed,
    CatplayStartFailed,
    CatplayExited,
    RadioFailed,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BootFlowOutcome {
    CarPlayRunning,
    Diagnostics {
        reason: DiagnosticsReason,
        recovery: RecoveryStartOutcome,
    },
}

impl BootFlowOutcome {
    pub fn is_carplay_running(self) -> bool {
        matches!(self, Self::CarPlayRunning)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RecoveryStartKind {
    /// Initial per-boot diagnostic window: must not destroy/move CarPlay.
    DiagnosticWindow,
    /// Fallback after a non-CarPlay path: full transition into recovery mode.
    Fallback,
}

/// Side-effect boundary for the V851SE boot state machine. Production uses the
/// system implementation in `boot_ultra.rs`; host tests use scripted fakes to
/// prove every non-CarPlay path attempts recovery USB.
pub trait BootFlowActions {
    fn start_recovery(&self, kind: RecoveryStartKind) -> RecoveryStartOutcome;
    fn stop_recovery_gadget(&self) -> Result<(), &'static str>;
    /// Open the deliberate-contact listener before polling the window.
    fn start_contact_listener(&self) -> Result<(), &'static str>;
    /// True only when the exact magic datagram was received.
    fn host_talked(&self) -> bool;
    fn stop_contact_listener(&self);
    fn wait(&self, duration: Duration);
    fn load_g_iphone(&self, params: &str) -> Result<(), &'static str>;
    fn start_catplay(&self) -> Result<(), &'static str>;
    fn catplay_running(&self) -> bool;
    fn start_radio(&self) -> Result<(), &'static str>;
}

pub struct BootFlowInput<'a> {
    pub boot: &'a Boot<'a>,
    pub persist_backing: PersistBacking,
    pub config_state: ConfigState,
    pub persist_config: &'a PersistConfig,
    pub runtime_conditions: RuntimeConditions,
    pub g_iphone_start_delay: u64,
}

pub(crate) fn format_g_iphone_params(
    udc: &str,
    rs_name: Option<&str>,
) -> Result<String<256>, core::fmt::Error> {
    match rs_name {
        Some(rs_name) => {
            heapless::format!(256; "udc_name={} device_name=default rs_name={}", udc, rs_name)
        }
        None => heapless::format!(256; "udc_name={} device_name=default", udc),
    }
}

fn log_recovery_outcome(context: &str, outcome: RecoveryStartOutcome) {
    match outcome {
        RecoveryStartOutcome::Verified => {
            dmesg!("[boot] {context}: USB recovery/diagnostic gadget is up");
        }
        RecoveryStartOutcome::Failed(err) => {
            dmesg!("[boot] ERROR: {context}: USB recovery/diagnostic gadget failed: {err}");
        }
        RecoveryStartOutcome::Skipped(reason) => {
            dmesg!("[boot] ERROR: {context}: USB recovery/diagnostic gadget skipped: {reason:?}");
        }
    }
}

fn detect_host_contact<A: BootFlowActions>(actions: &A) -> bool {
    for _ in 0..DIAGNOSTIC_WINDOW_POLLS {
        if actions.host_talked() {
            return true;
        }
        actions.wait(DIAGNOSTIC_POLL_INTERVAL);
    }
    false
}

fn bring_up_recovery<A: BootFlowActions>(
    actions: &A,
    context: &str,
) -> RecoveryStartOutcome {
    let outcome = actions.start_recovery(RecoveryStartKind::Fallback);
    log_recovery_outcome(context, outcome);
    outcome
}

/// Pure host-testable boot state machine for V851SE Yunlian.
///
/// Invariant: every path that does not finish with CarPlay running has
/// attempted to bring up the recovery/diagnostic USB gadget; recovery outcome
/// is carried in the returned `BootFlowOutcome::Diagnostics` (including visible
/// `Failed("udhcpd missing")` style failures).
pub fn run_boot_flow<A: BootFlowActions>(
    input: &BootFlowInput<'_>,
    actions: &A,
) -> BootFlowOutcome {
    // 1) Always bring up the recovery/diagnostic gadget first, without
    // stopping or moving catplay_c2a (CarPlay still needs it after teardown).
    let mut recovery = actions.start_recovery(RecoveryStartKind::DiagnosticWindow);
    log_recovery_outcome("initial boot window", recovery);

    if input.boot.target == BootTarget::Recovery {
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::ExplicitRecoveryTarget,
            recovery,
        };
    }

    // Config off or corrupt -> always diagnostics. Keep the initial gadget up
    // (do not run the timed window/teardown when CarPlay will not start).
    if input.config_state == ConfigState::Corrupt {
        dmesg!("[boot] /persist/config.txt corrupt; staying in USB diagnostics");
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::ConfigCorrupt,
            recovery,
        };
    }
    if input.persist_backing.is_verified_flash() && !input.persist_config.carplay_enabled {
        dmesg!("[boot] persist config disables CarPlay; staying in USB diagnostics");
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::ConfigDisabled,
            recovery,
        };
    }

    // 2) If the gadget actually came up, observe a short boot window. Only
    // real host network contact counts; USB enumeration alone leaves the
    // interface silent and continues to CarPlay after clean teardown.
    if recovery.is_verified() {
        let contacted = match actions.start_contact_listener() {
            Ok(()) => {
                let contacted = detect_host_contact(actions);
                actions.stop_contact_listener();
                contacted
            }
            Err(err) => {
                diagnostic_probe::log_probe_listener_error(err);
                false
            }
        };
        if contacted {
            dmesg!("[boot] Deliberate magic diagnostic contact received; staying in diagnostics");
            return BootFlowOutcome::Diagnostics {
                reason: DiagnosticsReason::HostContact,
                recovery,
            };
        }
        match actions.stop_recovery_gadget() {
            Ok(()) => {
                dmesg!("[boot] Diagnostic window closed with no deliberate host contact");
            }
            Err(err) => {
                dmesg!(
                    "[boot] ERROR: failed to tear down diagnostic gadget cleanly: {err}; staying in diagnostics"
                );
                return BootFlowOutcome::Diagnostics {
                    reason: DiagnosticsReason::RecoveryWindowTeardownFailed,
                    recovery,
                };
            }
        }
    } else {
        // Recovery failed/skipped. Continue toward CarPlay so a broken
        // diagnostic gadget does not also withhold the normal CarPlay USB path.
        dmesg!("[boot] Diagnostic gadget unavailable; attempting CarPlay path");
    }

    // 3) Receiver admission uses real runtime conditions. Any denial falls
    // back to recovery USB instead of failing closed with no USB device.
    let admission = decide_receiver_admission(
        input.boot,
        input.persist_backing,
        input.runtime_conditions,
    );
    let (udc, _mfi_bus, _mfi_dev_addr) = match admission {
        ReceiverAdmission::Allowed {
            udc,
            mfi_bus,
            mfi_dev_addr,
        } => (udc, mfi_bus, mfi_dev_addr),
        ReceiverAdmission::Denied(reason) => {
            dmesg!("[boot] CatPlay admission denied ({reason:?}); bringing up recovery USB");
            recovery = bring_up_recovery(actions, "admission denial fallback");
            return BootFlowOutcome::Diagnostics {
                reason: DiagnosticsReason::AdmissionDenied(reason),
                recovery,
            };
        }
    };

    let params = match format_g_iphone_params(udc, input.boot.main_rs_name) {
        Ok(params) => params,
        Err(_) => {
            dmesg!("[boot] g_iphone parameters too long; bringing up recovery USB");
            recovery = bring_up_recovery(actions, "g_iphone parameter fallback");
            return BootFlowOutcome::Diagnostics {
                reason: DiagnosticsReason::GphoneLoadFailed,
                recovery,
            };
        }
    };

    if input.g_iphone_start_delay > 0 {
        actions.wait(Duration::from_secs(input.g_iphone_start_delay));
    }

    // 4) Start g_iphone. Any failure falls back to recovery USB.
    if let Err(err) = actions.load_g_iphone(params.as_str()) {
        dmesg!("[boot] ERROR: g_iphone failed to start: {err}; bringing up recovery USB");
        recovery = bring_up_recovery(actions, "g_iphone failure fallback");
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::GphoneLoadFailed,
            recovery,
        };
    }

    // 5) Start CatPlay and verify it did not immediately exit.
    if let Err(err) = actions.start_catplay() {
        dmesg!("[boot] ERROR: CatPlay failed to start: {err}; bringing up recovery USB");
        recovery = bring_up_recovery(actions, "CatPlay start failure fallback");
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::CatplayStartFailed,
            recovery,
        };
    }
    actions.wait(CATPLAY_STARTUP_GRACE);
    if !actions.catplay_running() {
        dmesg!("[boot] ERROR: CatPlay exited during startup; bringing up recovery USB");
        recovery = bring_up_recovery(actions, "CatPlay early-exit fallback");
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::CatplayExited,
            recovery,
        };
    }

    // 6) Radio failure also falls back to recovery USB (recovery startup tears
    // down the partially running CarPlay/g_iphone state).
    if let Err(err) = actions.start_radio() {
        dmesg!("[boot] ERROR: radio failed to start: {err}; bringing up recovery USB");
        recovery = bring_up_recovery(actions, "radio failure fallback");
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::RadioFailed,
            recovery,
        };
    }
    dmesg!("[boot] Successful radio start; CarPlay is running");

    BootFlowOutcome::CarPlayRunning
}

/// Pure probe decision used by tests and documentation: only the exact magic
/// datagram counts. DHCP/IPv6/ARP and any other automatic traffic do not.
pub(crate) fn deliberate_magic_contact(payload: &[u8]) -> bool {
    is_diagnostic_magic(payload)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::boot::{
        boot_platform::{BootPlatform, RecoveryEvidence},
        recovery_gadget::RecoveryStartOutcome,
    };
    use std::cell::{Cell, RefCell};
    use std::collections::VecDeque;
    use std::vec::Vec;

    struct FakeActions {
        recovery_outcomes: RefCell<VecDeque<RecoveryStartOutcome>>,
        stop_result: Result<(), &'static str>,
        host_talk_script: RefCell<VecDeque<bool>>,
        listener_result: Result<(), &'static str>,
        gphone_result: Result<(), &'static str>,
        catplay_result: Result<(), &'static str>,
        catplay_alive_script: RefCell<VecDeque<bool>>,
        radio_result: Result<(), &'static str>,
        events: RefCell<Vec<std::string::String>>,
        recovery_starts: Cell<usize>,
        recovery_kinds: RefCell<Vec<RecoveryStartKind>>,
        host_polls: Cell<usize>,
        waited_ms: Cell<u64>,
    }

    impl FakeActions {
        fn carplay_ok() -> Self {
            Self {
                recovery_outcomes: RefCell::new(VecDeque::from([
                    RecoveryStartOutcome::Verified,
                    RecoveryStartOutcome::Verified,
                ])),
                stop_result: Ok(()),
                host_talk_script: RefCell::new(VecDeque::new()), // default silent
                listener_result: Ok(()),
                gphone_result: Ok(()),
                catplay_result: Ok(()),
                catplay_alive_script: RefCell::new(VecDeque::from([true])),
                radio_result: Ok(()),
                events: RefCell::new(Vec::new()),
                recovery_starts: Cell::new(0),
                recovery_kinds: RefCell::new(Vec::new()),
                host_polls: Cell::new(0),
                waited_ms: Cell::new(0),
            }
        }

        fn with_recovery(mut self, first: RecoveryStartOutcome, later: RecoveryStartOutcome) -> Self {
            self.recovery_outcomes =
                RefCell::new(VecDeque::from([first, later]));
            self
        }

        fn with_host_talk(mut self, script: &[bool]) -> Self {
            self.host_talk_script = RefCell::new(script.iter().copied().collect());
            self
        }

        fn record(&self, event: &str) {
            self.events.borrow_mut().push(std::string::String::from(event));
        }

        fn total_wait_ms(&self) -> u64 {
            self.waited_ms.get()
        }
    }

    impl BootFlowActions for FakeActions {
        fn start_recovery(&self, kind: RecoveryStartKind) -> RecoveryStartOutcome {
            let idx = self.recovery_starts.get();
            self.recovery_starts.set(idx + 1);
            self.recovery_kinds.borrow_mut().push(kind);
            match kind {
                RecoveryStartKind::DiagnosticWindow => self.record("start_recovery_window"),
                RecoveryStartKind::Fallback => self.record("start_recovery_fallback"),
            }
            self.recovery_outcomes
                .borrow_mut()
                .pop_front()
                .unwrap_or(RecoveryStartOutcome::Verified)
        }

        fn stop_recovery_gadget(&self) -> Result<(), &'static str> {
            self.record("stop_recovery");
            self.stop_result
        }

        fn start_contact_listener(&self) -> Result<(), &'static str> {
            self.record("start_listener");
            self.listener_result
        }

        fn host_talked(&self) -> bool {
            self.host_polls.set(self.host_polls.get() + 1);
            self.host_talk_script.borrow_mut().pop_front().unwrap_or(false)
        }

        fn stop_contact_listener(&self) {
            self.record("stop_listener");
        }

        fn wait(&self, duration: Duration) {
            self.waited_ms
                .set(self.waited_ms.get() + duration.as_millis() as u64);
            self.record("wait");
        }

        fn load_g_iphone(&self, _params: &str) -> Result<(), &'static str> {
            self.record("load_g_iphone");
            self.gphone_result
        }

        fn start_catplay(&self) -> Result<(), &'static str> {
            self.record("start_catplay");
            self.catplay_result
        }

        fn catplay_running(&self) -> bool {
            self.record("check_catplay");
            self.catplay_alive_script
                .borrow_mut()
                .pop_front()
                .unwrap_or(true)
        }

        fn start_radio(&self) -> Result<(), &'static str> {
            self.record("start_radio");
            self.radio_result
        }
    }

    fn yunlian_boot() -> Boot<'static> {
        BootPlatform::boot_params_v851se_yunlian()
    }

    fn ready_conditions() -> RuntimeConditions {
        RuntimeConditions {
            board_identity_verified: true,
            receiver_endpoints_present: true,
            recovery: RecoveryEvidence::Proven,
        }
    }

    fn base_input<'a>(
        boot: &'a Boot<'a>,
        config: &'a PersistConfig,
    ) -> BootFlowInput<'a> {
        BootFlowInput {
            boot,
            persist_backing: PersistBacking::Flash,
            config_state: ConfigState::Valid,
            persist_config: config,
            runtime_conditions: ready_conditions(),
            g_iphone_start_delay: 0,
        }
    }

    #[test]
    fn host_contact_in_window_stays_in_diagnostics_without_carplay() {
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let actions = FakeActions::carplay_ok().with_host_talk(&[false, true]);
        let outcome = run_boot_flow(&base_input(&boot, &config), &actions);
        assert_eq!(
            outcome,
            BootFlowOutcome::Diagnostics {
                reason: DiagnosticsReason::HostContact,
                recovery: RecoveryStartOutcome::Verified,
            }
        );
        assert_eq!(actions.recovery_starts.get(), 1);
        assert_eq!(actions.host_polls.get(), 2);
        assert_eq!(actions.total_wait_ms(), DIAGNOSTIC_POLL_INTERVAL.as_millis() as u64);
        let events = actions.events.borrow();
        assert!(events.contains(&std::string::String::from("start_recovery_window")));
        assert!(events.contains(&std::string::String::from("start_listener")));
        assert!(events.contains(&std::string::String::from("stop_listener")));
        assert!(!events.contains(&std::string::String::from("stop_recovery")));
        assert!(!events.contains(&std::string::String::from("load_g_iphone")));
        assert!(!events.contains(&std::string::String::from("start_catplay")));
        assert!(!events.contains(&std::string::String::from("start_radio")));
    }

    #[test]
    fn enumeration_only_silent_window_tears_down_cleanly_and_starts_carplay() {
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let actions = FakeActions::carplay_ok();
        let outcome = run_boot_flow(&base_input(&boot, &config), &actions);
        assert_eq!(outcome, BootFlowOutcome::CarPlayRunning);
        assert_eq!(actions.host_polls.get(), DIAGNOSTIC_WINDOW_POLLS);
        assert_eq!(
            actions.total_wait_ms(),
            DIAGNOSTIC_WINDOW.as_millis() as u64 + CATPLAY_STARTUP_GRACE.as_millis() as u64
        );
        let events = actions.events.borrow();
        let pos = |name: &str| events.iter().position(|e| e == name);
        assert!(pos("start_recovery_window").unwrap() < pos("start_listener").unwrap());
        assert!(pos("start_listener").unwrap() < pos("stop_listener").unwrap());
        assert!(pos("stop_listener").unwrap() < pos("stop_recovery").unwrap());
        assert!(pos("stop_recovery").unwrap() < pos("load_g_iphone").unwrap());
        assert!(pos("load_g_iphone").unwrap() < pos("start_catplay").unwrap());
        assert!(pos("start_catplay").unwrap() < pos("check_catplay").unwrap());
        assert!(pos("check_catplay").unwrap() < pos("start_radio").unwrap());
        assert_eq!(actions.recovery_starts.get(), 1);
    }

    #[test]
    fn config_disabled_keeps_diagnostics_and_never_tries_carplay() {
        let boot = yunlian_boot();
        let mut config = PersistConfig::default();
        config.carplay_enabled = false;
        let actions = FakeActions::carplay_ok();
        let outcome = run_boot_flow(&base_input(&boot, &config), &actions);
        assert_eq!(
            outcome,
            BootFlowOutcome::Diagnostics {
                reason: DiagnosticsReason::ConfigDisabled,
                recovery: RecoveryStartOutcome::Verified,
            }
        );
        assert_eq!(actions.recovery_starts.get(), 1);
        assert_eq!(actions.host_polls.get(), 0);
        let events = actions.events.borrow();
        assert_eq!(events.as_slice(), &[std::string::String::from("start_recovery_window")]);
    }

    #[test]
    fn corrupt_config_stays_diagnostics_and_reports_recovery_gadget_failure() {
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let actions = FakeActions::carplay_ok().with_recovery(
            RecoveryStartOutcome::Failed("udhcpd missing"),
            RecoveryStartOutcome::Verified,
        );
        let mut input = base_input(&boot, &config);
        input.config_state = ConfigState::Corrupt;
        let outcome = run_boot_flow(&input, &actions);
        assert_eq!(
            outcome,
            BootFlowOutcome::Diagnostics {
                reason: DiagnosticsReason::ConfigCorrupt,
                recovery: RecoveryStartOutcome::Failed("udhcpd missing"),
            }
        );
        assert_eq!(actions.recovery_starts.get(), 1);
        let events = actions.events.borrow();
        assert!(!events.contains(&std::string::String::from("load_g_iphone")));
        assert!(!events.contains(&std::string::String::from("start_catplay")));
    }

    #[test]
    fn missing_config_defaults_to_carplay_after_silent_window() {
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let actions = FakeActions::carplay_ok();
        let mut input = base_input(&boot, &config);
        input.config_state = ConfigState::Missing;
        let outcome = run_boot_flow(&input, &actions);
        assert_eq!(outcome, BootFlowOutcome::CarPlayRunning);
    }

    #[test]
    fn unverified_persist_falls_back_to_diagnostics_recovery() {
        for backing in [PersistBacking::Unverified, PersistBacking::TemporaryTmpfs] {
            let boot = yunlian_boot();
            let config = PersistConfig::default();
            let actions = FakeActions::carplay_ok();
            let mut input = base_input(&boot, &config);
            input.persist_backing = backing;
            let outcome = run_boot_flow(&input, &actions);
            assert_eq!(
                outcome,
                BootFlowOutcome::Diagnostics {
                    reason: DiagnosticsReason::AdmissionDenied(ReceiverDenial::PersistNotVerified),
                    recovery: RecoveryStartOutcome::Verified,
                },
                "backing={backing:?}"
            );
            assert_eq!(actions.recovery_starts.get(), 2, "window + fallback");
            assert_eq!(
                actions.recovery_kinds.borrow().as_slice(),
                &[RecoveryStartKind::DiagnosticWindow, RecoveryStartKind::Fallback]
            );
            let events = actions.events.borrow();
            assert!(!events.contains(&std::string::String::from("load_g_iphone")));
            assert!(!events.contains(&std::string::String::from("start_catplay")));
        }
    }

    #[test]
    fn every_receiver_denial_reason_brings_recovery_usb_again() {
        let scenarios: [(&str, ReceiverDenial); 4] = [
            ("incomplete IO", ReceiverDenial::CarplayIoIncomplete),
            ("recovery not proven", ReceiverDenial::RecoveryNotProven),
            ("persist not verified", ReceiverDenial::PersistNotVerified),
            ("board not admitted", ReceiverDenial::BoardNotAdmitted),
        ];
        for (name, expected) in scenarios {
            let boot = yunlian_boot();
            let config = PersistConfig::default();
            let actions = FakeActions::carplay_ok();
            let mut input = base_input(&boot, &config);
            match expected {
                ReceiverDenial::CarplayIoIncomplete => {
                    input.runtime_conditions.receiver_endpoints_present = false;
                }
                ReceiverDenial::RecoveryNotProven => {
                    input.runtime_conditions.recovery = RecoveryEvidence::Unproven;
                }
                ReceiverDenial::PersistNotVerified => {
                    input.persist_backing = PersistBacking::Unverified;
                }
                ReceiverDenial::BoardNotAdmitted => {
                    input.runtime_conditions.board_identity_verified = false;
                }
            }
            let outcome = run_boot_flow(&input, &actions);
            assert_eq!(
                outcome,
                BootFlowOutcome::Diagnostics {
                    reason: DiagnosticsReason::AdmissionDenied(expected),
                    recovery: RecoveryStartOutcome::Verified,
                },
                "{name}"
            );
            assert_eq!(actions.recovery_starts.get(), 2, "{name}: fallback must start recovery");
            assert_eq!(
                actions.recovery_kinds.borrow().as_slice(),
                &[RecoveryStartKind::DiagnosticWindow, RecoveryStartKind::Fallback],
                "{name}"
            );
            let events = actions.events.borrow();
            assert!(!events.contains(&std::string::String::from("load_g_iphone")), "{name}");
            assert!(!events.contains(&std::string::String::from("start_catplay")), "{name}");
        }
    }

    #[test]
    fn gphone_load_failure_falls_back_to_recovery_usb() {
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let mut actions = FakeActions::carplay_ok();
        actions.gphone_result = Err("g_iphone load failed");
        let outcome = run_boot_flow(&base_input(&boot, &config), &actions);
        assert_eq!(
            outcome,
            BootFlowOutcome::Diagnostics {
                reason: DiagnosticsReason::GphoneLoadFailed,
                recovery: RecoveryStartOutcome::Verified,
            }
        );
        assert_eq!(actions.recovery_starts.get(), 2);
        assert_eq!(
            actions.recovery_kinds.borrow().as_slice(),
            &[RecoveryStartKind::DiagnosticWindow, RecoveryStartKind::Fallback]
        );
        let events = actions.events.borrow();
        assert!(!events.contains(&std::string::String::from("start_catplay")));
        assert!(!events.contains(&std::string::String::from("start_radio")));
    }

    #[test]
    fn catplay_start_failure_falls_back_to_recovery_usb() {
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let mut actions = FakeActions::carplay_ok();
        actions.catplay_result = Err("service start failed");
        let outcome = run_boot_flow(&base_input(&boot, &config), &actions);
        assert_eq!(
            outcome,
            BootFlowOutcome::Diagnostics {
                reason: DiagnosticsReason::CatplayStartFailed,
                recovery: RecoveryStartOutcome::Verified,
            }
        );
        assert_eq!(actions.recovery_starts.get(), 2);
        assert_eq!(
            actions.recovery_kinds.borrow().as_slice(),
            &[RecoveryStartKind::DiagnosticWindow, RecoveryStartKind::Fallback]
        );
        let events = actions.events.borrow();
        assert!(!events.contains(&std::string::String::from("start_radio")));
    }

    #[test]
    fn catplay_early_exit_falls_back_to_recovery_usb() {
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let mut actions = FakeActions::carplay_ok();
        actions.catplay_alive_script = RefCell::new(VecDeque::from([false]));
        let outcome = run_boot_flow(&base_input(&boot, &config), &actions);
        assert_eq!(
            outcome,
            BootFlowOutcome::Diagnostics {
                reason: DiagnosticsReason::CatplayExited,
                recovery: RecoveryStartOutcome::Verified,
            }
        );
        assert_eq!(actions.recovery_starts.get(), 2);
        assert_eq!(
            actions.recovery_kinds.borrow().as_slice(),
            &[RecoveryStartKind::DiagnosticWindow, RecoveryStartKind::Fallback]
        );
        assert!(actions.total_wait_ms() >= CATPLAY_STARTUP_GRACE.as_millis() as u64);
        let events = actions.events.borrow();
        assert!(!events.contains(&std::string::String::from("start_radio")));
    }

    #[test]
    fn radio_failure_falls_back_to_recovery_usb() {
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let mut actions = FakeActions::carplay_ok();
        actions.radio_result = Err("hostapd failed");
        let outcome = run_boot_flow(&base_input(&boot, &config), &actions);
        assert_eq!(
            outcome,
            BootFlowOutcome::Diagnostics {
                reason: DiagnosticsReason::RadioFailed,
                recovery: RecoveryStartOutcome::Verified,
            }
        );
        assert_eq!(actions.recovery_starts.get(), 2);
        assert_eq!(
            actions.recovery_kinds.borrow().as_slice(),
            &[RecoveryStartKind::DiagnosticWindow, RecoveryStartKind::Fallback]
        );
        let events = actions.events.borrow();
        assert!(events.contains(&std::string::String::from("start_radio")));
    }

    #[test]
    fn diagnostic_window_teardown_failure_stays_in_diagnostics_with_gadget_up() {
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let mut actions = FakeActions::carplay_ok();
        actions.stop_result = Err("unbind failed");
        let outcome = run_boot_flow(&base_input(&boot, &config), &actions);
        assert_eq!(
            outcome,
            BootFlowOutcome::Diagnostics {
                reason: DiagnosticsReason::RecoveryWindowTeardownFailed,
                recovery: RecoveryStartOutcome::Verified,
            }
        );
        let events = actions.events.borrow();
        assert!(!events.contains(&std::string::String::from("load_g_iphone")));
        assert!(!events.contains(&std::string::String::from("start_catplay")));
    }

    #[test]
    fn explicit_recovery_target_brings_up_recovery_and_skips_carplay() {
        let mut boot = yunlian_boot();
        boot.target = BootTarget::Recovery;
        let config = PersistConfig::default();
        let actions = FakeActions::carplay_ok();
        let outcome = run_boot_flow(&base_input(&boot, &config), &actions);
        assert_eq!(
            outcome,
            BootFlowOutcome::Diagnostics {
                reason: DiagnosticsReason::ExplicitRecoveryTarget,
                recovery: RecoveryStartOutcome::Verified,
            }
        );
        let events = actions.events.borrow();
        assert_eq!(events.as_slice(), &[std::string::String::from("start_recovery_window")]);
    }

    #[test]
    fn failed_initial_recovery_does_not_block_carplay_when_it_succeeds() {
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let actions = FakeActions::carplay_ok().with_recovery(
            RecoveryStartOutcome::Failed("udhcpd missing"),
            RecoveryStartOutcome::Verified,
        );
        let outcome = run_boot_flow(&base_input(&boot, &config), &actions);
        assert_eq!(outcome, BootFlowOutcome::CarPlayRunning);
        // The window was skipped (gadget never came up) so no teardown ran.
        let events = actions.events.borrow();
        assert!(!events.contains(&std::string::String::from("stop_recovery")));
        assert!(events.contains(&std::string::String::from("start_catplay")));
    }

    #[test]
    fn traffic_only_dhcp_ipv6_arp_does_not_count_as_contact() {
        // Simulate a head unit/OS emitting DHCP, IPv6 RS/NS and ARP traffic:
        // the listener never produces the exact magic payload, so every poll
        // is negative and CarPlay must start after the silent window.
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let actions = FakeActions::carplay_ok(); // host_talk_script empty => all false
        let outcome = run_boot_flow(&base_input(&boot, &config), &actions);
        assert_eq!(outcome, BootFlowOutcome::CarPlayRunning);
        assert_eq!(actions.host_polls.get(), DIAGNOSTIC_WINDOW_POLLS);
        assert!(!deliberate_magic_contact(b"DHCP request"));
        assert!(!deliberate_magic_contact(&[0x86, 0x00, 0, 0, 0, 0, 0, 1]));
        assert!(!deliberate_magic_contact(&[0x00, 0x01, 0x08, 0x00, 0x06, 0x04, 0x00, 0x01]));
        assert!(deliberate_magic_contact(
            crate::boot::diagnostic_probe::DIAGNOSTIC_PROBE_MAGIC
        ));
    }

    #[test]
    fn listener_failure_is_visible_and_does_not_block_carplay() {
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let mut actions = FakeActions::carplay_ok();
        actions.listener_result = Err("cannot bind diagnostic probe port");
        let outcome = run_boot_flow(&base_input(&boot, &config), &actions);
        assert_eq!(outcome, BootFlowOutcome::CarPlayRunning);
        assert_eq!(actions.host_polls.get(), 0);
        let events = actions.events.borrow();
        assert!(!events.contains(&std::string::String::from("stop_listener")));
    }

    #[test]
    fn diagnostic_window_is_short_and_polled_exactly() {
        assert_eq!(DIAGNOSTIC_WINDOW, Duration::from_secs(5));
        assert_eq!(DIAGNOSTIC_WINDOW_POLLS, 50);
        assert_eq!(CATPLAY_STARTUP_GRACE, Duration::from_millis(1000));
    }
}
