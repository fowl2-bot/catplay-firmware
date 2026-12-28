//! CLI entrypoint for the build-time V851SE boot memory overlap assertion.

#![forbid(unsafe_code)]

use std::process::ExitCode;
use std::{env, fs, path::PathBuf};

use v851se_nand_preflight::boot_mem::{
    boot_memory_report_to_json, check_boot_memory, parse_system_map, phys_kernel_end,
    BootMemoryInput, V851SE_REV4_CANONICAL,
};
use v851se_nand_preflight::parse_u64;

fn next_val(iter: &mut impl Iterator<Item = String>, flag: &str) -> Result<String, String> {
    iter.next()
        .ok_or_else(|| format!("missing value for {flag}"))
}

fn parse_num(iter: &mut impl Iterator<Item = String>, flag: &str) -> Result<u64, String> {
    let raw = next_val(iter, flag)?;
    parse_u64(&raw).map_err(|e| format!("{flag}: {e}"))
}

fn run() -> Result<bool, String> {
    let mut cfg: BootMemoryInput = V851SE_REV4_CANONICAL;
    let mut system_map: Option<PathBuf> = None;
    let mut explicit_kernel_end: Option<u64> = None;
    let mut json = false;

    let mut iter = env::args().skip(1);
    while let Some(arg) = iter.next() {
        match arg.as_str() {
            "--dram-base" => cfg.dram_base = parse_num(&mut iter, "--dram-base")?,
            "--dram-size" => cfg.dram_size = parse_num(&mut iter, "--dram-size")?,
            "--kernel-load" => cfg.kernel_load = parse_num(&mut iter, "--kernel-load")?,
            "--kernel-image-size" => {
                cfg.kernel_image_size = parse_num(&mut iter, "--kernel-image-size")?
            }
            "--kernel-end" => explicit_kernel_end = Some(parse_num(&mut iter, "--kernel-end")?),
            "--system-map" => system_map = Some(PathBuf::from(next_val(&mut iter, "--system-map")?)),
            "--zimage-size" => cfg.zimage_size = parse_num(&mut iter, "--zimage-size")?,
            "--zimage-reloc-pad" => {
                cfg.zimage_reloc_pad = parse_num(&mut iter, "--zimage-reloc-pad")?
            }
            "--ramdisk-size" => cfg.ramdisk_size = parse_num(&mut iter, "--ramdisk-size")?,
            "--fdt-size" => cfg.fdt_size = parse_num(&mut iter, "--fdt-size")?,
            "--fdt-pad" => cfg.fdt_pad = parse_num(&mut iter, "--fdt-pad")?,
            "--fdt-load" => cfg.fdt_load = parse_num(&mut iter, "--fdt-load")?,
            "--arena-start" => cfg.arena_start = parse_num(&mut iter, "--arena-start")?,
            "--arena-size" => cfg.arena_size = parse_num(&mut iter, "--arena-size")?,
            "--fit-size" => cfg.fit_size = parse_num(&mut iter, "--fit-size")?,
            "--initrd-high" => cfg.initrd_high = parse_num(&mut iter, "--initrd-high")?,
            "--fdt-high" => cfg.fdt_high = parse_num(&mut iter, "--fdt-high")?,
            "--bootm-low" => cfg.bootm_low = parse_num(&mut iter, "--bootm-low")?,
            "--bootm-size" => cfg.bootm_size = parse_num(&mut iter, "--bootm-size")?,
            "--uboot-low" => cfg.uboot_low_override = Some(parse_num(&mut iter, "--uboot-low")?),
            "--uboot-stack-size" => {
                cfg.uboot_stack_size = parse_num(&mut iter, "--uboot-stack-size")?
            }
            "--uboot-malloc-len" => {
                cfg.uboot_malloc_len = parse_num(&mut iter, "--uboot-malloc-len")?
            }
            "--uboot-mon-len" => cfg.uboot_mon_len = parse_num(&mut iter, "--uboot-mon-len")?,
            "--cma-size" => cfg.cma_size = parse_num(&mut iter, "--cma-size")?,
            "--json" => json = true,
            "--help" | "-h" => {
                return Err(
                    "usage: v851se-boot-mem-check [--system-map <path> | --kernel-end <addr>] \
                     [--kernel-load ADDR] [--kernel-image-size N] [--zimage-size N] \
                     [--ramdisk-size N] [--fdt-size N] [--fdt-pad N] [--fdt-load ADDR] \
                     [--arena-start ADDR] [--arena-size N] [--fit-size N] \
                     [--initrd-high ADDR] [--fdt-high ADDR] [--bootm-low ADDR] \
                     [--bootm-size N] [--uboot-low ADDR | --uboot-stack-size N \
                     --uboot-malloc-len N --uboot-mon-len N] [--cma-size N] [--json]"
                        .to_string(),
                );
            }
            other => return Err(format!("unknown argument: {other}")),
        }
    }

    if let Some(path) = system_map {
        let text = fs::read_to_string(&path)
            .map_err(|e| format!("failed to read {}: {e}", path.display()))?;
        let addrs = parse_system_map(&text)?;
        cfg.kernel_end = phys_kernel_end(&addrs, cfg.kernel_load)?;
    } else if let Some(end) = explicit_kernel_end {
        cfg.kernel_end = end;
    }

    let report = check_boot_memory(&cfg);
    if json {
        println!("{}", boot_memory_report_to_json(&report));
    } else if report.ok {
        println!("BOOT-MEM CHECK PASS");
        for r in &report.fdt_first_ranges {
            println!("  {r}");
        }
        println!(
            "  headroom: fit_arena={:?} zimage_to_initrd={:?} arena_to_fdt_load={:?} fdt_load_to_uboot={:?} initrd_to_cma={:?}",
            report.headroom.fit_arena_bytes,
            report.headroom.zimage_to_initrd_bytes,
            report.headroom.arena_to_fdt_load_bytes,
            report.headroom.fdt_load_to_uboot_bytes,
            report.headroom.initrd_to_cma_bytes,
        );
    } else {
        println!("BOOT-MEM CHECK FAIL ({} violation(s))", report.violations.len());
        for v in &report.violations {
            println!("  ERROR [{}/{}]: {}", v.phase, v.code, v.message);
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
