use crate::{
    Flash, Radio, dmesg,
    modprobe_util::{ModprobeError, ModprobeUtil},
    nostd::SmallFd,
};
use heapless::{String, Vec};

const READAHEAD_PATH_LEN: usize = 512;
const READAHEAD_PATHS_MAX: usize = 24;

#[derive(Debug, PartialEq, Eq)]
pub enum BootPlatform {
    Imx,
    Ingenic,
    V821,
    V851,
    V851SeYunlian,
}

#[derive(PartialEq, Eq, Debug, Clone, Copy)]
pub enum BootTarget {
    Recovery,
    CatPlay,
}

pub struct Boot<'a> {
    pub target: BootTarget,
    // A missing device-mode controller is not a reference-board UDC guess.
    pub main_udc: Option<&'a str>,
    // Optional g_iphone override; None preserves its legacy UDC mapping.
    pub main_rs_name: Option<&'a str>,
    pub main_role_switch: Option<&'a str>,
    pub extra_udc: Option<&'a str>,
    pub readahead: Vec<String<READAHEAD_PATH_LEN>, READAHEAD_PATHS_MAX>,
    // V851SE signer bus/address are unverified; absence must block startup.
    pub mfi_bus: Option<&'a str>,
    pub mfi_dev_addr: Option<&'a str>,
    pub sysctls: &'a [(&'a str, &'a str)],
    pub platform: BootPlatform,

    pub p2p_allow: bool,
    pub p2p_whitelist: &'a [Radio],
    pub p2p_without_hostapd: bool,
    pub p2p_catplay: bool,
}

fn read_cmdline_arg<const N: usize>(arg: &str) -> Option<String<N>> {
    let cmdline_fd = match SmallFd::open_readonly("/proc/cmdline") {
        Err(v) => {
            dmesg!("[boot] Failed to open /proc/cmdline: {v}");
            return None;
        }
        Ok(v) => v,
    };
    let mut cmdline_buf = [0u8; 1024];

    match cmdline_fd.read(&mut cmdline_buf) {
        Ok(read_len) => {
            let cmdline = core::str::from_utf8(&cmdline_buf[..read_len]).unwrap_or("");
            let value = cmdline.split_ascii_whitespace().find_map(|entry| {
                let (key, value) = entry.split_once('=')?;
                (key == arg).then_some(value)
            })?;
            let mut out = String::new();
            out.push_str(value).ok()?;
            Some(out)
        }
        Err(err) => {
            dmesg!("[boot] Failed to read /proc/cmdline: {err}");
            None
        }
    }
}

fn read_boot_target_from_cmdline() -> BootTarget {
    match read_cmdline_arg::<64>("c2a_boot").as_deref() {
        Some("recovery") => BootTarget::Recovery,
        _ => BootTarget::CatPlay,
    }
}

fn push_readahead_path(out: &mut Vec<String<READAHEAD_PATH_LEN>, READAHEAD_PATHS_MAX>, path: &str) -> Result<(), &'static str> {
    let mut owned = String::new();
    owned.push_str(path).map_err(|_| "path too long")?;
    out.push(owned).map_err(|_| "too many paths")
}

impl BootPlatform {
    pub fn boot_params_imx() -> Boot<'static> {
        Boot {
            target: read_boot_target_from_cmdline(),
            main_udc: Some("ci_hdrc.1"),
            main_rs_name: None,
            main_role_switch: Some("ci_hdrc.1"),
            extra_udc: Some("ci_hdrc.0"),
            readahead: Vec::new(),
            mfi_bus: Some("1"),
            mfi_dev_addr: Some("0x11"),
            sysctls: &[
                ("net.ipv4.tcp_rmem", "4096 262144 16777216"),
                ("net.ipv4.tcp_wmem", "4096 262144 16777216"),
                ("net.core.rmem_max", "16777216"),
                ("net.core.rmem_default", "2097152"),
                ("net.core.wmem_max", "16777216"),
                ("net.core.wmem_default", "2097152"),
                ("net.ipv4.tcp_moderate_rcvbuf", "1"),
                ("net.ipv4.tcp_low_latency", "1"),

                ("vm.dirty_expire_centisecs", "100"),
                ("vm.dirty_writeback_centisecs", "100")

            ],
            platform: BootPlatform::Imx,

            p2p_allow: false,
            p2p_whitelist: &[],
            p2p_catplay: false,
            p2p_without_hostapd: false,
        }
    }

    pub fn boot_params_ultra() -> Boot<'static> {
        let mut readahead = Vec::new();
        for m in ["aic8800_bsp", "aic8800_fdrv"] {
            if let Err(err) = ModprobeUtil::for_each_dependency_module_path(m, |path| {
                push_readahead_path(&mut readahead, path).map_err(|_| ModprobeError::PushStrFailed)
            }) {
                dmesg!("[boot] Failed to add {m} module paths to readahead: {err:?}");
            }
        }

        for path in [
            "/lib/firmware/aic8800_fw/SDIO/aic8800D80/fw_patch_table_8800d80_u02.bin",
            "/lib/firmware/aic8800_fw/SDIO/aic8800D80/fw_adid_8800d80_u02.bin",
            "/lib/firmware/aic8800_fw/SDIO/aic8800D80/fw_patch_8800d80_u02.bin",
            "/lib/firmware/aic8800_fw/SDIO/aic8800D80/fw_patch_8800d80_u02_ext0.bin",
            "/lib/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_h_u02.bin",
            "/lib/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_u02.bin",
            "/usr/bin/catplay_c2a",
            "/bin/busybox",
            "/usr/libexec/bluetooth/bluetoothd",
            // "/usr/sbin/wpa_supplicant",
            // "/usr/sbin/wpa_cli",
            "/usr/sbin/hostapd",
        ] {
            if let Err(err) = push_readahead_path(&mut readahead, path) {
                dmesg!("[boot] Failed to add {path} to readahead: {err}");
            }
        }

        Boot {
            target: read_boot_target_from_cmdline(),
            main_udc: Some("13500000.usb"),
            main_rs_name: None,
            main_role_switch: Some("13500000.usb"),
            extra_udc: None,
            readahead,
            mfi_bus: Some("0"),
            mfi_dev_addr: Some("0x10"),
            sysctls: &[
                ("net.core.netdev_max_backlog", "512"),
                ("net.ipv4.tcp_moderate_rcvbuf", "1"),
                ("net.ipv4.tcp_low_latency", "1"),
                ("net.ipv4.tcp_max_orphans", "256"),
                ("net.ipv4.tcp_tw_reuse", "1"),
                ("vm.watermark_boost_factor", "0"),
                ("vm.watermark_scale_factor", "10"),
                ("vm.min_free_kbytes", "2048"),
                ("vm.swappiness", "10"),
                ("vm.vfs_cache_pressure", "500"),
                ("vm.page-cluster", "0"),

                ("vm.dirty_expire_centisecs", "100"),
                ("vm.dirty_writeback_centisecs", "100")
            ],
            platform: BootPlatform::Ingenic,

            // Disable AIC8800 P2P for now. Why?
            // Because testing shows iOS is slightly(~1-2s) slower to discover it
            // and the stability level is exactly the same as with a normal hotspot. 
            p2p_allow: false,
            p2p_whitelist: &[Radio::AIC8800D80],
            p2p_catplay: false,
            p2p_without_hostapd: true,
        }
    }

    pub fn boot_params_v821() -> Boot<'static> {
        let mut readahead = Vec::new();
        for m in ["aic8800_bsp", "aic8800_fdrv"] {
            if let Err(err) = ModprobeUtil::for_each_dependency_module_path(m, |path| {
                push_readahead_path(&mut readahead, path).map_err(|_| ModprobeError::PushStrFailed)
            }) {
                dmesg!("[boot] Failed to add {m} module paths to readahead: {err:?}");
            }
        }

        for path in [
            "/lib/firmware/aic8800_fw/SDIO/aic8800D80/fw_patch_table_8800d80_u02.bin",
            "/lib/firmware/aic8800_fw/SDIO/aic8800D80/fw_adid_8800d80_u02.bin",
            "/lib/firmware/aic8800_fw/SDIO/aic8800D80/fw_patch_8800d80_u02.bin",
            "/lib/firmware/aic8800_fw/SDIO/aic8800D80/fw_patch_8800d80_u02_ext0.bin",
            "/lib/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_h_u02.bin",
            "/lib/firmware/aic8800_fw/SDIO/aic8800D80/fmacfw_8800d80_u02.bin",
            "/usr/bin/catplay_c2a",
            "/bin/busybox",
            "/usr/libexec/bluetooth/bluetoothd",
            // "/usr/sbin/wpa_supplicant",
            // "/usr/sbin/wpa_cli",
            "/usr/sbin/hostapd",
        ] {
            if let Err(err) = push_readahead_path(&mut readahead, path) {
                dmesg!("[boot] Failed to add {path} to readahead: {err}");
            }
        }

        Boot {
            target: read_boot_target_from_cmdline(),
            main_udc: Some("musb-hdrc.1.auto"),
            main_rs_name: None,
            main_role_switch: Some("44100000.usb"),
            extra_udc: None,
            readahead,
            mfi_bus: Some("1"),
            mfi_dev_addr: Some("0x11"),
            sysctls: &[
                ("net.core.netdev_max_backlog", "512"),
                ("net.ipv4.tcp_moderate_rcvbuf", "1"),
                ("net.ipv4.tcp_low_latency", "1"),
                ("net.ipv4.tcp_max_orphans", "256"),
                ("net.ipv4.tcp_tw_reuse", "1"),
                ("vm.watermark_boost_factor", "0"),
                ("vm.watermark_scale_factor", "10"),
                ("vm.min_free_kbytes", "2048"),
                ("vm.swappiness", "10"),
                ("vm.vfs_cache_pressure", "500"),
                ("vm.page-cluster", "0"),

                ("vm.dirty_expire_centisecs", "100"),
                ("vm.dirty_writeback_centisecs", "100")
            ],
            platform: BootPlatform::V821,

            p2p_allow: false,
            p2p_whitelist: &[Radio::AIC8800D80],
            p2p_catplay: false,
            p2p_without_hostapd: true,
        }
    }

    pub fn boot_params_v851() -> Boot<'static> {
        Boot {
            target: read_boot_target_from_cmdline(),
            main_udc: Some("musb-hdrc.2.auto"),
            main_rs_name: Some("4100000.usb"),
            main_role_switch: Some("4100000.usb"),
            extra_udc: None,
            readahead: Vec::new(),
            mfi_bus: Some("3"),
            mfi_dev_addr: Some("0x10"),
            sysctls: &[
                ("net.core.netdev_max_backlog", "512"),
                ("net.ipv4.tcp_moderate_rcvbuf", "1"),
                ("net.ipv4.tcp_low_latency", "1"),
                ("net.ipv4.tcp_max_orphans", "256"),
                ("net.ipv4.tcp_tw_reuse", "1"),
                ("vm.watermark_boost_factor", "0"),
                ("vm.watermark_scale_factor", "10"),
                ("vm.min_free_kbytes", "2048"),
                ("vm.swappiness", "10"),
                ("vm.vfs_cache_pressure", "500"),
                ("vm.page-cluster", "0"),
                ("vm.dirty_expire_centisecs", "100"),
                ("vm.dirty_writeback_centisecs", "100"),
            ],
            platform: BootPlatform::V851,
            p2p_allow: false,
            p2p_whitelist: &[Radio::AIC8800D80],
            p2p_without_hostapd: true,
            p2p_catplay: false,
        }
    }

    /// Hardware verification (2026-11-26, cert 908 B) confirmed the Yunlian
    /// MFi chip on gpio_i2c0 (/dev/i2c-0, bus_offset = 0) at 0x10 (16).
    /// Read-only live sysfs capture on the dongle (Stage-N1 RAM system,
    /// kernel 7.2.13-c2a) confirmed:
    /// - `/sys/class/udc/` = `musb-hdrc.2.auto` (state `configured`)
    /// - `/sys/class/usb_role/` = `4100000.usb-role-switch` (role `device`)
    /// - gadget functions `ncm.usb0`, `acm.usb0`; `/sys/class/typec` absent.
    ///
    /// Both `RecoveryGadget::usb_role_path()` and `g_iphone`'s
    /// `iphone_rs_sysfs_create()` format
    /// `/sys/class/usb_role/<name>-role-switch/role`, so `main_rs_name` and
    /// `main_role_switch` take the stem `"4100000.usb"` (NOT
    /// `"4100000.usb-role-switch"`). `main_rs_name` is required because
    /// `g_iphone`'s `iphone_rs_sysfs_name()` only maps `2184200.usb` and
    /// `musb-hdrc.1.auto`, not `musb-hdrc.2.auto`.
    ///
    /// Admission gates (`RecoveryEvidence::Unproven`, `PersistBacking::Flash`,
    /// and `BoardNotAdmitted`) intentionally stay closed: `g_iphone.ko`
    /// loading/role-switching and `RecoveryGadget` unbind/rebind have NOT
    /// been tested on this device.
    pub fn boot_params_v851se_yunlian() -> Boot<'static> {
        let mut boot = Self::boot_params_v851();
        boot.platform = Self::V851SeYunlian;
        boot.main_udc = Some("musb-hdrc.2.auto");
        boot.main_rs_name = Some("4100000.usb");
        boot.main_role_switch = Some("4100000.usb");
        boot.mfi_bus = Some("0");
        boot.mfi_dev_addr = Some("0x10");
        boot
    }

    /// The Yunlian DT identifies this exact board, rather than every V851S3
    /// reference platform. Never apply board-specific security policy based
    /// solely on the SoC's generic compatible string.
    pub fn is_v851se_yunlian() -> bool {
        for path in [
            "/proc/device-tree/compatible",
            "/sys/firmware/devicetree/base/compatible",
        ] {
            let Ok(fd) = SmallFd::open_readonly(path) else {
                continue;
            };
            let mut bytes = [0u8; 512];
            let Ok(len) = fd.read(&mut bytes) else {
                continue;
            };
            if dt_has_compatible(&bytes[..len], b"catplay,v851se-yunlian") {
                return true;
            }
        }
        false
    }

    pub fn is_v851() -> bool {
        for path in [
            "/proc/device-tree/compatible",
            "/sys/firmware/devicetree/base/compatible",
        ] {
            let Ok(fd) = SmallFd::open_readonly(path) else {
                continue;
            };
            let mut bytes = [0u8; 512];
            let Ok(len) = fd.read(&mut bytes) else {
                continue;
            };
            if bytes[..len].split(|byte| *byte == 0).any(|compat| {
                compat == b"allwinner,sun8i-v853"
                    || compat == b"catplay,v851s3-aic8800d80"
                    || compat == b"catplay,v851s3-aic8800d80-recov"
            }) {
                return true;
            }
        }
        false
    }

    pub fn params(&self) -> Boot<'static> {
        match self {
            BootPlatform::Imx => Self::boot_params_imx(),
            BootPlatform::Ingenic => Self::boot_params_ultra(),
            BootPlatform::V821 => Self::boot_params_v821(),
            BootPlatform::V851 => Self::boot_params_v851(),
            BootPlatform::V851SeYunlian => Self::boot_params_v851se_yunlian(),
        }
    }

    pub fn detect() -> Self {
        #[cfg(target_arch = "riscv32")]
        return BootPlatform::V821;

        if Self::is_v851se_yunlian() {
            return BootPlatform::V851SeYunlian;
        }
        if Self::is_v851() {
            return BootPlatform::V851;
        }

        match Flash::is_ultra() {
            true => BootPlatform::Ingenic,
            false => BootPlatform::Imx,
        }
    }
}

impl<'a> Boot<'a> {
    /// The legacy debug shell is unauthenticated and binds all interfaces.
    /// Never publish it automatically on the experimental Yunlian AP.
    pub fn spawn_legacy_debug_telnet(&self) -> bool {
        self.platform != BootPlatform::V851SeYunlian
    }

    pub fn carplay_io(&self) -> Option<(&str, &str, &str)> {
        Some((self.main_udc?, self.mfi_bus?, self.mfi_dev_addr?))
    }

    pub fn recovery_io(&self) -> Option<(&str, &str)> {
        Some((self.main_udc?, self.main_role_switch?))
    }
}

fn dt_has_compatible(data: &[u8], compatible: &[u8]) -> bool {
    data.split(|byte| *byte == 0).any(|entry| entry == compatible)
}

/// Independent evidence that the recovery path has been proven on this
/// board/build. A copied UDC tuple or a successful-looking local command
/// is not evidence. Yunlian has no proven recovery path in this build.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RecoveryEvidence {
    Unproven,
    Proven,
}

impl RecoveryEvidence {
    pub fn is_proven(self) -> bool {
        matches!(self, Self::Proven)
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReceiverDenial {
    CarplayIoIncomplete,
    BoardNotAdmitted,
    RecoveryNotProven,
    PersistNotVerified,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReceiverAdmission<'a> {
    Allowed {
        udc: &'a str,
        mfi_bus: &'a str,
        mfi_dev_addr: &'a str,
    },
    Denied(ReceiverDenial),
}

impl<'a> ReceiverAdmission<'a> {
    pub fn is_allowed(self) -> bool {
        matches!(self, Self::Allowed { .. })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RecoveryDenial {
    RecoveryIoIncomplete,
    BoardNotAdmitted,
    RecoveryNotProven,
    PersistNotVerified,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RecoveryAdmission<'a> {
    Allowed {
        udc: &'a str,
        role_switch: &'a str,
    },
    Denied(RecoveryDenial),
}

impl<'a> RecoveryAdmission<'a> {
    pub fn is_allowed(self) -> bool {
        matches!(self, Self::Allowed { .. })
    }
}

/// Pure board-scoped receiver admission. The packaged startup path must
/// consult this before loading g_iphone or starting CatPlay.
///
/// Reference boards preserve existing behavior: a complete UDC/MFi tuple
/// authorizes receiver startup. Yunlian is disabled by default; a copied
/// reference tuple cannot authorize handoff and no handoff is allowed
/// without independently proven recovery and verified persistent storage.
pub fn decide_receiver_admission<'a>(
    boot: &'a Boot<'a>,
    persist_backing: crate::boot::boot_persist::PersistBacking,
    recovery: RecoveryEvidence,
) -> ReceiverAdmission<'a> {
    let Some((udc, mfi_bus, mfi_dev_addr)) = boot.carplay_io() else {
        return ReceiverAdmission::Denied(ReceiverDenial::CarplayIoIncomplete);
    };
    match boot.platform {
        BootPlatform::V851SeYunlian => {
            // Board-scoped: keep Yunlian disabled by default. Even a
            // complete copied reference tuple cannot authorize handoff.
            if !recovery.is_proven() {
                return ReceiverAdmission::Denied(ReceiverDenial::RecoveryNotProven);
            }
            if !persist_backing.is_verified_flash() {
                return ReceiverAdmission::Denied(ReceiverDenial::PersistNotVerified);
            }
            ReceiverAdmission::Denied(ReceiverDenial::BoardNotAdmitted)
        }
        _ => ReceiverAdmission::Allowed { udc, mfi_bus, mfi_dev_addr },
    }
}

/// Pure board-scoped recovery-gadget admission. The packaged startup path
/// must consult this before any USB side effect (unbind, role-switch,
/// configfs/gadget writes, UDC bind).
///
/// Reference boards preserve existing behavior: complete UDC/role-switch
/// endpoints authorize the recovery gadget. Yunlian is disabled by
/// default and must keep diagnostic USB when board or recovery evidence
/// is incomplete.
pub fn decide_recovery_admission<'a>(
    boot: &'a Boot<'a>,
    persist_backing: crate::boot::boot_persist::PersistBacking,
    recovery: RecoveryEvidence,
) -> RecoveryAdmission<'a> {
    let Some((udc, role_switch)) = boot.recovery_io() else {
        return RecoveryAdmission::Denied(RecoveryDenial::RecoveryIoIncomplete);
    };
    match boot.platform {
        BootPlatform::V851SeYunlian => {
            if !recovery.is_proven() {
                return RecoveryAdmission::Denied(RecoveryDenial::RecoveryNotProven);
            }
            if !persist_backing.is_verified_flash() {
                return RecoveryAdmission::Denied(RecoveryDenial::PersistNotVerified);
            }
            RecoveryAdmission::Denied(RecoveryDenial::BoardNotAdmitted)
        }
        _ => RecoveryAdmission::Allowed { udc, role_switch },
    }
}

#[cfg(test)]
mod yunlian_identification_tests {
    use super::dt_has_compatible;

    #[test]
    fn matches_only_exact_nul_delimited_yunlian_board_id() {
        let compatible = b"catplay,v851se-yunlian";
        assert!(dt_has_compatible(
            b"catplay,v851se-yunlian\0allwinner,v851se\0allwinner,sun8i-v853\0",
            compatible,
        ));
        assert!(!dt_has_compatible(b"catplay,v851se-yunlian-other\0", compatible));
        assert!(!dt_has_compatible(b"other-catplay,v851se-yunlian\0", compatible));
        assert!(!dt_has_compatible(b"allwinner,sun8i-v853\0", compatible));
        assert!(!dt_has_compatible(b"", compatible));
    }
}

#[cfg(test)]
mod yunlian_startup_admission_tests {
    use super::*;

    fn boot(
        platform: BootPlatform,
        main_udc: Option<&'static str>,
        main_role_switch: Option<&'static str>,
        mfi_bus: Option<&'static str>,
        mfi_dev_addr: Option<&'static str>,
    ) -> Boot<'static> {
        Boot {
            target: BootTarget::CatPlay,
            main_udc,
            main_rs_name: None,
            main_role_switch,
            extra_udc: None,
            readahead: Vec::new(),
            mfi_bus,
            mfi_dev_addr,
            sysctls: &[],
            platform,
            p2p_allow: false,
            p2p_whitelist: &[],
            p2p_without_hostapd: false,
            p2p_catplay: false,
        }
    }

    #[test]
    fn yunlian_profile_sets_captured_usb_hardware_and_keeps_admission_closed() {
        // Real dongle Stage-N1 RAM sysfs capture (kernel 7.2.13-c2a) confirms
        // UDC musb-hdrc.2.auto and role-switch 4100000.usb-role-switch.
        // Consumers append "-role-switch/role", so rs_name and role_switch must
        // store the stem "4100000.usb" without the suffix.
        let profile = BootPlatform::boot_params_v851se_yunlian();
        assert_eq!(profile.platform, BootPlatform::V851SeYunlian);
        assert_eq!(profile.main_udc, Some("musb-hdrc.2.auto"));
        assert_eq!(profile.main_rs_name, Some("4100000.usb"));
        assert_eq!(profile.main_role_switch, Some("4100000.usb"));
        assert_eq!(profile.extra_udc, None);
        assert!(
            !profile.main_rs_name.unwrap().ends_with("-role-switch"),
            "main_rs_name must omit -role-switch because g_iphone appends it"
        );
        assert!(
            !profile.main_role_switch.unwrap().ends_with("-role-switch"),
            "main_role_switch must omit -role-switch because RecoveryGadget::usb_role_path appends it"
        );
        assert_eq!(
            profile.mfi_bus,
            Some("0"),
            "mfi_bus must use hardware-verified Yunlian bus_offset=0, not reference V851 bus 3"
        );
        assert_eq!(
            profile.mfi_dev_addr,
            Some("0x10"),
            "mfi_dev_addr must use hardware-verified Yunlian address 0x10 (16)"
        );
        assert_eq!(profile.carplay_io(), Some(("musb-hdrc.2.auto", "0", "0x10")));
        assert_eq!(profile.recovery_io(), Some(("musb-hdrc.2.auto", "4100000.usb")));
        assert!(!profile.spawn_legacy_debug_telnet());
        assert!(!decide_receiver_admission(&profile, crate::boot::boot_persist::PersistBacking::Unverified, RecoveryEvidence::Unproven).is_allowed());
        assert!(!decide_recovery_admission(&profile, crate::boot::boot_persist::PersistBacking::Unverified, RecoveryEvidence::Unproven).is_allowed());
    }

    #[test]
    fn receiver_requires_complete_udc_and_mfi_triplet() {
        let complete = boot(
            BootPlatform::V851SeYunlian,
            Some("musb-hdrc.2.auto"),
            Some("4100000.usb"),
            Some("0"),
            Some("0x10"),
        );
        assert_eq!(complete.carplay_io(), Some(("musb-hdrc.2.auto", "0", "0x10")));

        for (udc, bus, addr) in [
            (None, Some("0"), Some("0x10")),
            (Some("musb-hdrc.2.auto"), None, Some("0x10")),
            (Some("musb-hdrc.2.auto"), Some("0"), None),
        ] {
            let incomplete = boot(BootPlatform::V851SeYunlian, udc, Some("4100000.usb"), bus, addr);
            assert_eq!(
                incomplete.carplay_io(),
                None,
                "partial receiver endpoint set must not be ready: {udc:?} {bus:?} {addr:?}"
            );
        }
    }

    #[test]
    fn unverified_recovery_requires_both_udc_and_role_switch() {
        for (udc, role) in [
            (None, Some("4100000.usb")),
            (Some("musb-hdrc.2.auto"), None),
            (None, None),
        ] {
            let incomplete = boot(BootPlatform::V851SeYunlian, udc, role, None, None);
            assert_eq!(
                incomplete.recovery_io(),
                None,
                "recovery must not be ready without both endpoints: {udc:?} {role:?}"
            );
        }

        let complete = boot(
            BootPlatform::V851SeYunlian,
            Some("musb-hdrc.2.auto"),
            Some("4100000.usb"),
            None,
            None,
        );
        assert_eq!(complete.recovery_io(), Some(("musb-hdrc.2.auto", "4100000.usb")));
        assert!(complete.carplay_io().is_none(), "recovery endpoints are not receiver endpoints");
    }

    #[test]
    fn signer_presence_without_usb_controller_does_not_enable_receiver() {
        let signer_only = boot(BootPlatform::V851SeYunlian, None, None, Some("0"), Some("0x10"));
        assert_eq!(signer_only.carplay_io(), None);
        assert_eq!(signer_only.recovery_io(), None);
    }
}

#[cfg(test)]
mod v851se_profile_tests {
    use super::*;

    #[test]
    fn yunlian_profile_sets_verified_usb_and_mfi_and_keeps_gates_closed() {
        let profile = BootPlatform::boot_params_v851se_yunlian();
        assert_eq!(profile.platform, BootPlatform::V851SeYunlian);
        assert_eq!(profile.carplay_io(), Some(("musb-hdrc.2.auto", "0", "0x10")));
        assert_eq!(profile.recovery_io(), Some(("musb-hdrc.2.auto", "4100000.usb")));
        assert_eq!(profile.main_udc, Some("musb-hdrc.2.auto"));
        assert_eq!(profile.mfi_bus, Some("0"));
        assert_eq!(profile.mfi_dev_addr, Some("0x10"));
        assert_eq!(profile.main_rs_name, Some("4100000.usb"));
        assert_eq!(profile.main_role_switch, Some("4100000.usb"));
        assert!(!profile.p2p_allow);
        assert!(!profile.spawn_legacy_debug_telnet());
    }

    #[test]
    fn reference_v851s3_keeps_original_verified_defaults_unchanged() {
        let reference = BootPlatform::boot_params_v851();
        assert_eq!(reference.platform, BootPlatform::V851);
        assert_eq!(reference.carplay_io(), Some(("musb-hdrc.2.auto", "3", "0x10")));
        assert_eq!(reference.recovery_io(), Some(("musb-hdrc.2.auto", "4100000.usb")));
        assert!(reference.spawn_legacy_debug_telnet());
    }

    #[test]
    fn generic_soc_compatible_must_not_match_exact_yunlian_identity() {
        assert!(dt_has_compatible(b"allwinner,sun8i-v853\0", b"allwinner,sun8i-v853"));
        assert!(!dt_has_compatible(b"allwinner,sun8i-v853\0", b"catplay,v851se-yunlian"));
    }
}

#[cfg(test)]
mod yunlian_admission_decision_tests {
    use super::*;
    use crate::boot::boot_persist::PersistBacking;

    fn boot(
        platform: BootPlatform,
        main_udc: Option<&'static str>,
        main_role_switch: Option<&'static str>,
        mfi_bus: Option<&'static str>,
        mfi_dev_addr: Option<&'static str>,
    ) -> Boot<'static> {
        Boot {
            target: BootTarget::CatPlay,
            main_udc,
            main_rs_name: None,
            main_role_switch,
            extra_udc: None,
            readahead: Vec::new(),
            mfi_bus,
            mfi_dev_addr,
            sysctls: &[],
            platform,
            p2p_allow: false,
            p2p_whitelist: &[],
            p2p_without_hostapd: false,
            p2p_catplay: false,
        }
    }

    #[test]
    fn copied_complete_reference_tuple_does_not_authorize_yunlian_receiver() {
        // This is the #689/#997 gap 1: a Yunlian Boot carrying the complete
        // reference UDC/MFi tuple must still be denied by board-scoped admission.
        let copied = boot(
            BootPlatform::V851SeYunlian,
            Some("musb-hdrc.2.auto"),
            Some("4100000.usb"),
            Some("3"),
            Some("0x10"),
        );
        assert_eq!(
            decide_receiver_admission(&copied, PersistBacking::Flash, RecoveryEvidence::Proven),
            ReceiverAdmission::Denied(ReceiverDenial::BoardNotAdmitted)
        );
    }

    #[test]
    fn yunlian_receiver_denied_for_missing_or_ambiguous_evidence() {
        let complete = boot(
            BootPlatform::V851SeYunlian,
            Some("musb-hdrc.2.auto"),
            Some("4100000.usb"),
            Some("0"),
            Some("0x10"),
        );
        // Incomplete/ambiguous tuple.
        let partial = boot(BootPlatform::V851SeYunlian, Some("musb-hdrc.2.auto"), Some("4100000.usb"), Some("0"), None);
        assert_eq!(
            decide_receiver_admission(&partial, PersistBacking::Flash, RecoveryEvidence::Proven),
            ReceiverAdmission::Denied(ReceiverDenial::CarplayIoIncomplete)
        );
        // Unproven recovery.
        assert_eq!(
            decide_receiver_admission(&complete, PersistBacking::Flash, RecoveryEvidence::Unproven),
            ReceiverAdmission::Denied(ReceiverDenial::RecoveryNotProven)
        );
        // Fallback / unverified storage.
        assert_eq!(
            decide_receiver_admission(&complete, PersistBacking::TemporaryTmpfs, RecoveryEvidence::Proven),
            ReceiverAdmission::Denied(ReceiverDenial::PersistNotVerified)
        );
        assert_eq!(
            decide_receiver_admission(&complete, PersistBacking::Unverified, RecoveryEvidence::Proven),
            ReceiverAdmission::Denied(ReceiverDenial::PersistNotVerified)
        );
    }

    #[test]
    fn yunlian_recovery_denied_when_board_or_recovery_evidence_incomplete() {
        let complete = boot(
            BootPlatform::V851SeYunlian,
            Some("musb-hdrc.2.auto"),
            Some("4100000.usb"),
            None,
            None,
        );
        // Incomplete IO.
        let missing_role = boot(BootPlatform::V851SeYunlian, Some("musb-hdrc.2.auto"), None, None, None);
        assert_eq!(
            decide_recovery_admission(&missing_role, PersistBacking::Flash, RecoveryEvidence::Proven),
            RecoveryAdmission::Denied(RecoveryDenial::RecoveryIoIncomplete)
        );
        // Unproven recovery / unavailable evidence.
        assert_eq!(
            decide_recovery_admission(&complete, PersistBacking::Flash, RecoveryEvidence::Unproven),
            RecoveryAdmission::Denied(RecoveryDenial::RecoveryNotProven)
        );
        // Fallback/unverified storage is not handoff-safe.
        assert_eq!(
            decide_recovery_admission(&complete, PersistBacking::TemporaryTmpfs, RecoveryEvidence::Proven),
            RecoveryAdmission::Denied(RecoveryDenial::PersistNotVerified)
        );
        // Even complete tuple + proven recovery + verified flash stays
        // disabled by default for Yunlian (no board enablement yet).
        assert_eq!(
            decide_recovery_admission(&complete, PersistBacking::Flash, RecoveryEvidence::Proven),
            RecoveryAdmission::Denied(RecoveryDenial::BoardNotAdmitted)
        );
    }

    #[test]
    fn yunlian_default_profile_remains_denied_at_every_gate() {
        // Now that main_udc/main_rs_name/main_role_switch are populated from
        // live sysfs capture, admission must advance past *IoIncomplete and
        // still stop at RecoveryNotProven, PersistNotVerified, and
        // BoardNotAdmitted until g_iphone.ko and recovery binding are tested.
        let profile = BootPlatform::boot_params_v851se_yunlian();
        assert_eq!(
            decide_receiver_admission(&profile, PersistBacking::Unverified, RecoveryEvidence::Unproven),
            ReceiverAdmission::Denied(ReceiverDenial::RecoveryNotProven)
        );
        assert_eq!(
            decide_receiver_admission(&profile, PersistBacking::TemporaryTmpfs, RecoveryEvidence::Proven),
            ReceiverAdmission::Denied(ReceiverDenial::PersistNotVerified)
        );
        assert_eq!(
            decide_receiver_admission(&profile, PersistBacking::Flash, RecoveryEvidence::Proven),
            ReceiverAdmission::Denied(ReceiverDenial::BoardNotAdmitted)
        );
        assert_eq!(
            decide_recovery_admission(&profile, PersistBacking::Unverified, RecoveryEvidence::Unproven),
            RecoveryAdmission::Denied(RecoveryDenial::RecoveryNotProven)
        );
        assert_eq!(
            decide_recovery_admission(&profile, PersistBacking::TemporaryTmpfs, RecoveryEvidence::Proven),
            RecoveryAdmission::Denied(RecoveryDenial::PersistNotVerified)
        );
        assert_eq!(
            decide_recovery_admission(&profile, PersistBacking::Flash, RecoveryEvidence::Proven),
            RecoveryAdmission::Denied(RecoveryDenial::BoardNotAdmitted)
        );
    }

    #[test]
    fn reference_board_positive_path_preserved() {
        let reference = BootPlatform::boot_params_v851();
        assert_eq!(
            decide_receiver_admission(&reference, PersistBacking::Unverified, RecoveryEvidence::Unproven),
            ReceiverAdmission::Allowed { udc: "musb-hdrc.2.auto", mfi_bus: "3", mfi_dev_addr: "0x10" }
        );
        assert_eq!(
            decide_recovery_admission(&reference, PersistBacking::Unverified, RecoveryEvidence::Unproven),
            RecoveryAdmission::Allowed { udc: "musb-hdrc.2.auto", role_switch: "4100000.usb" }
        );
        // IMX also preserved.
        let imx = BootPlatform::boot_params_imx();
        assert!(matches!(decide_receiver_admission(&imx, PersistBacking::TemporaryTmpfs, RecoveryEvidence::Unproven), ReceiverAdmission::Allowed { .. }));
        assert!(matches!(decide_recovery_admission(&imx, PersistBacking::TemporaryTmpfs, RecoveryEvidence::Unproven), RecoveryAdmission::Allowed { .. }));
    }
}
