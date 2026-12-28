//! Rust device-side replacement for `device-scripts/test-g-iphone.sh`.
//! Exercises the RAM-only `g_iphone.ko` admission path (a) plus recovery NCM
//! after `g_iphone` release (b2) without any shell script, logging to
//! `/tmp/test_a.log`.
//!
//! After the read-only module-file preflight and before unbinding
//! `catplay_diag` (dropping `/dev/ttyACM0`), this binary self-arms a detached
//! timed-reboot guard in `/tmp/a-reboot.pid`. If the test fails or hangs, the
//! guard reboots the device after its deadline; on normal completion the guard
//! is cancelled only after `catplay_diag` is restored.

use std::path::Path;
use std::process::ExitCode;
use std::thread;
use std::time::Duration;

use v851se_usb_ram_test::device::{
    Logger, NCM_UDC, REBOOT_GUARD_TIMEOUT_SECS, ROLE_PATH, UDC_STATE_PATH, arm_reboot_guard,
    busybox, combined_output, configure_recovery_interface, create_ncm_gadget_files,
    filtered_modules, gadget_ifname, init_module, list_dir_names, log_filtered_dmesg,
    log_ip_addr_show, log_sha256sums, output_rc, read_trim, reboot_guard_cli, restore_catplay_diag,
    tcp_greeting, unbind_catplay_diag, write_and_rc,
};

const MODULES: [&str; 5] = [
    "iap2_char.ko",
    "iap2_usb_bulk.ko",
    "iap2_scan.ko",
    "iap2_hid.ko",
    "g_iphone.ko",
];

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if let Some(code) = reboot_guard_cli(&args) {
        return code;
    }
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            eprintln!("error: {err}");
            ExitCode::from(1)
        }
    }
}

fn log_if_exists(log: &mut Logger, label: &str, path: &str) {
    if Path::new(path).exists() {
        log.line(format_args!("{label}={}", read_trim(path)));
    }
}

fn run() -> Result<(), String> {
    let mut log = Logger::create("/tmp/test_a.log")
        .map_err(|err| format!("failed to create /tmp/test_a.log: {err}"))?;

    log.line(format_args!("A_START uptime={}", read_trim("/proc/uptime")));
    log.line(format_args!("A_UNAME={}", read_trim("/proc/sys/kernel/osrelease")));
    log.line(format_args!("A_PANIC={}", read_trim("/proc/sys/kernel/panic")));

    for module in MODULES {
        let path = format!("/tmp/mods/{module}");
        if !Path::new(&path).is_file() {
            log.line(format_args!("A_ABORT missing={path}"));
            return Err(format!("missing staged module {path}"));
        }
    }
    log_sha256sums(&mut log, "/tmp/mods");

    let guard = arm_reboot_guard("/tmp/a-reboot.pid", REBOOT_GUARD_TIMEOUT_SECS)?;
    log.line(format_args!("A_REBOOT_GUARD_ARMED=1"));

    log.line(format_args!("A_ROLE_BEFORE={}", read_trim(ROLE_PATH)));
    log.line(format_args!("A_UDC_STATE_BEFORE={}", read_trim(UDC_STATE_PATH)));

    let _ = unbind_catplay_diag(&guard, &mut log, "A_CATPLAY_DIAG_UNBIND_RC");
    thread::sleep(Duration::from_secs(1));

    for module in ["iap2_char.ko", "iap2_usb_bulk.ko", "iap2_scan.ko", "iap2_hid.ko"] {
        let path = format!("/tmp/mods/{module}");
        let rc = match init_module(Path::new(&path), "") {
            Ok(()) => 0,
            Err(err) => {
                log.line(format_args!("A_INSMOD_{module}_ERR={err}"));
                1
            }
        };
        log.line(format_args!("A_INSMOD_{module}_RC={rc}"));
    }

    let g_iphone = "/tmp/mods/g_iphone.ko";
    let params = "udc_name=musb-hdrc.2.auto device_name=default rs_name=4100000.usb";
    let rc = match init_module(Path::new(g_iphone), params) {
        Ok(()) => 0,
        Err(err) => {
            log.line(format_args!("A_INSMOD_G_IPHONE_ERR={err}"));
            1
        }
    };
    log.line(format_args!("A_INSMOD_G_IPHONE_RC={rc}"));
    thread::sleep(Duration::from_secs(2));

    log.line(format_args!("A_MODULES={}", filtered_modules()));
    log.line(format_args!(
        "A_IPHONE_CLASS={}",
        list_dir_names("/sys/class/iphone")
    ));
    if Path::new("/sys/class/iphone/default").is_dir() {
        log_if_exists(&mut log, "A_IPHONE_UDC", "/sys/class/iphone/default/udc");
        log_if_exists(&mut log, "A_IPHONE_SERIAL", "/sys/class/iphone/default/serial");
        log_if_exists(&mut log, "A_IPHONE_STATUS", "/sys/class/iphone/default/status");
    }
    log.line(format_args!("A_ROLE_WITH_G_IPHONE={}", read_trim(ROLE_PATH)));
    log.line(format_args!(
        "A_UDC_STATE_WITH_G_IPHONE={}",
        read_trim(UDC_STATE_PATH)
    ));
    log_filtered_dmesg(&mut log, "A_DMESG_LOAD_BEGIN", "A_DMESG_LOAD_END");

    thread::sleep(Duration::from_secs(8));

    if Path::new("/sys/class/iphone/remove").exists() {
        let rc = write_and_rc("/sys/class/iphone/remove", "default");
        log.line(format_args!("A_IPHONE_REMOVE_RC={rc}"));
    } else {
        log.line(format_args!("A_IPHONE_REMOVE_MISSING=1"));
    }
    thread::sleep(Duration::from_secs(1));
    log.line(format_args!(
        "A_IPHONE_CLASS_AFTER_REMOVE={}",
        list_dir_names("/sys/class/iphone")
    ));
    log.line(format_args!("A_ROLE_AFTER_REMOVE={}", read_trim(ROLE_PATH)));
    log.line(format_args!(
        "A_UDC_STATE_AFTER_REMOVE={}",
        read_trim(UDC_STATE_PATH)
    ));

    let rc = write_and_rc(ROLE_PATH, "host");
    log.line(format_args!("A_ROLE_SET_HOST_RC={rc}"));
    thread::sleep(Duration::from_secs(1));
    log.line(format_args!("A_ROLE_IN_HOST={}", read_trim(ROLE_PATH)));
    let rc = write_and_rc(ROLE_PATH, "device");
    log.line(format_args!("A_ROLE_SET_DEVICE_RC={rc}"));
    thread::sleep(Duration::from_secs(1));
    log.line(format_args!("A_ROLE_BACK_DEVICE={}", read_trim(ROLE_PATH)));

    match busybox(&["rmmod", "g_iphone"]) {
        Ok(output) => {
            log.line(format_args!("A_RMMOD_RC={}", output_rc(&output)));
            log.line(format_args!("A_RMMOD_OUT={}", combined_output(&output)));
        }
        Err(err) => {
            log.line(format_args!("A_RMMOD_RC=1"));
            log.line(format_args!("A_RMMOD_OUT={err}"));
        }
    }
    log_filtered_dmesg(&mut log, "A_DMESG_RELEASE_BEGIN", "A_DMESG_RELEASE_END");

    let rc = write_and_rc(ROLE_PATH, "device\n");
    log.line(format_args!("B2_ROLE_WRITE_RC={rc}"));
    match create_ncm_gadget_files() {
        Ok(()) => log.line(format_args!("B2_NCM_CREATE_RC=0")),
        Err(err) => {
            log.line(format_args!("B2_NCM_CREATE_RC=1"));
            log.line(format_args!("B2_NCM_CREATE_ERR={err}"));
        }
    }
    let rc = write_and_rc(NCM_UDC, "musb-hdrc.2.auto");
    log.line(format_args!("B2_NCM_BIND_RC={rc}"));
    log.line(format_args!("B2_UDC_STATE={}", read_trim(UDC_STATE_PATH)));

    let ifname = match gadget_ifname() {
        Ok(name) => name,
        Err(err) => {
            log.line(format_args!("B2_NCM_IFNAME_ERR={err}"));
            return Err(format!("invalid recovery gadget ifname: {err}"));
        }
    };
    log.line(format_args!("B2_NCM_IFNAME={ifname}"));
    configure_recovery_interface(&mut log, &ifname, "B2");
    log_ip_addr_show(&mut log, &ifname);
    log.line(format_args!("B2_READY_FOR_HOST=1"));

    match tcp_greeting(
        "192.168.51.2:19998",
        "RECOVERY_AFTER_GIPHONE_OK\n",
        Duration::from_secs(25),
    ) {
        Ok(()) => log.line(format_args!("B2_NC_STATUS=ok")),
        Err(err) => {
            log.line(format_args!("B2_NC_STATUS=err"));
            log.line(format_args!("B2_NC_ERR={err}"));
        }
    }
    log.line(format_args!("B2_NC_DONE=1"));
    log.line(format_args!(
        "B2_UDC_STATE_AFTER_HOST={}",
        read_trim(UDC_STATE_PATH)
    ));

    let rc = write_and_rc(NCM_UDC, "\n");
    log.line(format_args!("B2_NCM_UNBIND_RC={rc}"));
    if let Ok(output) = busybox(&["ip", "addr", "flush", "dev", &ifname]) {
        log.line(format_args!("B2_CLEANUP_FLUSH_RC={}", output_rc(&output)));
    }
    if let Ok(output) = busybox(&["ip", "link", "set", &ifname, "down"]) {
        log.line(format_args!("B2_CLEANUP_DOWN_RC={}", output_rc(&output)));
    }

    let restore_rc = restore_catplay_diag(&mut log, "A_CATPLAY_DIAG_RESTORE_RC");
    log.line(format_args!("A_END uptime={}", read_trim("/proc/uptime")));
    if restore_rc != 0 {
        log.line(format_args!("A_REBOOT_GUARD_STAYS_ARMED=1"));
        return Err(format!("failed to restore catplay_diag (rc={restore_rc})"));
    }
    guard.disarm(&mut log, "A")?;
    Ok(())
}
