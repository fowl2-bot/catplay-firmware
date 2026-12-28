//! CLI entry point for `v851se-bench`.

use std::env;
use std::io::{self, Write};
use std::path::PathBuf;
use std::process::ExitCode;
use std::time::Duration;

use v851se_bench::pins::{
    DEFAULT_BOOT_DIR, DEFAULT_XFEL_PATH, STAGE_ARCHIVE_NAME, STAGE_POST_SEND_SETTLE_SECS,
};
use v851se_bench::runner::{execute_smoke, format_dry_run, BenchTransports, RunConfig};
use v851se_bench::signals::install_signal_handlers;
use v851se_bench::transport::{
    RealFelTransport, RealHostOps, RealSerialTransport, RealStageSender,
};

struct CliArgs {
    dry_run: bool,
    xfel_path: PathBuf,
    boot_dir: PathBuf,
    stage_archive: PathBuf,
    out_dir: Option<PathBuf>,
    stage_post_send_settle: Duration,
}

fn usage() -> &'static str {
    "Usage: v851se-bench --out-dir <DIR> --stage-archive <PATH> [OPTIONS]

Runs the approved #991 RAM-only app-smoke rev2 (Phase A only) on jlap-build.
Must run as root (e.g., via systemd-run) unless --dry-run is set.
Phase B ('run B') is not supported.

Options:
  --dry-run                    Print exact action plan without touching any device
  --out-dir <DIR>              New output directory for transcripts/readbacks (required unless --dry-run)
  --stage-archive <PATH>       Path to c2a-app-smoke-stage.tgz (required unless --dry-run)
  --boot-dir <DIR>             Directory containing spl.readback, proper.readback, fit.readback
                               (default: /home/fowl/cedrus-835-compile/live-guard-iova-889-chatgpt-6b19417b-boot)
  --xfel-path <PATH>           Path to pinned xfel binary
                               (default: /home/fowl/cedrus-835-compile/xfel-pinned/xfel)
  --stage-settle-secs <N>      Bounded wait after TCP peer EOF before step 3 (default: 5, max: 30)
  -h, --help                   Show this help text
"
}

fn parse_args() -> Result<Option<CliArgs>, String> {
    let mut args = env::args_os().skip(1);
    let mut dry_run = false;
    let mut xfel_path = PathBuf::from(DEFAULT_XFEL_PATH);
    let mut boot_dir = PathBuf::from(DEFAULT_BOOT_DIR);
    let mut stage_archive: Option<PathBuf> = None;
    let mut out_dir: Option<PathBuf> = None;
    let mut settle_secs = STAGE_POST_SEND_SETTLE_SECS;

    let next_val = |flag: &str, iter: &mut std::iter::Skip<env::ArgsOs>| {
        iter.next()
            .ok_or_else(|| format!("missing value for {flag}"))
    };

    while let Some(arg) = args.next() {
        match arg.to_string_lossy().as_ref() {
            "-h" | "--help" => return Ok(None),
            "--dry-run" => dry_run = true,
            "--out-dir" => out_dir = Some(PathBuf::from(next_val("--out-dir", &mut args)?)),
            "--stage-archive" => {
                stage_archive = Some(PathBuf::from(next_val("--stage-archive", &mut args)?));
            }
            "--boot-dir" => boot_dir = PathBuf::from(next_val("--boot-dir", &mut args)?),
            "--xfel-path" => xfel_path = PathBuf::from(next_val("--xfel-path", &mut args)?),
            "--stage-settle-secs" => {
                let raw = next_val("--stage-settle-secs", &mut args)?;
                let parsed: u64 = raw
                    .to_string_lossy()
                    .parse()
                    .map_err(|e| format!("invalid --stage-settle-secs value: {e}"))?;
                if parsed > 30 {
                    return Err("--stage-settle-secs must be <= 30".to_owned());
                }
                settle_secs = parsed;
            }
            other => {
                if other.eq_ignore_ascii_case("B")
                    || other.contains("phase-b")
                    || other.contains("run-b")
                {
                    return Err(
                        "Phase B ('run B') is explicitly not implemented by this runner".to_owned(),
                    );
                }
                return Err(format!("unknown argument: {other}"));
            }
        }
    }

    if !dry_run {
        if out_dir.is_none() {
            return Err("--out-dir is required unless --dry-run is set".to_owned());
        }
        if stage_archive.is_none() {
            return Err("--stage-archive is required unless --dry-run is set".to_owned());
        }
    }

    let stage_archive = stage_archive.unwrap_or_else(|| PathBuf::from(STAGE_ARCHIVE_NAME));

    Ok(Some(CliArgs {
        dry_run,
        xfel_path,
        boot_dir,
        stage_archive,
        out_dir,
        stage_post_send_settle: Duration::from_secs(settle_secs),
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

    let cfg = RunConfig {
        xfel_path: parsed.xfel_path,
        boot_dir: parsed.boot_dir,
        stage_archive: parsed.stage_archive,
        out_dir: parsed
            .out_dir
            .unwrap_or_else(|| PathBuf::from("<out-dir>")),
        stage_post_send_settle: parsed.stage_post_send_settle,
    };

    if parsed.dry_run {
        let plan = format_dry_run(&cfg);
        let _ = io::stdout().write_all(plan.as_bytes());
        return ExitCode::SUCCESS;
    }

    // Require root directly instead of wrapping child commands in sudo:
    // eliminates sudo child-orphaning and root:root umask readability hazards.
    // SAFETY: geteuid has no preconditions or side effects.
    if unsafe { libc::geteuid() } != 0 {
        let _ = writeln!(
            io::stderr(),
            "error: must run as root (e.g. via systemd-run) when not using --dry-run"
        );
        return ExitCode::from(1);
    }

    if let Err(e) = install_signal_handlers() {
        let _ = writeln!(io::stderr(), "error: failed to install signal handlers: {e}");
        return ExitCode::from(1);
    }

    let mut serial = RealSerialTransport;
    let mut fel = RealFelTransport;
    let mut host = RealHostOps;
    let mut stage_sender = RealStageSender;
    let mut transports = BenchTransports {
        serial: &mut serial,
        fel: &mut fel,
        host: &mut host,
        stage_sender: &mut stage_sender,
    };

    let outcome = execute_smoke(&cfg, &mut transports);
    if let Some(ref e) = outcome.error {
        let _ = writeln!(io::stderr(), "error: {e}");
    }
    if let Some(ref p) = outcome.phase_a {
        let _ = writeln!(
            io::stdout(),
            "phase_a_passed={} smoke_rc={:?} alive_full_window={}",
            p.passed,
            p.smoke_rc,
            p.alive_full_window
        );
    }
    if outcome.recovery_attempted {
        if outcome.recovery_verified {
            let _ = writeln!(io::stdout(), "STAGE_N1_RECOVERY_VERIFIED");
        } else {
            let _ = writeln!(
                io::stderr(),
                "RECOVERY_FAILED: {} (keep leases and report!)",
                outcome.recovery_error.as_deref().unwrap_or("unknown")
            );
        }
    }

    let code = outcome.exit_code().clamp(0, 255) as u8;
    ExitCode::from(code)
}
