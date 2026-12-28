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
        persist_config::{ConfigState, PersistConfig},
        recovery_gadget::RecoveryStartOutcome,
    },
};

/// Grace period used to catch a CatPlay process that is spawned successfully
/// but exits immediately (bad config, missing dependency, MFI/selftest failure).
pub const CATPLAY_STARTUP_GRACE: Duration = Duration::from_millis(1000);

/// Total config/DT g_iphone start delay is clamped well below the 120 s
/// supervisor boot grace so supervisor recovery cannot race a sleeping boot.
pub const MAX_G_IPHONE_START_DELAY_SECS: u64 = 30;

pub fn clamp_g_iphone_start_delay(persist_delay: Option<u32>, boot_delay: u32) -> u64 {
    u64::from(persist_delay.unwrap_or(0))
        .saturating_add(u64::from(boot_delay))
        .min(MAX_G_IPHONE_START_DELAY_SECS)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DiagnosticsReason {
    ExplicitRecoveryTarget,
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

/// Side-effect boundary for the V851SE boot state machine. Production uses the
/// system implementation in `boot_ultra.rs`; host tests use scripted fakes to
/// prove every non-CarPlay path attempts recovery USB.
pub trait BootFlowActions {
    fn start_recovery(&self) -> RecoveryStartOutcome;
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

fn bring_up_recovery<A: BootFlowActions>(
    actions: &A,
    context: &str,
) -> RecoveryStartOutcome {
    let outcome = actions.start_recovery();
    log_recovery_outcome(context, outcome);
    outcome
}

/// Pure host-testable boot state machine for V851SE Yunlian.
///
/// CarPlay starts immediately by default. Runtime USB recovery entry is the
/// g_iphone vendor request 0x99 -> `/usr/bin/carlinkit_otalib gadget`, not a
/// boot-window network handshake.
///
/// Invariant: every path that does not finish with CarPlay running attempts
/// to bring up the recovery/diagnostic USB gadget; the recovery outcome is
/// carried in `BootFlowOutcome::Diagnostics` (including visible
/// `Failed("udhcpd missing")` style failures).
pub fn run_boot_flow<A: BootFlowActions>(
    input: &BootFlowInput<'_>,
    actions: &A,
) -> BootFlowOutcome {
    if input.boot.target == BootTarget::Recovery {
        let recovery = bring_up_recovery(actions, "explicit recovery target");
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::ExplicitRecoveryTarget,
            recovery,
        };
    }

    if input.config_state == ConfigState::Corrupt {
        dmesg!("[boot] /persist/config.txt corrupt; bringing up USB diagnostics");
        let recovery = bring_up_recovery(actions, "corrupt config diagnostics");
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::ConfigCorrupt,
            recovery,
        };
    }
    if input.persist_backing.is_verified_flash() && !input.persist_config.carplay_enabled {
        dmesg!("[boot] persist config disables CarPlay; bringing up USB diagnostics");
        let recovery = bring_up_recovery(actions, "CarPlay disabled diagnostics");
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::ConfigDisabled,
            recovery,
        };
    }

    // Receiver admission uses real runtime conditions. Any denial falls back
    // to recovery USB instead of failing closed with no USB device.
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
            let recovery = bring_up_recovery(actions, "admission denial fallback");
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
            let recovery = bring_up_recovery(actions, "g_iphone parameter fallback");
            return BootFlowOutcome::Diagnostics {
                reason: DiagnosticsReason::GphoneLoadFailed,
                recovery,
            };
        }
    };

    let g_iphone_delay = input
        .g_iphone_start_delay
        .min(MAX_G_IPHONE_START_DELAY_SECS);
    if g_iphone_delay > 0 {
        actions.wait(Duration::from_secs(g_iphone_delay));
    }

    if let Err(err) = actions.load_g_iphone(params.as_str()) {
        dmesg!("[boot] ERROR: g_iphone failed to start: {err}; bringing up recovery USB");
        let recovery = bring_up_recovery(actions, "g_iphone failure fallback");
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::GphoneLoadFailed,
            recovery,
        };
    }

    if let Err(err) = actions.start_catplay() {
        dmesg!("[boot] ERROR: CatPlay failed to start: {err}; bringing up recovery USB");
        let recovery = bring_up_recovery(actions, "CatPlay start failure fallback");
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::CatplayStartFailed,
            recovery,
        };
    }
    actions.wait(CATPLAY_STARTUP_GRACE);
    if !actions.catplay_running() {
        dmesg!("[boot] ERROR: CatPlay exited during startup; bringing up recovery USB");
        let recovery = bring_up_recovery(actions, "CatPlay early-exit fallback");
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::CatplayExited,
            recovery,
        };
    }

    if let Err(err) = actions.start_radio() {
        dmesg!("[boot] ERROR: radio failed to start: {err}; bringing up recovery USB");
        let recovery = bring_up_recovery(actions, "radio failure fallback");
        return BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::RadioFailed,
            recovery,
        };
    }
    dmesg!("[boot] Successful radio start; CarPlay is running");

    BootFlowOutcome::CarPlayRunning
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
        gphone_result: Result<(), &'static str>,
        catplay_result: Result<(), &'static str>,
        catplay_alive_script: RefCell<VecDeque<bool>>,
        radio_result: Result<(), &'static str>,
        events: RefCell<Vec<std::string::String>>,
        recovery_starts: Cell<usize>,
        waited_ms: Cell<u64>,
    }

    impl FakeActions {
        fn carplay_ok() -> Self {
            Self {
                recovery_outcomes: RefCell::new(VecDeque::from([
                    RecoveryStartOutcome::Verified,
                    RecoveryStartOutcome::Verified,
                ])),
                gphone_result: Ok(()),
                catplay_result: Ok(()),
                catplay_alive_script: RefCell::new(VecDeque::from([true])),
                radio_result: Ok(()),
                events: RefCell::new(Vec::new()),
                recovery_starts: Cell::new(0),
                waited_ms: Cell::new(0),
            }
        }

        fn with_recovery(mut self, first: RecoveryStartOutcome, later: RecoveryStartOutcome) -> Self {
            self.recovery_outcomes =
                RefCell::new(VecDeque::from([first, later]));
            self
        }

        fn record(&self, event: &str) {
            self.events.borrow_mut().push(std::string::String::from(event));
        }

        fn recovery_start_count(&self) -> usize {
            self.recovery_starts.get()
        }
    }

    impl BootFlowActions for FakeActions {
        fn start_recovery(&self) -> RecoveryStartOutcome {
            let idx = self.recovery_starts.get();
            self.recovery_starts.set(idx + 1);
            self.record("start_recovery");
            self.recovery_outcomes
                .borrow_mut()
                .pop_front()
                .unwrap_or(RecoveryStartOutcome::Verified)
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
    fn carplay_starts_immediately_without_boot_window_or_network_wait() {
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let actions = FakeActions::carplay_ok();
        let outcome = run_boot_flow(&base_input(&boot, &config), &actions);
        assert_eq!(outcome, BootFlowOutcome::CarPlayRunning);
        assert_eq!(actions.recovery_start_count(), 0);
        assert_eq!(
            actions.waited_ms.get(),
            CATPLAY_STARTUP_GRACE.as_millis() as u64,
            "only the CatPlay liveness grace may wait; no diagnostic network window"
        );
        let events = actions.events.borrow();
        assert_eq!(
            events.as_slice(),
            &[
                std::string::String::from("load_g_iphone"),
                std::string::String::from("start_catplay"),
                std::string::String::from("wait"),
                std::string::String::from("check_catplay"),
                std::string::String::from("start_radio"),
            ]
        );
    }

    #[test]
    fn config_disabled_brings_up_diagnostics_and_never_tries_carplay() {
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
        assert_eq!(actions.recovery_start_count(), 1);
        let events = actions.events.borrow();
        assert_eq!(events.as_slice(), &[std::string::String::from("start_recovery")]);
    }

    #[test]
    fn corrupt_config_falls_back_to_recovery_and_reports_gadget_failure() {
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
        assert_eq!(actions.recovery_start_count(), 1);
        let events = actions.events.borrow();
        assert!(!events.contains(&std::string::String::from("load_g_iphone")));
        assert!(!events.contains(&std::string::String::from("start_catplay")));
    }

    #[test]
    fn missing_config_defaults_to_carplay_immediately() {
        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let actions = FakeActions::carplay_ok();
        let mut input = base_input(&boot, &config);
        input.config_state = ConfigState::Missing;
        let outcome = run_boot_flow(&input, &actions);
        assert_eq!(outcome, BootFlowOutcome::CarPlayRunning);
        assert_eq!(actions.recovery_start_count(), 0);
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
            assert_eq!(actions.recovery_start_count(), 1);
            let events = actions.events.borrow();
            assert!(!events.contains(&std::string::String::from("load_g_iphone")));
            assert!(!events.contains(&std::string::String::from("start_catplay")));
        }
    }

    #[test]
    fn every_receiver_denial_reason_brings_recovery_usb() {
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
            assert_eq!(actions.recovery_start_count(), 1, "{name}");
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
        assert_eq!(actions.recovery_start_count(), 1);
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
        assert_eq!(actions.recovery_start_count(), 1);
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
        assert_eq!(actions.recovery_start_count(), 1);
        assert!(actions.waited_ms.get() >= CATPLAY_STARTUP_GRACE.as_millis() as u64);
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
        assert_eq!(actions.recovery_start_count(), 1);
        let events = actions.events.borrow();
        assert!(events.contains(&std::string::String::from("start_radio")));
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
        assert_eq!(events.as_slice(), &[std::string::String::from("start_recovery")]);
    }
    #[test]
    fn gphone_delay_is_clamped_well_below_supervision_grace() {
        assert_eq!(clamp_g_iphone_start_delay(Some(300), 300), MAX_G_IPHONE_START_DELAY_SECS);
        assert_eq!(clamp_g_iphone_start_delay(Some(u32::MAX), u32::MAX), MAX_G_IPHONE_START_DELAY_SECS);
        assert_eq!(clamp_g_iphone_start_delay(Some(5), 3), 8);
        assert_eq!(clamp_g_iphone_start_delay(None, 0), 0);

        let boot = yunlian_boot();
        let config = PersistConfig::default();
        let actions = FakeActions::carplay_ok();
        let mut input = base_input(&boot, &config);
        input.g_iphone_start_delay = 300;
        let outcome = run_boot_flow(&input, &actions);
        assert_eq!(outcome, BootFlowOutcome::CarPlayRunning);
        assert_eq!(
            actions.waited_ms.get(),
            MAX_G_IPHONE_START_DELAY_SECS * 1000
                + CATPLAY_STARTUP_GRACE.as_millis() as u64
        );
    }

}
