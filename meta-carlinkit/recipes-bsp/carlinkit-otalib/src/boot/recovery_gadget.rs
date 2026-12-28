use core::time::Duration;
use heapless::{String, format};

use crate::{
    ModprobeError, SystemUtil,
    boot::{
        boot_platform::{RecoveryAdmission, RecoveryDenial},
        udhcpd::{Udhcpd, UdhcpdMode},
    },
    dmesg,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RecoveryStartOutcome {
    /// Board/admission evidence was incomplete; no USB side effects ran.
    Skipped(RecoveryDenial),
    /// Start was attempted but did not complete successfully. Diagnostic
    /// USB must not be treated as handed off/recovered.
    Failed(&'static str),
    /// The recovery gadget start sequence completed without a reported
    /// error. This is a checkable start outcome, not proof of external
    /// host enumeration.
    Verified,
}

impl RecoveryStartOutcome {
    pub fn is_verified(self) -> bool {
        matches!(self, Self::Verified)
    }
}

/// Side-effect boundary for the recovery USB gadget. Production uses
/// [`SystemRecoveryUsbActions`]; tests record actions to prove that a
/// skipped decision performs zero USB mutations.
pub trait RecoveryUsbActions {
    fn modprobe(&self, module: &str) -> Result<(), ModprobeError>;
    fn run_shell(&self, cmd: &str) -> Result<(), &'static str>;
    fn write_file(&self, path: &str, data: &str) -> Result<(), &'static str>;
    fn path_exists(&self, path: &str) -> Result<bool, &'static str>;
    fn path_umount(&self, path: &str) -> Result<(), &'static str>;
    fn ensure_symlink(&self, target: &str, link: &str) -> Result<(), &'static str>;
    fn sleep(&self, duration: Duration);
    fn start_udhcpd(&self) -> Result<(), &'static str>;
}

pub struct SystemRecoveryUsbActions;

impl RecoveryUsbActions for SystemRecoveryUsbActions {
    fn modprobe(&self, module: &str) -> Result<(), ModprobeError> {
        SystemUtil::modprobe(module)
    }
    fn run_shell(&self, cmd: &str) -> Result<(), &'static str> {
        SystemUtil::run_shell(cmd)
    }
    fn write_file(&self, path: &str, data: &str) -> Result<(), &'static str> {
        SystemUtil::write_file(path, data)
    }
    fn path_exists(&self, path: &str) -> Result<bool, &'static str> {
        SystemUtil::path_exists(path)
    }
    fn path_umount(&self, path: &str) -> Result<(), &'static str> {
        SystemUtil::path_umount(path)
    }
    fn ensure_symlink(&self, target: &str, link: &str) -> Result<(), &'static str> {
        SystemUtil::ensure_symlink(target, link)
    }
    fn sleep(&self, duration: Duration) {
        SystemUtil::sleep(duration)
    }
    fn start_udhcpd(&self) -> Result<(), &'static str> {
        Udhcpd::start(UdhcpdMode::Recovery("usb0"))
    }
}

pub struct RecoveryGadget;

impl RecoveryGadget {
    const GADGET_DIR: &str = "/sys/kernel/config/usb_gadget/ncm_gadget";

    /// Pure decision + side-effectful start. The decision is evaluated
    /// before any USB mutation. Skipped decisions perform zero actions.
    pub fn start_with_admission<A: RecoveryUsbActions>(
        admission: RecoveryAdmission<'_>,
        actions: &A,
    ) -> RecoveryStartOutcome {
        let (udc, role_switch) = match admission {
            RecoveryAdmission::Allowed { udc, role_switch } => (udc, role_switch),
            RecoveryAdmission::Denied(reason) => {
                dmesg!("[recovery-gadget] Recovery start skipped: {reason:?}");
                return RecoveryStartOutcome::Skipped(reason);
            }
        };
        match Self::start_allowed(udc, role_switch, actions) {
            Ok(()) => RecoveryStartOutcome::Verified,
            Err(err) => {
                dmesg!("[recovery-gadget] Failed to start: {err}");
                RecoveryStartOutcome::Failed(err)
            }
        }
    }

    /// Convenience for callers that already performed pure admission.
    /// Kept for the manual `gadget` command path; packaged startup should
    /// prefer [`start_with_admission`].
    pub fn start_best_effort_with_admission(admission: RecoveryAdmission<'_>) -> RecoveryStartOutcome {
        Self::start_with_admission(admission, &SystemRecoveryUsbActions)
    }

    fn start_allowed<A: RecoveryUsbActions>(
        udc: &str,
        role_switch: &str,
        actions: &A,
    ) -> Result<(), &'static str> {
        dmesg!("[recovery-gadget] Starting recovery USB gadget");

        Self::prepare_modules(actions).map_err(|_| "modprobe failed")?;
        Self::prepare_cleanup(udc, role_switch, actions);
        Self::create_ncm_gadget(udc, actions)?;
        Self::configure_network(actions)?;
        actions.start_udhcpd()?;

        dmesg!("[recovery-gadget] Recovery USB gadget started");
        Ok(())
    }

    fn prepare_modules<A: RecoveryUsbActions>(actions: &A) -> Result<(), ModprobeError> {
        let _ = actions.modprobe("libcomposite");
        let _ = actions.modprobe("configfs");
        Ok(())
    }

    fn prepare_cleanup<A: RecoveryUsbActions>(_udc: &str, role_switch: &str, actions: &A) {
        let role_path = Self::usb_role_path(role_switch);

        // Stop service first, then hard-kill leftovers.
        let _ = actions.run_shell("/etc/init.d/catplay stop");
        let _ = actions.run_shell("killall -9 catplay_c2a");
        let _ = actions.run_shell("rm -f /var/run/catplay.pid");
        let _ = actions.run_shell("mv /usr/bin/catplay_c2a /usr/bin/catplay_c2a.bak");
        actions.sleep(Duration::from_millis(200));

        for _ in 0..10 {
            let _ = actions.write_file("/sys/class/iphone/remove", "default");
            if !actions.path_exists("/sys/module/g_iphone").unwrap_or(false) {
                break;
            }
            let _ = actions.run_shell("rmmod g_iphone");
            actions.sleep(Duration::from_millis(100));
        }
        actions.sleep(Duration::from_millis(200));

        if let Ok(path) = role_path {
            let _ = actions.write_file(path.as_str(), "device\n");
        }

        if actions.path_exists(Self::GADGET_DIR).unwrap_or(false) {
            let udc_path = concat!("/sys/kernel/config/usb_gadget/ncm_gadget", "/UDC");
            let umount_path = concat!("/sys/kernel/config/usb_gadget/ncm_gadget", "/configs/c.1/strings/0x409");

            let _ = actions.write_file(udc_path, "");
            let _ = actions.path_umount(umount_path);
            let _ = actions.run_shell("rm -rf /sys/kernel/config/usb_gadget/ncm_gadget");
        }
    }

    fn create_ncm_gadget<A: RecoveryUsbActions>(udc: &str, actions: &A) -> Result<(), &'static str> {
        actions.run_shell("mkdir -p /sys/kernel/config/usb_gadget/ncm_gadget")?;
        actions.write_file("/sys/kernel/config/usb_gadget/ncm_gadget/idVendor", "0x0525\n")?;
        actions.write_file("/sys/kernel/config/usb_gadget/ncm_gadget/idProduct", "0xa4a1\n")?;
        actions.write_file("/sys/kernel/config/usb_gadget/ncm_gadget/bcdUSB", "0x0200\n")?;
        actions.write_file("/sys/kernel/config/usb_gadget/ncm_gadget/bDeviceClass", "0xEF\n")?;
        actions.write_file("/sys/kernel/config/usb_gadget/ncm_gadget/bDeviceSubClass", "0x02\n")?;
        actions.write_file("/sys/kernel/config/usb_gadget/ncm_gadget/bDeviceProtocol", "0x01\n")?;

        actions.run_shell("mkdir -p /sys/kernel/config/usb_gadget/ncm_gadget/strings/0x409")?;
        actions.write_file(
            "/sys/kernel/config/usb_gadget/ncm_gadget/strings/0x409/serialnumber",
            "1234567890\n",
        )?;
        actions.write_file(
            "/sys/kernel/config/usb_gadget/ncm_gadget/strings/0x409/manufacturer",
            "Carlinkit Recovery Mode\n",
        )?;
        actions.write_file("/sys/kernel/config/usb_gadget/ncm_gadget/strings/0x409/product", "USB NCM Gadget\n")?;

        actions.run_shell("mkdir -p /sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/strings/0x409")?;
        actions.write_file(
            "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/strings/0x409/configuration",
            "CDC NCM\n",
        )?;
        actions.write_file("/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/MaxPower", "250\n")?;

        actions.run_shell("mkdir -p /sys/kernel/config/usb_gadget/ncm_gadget/functions/ncm.usb0")?;
        actions.write_file(
            "/sys/kernel/config/usb_gadget/ncm_gadget/functions/ncm.usb0/host_addr",
            "02:00:00:00:00:01\n",
        )?;
        actions.write_file(
            "/sys/kernel/config/usb_gadget/ncm_gadget/functions/ncm.usb0/dev_addr",
            "02:00:00:00:00:02\n",
        )?;
        actions.write_file("/sys/kernel/config/usb_gadget/ncm_gadget/functions/ncm.usb0/qmult", "1\n")?;
        actions.ensure_symlink(
            "/sys/kernel/config/usb_gadget/ncm_gadget/functions/ncm.usb0",
            "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/ncm.usb0",
        )?;

        actions.write_file("/sys/kernel/config/usb_gadget/ncm_gadget/UDC", udc)?;

        Ok(())
    }

    fn configure_network<A: RecoveryUsbActions>(actions: &A) -> Result<(), &'static str> {
        actions.run_shell("ip link set usb0 up")?;
        actions.run_shell("ip addr add 192.168.51.2/24 dev usb0")?;
        Ok(())
    }

    pub(crate) fn usb_role_path(role_switch: &str) -> Result<String<128>, &'static str> {
        format!(128; "/sys/class/usb_role/{}-role-switch/role", role_switch).map_err(|_| "udc too long")
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::boot::boot_platform::{Boot, BootPlatform, BootTarget, RecoveryEvidence, decide_recovery_admission};
    use crate::boot::boot_persist::PersistBacking;
    use core::cell::Cell;

    struct RecordingActions {
        modprobes: Cell<u32>,
        shells: Cell<u32>,
        writes: Cell<u32>,
        umounts: Cell<u32>,
        symlinks: Cell<u32>,
        sleeps: Cell<u32>,
        udhcpd_starts: Cell<u32>,
        fail_write: Option<&'static str>,
    }

    impl RecordingActions {
        fn clean() -> Self {
            Self {
                modprobes: Cell::new(0),
                shells: Cell::new(0),
                writes: Cell::new(0),
                umounts: Cell::new(0),
                symlinks: Cell::new(0),
                sleeps: Cell::new(0),
                udhcpd_starts: Cell::new(0),
                fail_write: None,
            }
        }

        fn fail_on_write(path: &'static str) -> Self {
            let mut s = Self::clean();
            s.fail_write = Some(path);
            s
        }

        fn total_side_effects(&self) -> u32 {
            self.modprobes.get()
                + self.shells.get()
                + self.writes.get()
                + self.umounts.get()
                + self.symlinks.get()
                + self.sleeps.get()
                + self.udhcpd_starts.get()
        }
    }

    impl RecoveryUsbActions for RecordingActions {
        fn modprobe(&self, _module: &str) -> Result<(), ModprobeError> {
            self.modprobes.set(self.modprobes.get() + 1);
            Ok(())
        }
        fn run_shell(&self, _cmd: &str) -> Result<(), &'static str> {
            self.shells.set(self.shells.get() + 1);
            Ok(())
        }
        fn write_file(&self, path: &str, _data: &str) -> Result<(), &'static str> {
            self.writes.set(self.writes.get() + 1);
            if self.fail_write == Some(path) {
                return Err("injected write failure");
            }
            Ok(())
        }
        fn path_exists(&self, _path: &str) -> Result<bool, &'static str> {
            Ok(false)
        }
        fn path_umount(&self, _path: &str) -> Result<(), &'static str> {
            self.umounts.set(self.umounts.get() + 1);
            Ok(())
        }
        fn ensure_symlink(&self, _target: &str, _link: &str) -> Result<(), &'static str> {
            self.symlinks.set(self.symlinks.get() + 1);
            Ok(())
        }
        fn sleep(&self, _duration: Duration) {
            self.sleeps.set(self.sleeps.get() + 1);
        }
        fn start_udhcpd(&self) -> Result<(), &'static str> {
            self.udhcpd_starts.set(self.udhcpd_starts.get() + 1);
            Ok(())
        }
    }

    fn boot(
        platform: BootPlatform,
        main_udc: Option<&'static str>,
        main_role_switch: Option<&'static str>,
    ) -> Boot<'static> {
        Boot {
            target: BootTarget::Recovery,
            main_udc,
            main_rs_name: None,
            main_role_switch,
            extra_udc: None,
            readahead: heapless::Vec::new(),
            mfi_bus: None,
            mfi_dev_addr: None,
            sysctls: &[],
            platform,
            p2p_allow: false,
            p2p_whitelist: &[],
            p2p_without_hostapd: false,
            p2p_catplay: false,
        }
    }

    #[test]
    fn skipped_decision_performs_zero_usb_side_effects() {
        let cases = [
            // Inherited complete tuple but Yunlian board => denied.
            (boot(BootPlatform::V851SeYunlian, Some("musb-hdrc.2.auto"), Some("4100000.usb")), PersistBacking::Flash, RecoveryEvidence::Proven),
            // Partial tuple.
            (boot(BootPlatform::V851SeYunlian, Some("musb-hdrc.2.auto"), None), PersistBacking::Flash, RecoveryEvidence::Proven),
            (boot(BootPlatform::V851SeYunlian, None, Some("4100000.usb")), PersistBacking::Flash, RecoveryEvidence::Proven),
            // Fallback / unverified storage.
            (boot(BootPlatform::V851SeYunlian, Some("musb-hdrc.2.auto"), Some("4100000.usb")), PersistBacking::TemporaryTmpfs, RecoveryEvidence::Proven),
            (boot(BootPlatform::V851SeYunlian, Some("musb-hdrc.2.auto"), Some("4100000.usb")), PersistBacking::Unverified, RecoveryEvidence::Proven),
            // Unavailable recovery evidence.
            (boot(BootPlatform::V851SeYunlian, Some("musb-hdrc.2.auto"), Some("4100000.usb")), PersistBacking::Flash, RecoveryEvidence::Unproven),
        ];
        for (boot, backing, evidence) in cases {
            let admission = decide_recovery_admission(&boot, backing, evidence);
            assert!(!admission.is_allowed(), "case must be denied: {admission:?}");
            let actions = RecordingActions::clean();
            let outcome = RecoveryGadget::start_with_admission(admission, &actions);
            assert!(matches!(outcome, RecoveryStartOutcome::Skipped(_)), "outcome: {outcome:?}");
            assert_eq!(actions.total_side_effects(), 0, "skipped path must not touch USB/gadget");
            assert_eq!(actions.udhcpd_starts.get(), 0);
        }
    }

    #[test]
    fn failed_start_is_not_reported_as_verified() {
        let boot = BootPlatform::boot_params_v851();
        let admission = decide_recovery_admission(&boot, PersistBacking::Unverified, RecoveryEvidence::Unproven);
        assert!(admission.is_allowed());
        let actions = RecordingActions::fail_on_write("/sys/kernel/config/usb_gadget/ncm_gadget/UDC");
        let outcome = RecoveryGadget::start_with_admission(admission, &actions);
        assert_eq!(outcome, RecoveryStartOutcome::Failed("injected write failure"));
        assert!(!outcome.is_verified());
        // The action was attempted (side effects happened) but outcome is Failed.
        assert!(actions.writes.get() > 0);
        assert_eq!(actions.udhcpd_starts.get(), 0, "UDC bind failure must not start udhcpd");
    }

    #[test]
    fn reference_board_positive_path_starts_and_reports_verified() {
        let boot = BootPlatform::boot_params_v851();
        let admission = decide_recovery_admission(&boot, PersistBacking::Unverified, RecoveryEvidence::Unproven);
        let actions = RecordingActions::clean();
        let outcome = RecoveryGadget::start_with_admission(admission, &actions);
        assert_eq!(outcome, RecoveryStartOutcome::Verified);
        assert!(actions.total_side_effects() > 0, "allowed path must perform startup actions");
        assert_eq!(actions.udhcpd_starts.get(), 1);
    }

    #[test]
    fn yunlian_role_switch_path_matches_captured_sysfs() {
        let profile = BootPlatform::boot_params_v851se_yunlian();
        let role_switch = profile.main_role_switch.expect("captured Yunlian role switch stem");
        assert_eq!(
            RecoveryGadget::usb_role_path(role_switch).unwrap().as_str(),
            "/sys/class/usb_role/4100000.usb-role-switch/role"
        );
        // Passing the full sysfs directory name would double the suffix.
        assert_eq!(
            RecoveryGadget::usb_role_path("4100000.usb-role-switch").unwrap().as_str(),
            "/sys/class/usb_role/4100000.usb-role-switch-role-switch/role"
        );
    }

    #[test]
    fn yunlian_profile_recovery_is_skipped_with_zero_side_effects() {
        let profile = BootPlatform::boot_params_v851se_yunlian();
        for (backing, evidence) in [
            (PersistBacking::Unverified, RecoveryEvidence::Unproven),
            (PersistBacking::Flash, RecoveryEvidence::Unproven),
            (PersistBacking::TemporaryTmpfs, RecoveryEvidence::Proven),
            (PersistBacking::Flash, RecoveryEvidence::Proven),
        ] {
            let admission = decide_recovery_admission(&profile, backing, evidence);
            assert!(!admission.is_allowed(), "must stay denied for {backing:?}/{evidence:?}");
            let actions = RecordingActions::clean();
            let outcome = RecoveryGadget::start_with_admission(admission, &actions);
            assert!(matches!(outcome, RecoveryStartOutcome::Skipped(_)));
            assert_eq!(actions.total_side_effects(), 0);
        }
    }
}
