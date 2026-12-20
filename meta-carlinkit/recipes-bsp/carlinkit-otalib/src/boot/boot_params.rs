use crate::nostd::SmallFd;

pub struct BootParams {
    /// Additional g_iphone and CatPlay startup delay, in seconds.
    pub boot_delay: u32,
    /// Enter USB BootROM by softbricking boot0 before a normal reboot.
    pub fel_reboot_via_softbrick: bool,
    /// MMC host module to probe asynchronously.
    pub mmc_async_probe: Option<heapless::String<128>>,
    /// Board USB/MFi wiring read exclusively from the DT boot-params node.
    /// `None` means the board did not declare (or declared invalid) wiring;
    /// callers must fail closed rather than substitute a reference guess.
    hardware: Option<BootHardware>,
    /// Why `boot_delay` is unavailable, when the DT said something about it.
    boot_delay_issue: Option<&'static str>,
    /// Why `mmc_async_probe` is unavailable, when the DT said something about it.
    mmc_issue: Option<&'static str>,
    /// Deterministic fail-closed diagnostic for missing/invalid USB/MFi DT.
    hardware_issue: Option<&'static str>,
}

impl Default for BootParams {
    fn default() -> Self {
        Self {
            boot_delay: 0,
            fel_reboot_via_softbrick: false,
            mmc_async_probe: None,
            hardware: None,
            boot_delay_issue: Some("missing DT boot-params node"),
            mmc_issue: Some("missing DT boot-params node"),
            hardware_issue: Some("missing DT boot-params node"),
        }
    }
}

/// Board wiring read exclusively from the DT boot-params node.
///
/// Every field is validated at read time. A missing or malformed required
/// property makes the whole `hardware` value `None` so consumers fail closed
/// instead of falling back to a hard-coded, possibly wrong, reference board.
#[derive(Debug)]
pub struct BootHardware {
    pub main_udc: heapless::String<128>,
    pub main_role_switch: heapless::String<128>,
    /// Optional g_iphone `rs_name` override. `None` preserves the legacy
    /// mapping that omits `rs_name` entirely (e.g. the i.MX and V821 boards).
    pub main_rs_name: Option<heapless::String<128>>,
    pub extra_udc: Option<heapless::String<128>>,
    pub extra_role_switch: Option<heapless::String<128>>,
    pub mfi_bus: u32,
    pub mfi_dev_addr: u32,
}

#[cfg(test)]
mod tests {
    use super::BootParams;

    #[test]
    fn reads_mmc_async_probe_module_name() {
        let root =
            std::env::temp_dir().join(std::format!("catplay-mmc-probe-{}", std::process::id()));
        let node = root.join("boot-params");
        std::fs::create_dir_all(&node).unwrap();
        std::fs::write(node.join("compatible"), b"catplay,boot-params\0").unwrap();
        let path = root.to_str().unwrap();
        assert!(
            BootParams::load_from_root(path)
                .unwrap()
                .mmc_async_probe
                .is_none()
        );
        std::fs::write(node.join("mmc-async-probe"), b" ak3918-mmc\0").unwrap();
        assert_eq!(
            BootParams::load_from_root(path)
                .unwrap()
                .mmc_async_probe
                .as_deref(),
            Some("ak3918-mmc")
        );
        for invalid in [
            std::vec![],
            b"\0".to_vec(),
            b"a\0b\0".to_vec(),
            std::vec![b'x'; 130],
            std::vec![255, 0],
        ] {
            std::fs::write(node.join("mmc-async-probe"), invalid).unwrap();
            assert!(
                BootParams::load_from_root(path)
                    .unwrap()
                    .mmc_async_probe
                    .is_none()
            );
        }
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn mmc_async_probe_distinguishes_missing_from_invalid() {
        assert_eq!(
            BootParams::default().mmc_issue(),
            Some("missing DT boot-params node")
        );
        let root = std::env::temp_dir().join(std::format!(
            "catplay-mmc-diagnostic-{}",
            std::process::id()
        ));
        let node = root.join("boot-params");
        std::fs::create_dir_all(&node).unwrap();
        std::fs::write(node.join("compatible"), b"catplay,boot-params\0").unwrap();
        let path = root.to_str().unwrap();

        assert_eq!(
            BootParams::load_from_root(path).unwrap().mmc_issue(),
            Some("missing DT boot-params/mmc-async-probe")
        );
        for invalid in [
            std::vec![],
            b"\0".to_vec(),
            b"a\0b\0".to_vec(),
            std::vec![b'x'; 130],
            std::vec![255, 0],
            b"bad name\0".to_vec(),
        ] {
            std::fs::write(node.join("mmc-async-probe"), &invalid).unwrap();
            let params = BootParams::load_from_root(path).unwrap();
            assert!(params.mmc_async_probe.is_none());
            assert_eq!(
                params.mmc_issue(),
                Some("invalid DT boot-params/mmc-async-probe"),
                "{invalid:?}"
            );
        }
        std::fs::write(node.join("mmc-async-probe"), b"sunxi-mmc\0").unwrap();
        let params = BootParams::load_from_root(path).unwrap();
        assert_eq!(params.mmc_async_probe.as_deref(), Some("sunxi-mmc"));
        assert_eq!(params.mmc_issue(), None);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn softbrick_reboot_tag_uses_property_presence() {
        let root = std::env::temp_dir().join(std::format!(
            "catplay-boot-softbrick-{}",
            std::process::id()
        ));
        let node = root.join("boot-params");
        std::fs::create_dir_all(&node).unwrap();
        std::fs::write(node.join("compatible"), b"catplay,boot-params\0").unwrap();
        let path = root.to_str().unwrap();
        assert!(
            !BootParams::load_from_root(path)
                .unwrap()
                .fel_reboot_via_softbrick
        );
        for value in [&b""[..], &b"\0"[..], &b"enabled"[..]] {
            std::fs::write(node.join("fel-reboot-via-softbrick"), value).unwrap();
            assert!(
                BootParams::load_from_root(path)
                    .unwrap()
                    .fel_reboot_via_softbrick
            );
        }
        std::fs::remove_file(node.join("fel-reboot-via-softbrick")).unwrap();
        assert!(
            !BootParams::load_from_root(path)
                .unwrap()
                .fel_reboot_via_softbrick
        );
        assert!(!BootParams::default().fel_reboot_via_softbrick);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn reads_dt_delay_and_defaults_missing_or_malformed_values() {
        let root =
            std::env::temp_dir().join(std::format!("catplay-boot-params-{}", std::process::id()));
        let node = root.join("boot-params");
        std::fs::create_dir_all(&node).unwrap();
        let root_path = root.to_str().unwrap();
        assert!(BootParams::load_from_root(root_path).is_none());

        assert_eq!(
            BootParams::default().boot_delay_issue(),
            Some("missing DT boot-params node")
        );
        std::fs::write(node.join("compatible"), b"catplay,boot-params\0").unwrap();
        let params = BootParams::load_from_root(root_path).unwrap();
        assert_eq!(params.boot_delay, 0);
        assert_eq!(
            params.boot_delay_issue(),
            Some("missing DT boot-params/boot-delay")
        );
        for delay in [0u32, 4, 256, u32::MAX] {
            std::fs::write(node.join("boot-delay"), delay.to_be_bytes()).unwrap();
            let params = BootParams::load_from_root(root_path).unwrap();
            assert_eq!(params.boot_delay, delay);
            assert_eq!(params.boot_delay_issue(), None);
        }
        for invalid in [&[0u8, 0, 4][..], &[0, 0, 0, 4, 0][..]] {
            std::fs::write(node.join("boot-delay"), invalid).unwrap();
            let params = BootParams::load_from_root(root_path).unwrap();
            assert_eq!(params.boot_delay, 0);
            assert_eq!(
                params.boot_delay_issue(),
                Some("invalid DT boot-params/boot-delay"),
                "{invalid:?}"
            );
        }
        std::fs::write(node.join("compatible"), b"catplay,other\0").unwrap();
        assert!(BootParams::load_from_root(root_path).is_none());
        std::fs::remove_dir_all(root).unwrap();
    }
}

impl BootParams {
    // A DT string is at most N UTF-8 bytes, optionally followed by one NUL.
    // Read to EOF so embedded NULs, string lists and oversized properties fail.
    fn read_string<const N: usize>(root: &str, name: &str) -> Option<heapless::String<N>> {
        let path = heapless::format!(256; "{root}/boot-params/{name}").ok()?;
        let fd = SmallFd::open_readonly(&path).ok()?;
        let mut bytes = heapless::Vec::<u8, N>::new();
        let mut terminated = false;
        let mut chunk = [0; 64];
        loop {
            let len = fd.read(&mut chunk).ok()?;
            if len == 0 {
                break;
            }
            for &byte in &chunk[..len] {
                if terminated {
                    return None;
                }
                if byte == 0 {
                    terminated = true;
                } else {
                    bytes.push(byte).ok()?;
                }
            }
        }
        let value = core::str::from_utf8(&bytes).ok()?.trim();
        if value.is_empty() {
            return None;
        }
        heapless::String::try_from(value).ok()
    }

    fn read_int(root: &str, name: &str) -> Option<u32> {
        let path = heapless::format!(256; "{root}/boot-params/{name}").ok()?;
        let fd = SmallFd::open_readonly(&path).ok()?;
        // One extra byte rejects both truncated cells and extra data.
        let mut bytes = [0; 5];
        let mut len = 0;
        while len < bytes.len() {
            let n = fd.read(&mut bytes[len..]).ok()?;
            if n == 0 {
                break;
            }
            len += n;
        }
        Some(u32::from_be_bytes(bytes[..len].try_into().ok()?))
    }

    pub fn load() -> Self {
        for root in ["/proc/device-tree", "/sys/firmware/devicetree/base"] {
            if let Some(params) = Self::load_from_root(root) {
                return params;
            }
        }
        Self::default()
    }

    /// Why the startup delay is unusable, when the DT said something about it.
    /// `None` means the delay was read successfully.
    pub fn boot_delay_issue(&self) -> Option<&'static str> {
        self.boot_delay_issue
    }

    /// Why the MMC async-probe hint is unusable, when the DT said something
    /// about it. `None` means the hint was read successfully.
    pub fn mmc_issue(&self) -> Option<&'static str> {
        self.mmc_issue
    }

    /// Board USB/MFi wiring, or a fail-closed error when the DT boot-params
    /// node is absent or any required property is missing/invalid.
    pub fn hardware(&self) -> Result<&BootHardware, &'static str> {
        self.hardware.as_ref().ok_or_else(|| {
            self.hardware_issue
                .unwrap_or("missing or invalid DT USB/MFi boot parameters")
        })
    }

    /// Deterministic diagnostic for missing/invalid USB/MFi DT wiring.
    /// `None` when the DT wiring is present and valid.
    pub fn hardware_issue(&self) -> Option<&'static str> {
        self.hardware_issue
    }

    fn load_from_root(root: &str) -> Option<Self> {
        let path = heapless::format!(256; "{root}/boot-params/compatible").ok()?;
        let fd = SmallFd::open_readonly(&path).ok()?;
        let mut compatible = [0; 512];
        let len = fd.read(&mut compatible).ok()?;
        if !compatible[..len]
            .split(|byte| *byte == 0)
            .any(|value| value == b"catplay,boot-params")
        {
            return None;
        }

        let delay_path = heapless::format!(256; "{root}/boot-params/boot-delay").ok()?;
        let delay_present = SmallFd::open_readonly(&delay_path).is_ok();
        let boot_delay = Self::read_int(root, "boot-delay");
        let boot_delay_issue = match (delay_present, boot_delay) {
            (false, _) => Some("missing DT boot-params/boot-delay"),
            (true, None) => Some("invalid DT boot-params/boot-delay"),
            (true, Some(_)) => None,
        };
        let boot_delay = boot_delay.unwrap_or(0);
        let path = heapless::format!(256; "{root}/boot-params/fel-reboot-via-softbrick").ok()?;
        let fel_reboot_via_softbrick = SmallFd::open_readonly(&path).is_ok();
        let mmc_path = heapless::format!(256; "{root}/boot-params/mmc-async-probe").ok()?;
        let mmc_present = SmallFd::open_readonly(&mmc_path).is_ok();
        let mmc_async_probe = Self::read_string::<128>(root, "mmc-async-probe").filter(|value| {
            value
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
        });
        let mmc_issue = match (mmc_present, &mmc_async_probe) {
            (false, _) => Some("missing DT boot-params/mmc-async-probe"),
            (true, None) => Some("invalid DT boot-params/mmc-async-probe"),
            (true, Some(_)) => None,
        };

        // USB/MFi wiring is all-or-nothing: any missing or malformed required
        // property collapses the whole value to `None` so callers fail closed.
        let hardware = (|| -> Result<BootHardware, &'static str> {
            let name = |property: &str, err: &'static str| {
                Self::read_string::<128>(root, property)
                    .filter(|value| {
                        value
                            .bytes()
                            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
                    })
                    .ok_or(err)
            };
            // Optional properties must be either absent or a single valid
            // string; an existing-but-invalid value fails the whole node.
            let optional = |property: &str, err: &'static str| -> Result<
                Option<heapless::String<128>>,
                &'static str,
            > {
                let path =
                    heapless::format!(256; "{root}/boot-params/{property}").map_err(|_| err)?;
                if SmallFd::open_readonly(&path).is_ok() {
                    Ok(Some(name(property, err)?))
                } else {
                    Ok(None)
                }
            };
            Ok(BootHardware {
                main_udc: name(
                    "main-udc",
                    "missing or invalid DT boot-params/main-udc",
                )?,
                main_role_switch: name(
                    "main-role-switch",
                    "missing or invalid DT boot-params/main-role-switch",
                )?,
                main_rs_name: optional(
                    "main-rs-name",
                    "invalid DT boot-params/main-rs-name",
                )?,
                extra_udc: optional("extra-udc", "invalid DT boot-params/extra-udc")?,
                extra_role_switch: optional(
                    "extra-role-switch",
                    "invalid DT boot-params/extra-role-switch",
                )?,
                // The signer bus offset is carried as a single byte.
                mfi_bus: Self::read_int(root, "mfi-bus")
                    .filter(|bus| *bus <= u32::from(u8::MAX))
                    .ok_or("missing or invalid DT boot-params/mfi-bus")?,
                // A 7-bit I2C address is the only valid signer address range;
                // 0 is the I2C general-call address, never a signer.
                mfi_dev_addr: Self::read_int(root, "mfi-addr")
                    .filter(|addr| (1..=0x7f).contains(addr))
                    .ok_or("missing or invalid DT boot-params/mfi-addr")?,
            })
        })();
        let (hardware, hardware_issue) = match hardware {
            Ok(hw) => (Some(hw), None),
            Err(issue) => (None, Some(issue)),
        };

        Some(Self {
            boot_delay,
            fel_reboot_via_softbrick,
            mmc_async_probe,
            hardware,
            boot_delay_issue,
            mmc_issue,
            hardware_issue,
        })
    }
}

#[cfg(test)]
mod reader_tests {
    use super::BootParams;
    #[test]
    fn bounded_strings_and_dt_cells() {
        let root =
            std::env::temp_dir().join(std::format!("catplay-dt-readers-{}", std::process::id()));
        let node = root.join("boot-params");
        std::fs::create_dir_all(&node).unwrap();
        let path = root.to_str().unwrap();
        assert!(BootParams::read_string::<4>(path, "value").is_none());
        for valid in [&b"abcd\0"[..], b"abcd", b" ab\0"] {
            std::fs::write(node.join("value"), valid).unwrap();
            assert_eq!(
                BootParams::read_string::<4>(path, "value").as_deref(),
                Some(
                    core::str::from_utf8(valid.strip_suffix(&[0]).unwrap_or(valid))
                        .unwrap()
                        .trim()
                )
            );
        }
        for invalid in [&b"abcde\0"[..], b"a\0b\0", b"a\0\0", b"\xff\0", b"", b"\0"] {
            std::fs::write(node.join("value"), invalid).unwrap();
            assert!(
                BootParams::read_string::<4>(path, "value").is_none(),
                "{invalid:?}"
            );
        }
        for valid in [0u32, 0x01020304, u32::MAX] {
            std::fs::write(node.join("value"), valid.to_be_bytes()).unwrap();
            assert_eq!(BootParams::read_int(path, "value"), Some(valid));
        }
        for invalid in [&b""[..], &[0, 0, 1], &[0, 0, 0, 1, 0], &[0; 8]] {
            std::fs::write(node.join("value"), invalid).unwrap();
            assert!(BootParams::read_int(path, "value").is_none());
        }
        std::fs::remove_dir_all(root).unwrap();
    }
}

#[cfg(test)]
mod hardware_tests {
    use super::BootParams;

    fn write_str(node: &std::path::Path, key: &str, value: &str) {
        std::fs::write(node.join(key), std::format!("{value}\0")).unwrap();
    }

    fn write_cell(node: &std::path::Path, key: &str, value: u32) {
        std::fs::write(node.join(key), value.to_be_bytes()).unwrap();
    }

    #[test]
    fn dt_is_the_only_usb_mfi_hardware_source() {
        let root = std::env::temp_dir().join(std::format!(
            "catplay-dt-hardware-{}-{}",
            std::process::id(),
            "only_source"
        ));
        let node = root.join("boot-params");
        std::fs::create_dir_all(&node).unwrap();
        write_str(&node, "compatible", "catplay,boot-params");
        let path = root.to_str().unwrap();

        // A boot-params node without wiring is not a hardware source.
        assert!(
            BootParams::load_from_root(path)
                .unwrap()
                .hardware()
                .is_err()
        );

        write_str(&node, "main-udc", "custom.udc");
        write_str(&node, "main-role-switch", "custom.role");
        write_cell(&node, "mfi-bus", 7);
        write_cell(&node, "mfi-addr", 0x12);
        let params = BootParams::load_from_root(path).unwrap();
        let hw = params.hardware().unwrap();
        assert_eq!(hw.main_udc, "custom.udc");
        assert_eq!(hw.main_role_switch, "custom.role");
        assert_eq!(hw.main_rs_name.as_deref(), None);
        assert_eq!(hw.mfi_bus, 7);
        assert_eq!(hw.mfi_dev_addr, 0x12);
        assert_eq!(hw.extra_udc.as_deref(), None);
        assert_eq!(hw.extra_role_switch.as_deref(), None);

        // The parsed values reach the boot profile consumers.
        let boot = crate::boot::boot_platform::BootPlatform::V851.params(&params);
        assert_eq!(boot.main_udc, Some("custom.udc"));
        assert_eq!(boot.main_role_switch, Some("custom.role"));
        assert_eq!(boot.mfi_bus, Some(7));
        assert_eq!(boot.mfi_dev_addr, Some(0x12));
        assert_eq!(boot.carplay_io(), Some(("custom.udc", 7, 0x12)));

        // Optional properties appear only when present and valid.
        write_str(&node, "extra-udc", "extra.udc");
        write_str(&node, "extra-role-switch", "extra.role");
        write_str(&node, "main-rs-name", "4100000.usb");
        let params = BootParams::load_from_root(path).unwrap();
        let hw = params.hardware().unwrap();
        assert_eq!(hw.extra_udc.as_deref(), Some("extra.udc"));
        assert_eq!(hw.extra_role_switch.as_deref(), Some("extra.role"));
        assert_eq!(hw.main_rs_name.as_deref(), Some("4100000.usb"));

        // Existing-but-invalid optional strings fail the whole node closed.
        for property in ["extra-udc", "extra-role-switch", "main-rs-name"] {
            let file = node.join(property);
            let original = std::fs::read(&file).unwrap();
            for invalid in [&b"\0"[..], b"a\0b\0", b"bad name\0", b"\xff\0"] {
                std::fs::write(&file, invalid).unwrap();
                assert!(
                    BootParams::load_from_root(path)
                        .unwrap()
                        .hardware()
                        .is_err(),
                    "{property} {invalid:?}"
                );
            }
            std::fs::write(file, original).unwrap();
        }

        // Upper bound of the 7-bit signer address is accepted; zero is the
        // I2C general-call address and must be rejected.
        write_cell(&node, "mfi-addr", 0x7f);
        assert_eq!(
            BootParams::load_from_root(path)
                .unwrap()
                .hardware()
                .unwrap()
                .mfi_dev_addr,
            0x7f
        );
        for value in [
            0u32.to_be_bytes().to_vec(),
            128u32.to_be_bytes().to_vec(),
            std::vec![0, 0, 0],
        ] {
            std::fs::write(node.join("mfi-addr"), value).unwrap();
            assert!(
                BootParams::load_from_root(path)
                    .unwrap()
                    .hardware()
                    .is_err()
            );
        }
        write_cell(&node, "mfi-addr", 0x12);

        // The signer bus offset is carried as a single byte.
        write_cell(&node, "mfi-bus", u32::from(u8::MAX));
        assert_eq!(
            BootParams::load_from_root(path)
                .unwrap()
                .hardware()
                .unwrap()
                .mfi_bus,
            u32::from(u8::MAX)
        );
        write_cell(&node, "mfi-bus", u32::from(u8::MAX) + 1);
        assert!(
            BootParams::load_from_root(path)
                .unwrap()
                .hardware()
                .is_err()
        );
        write_cell(&node, "mfi-bus", 7);

        // Every required property is mandatory.
        for key in ["main-udc", "main-role-switch", "mfi-bus", "mfi-addr"] {
            let file = node.join(key);
            let original = std::fs::read(&file).unwrap();
            std::fs::remove_file(&file).unwrap();
            assert!(
                BootParams::load_from_root(path)
                    .unwrap()
                    .hardware()
                    .is_err(),
                "missing {key}"
            );
            std::fs::write(file, original).unwrap();
        }

        // A malformed required string fails closed.
        write_str(&node, "main-udc", "bad name");
        assert!(
            BootParams::load_from_root(path)
                .unwrap()
                .hardware()
                .is_err()
        );

        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn dt_hardware_reaches_every_platform_and_yunlian_stays_fail_closed() {
        use crate::boot::boot_platform::BootPlatform;

        let root = std::env::temp_dir().join(std::format!(
            "catplay-dt-hardware-profiles-{}",
            std::process::id()
        ));
        let node = root.join("boot-params");
        std::fs::create_dir_all(&node).unwrap();
        write_str(&node, "compatible", "catplay,boot-params");
        write_str(&node, "main-udc", "dt-main.udc");
        write_str(&node, "main-role-switch", "dt.role");
        write_str(&node, "main-rs-name", "dt.rs");
        write_str(&node, "extra-udc", "dt-extra.udc");
        write_str(&node, "extra-role-switch", "dt.extra.role");
        write_cell(&node, "mfi-bus", 9);
        write_cell(&node, "mfi-addr", 0x2a);
        let path = root.to_str().unwrap();
        let params = BootParams::load_from_root(path).unwrap();
        assert_eq!(
            params.hardware().unwrap().extra_role_switch.as_deref(),
            Some("dt.extra.role")
        );

        for platform in [
            BootPlatform::Imx,
            BootPlatform::Ingenic,
            BootPlatform::V821,
            BootPlatform::V851,
        ] {
            let boot = platform.params(&params);
            assert_eq!(boot.platform, platform);
            assert_eq!(boot.main_udc, Some("dt-main.udc"), "{platform:?}");
            assert_eq!(boot.main_role_switch, Some("dt.role"), "{platform:?}");
            assert_eq!(boot.main_rs_name, Some("dt.rs"), "{platform:?}");
            assert_eq!(boot.extra_udc, Some("dt-extra.udc"), "{platform:?}");
            assert_eq!(boot.carplay_io(), Some(("dt-main.udc", 9, 0x2a)));
            assert_eq!(boot.recovery_io(), Some(("dt-main.udc", "dt.role")));
        }

        // A complete DT tuple must never open USB/MFi on Yunlian.
        let yunlian = BootPlatform::V851SeYunlian.params(&params);
        assert_eq!(yunlian.platform, BootPlatform::V851SeYunlian);
        assert_eq!(yunlian.main_udc, None);
        assert_eq!(yunlian.main_role_switch, None);
        assert_eq!(yunlian.main_rs_name, None);
        assert_eq!(yunlian.extra_udc, None);
        assert_eq!(yunlian.mfi_bus, None);
        assert_eq!(yunlian.mfi_dev_addr, None);
        assert!(yunlian.carplay_io().is_none());
        assert!(yunlian.recovery_io().is_none());

        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn default_params_keep_every_diagnostic_and_have_no_hardware() {
        let params = BootParams::default();
        assert!(params.hardware().is_err());
        assert_eq!(
            params.hardware_issue(),
            Some("missing DT boot-params node")
        );
        assert_eq!(
            params.boot_delay_issue(),
            Some("missing DT boot-params node")
        );
        assert_eq!(params.mmc_issue(), Some("missing DT boot-params node"));
    }

    #[test]
    fn hardware_reports_specific_missing_and_invalid_diagnostics() {
        let root = std::env::temp_dir().join(std::format!(
            "catplay-dt-hardware-diag-{}",
            std::process::id()
        ));
        let node = root.join("boot-params");
        std::fs::create_dir_all(&node).unwrap();
        write_str(&node, "compatible", "catplay,boot-params");
        let path = root.to_str().unwrap();

        let params = BootParams::load_from_root(path).unwrap();
        assert_eq!(
            params.hardware().unwrap_err(),
            "missing or invalid DT boot-params/main-udc"
        );
        assert_eq!(
            params.hardware_issue(),
            Some("missing or invalid DT boot-params/main-udc")
        );

        write_str(&node, "main-udc", "custom.udc");
        assert_eq!(
            BootParams::load_from_root(path)
                .unwrap()
                .hardware()
                .unwrap_err(),
            "missing or invalid DT boot-params/main-role-switch"
        );
        write_str(&node, "main-role-switch", "custom.role");
        assert_eq!(
            BootParams::load_from_root(path)
                .unwrap()
                .hardware()
                .unwrap_err(),
            "missing or invalid DT boot-params/mfi-bus"
        );
        write_cell(&node, "mfi-bus", 7);
        assert_eq!(
            BootParams::load_from_root(path)
                .unwrap()
                .hardware()
                .unwrap_err(),
            "missing or invalid DT boot-params/mfi-addr"
        );
        write_cell(&node, "mfi-addr", 0x12);
        let params = BootParams::load_from_root(path).unwrap();
        assert!(params.hardware().is_ok());
        assert_eq!(params.hardware_issue(), None);

        write_str(&node, "extra-udc", "bad name");
        assert_eq!(
            BootParams::load_from_root(path)
                .unwrap()
                .hardware()
                .unwrap_err(),
            "invalid DT boot-params/extra-udc"
        );
        std::fs::remove_file(node.join("extra-udc")).unwrap();

        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn delay_and_mmc_diagnostics_are_preserved_alongside_hardware() {
        let root = std::env::temp_dir().join(std::format!(
            "catplay-dt-diagnostics-{}",
            std::process::id()
        ));
        let node = root.join("boot-params");
        std::fs::create_dir_all(&node).unwrap();
        write_str(&node, "compatible", "catplay,boot-params");
        write_str(&node, "main-udc", "custom.udc");
        write_str(&node, "main-role-switch", "custom.role");
        write_cell(&node, "mfi-bus", 7);
        write_cell(&node, "mfi-addr", 0x12);
        let path = root.to_str().unwrap();

        let params = BootParams::load_from_root(path).unwrap();
        assert!(params.hardware().is_ok());
        assert_eq!(
            params.boot_delay_issue(),
            Some("missing DT boot-params/boot-delay")
        );
        assert_eq!(
            params.mmc_issue(),
            Some("missing DT boot-params/mmc-async-probe")
        );

        write_cell(&node, "boot-delay", 4);
        write_str(&node, "mmc-async-probe", "sunxi-mmc");
        let params = BootParams::load_from_root(path).unwrap();
        assert_eq!(params.boot_delay, 4);
        assert_eq!(params.mmc_async_probe.as_deref(), Some("sunxi-mmc"));
        assert!(params.hardware().is_ok());
        assert_eq!(params.boot_delay_issue(), None);
        assert_eq!(params.mmc_issue(), None);
        assert_eq!(params.hardware_issue(), None);

        std::fs::write(node.join("boot-delay"), [0, 0, 4]).unwrap();
        write_str(&node, "mmc-async-probe", "bad name");
        let params = BootParams::load_from_root(path).unwrap();
        assert_eq!(
            params.boot_delay_issue(),
            Some("invalid DT boot-params/boot-delay")
        );
        assert_eq!(
            params.mmc_issue(),
            Some("invalid DT boot-params/mmc-async-probe")
        );
        assert!(params.hardware().is_ok());

        std::fs::remove_dir_all(root).unwrap();
    }
}

#[cfg(test)]
mod reference_board_dt_precondition_tests {
    use std::path::PathBuf;

    /// Optional override so packaged source trees can still run the checks.
    const REPO_ROOT_ENV: &str = "CATPLAY_REPO_ROOT";

    /// In-tree board DTs that can carry a `boot-params` node.
    const BOARD_DTS: &[&str] = &[
        "meta-carlinkit-mini/recipes-bsp/carlinkit-mini-defconfig/files/arch/mips/boot/dts/ingenic/carlinkit-mini-ultra-nor.dts",
        "meta-carlinkit/recipes-bsp/carlinkit-dtb/files/imx6ul-c2a.dtsi",
        "meta-sunxi/recipes-kernel/v851s3-dtb/files/v553-aic8800d80.dts",
        "meta-sunxi/recipes-kernel/v851s3-dtb/files/v851s3-aic8800d80.dts",
        "meta-sunxi/recipes-kernel/woo-dtb/files/woo.dts",
        "meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts",
    ];

    /// Properties defined by the boot-params contract in
    /// `docs/BOOT-PARAMS-DT-CONTRACT.md`. A new property needs a reader, a
    /// doc entry and this list.
    const KNOWN_PROPERTIES: &[&str] = &[
        "compatible",
        "boot-delay",
        "fel-reboot-via-softbrick",
        "mmc-async-probe",
        "main-udc",
        "main-role-switch",
        "main-rs-name",
        "extra-udc",
        "extra-role-switch",
        "mfi-bus",
        "mfi-addr",
    ];

    /// Walk up from the crate to the repository root instead of assuming a
    /// fixed checkout depth; `None` in a packaged tree without DTS sources.
    fn repo_root() -> Option<PathBuf> {
        if let Some(root) = std::env::var_os(REPO_ROOT_ENV) {
            let root = PathBuf::from(root);
            return (root.join("meta-sunxi").is_dir() && root.join("meta-carlinkit").is_dir())
                .then_some(root);
        }
        let mut dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        loop {
            if dir.join("meta-sunxi").is_dir() && dir.join("meta-carlinkit").is_dir() {
                return Some(dir);
            }
            if !dir.pop() {
                return None;
            }
        }
    }

    fn read(repo_relative: &str) -> Option<String> {
        let path = repo_root()?.join(repo_relative);
        Some(
            std::fs::read_to_string(&path)
                .unwrap_or_else(|err| panic!("read {}: {err}", path.display())),
        )
    }

    /// Drop `//` line and `/* */` block comments, leaving string literals
    /// untouched, so commented-out assignments cannot satisfy a precondition.
    fn strip_dt_comments(dt: &str) -> String {
        let bytes = dt.as_bytes();
        let mut out = Vec::with_capacity(bytes.len());
        let mut i = 0;
        let mut in_string = false;
        while i < bytes.len() {
            let byte = bytes[i];
            if in_string {
                out.push(byte);
                if byte == b'\\' && i + 1 < bytes.len() {
                    i += 1;
                    out.push(bytes[i]);
                } else if byte == b'"' {
                    in_string = false;
                }
                i += 1;
            } else if byte == b'"' {
                in_string = true;
                out.push(byte);
                i += 1;
            } else if byte == b'/' && bytes.get(i + 1) == Some(&b'/') {
                while i < bytes.len() && bytes[i] != b'\n' {
                    i += 1;
                }
            } else if byte == b'/' && bytes.get(i + 1) == Some(&b'*') {
                i += 2;
                while i + 1 < bytes.len() && !(bytes[i] == b'*' && bytes[i + 1] == b'/') {
                    i += 1;
                }
                i = (i + 2).min(bytes.len());
            } else {
                out.push(byte);
                i += 1;
            }
        }
        String::from_utf8(out).expect("DT source is UTF-8")
    }

    /// Exact `boot-params { ... }` node body, so a property on a sibling node
    /// cannot satisfy a precondition.
    fn boot_params_block(dt: &str) -> Option<&str> {
        const NAME: &str = "boot-params";
        let mut from = 0;
        while let Some(rel) = dt[from..].find(NAME) {
            let idx = from + rel;
            let after = dt[idx + NAME.len()..].trim_start();
            if let Some(rest) = after.strip_prefix('{') {
                return node_body(dt, dt.len() - rest.len() - 1);
            }
            from = idx + NAME.len();
        }
        None
    }

    fn node_body(dt: &str, open: usize) -> Option<&str> {
        let mut depth = 0usize;
        let mut in_string = false;
        let mut escaped = false;
        for (offset, ch) in dt[open..].char_indices() {
            if in_string {
                if escaped {
                    escaped = false;
                } else if ch == '\\' {
                    escaped = true;
                } else if ch == '"' {
                    in_string = false;
                }
                continue;
            }
            match ch {
                '"' => in_string = true,
                '{' => depth += 1,
                '}' => {
                    depth -= 1;
                    if depth == 0 {
                        return Some(&dt[open..open + offset + 1]);
                    }
                }
                _ => {}
            }
        }
        None
    }

    /// Value of `key = <value>;` inside the node, or `None` when absent.
    fn prop_value<'a>(block: &'a str, key: &str) -> Option<&'a str> {
        let mut from = 0;
        while let Some(rel) = block[from..].find(key) {
            let idx = from + rel;
            let boundary = block[..idx]
                .chars()
                .next_back()
                .is_none_or(|c| !(c.is_ascii_alphanumeric() || c == '-' || c == '_'));
            if boundary && let Some(after) = block[idx + key.len()..].trim_start().strip_prefix('=') {
                return Some(after.split(';').next().expect("assignment").trim());
            }
            from = idx + key.len();
        }
        None
    }

    /// Property names assigned in the node, including presence-only ones.
    fn property_names(block: &str) -> Vec<&str> {
        let mut names = Vec::new();
        let mut start = 0;
        let mut in_string = false;
        let mut escaped = false;
        for (i, ch) in block.char_indices() {
            if in_string {
                if escaped {
                    escaped = false;
                } else if ch == '\\' {
                    escaped = true;
                } else if ch == '"' {
                    in_string = false;
                }
                continue;
            }
            match ch {
                '"' => in_string = true,
                ';' => {
                    let statement = block[start..i]
                        .trim_start_matches(|c: char| c == '{' || c.is_whitespace())
                        .trim();
                    if let Some(key) = statement.split('=').next() {
                        let key = key.trim();
                        if !key.is_empty() {
                            names.push(key);
                        }
                    }
                    start = i + 1;
                }
                _ => {}
            }
        }
        names
    }

    /// One big-endian cell value, e.g. `<0x10>`.
    fn single_cell(value: &str, file: &str, key: &str) -> u32 {
        let inner = value
            .strip_prefix('<')
            .and_then(|v| v.strip_suffix('>'))
            .unwrap_or_else(|| panic!("{file}: {key} is not a cell: {value}"));
        let mut parts = inner.split_whitespace();
        let first = parts
            .next()
            .unwrap_or_else(|| panic!("{file}: empty {key} cell"));
        assert!(parts.next().is_none(), "{file}: {key} must be one cell");
        let (digits, radix) = match first.strip_prefix("0x") {
            Some(hex) => (hex, 16),
            None => (first, 10),
        };
        u32::from_str_radix(digits, radix)
            .unwrap_or_else(|_| panic!("{file}: invalid {key} cell {first}"))
    }

    /// Structural preconditions that must hold for every declared node, so a
    /// DT typo cannot silently disable or over-promise boot behavior.
    fn assert_valid_boot_params(file: &str, block: &str) {
        assert_eq!(
            prop_value(block, "compatible"),
            Some("\"catplay,boot-params\""),
            "{file}: compatible"
        );
        for name in property_names(block) {
            assert!(
                KNOWN_PROPERTIES.contains(&name),
                "{file}: unknown boot-params property {name}; add its reader and docs/BOOT-PARAMS-DT-CONTRACT.md entry first"
            );
        }
        if let Some(value) = prop_value(block, "boot-delay") {
            let _ = single_cell(value, file, "boot-delay");
        }
        if let Some(value) = prop_value(block, "mfi-bus") {
            assert!(
                single_cell(value, file, "mfi-bus") <= u32::from(u8::MAX),
                "{file}: mfi-bus must fit a byte"
            );
        }
        if let Some(value) = prop_value(block, "mfi-addr") {
            let addr = single_cell(value, file, "mfi-addr");
            assert!(
                (1..=0x7f).contains(&addr),
                "{file}: mfi-addr {addr:#x} outside 1..=0x7f"
            );
        }
        for key in [
            "mmc-async-probe",
            "main-udc",
            "main-role-switch",
            "main-rs-name",
            "extra-udc",
            "extra-role-switch",
        ] {
            if let Some(value) = prop_value(block, key) {
                let string = value
                    .strip_prefix('"')
                    .and_then(|v| v.strip_suffix('"'))
                    .unwrap_or_else(|| panic!("{file}: {key} must be a string: {value}"));
                assert!(
                    !string.is_empty() && string.len() <= 128,
                    "{file}: {key} length"
                );
                if key == "mmc-async-probe" {
                    assert!(
                        string
                            .bytes()
                            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-'),
                        "{file}: mmc-async-probe charset: {string}"
                    );
                } else {
                    assert!(
                        string.bytes().all(|b| {
                            b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-')
                        }),
                        "{file}: {key} charset: {string}"
                    );
                }
            }
        }
    }

    #[test]
    fn reference_board_boot_params_preconditions_hold() {
        let mut checked = 0;
        for file in BOARD_DTS {
            let Some(dt) = read(file) else {
                continue;
            };
            checked += 1;
            let stripped = strip_dt_comments(&dt);
            let block = boot_params_block(&stripped).unwrap_or_else(|| {
                panic!("{file}: every shipped board must declare a boot-params node")
            });
            assert_valid_boot_params(file, block);

            // The parser requires this tuple all-or-nothing before any
            // USB/MFi consumer is admitted, so a shipped board must declare
            // all of it - except Yunlian, which stays deliberately
            // fail-closed until its wiring is verified on hardware.
            let yunlian = file.ends_with("v851se-yunlian.dts");
            for key in ["main-udc", "main-role-switch", "mfi-bus", "mfi-addr"] {
                assert_eq!(
                    prop_value(block, key).is_some(),
                    !yunlian,
                    "{file}: {key} declaration"
                );
            }

            // MMC async probing moved from per-platform branches to DT, so
            // the boards that used to probe a host module must keep
            // declaring it. i.MX never probed one.
            let expected_mmc = if file.ends_with("carlinkit-mini-ultra-nor.dts") {
                Some("jz4740_mmc")
            } else if yunlian
                || file.ends_with("v851s3-aic8800d80.dts")
                || file.ends_with("v553-aic8800d80.dts")
                || file.ends_with("woo.dts")
            {
                Some("sunxi-mmc")
            } else {
                None
            };
            let declared_mmc =
                prop_value(block, "mmc-async-probe").map(|value| value.trim_matches('"'));
            assert_eq!(declared_mmc, expected_mmc, "{file}: mmc-async-probe");
        }
        if checked == 0 {
            eprintln!("skipping: repository DTS sources not available");
        }
        // The two shipped reference boards pin the startup delay.
        for file in [
            "meta-sunxi/recipes-kernel/v851s3-dtb/files/v553-aic8800d80.dts",
            "meta-sunxi/recipes-kernel/v851s3-dtb/files/v851s3-aic8800d80.dts",
        ] {
            let Some(dt) = read(file) else {
                continue;
            };
            let stripped = strip_dt_comments(&dt);
            let block = boot_params_block(&stripped)
                .unwrap_or_else(|| panic!("{file}: boot-params node"));
            assert_eq!(prop_value(block, "boot-delay"), Some("<4>"), "{file}");
        }
    }

    #[test]
    fn yunlian_boot_params_keep_usb_mfi_fail_closed() {
        let file = "meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts";
        let Some(dt) = read(file) else {
            eprintln!("skipping {file}: repository DTS sources not available");
            return;
        };
        let stripped = strip_dt_comments(&dt);
        let block = boot_params_block(&stripped).unwrap_or("");
        for forbidden in [
            "main-udc",
            "main-role-switch",
            "main-rs-name",
            "mfi-bus",
            "mfi-addr",
            "extra-udc",
            "extra-role-switch",
        ] {
            assert_eq!(
                prop_value(block, forbidden),
                None,
                "{file}: unverified {forbidden} must stay absent so boot stays fail-closed"
            );
        }
        assert_eq!(
            prop_value(block, "mmc-async-probe"),
            Some("\"sunxi-mmc\""),
            "{file}: Yunlian still declares the shared MMC host module"
        );
    }

    #[test]
    fn comments_and_sibling_nodes_do_not_satisfy_preconditions() {
        let dt = r#"
/ {
    // boot-params { compatible = "commented-out"; };
    boot-params {
        compatible = "catplay,boot-params";
        /* mfi-addr = <0>; */
        mfi-addr = <0x10>;
    };
    other {
        mfi-bus = <9>;
    };
};
"#;
        let stripped = strip_dt_comments(dt);
        let block = boot_params_block(&stripped).expect("boot-params node");
        assert_eq!(
            prop_value(block, "compatible"),
            Some("\"catplay,boot-params\"")
        );
        assert_eq!(prop_value(block, "mfi-addr"), Some("<0x10>"));
        assert_eq!(prop_value(block, "mfi-bus"), None, "sibling node property");
        assert_eq!(property_names(block), ["compatible", "mfi-addr"]);
    }

    #[test]
    #[should_panic(expected = "outside 1..=0x7f")]
    fn mfi_addr_zero_is_rejected() {
        // 0 is the I2C general call, never a signer.
        assert_valid_boot_params(
            "fixture.dts",
            r#"{ compatible = "catplay,boot-params"; mfi-addr = <0>; }"#,
        );
    }

    #[test]
    #[should_panic(expected = "unknown boot-params property")]
    fn unknown_property_is_rejected() {
        assert_valid_boot_params(
            "fixture.dts",
            r#"{ compatible = "catplay,boot-params"; mfi_bus = <1>; }"#,
        );
    }
}
