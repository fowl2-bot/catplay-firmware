//! Integration tests exercising `v851se-nand-preflight` CLI with pure-Rust
//! FDT fixtures (no committed binary DTBs).

use std::error::Error;
use std::path::PathBuf;
use std::process::Command;
use std::time::{SystemTime, UNIX_EPOCH};

use v851se_nand_preflight::FDT_MAGIC;

const FDT_BEGIN_NODE: u32 = 0x1;
const FDT_END_NODE: u32 = 0x2;
const FDT_PROP: u32 = 0x3;
const FDT_END: u32 = 0x9;

fn bin_path() -> &'static str {
    env!("CARGO_BIN_EXE_v851se-nand-preflight")
}

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
}

fn temp_file(tag: &str) -> PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    std::env::temp_dir().join(format!(
        "v851se-preflight-{tag}-{}-{nanos}",
        std::process::id()
    ))
}

struct DtbBuilder {
    strings: Vec<u8>,
    st: Vec<u8>,
}

impl DtbBuilder {
    fn new() -> Self {
        Self {
            strings: Vec::new(),
            st: Vec::new(),
        }
    }

    fn push_u32(&mut self, x: u32) {
        self.st.extend_from_slice(&x.to_be_bytes());
    }

    fn push_name(&mut self, name: &str) {
        self.st.extend_from_slice(name.as_bytes());
        self.st.push(0);
        while !self.st.len().is_multiple_of(4) {
            self.st.push(0);
        }
    }

    fn begin(&mut self, name: &str) {
        self.push_u32(FDT_BEGIN_NODE);
        self.push_name(name);
    }

    fn end(&mut self) {
        self.push_u32(FDT_END_NODE);
    }

    fn prop(&mut self, name: &str, val: &[u8]) {
        let off = self.strings.len() as u32;
        self.strings.extend_from_slice(name.as_bytes());
        self.strings.push(0);
        self.push_u32(FDT_PROP);
        self.push_u32(val.len() as u32);
        self.push_u32(off);
        self.st.extend_from_slice(val);
        while !self.st.len().is_multiple_of(4) {
            self.st.push(0);
        }
    }

    fn part(&mut self, lbl: &str, start: u32, size: u32, ro: bool) {
        self.begin(&format!("{lbl}@{start:x}"));
        let mut lb = lbl.as_bytes().to_vec();
        lb.push(0);
        self.prop("label", &lb);
        let mut reg = Vec::new();
        reg.extend_from_slice(&start.to_be_bytes());
        reg.extend_from_slice(&size.to_be_bytes());
        self.prop("reg", &reg);
        if ro {
            self.prop("read-only", b"");
        }
        self.end();
    }

    fn finish(mut self) -> Vec<u8> {
        self.push_u32(FDT_END);
        let off_struct = 40u32;
        let size_struct = self.st.len() as u32;
        let off_strings = off_struct + size_struct;
        let size_strings = self.strings.len() as u32;
        let totalsize = off_strings + size_strings;
        let mut hdr = Vec::with_capacity(totalsize as usize);
        for field in [
            FDT_MAGIC,
            totalsize,
            off_struct,
            off_strings,
            40u32,
            17u32,
            16u32,
            0u32,
            size_strings,
            size_struct,
        ] {
            hdr.extend_from_slice(&field.to_be_bytes());
        }
        hdr.extend_from_slice(&self.st);
        hdr.extend_from_slice(&self.strings);
        hdr
    }
}

fn build_fixture_dtb(spi_status: &[u8], uboot_size: u32) -> Vec<u8> {
    let mut b = DtbBuilder::new();
    b.begin("");
    b.begin("soc");
    b.begin("spi@4025000");
    b.prop("status", spi_status);
    b.begin("spi-nand@0");
    b.begin("partitions");
    b.prop("compatible", b"fixed-partitions\0");
    b.prop("#address-cells", &1u32.to_be_bytes());
    b.prop("#size-cells", &1u32.to_be_bytes());
    b.part("boot0", 0x0000_0000, 0x0010_0000, true);
    b.part("uboot", 0x0010_0000, uboot_size, true);
    if uboot_size == 0x0030_0000 {
        b.part("secure_storage", 0x0040_0000, 0x0010_0000, true);
        b.part("fit_a", 0x0050_0000, 0x0100_0000, false);
        b.part("fit_b", 0x0150_0000, 0x0100_0000, false);
        b.part("persist", 0x0250_0000, 0x05B0_0000, false);
    } else {
        b.part("rootfs", 0x0090_0000, 0x0100_0000, true);
        b.part("persist", 0x0190_0000, 0x0200_0000, false);
    }
    b.end();
    b.end();
    b.end();
    b.end();
    b.end();
    b.finish()
}

#[test]
fn cli_rejects_raw_dts_and_points_to_dtc() -> Result<(), Box<dyn Error>> {
    let dts = repo_root()
        .join("tools")
        .join("v851se-nand-bringup")
        .join("nand-image")
        .join("out")
        .join("board-nand-mtd.dts");
    let output = Command::new(bin_path()).arg(&dts).output()?;
    assert_eq!(output.status.code(), Some(2));
    let stderr = String::from_utf8(output.stderr)?;
    assert!(stderr.contains("dtc -I dts -O dtb"), "got: {stderr}");
    Ok(())
}

#[test]
fn cli_accepts_valid_dtb_and_reports_devid2_unverified() -> Result<(), Box<dyn Error>> {
    let p = temp_file("valid.dtb");
    std::fs::write(&p, build_fixture_dtb(b"okay\0", 0x0030_0000))?;
    let output = Command::new(bin_path()).arg(&p).arg("--json").output()?;
    let _ = std::fs::remove_file(&p);
    let stdout = String::from_utf8(output.stdout)?;
    assert_eq!(output.status.code(), Some(0), "stdout={stdout}");
    assert!(stdout.contains("\"ok\": true"));
    assert!(stdout.contains("\"devid2_verified\": false"));
    Ok(())
}

#[test]
fn cli_rejects_5842ffbb_overlap_dtb_with_json() -> Result<(), Box<dyn Error>> {
    let p = temp_file("5842ffbb.dtb");
    std::fs::write(&p, build_fixture_dtb(b"okay\0", 0x0080_0000))?;
    let output = Command::new(bin_path()).arg(&p).arg("--json").output()?;
    let _ = std::fs::remove_file(&p);
    assert_eq!(output.status.code(), Some(1));
    let stdout = String::from_utf8(output.stdout)?;
    assert!(stdout.contains("\"ok\": false"));
    assert!(stdout.contains("\"PROTECTED_OVERLAP\""));
    assert!(stdout.contains("secure_storage"));
    Ok(())
}

#[test]
fn cli_rejects_disabled_ancestor_dtb() -> Result<(), Box<dyn Error>> {
    let p = temp_file("disabled.dtb");
    std::fs::write(&p, build_fixture_dtb(b"disabled\0", 0x0030_0000))?;
    let output = Command::new(bin_path()).arg(&p).output()?;
    let _ = std::fs::remove_file(&p);
    assert_eq!(output.status.code(), Some(2));
    let stderr = String::from_utf8(output.stderr)?;
    assert!(stderr.contains("not enabled"), "stderr={stderr}");
    Ok(())
}

#[test]
fn cli_rejects_wrong_geometry_and_incomplete_config() -> Result<(), Box<dyn Error>> {
    let p = temp_file("geo.dtb");
    std::fs::write(&p, build_fixture_dtb(b"okay\0", 0x0030_0000))?;
    let out_bad = Command::new(bin_path())
        .arg(&p)
        .args(["--page-size", "4096", "--oob-size", "128", "--devid", "0x81"])
        .output()?;
    assert_eq!(out_bad.status.code(), Some(1));
    assert!(String::from_utf8(out_bad.stdout)?.contains("GEOMETRY_MISMATCH"));

    let empty_cfg = repo_root()
        .join("tools")
        .join("v851se-nand-preflight")
        .join("Cargo.toml");
    let out_inc = Command::new(bin_path())
        .arg(&p)
        .arg("--config")
        .arg(&empty_cfg)
        .output()?;
    let _ = std::fs::remove_file(&p);
    assert_eq!(out_inc.status.code(), Some(1));
    assert!(String::from_utf8(out_inc.stdout)?.contains("MISSING_GEOMETRY_KEY"));
    Ok(())
}
