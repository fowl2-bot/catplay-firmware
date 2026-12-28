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
    /// Runtime admission for Yunlian is evaluated by `decide_receiver_admission`
    /// from the probed runtime conditions (board identity, USB/MFi endpoints,
    /// recovery prerequisites and verified `/persist`), while recovery/diagnostic
    /// gadget admission never depends on proof or persist flags. The first
    /// recovery gadget window and all non-CarPlay fallbacks are orchestrated by
    /// `boot_flow::run_boot_flow`.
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

/// Independent runtime evidence that the recovery prerequisites are present
/// on this board/build. A copied UDC tuple or a static constant is not
/// evidence; production probes actual UDC, role-switch and configfs nodes.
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

/// Runtime conditions probed by production and injected in host tests.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RuntimeConditions {
    /// The running DT actually identifies the expected board.
    pub board_identity_verified: bool,
    /// Required receiver endpoints are present (UDC, role switch, MFi I2C node).
    pub receiver_endpoints_present: bool,
    /// Actual recovery gadget prerequisites are present at runtime.
    pub recovery: RecoveryEvidence,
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

/// Pure board-scoped receiver admission. The packaged startup path consults
/// this before loading g_iphone or starting CatPlay. Yunlian admission depends
/// on real probed conditions, not a hard-coded board proof:
/// - complete configured receiver endpoints and runtime endpoint presence,
/// - runtime board identity,
/// - probed recovery prerequisites,
/// - verified persistent flash backing.
///
/// Every denial is handled by boot_flow by bringing the recovery/diagnostic
/// gadget back up, so no denial can leave the device without USB access.
pub fn decide_receiver_admission<'a>(
    boot: &'a Boot<'a>,
    persist_backing: crate::boot::boot_persist::PersistBacking,
    conditions: RuntimeConditions,
) -> ReceiverAdmission<'a> {
    let Some((udc, mfi_bus, mfi_dev_addr)) = boot.carplay_io() else {
        return ReceiverAdmission::Denied(ReceiverDenial::CarplayIoIncomplete);
    };
    match boot.platform {
        BootPlatform::V851SeYunlian => {
            if !conditions.board_identity_verified {
                return ReceiverAdmission::Denied(ReceiverDenial::BoardNotAdmitted);
            }
            if !conditions.receiver_endpoints_present {
                return ReceiverAdmission::Denied(ReceiverDenial::CarplayIoIncomplete);
            }
            if !conditions.recovery.is_proven() {
                return ReceiverAdmission::Denied(ReceiverDenial::RecoveryNotProven);
            }
            if !persist_backing.is_verified_flash() {
                return ReceiverAdmission::Denied(ReceiverDenial::PersistNotVerified);
            }
            ReceiverAdmission::Allowed { udc, mfi_bus, mfi_dev_addr }
        }
        _ => ReceiverAdmission::Allowed { udc, mfi_bus, mfi_dev_addr },
    }
}

/// Pure board-scoped recovery-gadget admission. The packaged startup path
/// consults this before any USB side effect (unbind, role-switch, configfs
/// writes, UDC bind). Recovery/diagnostic access must never depend on persist
/// backing or proof flags that can be unavailable/unknown at runtime; only
/// the recovery endpoints themselves are required. Gadget start failures
/// (for example missing udhcpd) are reported as a visible Failed outcome.
pub fn decide_recovery_admission<'a>(boot: &'a Boot<'a>) -> RecoveryAdmission<'a> {
    let Some((udc, role_switch)) = boot.recovery_io() else {
        return RecoveryAdmission::Denied(RecoveryDenial::RecoveryIoIncomplete);
    };
    RecoveryAdmission::Allowed { udc, role_switch }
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

    fn ready() -> RuntimeConditions {
        RuntimeConditions {
            board_identity_verified: true,
            receiver_endpoints_present: true,
            recovery: RecoveryEvidence::Proven,
        }
    }

    #[test]
    fn yunlian_profile_sets_captured_usb_hardware_and_admits_with_runtime_conditions() {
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
        assert!(decide_recovery_admission(&profile).is_allowed());
        assert!(decide_receiver_admission(
            &profile,
            crate::boot::boot_persist::PersistBacking::Flash,
            ready()
        )
        .is_allowed());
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
            assert_eq!(
                decide_recovery_admission(&incomplete),
                RecoveryAdmission::Denied(RecoveryDenial::RecoveryIoIncomplete)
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
        assert_eq!(
            decide_recovery_admission(&complete),
            RecoveryAdmission::Allowed { udc: "musb-hdrc.2.auto", role_switch: "4100000.usb" }
        );
        assert!(complete.carplay_io().is_none(), "recovery endpoints are not receiver endpoints");
    }

    #[test]
    fn signer_presence_without_usb_controller_does_not_enable_receiver() {
        let signer_only = boot(BootPlatform::V851SeYunlian, None, None, Some("0"), Some("0x10"));
        assert_eq!(signer_only.carplay_io(), None);
        assert_eq!(signer_only.recovery_io(), None);
        assert_eq!(
            decide_receiver_admission(
                &signer_only,
                crate::boot::boot_persist::PersistBacking::Flash,
                ready()
            ),
            ReceiverAdmission::Denied(ReceiverDenial::CarplayIoIncomplete)
        );
    }
}

#[cfg(test)]
mod v851se_profile_tests {
    use super::*;

    #[test]
    fn yunlian_profile_sets_verified_usb_and_mfi() {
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

    fn complete_yunlian() -> Boot<'static> {
        boot(
            BootPlatform::V851SeYunlian,
            Some("musb-hdrc.2.auto"),
            Some("4100000.usb"),
            Some("0"),
            Some("0x10"),
        )
    }

    fn ready() -> RuntimeConditions {
        RuntimeConditions {
            board_identity_verified: true,
            receiver_endpoints_present: true,
            recovery: RecoveryEvidence::Proven,
        }
    }

    #[test]
    fn yunlian_receiver_is_allowed_only_with_real_runtime_conditions() {
        let profile = BootPlatform::boot_params_v851se_yunlian();
        assert_eq!(
            decide_receiver_admission(&profile, PersistBacking::Flash, ready()),
            ReceiverAdmission::Allowed {
                udc: "musb-hdrc.2.auto",
                mfi_bus: "0",
                mfi_dev_addr: "0x10",
            }
        );
    }

    #[test]
    fn every_yunlian_denial_reason_is_distinct_and_reported() {
        let complete = complete_yunlian();

        let partial = boot(
            BootPlatform::V851SeYunlian,
            Some("musb-hdrc.2.auto"),
            Some("4100000.usb"),
            Some("0"),
            None,
        );
        assert_eq!(
            decide_receiver_admission(&partial, PersistBacking::Flash, ready()),
            ReceiverAdmission::Denied(ReceiverDenial::CarplayIoIncomplete)
        );

        let missing_endpoint = RuntimeConditions {
            receiver_endpoints_present: false,
            ..ready()
        };
        assert_eq!(
            decide_receiver_admission(&complete, PersistBacking::Flash, missing_endpoint),
            ReceiverAdmission::Denied(ReceiverDenial::CarplayIoIncomplete)
        );

        let wrong_board = RuntimeConditions {
            board_identity_verified: false,
            ..ready()
        };
        assert_eq!(
            decide_receiver_admission(&complete, PersistBacking::Flash, wrong_board),
            ReceiverAdmission::Denied(ReceiverDenial::BoardNotAdmitted)
        );

        let unproven_recovery = RuntimeConditions {
            recovery: RecoveryEvidence::Unproven,
            ..ready()
        };
        assert_eq!(
            decide_receiver_admission(&complete, PersistBacking::Flash, unproven_recovery),
            ReceiverAdmission::Denied(ReceiverDenial::RecoveryNotProven)
        );

        for backing in [PersistBacking::Unverified, PersistBacking::TemporaryTmpfs] {
            assert_eq!(
                decide_receiver_admission(&complete, backing, ready()),
                ReceiverAdmission::Denied(ReceiverDenial::PersistNotVerified),
                "backing={backing:?}"
            );
        }
    }

    #[test]
    fn recovery_admission_ignores_persist_and_proof_and_only_requires_endpoints() {
        let complete = boot(
            BootPlatform::V851SeYunlian,
            Some("musb-hdrc.2.auto"),
            Some("4100000.usb"),
            None,
            None,
        );
        assert_eq!(
            decide_recovery_admission(&complete),
            RecoveryAdmission::Allowed { udc: "musb-hdrc.2.auto", role_switch: "4100000.usb" }
        );

        let missing_role = boot(BootPlatform::V851SeYunlian, Some("musb-hdrc.2.auto"), None, None, None);
        assert_eq!(
            decide_recovery_admission(&missing_role),
            RecoveryAdmission::Denied(RecoveryDenial::RecoveryIoIncomplete)
        );
    }

    #[test]
    fn reference_board_positive_path_preserved() {
        let reference = BootPlatform::boot_params_v851();
        let unproven = RuntimeConditions {
            board_identity_verified: true,
            receiver_endpoints_present: false,
            recovery: RecoveryEvidence::Unproven,
        };
        assert_eq!(
            decide_receiver_admission(&reference, PersistBacking::Unverified, unproven),
            ReceiverAdmission::Allowed { udc: "musb-hdrc.2.auto", mfi_bus: "3", mfi_dev_addr: "0x10" }
        );
        assert_eq!(
            decide_recovery_admission(&reference),
            RecoveryAdmission::Allowed { udc: "musb-hdrc.2.auto", role_switch: "4100000.usb" }
        );
        // IMX also preserved.
        let imx = BootPlatform::boot_params_imx();
        assert!(matches!(
            decide_receiver_admission(&imx, PersistBacking::TemporaryTmpfs, unproven),
            ReceiverAdmission::Allowed { .. }
        ));
        assert!(matches!(
            decide_recovery_admission(&imx),
            RecoveryAdmission::Allowed { .. }
        ));
    }
}
