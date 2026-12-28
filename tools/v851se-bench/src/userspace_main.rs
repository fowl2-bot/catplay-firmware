//! CLI entry point for `v851se-userspace-bench`.
//!
//! Runs the current image's safe userspace subset from a tmpfs + chroot on the
//! already-running Stage-N1 kernel. It stages the deployed base rootfs archive
//! and overlays the compiled current-pin `catplay_c2a` plus `g_iphone` modules.
//! Never enters FEL, initiates a normal reboot, touches NAND/MTD/UBI or `/persist`, loads modules,
//! or writes the USB gadget.

use std::env;
use std::io::{self, Write};
use std::path::PathBuf;
use std::process::ExitCode;

use v851se_bench::signals::install_signal_handlers;
use v851se_bench::transport::{RealHostOps, RealSerialTransport, RealStageSender};
use v851se_bench::userspace::{
    execute_userspace, format_dry_run, UserspaceConfig, UserspaceTransports, DEFAULT_WINDOW_SECS,
    MAX_WINDOW_SECS, MIN_WINDOW_SECS, ROOTFS_ARCHIVE_DEFAULT_PATH, TRUST_MODEL_NOTICE,
};

struct CliArgs {
    dry_run: bool,
    rootfs_archive: PathBuf,
    overlay_dir: Option<PathBuf>,
    out_dir: Option<PathBuf>,
    window_secs: u64,
}

fn usage() -> &'static str {
    "Usage: v851se-userspace-bench --out-dir <DIR> [OPTIONS]

Runs the current image's safe userspace subset (base rootfs + current-pin
catplay/module overlay, rooted in tmpfs + chroot) on the already-running
Stage-N1 7.2.13-c2a system. Does not enter FEL, initiate a normal reboot, touch NAND/MTD/UBI or
/persist, load modules, or change the USB gadget.

THREAT MODEL: TRUSTED-CODE execution in a chroot, NOT containment/sandbox.
catplay runs as root in the initial user namespace with full capabilities;
only run our own reviewed/pinned code. An always-armed device-side deadman
(setsid, ~75s lease) kills receivers/chroot processes and unmounts with
retries if the host dies; reboot to NAND Stage-N1 is only the last resort if
unmount still fails.

Must run as root via: sudo systemd-run --unit=v851se-userspace-991
--property=Type=oneshot --wait --pipe <this-binary> --out-dir <DIR> ...
unless --dry-run is set. Device wire lines include the l3b_init 'SH ' prefix.

Options:
  --dry-run                    Print exact action plan without touching any device
  --out-dir <DIR>              New output directory for transcripts/readbacks (required unless --dry-run)
  --rootfs-archive <PATH>      Path to the deployed base rootfs tar.gz
                               (default: the pinned 20261228063311 archive on jlap-build)
  --overlay-dir <DIR>          Directory holding the 6 current-pin overlay files by
                               basename (catplay_c2a, g_iphone.ko, iap2_*.ko); default
                               reads the compiled #944 outputs on jlap-build
  --window-secs <N>            App observation window, 5..=25 seconds (default: 12)
  -h, --help                   Show this help text
"
}

fn parse_args() -> Result<Option<CliArgs>, String> {
    let mut args = env::args_os().skip(1);
    let mut dry_run = false;
    let mut rootfs_archive = PathBuf::from(ROOTFS_ARCHIVE_DEFAULT_PATH);
    let mut overlay_dir: Option<PathBuf> = None;
    let mut out_dir: Option<PathBuf> = None;
    let mut window_secs = DEFAULT_WINDOW_SECS;

    let next_val = |flag: &str, iter: &mut std::iter::Skip<env::ArgsOs>| {
        iter.next()
            .ok_or_else(|| format!("missing value for {flag}"))
    };

    while let Some(arg) = args.next() {
        match arg.to_string_lossy().as_ref() {
            "-h" | "--help" => return Ok(None),
            "--dry-run" => dry_run = true,
            "--out-dir" => out_dir = Some(PathBuf::from(next_val("--out-dir", &mut args)?)),
            "--rootfs-archive" => {
                rootfs_archive = PathBuf::from(next_val("--rootfs-archive", &mut args)?);
            }
            "--overlay-dir" => {
                overlay_dir = Some(PathBuf::from(next_val("--overlay-dir", &mut args)?));
            }
            "--window-secs" => {
                let raw = next_val("--window-secs", &mut args)?;
                let parsed: u64 = raw
                    .to_string_lossy()
                    .parse()
                    .map_err(|e| format!("invalid --window-secs value: {e}"))?;
                if !(MIN_WINDOW_SECS..=MAX_WINDOW_SECS).contains(&parsed) {
                    return Err(format!(
                        "--window-secs must be between {MIN_WINDOW_SECS} and {MAX_WINDOW_SECS}"
                    ));
                }
                window_secs = parsed;
            }
            other => return Err(format!("unknown argument: {other}")),
        }
    }

    if !dry_run && out_dir.is_none() {
        return Err("--out-dir is required unless --dry-run is set".to_owned());
    }

    Ok(Some(CliArgs {
        dry_run,
        rootfs_archive,
        overlay_dir,
        out_dir,
        window_secs,
    }))
}

fn main() -> ExitCode {
    let parsed = match parse_args() {
        Ok(Some(a)) => a,
        Ok(None) => {
            let _ = io::stdout().write_all(usage().as_bytes());
            return ExitCode::SUCCESS;
        }
        Err(msg) => {
            let _ = writeln!(io::stderr(), "error: {msg}\n\n{}", usage());
            return ExitCode::from(2);
        }
    };

    let cfg = UserspaceConfig {
        rootfs_archive: parsed.rootfs_archive,
        overlay_dir: parsed.overlay_dir,
        out_dir: parsed.out_dir.unwrap_or_else(|| PathBuf::from("<out-dir>")),
        window_secs: parsed.window_secs,
    };
    if let Err(msg) = cfg.validate() {
        let _ = writeln!(io::stderr(), "error: {msg}");
        return ExitCode::from(2);
    }

    if parsed.dry_run {
        let plan = format_dry_run(&cfg);
        let _ = io::stdout().write_all(plan.as_bytes());
        return ExitCode::SUCCESS;
    }

    // SAFETY: geteuid has no preconditions or side effects.
    if unsafe { libc::geteuid() } != 0 {
        let _ = writeln!(
            io::stderr(),
            "error: must run as root (e.g. via systemd-run) when not using --dry-run"
        );
        return ExitCode::from(1);
    }

    if let Err(e) = install_signal_handlers() {
        let _ = writeln!(
            io::stderr(),
            "error: failed to install signal handlers: {e}"
        );
        return ExitCode::from(1);
    }

    let _ = writeln!(io::stdout(), "{TRUST_MODEL_NOTICE}");

    let mut serial = RealSerialTransport;
    let mut host = RealHostOps;
    let mut stage_sender = RealStageSender;
    let mut transports = UserspaceTransports {
        serial: &mut serial,
        host: &mut host,
        stage_sender: &mut stage_sender,
    };

    let outcome = execute_userspace(&cfg, &mut transports);
    if let Some(ref e) = outcome.error {
        let _ = writeln!(io::stderr(), "error: {e}");
    }
    if let Some(ref r) = outcome.report {
        let _ = writeln!(
            io::stdout(),
            "userspace_passed={} init_rc={:?} alive_full_window={} killed={} min_mem_kb={:?} max_vm_rss_kb={:?} max_vm_hwm_kb={:?} max_threads={:?}",
            r.passed,
            r.init_rc,
            r.app_alive_full_window,
            r.killed,
            r.min_mem_kb,
            r.max_vm_rss_kb,
            r.max_vm_hwm_kb,
            r.max_threads
        );
        for failure in &r.failures {
            let _ = writeln!(io::stderr(), "phase_failure: {failure}");
        }
    }
    if outcome.cleanup_attempted {
        if outcome.cleanup_verified {
            let _ = writeln!(io::stdout(), "CLEANUP_VERIFIED");
        } else {
            let _ = writeln!(
                io::stderr(),
                "CLEANUP_FAILED: {}",
                outcome.cleanup_error.as_deref().unwrap_or("unknown")
            );
        }
    }
    match outcome.status_unchanged {
        Some(true) => {
            let _ = writeln!(io::stdout(), "STAGE_N1_UNCHANGED");
        }
        Some(false) => {
            let _ = writeln!(io::stderr(), "STAGE_N1_STATUS_CHANGED");
        }
        None => {}
    }
    if outcome.deadman_armed_after {
        let _ = writeln!(
            io::stderr(),
            "DEADMAN_STILL_ARMED: mount-gone was not confirmed; device deadman will clean up"
        );
    } else if outcome.cleanup_attempted {
        let _ = writeln!(io::stdout(), "DEADMAN_DISARMED_AFTER_MOUNT_GONE");
    }

    let code = outcome.exit_code().clamp(0, 255) as u8;
    ExitCode::from(code)
}
