use core::time::Duration;

use crate::{SystemUtil, boot::hostapd::HostapdConfigParams, dmesg};

pub struct Hostapd(());

impl Hostapd {
    pub fn start(template: &str, params: &HostapdConfigParams<'_>) -> Result<(), &'static str> {
        SystemUtil::unlink_if_exists("/etc/hostapd.conf")
            .map_err(|_| "failed to remove old hostapd config")?;

        // hostapd exposes its control socket (used for read-only STATUS
        // client-count diagnostics) only when this directory already exists.
        if let Err(err) = SystemUtil::mkdir_if_missing("/var/run/hostapd") {
            // Diagnostics-only control directory: never abort Wi-Fi startup for it.
            dmesg!("[boot] WARNING: hostapd ctrl dir unavailable: {err}");
        }

        let cfg = params.format(template).map_err(|_| "failed to format hostapd config")?;
        // SystemUtil::write_file handles partial writes; SmallFd::write
        // previously accepted short writes as a complete configuration.
        SystemUtil::write_file("/etc/hostapd.conf", cfg.as_str())
            .map_err(|_| "failed to write hostapd config")?;

        retry_hostapd_launch(
            5,
            |attempt| {
                dmesg!("[boot] Starting hostapd now (attempt {attempt})");
                SystemUtil::run_shell("/etc/init.d/hostapd start")
            },
            || {
                dmesg!("[boot] hostapd returned non-zero exit-code!");
                SystemUtil::sleep(Duration::from_millis(500));
            },
        )
    }

    pub fn start_p2p(template: &str, params: &HostapdConfigParams) -> Result<(), &'static str> {
        // only valid for aic8800 (p2p0)
        SystemUtil::unlink_if_exists("/etc/wpa_supplicant.conf")
            .map_err(|_| "failed to remove old wpa_supplicant config")?;
        let cfg = params.format(template).map_err(|_| "failed to format wpa_supplicant config")?;

        SystemUtil::write_file("/etc/wpa_supplicant.conf", cfg.as_str())
            .map_err(|_| "failed to write wpa_supplicant config")?;
        dmesg!("[boot] Starting wpa_supplicant");
        if SystemUtil::exec(
            "/usr/sbin/wpa_supplicant",
            &["-B", "-Dnl80211", "-ip2p0", "-c/etc/wpa_supplicant.conf"],
        )
        .is_err()
        {
            return Err("failed to start wpa_supplicant");
        }

        let mut pong = false;

        for i in 0..100 {
            if SystemUtil::exec("/usr/sbin/wpa_cli", &["ping"]).is_ok() {
                pong = true;
                dmesg!("[boot] wpa_cli pong OK at {i}");
                break;
            }
            SystemUtil::sleep(Duration::from_millis(20));
        }

        if !pong {
            return Err("wpa_cli does not respond to ping");
        }

        if SystemUtil::exec("/usr/sbin/wpa_cli", &["p2p_group_add", "persistent=0"]).is_err() {
            return Err("wpa_cli failed p2p_group_add persistent=0");
        }

        dmesg!("[boot] wpa_supplicant now forked to background");
        Ok(())
    }
}

/// The SysV service start result is not an AP association proof, but a failed
/// service start must not be treated as success. The callback seam permits
/// failure/retry fixtures without spawning daemons.
fn retry_hostapd_launch(
    attempts: usize,
    mut launch: impl FnMut(usize) -> Result<(), &'static str>,
    mut after_failure: impl FnMut(),
) -> Result<(), &'static str> {
    let mut last_error = Err("hostapd was not attempted");
    for attempt in 0..attempts {
        match launch(attempt) {
            Ok(()) => return Ok(()),
            Err(err) => last_error = Err(err),
        }
        after_failure();
    }
    last_error
}

#[cfg(test)]
mod runtime_hostapd_startup_tests {
    use super::retry_hostapd_launch;
    use core::cell::Cell;

    #[test]
    fn retries_transient_hostapd_launch_failure_then_returns_success() {
        let attempts = Cell::new(0);
        let sleeps = Cell::new(0);
        assert_eq!(retry_hostapd_launch(5, |_| {
            attempts.set(attempts.get() + 1);
            if attempts.get() < 3 { Err("temporary") } else { Ok(()) }
        }, || sleeps.set(sleeps.get() + 1)), Ok(()));
        assert_eq!(attempts.get(), 3);
        assert_eq!(sleeps.get(), 2);
    }

    #[test]
    fn exhausted_launch_retries_propagate_error() {
        let mut attempts = Vec::new();
        assert_eq!(retry_hostapd_launch(5, |i| {
            attempts.push(i);
            Err("service failed")
        }, || {}), Err("service failed"));
        assert_eq!(attempts, [0, 1, 2, 3, 4]);
    }
}
