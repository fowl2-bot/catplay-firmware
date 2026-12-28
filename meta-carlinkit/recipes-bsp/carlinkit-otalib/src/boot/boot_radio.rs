use core::time::Duration;

use heapless::{CString, String, format};

use crate::{
    ModprobeError, Radio, SystemUtil,
    boot::{boot_platform::BootPlatform, udhcpd::{Udhcpd, UdhcpdMode}},
    dmesg,
    modprobe_util::ModprobeUtil,
};

const AF_BLUETOOTH: libc::c_int = 31;
const BTPROTO_HCI: libc::c_int = 1;
const HCIGETDEVINFO: u32 = 0x8004_48d3;

#[repr(C)]
struct HciDevInfo {
    dev_id: u16,
    name: [u8; 8],
    bdaddr: [u8; 6],
    flags: u32,
    dev_type: u8,
    features: [u8; 8],
    pkt_type: u32,
    link_policy: u32,
    link_mode: u32,
    acl_mtu: u16,
    acl_pkts: u16,
    sco_mtu: u16,
    sco_pkts: u16,
    stat: [u32; 10],
}

fn hci_dev_address(dev_id: u16) -> Result<[u8; 6], &'static str> {
    let fd = unsafe {
        libc::socket(
            AF_BLUETOOTH,
            libc::SOCK_RAW | libc::SOCK_CLOEXEC,
            BTPROTO_HCI,
        )
    };
    if fd < 0 {
        return Err("cannot open Bluetooth HCI socket");
    }
    let mut info = unsafe { core::mem::zeroed::<HciDevInfo>() };
    info.dev_id = dev_id;
    let ret = unsafe { libc::ioctl(fd, HCIGETDEVINFO as _, &mut info as *mut HciDevInfo) };
    unsafe { libc::close(fd) };
    if ret < 0 {
        return Err("HCIGETDEVINFO failed");
    }
    if info.bdaddr.iter().all(|&b| b == 0) {
        return Err("HCI adapter address is zero");
    }
    Ok(info.bdaddr)
}

fn format_bdaddr(addr: [u8; 6]) -> Result<String<17>, &'static str> {
    format!(
        17;
        "{:02X}:{:02X}:{:02X}:{:02X}:{:02X}:{:02X}",
        addr[5], addr[4], addr[3], addr[2], addr[1], addr[0]
    )
    .map_err(|_| "Bluetooth address formatting failed")
}

fn bluez_main_conf(name: &str) -> Result<String<256>, &'static str> {
    format!(
        256;
        "[General]\nName = {name}\nAlwaysPairable = true\nDiscoverableTimeout = 0\nFastConnectable = true\nJustWorksRepairing = always\n\n[Policy]\nAutoEnable = true\n"
    )
    .map_err(|_| "BlueZ main.conf too long")
}

fn bluez_adapter_settings(name: &str) -> Result<String<192>, &'static str> {
    format!(
        192;
        "[General]\nDiscoverable=true\nDiscoverableTimeout=0\nAlias={name}\n"
    )
    .map_err(|_| "BlueZ adapter settings too long")
}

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

    pub fn fork_bluez(name: &str) {
        // BlueZ depends on /persist and the system D-Bus, both expected to
        // become ready during radio startup. Keep that wait off the boot
        // thread so AP/DHCP setup is not blocked by a slow D-Bus service.
        if let Some(_fork_guard) = SystemUtil::fork_guard() {
            dmesg!("[boot] Waiting for D-Bus before starting BlueZ");
            if let Err(err) = Self::prepare_bluez_adapter(name) {
                dmesg!("[boot] BlueZ adapter preconfigure failed: {err}");
            }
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

    fn prepare_bluez_adapter(name: &str) -> Result<(), &'static str> {
        SystemUtil::wait_file("/sys/class/bluetooth/hci0", 10)?;
        let mac = format_bdaddr(hci_dev_address(0)?)?;
        let dir = format!(64; "/var/lib/bluetooth/{mac}")
            .map_err(|_| "Bluetooth adapter path too long")?;
        let settings_path = format!(96; "{dir}/settings")
            .map_err(|_| "Bluetooth settings path too long")?;
        let settings = bluez_adapter_settings(name)?;
        SystemUtil::mkdir_if_missing("/var/lib/bluetooth")?;
        SystemUtil::mkdir_if_missing(dir.as_str())?;
        // SystemUtil::write_file opens O_WRONLY without O_TRUNC; remove any
        // previous file so a reboot after a name/alias change cannot leave
        // stale trailing bytes in BlueZ's settings file.
        let _ = SystemUtil::unlink_if_exists(settings_path.as_str());
        SystemUtil::write_file(settings_path.as_str(), settings.as_str())?;
        let mut c_path = CString::<128>::new();
        c_path
            .extend_from_bytes(settings_path.as_bytes())
            .map_err(|_| "Bluetooth settings path too long")?;
        unsafe {
            libc::chmod(c_path.as_ptr(), 0o600);
        }
        dmesg!("[boot] Preconfigured BlueZ adapter {mac} discoverable alias {name}");
        Ok(())
    }

    pub fn boot_radio(bluetooth_name: &str) -> Result<Radio, RadioError> {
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

        Self::fork_bluez(bluetooth_name);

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

    pub fn patch_bluez_config(name: &str) {
        let _ = SystemUtil::unlink_if_exists("/etc/bluetooth/main.conf");
        if let Ok(cfg) = bluez_main_conf(name) {
            let _ = SystemUtil::write_file("/etc/bluetooth/main.conf", cfg.as_str());
        }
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

#[cfg(test)]
mod bluez_provisioning_tests {
    use super::{bluez_adapter_settings, bluez_main_conf, format_bdaddr};

    #[test]
    fn formats_hci_bdaddr_in_bluez_storage_order() {
        let mac = format_bdaddr([0x00, 0xdb, 0x44, 0x5b, 0x02, 0x00]).unwrap();
        assert_eq!(mac.as_str(), "00:02:5B:44:DB:00");
    }

    #[test]
    fn bluez_config_enables_named_pairable_discoverable_adapter() {
        let conf = bluez_main_conf("CatDongle").unwrap();
        assert!(conf.contains("Name = CatDongle"));
        assert!(conf.contains("AlwaysPairable = true"));
        assert!(conf.contains("DiscoverableTimeout = 0"));
        assert!(conf.contains("[Policy]\nAutoEnable = true"));
        let settings = bluez_adapter_settings("CatDongle").unwrap();
        assert!(settings.contains("Discoverable=true"));
        assert!(settings.contains("DiscoverableTimeout=0"));
        assert!(settings.contains("Alias=CatDongle"));
    }
}
