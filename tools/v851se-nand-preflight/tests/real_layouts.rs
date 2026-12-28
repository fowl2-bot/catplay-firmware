//! Integration tests exercising `v851se-nand-preflight` against preserved
//! bring-up layouts and CLI invocations.

use std::error::Error;
use std::path::PathBuf;
use std::process::Command;

use v851se_nand_preflight::{parse_layout_bytes, validate_candidate, CandidateGeometry};

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
}

fn bin_path() -> &'static str {
    env!("CARGO_BIN_EXE_v851se-nand-preflight")
}

#[test]
fn rejects_preserved_5842ffbb_derived_dts() -> Result<(), Box<dyn Error>> {
    let path = repo_root()
        .join("tools")
        .join("v851se-991-artifacts")
        .join("direct-initrd-fit")
        .join("derived.dts");
    let bytes = std::fs::read(&path)?;
    let parts = parse_layout_bytes(&bytes)?;
    let report = validate_candidate(parts, CandidateGeometry::default(), false);
    assert!(!report.ok);
    assert!(report
        .violations
        .iter()
        .any(|v| v.code == "PROTECTED_OVERLAP" && v.message.contains("secure_storage")));
    assert!(report
        .violations
        .iter()
        .any(|v| v.code == "PARTITION_MISMATCH" && v.message.contains("uboot")));
    Ok(())
}

#[test]
fn cli_rejects_5842ffbb_derived_dts_with_json() -> Result<(), Box<dyn Error>> {
    let path = repo_root()
        .join("tools")
        .join("v851se-991-artifacts")
        .join("direct-initrd-fit")
        .join("derived.dts");
    let output = Command::new(bin_path()).arg(&path).arg("--json").output()?;
    assert_eq!(output.status.code(), Some(1));
    let stdout = String::from_utf8(output.stdout)?;
    assert!(stdout.contains("\"ok\": false"));
    assert!(stdout.contains("\"devid2_verified\": false"));
    assert!(stdout.contains("\"PROTECTED_OVERLAP\""));
    assert!(stdout.contains("secure_storage"));
    Ok(())
}

#[test]
fn cli_accepts_preserved_board_nand_mtd_dts() -> Result<(), Box<dyn Error>> {
    let path = repo_root()
        .join("tools")
        .join("v851se-nand-bringup")
        .join("nand-image")
        .join("out")
        .join("board-nand-mtd.dts");
    let output = Command::new(bin_path()).arg(&path).arg("--json").output()?;
    let stdout = String::from_utf8(output.stdout)?;
    assert_eq!(
        output.status.code(),
        Some(0),
        "expected board-nand-mtd.dts to pass, got stdout={stdout}"
    );
    assert!(stdout.contains("\"ok\": true"));
    assert!(stdout.contains("\"devid2_verified\": false"));
    Ok(())
}

#[test]
fn cli_rejects_wrong_page_size_on_valid_layout() -> Result<(), Box<dyn Error>> {
    let path = repo_root()
        .join("tools")
        .join("v851se-nand-bringup")
        .join("nand-image")
        .join("out")
        .join("board-nand-mtd.dts");
    let output = Command::new(bin_path())
        .arg(&path)
        .args([
            "--page-size",
            "4096",
            "--oob-size",
            "128",
            "--devid",
            "0x81",
        ])
        .output()?;
    assert_eq!(output.status.code(), Some(1));
    let stdout = String::from_utf8(output.stdout)?;
    assert!(stdout.contains("GEOMETRY_MISMATCH"));
    Ok(())
}

#[test]
fn cli_returns_exit_2_on_missing_file() -> Result<(), Box<dyn Error>> {
    let output = Command::new(bin_path())
        .arg("does-not-exist-991.dts")
        .output()?;
    assert_eq!(output.status.code(), Some(2));
    Ok(())
}

#[test]
fn cli_fails_on_incomplete_config() -> Result<(), Box<dyn Error>> {
    let dts = repo_root()
        .join("tools")
        .join("v851se-nand-bringup")
        .join("nand-image")
        .join("out")
        .join("board-nand-mtd.dts");
    let empty_cfg = repo_root()
        .join("tools")
        .join("v851se-nand-preflight")
        .join("Cargo.toml");
    let output = Command::new(bin_path())
        .arg(&dts)
        .arg("--config")
        .arg(&empty_cfg)
        .output()?;
    assert_eq!(output.status.code(), Some(1));
    let stdout = String::from_utf8(output.stdout)?;
    assert!(stdout.contains("MISSING_GEOMETRY_KEY"));
    Ok(())
}
