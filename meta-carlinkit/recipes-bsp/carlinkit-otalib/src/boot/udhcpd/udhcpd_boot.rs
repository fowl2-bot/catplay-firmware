use heapless::format;

use crate::{
    SystemUtil,
    boot::{
        boot_platform::BootPlatform,
        udhcpd::{UdhcpdConfigParams, format_udhcpd_config},
    },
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

impl Udhcpd {
    pub fn start(mode: UdhcpdMode<'_>) -> Result<(), &'static str> {
        let ap_subnet = ap_subnet(BootPlatform::is_v851se_yunlian());
        let params = match mode {
            UdhcpdMode::Wlan => UdhcpdConfigParams {
                interface: "wlan0",
                start: "192.168.50.100",
                end: "192.168.50.200",
                subnet: ap_subnet,
                instance: "wifi",
            },
            UdhcpdMode::Recovery(iface) => UdhcpdConfigParams {
                interface: iface,
                start: "192.168.51.100",
                end: "192.168.51.200",
                subnet: "255.255.0.0",
                instance: "recov",
            },
            UdhcpdMode::P2P => UdhcpdConfigParams {
                interface: "p2p0",
                start: "192.168.52.100",
                end: "192.168.52.200",
                subnet: ap_subnet,
                instance: "p2p",
            },
        };
        let cfg = format_udhcpd_config(&params).map_err(|_| "failed to format udhcpd config")?;

        let path = format!(256; "/tmp/udhcpd.{}.conf", params.instance).map_err(|_| "failed to create udhcpd path")?;
        SystemUtil::unlink_if_exists(&path).map_err(|_| "failed to remove previous udhcpd config")?;
        // Handle short writes and fail before launching DHCP with a partial
        // lease/network configuration.
        SystemUtil::write_file(&path, cfg.as_str())
            .map_err(|_| "failed to write udhcpd config")?;

        // Do not advertise AP/recovery readiness when DHCP failed to launch.
        launch_udhcpd(&path, SystemUtil::exec)
    }
}

/// Keep the process-status result on the startup path; a forked daemon
/// invocation can fail even after config formatting and file writes succeed.
fn launch_udhcpd(
    path: &str,
    exec: impl FnOnce(&str, &[&str]) -> Result<(), &'static str>,
) -> Result<(), &'static str> {
    exec("/usr/sbin/udhcpd", &[path]).map_err(|_| "failed to start udhcpd")
}

#[cfg(test)]
mod tests {
    use super::{ap_subnet, launch_udhcpd};

    #[test]
    fn yunlian_ap_mask_matches_assigned_prefix_without_changing_legacy_boards() {
        assert_eq!(ap_subnet(true), "255.255.255.0");
        assert_eq!(ap_subnet(false), "255.255.0.0");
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
}
