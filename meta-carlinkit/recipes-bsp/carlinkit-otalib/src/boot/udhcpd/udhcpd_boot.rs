use core::time::Duration;

use heapless::format;

use crate::{
    SystemUtil,
    boot::{
        boot_platform::BootPlatform,
        udhcpd::{UdhcpdConfigParams, format_udhcpd_config},
    },
    dmesg,
};

pub enum UdhcpdMode<'a> {
    Wlan,
    Recovery(&'a str),
    P2P,
}

pub struct Udhcpd(());

/// The Yunlian AP assigns wlan0/p2p0 a /24, unlike legacy firmware's
/// historical /16 DHCP subnet. Avoid advertising an inconsistent netmask
/// while preserving the older profiles' behavior until separately reviewed.
fn ap_subnet(is_yunlian: bool) -> &'static str {
    if is_yunlian { "255.255.255.0" } else { "255.255.0.0" }
}

fn params_for_mode<'a>(mode: UdhcpdMode<'a>, ap_subnet: &'a str) -> UdhcpdConfigParams<'a> {
    match mode {
        UdhcpdMode::Wlan => UdhcpdConfigParams {
            interface: "wlan0",
            start: "192.168.50.100",
            end: "192.168.50.200",
            subnet: ap_subnet,
            instance: "wifi",
        },
        UdhcpdMode::Recovery(iface) => UdhcpdConfigParams {
            interface: iface,
            // The recovery gadget configures 192.168.51.2/24; advertise the
            // matching /24 mask so clients do not get a conflicting /16.
            start: "192.168.51.100",
            end: "192.168.51.200",
            subnet: "255.255.255.0",
            instance: "recov",
        },
        UdhcpdMode::P2P => UdhcpdConfigParams {
            interface: "p2p0",
            start: "192.168.52.100",
            end: "192.168.52.200",
            subnet: ap_subnet,
            instance: "p2p",
        },
    }
}

impl Udhcpd {
    pub fn start(mode: UdhcpdMode<'_>) -> Result<(), &'static str> {
        let subnet = ap_subnet(BootPlatform::is_v851se_yunlian());
        let params = params_for_mode(mode, subnet);
        let cfg = format_udhcpd_config(&params).map_err(|_| "failed to format udhcpd config")?;

        let path = format!(256; "/tmp/udhcpd.{}.conf", params.instance).map_err(|_| "failed to create udhcpd path")?;
        SystemUtil::unlink_if_exists(&path).map_err(|_| "failed to remove previous udhcpd config")?;
        // Handle short writes and fail before launching DHCP with a partial
        // lease/network configuration.
        SystemUtil::write_file(&path, cfg.as_str())
            .map_err(|_| "failed to write udhcpd config")?;

        // Do not advertise AP/recovery readiness when DHCP failed to launch.
        // BusyBox udhcpd daemonizes, so exec-exit0 alone cannot prove the
        // daemon stayed up: it may exit (nonzero, or 0 then die) before any
        // phone can lease. Retry a bounded number of times and only report
        // success once a process for this config is visible; exhausting the
        // attempts still fails closed, so the caller does not start
        // hostapd/recovery on an AP with no DHCP server.
        launch_udhcpd_with_retries(
            UDHCPD_START_ATTEMPTS,
            |attempt| {
                dmesg!("[boot] Starting udhcpd now (attempt {attempt})");
                launch_udhcpd(&path, SystemUtil::exec)
            },
            || {
                SystemUtil::sleep(Duration::from_millis(UDHCPD_SETTLE_MS));
                udhcpd_is_alive(&path)
            },
            || {
                dmesg!("[boot] udhcpd failed to start or exited early!");
                SystemUtil::sleep(Duration::from_millis(UDHCPD_RETRY_DELAY_MS));
            },
        )
    }
}

/// Bounded startup attempts for udhcpd (compare hostapd's 5x500ms).
const UDHCPD_START_ATTEMPTS: usize = 3;
/// Settle window after a 0-exit launch before the liveness probe, so a
/// daemonized child that dies immediately is not missed by the probe.
const UDHCPD_SETTLE_MS: u64 = 250;
/// Backoff between attempts; never applied after the final attempt.
const UDHCPD_RETRY_DELAY_MS: u64 = 500;

/// Keep the process-status result on the startup path; a forked daemon
/// invocation can fail even after config formatting and file writes succeed.
fn launch_udhcpd(
    path: &str,
    exec: impl FnOnce(&str, &[&str]) -> Result<(), &'static str>,
) -> Result<(), &'static str> {
    exec("/usr/sbin/udhcpd", &[path]).map_err(|_| "failed to start udhcpd")
}

/// Retry udhcpd launch until it both launches and stays alive, bounded by
/// `attempts`. The callback seams permit offline fixtures for the two
/// failure shapes without spawning daemons: (a) exec exits nonzero, then
/// succeeds on a later attempt; (b) exec exits 0 but the daemonized child
/// dies before the liveness probe. `delay` runs only between attempts,
/// never after the last one, and exhaustion fails closed.
fn launch_udhcpd_with_retries(
    attempts: usize,
    mut launch: impl FnMut(usize) -> Result<(), &'static str>,
    mut alive: impl FnMut() -> bool,
    mut delay: impl FnMut(),
) -> Result<(), &'static str> {
    for attempt in 0..attempts {
        if launch(attempt).is_ok() && alive() {
            return Ok(());
        }
        if attempt + 1 < attempts {
            delay();
        }
    }
    Err("failed to start udhcpd")
}

/// Liveness probe for the daemonized child of one config instance, using
/// the same `ps | grep` idiom as the post-start hostapd check in
/// boot_ultra. Matching the per-instance config path keeps the wlan, p2p
/// and recovery instances distinct (a plain `udhcpd` match would credit
/// any surviving instance). A probe that cannot run is treated as dead so
/// the caller retries/fails closed rather than silently proceeding.
fn udhcpd_is_alive(path: &str) -> bool {
    let Ok(cmd) = format!(128; "ps | grep -F 'udhcpd {}' | grep -v grep", path) else {
        return false;
    };
    SystemUtil::run_shell(&cmd).is_ok()
}

#[cfg(test)]
mod tests {
    use core::cell::Cell;

    use super::{
        UDHCPD_START_ATTEMPTS, UdhcpdMode, ap_subnet, launch_udhcpd,
        launch_udhcpd_with_retries, params_for_mode,
    };
    use crate::boot::udhcpd::format_udhcpd_config;

    #[test]
    fn yunlian_ap_mask_matches_assigned_prefix_without_changing_legacy_boards() {
        assert_eq!(ap_subnet(true), "255.255.255.0");
        assert_eq!(ap_subnet(false), "255.255.0.0");
    }

    #[test]
    fn recovery_dhcp_matches_gadget_24_prefix_and_supplied_iface() {
        let params = params_for_mode(UdhcpdMode::Recovery("usb1"), ap_subnet(true));
        assert_eq!(params.interface, "usb1");
        assert_eq!(params.start, "192.168.51.100");
        assert_eq!(params.subnet, "255.255.255.0");
        let rendered = format_udhcpd_config(&params).unwrap();
        assert!(rendered.contains("interface\tusb1\n"), "{rendered:?}");
        assert!(rendered.contains("option\tsubnet\t255.255.255.0\n"), "{rendered:?}");
        assert!(!rendered.contains("255.255.0.0"), "{rendered:?}");
        // Legacy boards keep /16 AP config; recovery remains /24 everywhere.
        let legacy_ap = params_for_mode(UdhcpdMode::Wlan, ap_subnet(false));
        assert_eq!(legacy_ap.subnet, "255.255.0.0");
        let legacy_rec = params_for_mode(UdhcpdMode::Recovery("usb0"), ap_subnet(false));
        assert_eq!(legacy_rec.subnet, "255.255.255.0");
    }

    #[test]
    fn propagates_dhcp_process_start_failure() {
        assert_eq!(
            launch_udhcpd("/tmp/udhcpd.wifi.conf", |binary, args| {
                assert_eq!(binary, "/usr/sbin/udhcpd");
                assert_eq!(args, &["/tmp/udhcpd.wifi.conf"]);
                Err("exec failed")
            }),
            Err("failed to start udhcpd")
        );
    }

    #[test]
    fn accepts_successful_dhcp_process_start() {
        assert_eq!(
            launch_udhcpd("/tmp/udhcpd.recov.conf", |binary, args| {
                assert_eq!(binary, "/usr/sbin/udhcpd");
                assert_eq!(args, &["/tmp/udhcpd.recov.conf"]);
                Ok(())
            }),
            Ok(())
        );
    }

    #[test]
    fn retries_udhcpd_when_exec_fails_then_succeeds() {
        // Issue #992 (a): fake udhcpd exits nonzero, then succeeds.
        let launches = Cell::new(0);
        let alive_checks = Cell::new(0);
        let delays = Cell::new(0);
        let result = launch_udhcpd_with_retries(
            UDHCPD_START_ATTEMPTS,
            |_| {
                launches.set(launches.get() + 1);
                if launches.get() == 1 { Err("failed to start udhcpd") } else { Ok(()) }
            },
            || {
                alive_checks.set(alive_checks.get() + 1);
                true
            },
            || delays.set(delays.get() + 1),
        );
        assert_eq!(result, Ok(()));
        assert_eq!((launches.get(), alive_checks.get(), delays.get()), (2, 1, 1));
    }

    #[test]
    fn retries_udhcpd_when_daemon_exits_zero_then_dies() {
        // Issue #992 (b): exec exits 0 but the daemonized child dies before
        // the liveness probe; the retry relaunches it instead of silently
        // leaving an associated AP with no DHCP lease.
        let launches = Cell::new(0);
        let delays = Cell::new(0);
        let result = launch_udhcpd_with_retries(
            UDHCPD_START_ATTEMPTS,
            |_| {
                launches.set(launches.get() + 1);
                Ok(())
            },
            || launches.get() >= 2,
            || delays.set(delays.get() + 1),
        );
        assert_eq!(result, Ok(()));
        assert_eq!((launches.get(), delays.get()), (2, 1));
    }

    #[test]
    fn udhcpd_fails_closed_when_it_never_stays_alive() {
        let launches = Cell::new(0);
        let delays = Cell::new(0);
        let result = launch_udhcpd_with_retries(
            UDHCPD_START_ATTEMPTS,
            |_| {
                launches.set(launches.get() + 1);
                Ok(())
            },
            || false,
            || delays.set(delays.get() + 1),
        );
        assert_eq!(result, Err("failed to start udhcpd"));
        assert_eq!(UDHCPD_START_ATTEMPTS, 3);
        assert_eq!((launches.get(), delays.get()), (3, 2));
    }

    #[test]
    fn udhcpd_fails_closed_without_liveness_probe_when_exec_always_fails() {
        let launches = Cell::new(0);
        let alive_checks = Cell::new(0);
        let delays = Cell::new(0);
        let result = launch_udhcpd_with_retries(
            3,
            |_| {
                launches.set(launches.get() + 1);
                Err("failed to start udhcpd")
            },
            || {
                alive_checks.set(alive_checks.get() + 1);
                true
            },
            || delays.set(delays.get() + 1),
        );
        assert_eq!(result, Err("failed to start udhcpd"));
        assert_eq!((launches.get(), alive_checks.get(), delays.get()), (3, 0, 2));
    }
}
