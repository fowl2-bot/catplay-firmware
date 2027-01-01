use core::sync::atomic::{AtomicBool, Ordering};
use core::time::Duration;

use crate::{
    Flash, SystemUtil,
    modprobe_util::ModprobeUtil,
    boot::{
        boot_flow::{BootFlowActions, BootFlowInput, BootFlowOutcome, run_boot_flow},
        boot_params::BootParams,
        boot_persist::{
            PersistBacking, PersistOutcome, PERSIST_MOUNT_TIMEOUT, mount_persist_overlays,
            mount_persist_with_timeout,
        },
        boot_platform::{
            Boot, BootPlatform, BootTarget, RecoveryEvidence, RuntimeConditions,
            decide_receiver_admission, decide_recovery_admission,
        },
        boot_radio::BootRadio,
        catplay::{CatPlay, CatplayConfig},
        hostapd::{Hostapd, HostapdConfigParams, P2P_ULTRA, match_hostapd_template},
        persist_config::{ConfigState, PersistConfig},
        recovery_gadget::{
            RecoveryGadget, RecoveryStartOutcome, RecoveryUsbActions, SystemRecoveryUsbActions,
        },
        sysctl::apply_sysctl,
    },
    dmesg,
    imx::boot::ImxBootUtil,
    nostd::SmallFd,
    telnet::TelnetServer,
    watchdog::{
        SupervisorAction, SupervisorState, SUPERVISOR_TICK, Watchdog, monotonic_ms,
    },
};
use heapless::{String, format};

static DIAGNOSTICS_ACTIVE: AtomicBool = AtomicBool::new(false);

/// Shared across the independently spawned runtime `gadget` helper, watchdog
/// supervisor, web server and boot_late: a present file means USB diagnostics /
/// recovery owns the device and Dropbear must bind the recovery USB iface.
pub const DIAGNOSTICS_MARKER_PATH: &str = "/tmp/carlinkit_diagnostics_active";
pub const WEB_PORT: u16 = 8080;
pub const WIFI_SSH_IFACE: &str = "wlan0";
const TRANSITION_LOCK_PATH: &str = "/tmp/carlinkit_ssh_recovery.lock";
const DROPBEAR_PIDFILE_PATH: &str = "/var/run/dropbear.pid";
const CATPLAY_PIDFILE_PATH: &str = "/var/run/catplay.pid";
const SERVICE_RESTARTS_PATH: &str = "/run/c2a_service_restarts";
const DROPBEAR_START_ATTEMPTS: usize = 2;
const DROPBEAR_START_TIMEOUT: Duration = Duration::from_secs(12);
const DROPBEAR_STOP_WAIT_STEPS: usize = 20;
const FIRST_BOOT_IDENTITY_TIMEOUT: Duration = Duration::from_secs(30);
const DROPBEAR_STOP_WAIT_MS: u64 = 25;
const DROPBEAR_LISTEN_POLLS: usize = 20;
const DROPBEAR_LISTEN_POLL_MS: u64 = 50;
const DROPBEAR_IFACE_POLLS: usize = 10;
const DROPBEAR_IFACE_POLL_MS: u64 = 100;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SshMode {
    Off,
    Wifi,
    Diagnostics,
}

impl SshMode {
    pub fn from_state(diagnostics_active: bool, persisted_enabled: bool) -> Self {
        if diagnostics_active {
            Self::Diagnostics
        } else if persisted_enabled {
            Self::Wifi
        } else {
            Self::Off
        }
    }
}

fn valid_ssh_iface(iface: &str) -> bool {
    !iface.is_empty()
        && iface.len() <= 15
        && iface
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-' | b'.'))
}

fn set_marker_at(path: &str, active: bool) {
    if active {
        let _ = SystemUtil::write_file(path, "1\n");
    } else {
        let _ = SystemUtil::unlink_if_exists(path);
    }
}

fn marker_exists_at(path: &str) -> bool {
    SystemUtil::path_exists(path).unwrap_or(false)
}

pub struct BootUltra(());

impl BootUltra {
    pub(crate) fn format_g_iphone_params(
        udc: &str,
        rs_name: Option<&str>,
    ) -> Result<String<256>, core::fmt::Error> {
        crate::boot::boot_flow::format_g_iphone_params(udc, rs_name)
    }

    fn path_exists(path: &str) -> bool {
        SystemUtil::path_exists(path).unwrap_or(false)
    }

    /// V851SE first boot on the exact fresh persist image provisions the
    /// per-device identity once, after the verified flash mount and before
    /// early radio/D-Bus starts. No-op on recovery/tmpfs/other boards; service
    /// checks remain validator-only and never create identities.
    fn ensure_first_boot_identity(
        platform: &BootPlatform,
        backing: PersistBacking,
        run_shell: impl FnOnce(&str) -> Result<(), &'static str>,
    ) -> Option<Result<(), &'static str>> {
        if *platform != BootPlatform::V851SeYunlian || !backing.is_verified_flash() {
            return None;
        }
        Some(run_shell("/usr/sbin/c2a-device-identity first-boot"))
    }

    fn udc_state_present(udc: &str) -> bool {
        format!(128; "/sys/class/udc/{udc}/state")
            .map(|path| Self::path_exists(path.as_str()))
            .unwrap_or(false)
    }

    fn role_switch_present(role_switch: &str) -> bool {
        RecoveryGadget::usb_role_path(role_switch)
            .map(|path| Self::path_exists(path.as_str()))
            .unwrap_or(false)
    }

    /// Runtime recovery evidence probed from actual sysfs/configfs nodes on
    /// this boot. No static Proven constant: missing UDC, role-switch or
    /// configfs nodes keep admission closed and therefore cause a visible
    /// recovery fallback instead of pretending recovery works.
    pub(crate) fn runtime_recovery_evidence(boot: &Boot<'_>) -> RecoveryEvidence {
        let Some((udc, role_switch)) = boot.recovery_io() else {
            return RecoveryEvidence::Unproven;
        };
        if Self::udc_state_present(udc)
            && Self::role_switch_present(role_switch)
            && Self::path_exists("/sys/kernel/config/usb_gadget")
        {
            RecoveryEvidence::Proven
        } else {
            RecoveryEvidence::Unproven
        }
    }

    pub(crate) fn runtime_conditions(boot: &Boot<'_>) -> RuntimeConditions {
        let udc_present = boot.main_udc.is_some_and(Self::udc_state_present);
        let role_present = boot
            .main_role_switch
            .is_some_and(Self::role_switch_present);
        let mfi_present = boot
            .mfi_bus
            .and_then(|bus| format!(64; "/dev/i2c-{bus}").ok())
            .is_some_and(|path| Self::path_exists(path.as_str()));
        let receiver_endpoints_present =
            boot.carplay_io().is_some() && udc_present && role_present && mfi_present;
        let board_identity_verified = match boot.platform {
            BootPlatform::V851SeYunlian => BootPlatform::is_v851se_yunlian(),
            _ => true,
        };
        RuntimeConditions {
            board_identity_verified,
            receiver_endpoints_present,
            recovery: Self::runtime_recovery_evidence(boot),
        }
    }

    fn log_recovery_outcome(outcome: RecoveryStartOutcome) {
        match outcome {
            RecoveryStartOutcome::Verified => {
                dmesg!("[boot] USB recovery/diagnostic gadget started");
            }
            RecoveryStartOutcome::Failed(err) => {
                dmesg!("[boot] ERROR: USB recovery/diagnostic gadget failed: {err}");
            }
            RecoveryStartOutcome::Skipped(reason) => {
                dmesg!("[boot] ERROR: USB recovery/diagnostic gadget skipped: {reason:?}");
            }
        }
    }

    fn start_recovery_with_actions<A: RecoveryUsbActions>(
        boot: &Boot<'_>,
        actions: &A,
    ) -> RecoveryStartOutcome {
        let admission = decide_recovery_admission(boot);
        let outcome = RecoveryGadget::start_with_admission(admission, actions);
        Self::log_recovery_outcome(outcome);
        outcome
    }

    fn start_recovery_if_admitted(boot: &Boot<'_>) -> RecoveryStartOutcome {
        Self::start_recovery_with_actions(boot, &SystemRecoveryUsbActions)
    }

    fn start_recovery_serialized(boot: &Boot<'_>) -> RecoveryStartOutcome {
        match Self::acquire_transition_lock() {
            Ok(_lock) => Self::start_recovery_if_admitted(boot),
            Err(err) => {
                dmesg!("[boot] ERROR: cannot acquire recovery transition lock: {err}");
                RecoveryStartOutcome::Failed("transition lock failed")
            }
        }
    }

    fn pidfile_pid(path: &str) -> Option<libc::pid_t> {
        let mut buf = [0u8; 32];
        let n = SystemUtil::read_file_bytes(path, &mut buf).ok()?;
        let text = core::str::from_utf8(&buf[..n]).ok()?;
        text.trim().parse::<i32>().ok().filter(|pid| *pid > 1)
    }

    fn pidfile_process_matches_in(
        proc_root: &str,
        path: &str,
        pred: impl Fn(&[u8]) -> bool,
    ) -> Option<libc::pid_t> {
        let pid = Self::pidfile_pid(path)?;
        if SystemUtil::proc_pid_is_live(proc_root, pid) != Some(true) {
            return None;
        }
        if !SystemUtil::proc_pid_cmdline_matches(proc_root, pid, pred) {
            return None;
        }
        Some(pid)
    }

    fn catplay_pid() -> Option<libc::pid_t> {
        Self::pidfile_process_matches_in(
            "/proc",
            CATPLAY_PIDFILE_PATH,
            SystemUtil::proc_cmdline_is_catplay,
        )
    }

    fn catplay_process_alive() -> bool {
        Self::catplay_pid().is_some()
    }

    fn run_yunlian_boot_flow(
        boot: &Boot<'_>,
        persist_backing: PersistBacking,
        persist_config: &PersistConfig,
        config_state: ConfigState,
        ssid: &str,
        wpa_passphrase: &str,
        bluetooth_name: &str,
        channel: &str,
        g_iphone_start_delay: u64,
    ) -> BootFlowOutcome {
        let (udc, mfi_bus, mfi_dev_addr) = boot.carplay_io().unwrap_or(("", "", ""));
        let cfg = CatplayConfig {
            ssid,
            wpa_passphrase,
            wlan_dev: "wlan0",
            hci_dev: "hci0",
            name: bluetooth_name,
            udc,
            udc_extra: boot.extra_udc,
            mfi_bus,
            mfi_dev_addr,
            mfi_selftest: boot.platform == BootPlatform::V851SeYunlian,
            mfi_server_bind: "127.0.0.1:9000",
            disable_gadget: false,
            channel: Some(channel),
        };
        let actions = SystemBootFlowActions {
            boot,
            cfg,
            rust_log_level: persist_config.rust_log_level.as_deref(),
            catplay_tracing: persist_config.catplay_tracing,
        };
        let input = BootFlowInput {
            boot,
            persist_backing,
            config_state,
            persist_config,
            runtime_conditions: Self::runtime_conditions(boot),
            g_iphone_start_delay,
        };
        run_boot_flow(&input, &actions)
    }

    pub fn boot_early() {
        let boot = match BootPlatform::detect() {
            v @ BootPlatform::Imx => {
                dmesg!("[boot] Platform: IMX6");
                ImxBootUtil::setup_usb();
                ImxBootUtil::setup_charger();
                ImxBootUtil::setup_rgb();
                v.params()
            }
            v @ BootPlatform::Ingenic => {
                dmesg!("[boot] Platform: Ingenic/Ultra");
                let _ = SystemUtil::write_file("/sys/class/leds/blue/brightness", "1");
                if let Some(_fork_guard) = SystemUtil::fork_guard() {
                    dmesg!("[boot] Modprobing jz4740_mmc");
                    let _ = ModprobeUtil::modprobe("jz4740_mmc");
                    dmesg!("[boot] Finished modprobing jz4740_mmc");
                }
                v.params()
            }
            v @ BootPlatform::V821 => {
                dmesg!("[boot] Platform: V821 beta");
                if let Some(_fork_guard) = SystemUtil::fork_guard() {
                    dmesg!("[boot] Modprobing sunxi-mmc");
                    let _ = ModprobeUtil::modprobe("sunxi-mmc");
                    dmesg!("[boot] Finished modprobing sunxi-mmc");
                }

                v.params()
            }
            v @ (BootPlatform::V851 | BootPlatform::V851SeYunlian) => {
                dmesg!("[boot] Platform: {v:?}");
                if let Some(_fork_guard) = SystemUtil::fork_guard() {
                    dmesg!("[boot] Modprobing sunxi-mmc");
                    let _ = ModprobeUtil::modprobe("sunxi-mmc");
                    dmesg!("[boot] Finished modprobing sunxi-mmc");
                }
                v.params()
            }
        };

        // One supervisor owns /dev/watchdog0 feeding from here through normal
        // operation and recovery transitions (health-based, no ready marker).
        Self::start_supervisor_best_effort(&boot);

        let target = boot.target;

        let mut persist_config = PersistConfig::default();
        let mut persist_backing = PersistBacking::Unverified;
        let mut config_state = ConfigState::Missing;
        if target != BootTarget::Recovery {
            match mount_persist_with_timeout(PERSIST_MOUNT_TIMEOUT) {
                Ok(backing) => {
                    persist_backing = backing;
                    if backing.is_verified_flash() {
                        dmesg!("[boot] /persist backing verified: expected flash volume");
                    } else {
                        dmesg!(
                            "[boot] /persist backing is {backing:?}, not verified flash; continuing diagnostically, remembered pairing will not persist"
                        );
                    }
                    if let Some(result) = Self::ensure_first_boot_identity(
                        &boot.platform,
                        backing,
                        |cmd| SystemUtil::run_shell_timeout(cmd, FIRST_BOOT_IDENTITY_TIMEOUT),
                    ) {
                        match result {
                            Ok(()) => dmesg!("[boot] Device identity first-boot ensure: OK"),
                            Err(err) => {
                                dmesg!("[boot] Device identity first-boot ensure failed: {err}")
                            }
                        }
                    }
                    let (loaded, state) = PersistConfig::load_with_status();
                    persist_config = loaded;
                    config_state = state;
                    if config_state == ConfigState::Corrupt {
                        dmesg!("[boot] /persist/config.txt corrupt; CarPlay will not start");
                    }
                }
                Err(err) => {
                    // A timed-out mount must not trap boot before fallback.
                    // Leave config defaults/Missing and let receiver admission
                    // reject Unverified persist into recovery USB.
                    dmesg!(
                        "[boot] Failed to mount /persist within timeout: {err}; backing unverified, continuing diagnostically"
                    );
                }
            }
        }

        // Naming unification is opt-in via the persisted prop store. Read it
        // only after the /persist mount attempt, and never in recovery where
        // /persist is intentionally unmounted. A missing/untrusted prop file
        // safely falls back to the built-in default (false).
        let unify_device_names = target != BootTarget::Recovery
            && crate::web::props::PropStore::load().get("unify_device_names") == Some("true");

        let boot_params = BootParams::load();
        if let Some(issue) = boot_params.boot_delay_issue() {
            dmesg!("[boot] DT boot-params/boot-delay: {issue}");
        }
        if let Some(issue) = boot_params.mmc_issue() {
            dmesg!("[boot] DT boot-params/mmc-async-probe: {issue}");
        }
        let requested_delay = u64::from(persist_config.g_iphone_start_delay.unwrap_or(0))
            .saturating_add(u64::from(boot_params.boot_delay));
        let g_iphone_start_delay = crate::boot::boot_flow::clamp_g_iphone_start_delay(
            persist_config.g_iphone_start_delay,
            boot_params.boot_delay,
        );
        if requested_delay > g_iphone_start_delay {
            dmesg!(
                "[boot] g_iphone/boot start delay {requested_delay}s clamped to {g_iphone_start_delay}s for supervision grace"
            );
        }

        let ssid = persist_config.wifi_ssid_with_unify("_AP", unify_device_names);
        let ssid_p2p = persist_config.wifi_ssid_with_unify("_P2P", unify_device_names);
        let pass = persist_config.wifi_password();
        let default_channel = if Flash::is_ultra() { "48" } else { "36" };
        let channel = persist_config.wifi_channel(default_channel);
        let name = persist_config.bluetooth_name_with_unify(unify_device_names);
        let wlan0 = "wlan0";
        let p2p0 = "p2p0";
        let hci0 = "hci0";

        dmesg!("[boot] Boot mode: {target:?}");

        // Boot flow
        // +---------------------+
        // | Start boot sequence |
        // +----------+----------+
        //            |
        //            v
        // +-------------------------------------+
        // | 1) fix_lo_iface()                   |
        // |    - ensure/create loopback 'lo'    |
        // +----------+--------------------------+
        //            |
        //            v
        // +---------------------+
        // | 2) Apply sysctls    |
        // +----------+----------+
        //            |
        //            v
        // +-------------------------------+
        // | 3) Branch by BootTarget       |
        // +---------------+---------------+
        //                 |
        //      +----------+----------+
        //      |                     |
        //      v                     v
        // +-----------+       +--------------------+
        // | CatPlay   |       | Recovery           |
        // | - modprobe|       | - skip g_iphone    |
        // |   g_iphone|       | - skip CatPlay     |
        // | - boot    |       | - start USB gadget |
        // |   CatPlay |       +---------+----------+
        // +-----+-----+                 |
        //       |                       |
        //       +-----------+-----------+
        //                   |
        //                   v
        // +--------------------------------------+
        // | 4) Start early radio init (bg fork)  |
        // +------------------+-------------------+
        //                    |
        //                    v
        // +--------------------------------------+
        // | 5) Mount /persist + persist overlays |
        // +------------------+-------------------+
        //                    |
        //                    v
        // +--------------------------------------+
        // | 6) Full radio init + start hostapd   |
        // +------------------+-------------------+
        //                    |
        //                    v
        //        +-----------+------------+
        //        | Radio started OK?      |
        //        +-----------+------------+
        //                    |
        //          +---------+---------+
        //          |                   |
        //          v                   v
        // +--------------------+   +------------------------------+
        // | Continue normal    |   | Start USB recovery gadget    |
        // | operation          |   | (if not already started)     |
        // +--------------------+   +------------------------------+

        BootRadio::fix_lo_iface();

        if let Err(err) = apply_sysctl(boot.sysctls) {
            dmesg!("[boot] Failed to fully apply sysctls: {err}");
        }

        if boot.spawn_legacy_debug_telnet() {
            if let Some(_fork_guard) = SystemUtil::fork_guard() {
                if let Ok(t) = TelnetServer::new(4444) {
                    let _ = t.run_forked();
                }
                return;
            }
        } else {
            dmesg!("[boot] Unauthenticated debug Telnet disabled on Yunlian AP");
        }

        if let Some(_fork_guard) = SystemUtil::fork_guard() {
            SystemUtil::set_sched_idle();
            dmesg!("[boot] Start readahead");

            for p in boot.readahead.iter() {
                let path = p.as_str();
                dmesg!("[boot] Start readahead of {path}");
                SystemUtil::readahead(path);
                dmesg!("[boot] Finish readahead of {path}");
            }
            dmesg!("[boot] Finish readahead");
            return;
        }

        if let Some(_fork_guard) = SystemUtil::fork_guard() {
            BootRadio::patch_bluez_config(name);
            BootRadio::boot_radio_early();
            return;
        }

        if boot.platform == BootPlatform::V851SeYunlian {
            let persist_outcome = PersistOutcome {
                backing: persist_backing,
                bluetooth_bind_verified: mount_persist_overlays(),
            };
            if persist_outcome.verified_for_remembered_pairing() {
                dmesg!(
                    "[boot] Bluetooth storage verified persistent (flash backing + bind); remembered pairing usable"
                );
            } else {
                dmesg!(
                    "[boot] Bluetooth storage not verified persistent (backing {:?}, bind_verified {}); pairing diagnostic/ephemeral only",
                    persist_outcome.backing,
                    persist_outcome.bluetooth_bind_verified
                );
            }
            let outcome = Self::run_yunlian_boot_flow(
                &boot,
                persist_backing,
                &persist_config,
                config_state,
                ssid.as_str(),
                pass,
                name,
                channel,
                g_iphone_start_delay,
            );
            let _ = Self::apply_boot_flow_diagnostics(outcome, Self::recovery_verified);
            if !outcome.is_carplay_running() {
                dmesg!("[boot] Boot flow ended in USB recovery/diagnostics: {outcome:?}");
            }
            // Bind web UI once; parent/child isolation keeps CarPlay and
            // recovery independent of a web server crash or bind failure.
            Self::start_web_best_effort();
            return;
        }

        let runtime_conditions = Self::runtime_conditions(&boot);
        let receiver_admission =
            decide_receiver_admission(&boot, persist_backing, runtime_conditions);

        let mut recovery_attempted = false;
        let g_iphone_params = if target == BootTarget::CatPlay {
            match receiver_admission {
                crate::boot::boot_platform::ReceiverAdmission::Allowed { udc, .. } => Some(
                    Self::format_g_iphone_params(udc, boot.main_rs_name)
                        .expect("g_iphone args too long"),
                ),
                crate::boot::boot_platform::ReceiverAdmission::Denied(_) => None,
            }
        } else {
            None
        };

        if target == BootTarget::CatPlay {
            match receiver_admission {
                crate::boot::boot_platform::ReceiverAdmission::Denied(reason) => {
                    dmesg!(
                        "[boot] CatPlay disabled: board-scoped admission denied ({reason:?}); diagnostic USB retained"
                    );
                }
                crate::boot::boot_platform::ReceiverAdmission::Allowed { .. } => {
                    dmesg!("[boot] Loading g_iphone");
                    if g_iphone_start_delay == 0 {
                        if let Some(params) = g_iphone_params.as_ref() {
                            let _ = SystemUtil::modprobe_with_params("g_iphone", params);
                        }
                        dmesg!("[boot] Loading g_iphone done");
                    } else {
                        dmesg!(
                            "[boot] g_iphone load and CatPlay start deferred by {g_iphone_start_delay}s"
                        );
                    }
                }
            }
        } else if target == BootTarget::Recovery {
            if boot.platform == BootPlatform::V851SeYunlian {
                Self::set_diagnostics_active(true);
            }
            dmesg!("[boot] Starting USB recovery gadget");
            let _ = Self::start_recovery_serialized(&boot);
            recovery_attempted = true;
        }

        let persist_outcome = PersistOutcome {
            backing: persist_backing,
            bluetooth_bind_verified: mount_persist_overlays(),
        };
        if persist_outcome.verified_for_remembered_pairing() {
            dmesg!(
                "[boot] Bluetooth storage verified persistent (flash backing + bind); remembered pairing usable"
            );
        } else {
            dmesg!(
                "[boot] Bluetooth storage not verified persistent (backing {:?}, bind_verified {}); pairing diagnostic/ephemeral only",
                persist_outcome.backing,
                persist_outcome.bluetooth_bind_verified
            );
        }

        if target == BootTarget::CatPlay
            && let crate::boot::boot_platform::ReceiverAdmission::Allowed { udc, mfi_bus, mfi_dev_addr } =
                receiver_admission
        {
            if persist_config.log_persist {
                if SystemUtil::run_shell("cat /proc/kmsg >> /persist/dmesg.log 2>&1 &").is_err() {
                    dmesg!("[boot] Failed to start persistent kernel log capture");
                }
                if SystemUtil::unlink_if_exists("/var/log/catplay.log").is_err()
                    || SystemUtil::ensure_symlink("/persist/catplay.log", "/var/log/catplay.log")
                        .is_err()
                {
                    dmesg!("[boot] Failed to redirect CatPlay log to /persist");
                }
            }

            let cfg = CatplayConfig {
                // Would be better to check radio chip against p2p whitelist first
                // but for now CatPlay forks too early to do that
                ssid: if boot.p2p_catplay {
                    ssid_p2p.as_str()
                } else {
                    ssid.as_str()
                },
                wpa_passphrase: pass,
                wlan_dev: if boot.p2p_catplay { p2p0 } else { wlan0 },
                hci_dev: hci0,
                name,
                udc,
                udc_extra: boot.extra_udc,
                mfi_bus,
                mfi_dev_addr,
                mfi_selftest: boot.platform == BootPlatform::V851SeYunlian,
                // Yunlian's AP must not expose the MFi signer. Loopback allows
                // any future local RPC consumer without changing other boards.
                mfi_server_bind: if boot.platform == BootPlatform::V851SeYunlian {
                    "127.0.0.1:9000"
                } else {
                    "0.0.0.0:9000"
                },
                disable_gadget: false,
                channel: Some(channel),
            };
            if g_iphone_start_delay != 0 {
                if let Some(_fork_guard) = SystemUtil::fork_guard() {
                    SystemUtil::sleep(Duration::from_secs(g_iphone_start_delay));
                    if let Some(params) = g_iphone_params.as_ref() {
                        let _ = SystemUtil::modprobe_with_params("g_iphone", params);
                    }
                    dmesg!("[boot] Delayed g_iphone load finished");
                    if let Err(err) = CatPlay::start(
                        &cfg,
                        persist_config.rust_log_level.as_deref(),
                        persist_config.catplay_tracing,
                    ) {
                        dmesg!("Failed to boot catplay, continuing anyway: {err}");
                    }
                    return;
                }
            } else if let Err(err) = CatPlay::start(
                &cfg,
                persist_config.rust_log_level.as_deref(),
                persist_config.catplay_tracing,
            ) {
                dmesg!("Failed to boot catplay, continuing anyway: {err}");
            }
        }

        let mut radio_started = true;
        let mut p2p_started = false;

        let mut radio = None;
        match BootRadio::boot_radio(name) {
            Ok(v) => {
                radio.replace(v);
            }
            Err(err) => {
                dmesg!("[boot] Failed to setup radio: {err:?}");
                radio_started = false;
            }
        }

        if boot.p2p_allow
            && let Some(radio) = radio
            && boot.p2p_whitelist.contains(&radio)
        {
            match BootRadio::boot_radio_p2p() {
                Ok(_) => {
                    match Hostapd::start_p2p(
                        P2P_ULTRA,
                        &HostapdConfigParams {
                            ssid: ssid_p2p.as_str(),
                            wpa_passphrase: pass,
                            channel_override: Some(channel),
                            // P2P_ULTRA is the V851SE/AIC path; use the single
                            // operator-configured country. Other platforms do not
                            // use this P2P template.
                            regulatory_country: Some(crate::boot::hostapd::DEFAULT_REGULATORY_COUNTRY),
                        },
                    ) {
                        Ok(_) => {
                            dmesg!("[boot] Started p2p radio");
                            p2p_started = true;
                        }
                        Err(err) => {
                            dmesg!("[boot] Failed to start wpa supplicant: {err}");
                            radio_started = false;
                        }
                    }
                }
                Err(err) => {
                    dmesg!("[boot] Failed to setup p2p radio: {err:?}");
                    radio_started = false;
                }
            }
        }

        if radio_started
            && let Some(radio) = radio
            && !(p2p_started && boot.p2p_without_hostapd)
            && let Err(err) = Hostapd::start(
                match_hostapd_template(radio),
                &HostapdConfigParams {
                    ssid: ssid.as_str(),
                    wpa_passphrase: pass,
                    channel_override: Some(channel),
                    // Only the V851SE/AIC ULTRA path uses the operator-recorded
                    // country. IMX/RTL templates keep their own defaults.
                    regulatory_country: match radio {
                        crate::radio::Radio::AIC8800D80 => Some(crate::boot::hostapd::DEFAULT_REGULATORY_COUNTRY),
                        _ => None,
                    },
                },
            )
        {
            dmesg!("[boot] Failed to start hostapd: {err}");
            radio_started = false;
        }

        match radio_started {
            true => {
                dmesg!("[boot] Successful radio start");
            }
            false => {
                dmesg!("[boot] Failed radio start; starting USB recovery gadget");
                if !recovery_attempted {
                    let _ = Self::start_recovery_serialized(&boot);
                    recovery_attempted = true;
                }
            }
        }

        if radio_started
            && !recovery_attempted
            && let Some(_fork_guard) = SystemUtil::fork_guard()
        {
            SystemUtil::sleep(Duration::from_millis(10000));
            let test = if p2p_started {
                SystemUtil::run_shell("ps | grep wpa_supplicant | grep -v grep")
            } else if Self::hostapd_process_alive() {
                Ok(())
            } else {
                Err("hostapd not alive")
            };
            if test.is_err() {
                dmesg!("[boot] Hostapd has crashed post-start! Starting recovery...");
                let _ = Self::start_recovery_serialized(&boot);
                recovery_attempted = true;
            } else {
                dmesg!("[boot] Hostapd seems stable, no need to start recovery")
            }
        }
        let _ = recovery_attempted;
    }

    pub fn set_diagnostics_active(active: bool) {
        DIAGNOSTICS_ACTIVE.store(active, Ordering::Relaxed);
        set_marker_at(DIAGNOSTICS_MARKER_PATH, active);
    }

    /// Decide whether a completed boot flow should set or clear diagnostics.
    /// A verified recovery always wins over a stale CarPlay boot-flow outcome.
    fn boot_flow_diagnostics_action(
        outcome: BootFlowOutcome,
        recovery_verified: bool,
    ) -> Option<bool> {
        if outcome.is_carplay_running() {
            if recovery_verified { None } else { Some(false) }
        } else {
            Some(true)
        }
    }

    /// Serialize the boot-flow diagnostics decision with 0x99/supervisor
    /// recovery transitions so a slow boot cannot clear an in-flight or
    /// already verified recovery marker outside the single transition lock.
    fn apply_boot_flow_diagnostics(
        outcome: BootFlowOutcome,
        recovery_verified: impl FnOnce() -> bool,
    ) -> Option<bool> {
        match Self::acquire_transition_lock() {
            Ok(_lock) => {
                let verified_recovery = outcome.is_carplay_running() && recovery_verified();
                let action = Self::boot_flow_diagnostics_action(outcome, verified_recovery);
                match action {
                    Some(active) => Self::set_diagnostics_active(active),
                    None => dmesg!(
                        "[boot] CarPlay boot flow finished while verified recovery owns diagnostics; preserving recovery marker"
                    ),
                }
                action
            }
            Err(err) => {
                dmesg!(
                    "[boot] ERROR: diagnostics transition lock unavailable: {err}; preserving current diagnostics state"
                );
                None
            }
        }
    }

    pub fn diagnostics_active() -> bool {
        DIAGNOSTICS_ACTIVE.load(Ordering::Relaxed) || marker_exists_at(DIAGNOSTICS_MARKER_PATH)
    }

    fn recovery_gadget_ready() -> bool {
        let path = "/sys/kernel/config/usb_gadget/ncm_gadget/UDC";
        SystemUtil::read_file::<64>(path)
            .map(|value| !value.trim().is_empty())
            .unwrap_or(false)
    }

    fn hostapd_process_alive() -> bool {
        let mut pids = [0i32; 8];
        let Ok(count) = SystemUtil::proc_pids_for_comm("/proc", "hostapd", &mut pids) else {
            return false;
        };
        for &pid in &pids[..count] {
            if SystemUtil::proc_pid_cmdline_matches("/proc", pid, SystemUtil::proc_cmdline_is_hostapd)
            {
                return true;
            }
        }
        false
    }

    fn collect_port22_listen_inodes(
        proc_root: &str,
        inodes: &mut [u64],
    ) -> Result<usize, &'static str> {
        let mut count = 0usize;
        let tcp = format!(128; "{proc_root}/net/tcp").map_err(|_| "proc path too long")?;
        let found = SystemUtil::proc_net_listen_inodes_file(
            tcp.as_str(),
            "0016",
            &mut inodes[count..],
        )?;
        count += found;
        let tcp6 = format!(128; "{proc_root}/net/tcp6").map_err(|_| "proc path too long")?;
        if SystemUtil::path_exists(tcp6.as_str()).unwrap_or(false) {
            let found = SystemUtil::proc_net_listen_inodes_file(
                tcp6.as_str(),
                "0016",
                &mut inodes[count..],
            )?;
            count += found;
        }
        Ok(count)
    }

    fn port_22_listening_by_pid_in(proc_root: &str, pid: libc::pid_t) -> bool {
        let mut inodes = [0u64; 16];
        let Ok(count) = Self::collect_port22_listen_inodes(proc_root, &mut inodes) else {
            return false;
        };
        if count == 0 {
            return false;
        }
        let Ok(fd_path) = format!(128; "{proc_root}/{pid}/fd") else {
            return false;
        };
        SystemUtil::proc_dir_owns_socket_inodes(fd_path.as_str(), &inodes[..count])
            .unwrap_or(false)
    }

    fn dropbear_pid_bound_to_in(
        proc_root: &str,
        pidfile: &str,
        iface: &str,
    ) -> Option<libc::pid_t> {
        Self::pidfile_process_matches_in(proc_root, pidfile, |cmdline| {
            SystemUtil::proc_cmdline_is_dropbear(cmdline, iface)
        })
    }

    /// Pidfile PID is live, has the expected dropbear -l <iface> cmdline, and
    /// owns every :22 LISTEN socket inode. Session child processes are allowed.
    fn dropbear_ready_in(proc_root: &str, pidfile: &str, iface: &str) -> bool {
        let Some(pid) = Self::dropbear_pid_bound_to_in(proc_root, pidfile, iface) else {
            return false;
        };
        Self::port_22_listening_by_pid_in(proc_root, pid)
    }

    fn dropbear_ready_for_iface(iface: &str) -> bool {
        Self::dropbear_ready_in("/proc", DROPBEAR_PIDFILE_PATH, iface)
    }

    /// Recovery counts as verified only when diagnostics mode owns a bound
    /// NCM gadget and the one live Dropbear is bound to that exact iface and
    /// owns a real :0016 LISTEN socket.
    fn recovery_verified() -> bool {
        if !Self::diagnostics_active() || !Self::recovery_gadget_ready() {
            return false;
        }
        let Some(iface) = Self::diagnostic_gadget_iface() else {
            return false;
        };
        Self::dropbear_ready_for_iface(iface.as_str())
    }

    /// Single health definition for the watchdog supervisor.
    fn supervisor_healthy() -> bool {
        if Self::recovery_verified() {
            return true;
        }
        Self::catplay_process_alive() && Self::hostapd_process_alive()
    }

    fn start_supervisor_best_effort(boot: &Boot<'_>) {
        match Watchdog::open() {
            Ok(watchdog) => {
                dmesg!("[watchdog] Opened /dev/watchdog0; starting supervisor");
                match watchdog.spawn_child(move |wd| -> core::convert::Infallible {
                    match Self::run_supervisor(wd, boot) {}
                }) {
                    Ok(pid) => dmesg!("[supervisor] started pid={pid}"),
                    Err(err) => dmesg!("<4>[watchdog] WARN: {err}"),
                }
            }
            Err(_) => {
                let errno = unsafe { *libc::__errno_location() };
                dmesg!("<4>[watchdog] WARN: cannot open /dev/watchdog0 (errno={errno})");
            }
        }
    }

    fn acquire_transition_lock() -> Result<SmallFd, &'static str> {
        let fd = SmallFd::open_with_flags(
            TRANSITION_LOCK_PATH,
            libc::O_RDWR | libc::O_CREAT | libc::O_CLOEXEC | libc::O_NOFOLLOW,
        )?;
        loop {
            let rc = unsafe { libc::flock(fd.raw_fd(), libc::LOCK_EX) };
            if rc == 0 {
                return Ok(fd);
            }
            if unsafe { *libc::__errno_location() } == libc::EINTR {
                continue;
            }
            return Err("transition lock failed");
        }
    }

    fn spawn_recovery_attempt_child(boot: &Boot<'_>) -> Result<libc::pid_t, &'static str> {
        let pid = unsafe { libc::fork() };
        if pid < 0 {
            return Err("failed to fork recovery attempt");
        }
        if pid == 0 {
            let verified = Self::attempt_recovery_once(boot);
            dmesg!("[supervisor] one recovery attempt finished: verified={verified}");
            unsafe { libc::_exit(0) };
        }
        Ok(pid)
    }

    fn teardown_failed_recovery() {
        let _ = Self::stop_dropbear_locked();
        RecoveryGadget::teardown_recovery_best_effort();
        Self::set_diagnostics_active(false);
    }

    fn attempt_recovery_once_locked(boot: &Boot<'_>) -> bool {
        if Self::recovery_verified() {
            return true;
        }
        Self::set_diagnostics_active(true);
        if !Self::recovery_gadget_ready() {
            let outcome = Self::start_recovery_if_admitted(boot);
            if !outcome.is_verified() {
                RecoveryGadget::teardown_recovery_best_effort();
                Self::set_diagnostics_active(false);
                return false;
            }
        }
        match Self::restart_diagnostics_dropbear_locked() {
            Ok(()) if Self::recovery_verified() => true,
            Ok(()) => {
                dmesg!("[boot] ERROR: recovery gadget up but diagnostics SSH not verified");
                Self::teardown_failed_recovery();
                false
            }
            Err(err) => {
                dmesg!("[boot] ERROR: recovery USB up but diagnostics SSH failed: {err}");
                Self::teardown_failed_recovery();
                false
            }
        }
    }

    /// One bounded recovery transition; serialized with all Dropbear/gadget changes.
    fn attempt_recovery_once(boot: &Boot<'_>) -> bool {
        match Self::acquire_transition_lock() {
            Ok(_lock) => Self::attempt_recovery_once_locked(boot),
            Err(err) => {
                dmesg!("[boot] ERROR: cannot acquire recovery transition lock: {err}");
                false
            }
        }
    }

    /// Runtime 0x99 entrypoint: one bounded recovery attempt under the single lock.
    pub fn perform_runtime_recovery(boot: &Boot<'_>) -> bool {
        Self::attempt_recovery_once(boot)
    }

    fn stop_feeding_forever(recovery_child: Option<libc::pid_t>) -> ! {
        if let Some(pid) = recovery_child {
            unsafe {
                libc::kill(pid, libc::SIGKILL);
                libc::waitpid(pid, core::ptr::null_mut(), 0);
            }
        }
        dmesg!(
            "[supervisor] ERROR: unhealthy and recovery not verified; stopping watchdog feeds (fd kept open, no magic close)"
        );
        // Never write the magic close byte; CONFIG_WATCHDOG_NOWAYOUT=y leaves
        // the hardware watchdog armed to reset the SoC.
        loop {
            SystemUtil::sleep(Duration::from_secs(3600));
        }
    }

    fn run_supervisor(watchdog: &Watchdog, boot: &Boot<'_>) -> ! {
        let Some(start) = monotonic_ms() else {
            dmesg!("[supervisor] ERROR: monotonic clock unavailable at start; stopping feeds");
            Self::stop_feeding_forever(None);
        };
        let mut state = SupervisorState::new(start);
        let mut recovery_child: Option<libc::pid_t> = None;
        let mut healthy_streak: u32 = 0;
        let mut fel_marker_cleared = false;
        let mut last_catplay_pid = Self::catplay_pid();
        let mut service_restarts: u64 = 0;
        let _ = SystemUtil::write_file(SERVICE_RESTARTS_PATH, "0");
        loop {
            let current_catplay_pid = Self::catplay_pid();
            if let (Some(old), Some(new)) = (last_catplay_pid, current_catplay_pid) {
                if old != new {
                    service_restarts = service_restarts.saturating_add(1).min(100_000_000);
                    if let Ok(text) = format!(24; "{}", service_restarts) {
                        if let Err(err) = SystemUtil::write_file(SERVICE_RESTARTS_PATH, text.as_str()) {
                            dmesg!("<4>[supervisor] WARN: restart counter write failed: {err}");
                        }
                    }
                }
            }
            if current_catplay_pid.is_some() {
                last_catplay_pid = current_catplay_pid;
            }
            let Some(now) = monotonic_ms() else {
                dmesg!("[supervisor] ERROR: monotonic clock unavailable; stopping feeds");
                Self::stop_feeding_forever(recovery_child.take());
            };
            let healthy = Self::supervisor_healthy();
            if healthy {
                healthy_streak = healthy_streak.saturating_add(1);
            } else {
                healthy_streak = 0;
            }
            match state.step(now, healthy) {
                SupervisorAction::Feed => {
                    if crate::boot::fel_guard::fel_clear_gate(healthy_streak, fel_marker_cleared) {
                        match crate::boot::fel_guard::clear_if_armed() {
                            Ok(crate::boot::fel_guard::FelClearOutcome::Cleared) => {
                                fel_marker_cleared = true;
                                dmesg!(
                                    "[fel] cleared RTC GP2 FEL guard after {healthy_streak} healthy supervisor samples"
                                );
                            }
                            Ok(crate::boot::fel_guard::FelClearOutcome::AlreadyDisarmed(value)) => {
                                fel_marker_cleared = true;
                                dmesg!(
                                    "[fel] RTC GP2 FEL marker already disarmed (value={value:#x})"
                                );
                            }
                            Err(err) => {
                                dmesg!("<4>[fel] WARN: RTC GP2 FEL guard clear failed: {err}");
                            }
                        }
                    }
                    if let Err(err) = watchdog.feed() {
                        dmesg!("<4>[watchdog] WARN: {err}");
                    }
                }
                SupervisorAction::AttemptRecovery => {
                    match Self::spawn_recovery_attempt_child(boot) {
                        Ok(pid) => {
                            dmesg!("[supervisor] unhealthy after grace; one recovery attempt pid={pid}");
                            recovery_child = Some(pid);
                            if let Err(err) = watchdog.feed() {
                                dmesg!("<4>[watchdog] WARN: {err}");
                            }
                        }
                        Err(err) => {
                            dmesg!("[supervisor] ERROR: recovery attempt fork failed: {err}");
                            let _ = state.recovery_attempt_failed();
                        }
                    }
                }
                SupervisorAction::StopFeeding => {
                    Self::stop_feeding_forever(recovery_child.take());
                }
            }
            if let Some(pid) = recovery_child {
                let mut status: libc::c_int = 0;
                let ret = unsafe { libc::waitpid(pid, &mut status, libc::WNOHANG) };
                let exited = ret == pid
                    || (ret < 0 && unsafe { *libc::__errno_location() } != libc::EINTR);
                if exited {
                    recovery_child = None;
                    if !Self::supervisor_healthy() {
                        dmesg!(
                            "[supervisor] recovery attempt exited without verified recovery; stopping feeds"
                        );
                        let _ = state.recovery_attempt_failed();
                    }
                }
            }
            SystemUtil::sleep(SUPERVISOR_TICK);
        }
    }

    /// Start the unauthenticated local WebUI. Called once on the Yunlian boot
    /// path regardless of CarPlay/recovery outcome. Failures are logged only:
    /// the web server can never block or tear down CarPlay or recovery USB.
    pub fn start_web_best_effort() {
        match crate::web::WebServer::new_local_diagnostics(WEB_PORT) {
            Ok(server) => match server.run_forked() {
                Ok(()) => dmesg!("[boot] Web UI listening on port {WEB_PORT} (AP 192.168.50.2 local diagnostics)"),
                Err(err) => dmesg!("[boot] ERROR: Web UI fork failed: errno {}", err.0),
            },
            Err(err) => dmesg!("[boot] ERROR: Web UI bind failed: errno {}", err.0),
        }
    }

    fn interface_exists(iface: &str) -> bool {
        if !valid_ssh_iface(iface) {
            return false;
        }
        format!(64; "/sys/class/net/{iface}")
            .map(|path| Self::path_exists(path.as_str()))
            .unwrap_or(false)
    }

    fn stop_dropbear_locked() -> Result<(), &'static str> {
        let first = SystemUtil::proc_count_comm("/proc", "dropbear")?;
        if first == 0 {
            let _ = SystemUtil::unlink_if_exists(DROPBEAR_PIDFILE_PATH);
            return Ok(());
        }
        SystemUtil::proc_signal_comm("/proc", "dropbear", libc::SIGTERM)?;
        for _ in 0..DROPBEAR_STOP_WAIT_STEPS {
            let count = SystemUtil::proc_count_comm("/proc", "dropbear")?;
            if count == 0 {
                let _ = SystemUtil::unlink_if_exists(DROPBEAR_PIDFILE_PATH);
                return Ok(());
            }
            SystemUtil::sleep(Duration::from_millis(DROPBEAR_STOP_WAIT_MS));
        }
        SystemUtil::proc_signal_comm("/proc", "dropbear", libc::SIGKILL)?;
        for _ in 0..DROPBEAR_STOP_WAIT_STEPS {
            let count = SystemUtil::proc_count_comm("/proc", "dropbear")?;
            if count == 0 {
                let _ = SystemUtil::unlink_if_exists(DROPBEAR_PIDFILE_PATH);
                return Ok(());
            }
            SystemUtil::sleep(Duration::from_millis(DROPBEAR_STOP_WAIT_MS));
        }
        Err("cannot confirm all dropbear processes stopped")
    }

    fn wait_dropbear_ready(iface: &str) -> bool {
        for _ in 0..DROPBEAR_LISTEN_POLLS {
            if Self::dropbear_ready_for_iface(iface) {
                return true;
            }
            SystemUtil::sleep(Duration::from_millis(DROPBEAR_LISTEN_POLL_MS));
        }
        Self::dropbear_ready_for_iface(iface)
    }

    fn start_dropbear_mode_locked(mode: SshMode, iface: &str) -> Result<(), &'static str> {
        if mode == SshMode::Off {
            return Ok(());
        }
        for _ in 0..DROPBEAR_START_ATTEMPTS {
            if mode == SshMode::Wifi && Self::diagnostics_active() {
                return Ok(());
            }
            if !Self::interface_exists(iface) {
                SystemUtil::sleep(Duration::from_millis(100));
                continue;
            }
            let result = match mode {
                SshMode::Diagnostics => SystemUtil::run_shell_with_env_timeout(
                    "/etc/init.d/dropbear start",
                    &[
                        ("C2A_SSH_OWNER", "carlinkit_otalib"),
                        ("C2A_SSH_MODE", "diagnostics"),
                        ("C2A_DIAGNOSTICS_IFACE", iface),
                    ],
                    DROPBEAR_START_TIMEOUT,
                ),
                SshMode::Wifi => SystemUtil::run_shell_with_env_timeout(
                    "/etc/init.d/dropbear start",
                    &[
                        ("C2A_SSH_OWNER", "carlinkit_otalib"),
                        ("C2A_SSH_MODE", "wifi"),
                    ],
                    DROPBEAR_START_TIMEOUT,
                ),
                SshMode::Off => return Ok(()),
            };
            if result.is_ok() && Self::wait_dropbear_ready(iface) {
                if mode == SshMode::Wifi && Self::diagnostics_active() {
                    let _ = Self::stop_dropbear_locked();
                    return Ok(());
                }
                return Ok(());
            }
            Self::stop_dropbear_locked()?;
            if mode == SshMode::Wifi && Self::diagnostics_active() {
                return Ok(());
            }
            SystemUtil::sleep(Duration::from_millis(100));
        }
        Err("Dropbear failed to become ready after bounded retries")
    }

    fn start_dropbear_wifi_locked() -> Result<(), &'static str> {
        if Self::diagnostics_active() {
            return Ok(());
        }
        Self::stop_dropbear_locked()?;
        if Self::diagnostics_active() {
            return Ok(());
        }
        Self::start_dropbear_mode_locked(SshMode::Wifi, WIFI_SSH_IFACE)
    }

    pub fn start_dropbear_wifi() -> Result<(), &'static str> {
        let _lock = Self::acquire_transition_lock()?;
        Self::start_dropbear_wifi_locked()
    }

    fn restart_diagnostics_dropbear_locked() -> Result<(), &'static str> {
        let mut iface = None;
        for _ in 0..DROPBEAR_IFACE_POLLS {
            if let Some(found) = Self::diagnostic_gadget_iface() {
                iface = Some(found);
                break;
            }
            SystemUtil::sleep(Duration::from_millis(DROPBEAR_IFACE_POLL_MS));
        }
        let Some(iface) = iface else {
            dmesg!("[boot] ERROR: diagnostics gadget interface unavailable; refusing unbound Dropbear");
            return Err("diagnostics gadget interface unavailable");
        };
        Self::stop_dropbear_locked()?;
        Self::start_dropbear_mode_locked(SshMode::Diagnostics, iface.as_str())
    }

    pub fn restart_diagnostics_dropbear() -> Result<(), &'static str> {
        let _lock = Self::acquire_transition_lock()?;
        Self::restart_diagnostics_dropbear_locked()
    }

    /// Persisted WebUI SSH toggle runtime hook. Normal CarPlay honors the
    /// setting on wlan0 only; an active recovery USB session keeps its root
    /// login on the gadget interface and never opens Wi-Fi.
    pub fn apply_ssh_setting(enabled: bool) -> Result<(), &'static str> {
        let _lock = Self::acquire_transition_lock()?;
        if Self::diagnostics_active() {
            dmesg!("[web] SSH setting persisted; recovery USB Dropbear remains bound to gadget interface");
            return Ok(());
        }
        if enabled {
            Self::start_dropbear_wifi_locked()
        } else {
            Self::stop_dropbear_locked()
        }
    }

    pub(crate) fn recovery_blocks_persisted_config_write(
        recovery_boot: bool,
        method: &str,
        path: &str,
    ) -> bool {
        if recovery_boot
            && matches!(
                (method, path),
                ("POST", "/api/v1/phones/control") | ("PUT", "/api/v1/device/name")
            )
        {
            return true;
        }
        recovery_boot
            && method == "PUT"
            && matches!(
                path,
                "/prop/ssh_enabled"
                    | "/prop/unify_device_names"
                    | "/prop/native_dashboard"
                    | "/prop/force_avc"
                    | "/prop/pause_auto_connect"
                    | "/prop/audio_codec_profile"
                    | "/prop/audio_fallback"
                    | "/prop/audio_buffer_ms"
                    | "/prop/music_low_latency"
                    | "/prop/music_low_latency_target_ms"
                    | "/prop/music_adaptive_queue"
                    | "/prop/allow_phone_identifiers"
                    | "/prop/allow_log_export"
                    | "/prop/allow_quick_actions"
            )
    }

    /// In c2a_boot=recovery /persist is not mounted, so reject persisted
    /// config writes that would only land in tmpfs and pretend to persist.
    pub fn persisted_config_write_rejected(method: &str, path: &str) -> bool {
        let target = BootPlatform::detect().params().target;
        Self::recovery_blocks_persisted_config_write(target == BootTarget::Recovery, method, path)
    }

    /// Missing/unreadable/malformed persisted config follows the compiled
    /// default (on); only an explicit persisted `false` disables Wi-Fi SSH.
    pub(crate) fn ssh_enabled_from_value(value: Option<&str>) -> bool {
        value != Some("false")
    }

    fn persisted_ssh_enabled() -> bool {
        let store = crate::web::props::PropStore::load();
        Self::ssh_enabled_from_value(store.get("ssh_enabled"))
    }

    pub fn boot_late() {
        // Some timing or UPX issue used to make Dropbear crash on first start on MIPS so keeping this to be safe.
        let diagnostics = Self::diagnostics_active();
        let mode = if diagnostics {
            SshMode::Diagnostics
        } else {
            SshMode::from_state(false, Self::persisted_ssh_enabled())
        };
        let start_policy = |mode: SshMode| match mode {
            SshMode::Diagnostics => {
                if let Err(err) = Self::restart_diagnostics_dropbear() {
                    dmesg!("[boot] ERROR: diagnostics Dropbear failed: {err}");
                }
            }
            SshMode::Wifi => {
                if let Err(err) = Self::start_dropbear_wifi() {
                    dmesg!("[boot] ERROR: Wi-Fi SSH Dropbear failed: {err}");
                }
            }
            SshMode::Off => {
                dmesg!("[boot] Wi-Fi SSH disabled via WebUI setting ssh_enabled=false");
            }
        };
        match SystemUtil::fork_guard_checked() {
            Ok(Some(_fork_guard)) => start_policy(mode),
            Ok(None) => {}
            Err(errno) => {
                dmesg!(
                    "[boot] WARN: Dropbear helper fork failed ({errno}); applying SSH policy inline"
                );
                start_policy(mode);
            }
        }
    }

    fn diagnostic_gadget_iface() -> Option<String<16>> {
        let path = "/sys/kernel/config/usb_gadget/ncm_gadget/functions/ncm.usb0/ifname";
        let raw = SystemUtil::read_file::<32>(path).ok()?;
        let name = raw.trim();
        if !valid_ssh_iface(name) || !Self::path_exists(&format!(64; "/sys/class/net/{name}").ok()?) {
            return None;
        }
        let mut out = String::new();
        out.push_str(name).ok()?;
        Some(out)
    }
}

struct SystemBootFlowActions<'a> {
    boot: &'a Boot<'a>,
    cfg: CatplayConfig<'a>,
    rust_log_level: Option<&'a str>,
    catplay_tracing: bool,
}

impl<'a> BootFlowActions for SystemBootFlowActions<'a> {
    fn start_recovery(&self) -> RecoveryStartOutcome {
        BootUltra::start_recovery_serialized(self.boot)
    }

    fn wait(&self, duration: Duration) {
        SystemUtil::sleep(duration);
    }

    fn load_g_iphone(&self, params: &str) -> Result<(), &'static str> {
        if let Err(err) = SystemUtil::modprobe_with_params("g_iphone", params) {
            dmesg!("[boot] ERROR: g_iphone module load failed: {err:?}");
            return Err("g_iphone module load failed");
        }
        if !SystemUtil::path_exists("/sys/class/iphone/default").unwrap_or(false) {
            dmesg!("[boot] ERROR: g_iphone did not create /sys/class/iphone/default");
            return Err("g_iphone default device missing");
        }
        Ok(())
    }

    fn start_catplay(&self) -> Result<(), &'static str> {
        CatPlay::start(&self.cfg, self.rust_log_level, self.catplay_tracing)
    }

    fn catplay_running(&self) -> bool {
        BootUltra::catplay_process_alive()
    }

    fn start_radio(&self) -> Result<(), &'static str> {
        let radio = match BootRadio::boot_radio(self.cfg.name) {
            Ok(radio) => radio,
            Err(err) => {
                dmesg!("[boot] Failed to setup radio: {err:?}");
                return Err("radio setup failed");
            }
        };
        let mut p2p_started = false;
        if self.boot.p2p_allow && self.boot.p2p_whitelist.contains(&radio) {
            if let Err(err) = BootRadio::boot_radio_p2p() {
                dmesg!("[boot] Failed to setup p2p radio: {err:?}");
                return Err("p2p radio setup failed");
            }
            if let Err(err) = Hostapd::start_p2p(
                P2P_ULTRA,
                &HostapdConfigParams {
                    ssid: self.cfg.ssid,
                    wpa_passphrase: self.cfg.wpa_passphrase,
                    channel_override: self.cfg.channel,
                    regulatory_country: Some(crate::boot::hostapd::DEFAULT_REGULATORY_COUNTRY),
                },
            ) {
                dmesg!("[boot] Failed to start p2p hostapd: {err}");
                return Err("p2p hostapd failed");
            }
            p2p_started = true;
        }
        if !(p2p_started && self.boot.p2p_without_hostapd)
            && let Err(err) = Hostapd::start(
                match_hostapd_template(radio),
                &HostapdConfigParams {
                    ssid: self.cfg.ssid,
                    wpa_passphrase: self.cfg.wpa_passphrase,
                    channel_override: self.cfg.channel,
                    regulatory_country: match radio {
                        crate::radio::Radio::AIC8800D80 => {
                            Some(crate::boot::hostapd::DEFAULT_REGULATORY_COUNTRY)
                        }
                        _ => None,
                    },
                },
            )
        {
            dmesg!("[boot] Failed to start hostapd: {err}");
            return Err("hostapd failed");
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn yunlian_g_iphone_params_pass_captured_udc_and_role_switch_stem() {
        let profile = BootPlatform::boot_params_v851se_yunlian();
        let (udc, _, _) = profile.carplay_io().expect("captured Yunlian CarPlay IO");
        let params = BootUltra::format_g_iphone_params(udc, profile.main_rs_name).unwrap();
        assert_eq!(
            params.as_str(),
            "udc_name=musb-hdrc.2.auto device_name=default rs_name=4100000.usb"
        );
        // Boards without an explicit override omit rs_name= to preserve legacy mapping.
        let imx = BootPlatform::boot_params_imx();
        let imx_params =
            BootUltra::format_g_iphone_params(imx.main_udc.unwrap(), imx.main_rs_name).unwrap();
        assert_eq!(imx_params.as_str(), "udc_name=ci_hdrc.1 device_name=default");
    }

    struct CountingActions(core::cell::Cell<u32>);

    impl CountingActions {
        fn new() -> Self {
            Self(core::cell::Cell::new(0))
        }

        fn bump(&self) {
            self.0.set(self.0.get() + 1);
        }

        fn calls(&self) -> u32 {
            self.0.get()
        }
    }

    impl RecoveryUsbActions for CountingActions {
        fn modprobe(&self, _module: &str) -> Result<(), crate::ModprobeError> {
            self.bump();
            Ok(())
        }
        fn run_shell(&self, _cmd: &str) -> Result<(), &'static str> {
            self.bump();
            Ok(())
        }
        fn write_file(&self, _path: &str, _data: &str) -> Result<(), &'static str> {
            self.bump();
            Ok(())
        }
        fn unbind_udc(&self, _path: &str) -> Result<(), &'static str> {
            self.bump();
            Ok(())
        }
        fn read_file(&self, _path: &str) -> Result<heapless::String<64>, &'static str> {
            self.bump();
            let mut out = heapless::String::new();
            out.push_str("usb0\n").map_err(|_| "fixture ifname too long")?;
            Ok(out)
        }
        fn path_exists(&self, path: &str) -> Result<bool, &'static str> {
            self.bump();
            Ok(path == "/usr/sbin/udhcpd")
        }
        fn path_umount(&self, _path: &str) -> Result<(), &'static str> {
            self.bump();
            Ok(())
        }
        fn path_unlink(&self, _path: &str) -> Result<(), &'static str> {
            self.bump();
            Ok(())
        }
        fn path_rmdir(&self, _path: &str) -> Result<(), &'static str> {
            self.bump();
            Ok(())
        }
        fn ensure_symlink(&self, _target: &str, _link: &str) -> Result<(), &'static str> {
            self.bump();
            Ok(())
        }
        fn sleep(&self, _duration: Duration) {
            self.bump();
        }
        fn start_udhcpd(&self, _iface: &str) -> Result<(), &'static str> {
            self.bump();
            Ok(())
        }
    }

    #[test]
    fn yunlian_runtime_evidence_probe_is_not_a_static_constant() {
        // Host runs without the target sysfs nodes, so the real probe reports
        // Unproven here; source tests separately assert it checks actual paths.
        let profile = BootPlatform::boot_params_v851se_yunlian();
        assert_eq!(
            BootUltra::runtime_recovery_evidence(&profile),
            RecoveryEvidence::Unproven
        );
    }

    #[test]
    fn yunlian_recovery_admission_has_no_proof_or_persist_gate() {
        use crate::boot::boot_platform::RecoveryAdmission;

        let profile = BootPlatform::boot_params_v851se_yunlian();
        let actions = CountingActions::new();
        let outcome = BootUltra::start_recovery_with_actions(&profile, &actions);
        assert_eq!(outcome, RecoveryStartOutcome::Verified);
        assert!(actions.calls() > 0);
        assert_eq!(
            decide_recovery_admission(&profile),
            RecoveryAdmission::Allowed {
                udc: "musb-hdrc.2.auto",
                role_switch: "4100000.usb",
            }
        );
    }
    #[test]
    fn ssh_mode_defaults_on_and_diagnostics_always_binds_usb_only() {
        assert_eq!(SshMode::from_state(false, false), SshMode::Off);
        assert_eq!(SshMode::from_state(false, true), SshMode::Wifi);
        assert_eq!(SshMode::from_state(true, false), SshMode::Diagnostics);
        assert_eq!(SshMode::from_state(true, true), SshMode::Diagnostics);
        assert!(valid_ssh_iface("wlan0"));
        assert!(valid_ssh_iface("usb1"));
        for bad in ["", "usb 0", "usb0;reboot", "0123456789abcdef"] {
            assert!(!valid_ssh_iface(bad), "{bad:?}");
        }
        // Host test has no target sysfs ifname: must return None, never guess usb0.
        assert_eq!(BootUltra::diagnostic_gadget_iface(), None);
    }

    #[test]
    fn shared_diagnostics_marker_roundtrips_and_tolerates_missing() {
        let path = std::format!("/tmp/carlinkit-marker-test-{}", std::process::id());
        let _ = std::fs::remove_file(&path);
        assert!(!marker_exists_at(&path));
        set_marker_at(&path, true);
        assert!(marker_exists_at(&path));
        set_marker_at(&path, false);
        assert!(!marker_exists_at(&path));
        set_marker_at(&path, false);
        assert!(!marker_exists_at(&path));
        let _ = std::fs::remove_file(&path);
    }

    static TRANSITION_LOCK_TEST_SERIAL: std::sync::Mutex<()> = std::sync::Mutex::new(());

    #[test]
    fn transition_lock_serializes_concurrent_owners() {
        let _serial = TRANSITION_LOCK_TEST_SERIAL.lock().unwrap();
        let lock = BootUltra::acquire_transition_lock().expect("first lock");
        let (tx, rx) = std::sync::mpsc::channel();
        let handle = std::thread::spawn(move || {
            let _second = BootUltra::acquire_transition_lock().expect("second lock");
            tx.send(()).unwrap();
        });
        assert!(
            rx.recv_timeout(std::time::Duration::from_millis(120)).is_err(),
            "second transition owner must block while first holds the lock"
        );
        drop(lock);
        rx.recv_timeout(std::time::Duration::from_secs(2))
            .expect("second lock acquired after release");
        handle.join().unwrap();
    }

    #[test]
    fn dropbear_ready_accepts_session_children_and_rejects_other_listener() {
        let base = std::format!("/tmp/carlinkit-dropbear-proc-{}", std::process::id());
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(std::format!("{base}/net")).unwrap();
        let mut table = std::string::String::from(
            "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n",
        );
        for i in 0..60u32 {
            table.push_str(&std::format!(
                "{i:4}: 00000000:{:04X} 00000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 {} 1 0 100 0 0 10 0\n",
                20000 + i,
                5000 + i
            ));
        }
        table.push_str("  99: 00000000:0016 00000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 4242 1 0 100 0 0 10 0\n");
        std::fs::write(std::format!("{base}/net/tcp"), &table).unwrap();
        let listener = std::format!("{base}/555");
        std::fs::create_dir_all(std::format!("{listener}/fd")).unwrap();
        std::fs::write(std::format!("{listener}/comm"), "dropbear\n").unwrap();
        std::fs::write(std::format!("{listener}/stat"), "555 (dropbear) S 1 1 1 0 -1\n").unwrap();
        std::fs::write(
            std::format!("{listener}/cmdline"),
            b"/usr/sbin/dropbear\0-P\0/var/run/dropbear.pid\0-r\0/key\0-p\022\0-B\0-l\0usb1\0",
        )
        .unwrap();
        std::os::unix::fs::symlink("socket:[4242]", std::format!("{listener}/fd/5")).unwrap();
        // Active SSH session child: extra live dropbear process, no listener fd.
        let session = std::format!("{base}/556");
        std::fs::create_dir_all(&session).unwrap();
        std::fs::write(std::format!("{session}/comm"), "dropbear\n").unwrap();
        std::fs::write(std::format!("{session}/stat"), "556 (dropbear) S 555 1 1 0 -1\n").unwrap();
        std::fs::write(std::format!("{session}/cmdline"), b"/usr/sbin/dropbear\0").unwrap();
        let pidfile = std::format!("{base}/dropbear.pid");
        std::fs::write(&pidfile, "555\n").unwrap();

        assert!(BootUltra::dropbear_ready_in(&base, pidfile.as_str(), "usb1"));
        assert!(!BootUltra::dropbear_ready_in(&base, pidfile.as_str(), "wlan0"));

        // Another process owning a :22 LISTEN socket fails closed.
        let rogue = std::format!("{base}/777");
        std::fs::create_dir_all(std::format!("{rogue}/fd")).unwrap();
        std::fs::write(std::format!("{rogue}/comm"), "dropbear\n").unwrap();
        std::fs::write(std::format!("{rogue}/stat"), "777 (dropbear) S 1 1 1 0 -1\n").unwrap();
        std::fs::write(std::format!("{rogue}/cmdline"), b"/usr/sbin/dropbear\0").unwrap();
        std::os::unix::fs::symlink("socket:[7777]", std::format!("{rogue}/fd/6")).unwrap();
        table.push_str(" 100: 00000000:0016 00000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 7777 1 0 100 0 0 10 0\n");
        std::fs::write(std::format!("{base}/net/tcp"), &table).unwrap();
        assert!(!BootUltra::dropbear_ready_in(&base, pidfile.as_str(), "usb1"));
        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn boot_early_diagnostics_reconcile_is_locked_and_preserves_verified_recovery() {
        use crate::boot::boot_flow::DiagnosticsReason;
        use crate::boot::recovery_gadget::RecoveryStartOutcome;

        let carplay = BootFlowOutcome::CarPlayRunning;
        let diagnostics = BootFlowOutcome::Diagnostics {
            reason: DiagnosticsReason::ExplicitRecoveryTarget,
            recovery: RecoveryStartOutcome::Verified,
        };
        assert_eq!(
            BootUltra::boot_flow_diagnostics_action(carplay, true),
            None
        );
        assert_eq!(
            BootUltra::boot_flow_diagnostics_action(carplay, false),
            Some(false)
        );
        assert_eq!(
            BootUltra::boot_flow_diagnostics_action(diagnostics, true),
            Some(true)
        );
        assert_eq!(
            BootUltra::boot_flow_diagnostics_action(diagnostics, false),
            Some(true)
        );

        let _serial = TRANSITION_LOCK_TEST_SERIAL.lock().unwrap();
        let lock = BootUltra::acquire_transition_lock().expect("first lock");
        let (tx, rx) = std::sync::mpsc::channel();
        let handle = std::thread::spawn(move || {
            let action = BootUltra::apply_boot_flow_diagnostics(carplay, || true);
            tx.send(action).unwrap();
        });
        assert!(
            rx.recv_timeout(std::time::Duration::from_millis(120)).is_err(),
            "boot-flow diagnostics update must wait for an in-flight recovery transition"
        );
        drop(lock);
        assert_eq!(
            rx.recv_timeout(std::time::Duration::from_secs(2))
                .expect("diagnostics update completes after lock release"),
            None,
            "verified recovery marker must be preserved"
        );
        handle.join().unwrap();
    }

    #[test]
    fn recovery_boot_rejects_tmpfs_persisted_config_writes() {
        for path in [
            "/prop/ssh_enabled",
            "/prop/unify_device_names",
            "/prop/native_dashboard",
            "/prop/force_avc",
            "/prop/pause_auto_connect",
            "/prop/audio_codec_profile",
            "/prop/audio_fallback",
            "/prop/audio_buffer_ms",
            "/prop/music_low_latency",
            "/prop/music_low_latency_target_ms",
            "/prop/music_adaptive_queue",
            "/prop/allow_phone_identifiers",
            "/prop/allow_log_export",
            "/prop/allow_quick_actions",
        ] {
            assert!(BootUltra::recovery_blocks_persisted_config_write(
                true,
                "PUT",
                path
            ));
            assert!(!BootUltra::recovery_blocks_persisted_config_write(
                false,
                "PUT",
                path
            ));
            assert!(!BootUltra::recovery_blocks_persisted_config_write(
                true,
                "GET",
                path
            ));
        }
        assert!(!BootUltra::recovery_blocks_persisted_config_write(
            true,
            "PUT",
            "/prop/volume"
        ));
        for (method, path) in [("POST", "/api/v1/phones/control"), ("PUT", "/api/v1/device/name")] {
            assert!(BootUltra::recovery_blocks_persisted_config_write(true, method, path));
            assert!(!BootUltra::recovery_blocks_persisted_config_write(false, method, path));
            assert!(!BootUltra::recovery_blocks_persisted_config_write(true, "GET", path));
        }
    }

    #[test]
    fn recovery_start_plus_dropbear_retry_worst_case_fits_supervision_grace() {
        // Bounded start_recovery_if_admitted() path:
        // stop recovery DHCP (1 shell), configfs mkdirs (4), stop CatPlay (3),
        // network setup (2), udhcpd retries (3 x (exec+alive+settle) + delays),
        // g_iphone removal sleep 1s + 0.2s stop sleep; 5s per shell/exec worst.
        let five = crate::system_util::DEFAULT_COMMAND_TIMEOUT;
        let recovery_start = five * 10
            + (five * 2 + Duration::from_millis(250)) * 3
            + Duration::from_millis(1000)
            + Duration::from_millis(500) * 2
            + Duration::from_millis(200);

        let iface = Duration::from_millis(DROPBEAR_IFACE_POLL_MS) * DROPBEAR_IFACE_POLLS as u32;
        let stop = Duration::from_millis(DROPBEAR_STOP_WAIT_MS) * DROPBEAR_STOP_WAIT_STEPS as u32 * 2;
        let listen = Duration::from_millis(DROPBEAR_LISTEN_POLL_MS) * DROPBEAR_LISTEN_POLLS as u32;
        let attempt = DROPBEAR_START_TIMEOUT + listen + stop + Duration::from_millis(100);
        let ssh = iface + stop + attempt * DROPBEAR_START_ATTEMPTS as u32;
        let worst = recovery_start + ssh;
        assert!(
            worst < crate::watchdog::SUPERVISION_GRACE,
            "recovery_start={recovery_start:?} ssh={ssh:?} worst={worst:?} grace={:?}",
            crate::watchdog::SUPERVISION_GRACE
        );
    }

    #[test]
    fn persisted_ssh_setting_defaults_true_and_only_explicit_false_disables() {
        assert!(BootUltra::persisted_ssh_enabled());
        assert!(BootUltra::ssh_enabled_from_value(Some("true")));
        assert!(!BootUltra::ssh_enabled_from_value(Some("false")));
        // Missing/unreadable/unknown config follows the default (on).
        assert!(BootUltra::ssh_enabled_from_value(None));
        assert!(BootUltra::ssh_enabled_from_value(Some("garbage")));
    }

    #[test]
    fn first_boot_identity_runs_only_for_yunlian_verified_flash() {
        let mut calls = 0;
        let result = BootUltra::ensure_first_boot_identity(
            &BootPlatform::V851SeYunlian,
            PersistBacking::Flash,
            |cmd| {
                calls += 1;
                assert_eq!(cmd, "/usr/sbin/c2a-device-identity first-boot");
                Ok(())
            },
        );
        assert_eq!(result, Some(Ok(())));
        assert_eq!(calls, 1);

        let mut calls = 0;
        assert_eq!(
            BootUltra::ensure_first_boot_identity(
                &BootPlatform::V851SeYunlian,
                PersistBacking::TemporaryTmpfs,
                |_| {
                    calls += 1;
                    Ok(())
                },
            ),
            None
        );
        assert_eq!(
            BootUltra::ensure_first_boot_identity(
                &BootPlatform::V851SeYunlian,
                PersistBacking::Unverified,
                |_| {
                    calls += 1;
                    Ok(())
                },
            ),
            None
        );
        assert_eq!(
            BootUltra::ensure_first_boot_identity(
                &BootPlatform::Imx,
                PersistBacking::Flash,
                |_| {
                    calls += 1;
                    Ok(())
                },
            ),
            None
        );
        assert_eq!(calls, 0);

        assert_eq!(
            BootUltra::ensure_first_boot_identity(
                &BootPlatform::V851SeYunlian,
                PersistBacking::Flash,
                |_| Err("init failed"),
            ),
            Some(Err("init failed"))
        );
    }
}
