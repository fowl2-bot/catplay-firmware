use core::time::Duration;

use crate::{
    Flash, SystemUtil,
    boot::{
        boot_params::BootParams,
        boot_persist::{
            PersistBacking, PersistOutcome, mount_persist_overlays, mount_persist_with_fallback,
        },
        boot_platform::{
            Boot, BootPlatform, BootTarget, RecoveryEvidence, decide_receiver_admission,
            decide_recovery_admission,
        },
        boot_radio::BootRadio,
        catplay::{CatPlay, CatplayConfig},
        hostapd::{Hostapd, HostapdConfigParams, P2P_ULTRA, match_hostapd_template},
        persist_config::PersistConfig,
        recovery_gadget::{
            RecoveryGadget, RecoveryStartOutcome, RecoveryUsbActions, SystemRecoveryUsbActions,
        },
        sysctl::apply_sysctl,
    },
    dmesg,
    imx::boot::ImxBootUtil,
    modprobe_util::ModprobeUtil,
    telnet::TelnetServer,
    watchdog::Watchdog,
};
use heapless::format;

pub struct BootUltra(());

impl BootUltra {
    pub(crate) fn format_g_iphone_params(
        udc: &str,
        rs_name: Option<&str>,
    ) -> Result<heapless::String<256>, core::fmt::Error> {
        match rs_name {
            Some(rs_name) => {
                format!(256; "udc_name={} device_name=default rs_name={}", udc, rs_name)
            }
            None => format!(256; "udc_name={} device_name=default", udc),
        }
    }

    /// Returns the recovery evidence available to `boot_early()` in this build.
    /// No independent recovery-proof mechanism exists yet, so Yunlian cannot be
    /// handed off by a copied complete reference tuple.
    pub(crate) fn runtime_recovery_evidence() -> RecoveryEvidence {
        RecoveryEvidence::Unproven
    }

    fn start_recovery_with_actions<A: RecoveryUsbActions>(
        boot: &Boot<'_>,
        persist_backing: PersistBacking,
        recovery_evidence: RecoveryEvidence,
        actions: &A,
    ) -> RecoveryStartOutcome {
        let admission = decide_recovery_admission(boot, persist_backing, recovery_evidence);
        let outcome = RecoveryGadget::start_with_admission(admission, actions);
        if matches!(outcome, RecoveryStartOutcome::Skipped(_)) {
            dmesg!("[boot] USB recovery not started; diagnostic USB retained");
        }
        outcome
    }

    fn start_recovery_if_admitted(
        boot: &Boot<'_>,
        persist_backing: PersistBacking,
        recovery_evidence: RecoveryEvidence,
    ) -> RecoveryStartOutcome {
        Self::start_recovery_with_actions(
            boot,
            persist_backing,
            recovery_evidence,
            &SystemRecoveryUsbActions,
        )
    }

    pub fn boot_early() {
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
        if target != BootTarget::Recovery {
            match mount_persist_with_fallback() {
                Ok(backing) => {
                    persist_backing = backing;
                    if backing.is_verified_flash() {
                        dmesg!("[boot] /persist backing verified: expected flash volume");
                    } else {
                        dmesg!(
                            "[boot] /persist backing is {backing:?}, not verified flash; continuing diagnostically, remembered pairing will not persist"
                        );
                    }
                }
                Err(err) => {
                    dmesg!(
                        "[boot] Failed to mount /persist: {err}; backing unverified, continuing diagnostically"
                    );
                }
            }
            persist_config = PersistConfig::load();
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

        // No independent recovery-proof mechanism exists in this build.
        // The pure admission decision uses this explicit evidence value so
        // Yunlian cannot be handed off by a copied complete reference tuple.
        let recovery_evidence = Self::runtime_recovery_evidence();
        let receiver_admission = decide_receiver_admission(&boot, persist_backing, recovery_evidence);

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
            dmesg!("[boot] Starting USB recovery gadget");
            let _ = Self::start_recovery_if_admitted(&boot, persist_backing, recovery_evidence);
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
                        Self::start_recovery_if_admitted(&boot, persist_backing, recovery_evidence);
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
                let _ = Self::start_recovery_if_admitted(&boot, persist_backing, recovery_evidence);
                recovery_attempted = true;
            } else {
                dmesg!("[boot] Hostapd seems stable, no need to start recovery")
            }
        }
        let _ = recovery_attempted;
    }

    pub fn boot_late() {
        // Some timing or UPX issue used to make Dropbear crash on first start on MIPS so keeping this to be safe
        if let Some(_fork_guard) = SystemUtil::fork_guard() {
            for _i in 0..10 {
                let _ = SystemUtil::run_shell("/etc/init.d/dropbear start");
                SystemUtil::sleep(Duration::from_millis(50));
            }
        }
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
    fn yunlian_runtime_recovery_evidence_keeps_receiver_and_recovery_denied() {
        use crate::boot::boot_platform::{ReceiverAdmission, ReceiverDenial, RecoveryDenial};

        let profile = BootPlatform::boot_params_v851se_yunlian();
        let evidence = BootUltra::runtime_recovery_evidence();
        assert_eq!(evidence, RecoveryEvidence::Unproven);
        for backing in [PersistBacking::Unverified, PersistBacking::Flash] {
            assert_eq!(
                decide_receiver_admission(&profile, backing, evidence),
                ReceiverAdmission::Denied(ReceiverDenial::RecoveryNotProven)
            );
            let actions = CountingActions::new();
            let outcome =
                BootUltra::start_recovery_with_actions(&profile, backing, evidence, &actions);
            assert_eq!(
                outcome,
                RecoveryStartOutcome::Skipped(RecoveryDenial::RecoveryNotProven)
            );
            assert_eq!(actions.calls(), 0);
        }
    }
}
