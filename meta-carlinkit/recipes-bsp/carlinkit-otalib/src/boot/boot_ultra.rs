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
    telnet::TelnetServer,
    watchdog::{BOOT_READY_PATH, Watchdog},
};
use heapless::{String, format};

static DIAGNOSTICS_ACTIVE: AtomicBool = AtomicBool::new(false);

/// Shared across the independently spawned runtime `gadget` helper, health
/// monitor, web server and boot_late: a present file means USB diagnostics /
/// recovery owns the device and Dropbear must bind the recovery USB iface.
pub const DIAGNOSTICS_MARKER_PATH: &str = "/tmp/carlinkit_diagnostics_active";
pub const RECOVERY_REBOOT_GUARD_PATH: &str = "/persist/c2a_config/recovery_reboot_guard";
pub const RECOVERY_START_ATTEMPTS: usize = 3;
pub const RECOVERY_RETRY_DELAY: Duration = Duration::from_millis(500);
pub const WEB_PORT: u16 = 8080;
pub const WIFI_SSH_IFACE: &str = "wlan0";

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

    fn catplay_process_alive() -> bool {
        let Ok(text) = SystemUtil::read_file::<32>("/var/run/catplay.pid") else {
            return false;
        };
        let Ok(pid) = text.trim().parse::<i32>() else {
            return false;
        };
        pid > 0 && unsafe { libc::kill(pid, 0) } == 0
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
        // Clear any stale ready marker before the watchdog starts its boot
        // deadline window; boot_late/recovery success writes it again.
        let _ = SystemUtil::unlink_if_exists(BOOT_READY_PATH);
        Watchdog::start_best_effort();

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

        let boot_params = BootParams::load();
        if let Some(issue) = boot_params.boot_delay_issue() {
            dmesg!("[boot] DT boot-params/boot-delay: {issue}");
        }
        if let Some(issue) = boot_params.mmc_issue() {
            dmesg!("[boot] DT boot-params/mmc-async-probe: {issue}");
        }
        let g_iphone_start_delay = u64::from(persist_config.g_iphone_start_delay.unwrap_or(0))
            + u64::from(boot_params.boot_delay);

        let ssid = persist_config.wifi_ssid("_AP");
        let ssid_p2p = persist_config.wifi_ssid("_P2P");
        let pass = persist_config.wifi_password();
        let default_channel = if Flash::is_ultra() { "48" } else { "36" };
        let channel = persist_config.wifi_channel(default_channel);
        let name = persist_config.bluetooth_name();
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
            BootRadio::patch_bluez_config();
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
            if outcome.is_carplay_running() {
                Self::set_diagnostics_active(false);
                // Bind web UI once; parent/child isolation keeps CarPlay and
                // recovery independent of a web server crash or bind failure.
                Self::start_web_best_effort();
                // Continuous post-start health monitor: any later CatPlay or
                // hostapd death transitions to recovery USB (never one-shot).
                match SystemUtil::fork_guard_checked() {
                    Ok(Some(_fork_guard)) => Self::monitor_carplay_health(&boot),
                    Ok(None) => {}
                    Err(errno) => {
                        dmesg!(
                            "[boot] ERROR: health-monitor fork failed ({errno}); switching to recovery USB"
                        );
                        let _ = Self::perform_runtime_switch(&boot, false);
                    }
                }
            } else {
                Self::set_diagnostics_active(true);
                dmesg!("[boot] Boot flow ended in USB recovery/diagnostics: {outcome:?}");
                Self::start_web_best_effort();
                let recovery_ok = match &outcome {
                    BootFlowOutcome::Diagnostics { recovery, .. } => recovery.is_verified(),
                    BootFlowOutcome::CarPlayRunning => true,
                };
                if !recovery_ok {
                    // Bounded retries already ran inside SystemBootFlowActions;
                    // request a guarded reboot and keep retrying in background.
                    let _ = Self::request_guarded_reboot();
                    if !Self::spawn_recovery_retry_worker(&boot) {
                        dmesg!("[boot] ERROR: recovery retry worker could not be forked");
                    }
                }
            }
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
            let _ = Self::start_recovery_if_admitted(&boot);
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
        match BootRadio::boot_radio() {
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
                    let _ =
                        Self::start_recovery_if_admitted(&boot);
                    recovery_attempted = true;
                }
            }
        }

        if radio_started
            && !recovery_attempted
            && let Some(_fork_guard) = SystemUtil::fork_guard()
        {
            SystemUtil::sleep(Duration::from_millis(10000));
            let test = SystemUtil::run_shell(if p2p_started {
                "ps | grep wpa_supplicant | grep -v grep"
            } else {
                "ps | grep hostapd | grep -v grep"
            });
            if test.is_err() {
                dmesg!("[boot] Hostapd has crashed post-start! Starting recovery...");
                let _ = Self::start_recovery_if_admitted(&boot);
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

    pub fn diagnostics_active() -> bool {
        DIAGNOSTICS_ACTIVE.load(Ordering::Relaxed) || marker_exists_at(DIAGNOSTICS_MARKER_PATH)
    }

    pub fn mark_boot_ready() {
        let _ = SystemUtil::write_file(BOOT_READY_PATH, "1\n");
    }

    fn recovery_gadget_ready() -> bool {
        let path = "/sys/kernel/config/usb_gadget/ncm_gadget/UDC";
        SystemUtil::read_file::<64>(path)
            .map(|value| !value.trim().is_empty())
            .unwrap_or(false)
    }

    fn create_guarded_reboot_marker_at(path: &str) -> bool {
        if marker_exists_at(path) {
            return false;
        }
        SystemUtil::write_file(path, "1\n").is_ok()
    }

    fn request_guarded_reboot() -> bool {
        if !Self::create_guarded_reboot_marker_at(RECOVERY_REBOOT_GUARD_PATH) {
            dmesg!(
                "[boot] ERROR: recovery reboot guard already present; refusing reboot loop and keeping retries alive"
            );
            return false;
        }
        dmesg!("[boot] ERROR: cannot restore CarPlay or recovery; requesting one guarded reboot");
        unsafe {
            libc::sync();
        }
        let rc = unsafe {
            libc::syscall(
                libc::SYS_reboot,
                libc::LINUX_REBOOT_MAGIC1,
                libc::LINUX_REBOOT_MAGIC2,
                libc::LINUX_REBOOT_CMD_RESTART,
                core::ptr::null::<libc::c_void>(),
            )
        };
        if rc != 0 {
            dmesg!("[boot] ERROR: guarded reboot syscall failed");
            return false;
        }
        true
    }

    fn retry_recovery_outcome<F, W>(
        attempts: usize,
        mut attempt: F,
        mut wait: W,
    ) -> RecoveryStartOutcome
    where
        F: FnMut() -> RecoveryStartOutcome,
        W: FnMut(usize),
    {
        let attempts = attempts.max(1);
        let mut last = RecoveryStartOutcome::Failed("recovery not attempted");
        for index in 0..attempts {
            last = attempt();
            if last.is_verified() {
                return last;
            }
            dmesg!(
                "[boot] recovery attempt {}/{} failed: {last:?}",
                index + 1,
                attempts
            );
            if index + 1 < attempts {
                wait(index);
            }
        }
        last
    }

    pub fn start_recovery_with_retries(boot: &Boot<'_>) -> RecoveryStartOutcome {
        Self::retry_recovery_outcome(
            RECOVERY_START_ATTEMPTS,
            || Self::start_recovery_if_admitted(boot),
            |_| SystemUtil::sleep(RECOVERY_RETRY_DELAY),
        )
    }

    fn restore_carplay_after_recovery_failure() -> bool {
        if Self::catplay_process_alive() {
            return true;
        }
        let _ = SystemUtil::run_shell("/etc/init.d/catplay start");
        for _ in 0..20 {
            if Self::catplay_process_alive() {
                return true;
            }
            SystemUtil::sleep(Duration::from_millis(100));
        }
        Self::catplay_process_alive()
    }

    /// Runtime/late switch helper used by `gadget` and the health monitor.
    /// Retries recovery boundedly; on failure restores CarPlay when allowed or
    /// requests one guarded reboot, never leaving an unmonitored dead state.
    pub fn perform_runtime_switch(boot: &Boot<'_>, allow_restore_carplay: bool) -> bool {
        Self::set_diagnostics_active(true);
        let outcome = Self::start_recovery_with_retries(boot);
        if outcome.is_verified() {
            Self::set_diagnostics_active(true);
            if let Err(err) = Self::restart_diagnostics_dropbear() {
                dmesg!("[boot] ERROR: recovery Dropbear restart failed: {err}");
            }
            Self::mark_boot_ready();
            return true;
        }
        dmesg!("[boot] ERROR: recovery failed after bounded retries: {outcome:?}");
        if allow_restore_carplay && Self::restore_carplay_after_recovery_failure() {
            dmesg!("[boot] CarPlay restored after failed recovery switch");
            Self::set_diagnostics_active(false);
            return false;
        }
        Self::set_diagnostics_active(false);
        let _ = Self::request_guarded_reboot();
        false
    }

    fn spawn_recovery_retry_worker(boot: &Boot<'_>) -> bool {
        match SystemUtil::fork_guard_checked() {
            Ok(Some(_fork_guard)) => {
                loop {
                    let outcome = Self::start_recovery_with_retries(boot);
                    if outcome.is_verified() {
                        Self::set_diagnostics_active(true);
                        if let Err(err) = Self::restart_diagnostics_dropbear() {
                            dmesg!("[boot] ERROR: recovery retry Dropbear failed: {err}");
                        }
                        Self::mark_boot_ready();
                        return true;
                    }
                    SystemUtil::sleep(Duration::from_secs(5));
                }
            }
            Ok(None) => true,
            Err(errno) => {
                dmesg!("[boot] ERROR: recovery retry worker fork failed: {errno}");
                false
            }
        }
    }

    fn monitor_carplay_health(boot: &Boot<'_>) {
        let mut hostapd_misses = 0u8;
        loop {
            if Self::diagnostics_active() {
                if Self::recovery_gadget_ready() {
                    dmesg!("[boot] Verified recovery active; CarPlay health monitor exiting");
                    return;
                }
                // Runtime switch in progress (or failed attempt with marker
                // still set): do not exit; wait and re-check without fighting.
                SystemUtil::sleep(Duration::from_millis(500));
                continue;
            }
            let catplay_alive = Self::catplay_process_alive();
            let hostapd_alive = SystemUtil::run_shell("ps | grep hostapd | grep -v grep").is_ok();
            if hostapd_alive {
                hostapd_misses = 0;
            } else {
                hostapd_misses = hostapd_misses.saturating_add(1);
            }
            if !catplay_alive || hostapd_misses >= 2 {
                dmesg!(
                    "[boot] CarPlay or hostapd exited post-start (catplay_alive={catplay_alive}, hostapd_misses={hostapd_misses}); attempting recovery"
                );
                let recovered = Self::perform_runtime_switch(boot, true);
                if recovered {
                    return;
                }
                if Self::catplay_process_alive() {
                    dmesg!("[boot] CarPlay restored; health monitor continues");
                    hostapd_misses = 0;
                    SystemUtil::sleep(Duration::from_secs(2));
                    continue;
                }
                // Not restored (guarded reboot requested or blocked): keep
                // monitor alive, retry recovery after a bounded delay.
                SystemUtil::sleep(Duration::from_secs(5));
                continue;
            }
            SystemUtil::sleep(Duration::from_secs(1));
        }
    }

    /// Start the unauthenticated local WebUI. Called once on the Yunlian boot
    /// path regardless of CarPlay/recovery outcome. Failures are logged only:
    /// the web server can never block or tear down CarPlay or recovery USB.
    pub fn start_web_best_effort() {
        match crate::web::WebServer::new(WEB_PORT) {
            Ok(server) => match server.run_forked() {
                Ok(()) => dmesg!("[boot] Web UI listening on port {WEB_PORT}"),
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

    fn dropbear_process_alive() -> bool {
        let Ok(text) = SystemUtil::read_file::<32>("/var/run/dropbear.pid") else {
            return false;
        };
        let Ok(pid) = text.trim().parse::<i32>() else {
            return false;
        };
        pid > 0 && unsafe { libc::kill(pid, 0) } == 0
    }

    fn stop_dropbear() {
        let _ = SystemUtil::run_shell("/etc/init.d/dropbear stop");
        for _ in 0..10 {
            if !Self::dropbear_process_alive() {
                return;
            }
            SystemUtil::sleep(Duration::from_millis(50));
        }
        if Self::dropbear_process_alive() {
            let _ = SystemUtil::run_shell("killall dropbear");
            SystemUtil::sleep(Duration::from_millis(100));
        }
    }

    fn wait_dropbear_alive() -> bool {
        for _ in 0..20 {
            if Self::dropbear_process_alive() {
                return true;
            }
            SystemUtil::sleep(Duration::from_millis(50));
        }
        false
    }

    fn start_dropbear_mode(mode: SshMode, iface: &str) -> Result<(), &'static str> {
        if !Self::interface_exists(iface) {
            return Err("SSH bind interface unavailable");
        }
        for _ in 0..10 {
            let result = match mode {
                SshMode::Diagnostics => SystemUtil::run_shell_with_env(
                    "/etc/init.d/dropbear start",
                    &[
                        ("C2A_SSH_OWNER", "carlinkit_otalib"),
                        ("C2A_SSH_MODE", "diagnostics"),
                        ("C2A_DIAGNOSTICS_IFACE", iface),
                    ],
                ),
                SshMode::Wifi => SystemUtil::run_shell_with_env(
                    "/etc/init.d/dropbear start",
                    &[
                        ("C2A_SSH_OWNER", "carlinkit_otalib"),
                        ("C2A_SSH_MODE", "wifi"),
                    ],
                ),
                SshMode::Off => return Ok(()),
            };
            if result.is_ok() {
                if Self::wait_dropbear_alive() {
                    return Ok(());
                }
                return Err("Dropbear exited after start (check interface bind)");
            }
            SystemUtil::sleep(Duration::from_millis(50));
        }
        Err("failed to start Dropbear")
    }

    pub fn start_dropbear_wifi() -> Result<(), &'static str> {
        if Self::diagnostics_active() {
            return Ok(());
        }
        Self::stop_dropbear();
        if Self::diagnostics_active() {
            return Ok(());
        }
        Self::start_dropbear_mode(SshMode::Wifi, WIFI_SSH_IFACE)
    }

    pub fn restart_diagnostics_dropbear() -> Result<(), &'static str> {
        let Some(iface) = Self::diagnostic_gadget_iface() else {
            dmesg!("[boot] ERROR: diagnostics gadget interface unavailable; refusing unbound Dropbear");
            return Err("diagnostics gadget interface unavailable");
        };
        Self::stop_dropbear();
        Self::start_dropbear_mode(SshMode::Diagnostics, iface.as_str())
    }

    /// Persisted WebUI SSH toggle runtime hook. Normal CarPlay honors the
    /// setting on wlan0 only; an active recovery USB session keeps its root
    /// login on the gadget interface and never opens Wi-Fi.
    pub fn apply_ssh_setting(enabled: bool) -> Result<(), &'static str> {
        if Self::diagnostics_active() {
            dmesg!("[web] SSH setting persisted; recovery USB Dropbear remains bound to gadget interface");
            return Ok(());
        }
        if enabled {
            Self::start_dropbear_wifi()
        } else {
            Self::stop_dropbear();
            Ok(())
        }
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
            Ok(Some(_fork_guard)) => {
                start_policy(mode);
                Self::mark_boot_ready();
            }
            Ok(None) => {
                Self::mark_boot_ready();
            }
            Err(errno) => {
                dmesg!(
                    "[boot] WARN: Dropbear helper fork failed ({errno}); applying SSH policy inline"
                );
                start_policy(mode);
                Self::mark_boot_ready();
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
        BootUltra::start_recovery_with_retries(self.boot)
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
        let radio = match BootRadio::boot_radio() {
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
        fn catplay_running(&self) -> bool {
            self.bump();
            true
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
    fn recovery_retry_is_bounded_and_stops_when_verified() {
        let outcomes = core::cell::RefCell::new(std::collections::VecDeque::from([
            RecoveryStartOutcome::Failed("transient"),
            RecoveryStartOutcome::Failed("again"),
            RecoveryStartOutcome::Verified,
        ]));
        let calls = core::cell::Cell::new(0usize);
        let waits = core::cell::Cell::new(0usize);
        let result = BootUltra::retry_recovery_outcome(
            3,
            || {
                calls.set(calls.get() + 1);
                outcomes
                    .borrow_mut()
                    .pop_front()
                    .unwrap_or(RecoveryStartOutcome::Failed("exhausted"))
            },
            |_| waits.set(waits.get() + 1),
        );
        assert_eq!(result, RecoveryStartOutcome::Verified);
        assert_eq!(calls.get(), 3);
        assert_eq!(waits.get(), 2);

        let calls = core::cell::Cell::new(0usize);
        let waits = core::cell::Cell::new(0usize);
        let result = BootUltra::retry_recovery_outcome(
            3,
            || {
                calls.set(calls.get() + 1);
                RecoveryStartOutcome::Failed("permanent")
            },
            |_| waits.set(waits.get() + 1),
        );
        assert_eq!(result, RecoveryStartOutcome::Failed("permanent"));
        assert_eq!(calls.get(), 3);
        assert_eq!(waits.get(), 2);
    }

    #[test]
    fn guarded_reboot_marker_is_one_shot() {
        let path = std::format!("/tmp/carlinkit-reboot-guard-test-{}", std::process::id());
        let _ = std::fs::remove_file(&path);
        assert!(BootUltra::create_guarded_reboot_marker_at(&path));
        assert!(!BootUltra::create_guarded_reboot_marker_at(&path));
        let _ = std::fs::remove_file(&path);
    }

}
