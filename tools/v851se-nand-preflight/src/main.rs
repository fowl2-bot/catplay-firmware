//! CLI entrypoint for the read-only V851SE F35SQA001G NAND preflight checker.

#![forbid(unsafe_code)]

use std::path::PathBuf;
use std::process::ExitCode;
use std::{env, fs};

use v851se_nand_preflight::{
    parse_dtb_partitions, parse_kconfig_geometry, parse_u64, report_to_json, validate_candidate,
    CandidateGeometry,
};

struct CliArgs {
    layout: PathBuf,
    config: Option<PathBuf>,
    overrides: CandidateGeometry,
    json: bool,
}

fn next_value(args: &mut impl Iterator<Item = String>, flag: &str) -> Result<String, String> {
    args.next()
        .ok_or_else(|| format!("missing value for {flag}"))
}

fn parse_args(args: impl IntoIterator<Item = String>) -> Result<CliArgs, String> {
    let mut iter = args.into_iter();
    let mut layout: Option<PathBuf> = None;
    let mut config: Option<PathBuf> = None;
    let mut overrides = CandidateGeometry::default();
    let mut json = false;

    while let Some(arg) = iter.next() {
        match arg.as_str() {
            "--config" => config = Some(PathBuf::from(next_value(&mut iter, "--config")?)),
            "--page-size" => {
                overrides.page_size = Some(
                    parse_u64(&next_value(&mut iter, "--page-size")?)
                        .map_err(|e| e.to_string())?,
                );
            }
            "--oob-size" => {
                overrides.oob_size = Some(
                    parse_u64(&next_value(&mut iter, "--oob-size")?)
                        .map_err(|e| e.to_string())?,
                );
            }
            "--pages-per-block" => {
                overrides.pages_per_block = Some(
                    parse_u64(&next_value(&mut iter, "--pages-per-block")?)
                        .map_err(|e| e.to_string())?,
                );
            }
            "--page-count" => {
                overrides.page_count = Some(
                    parse_u64(&next_value(&mut iter, "--page-count")?)
                        .map_err(|e| e.to_string())?,
                );
            }
            "--eraseblock-size" => {
                overrides.eraseblock_size = Some(
                    parse_u64(&next_value(&mut iter, "--eraseblock-size")?)
                        .map_err(|e| e.to_string())?,
                );
            }
            "--mfr" => {
                overrides.mfr = Some(
                    parse_u64(&next_value(&mut iter, "--mfr")?).map_err(|e| e.to_string())?,
                );
            }
            "--devid" => {
                overrides.devid = Some(
                    parse_u64(&next_value(&mut iter, "--devid")?).map_err(|e| e.to_string())?,
                );
            }
            "--devid2" => {
                overrides.devid2 = Some(
                    parse_u64(&next_value(&mut iter, "--devid2")?).map_err(|e| e.to_string())?,
                );
            }
            "--json" => json = true,
            "--help" | "-h" => {
                return Err(
                    "usage: v851se-nand-preflight <layout.dtb> [--config <defconfig>] \
                     [--page-size N] [--oob-size N] [--pages-per-block N] [--page-count N] \
                     [--eraseblock-size N] [--mfr N] [--devid N] [--devid2 N] [--json]\n\
                     (compile DTS first: dtc -I dts -O dtb -o <out.dtb> <in.dts>)"
                        .to_string(),
                );
            }
            other if other.starts_with('-') => {
                return Err(format!("unknown flag: {other}"));
            }
            positional => {
                if layout.is_some() {
                    return Err(format!("unexpected extra positional argument: {positional}"));
                }
                layout = Some(PathBuf::from(positional));
            }
        }
    }

    let Some(layout) = layout else {
        return Err("missing required <layout.dtb> argument".to_string());
    };
    Ok(CliArgs {
        layout,
        config,
        overrides,
        json,
    })
}

fn run() -> Result<bool, String> {
    let cli = parse_args(env::args().skip(1))?;
    let raw_layout = fs::read(&cli.layout)
        .map_err(|e| format!("failed to read {}: {e}", cli.layout.display()))?;
    let parts = parse_dtb_partitions(&raw_layout)
        .map_err(|e| format!("failed to parse {}: {e}", cli.layout.display()))?;

    let require_complete_geometry = cli.config.is_some();
    let base_geo = match &cli.config {
        Some(path) => {
            let text = fs::read_to_string(path)
                .map_err(|e| format!("failed to read {}: {e}", path.display()))?;
            parse_kconfig_geometry(&text)
                .map_err(|e| format!("failed to parse {}: {e}", path.display()))?
        }
        None => CandidateGeometry::default(),
    };
    let geo = base_geo.with_overrides(cli.overrides);
    let report = validate_candidate(parts, geo, require_complete_geometry);

    if cli.json {
        println!(
            "{}",
            report_to_json(&report, &cli.layout.display().to_string())
        );
    } else if report.ok {
        println!("PREFLIGHT PASS: {}", cli.layout.display());
        println!(
            "  checked {} partitions against FIXED_PARTITIONS \
             (boot0/uboot/secure_storage RO, 128 MiB, 2048+64 B pages, 128 KiB blocks)",
            report.partitions.len()
        );
        for note in &report.notes {
            println!("  NOTE: {note}");
        }
    } else {
        println!("PREFLIGHT FAIL: {}", cli.layout.display());
        for v in &report.violations {
            println!("  ERROR [{}]: {}", v.code, v.message);
        }
        for note in &report.notes {
            println!("  NOTE: {note}");
        }
    }

    Ok(report.ok)
}

fn main() -> ExitCode {
    match run() {
        Ok(true) => ExitCode::SUCCESS,
        Ok(false) => ExitCode::from(1),
        Err(msg) => {
            eprintln!("error: {msg}");
            ExitCode::from(2)
        }
    }
}
