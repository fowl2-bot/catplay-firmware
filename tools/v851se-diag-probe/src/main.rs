//! Deliberate diagnostic-window trigger for V851SE Yunlian (#991).
//!
//! The device keeps the recovery NCM gadget up for a short boot window only
//! when it receives this exact magic UDP datagram. Ordinary DHCP/IPv6/ARP
//! traffic from a car head unit or OS never matches. The tool waits for the
//! gadget NCM interface (host MAC 02:00:00:00:00:01 by default), targets the
//! device IPv6 link-local address `fe80::2` (no DHCP round trip), and repeats
//! the datagram until the timeout.

use std::env;
use std::ffi::CString;
use std::fs;
use std::net::{Ipv6Addr, SocketAddr, SocketAddrV6, UdpSocket};
use std::path::Path;
use std::process::ExitCode;
use std::thread;
use std::time::{Duration, Instant};

const DEFAULT_PORT: u16 = 19997;
const DEFAULT_TIMEOUT_MS: u64 = 15_000;
const DEFAULT_INTERVAL_MS: u64 = 100;
const DEFAULT_HOST_MAC: &str = "02:00:00:00:00:01";
const DEFAULT_TARGET: &str = "fe80::2";
const DIAGNOSTIC_PROBE_MAGIC: &[u8] = b"CARLINKIT-DIAG-PROBE-V1\n";
const SYS_CLASS_NET: &str = "/sys/class/net";

#[derive(Debug, Clone, PartialEq, Eq)]
struct Config {
    iface: Option<String>,
    host_mac: String,
    target: Ipv6Addr,
    port: u16,
    timeout_ms: u64,
    interval_ms: u64,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            iface: None,
            host_mac: DEFAULT_HOST_MAC.to_string(),
            target: DEFAULT_TARGET.parse().unwrap_or(Ipv6Addr::LOCALHOST),
            port: DEFAULT_PORT,
            timeout_ms: DEFAULT_TIMEOUT_MS,
            interval_ms: DEFAULT_INTERVAL_MS,
        }
    }
}

unsafe extern "C" {
    fn if_nametoindex(ifname: *const std::ffi::c_char) -> u32;
}

fn parse_args<I: IntoIterator<Item = String>>(args: I) -> Result<Config, String> {
    let mut config = Config::default();
    let mut iter = args.into_iter();
    while let Some(arg) = iter.next() {
        let mut value = |flag: &str| -> Result<String, String> {
            iter.next()
                .ok_or_else(|| format!("missing value for {flag}"))
        };
        match arg.as_str() {
            "--iface" => config.iface = Some(value("--iface")?),
            "--mac" => config.host_mac = value("--mac")?,
            "--target" => {
                let raw = value("--target")?;
                config.target = raw
                    .parse::<Ipv6Addr>()
                    .map_err(|err| format!("invalid IPv6 --target {raw:?}: {err}"))?;
            }
            "--port" => {
                let raw = value("--port")?;
                let parsed = raw
                    .parse::<u16>()
                    .map_err(|err| format!("invalid --port {raw:?}: {err}"))?;
                if parsed == 0 {
                    return Err("--port must be nonzero".to_string());
                }
                config.port = parsed;
            }
            "--timeout-ms" => {
                let raw = value("--timeout-ms")?;
                let parsed = raw
                    .parse::<u64>()
                    .map_err(|err| format!("invalid --timeout-ms {raw:?}: {err}"))?;
                if parsed == 0 {
                    return Err("--timeout-ms must be positive".to_string());
                }
                config.timeout_ms = parsed;
            }
            "--interval-ms" => {
                let raw = value("--interval-ms")?;
                let parsed = raw
                    .parse::<u64>()
                    .map_err(|err| format!("invalid --interval-ms {raw:?}: {err}"))?;
                if parsed == 0 {
                    return Err("--interval-ms must be positive".to_string());
                }
                config.interval_ms = parsed;
            }
            "-h" | "--help" => {
                println!(
                    "Usage: v851se-diag-probe [--iface NAME] [--mac HOST_MAC] [--target IPv6]\n\
                     \x20                         [--port PORT] [--timeout-ms MS] [--interval-ms MS]\n\
                     Waits for the recovery NCM interface (default MAC {DEFAULT_HOST_MAC}), then\n\
                     repeats the deliberate magic UDP datagram to {DEFAULT_TARGET} port {DEFAULT_PORT}."
                );
                std::process::exit(0);
            }
            other => return Err(format!("unknown argument: {other}")),
        }
    }
    Ok(config)
}

fn find_interface_by_mac(sys_class_net: &Path, host_mac: &str) -> Result<Option<String>, String> {
    let entries = match fs::read_dir(sys_class_net) {
        Ok(entries) => entries,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(err) => return Err(format!("cannot read {}: {err}", sys_class_net.display())),
    };
    let mut matches = Vec::new();
    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().into_owned();
        let address_path = entry.path().join("address");
        let Ok(address) = fs::read_to_string(&address_path) else {
            continue;
        };
        if address.trim().eq_ignore_ascii_case(host_mac) {
            matches.push(name);
        }
    }
    matches.sort();
    if matches.len() > 1 {
        return Err(format!(
            "multiple interfaces match host MAC {host_mac}: {matches:?}; pass --iface"
        ));
    }
    Ok(matches.pop())
}

fn wait_for_interface(config: &Config, sys_class_net: &Path, deadline: Instant) -> Result<String, String> {
    loop {
        if let Some(iface) = &config.iface {
            if sys_class_net.join(iface).exists() {
                return Ok(iface.clone());
            }
        } else if let Some(iface) = find_interface_by_mac(sys_class_net, &config.host_mac)? {
            return Ok(iface);
        }
        if Instant::now() >= deadline {
            return Err(match &config.iface {
                Some(iface) => format!("interface {iface} did not appear before timeout"),
                None => format!(
                    "no NCM interface with host MAC {} appeared before timeout",
                    config.host_mac
                ),
            });
        }
        thread::sleep(Duration::from_millis(50));
    }
}

fn interface_index(iface: &str) -> Result<u32, String> {
    let name = CString::new(iface).map_err(|err| format!("invalid interface name {iface:?}: {err}"))?;
    // SAFETY: `name` is a valid NUL-terminated C string for the call duration.
    let index = unsafe { if_nametoindex(name.as_ptr()) };
    if index == 0 {
        Err(format!(
            "if_nametoindex({iface:?}) failed: {}",
            std::io::Error::last_os_error()
        ))
    } else {
        Ok(index)
    }
}

fn run(config: Config) -> Result<usize, String> {
    let start = Instant::now();
    let deadline = start + Duration::from_millis(config.timeout_ms);
    let iface = wait_for_interface(&config, Path::new(SYS_CLASS_NET), deadline)?;
    let index = interface_index(&iface)?;
    println!(
        "found diagnostics interface {iface} ifindex={index}; targeting [{}]:{} with magic probe",
        config.target, config.port
    );

    let socket = UdpSocket::bind("[::]:0")
        .map_err(|err| format!("failed to bind IPv6 UDP socket: {err}"))?;
    let destination = SocketAddr::V6(SocketAddrV6::new(config.target, config.port, 0, index));

    let mut sent = 0usize;
    let mut last_error: Option<String> = None;
    let mut next_send = Instant::now();
    while Instant::now() < deadline {
        match socket.send_to(DIAGNOSTIC_PROBE_MAGIC, destination) {
            Ok(n) if n == DIAGNOSTIC_PROBE_MAGIC.len() => {
                sent += 1;
                if sent == 1 {
                    println!(
                        "sent magic probe #1 to {destination} (repeat every {} ms)",
                        config.interval_ms
                    );
                }
            }
            Ok(n) => {
                last_error = Some(format!("short UDP send: {n}/{} bytes", DIAGNOSTIC_PROBE_MAGIC.len()));
            }
            Err(err) => {
                last_error = Some(format!("send_to {destination} failed: {err}"));
            }
        }
        next_send += Duration::from_millis(config.interval_ms);
        let now = Instant::now();
        if next_send > deadline {
            break;
        }
        if next_send > now {
            thread::sleep(next_send - now);
        } else {
            next_send = now;
        }
    }
    if sent == 0 {
        return Err(format!(
            "no magic probe was sent before timeout{}",
            last_error
                .as_deref()
                .map(|err| format!(" ({err})"))
                .unwrap_or_default()
        ));
    }
    println!("sent {sent} magic diagnostic probe(s)");
    Ok(sent)
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    let config = match parse_args(args) {
        Ok(config) => config,
        Err(err) => {
            eprintln!("v851se-diag-probe: {err}");
            return ExitCode::from(2);
        }
    };
    match run(config) {
        Ok(_) => ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("v851se-diag-probe: {err}");
            ExitCode::from(1)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_net_dir(label: &str) -> std::path::PathBuf {
        let path = env::temp_dir().join(format!(
            "v851se-diag-probe-{label}-{}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&path);
        fs::create_dir_all(path.join("lo")).unwrap();
        fs::write(path.join("lo/address"), "00:00:00:00:00:00\n").unwrap();
        fs::create_dir_all(path.join("dummy0")).unwrap();
        fs::write(path.join("dummy0/address"), "02:00:00:00:00:01\n").unwrap();
        path
    }

    #[test]
    fn finds_host_interface_by_gadget_host_mac() {
        let root = temp_net_dir("match");
        assert_eq!(
            find_interface_by_mac(&root, "02:00:00:00:00:01").unwrap(),
            Some("dummy0".to_string())
        );
        assert_eq!(
            find_interface_by_mac(&root, "02:00:00:00:00:01".to_uppercase().as_str()).unwrap(),
            Some("dummy0".to_string())
        );
        assert_eq!(find_interface_by_mac(&root, "02:00:00:00:00:99").unwrap(), None);
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn duplicate_matching_interfaces_require_explicit_iface() {
        let root = temp_net_dir("duplicate");
        fs::create_dir_all(root.join("dummy1")).unwrap();
        fs::write(root.join("dummy1/address"), "02:00:00:00:00:01\n").unwrap();
        assert!(find_interface_by_mac(&root, "02:00:00:00:00:01").is_err());
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn parse_args_accepts_defaults_and_overrides() {
        let defaults = parse_args(Vec::<String>::new()).unwrap();
        assert_eq!(defaults.port, 19997);
        assert_eq!(defaults.target, "fe80::2".parse::<Ipv6Addr>().unwrap());
        assert_eq!(defaults.host_mac, "02:00:00:00:00:01");
        assert_eq!(defaults.timeout_ms, 15_000);

        let args = [
            "--iface", "usb0",
            "--mac", "02:00:00:00:00:02",
            "--target", "fe80::1234",
            "--port", "19998",
            "--timeout-ms", "2000",
            "--interval-ms", "50",
        ]
        .map(String::from);
        let parsed = parse_args(args).unwrap();
        assert_eq!(parsed.iface.as_deref(), Some("usb0"));
        assert_eq!(parsed.host_mac, "02:00:00:00:00:02");
        assert_eq!(parsed.target, "fe80::1234".parse::<Ipv6Addr>().unwrap());
        assert_eq!(parsed.port, 19998);
        assert_eq!(parsed.timeout_ms, 2000);
        assert_eq!(parsed.interval_ms, 50);
    }

    #[test]
    fn parse_args_rejects_bad_values() {
        for args in [
            vec!["--port".to_string(), "0".to_string()],
            vec!["--timeout-ms".to_string(), "0".to_string()],
            vec!["--interval-ms".to_string(), "0".to_string()],
            vec!["--target".to_string(), "192.168.1.2".to_string()],
            vec!["--iface".to_string()],
            vec!["--unknown".to_string()],
        ] {
            assert!(parse_args(args).is_err());
        }
    }
}
