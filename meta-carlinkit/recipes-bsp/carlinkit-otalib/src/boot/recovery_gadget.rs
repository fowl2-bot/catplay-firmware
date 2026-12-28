use core::time::Duration;
use heapless::String;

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
    /// Writes an unbind value to a configfs UDC attribute, treating an
    /// already-missing path (ENOENT) as already unbound.
    fn unbind_udc(&self, path: &str) -> Result<(), &'static str>;
    fn read_file(&self, path: &str) -> Result<String<64>, &'static str>;
    fn path_exists(&self, path: &str) -> Result<bool, &'static str>;
    fn path_umount(&self, path: &str) -> Result<(), &'static str>;
    fn path_unlink(&self, path: &str) -> Result<(), &'static str>;
    fn path_rmdir(&self, path: &str) -> Result<(), &'static str>;
    fn ensure_symlink(&self, target: &str, link: &str) -> Result<(), &'static str>;
    fn sleep(&self, duration: Duration);
    fn start_udhcpd(&self, iface: &str) -> Result<(), &'static str>;
    fn catplay_running(&self) -> bool;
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
    fn unbind_udc(&self, path: &str) -> Result<(), &'static str> {
        SystemUtil::write_udc_unbind(path)
    }
    fn read_file(&self, path: &str) -> Result<String<64>, &'static str> {
        SystemUtil::read_file::<64>(path)
    }
    fn path_exists(&self, path: &str) -> Result<bool, &'static str> {
        SystemUtil::path_exists(path)
    }
    fn path_umount(&self, path: &str) -> Result<(), &'static str> {
        SystemUtil::path_umount(path)
    }
    fn path_unlink(&self, path: &str) -> Result<(), &'static str> {
        SystemUtil::unlink_if_exists(path)
    }
    fn path_rmdir(&self, path: &str) -> Result<(), &'static str> {
        SystemUtil::rmdir_if_exists(path)
    }
    fn ensure_symlink(&self, target: &str, link: &str) -> Result<(), &'static str> {
        SystemUtil::ensure_symlink(target, link)
    }
    fn sleep(&self, duration: Duration) {
        SystemUtil::sleep(duration)
    }
    fn start_udhcpd(&self, iface: &str) -> Result<(), &'static str> {
        Udhcpd::start(UdhcpdMode::Recovery(iface))
    }
    fn catplay_running(&self) -> bool {
        let Ok(text) = SystemUtil::read_file::<32>("/var/run/catplay.pid") else {
            return false;
        };
        let Ok(pid) = text.trim().parse::<i32>() else {
            return false;
        };
        pid > 0 && unsafe { libc::kill(pid, 0) } == 0
    }
}

fn valid_interface_name(name: &str) -> bool {
    // Linux IFNAMSIZ is 16 bytes including the NUL terminator.
    !name.is_empty()
        && name.len() <= 15
        && name
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-' | b'.'))
}

pub struct RecoveryGadget;

impl RecoveryGadget {
    const GADGET_DIR: &str = "/sys/kernel/config/usb_gadget/ncm_gadget";
    /// Target Yocto BusyBox installs udhcpd here. The pinned OE-Core BusyBox
    /// defconfig (`5d1aa5c`) enables `CONFIG_UDHCPD=y` and meta-carplay's
    /// `busybox-more.cfg` requests it explicitly. Stage-N1 BusyBox has no
    /// udhcpd, so RecoveryGadget is target-Yocto-only and fails fast before
    /// any USB mutation when this binary is absent.
    const UDHCPD_PATH: &str = "/usr/sbin/udhcpd";
    const IPHONE_DEFAULT_PATH: &str = "/sys/class/iphone/default";
    const IPHONE_REMOVE_PATH: &str = "/sys/class/iphone/remove";
    const IPHONE_CREATE_PATH: &str = "/sys/class/iphone/create";
    const G_IPHONE_REMOVE_ATTEMPTS: usize = 10;
    const G_IPHONE_REMOVE_POLL: Duration = Duration::from_millis(100);
    /// Stop only the recovery DHCP instance; never kill the CarPlay AP udhcpd
    /// while hostapd is still serving Wi-Fi.
    const STOP_RECOVERY_UDHCPD_CMD: &str = "for p in $(ps | grep -F 'udhcpd /tmp/udhcpd.recov.conf' | grep -v grep | awk '{print $1}'); do kill \"$p\" 2>/dev/null || true; done";
    /// Configuration links removed before their backing function directories.
    const CLEANUP_UNLINKS: [&'static str; 2] = [
        "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/ncm.usb0",
        "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/acm.usb0",
    ];
    /// Non-default user-created configfs directories in deepest-first removal
    /// order. Configfs rejects rmdir on default groups (`configs/c.1/strings`,
    /// gadget `strings`, and `functions`); the kernel removes those
    /// automatically with their parent group. Configfs also rejects unlinking
    /// attribute files, so only directories are removed.
    const CLEANUP_RMDIRS: [&'static str; 6] = [
        "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/strings/0x409",
        "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1",
        "/sys/kernel/config/usb_gadget/ncm_gadget/strings/0x409",
        "/sys/kernel/config/usb_gadget/ncm_gadget/functions/ncm.usb0",
        "/sys/kernel/config/usb_gadget/ncm_gadget/functions/acm.usb0",
        "/sys/kernel/config/usb_gadget/ncm_gadget",
    ];

    /// Pure decision + side-effectful start. The decision is evaluated
    /// before any USB mutation. Skipped decisions perform zero actions.
    /// This is the full transition-to-recovery path from CarPlay (or a
    /// recovery boot): it stops CatPlay, releases g_iphone via
    /// `/sys/class/iphone/remove`, and creates/binds the NCM gadget.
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
    pub fn start_best_effort_with_admission(admission: RecoveryAdmission<'_>) -> RecoveryStartOutcome {
        Self::start_with_admission(admission, &SystemRecoveryUsbActions)
    }

    fn teardown_configfs<A: RecoveryUsbActions>(actions: &A) -> Result<(), &'static str> {
        if !actions.path_exists(Self::GADGET_DIR)? {
            return Ok(());
        }
        // Unbind before removing links or directories; configfs rejects
        // unlinking attribute files, so use unlink/rmdir in reverse order
        // instead of `rm -rf` (which also fails on BusyBox without rmdir).
        // Continue best-effort teardown after a failure, then return the
        // first real error (ENOENT/not-mounted are tolerated at the syscall
        // boundary) so callers never build over a partial teardown.
        let mut first_error = None;
        let udc_path = concat!("/sys/kernel/config/usb_gadget/ncm_gadget", "/UDC");
        let umount_path = concat!("/sys/kernel/config/usb_gadget/ncm_gadget", "/configs/c.1/strings/0x409");
        Self::record_cleanup_error(&mut first_error, actions.unbind_udc(udc_path));
        Self::record_cleanup_error(&mut first_error, actions.path_umount(umount_path));
        for link in Self::CLEANUP_UNLINKS {
            Self::record_cleanup_error(&mut first_error, actions.path_unlink(link));
        }
        for dir in Self::CLEANUP_RMDIRS {
            Self::record_cleanup_error(&mut first_error, actions.path_rmdir(dir));
        }
        if let Some(err) = first_error { Err(err) } else { Ok(()) }
    }

    fn start_allowed<A: RecoveryUsbActions>(
        udc: &str,
        role_switch: &str,
        actions: &A,
    ) -> Result<(), &'static str> {
        dmesg!("[recovery-gadget] Starting recovery USB gadget");

        // Fail closed before any module/configfs/USB mutation: without
        // udhcpd the recovery path cannot reach Verified, and leaving a
        // half-configured NCM gadget behind is worse than not starting.
        if !actions.path_exists(Self::UDHCPD_PATH)? {
            return Err("udhcpd missing");
        }

        Self::prepare_modules(actions).map_err(|_| "modprobe failed")?;
        // Any stale/partial gadget tree is torn down before we stage the new
        // one. Teardown errors abort before CarPlay state is touched.
        Self::teardown_configfs(actions)?;
        Self::stop_recovery_udhcpd(actions);

        // Stage the full configfs gadget tree (everything except UDC bind)
        // while CarPlay/g_iphone is still alive. A staging failure cannot
        // leave the device without CarPlay and without recovery.
        if let Err(err) = Self::create_ncm_gadget_configfs(actions) {
            let _ = Self::teardown_configfs(actions);
            return Err(err);
        }

        // Stop the userspace CatPlay process (keep its binary until recovery
        // is verified) then release the bound g_iphone class device. A failed
        // removal is retried and reported, not ignored. Remember whether
        // CarPlay was actually running so boot-only diagnostics does not start
        // it against carplay_enabled=false on rollback.
        let carplay_was_running = actions.catplay_running();
        Self::stop_catplay_process(actions);
        if let Err(err) = Self::remove_g_iphone(actions) {
            Self::cleanup_failed_switch(udc, role_switch, actions, carplay_was_running);
            return Err(err);
        }

        if let Err(err) = Self::bind_ncm_gadget(udc, actions) {
            Self::cleanup_failed_switch(udc, role_switch, actions, carplay_was_running);
            return Err(err);
        }
        let iface = match Self::gadget_interface(actions) {
            Ok(iface) => iface,
            Err(err) => {
                Self::cleanup_failed_switch(udc, role_switch, actions, carplay_was_running);
                return Err(err);
            }
        };
        if let Err(err) = Self::configure_network(iface.as_str(), actions) {
            Self::cleanup_failed_switch(udc, role_switch, actions, carplay_was_running);
            return Err(err);
        }
        if let Err(err) = actions.start_udhcpd(iface.as_str()) {
            Self::cleanup_failed_switch(udc, role_switch, actions, carplay_was_running);
            return Err(err);
        }

        // Recovery is verified from this point onward. Disable the CatPlay
        // binary only now so a pre-verification failure never destroys it.
        let _ = actions.run_shell("mv /usr/bin/catplay_c2a /usr/bin/catplay_c2a.bak");
        // Role switch remains device mode for the recovery gadget.
        if let Ok(path) = Self::usb_role_path(role_switch) {
            let _ = actions.write_file(path.as_str(), "device\n");
        }

        dmesg!("[recovery-gadget] Recovery USB gadget started");
        Ok(())
    }

    fn stop_catplay_process<A: RecoveryUsbActions>(actions: &A) {
        let _ = actions.run_shell("/etc/init.d/catplay stop");
        let _ = actions.run_shell("killall -9 catplay_c2a");
        let _ = actions.run_shell("rm -f /var/run/catplay.pid");
        actions.sleep(Duration::from_millis(200));
    }

    fn stop_recovery_udhcpd<A: RecoveryUsbActions>(actions: &A) {
        let _ = actions.run_shell(Self::STOP_RECOVERY_UDHCPD_CMD);
    }

    fn restore_carplay_best_effort<A: RecoveryUsbActions>(
        udc: &str,
        role_switch: &str,
        actions: &A,
    ) {
        // If g_iphone was already released, try the class create/bind path
        // before restarting CatPlay. This is best-effort; BootUltra still
        // retries recovery / requests a guarded reboot if CatPlay does not return.
        if !actions.path_exists(Self::IPHONE_DEFAULT_PATH).unwrap_or(false) {
            let _ = actions.write_file(Self::IPHONE_CREATE_PATH, "default");
        }
        if actions.path_exists(Self::IPHONE_DEFAULT_PATH).unwrap_or(false) {
            // Reapply udc+bind even if the class node survived a partial
            // remove: udc returns EBUSY when already bound (ignored) and bind
            // is idempotent when bound, but restores binding when unbound.
            let _ = actions.write_file("/sys/class/iphone/default/udc", udc);
            let _ = actions.write_file("/sys/class/iphone/default/bind", "1");
        }
        if let Ok(path) = Self::usb_role_path(role_switch) {
            let _ = actions.write_file(path.as_str(), "device\n");
        }
        let _ = actions.run_shell("/etc/init.d/catplay start");
    }

    fn cleanup_failed_switch<A: RecoveryUsbActions>(
        udc: &str,
        role_switch: &str,
        actions: &A,
        restore_carplay: bool,
    ) {
        Self::stop_recovery_udhcpd(actions);
        let _ = Self::teardown_configfs(actions);
        if restore_carplay {
            Self::restore_carplay_best_effort(udc, role_switch, actions);
        }
    }

    fn remove_g_iphone<A: RecoveryUsbActions>(actions: &A) -> Result<(), &'static str> {
        if !actions.path_exists(Self::IPHONE_DEFAULT_PATH)? {
            return Ok(());
        }
        for _ in 0..Self::G_IPHONE_REMOVE_ATTEMPTS {
            let write_result = actions.write_file(Self::IPHONE_REMOVE_PATH, "default");
            actions.sleep(Self::G_IPHONE_REMOVE_POLL);
            if !actions.path_exists(Self::IPHONE_DEFAULT_PATH)? {
                if write_result.is_err() {
                    return Err("g_iphone removal failed");
                }
                return Ok(());
            }
        }
        Err("g_iphone removal failed")
    }

    fn prepare_modules<A: RecoveryUsbActions>(actions: &A) -> Result<(), ModprobeError> {
        let _ = actions.modprobe("libcomposite");
        let _ = actions.modprobe("configfs");
        Ok(())
    }

    fn record_cleanup_error(first_error: &mut Option<&'static str>, result: Result<(), &'static str>) {
        if let Err(err) = result
            && first_error.is_none()
        {
            *first_error = Some(err);
        }
    }

    fn create_ncm_gadget_configfs<A: RecoveryUsbActions>(actions: &A) -> Result<(), &'static str> {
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

        Ok(())
    }

    fn bind_ncm_gadget<A: RecoveryUsbActions>(udc: &str, actions: &A) -> Result<(), &'static str> {
        actions.write_file("/sys/kernel/config/usb_gadget/ncm_gadget/UDC", udc)?;
        Ok(())
    }

    fn gadget_interface<A: RecoveryUsbActions>(actions: &A) -> Result<String<64>, &'static str> {
        let path = concat!(
            "/sys/kernel/config/usb_gadget/ncm_gadget",
            "/functions/ncm.usb0/ifname"
        );
        let raw = actions.read_file(path)?;
        let trimmed = raw.trim();
        if !valid_interface_name(trimmed) {
            return Err("invalid gadget interface name");
        }
        let mut iface = String::new();
        iface
            .push_str(trimmed)
            .map_err(|_| "gadget interface name too long")?;
        Ok(iface)
    }

    fn configure_network<A: RecoveryUsbActions>(
        iface: &str,
        actions: &A,
    ) -> Result<(), &'static str> {
        let up = heapless::format!(128; "ip link set {} up", iface)
            .map_err(|_| "gadget interface name too long")?;
        actions.run_shell(up.as_str())?;
        let addr = heapless::format!(128; "ip addr replace 192.168.51.2/24 dev {}", iface)
            .map_err(|_| "gadget interface name too long")?;
        actions.run_shell(addr.as_str())?;
        Ok(())
    }

    pub(crate) fn usb_role_path(role_switch: &str) -> Result<String<128>, &'static str> {
        heapless::format!(128; "/sys/class/usb_role/{}-role-switch/role", role_switch).map_err(|_| "udc too long")
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::boot::boot_platform::{
        Boot, BootPlatform, BootTarget, decide_recovery_admission,
    };
    use core::cell::Cell;
    use std::cell::RefCell;
    use std::string::String as StdString;
    use std::vec::Vec;

    struct RecordingActions {
        modprobes: Cell<u32>,
        shells: Cell<u32>,
        writes: Cell<u32>,
        umounts: Cell<u32>,
        symlinks: Cell<u32>,
        sleeps: Cell<u32>,
        udhcpd_starts: Cell<u32>,
        fail_write: Option<&'static str>,
        fail_umount: Option<&'static str>,
        fail_unlink: Option<&'static str>,
        fail_rmdir: Option<&'static str>,
        gadget_exists: Cell<bool>,
        udhcpd_present: bool,
        fail_udhcpd: bool,
        iphone_default: Cell<bool>,
        iphone_remove_sticks: bool,
        carplay_running: Cell<bool>,
        ifname: &'static str,
        bind_gates_ifname: bool,
        pre_bind_ifname: &'static str,
        udc_bound: Cell<bool>,
        events: RefCell<Vec<StdString>>,
        shell_cmds: RefCell<Vec<StdString>>,
        unlinks: RefCell<Vec<StdString>>,
        rmdirs: RefCell<Vec<StdString>>,
        udhcpd_ifaces: RefCell<Vec<StdString>>,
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
                fail_umount: None,
                fail_unlink: None,
                fail_rmdir: None,
                gadget_exists: Cell::new(false),
                udhcpd_present: true,
                fail_udhcpd: false,
                iphone_default: Cell::new(true),
                iphone_remove_sticks: false,
                carplay_running: Cell::new(true),
                ifname: "usb0\n",
                bind_gates_ifname: false,
                pre_bind_ifname: "prebind placeholder\n",
                udc_bound: Cell::new(false),
                events: RefCell::new(Vec::new()),
                shell_cmds: RefCell::new(Vec::new()),
                unlinks: RefCell::new(Vec::new()),
                rmdirs: RefCell::new(Vec::new()),
                udhcpd_ifaces: RefCell::new(Vec::new()),
            }
        }

        fn fail_on_write(path: &'static str) -> Self {
            let mut s = Self::clean();
            s.fail_write = Some(path);
            s
        }

        fn fail_on_umount(path: &'static str) -> Self {
            let mut s = Self::with_existing_gadget();
            s.fail_umount = Some(path);
            s
        }

        fn fail_on_unlink(path: &'static str) -> Self {
            let mut s = Self::with_existing_gadget();
            s.fail_unlink = Some(path);
            s
        }

        fn fail_on_rmdir(path: &'static str) -> Self {
            let mut s = Self::with_existing_gadget();
            s.fail_rmdir = Some(path);
            s
        }

        fn with_existing_gadget() -> Self {
            let s = Self::clean();
            s.gadget_exists.set(true);
            s
        }

        fn without_udhcpd() -> Self {
            let mut s = Self::clean();
            s.udhcpd_present = false;
            s
        }

        fn with_ifname(ifname: &'static str) -> Self {
            let mut s = Self::clean();
            s.ifname = ifname;
            s
        }

        fn with_bind_gated_ifname(post_bind_ifname: &'static str) -> Self {
            let mut s = Self::clean();
            s.bind_gates_ifname = true;
            s.pre_bind_ifname = "prebind placeholder\n";
            s.ifname = post_bind_ifname;
            s
        }

        fn record(&self, event: StdString) {
            self.events.borrow_mut().push(event);
        }

        fn total_side_effects(&self) -> u32 {
            self.modprobes.get()
                + self.shells.get()
                + self.writes.get()
                + self.umounts.get()
                + self.symlinks.get()
                + self.sleeps.get()
                + self.udhcpd_starts.get()
                + self.unlinks.borrow().len() as u32
                + self.rmdirs.borrow().len() as u32
        }
    }

    impl RecoveryUsbActions for RecordingActions {
        fn modprobe(&self, _module: &str) -> Result<(), ModprobeError> {
            self.modprobes.set(self.modprobes.get() + 1);
            Ok(())
        }
        fn run_shell(&self, cmd: &str) -> Result<(), &'static str> {
            self.shells.set(self.shells.get() + 1);
            self.shell_cmds.borrow_mut().push(cmd.to_string());
            self.record(format!("shell:{cmd}"));
            if cmd == "mkdir -p /sys/kernel/config/usb_gadget/ncm_gadget" {
                self.gadget_exists.set(true);
            }
            Ok(())
        }
        fn write_file(&self, path: &str, data: &str) -> Result<(), &'static str> {
            self.writes.set(self.writes.get() + 1);
            self.record(format!("write:{path}={data:?}"));
            if path == "/sys/kernel/config/usb_gadget/ncm_gadget/UDC"
                && !data.is_empty()
                && data != "\n"
            {
                self.udc_bound.set(true);
            }
            if path == "/sys/class/iphone/remove" && !self.iphone_remove_sticks {
                self.iphone_default.set(false);
            }
            if path == RecoveryGadget::IPHONE_CREATE_PATH && data == "default" {
                self.iphone_default.set(true);
            }
            if self.fail_write == Some(path) {
                return Err("injected write failure");
            }
            Ok(())
        }
        fn unbind_udc(&self, path: &str) -> Result<(), &'static str> {
            // Reuse write_file so instrumentation/events stay identical.
            self.write_file(path, "\n")
        }
        fn read_file(&self, path: &str) -> Result<String<64>, &'static str> {
            self.record(format!("read:{path}"));
            let value = if self.bind_gates_ifname && !self.udc_bound.get() {
                self.pre_bind_ifname
            } else {
                self.ifname
            };
            let mut out = String::new();
            out.push_str(value).map_err(|_| "ifname too long")?;
            Ok(out)
        }
        fn path_exists(&self, path: &str) -> Result<bool, &'static str> {
            if path == RecoveryGadget::UDHCPD_PATH {
                return Ok(self.udhcpd_present);
            }
            if path == RecoveryGadget::IPHONE_DEFAULT_PATH {
                return Ok(self.iphone_default.get());
            }
            if path == RecoveryGadget::IPHONE_CREATE_PATH {
                return Ok(true);
            }
            Ok(self.gadget_exists.get() && path == RecoveryGadget::GADGET_DIR)
        }
        fn path_umount(&self, path: &str) -> Result<(), &'static str> {
            self.umounts.set(self.umounts.get() + 1);
            self.record(format!("umount:{path}"));
            if self.fail_umount == Some(path) {
                return Err("injected umount failure");
            }
            Ok(())
        }
        fn path_unlink(&self, path: &str) -> Result<(), &'static str> {
            self.unlinks.borrow_mut().push(path.to_string());
            self.record(format!("unlink:{path}"));
            if self.fail_unlink == Some(path) {
                return Err("injected unlink failure");
            }
            Ok(())
        }
        fn path_rmdir(&self, path: &str) -> Result<(), &'static str> {
            self.rmdirs.borrow_mut().push(path.to_string());
            self.record(format!("rmdir:{path}"));
            if self.fail_rmdir == Some(path) {
                return Err("injected rmdir failure");
            }
            Ok(())
        }
        fn ensure_symlink(&self, _target: &str, _link: &str) -> Result<(), &'static str> {
            self.symlinks.set(self.symlinks.get() + 1);
            Ok(())
        }
        fn sleep(&self, _duration: Duration) {
            self.sleeps.set(self.sleeps.get() + 1);
        }
        fn start_udhcpd(&self, iface: &str) -> Result<(), &'static str> {
            self.record(format!("start_udhcpd:{iface}"));
            if self.fail_udhcpd {
                return Err("udhcpd start failed");
            }
            self.udhcpd_starts.set(self.udhcpd_starts.get() + 1);
            self.udhcpd_ifaces.borrow_mut().push(iface.to_string());
            Ok(())
        }
        fn catplay_running(&self) -> bool {
            self.carplay_running.get()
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
            boot(BootPlatform::V851SeYunlian, Some("musb-hdrc.2.auto"), None),
            boot(BootPlatform::V851SeYunlian, None, Some("4100000.usb")),
            boot(BootPlatform::V851SeYunlian, None, None),
        ];
        for boot in cases {
            let admission = decide_recovery_admission(&boot);
            assert!(!admission.is_allowed(), "case must be denied: {admission:?}");
            let actions = RecordingActions::clean();
            let outcome = RecoveryGadget::start_with_admission(admission, &actions);
            assert!(matches!(outcome, RecoveryStartOutcome::Skipped(_)), "outcome: {outcome:?}");
            assert_eq!(actions.total_side_effects(), 0, "skipped path must not touch USB/gadget");
            assert_eq!(actions.udhcpd_starts.get(), 0);
        }
    }

    #[test]
    fn yunlian_recovery_is_allowed_independent_of_persist_or_proof_state() {
        // Recovery access must not depend on persist/proof flags that can be
        // unknown or unattainable at runtime, especially on Yunlian where
        // CONFIG_MODULE_UNLOAD is unset and every non-CarPlay path falls back here.
        let profile = BootPlatform::boot_params_v851se_yunlian();
        let admission = decide_recovery_admission(&profile);
        assert_eq!(
            admission,
            crate::boot::boot_platform::RecoveryAdmission::Allowed {
                udc: "musb-hdrc.2.auto",
                role_switch: "4100000.usb",
            }
        );
        let actions = RecordingActions::clean();
        let outcome = RecoveryGadget::start_with_admission(admission, &actions);
        assert_eq!(outcome, RecoveryStartOutcome::Verified);
        assert_eq!(actions.udhcpd_starts.get(), 1);
    }

    #[test]
    fn full_recovery_transition_removes_iphone_device_before_binding_ncm() {
        let profile = BootPlatform::boot_params_v851se_yunlian();
        let admission = decide_recovery_admission(&profile);
        let actions = RecordingActions::clean();
        let outcome = RecoveryGadget::start_with_admission(admission, &actions);
        assert_eq!(outcome, RecoveryStartOutcome::Verified);
        let events = actions.events.borrow();
        let remove = events
            .iter()
            .position(|e| e.starts_with("write:/sys/class/iphone/remove="))
            .expect("runtime gadget switch must release bound g_iphone via sysfs remove");
        let bind = events
            .iter()
            .position(|e| {
                e.starts_with("write:/sys/kernel/config/usb_gadget/ncm_gadget/UDC=")
                    && e.contains("musb-hdrc.2.auto")
            })
            .expect("NCM gadget bind must occur");
        assert!(remove < bind, "g_iphone must release UDC before NCM bind: {events:?}");
        let start_udhcpd = events
            .iter()
            .position(|e| e.starts_with("start_udhcpd:"))
            .expect("udhcpd start after NCM bind");
        assert!(bind < start_udhcpd, "NCM must bind before DHCP starts: {events:?}");
        let shells = actions.shell_cmds.borrow();
        let stop = shells.iter().position(|c| c == "/etc/init.d/catplay stop").expect("stop catplay");
        assert!(stop < remove, "CatPlay service stops before USB release: {shells:?}");
        let mv_event = events
            .iter()
            .position(|e| e == "shell:mv /usr/bin/catplay_c2a /usr/bin/catplay_c2a.bak")
            .expect("disable catplay binary after recovery verified");
        assert!(mv_event > start_udhcpd, "binary moved only after udhcpd start: {events:?}");
        let role_write = events
            .iter()
            .position(|e| e.starts_with("write:/sys/class/usb_role/"))
            .expect("role switch write");
        assert!(role_write > start_udhcpd, "role switch after recovery up: {events:?}");
    }

    #[test]
    fn g_iphone_removal_failure_aborts_before_bind_and_keeps_catplay_binary() {
        let profile = BootPlatform::boot_params_v851se_yunlian();
        let admission = decide_recovery_admission(&profile);
        let mut actions = RecordingActions::clean();
        actions.iphone_remove_sticks = true;
        let outcome = RecoveryGadget::start_with_admission(admission, &actions);
        assert_eq!(outcome, RecoveryStartOutcome::Failed("g_iphone removal failed"));
        let events = actions.events.borrow();
        assert!(
            !events.iter().any(|e| {
                e.starts_with("write:/sys/kernel/config/usb_gadget/ncm_gadget/UDC=")
                    && !e.contains("=\"\\n\"")
            }),
            "must not bind NCM when g_iphone removal failed: {events:?}"
        );
        assert_eq!(actions.udhcpd_starts.get(), 0);
        let shells = actions.shell_cmds.borrow();
        assert!(
            !shells.iter().any(|c| c == "mv /usr/bin/catplay_c2a /usr/bin/catplay_c2a.bak"),
            "CarPlay binary must not be disabled before recovery is verified: {shells:?}"
        );
        assert!(
            shells.iter().any(|c| c == "/etc/init.d/catplay start"),
            "best-effort CarPlay restart after failed switch: {shells:?}"
        );
        assert!(actions.unlinks.borrow().len() >= RecoveryGadget::CLEANUP_UNLINKS.len());
    }

    #[test]
    fn failed_bind_or_udhcpd_rolls_back_partial_configfs_without_verifying() {
        for label in ["bind", "udhcpd"] {
            let profile = BootPlatform::boot_params_v851se_yunlian();
            let admission = decide_recovery_admission(&profile);
            let mut actions = RecordingActions::clean();
            if label == "bind" {
                actions.fail_write = Some("/sys/kernel/config/usb_gadget/ncm_gadget/UDC");
            } else {
                actions.fail_udhcpd = true;
            }
            let outcome = RecoveryGadget::start_with_admission(admission, &actions);
            assert!(matches!(outcome, RecoveryStartOutcome::Failed(_)), "{label}: {outcome:?}");
            assert_eq!(
                actions.unlinks.borrow().len(),
                RecoveryGadget::CLEANUP_UNLINKS.len(),
                "{label}: partial configfs symlinks must be torn down"
            );
            assert_eq!(
                actions.rmdirs.borrow().len(),
                RecoveryGadget::CLEANUP_RMDIRS.len(),
                "{label}: partial configfs directories must be torn down"
            );
            let shells = actions.shell_cmds.borrow();
            assert!(
                !shells.iter().any(|c| c == "mv /usr/bin/catplay_c2a /usr/bin/catplay_c2a.bak"),
                "{label}: binary move only after Verified: {shells:?}"
            );
            assert!(
                shells.iter().any(|c| c == "/etc/init.d/catplay start"),
                "{label}: post-stop failure must attempt CarPlay restore: {shells:?}"
            );
            let events = actions.events.borrow();
            assert!(
                events.iter().any(|e| e == "write:/sys/class/iphone/create=\"default\""),
                "{label}: must recreate g_iphone class node after teardown: {events:?}"
            );
            assert!(
                events.iter().any(|e| e == "write:/sys/class/iphone/default/udc=\"musb-hdrc.2.auto\""),
                "{label}: must reapply g_iphone udc: {events:?}"
            );
            assert!(
                events.iter().any(|e| e == "write:/sys/class/iphone/default/bind=\"1\""),
                "{label}: must rebind g_iphone before restarting CarPlay: {events:?}"
            );
            assert!(
                !shells.iter().any(|c| c == "killall udhcpd"),
                "{label}: must not kill AP DHCP while hostapd stays up: {shells:?}"
            );
            assert!(
                shells.iter().any(|c| c.contains("udhcpd /tmp/udhcpd.recov.conf")),
                "{label}: cleanup only stops recovery DHCP instance: {shells:?}"
            );
        }
    }

    #[test]
    fn boot_only_recovery_failure_does_not_start_disabled_carplay() {
        let profile = BootPlatform::boot_params_v851se_yunlian();
        let admission = decide_recovery_admission(&profile);
        let mut actions = RecordingActions::clean();
        actions.carplay_running.set(false);
        actions.fail_udhcpd = true;
        let outcome = RecoveryGadget::start_with_admission(admission, &actions);
        assert!(matches!(outcome, RecoveryStartOutcome::Failed("udhcpd start failed")), "{outcome:?}");
        let shells = actions.shell_cmds.borrow();
        assert!(
            !shells.iter().any(|c| c == "/etc/init.d/catplay start"),
            "carplay_enabled=false boot diagnostics must not start CarPlay on rollback: {shells:?}"
        );
        let events = actions.events.borrow();
        assert!(
            !events.iter().any(|e| {
                e.starts_with("write:/sys/class/iphone/create")
                    || e.starts_with("write:/sys/class/iphone/default/")
            }),
            "boot-only diagnostics rollback must not recreate/rebind g_iphone: {events:?}"
        );
    }

    #[test]
    fn failed_start_is_not_reported_as_verified() {
        let boot = BootPlatform::boot_params_v851();
        let admission = decide_recovery_admission(&boot);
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
        let admission = decide_recovery_admission(&boot);
        let actions = RecordingActions::clean();
        let outcome = RecoveryGadget::start_with_admission(admission, &actions);
        assert_eq!(outcome, RecoveryStartOutcome::Verified);
        assert!(actions.total_side_effects() > 0, "allowed path must perform startup actions");
        assert_eq!(actions.udhcpd_starts.get(), 1);
        assert_eq!(
            actions.udhcpd_ifaces.borrow().as_slice(),
            ["usb0".to_string()],
            "default fixture ifname should reach udhcpd"
        );
    }

    #[test]
    fn cleanup_unbinds_then_unlinks_symlinks_and_rmdirs_in_reverse_order() {
        let actions = RecordingActions::with_existing_gadget();
        RecoveryGadget::teardown_configfs(&actions).unwrap();

        let events = actions.events.borrow();
        let shell_cmds = actions.shell_cmds.borrow();
        assert!(
            !shell_cmds.iter().any(|cmd| cmd.contains("rm -rf")),
            "configfs cleanup must not use rm -rf: {shell_cmds:?}"
        );
        assert!(
            !shell_cmds.iter().any(|cmd| cmd.contains("rmdir")),
            "BusyBox lacks rmdir; cleanup must use Rust fs calls: {shell_cmds:?}"
        );

        let udc_write = events
            .iter()
            .position(|event| {
                event.starts_with("write:/sys/kernel/config/usb_gadget/ncm_gadget/UDC=")
            })
            .expect("cleanup must unbind UDC");
        let first_unlink = events
            .iter()
            .position(|event| event.starts_with("unlink:"))
            .expect("cleanup must unlink configuration symlinks");
        let first_rmdir = events
            .iter()
            .position(|event| event.starts_with("rmdir:"))
            .expect("cleanup must rmdir configfs directories");
        assert!(udc_write < first_unlink, "UDC must be unbound before unlinking");
        assert!(first_unlink < first_rmdir, "symlinks must be unlinked before rmdir");

        let unlinks = actions.unlinks.borrow();
        assert_eq!(
            unlinks.as_slice(),
            [
                "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/ncm.usb0".to_string(),
                "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/acm.usb0".to_string(),
            ]
        );

        let rmdirs = actions.rmdirs.borrow();
        assert_eq!(
            rmdirs.last().map(StdString::as_str),
            Some("/sys/kernel/config/usb_gadget/ncm_gadget"),
            "gadget root must be rmdir'd last"
        );
        assert!(
            rmdirs
                .iter()
                .any(|path| path.ends_with("/functions/ncm.usb0")),
            "ncm function directory must be removed"
        );
        assert!(
            rmdirs
                .iter()
                .any(|path| path.ends_with("/functions/acm.usb0")),
            "stale acm function directory must also be removed"
        );
        for (index, dir) in rmdirs.iter().enumerate() {
            let Some((parent, _)) = dir.rsplit_once('/') else {
                continue;
            };
            if let Some(parent_index) = rmdirs.iter().position(|candidate| candidate == parent) {
                assert!(
                    index < parent_index,
                    "child {dir} must be rmdir'd before parent {parent}"
                );
            }
        }
    }

    #[test]
    fn cleanup_never_attempts_rmdir_on_configfs_default_groups() {
        let forbidden = [
            "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/strings",
            "/sys/kernel/config/usb_gadget/ncm_gadget/strings",
            "/sys/kernel/config/usb_gadget/ncm_gadget/functions",
        ];
        for default_group in forbidden {
            assert!(
                !RecoveryGadget::CLEANUP_RMDIRS.contains(&default_group),
                "configfs rejects rmdir on default group {default_group}"
            );
        }
        let actions = RecordingActions::with_existing_gadget();
        RecoveryGadget::teardown_configfs(&actions).unwrap();
        let rmdirs = actions.rmdirs.borrow();
        for default_group in forbidden {
            assert!(
                !rmdirs.iter().any(|path| path == default_group),
                "cleanup must not attempt default group rmdir {default_group}"
            );
        }
    }

    #[test]
    fn cleanup_failure_is_propagated_before_gadget_creation() {
        // Injected UDC unbind failure must stop start_allowed before
        // create_ncm_gadget, even though best-effort teardown continues.
        let actions = RecordingActions::fail_on_write(
            "/sys/kernel/config/usb_gadget/ncm_gadget/UDC",
        );
        actions.gadget_exists.set(true);
        let boot = BootPlatform::boot_params_v851();
        let admission = decide_recovery_admission(&boot);
        let outcome = RecoveryGadget::start_with_admission(admission, &actions);
        assert_eq!(outcome, RecoveryStartOutcome::Failed("injected write failure"));
        assert_eq!(
            actions.unlinks.borrow().len(),
            RecoveryGadget::CLEANUP_UNLINKS.len(),
            "best-effort unlink teardown must continue after unbind failure"
        );
        assert_eq!(
            actions.rmdirs.borrow().len(),
            RecoveryGadget::CLEANUP_RMDIRS.len(),
            "best-effort rmdir teardown must continue after unbind failure"
        );
        let shells = actions.shell_cmds.borrow();
        assert!(
            !shells.iter().any(|cmd| cmd.starts_with("mkdir -p /sys/kernel/config/usb_gadget/ncm_gadget")),
            "gadget must not be created after cleanup failure: {shells:?}"
        );
        let events = actions.events.borrow();
        assert!(
            !events.iter().any(|event| event.contains("/ncm_gadget/idVendor")),
            "gadget attributes must not be written after cleanup failure"
        );
    }

    #[test]
    fn cleanup_propagates_umount_unlink_and_rmdir_failures_after_best_effort() {
        let cases = [
            (
                RecordingActions::fail_on_umount(
                    "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/strings/0x409",
                ),
                "injected umount failure",
            ),
            (
                RecordingActions::fail_on_unlink(
                    "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/ncm.usb0",
                ),
                "injected unlink failure",
            ),
            (
                RecordingActions::fail_on_rmdir(
                    "/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/strings/0x409",
                ),
                "injected rmdir failure",
            ),
        ];
        for (actions, expected) in cases {
            let result = RecoveryGadget::teardown_configfs(&actions);
            assert_eq!(result, Err(expected));
            assert_eq!(actions.unlinks.borrow().len(), RecoveryGadget::CLEANUP_UNLINKS.len());
            assert_eq!(actions.rmdirs.borrow().len(), RecoveryGadget::CLEANUP_RMDIRS.len());
        }
    }

    #[test]
    fn cleanup_records_first_failure_while_continuing_teardown() {
        let mut actions = RecordingActions::with_existing_gadget();
        actions.fail_unlink = Some("/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/ncm.usb0");
        actions.fail_rmdir = Some("/sys/kernel/config/usb_gadget/ncm_gadget/configs/c.1/strings/0x409");
        assert_eq!(
            RecoveryGadget::teardown_configfs(&actions),
            Err("injected unlink failure")
        );
        assert_eq!(actions.unlinks.borrow().len(), RecoveryGadget::CLEANUP_UNLINKS.len());
        assert_eq!(actions.rmdirs.borrow().len(), RecoveryGadget::CLEANUP_RMDIRS.len());
    }

    #[test]
    fn cleanup_of_absent_gadget_is_a_noop() {
        let actions = RecordingActions::clean();
        assert_eq!(
            RecoveryGadget::teardown_configfs(&actions),
            Ok(())
        );
        assert!(actions.unlinks.borrow().is_empty());
        assert!(actions.rmdirs.borrow().is_empty());
        assert_eq!(actions.umounts.get(), 0);
    }

    #[test]
    fn missing_udhcpd_fails_before_any_usb_mutation() {
        let boot = BootPlatform::boot_params_v851();
        let admission = decide_recovery_admission(&boot);
        let actions = RecordingActions::without_udhcpd();
        let outcome = RecoveryGadget::start_with_admission(admission, &actions);
        assert_eq!(outcome, RecoveryStartOutcome::Failed("udhcpd missing"));
        assert_eq!(
            actions.total_side_effects(),
            0,
            "missing udhcpd must fail before modprobe/cleanup/configfs/ip/udhcpd"
        );
        assert!(actions.events.borrow().is_empty());
    }

    #[test]
    fn recovery_gadget_uses_actual_ncm_ifname_for_ip_and_udhcpd() {
        let boot = BootPlatform::boot_params_v851();
        let admission = decide_recovery_admission(&boot);
        let actions = RecordingActions::with_ifname("usb1\n");
        let outcome = RecoveryGadget::start_with_admission(admission, &actions);
        assert_eq!(outcome, RecoveryStartOutcome::Verified);

        let cmds = actions.shell_cmds.borrow();
        assert!(
            cmds.iter().any(|cmd| cmd == "ip link set usb1 up"),
            "must bring up actual gadget ifname: {cmds:?}"
        );
        assert!(
            cmds.iter().any(|cmd| cmd == "ip addr replace 192.168.51.2/24 dev usb1"),
            "must address actual gadget ifname: {cmds:?}"
        );
        assert!(
            !cmds.iter().any(|cmd| cmd.starts_with("ip -6")),
            "no boot-window UDP/IPv6 probe setup remains: {cmds:?}"
        );
        assert!(
            !cmds.iter().any(|cmd| {
                cmd.starts_with("ip ") && cmd.split_whitespace().any(|token| token == "usb0")
            }),
            "must not hardcode usb0 when gadget reports usb1: {cmds:?}"
        );
        assert_eq!(
            actions.udhcpd_ifaces.borrow().as_slice(),
            ["usb1".to_string()],
            "udhcpd recovery config must use actual gadget ifname"
        );
        let events = actions.events.borrow();
        let bind_index = events
            .iter()
            .position(|event| {
                event.starts_with("write:/sys/kernel/config/usb_gadget/ncm_gadget/UDC=")
                    && event.contains("musb-hdrc.2.auto")
            })
            .expect("UDC bind write must be recorded");
        let read_index = events
            .iter()
            .position(|event| {
                event
                    == "read:/sys/kernel/config/usb_gadget/ncm_gadget/functions/ncm.usb0/ifname"
            })
            .expect("ifname must be read from the created ncm function");
        assert!(
            bind_index < read_index,
            "ifname must be read after UDC bind populates the real value"
        );
    }

    #[test]
    fn ifname_is_read_after_udc_bind_and_prebind_placeholder_is_not_used() {
        let boot = BootPlatform::boot_params_v851();
        let admission = decide_recovery_admission(&boot);
        // Before the UDC bind this fixture reports an invalid placeholder;
        // only the bound gadget exposes the real usb1 value.
        let actions = RecordingActions::with_bind_gated_ifname("usb1\n");
        let outcome = RecoveryGadget::start_with_admission(admission, &actions);
        assert_eq!(outcome, RecoveryStartOutcome::Verified);
        let cmds = actions.shell_cmds.borrow();
        assert!(cmds.iter().any(|cmd| cmd == "ip link set usb1 up"), "{cmds:?}");
        assert!(
            !cmds.iter().any(|cmd| cmd.contains("placeholder")),
            "pre-bind placeholder must never reach ip commands: {cmds:?}"
        );
        assert_eq!(actions.udhcpd_ifaces.borrow().as_slice(), ["usb1".to_string()]);
        let events = actions.events.borrow();
        let bind_index = events
            .iter()
            .position(|event| {
                event.starts_with("write:/sys/kernel/config/usb_gadget/ncm_gadget/UDC=")
                    && event.contains("musb-hdrc.2.auto")
            })
            .expect("UDC bind write");
        let read_index = events
            .iter()
            .position(|event| {
                event
                    == "read:/sys/kernel/config/usb_gadget/ncm_gadget/functions/ncm.usb0/ifname"
            })
            .expect("ifname read");
        assert!(bind_index < read_index, "read must happen after UDC bind");

        // And if bind never populates a valid value, the placeholder fails closed.
        let unresolved = RecordingActions::with_bind_gated_ifname("prebind placeholder\n");
        let outcome = RecoveryGadget::start_with_admission(admission, &unresolved);
        assert_eq!(outcome, RecoveryStartOutcome::Failed("invalid gadget interface name"));
    }

    #[test]
    fn invalid_gadget_ifname_fails_before_network_and_udhcpd() {
        for bad in ["", "\n", "usb0; reboot\n", "usb 0\n", "usb0/1\n", "0123456789abcdef\n"] {
            let boot = BootPlatform::boot_params_v851();
            let admission = decide_recovery_admission(&boot);
            let actions = RecordingActions::with_ifname(bad);
            let outcome = RecoveryGadget::start_with_admission(admission, &actions);
            assert!(matches!(outcome, RecoveryStartOutcome::Failed(_)), "{bad:?} => {outcome:?}");
            let cmds = actions.shell_cmds.borrow();
            assert!(
                !cmds.iter().any(|cmd| cmd.starts_with("ip ")),
                "invalid ifname {bad:?} must not reach ip commands: {cmds:?}"
            );
            assert_eq!(actions.udhcpd_starts.get(), 0, "invalid ifname {bad:?} must not start udhcpd");
        }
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
    fn yunlian_profile_recovery_is_not_gated_by_persist_or_proof() {
        let profile = BootPlatform::boot_params_v851se_yunlian();
        let admission = decide_recovery_admission(&profile);
        assert!(admission.is_allowed());
        let actions = RecordingActions::clean();
        let outcome = RecoveryGadget::start_with_admission(admission, &actions);
        assert_eq!(outcome, RecoveryStartOutcome::Verified);
    }
}
