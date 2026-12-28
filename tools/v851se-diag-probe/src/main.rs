//! Host-side sender for the existing g_iphone runtime vendor request 0x99.
//!
//! Sends a vendor, host-to-device, device-recipient control request with
//! bRequest 0x99 and wLength 0 to the CatPlay USB gadget (default 05ac:12a8).
//! g_iphone handles this request even before interface selection and launches
//! `/usr/bin/carlinkit_otalib gadget`, which switches the dongle to recovery
//! NCM USB and diagnostics SSH. No UDP/IPv6 boot-window probe is used.

use std::env;
use std::ffi::{c_ulong, c_void};
use std::fs::{self, OpenOptions};
use std::os::unix::io::AsRawFd;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

const DEFAULT_VENDOR_ID: u16 = 0x05ac;
const DEFAULT_PRODUCT_ID: u16 = 0x12a8;
const REQUEST_TYPE_VENDOR_HOST_TO_DEVICE_DEVICE: u8 = 0x40;
const REQUEST_GADGET: u8 = 0x99;
const DEFAULT_TIMEOUT_MS: u32 = 1000;
const SYS_USB_DEVICES: &str = "/sys/bus/usb/devices";

#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct UsbdevfsCtrlTransfer {
    request_type: u8,
    request: u8,
    value: u16,
    index: u16,
    length: u16,
    timeout: u32,
    data: *mut c_void,
}

// Linux _IOWR('U', 0, struct usbdevfs_ctrltransfer): USBDEVFS_CONTROL.
const USBDEVFS_CONTROL: c_ulong = ((3u64 << 30)
    | ((core::mem::size_of::<UsbdevfsCtrlTransfer>() as u64) << 16)
    | ((b'U' as u64) << 8)) as c_ulong;

unsafe extern "C" {
    fn ioctl(fd: i32, request: c_ulong, ...) -> i32;
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct Config {
    vendor_id: u16,
    product_id: u16,
    bus: Option<u8>,
    dev: Option<u8>,
    device: Option<PathBuf>,
    timeout_ms: u32,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            vendor_id: DEFAULT_VENDOR_ID,
            product_id: DEFAULT_PRODUCT_ID,
            bus: None,
            dev: None,
            device: None,
            timeout_ms: DEFAULT_TIMEOUT_MS,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct Device {
    bus: u8,
    dev: u8,
    vendor_id: u16,
    product_id: u16,
}

impl Device {
    fn path(&self) -> PathBuf {
        PathBuf::from(format!("/dev/bus/usb/{:03}/{:03}", self.bus, self.dev))
    }
}

fn parse_u16(raw: &str, flag: &str) -> Result<u16, String> {
    let hex = raw.strip_prefix("0x").or_else(|| raw.strip_prefix("0X")).unwrap_or(raw);
    u16::from_str_radix(hex, 16).map_err(|_| format!("invalid hex value for {flag}: {raw:?}"))
}

fn parse_octet(raw: &str, flag: &str) -> Result<u8, String> {
    let parsed = raw
        .parse::<u8>()
        .map_err(|_| format!("invalid value for {flag}: {raw:?}"))?;
    if parsed == 0 {
        return Err(format!("{flag} must be nonzero"));
    }
    Ok(parsed)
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
            "--vendor" => config.vendor_id = parse_u16(&value("--vendor")?, "--vendor")?,
            "--product" => config.product_id = parse_u16(&value("--product")?, "--product")?,
            "--bus" => config.bus = Some(parse_octet(&value("--bus")?, "--bus")?),
            "--dev" => config.dev = Some(parse_octet(&value("--dev")?, "--dev")?),
            "--device" => config.device = Some(PathBuf::from(value("--device")?)),
            "--timeout-ms" => {
                let raw = value("--timeout-ms")?;
                let parsed = raw
                    .parse::<u32>()
                    .map_err(|_| format!("invalid --timeout-ms {raw:?}"))?;
                if parsed == 0 {
                    return Err("--timeout-ms must be positive".to_string());
                }
                config.timeout_ms = parsed;
            }
            "-h" | "--help" => {
                println!(
                    "Usage: v851se-diag-probe [--vendor HEX] [--product HEX] [--bus N] [--dev N]\n\
                     \x20                         [--device PATH] [--timeout-ms MS]\n\
                     Sends USB vendor request bRequest 0x99 (bRequestType 0x40, wLength 0)\n\
                     to the V851SE CarPlay gadget (default vendor 05ac, product 12a8) to\n\
                     launch runtime recovery USB."
                );
                std::process::exit(0);
            }
            other => return Err(format!("unknown argument: {other}")),
        }
    }
    Ok(config)
}

fn read_trimmed_hex(path: &Path) -> Option<u16> {
    fs::read_to_string(path).ok()?.trim().parse::<u16>().ok().or_else(|| {
        let raw = fs::read_to_string(path).ok()?;
        let trimmed = raw.trim().trim_start_matches("0x");
        u16::from_str_radix(trimmed, 16).ok()
    })
}

fn find_devices(sysfs_root: &Path, vendor_id: u16, product_id: u16) -> Result<Vec<Device>, String> {
    let entries = match fs::read_dir(sysfs_root) {
        Ok(entries) => entries,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(err) => return Err(format!("cannot read {}: {err}", sysfs_root.display())),
    };
    let mut found = Vec::new();
    for entry in entries.flatten() {
        let path = entry.path();
        let Some(vendor) = read_trimmed_hex(&path.join("idVendor")) else {
            continue;
        };
        let Some(product) = read_trimmed_hex(&path.join("idProduct")) else {
            continue;
        };
        if vendor != vendor_id || product != product_id {
            continue;
        }
        let Some(bus) = fs::read_to_string(path.join("busnum"))
            .ok()
            .and_then(|raw| raw.trim().parse::<u8>().ok())
        else {
            continue;
        };
        let Some(dev) = fs::read_to_string(path.join("devnum"))
            .ok()
            .and_then(|raw| raw.trim().parse::<u8>().ok())
        else {
            continue;
        };
        if bus == 0 || dev == 0 {
            continue;
        }
        found.push(Device {
            bus,
            dev,
            vendor_id: vendor,
            product_id: product,
        });
    }
    found.sort_by_key(|d| (d.bus, d.dev));
    found.dedup_by_key(|d| (d.bus, d.dev));
    Ok(found)
}

fn select_device(
    devices: Vec<Device>,
    bus: Option<u8>,
    dev: Option<u8>,
) -> Result<Device, String> {
    let mut matches: Vec<Device> = devices
        .into_iter()
        .filter(|d| bus.is_none_or(|b| d.bus == b) && dev.is_none_or(|n| d.dev == n))
        .collect();
    match matches.len() {
        0 => Err("no matching USB gadget device found".to_string()),
        1 => Ok(matches.remove(0)),
        n => {
            let names: Vec<String> = matches
                .iter()
                .map(|d| format!("bus {} dev {}", d.bus, d.dev))
                .collect();
            Err(format!(
                "{n} matching USB devices ({}); choose with --bus N --dev N or --device PATH",
                names.join(", ")
            ))
        }
    }
}

fn build_transfer(timeout_ms: u32) -> UsbdevfsCtrlTransfer {
    UsbdevfsCtrlTransfer {
        request_type: REQUEST_TYPE_VENDOR_HOST_TO_DEVICE_DEVICE,
        request: REQUEST_GADGET,
        value: 0,
        index: 0,
        length: 0,
        timeout: timeout_ms,
        data: std::ptr::null_mut(),
    }
}

fn send_control_request(path: &Path, transfer: &mut UsbdevfsCtrlTransfer) -> Result<(), String> {
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .open(path)
        .map_err(|err| format!("cannot open {}: {err}", path.display()))?;
    let rc = unsafe { ioctl(file.as_raw_fd(), USBDEVFS_CONTROL, transfer as *mut _) };
    if rc < 0 {
        Err(format!(
            "USBDEVFS_CONTROL failed on {}: {}",
            path.display(),
            std::io::Error::last_os_error()
        ))
    } else {
        Ok(())
    }
}

fn run(config: Config) -> Result<(), String> {
    let device_path = if let Some(path) = &config.device {
        path.clone()
    } else {
        let devices = find_devices(Path::new(SYS_USB_DEVICES), config.vendor_id, config.product_id)?;
        select_device(devices, config.bus, config.dev)?.path()
    };
    let mut transfer = build_transfer(config.timeout_ms);
    send_control_request(&device_path, &mut transfer)?;
    let location = match (config.bus, config.dev) {
        (Some(bus), Some(dev)) => format!(" (bus {bus} dev {dev})"),
        _ => String::new(),
    };
    println!(
        "sent vendor request 0x{:02x} (bRequestType 0x{:02x}, wLength 0) to {}{}",
        REQUEST_GADGET,
        REQUEST_TYPE_VENDOR_HOST_TO_DEVICE_DEVICE,
        device_path.display(),
        location
    );
    Ok(())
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
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("v851se-diag-probe: {err}");
            ExitCode::from(1)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn transfer_is_vendor_host_to_device_device_recipient_zero_length() {
        let transfer = build_transfer(1234);
        assert_eq!(transfer.request_type, 0x40);
        assert_eq!(transfer.request, 0x99);
        assert_eq!(transfer.value, 0);
        assert_eq!(transfer.index, 0);
        assert_eq!(transfer.length, 0);
        assert_eq!(transfer.timeout, 1234);
        assert!(transfer.data.is_null());
        // Linux _IOWR('U', 0, struct usbdevfs_ctrltransfer): size is pointer-ABI dependent.
        let expected_size = core::mem::size_of::<UsbdevfsCtrlTransfer>() as u64;
        assert_eq!(USBDEVFS_CONTROL as u64, (3u64 << 30) | (expected_size << 16) | (b'U' as u64) << 8);
        if expected_size == 24 {
            assert_eq!(USBDEVFS_CONTROL as u64, 0xc0185500);
        }
    }

    #[test]
    fn parse_args_defaults_overrides_and_rejections() {
        let defaults = parse_args(Vec::<String>::new()).unwrap();
        assert_eq!(defaults.vendor_id, 0x05ac);
        assert_eq!(defaults.product_id, 0x12a8);
        assert_eq!(defaults.timeout_ms, 1000);
        let parsed = parse_args(
            [
                "--vendor", "0x05ac", "--product", "12a8", "--bus", "1", "--dev", "4",
                "--timeout-ms", "250",
            ]
            .map(String::from),
        )
        .unwrap();
        assert_eq!(parsed.vendor_id, 0x05ac);
        assert_eq!(parsed.product_id, 0x12a8);
        assert_eq!(parsed.bus, Some(1));
        assert_eq!(parsed.dev, Some(4));
        assert_eq!(parsed.timeout_ms, 250);
        for args in [
            vec!["--bus".to_string(), "0".to_string()],
            vec!["--vendor".to_string(), "zz".to_string()],
            vec!["--timeout-ms".to_string(), "0".to_string()],
            vec!["--device".to_string()],
            vec!["--unknown".to_string()],
        ] {
            assert!(parse_args(args).is_err());
        }
    }

    fn temp_sysfs(label: &str) -> PathBuf {
        let path = env::temp_dir().join(format!(
            "v851se-vendor-probe-{label}-{}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&path);
        fs::create_dir_all(&path).unwrap();
        path
    }

    fn add_sysfs_device(root: &Path, name: &str, vid: &str, pid: &str, bus: &str, dev: &str) {
        let path = root.join(name);
        fs::create_dir_all(&path).unwrap();
        fs::write(path.join("idVendor"), format!("{vid}\n")).unwrap();
        fs::write(path.join("idProduct"), format!("{pid}\n")).unwrap();
        fs::write(path.join("busnum"), format!("{bus}\n")).unwrap();
        fs::write(path.join("devnum"), format!("{dev}\n")).unwrap();
    }

    #[test]
    fn finds_matching_devices_and_requires_disambiguation() {
        let root = temp_sysfs("scan");
        add_sysfs_device(&root, "1-1", "05ac", "12a8", "1", "4");
        add_sysfs_device(&root, "1-2", "05ac", "12a8", "1", "5");
        add_sysfs_device(&root, "1-3", "1234", "5678", "1", "6");
        let found = find_devices(&root, 0x05ac, 0x12a8).unwrap();
        assert_eq!(found.len(), 2);
        assert_eq!(found[0].bus, 1);
        assert_eq!(found[0].dev, 4);
        assert!(select_device(found.clone(), None, None).is_err());
        assert_eq!(select_device(found.clone(), Some(1), Some(5)).unwrap().dev, 5);
        assert!(select_device(found, Some(2), None).is_err());
        assert!(find_devices(&root.join("missing"), 1, 2).unwrap().is_empty());
        let _ = fs::remove_dir_all(root);
    }
}
