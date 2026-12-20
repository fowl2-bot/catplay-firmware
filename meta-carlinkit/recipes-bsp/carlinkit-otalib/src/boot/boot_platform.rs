use super::boot_params::{BootHardware, BootParams};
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
    pub mfi_bus: Option<u32>,
    pub mfi_dev_addr: Option<u32>,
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
    pub fn boot_params_imx(hardware: Option<&BootHardware>) -> Boot<'_> {
        Boot {
            target: read_boot_target_from_cmdline(),
            main_udc: hardware.map(|h| h.main_udc.as_str()),
            main_rs_name: hardware.and_then(|h| h.main_rs_name.as_deref()),
            main_role_switch: hardware.map(|h| h.main_role_switch.as_str()),
            extra_udc: hardware.and_then(|h| h.extra_udc.as_deref()),
            readahead: Vec::new(),
            mfi_bus: hardware.map(|h| h.mfi_bus),
            mfi_dev_addr: hardware.map(|h| h.mfi_dev_addr),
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

    pub fn boot_params_ultra(hardware: Option<&BootHardware>) -> Boot<'_> {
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
            main_udc: hardware.map(|h| h.main_udc.as_str()),
            main_rs_name: hardware.and_then(|h| h.main_rs_name.as_deref()),
            main_role_switch: hardware.map(|h| h.main_role_switch.as_str()),
            extra_udc: hardware.and_then(|h| h.extra_udc.as_deref()),
            readahead,
            mfi_bus: hardware.map(|h| h.mfi_bus),
            mfi_dev_addr: hardware.map(|h| h.mfi_dev_addr),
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

    pub fn boot_params_v821(hardware: Option<&BootHardware>) -> Boot<'_> {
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
            main_udc: hardware.map(|h| h.main_udc.as_str()),
            main_rs_name: hardware.and_then(|h| h.main_rs_name.as_deref()),
            main_role_switch: hardware.map(|h| h.main_role_switch.as_str()),
            extra_udc: hardware.and_then(|h| h.extra_udc.as_deref()),
            readahead,
            mfi_bus: hardware.map(|h| h.mfi_bus),
            mfi_dev_addr: hardware.map(|h| h.mfi_dev_addr),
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

    pub fn boot_params_v851(hardware: Option<&BootHardware>) -> Boot<'_> {
        Boot {
            target: read_boot_target_from_cmdline(),
            main_udc: hardware.map(|h| h.main_udc.as_str()),
            main_rs_name: hardware.and_then(|h| h.main_rs_name.as_deref()),
            main_role_switch: hardware.map(|h| h.main_role_switch.as_str()),
            extra_udc: hardware.and_then(|h| h.extra_udc.as_deref()),
            readahead: Vec::new(),
            mfi_bus: hardware.map(|h| h.mfi_bus),
            mfi_dev_addr: hardware.map(|h| h.mfi_dev_addr),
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

    /// The V851S3 reference board has a specific UDC and licensed signer.
    /// Neither controller name nor signer bus/address has been established
    /// for Yunlian. Do not start CatPlay/g_iphone or bind recovery USB until
    /// these contracts have been validated and deliberately filled in.
    pub fn boot_params_v851se_yunlian() -> Boot<'static> {
        let mut boot = Self::boot_params_v851(None);
        boot.platform = Self::V851SeYunlian;
        boot.main_udc = None;
        boot.main_rs_name = None;
        boot.main_role_switch = None;
        // The V851 reference profile has no extra UDC today, but clear it too:
        // every endpoint must be explicit here or a future profile change
        // would silently hand Yunlian the reference board's USB-A port.
        boot.extra_udc = None;
        boot.mfi_bus = None;
        boot.mfi_dev_addr = None;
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

    /// Resolve the boot profile for this platform.
    ///
    /// USB/MFi wiring is read exclusively from the DT `boot-params` node via
    /// `BootParams::hardware()`. When that node is absent or any required
    /// property is missing/invalid, `hardware` is `None` and every consumer
    /// (`carplay_io`, `recovery_io`, the gadget, and the web preconditions)
    /// fails closed instead of substituting a reference-board guess. The
    /// experimental Yunlian profile is always fail-closed on USB/MFi.
    pub fn params<'a>(&self, params: &'a BootParams) -> Boot<'a> {
        let hardware = params.hardware().ok();
        match self {
            BootPlatform::Imx => Self::boot_params_imx(hardware),
            BootPlatform::Ingenic => Self::boot_params_ultra(hardware),
            BootPlatform::V821 => Self::boot_params_v821(hardware),
            BootPlatform::V851 => Self::boot_params_v851(hardware),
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

    pub fn carplay_io(&self) -> Option<(&str, u32, u32)> {
        Some((self.main_udc?, self.mfi_bus?, self.mfi_dev_addr?))
    }

    pub fn recovery_io(&self) -> Option<(&str, &str)> {
        Some((self.main_udc?, self.main_role_switch?))
    }
}

fn dt_has_compatible(data: &[u8], compatible: &[u8]) -> bool {
    data.split(|byte| *byte == 0).any(|entry| entry == compatible)
}

/// The wiring the i.MX6ULL board declares in its device tree.
#[cfg(test)]
fn reference_imx_hardware() -> BootHardware {
    BootHardware {
        main_udc: heapless::String::try_from("ci_hdrc.1").unwrap(),
        main_role_switch: heapless::String::try_from("ci_hdrc.1").unwrap(),
        main_rs_name: None,
        extra_udc: Some(heapless::String::try_from("ci_hdrc.0").unwrap()),
        extra_role_switch: Some(heapless::String::try_from("ci_hdrc.0").unwrap()),
        mfi_bus: 1,
        mfi_dev_addr: 0x11,
    }
}

/// The wiring the V851S3 reference board declares in its device tree. Tests
/// use it to prove that the reference profile is unchanged by DT sourcing.
#[cfg(test)]
fn reference_v851_hardware() -> BootHardware {
    BootHardware {
        main_udc: heapless::String::try_from("musb-hdrc.2.auto").unwrap(),
        main_role_switch: heapless::String::try_from("4100000.usb").unwrap(),
        main_rs_name: Some(heapless::String::try_from("4100000.usb").unwrap()),
        extra_udc: None,
        extra_role_switch: None,
        mfi_bus: 3,
        mfi_dev_addr: 0x10,
    }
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
        mfi_bus: u32,
        mfi_dev_addr: u32,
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
        mfi_bus: Option<u32>,
        mfi_dev_addr: Option<u32>,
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
    fn yunlian_profile_clears_every_endpoint_inherited_from_the_reference_board() {
        // boot_params_v851se_yunlian() starts from boot_params_v851(), which is
        // a complete reference profile. Every endpoint field must be cleared
        // explicitly or receiver/recovery admission silently reopens.
        let hardware = reference_v851_hardware();
        let reference = BootPlatform::boot_params_v851(Some(&hardware));
        assert!(reference.carplay_io().is_some());
        assert!(reference.recovery_io().is_some());

        let profile = BootPlatform::boot_params_v851se_yunlian();
        assert_eq!(profile.platform, BootPlatform::V851SeYunlian);
        for (field, present) in [
            ("main_udc", profile.main_udc.is_some()),
            ("main_rs_name", profile.main_rs_name.is_some()),
            ("main_role_switch", profile.main_role_switch.is_some()),
            ("extra_udc", profile.extra_udc.is_some()),
        ] {
            assert!(!present, "{field} must not be inherited from the V851 reference profile");
        }
        for (field, value) in [
            ("mfi_bus", profile.mfi_bus),
            ("mfi_dev_addr", profile.mfi_dev_addr),
        ] {
            assert_eq!(value, None, "{field} must not be inherited from the V851 reference profile");
        }
        assert!(profile.carplay_io().is_none(), "receiver must stay disabled");
        assert!(profile.recovery_io().is_none(), "unverified recovery must not start");
        assert!(!profile.spawn_legacy_debug_telnet());
    }

    #[test]
    fn receiver_requires_complete_udc_and_mfi_triplet() {
        let complete = boot(
            BootPlatform::V851SeYunlian,
            Some("musb-hdrc.2.auto"),
            Some("4100000.usb"),
            Some(0),
            Some(0x10),
        );
        assert_eq!(complete.carplay_io(), Some(("musb-hdrc.2.auto", 0, 0x10)));

        for (udc, bus, addr) in [
            (None, Some(0), Some(0x10)),
            (Some("musb-hdrc.2.auto"), None, Some(0x10)),
            (Some("musb-hdrc.2.auto"), Some(0), None),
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
        let signer_only = boot(BootPlatform::V851SeYunlian, None, None, Some(0), Some(0x10));
        assert_eq!(signer_only.carplay_io(), None);
        assert_eq!(signer_only.recovery_io(), None);
    }
}

#[cfg(test)]
mod v851se_profile_tests {
    use super::*;

    #[test]
    fn yunlian_profile_refuses_unverified_udc_and_mfi() {
        let profile = BootPlatform::boot_params_v851se_yunlian();
        assert_eq!(profile.platform, BootPlatform::V851SeYunlian);
        assert!(profile.carplay_io().is_none());
        assert!(profile.recovery_io().is_none());
        assert_eq!(profile.main_udc, None);
        assert_eq!(profile.mfi_bus, None);
        assert_eq!(profile.mfi_dev_addr, None);
        assert_eq!(profile.main_rs_name, None);
        assert!(!profile.p2p_allow);
        assert!(!profile.spawn_legacy_debug_telnet());
    }

    #[test]
    fn reference_v851s3_keeps_original_verified_defaults_unchanged() {
        let hardware = reference_v851_hardware();
        let reference = BootPlatform::boot_params_v851(Some(&hardware));
        assert_eq!(reference.platform, BootPlatform::V851);
        assert_eq!(reference.carplay_io(), Some(("musb-hdrc.2.auto", 3, 0x10)));
        assert_eq!(reference.recovery_io(), Some(("musb-hdrc.2.auto", "4100000.usb")));
        assert!(reference.spawn_legacy_debug_telnet());
    }

    #[test]
    fn generic_soc_compatible_must_not_match_exact_yunlian_identity() {
        assert!(dt_has_compatible(b"allwinner,sun8i-v853\0", b"allwinner,sun8i-v853"));
        assert!(!dt_has_compatible(b"allwinner,sun8i-v853\0", b"catplay,v851se-yunlian"));
    }

    #[test]
    fn missing_dt_hardware_fails_closed_for_every_platform() {
        // No DT boot-params node: no reference board may fall back to a
        // hard-coded UDC/MFi guess, and recovery must not bind a guessed UDC.
        let empty = BootParams::default();
        for platform in [
            BootPlatform::Imx,
            BootPlatform::Ingenic,
            BootPlatform::V821,
            BootPlatform::V851,
        ] {
            let boot = platform.params(&empty);
            assert!(boot.carplay_io().is_none(), "{platform:?}");
            assert!(boot.recovery_io().is_none(), "{platform:?}");
            assert_eq!(boot.main_udc, None, "{platform:?}");
            assert_eq!(boot.mfi_bus, None, "{platform:?}");
        }
        // Yunlian is fail-closed even when a (hypothetical) node is present.
        let yunlian = BootPlatform::V851SeYunlian.params(&empty);
        assert!(yunlian.carplay_io().is_none());
        assert!(yunlian.recovery_io().is_none());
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
        mfi_bus: Option<u32>,
        mfi_dev_addr: Option<u32>,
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
            Some(3),
            Some(0x10),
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
            Some(0),
            Some(0x10),
        );
        // Incomplete/ambiguous tuple.
        let partial = boot(BootPlatform::V851SeYunlian, Some("musb-hdrc.2.auto"), Some("4100000.usb"), Some(0), None);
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
        // disabled by default for Yunlian (no board constants / enablement).
        assert_eq!(
            decide_recovery_admission(&complete, PersistBacking::Flash, RecoveryEvidence::Proven),
            RecoveryAdmission::Denied(RecoveryDenial::BoardNotAdmitted)
        );
    }

    #[test]
    fn reference_board_positive_path_preserved() {
        let v851_hardware = reference_v851_hardware();
        let reference = BootPlatform::boot_params_v851(Some(&v851_hardware));
        assert_eq!(
            decide_receiver_admission(&reference, PersistBacking::Unverified, RecoveryEvidence::Unproven),
            ReceiverAdmission::Allowed { udc: "musb-hdrc.2.auto", mfi_bus: 3, mfi_dev_addr: 0x10 }
        );
        assert_eq!(
            decide_recovery_admission(&reference, PersistBacking::Unverified, RecoveryEvidence::Unproven),
            RecoveryAdmission::Allowed { udc: "musb-hdrc.2.auto", role_switch: "4100000.usb" }
        );
        // IMX also preserved.
        let imx_hardware = reference_imx_hardware();
        let imx = BootPlatform::boot_params_imx(Some(&imx_hardware));
        assert!(matches!(decide_receiver_admission(&imx, PersistBacking::TemporaryTmpfs, RecoveryEvidence::Unproven), ReceiverAdmission::Allowed { .. }));
        assert!(matches!(decide_recovery_admission(&imx, PersistBacking::TemporaryTmpfs, RecoveryEvidence::Unproven), RecoveryAdmission::Allowed { .. }));
    }
}
