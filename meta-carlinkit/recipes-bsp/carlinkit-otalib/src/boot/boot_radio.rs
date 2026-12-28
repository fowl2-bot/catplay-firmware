use core::time::Duration;

use crate::{
    ModprobeError, Radio, SystemUtil,
    boot::{boot_platform::BootPlatform, udhcpd::{Udhcpd, UdhcpdMode}},
    dmesg,
    modprobe_util::ModprobeUtil,
};

#[derive(Debug)]
pub enum RadioError {
    Modprobe(ModprobeError),
    UnknownRadio,
    OfflineRadio,
    UdhcpdStart(&'static str),
    InterfaceSetup(&'static str),
    UnsupportedRadio,
}

impl From<ModprobeError> for RadioError {
    fn from(value: ModprobeError) -> Self {
        RadioError::Modprobe(value)
    }
}

pub struct BootRadio(());

impl BootRadio {
    pub fn boot_radio_early() {
        dmesg!("[boot] Starting early radio load");

        // Start D-Bus independently of radio enumeration, but wait for the
        // *real* init-script exit in this helper so failures reach the log.
        // A backgrounded shell (`... start &`) reports only that the shell
        // managed to fork, not whether dbus-1 actually started.
        if let Some(_fork_guard) = SystemUtil::fork_guard() {
            if let Err(err) = start_early_dbus(SystemUtil::run_shell) {
                dmesg!("[boot] Early D-Bus start failed: {err}");
            }
        }

        match Radio::detect_or_timeout(Duration::from_secs(5)) {
            Radio::AIC8800D80 => {
                dmesg!("[boot] early preload for aic8800_fdrv starting");
                let _ = ModprobeUtil::modprobe("aic8800_fdrv");
                dmesg!("[boot] early preload for aic8800_fdrv returned");
            }
            _ => {}
        }
    }

    pub fn fork_bluez() {
        // BlueZ depends on /persist and the system D-Bus, both expected to
        // become ready during radio startup. Keep that wait off the boot
        // thread so AP/DHCP setup is not blocked by a slow D-Bus service.
        if let Some(_fork_guard) = SystemUtil::fork_guard() {
            dmesg!("[boot] Waiting for D-Bus before starting BlueZ");
            if let Err(err) = start_bluez_when_bus_ready(
                10,
                || SystemUtil::path_exists("/run/dbus/system_bus_socket"),
                || SystemUtil::run_shell("/etc/init.d/bluetooth start"),
                || SystemUtil::sleep(Duration::from_secs(1)),
            ) {
                dmesg!("[boot] BlueZ startup failed after bounded retries: {err}");
            }
        }
    }

    pub fn boot_radio() -> Result<Radio, RadioError> {
        let mut radio = Radio::detect();
        if radio == Radio::Offline {
            dmesg!("[boot] Polling for radio chip...");
            radio = Radio::detect_or_timeout(Duration::from_secs(5));
            dmesg!("[boot] Finished polling for radio chip. Result: {radio}");
        } else {
            dmesg!("[boot] Found radio chip {}", radio);
        }

        let allow_early_bt_patching = match radio {
            Radio::Offline => return Err(RadioError::OfflineRadio),
            Radio::Unknown => return Err(RadioError::UnknownRadio),
            _ => false,
        };

        Self::fork_bluez();

        if allow_early_bt_patching {
            // This only works if hci_uart is compiled as a module
            dmesg!("[boot] Starting modprobe hci_uart");
            ModprobeUtil::modprobe_with_params("hci_uart", "async_probe=1")?;
            dmesg!("[boot] Finished modprobe hci_uart");
        }

        match radio {
            Radio::AIC8800D80 => {
                dmesg!("[boot] Starting modprobe aic8800_fdrv");
                ModprobeUtil::modprobe("aic8800_fdrv")?;
                dmesg!("[boot] Finished modprobe aic8800_fdrv");
            }
            Radio::BCM4358 => {
                ModprobeUtil::modprobe_with_params(
                    "bcmdhd_sdio",
                    "firmware_path=brcm/fw_bcm4358_ag_apsta.bin nvram_path=brcm/brcmfmac4358-sdio.txt",
                )?;
            }
            Radio::RTL8822CS => {
                ModprobeUtil::modprobe("88x2cs")?;
            }
            Radio::RTL8733BS => {
                ModprobeUtil::modprobe("8733bs")?;
            }
            // Radio::BCM4335 => {}
            Radio::Offline | Radio::Unknown => unreachable!(),
            _ => return Err(RadioError::UnsupportedRadio),
        }

        // Wait for wlan0 with a timeout; don't care about waiting for async hci0 here
        dmesg!("[boot] Polling for wlan0");
        if SystemUtil::wait_file("/sys/class/net/wlan0/address", 10).is_err() {
            dmesg!("[boot] Timed out polling for wlan0");
            return Err(RadioError::OfflineRadio);
        }
        dmesg!("[boot] Found wlan0");

        if !allow_early_bt_patching {
            dmesg!("[boot] Starting modprobe hci_uart");
            // Realtek H5 driver does msleep(100) and msleep(500); during this time we could already work on starting hostapd
            ModprobeUtil::modprobe_with_params("hci_uart", "async_probe=1")?;
            dmesg!("[boot] Finished modprobe hci_uart");
        }

        Self::setup_wlan().map_err(RadioError::InterfaceSetup)?;
        Udhcpd::start(UdhcpdMode::Wlan).map_err(RadioError::UdhcpdStart)?;

        Ok(radio)
    }

    pub fn boot_radio_p2p() -> Result<(), RadioError> {
        Self::setup_p2p().map_err(RadioError::InterfaceSetup)?;
        Udhcpd::start(UdhcpdMode::P2P).map_err(RadioError::UdhcpdStart)?;
        Ok(())
    }

    fn setup_wlan() -> Result<(), &'static str> {
        let _ = SystemUtil::write_file("/proc/sys/net/ipv6/conf/wlan0/addr_gen_mode", "1");
        let _ = SystemUtil::write_file("/proc/sys/net/ipv6/conf/wlan0/accept_dad", "0");
        // Keep the explicit AP link-local address if hostapd bounces wlan0.
        let _ = SystemUtil::write_file(
            "/proc/sys/net/ipv6/conf/wlan0/keep_addr_on_down",
            "1",
        );
        setup_ap_addresses("wlan0", "192.168.50.2/24", "fe80::1234:5678:9abc:def4/64",
            BootPlatform::is_v851se_yunlian(), SystemUtil::exec)
    }

    fn setup_p2p() -> Result<(), &'static str> {
        // p2p0 is valid only for aic8800
        let _ = SystemUtil::write_file("/proc/sys/net/ipv6/conf/p2p0/addr_gen_mode", "1");
        let _ = SystemUtil::write_file("/proc/sys/net/ipv6/conf/p2p0/accept_dad", "0");
        setup_ap_addresses("p2p0", "192.168.52.2/24", "fe80::1234:5678:9abc:def8/64",
            BootPlatform::is_v851se_yunlian(), SystemUtil::exec)
    }

    pub fn fix_lo_iface() {
        let _ = SystemUtil::exec("/sbin/ip", &["addr", "add", "127.0.0.1/8", "dev", "lo"]);
        let _ = SystemUtil::exec("/sbin/ip", &["addr", "add", "::1/128", "dev", "lo"]);
        let _ = SystemUtil::exec("/sbin/ip", &["link", "set", "lo", "up"]);
    }

    pub fn patch_bluez_config() {
        let _ = SystemUtil::unlink_if_exists("/etc/bluetooth/main.conf");
        let cfg = "[General]\nFastConnectable = true\nJustWorksRepairing = always\n";
        let _ = SystemUtil::write_file("/etc/bluetooth/main.conf", cfg);
    }
}

/// The Yunlian AP advertises a fixed IPv4/IPv6 address; an `ip addr add`
/// failure was previously ignored, causing DHCP to start on an unaddressed
/// AP. Use idempotent `replace` on this board and propagate failures. Keep
/// reference boards' historical best-effort `add` contract unchanged.
fn setup_ap_addresses(
    iface: &str,
    ipv4: &str,
    ipv6: &str,
    strict: bool,
    mut exec: impl FnMut(&str, &[&str]) -> Result<(), &'static str>,
) -> Result<(), &'static str> {
    let verb = if strict { "replace" } else { "add" };
    let ipv4_result = exec("/sbin/ip", &["addr", verb, ipv4, "dev", iface]);
    if strict {
        ipv4_result.map_err(|_| "failed to configure AP IPv4 address")?;
    }
    let ipv6_result = exec("/sbin/ip", &["-6", "addr", verb, ipv6, "dev", iface]);
    if strict {
        ipv6_result.map_err(|_| "failed to configure AP IPv6 address")?;
    }
    exec("/sbin/ip", &["link", "set", iface, "up"])
        .map_err(|_| "failed to bring AP interface up")
}

#[cfg(test)]
mod runtime_ap_address_tests {
    use super::setup_ap_addresses;

    #[test]
    fn yunlian_requires_idempotent_v4_v6_and_link_setup_before_dhcp() {
        let mut calls = 0;
        let ret = setup_ap_addresses("wlan0", "192.168.50.2/24", "fe80::1/64", true, |binary, args| {
            calls += 1;
            assert_eq!(binary, "/sbin/ip");
            match calls {
                1 => assert_eq!(args, &["addr", "replace", "192.168.50.2/24", "dev", "wlan0"]),
                2 => assert_eq!(args, &["-6", "addr", "replace", "fe80::1/64", "dev", "wlan0"]),
                3 => assert_eq!(args, &["link", "set", "wlan0", "up"]),
                _ => panic!("unexpected extra ip command"),
            }
            Ok(())
        });
        assert_eq!(ret, Ok(()));
        assert_eq!(calls, 3);
    }

    #[test]
    fn yunlian_fails_closed_when_either_address_is_missing() {
        for fail_at in [1, 2, 3] {
            let mut calls = 0;
            let result = setup_ap_addresses("p2p0", "192.168.52.2/24", "fe80::1/64", true, |_, _| {
                calls += 1;
                if calls == fail_at { Err("ip failed") } else { Ok(()) }
            });
            assert!(result.is_err(), "missing setup must fail at command {fail_at}");
            assert_eq!(calls, fail_at, "do not start next operation after error");
        }
    }

    #[test]
    fn legacy_board_retains_best_effort_add_for_addresses() {
        let mut calls = 0;
        let result = setup_ap_addresses("wlan0", "192.168.50.2/24", "fe80::1/64", false, |_, args| {
            calls += 1;
            if calls < 3 {
                assert!(args.contains(&"add"));
                Err("already exists")
            } else { Ok(()) }
        });
        assert_eq!(result, Ok(()));
        assert_eq!(calls, 3);
    }
}

/// Keep the actual early D-Bus service command visible and report its exit
/// status. The caller runs it in an isolated boot helper, not on the boot
/// thread, so a slow init script cannot prevent WLAN enumeration.
fn start_early_dbus(
    launch: impl FnOnce(&str) -> Result<(), &'static str>,
) -> Result<(), &'static str> {
    launch("/etc/init.d/dbus-1 start")
}

/// Bounded startup races: do not launch bluetoothd before D-Bus exists or
/// claim success when init scripts exit nonzero. Running in a forked boot
/// helper keeps Wi-Fi AP setup independent of delayed D-Bus startup.
fn start_bluez_when_bus_ready(
    attempts: usize,
    mut bus_present: impl FnMut() -> Result<bool, &'static str>,
    mut start: impl FnMut() -> Result<(), &'static str>,
    mut delay: impl FnMut(),
) -> Result<(), &'static str> {
    for attempt in 0..attempts {
        let ready = bus_present().map_err(|_| "could not check D-Bus socket")?;
        if ready && start().is_ok() {
            // A successful SysV script start does not guarantee that BlueZ
            // remains running; the receiver independently checks D-Bus.
            return Ok(());
        }
        if attempt + 1 < attempts {
            delay();
        }
    }
    Err("D-Bus/BlueZ did not start")
}

#[cfg(test)]
mod runtime_bluez_boot_tests {
    use super::{start_bluez_when_bus_ready, start_early_dbus};

    #[test]
    fn early_dbus_waits_for_real_init_script_status_not_background_shell() {
        assert_eq!(start_early_dbus(|cmd| {
            assert_eq!(cmd, "/etc/init.d/dbus-1 start");
            Err("init script failed")
        }), Err("init script failed"));
        assert_eq!(start_early_dbus(|cmd| {
            assert_eq!(cmd, "/etc/init.d/dbus-1 start");
            Ok(())
        }), Ok(()));
    }

    use core::cell::Cell;

    #[test]
    fn waits_for_dbus_before_any_bluetooth_start() {
        let probes = Cell::new(0);
        let starts = Cell::new(0);
        let waits = Cell::new(0);
        let result = start_bluez_when_bus_ready(5, || {
            probes.set(probes.get() + 1);
            Ok(probes.get() >= 3)
        }, || {
            starts.set(starts.get() + 1);
            Ok(())
        }, || waits.set(waits.get() + 1));
        assert_eq!(result, Ok(()));
        assert_eq!((probes.get(), starts.get(), waits.get()), (3, 1, 2));
    }

    #[test]
    fn retries_failed_service_starts_and_reports_exhaustion() {
        let starts = Cell::new(0);
        let waits = Cell::new(0);
        let result = start_bluez_when_bus_ready(3, || Ok(true), || {
            starts.set(starts.get() + 1);
            Err("bluetooth script failed")
        }, || waits.set(waits.get() + 1));
        assert_eq!(result, Err("D-Bus/BlueZ did not start"));
        assert_eq!((starts.get(), waits.get()), (3, 2));
    }

    #[test]
    fn bus_failure_does_not_attempt_bluez_and_does_not_sleep_after_last_try() {
        let starts = Cell::new(0);
        let delays = Cell::new(0);
        assert_eq!(start_bluez_when_bus_ready(2, || Ok(false), || {
            starts.set(starts.get() + 1);
            Ok(())
        }, || delays.set(delays.get() + 1)), Err("D-Bus/BlueZ did not start"));
        assert_eq!((starts.get(), delays.get()), (0, 1));
        assert_eq!(start_bluez_when_bus_ready(1, || Err("stat failed"), || Ok(()), || {}),
            Err("could not check D-Bus socket"));
    }
}
