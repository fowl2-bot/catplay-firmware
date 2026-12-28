//! Rust device-side replacement for `device-scripts/test-recovery-gadget.sh`.
//! Exercises the RAM-only recovery NCM gadget path (b1) without any shell
//! script, logging to `/tmp/test_b1.log`.
//!
//! Before unbinding `catplay_diag` (which drops `/dev/ttyACM0`), this binary
//! self-arms a detached timed-reboot guard in `/tmp/b1-reboot.pid`. If the test
//! fails or hangs, the guard reboots the device after its deadline; on normal
//! completion the guard is cancelled only after `catplay_diag` is restored.

use std::fs;
use std::path::Path;
use std::process::ExitCode;
use std::thread;
use std::time::Duration;

use v851se_usb_ram_test::device::{
    Logger, NCM_GADGET_DIR, NCM_IFNAME, NCM_UDC, REBOOT_GUARD_TIMEOUT_SECS, ROLE_PATH,
    UDC_STATE_PATH, arm_reboot_guard, busybox, cleanup_configfs_tree,
    configure_recovery_interface, create_mock_old_ncm_gadget, create_ncm_gadget_files,
    gadget_ifname, list_dir_names, log_ip_addr_show, output_rc, read_trim, reboot_guard_cli,
    restore_catplay_diag, tcp_greeting, unbind_catplay_diag, which, write_and_rc,
};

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

fn run() -> Result<(), String> {
    let mut log = Logger::create("/tmp/test_b1.log")
        .map_err(|err| format!("failed to create /tmp/test_b1.log: {err}"))?;

    log.line(format_args!("B1_START uptime={}", read_trim("/proc/uptime")));
    let guard = arm_reboot_guard("/tmp/b1-reboot.pid", REBOOT_GUARD_TIMEOUT_SECS)?;
    log.line(format_args!("B1_REBOOT_GUARD_ARMED=1"));

    log.line(format_args!("B1_ROLE_BEFORE={}", read_trim(ROLE_PATH)));
    let rc = write_and_rc(ROLE_PATH, "device\n");
    log.line(format_args!("B1_ROLE_WRITE_RC={rc}"));
    log.line(format_args!("B1_ROLE_AFTER={}", read_trim(ROLE_PATH)));

    log.line(format_args!(
        "B1_EXISTING_GADGETS={}",
        list_dir_names("/sys/kernel/config/usb_gadget")
    ));
    log.line(format_args!("B1_UDHCPD={}", which("udhcpd")));

    let _ = unbind_catplay_diag(&guard, &mut log, "B1_CATPLAY_DIAG_UNBIND_RC");
    thread::sleep(Duration::from_secs(1));

    match create_mock_old_ncm_gadget() {
        Ok(()) => log.line(format_args!("B1_MOCK_OLD_NCM_CREATED=1")),
        Err(err) => {
            log.line(format_args!("B1_MOCK_OLD_NCM_CREATED=0"));
            log.line(format_args!("B1_MOCK_OLD_NCM_ERR={err}"));
        }
    }
    let rc = write_and_rc(NCM_UDC, "");
    log.line(format_args!("B1_MOCK_UDC_CLEAR_RC={rc}"));
    match cleanup_configfs_tree() {
        Ok(()) => log.line(format_args!("B1_PROPER_RMDIR_RC=0")),
        Err(err) => {
            log.line(format_args!("B1_PROPER_RMDIR_RC=1"));
            log.line(format_args!("B1_CLEANUP_ERR={err}"));
        }
    }
    if Path::new(NCM_GADGET_DIR).exists() {
        log.line(format_args!("B1_OLD_NCM_STILL_EXISTS=1"));
        log.line(format_args!(
            "B1_OLD_NCM_REMAINING={}",
            list_dir_names(NCM_GADGET_DIR)
        ));
    } else {
        log.line(format_args!("B1_OLD_NCM_STILL_EXISTS=0"));
    }

    match create_ncm_gadget_files() {
        Ok(()) => log.line(format_args!("B1_NCM_CREATE_RC=0")),
        Err(err) => {
            log.line(format_args!("B1_NCM_CREATE_RC=1"));
            log.line(format_args!("B1_NCM_CREATE_ERR={err}"));
        }
    }
    let rc = write_and_rc(NCM_UDC, "musb-hdrc.2.auto");
    log.line(format_args!("B1_NCM_BIND_RC={rc}"));
    log.line(format_args!("B1_UDC_VAL={}", read_trim(NCM_UDC)));
    log.line(format_args!("B1_UDC_STATE={}", read_trim(UDC_STATE_PATH)));

    let ifname = match gadget_ifname() {
        Ok(name) => name,
        Err(err) => {
            log.line(format_args!("B1_NCM_IFNAME_ERR={err}"));
            return Err(format!("invalid recovery gadget ifname: {err}"));
        }
    };
    log.line(format_args!("B1_NCM_IFNAME={ifname}"));
    configure_recovery_interface(&mut log, &ifname, "B1");
    log_ip_addr_show(&mut log, &ifname);
    log.line(format_args!("B1_READY_FOR_HOST=1"));

    match tcp_greeting(
        "192.168.51.2:19999",
        "RECOVERY_TCP_OK\n",
        Duration::from_secs(25),
    ) {
        Ok(()) => log.line(format_args!("B1_NC_STATUS=ok")),
        Err(err) => {
            log.line(format_args!("B1_NC_STATUS=err"));
            log.line(format_args!("B1_NC_ERR={err}"));
        }
    }
    log.line(format_args!("B1_NC_DONE=1"));
    log.line(format_args!(
        "B1_UDC_STATE_AFTER_HOST={}",
        read_trim(UDC_STATE_PATH)
    ));

    let rc = write_and_rc(NCM_UDC, "\n");
    log.line(format_args!("B1_NCM_UNBIND_RC={rc}"));
    let _ = fs::metadata(NCM_IFNAME);
    if let Ok(output) = busybox(&["ip", "addr", "flush", "dev", &ifname]) {
        log.line(format_args!("B1_CLEANUP_FLUSH_RC={}", output_rc(&output)));
    }
    if let Ok(output) = busybox(&["ip", "link", "set", &ifname, "down"]) {
        log.line(format_args!("B1_CLEANUP_DOWN_RC={}", output_rc(&output)));
    }

    let restore_rc = restore_catplay_diag(&mut log, "B1_CATPLAY_DIAG_RESTORE_RC");
    log.line(format_args!("B1_END uptime={}", read_trim("/proc/uptime")));
    if restore_rc != 0 {
        log.line(format_args!("B1_REBOOT_GUARD_STAYS_ARMED=1"));
        return Err(format!("failed to restore catplay_diag (rc={restore_rc})"));
    }
    guard.disarm(&mut log, "B1")?;
    Ok(())
}
