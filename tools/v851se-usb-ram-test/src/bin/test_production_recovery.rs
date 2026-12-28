//! Production `RecoveryGadget` RAM/chroot proof entry point (#991).
//!
//! Calls the real public `RecoveryGadget::start_with_admission()` with
//! `SystemRecoveryUsbActions` after arming the same detached reboot guard as
//! the other Stage-N1 harness binaries. Intended to run inside a chroot of the
//! new Yocto rootfs on tmpfs with `/sys`, `/proc` and minimal `/dev` bound
//! (the rootfs supplies `/usr/sbin/udhcpd` and `/usr/bin/ip`/BusyBox).
//!
//! It does not run on NAND/persist and never writes flash. On failure/hang the
//! 120 s reboot guard restores installed Stage-N1 automatically.

use std::process::ExitCode;
use std::thread;
use std::time::Duration;

use carlinkit_otalib::boot::{
    boot_platform::RecoveryAdmission,
    recovery_gadget::{RecoveryGadget, RecoveryStartOutcome, SystemRecoveryUsbActions},
};
use v851se_usb_ram_test::device::{
    Logger, NCM_GADGET_DIR, NCM_UDC, REBOOT_GUARD_TIMEOUT_SECS, ROLE_PATH, UDC_STATE_PATH,
    arm_reboot_guard, busybox, cleanup_configfs_tree, gadget_ifname, log_ip_addr_show, read_trim,
    reboot_guard_cli, restore_catplay_diag_and_disarm, tcp_greeting, unbind_catplay_diag,
    unbind_ncm_udc_and_rc, which,
};

const RECOVERY_UDC: &str = "musb-hdrc.2.auto";
const RECOVERY_ROLE_STEM: &str = "4100000.usb";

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
    let mut log = Logger::create("/tmp/test_production_recovery.log")
        .map_err(|err| format!("failed to create /tmp/test_production_recovery.log: {err}"))?;

    log.line(format_args!("PROD_START uptime={}", read_trim("/proc/uptime")));
    log.line(format_args!("PROD_UNAME={}", read_trim("/proc/sys/kernel/osrelease")));
    log.line(format_args!("PROD_UDHCPD={}", which("udhcpd")));
    log.line(format_args!("PROD_DROPBEAR={}", which("dropbear")));
    log.line(format_args!("PROD_IP={}", which("ip")));
    log.line(format_args!("PROD_ROLE_BEFORE={}", read_trim(ROLE_PATH)));
    log.line(format_args!("PROD_UDC_STATE_BEFORE={}", read_trim(UDC_STATE_PATH)));

    let guard = arm_reboot_guard("/tmp/prod-recov-reboot.pid", REBOOT_GUARD_TIMEOUT_SECS)?;
    log.line(format_args!("PROD_REBOOT_GUARD_ARMED=1"));

    // Release Stage-N1's catplay_diag UDC before the production gadget binds.
    let _ = unbind_catplay_diag(&guard, &mut log, "PROD_CATPLAY_DIAG_UNBIND_RC");
    thread::sleep(Duration::from_secs(1));

    let admission = RecoveryAdmission::Allowed {
        udc: RECOVERY_UDC,
        role_switch: RECOVERY_ROLE_STEM,
    };
    let outcome = RecoveryGadget::start_with_admission(admission, &SystemRecoveryUsbActions);
    match outcome {
        RecoveryStartOutcome::Verified => log.line(format_args!("PROD_START_OUTCOME=Verified")),
        RecoveryStartOutcome::Failed(err) => {
            log.line(format_args!("PROD_START_OUTCOME=Failed:{err}"));
            return finish_cleanup(
                &mut log,
                guard,
                Err(format!("production RecoveryGadget failed: {err}")),
            );
        }
        RecoveryStartOutcome::Skipped(reason) => {
            log.line(format_args!("PROD_START_OUTCOME=Skipped:{reason:?}"));
            return finish_cleanup(
                &mut log,
                guard,
                Err(format!("production RecoveryGadget skipped: {reason:?}")),
            );
        }
    }

    log.line(format_args!("PROD_NCM_GADGET={}", std::path::Path::new(NCM_GADGET_DIR).exists()));
    log.line(format_args!("PROD_NCM_UDC_TARGET={}", read_trim(NCM_UDC)));
    log.line(format_args!("PROD_UDC_STATE_AFTER={}", read_trim(UDC_STATE_PATH)));
    log.line(format_args!("PROD_ROLE_AFTER={}", read_trim(ROLE_PATH)));
    let ifname = gadget_ifname()?;
    log.line(format_args!("PROD_NCM_IFNAME={ifname}"));
    log_ip_addr_show(&mut log, &ifname);

    // Allow the host to verify DHCP/network reachability (port 19996)
    // for the production RecoveryGadget start path. No boot diagnostic
    // window/magic-probe exists; runtime recovery is vendor request 0x99.
    log.line(format_args!("PROD_READY_FOR_HOST=1"));
    match tcp_greeting(
        "192.168.51.2:19996",
        "PRODUCTION_RECOVERY_OK\n",
        Duration::from_secs(25),
    ) {
        Ok(()) => log.line(format_args!("PROD_HOST_STATUS=ok")),
        Err(err) => {
            log.line(format_args!("PROD_HOST_STATUS=err"));
            log.line(format_args!("PROD_HOST_ERR={err}"));
        }
    }

    finish_cleanup(&mut log, guard, Ok(()))
}

fn finish_cleanup(
    log: &mut Logger,
    guard: v851se_usb_ram_test::device::RebootGuard,
    result: Result<(), String>,
) -> Result<(), String> {
    // Stop the production gadget/udhcpd, then restore Stage-N1 diagnostic USB.
    let udc_rc = unbind_ncm_udc_and_rc();
    log.line(format_args!("PROD_NCM_UNBIND_RC={udc_rc}"));
    match cleanup_configfs_tree() {
        Ok(()) => log.line(format_args!("PROD_NCM_CLEANUP_RC=0")),
        Err(err) => {
            log.line(format_args!("PROD_NCM_CLEANUP_RC=1"));
            log.line(format_args!("PROD_NCM_CLEANUP_ERR={err}"));
        }
    }
    let _ = busybox(&["killall", "udhcpd"]);
    let restore = restore_catplay_diag_and_disarm(
        log,
        "PROD_CATPLAY_DIAG_RESTORE_RC",
        guard,
        "PROD",
    );
    log.line(format_args!("PROD_END uptime={}", read_trim("/proc/uptime")));
    if let Err(err) = restore {
        return Err(format!("failed to restore catplay_diag: {err}"));
    }
    result
}
