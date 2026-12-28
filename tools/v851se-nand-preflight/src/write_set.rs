//! Host-side proof and write-plan generation for the V851SE #991 write set.
//!
//! This module never talks to hardware. It parses the compiled U-Boot proper
//! FIT and the Linux FIT, checks that the SPL contract is met by the FIT and
//! the resolved SPL config/binary, checks the persisted UBI container basics,
//! and can emit a guarded bad-block-aware write plan that never touches
//! `secure_storage` (`mtd2`, blocks 32..=39).

use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write as _;
use std::fs;
use std::path::Path;

use crate::{
    FIXED_PARTITIONS, PartitionRange, DEVICE_SIZE, ERASEBLOCK_SIZE, PAGE_SIZE, SECURE_STORAGE_RANGE,
    TOTAL_BLOCKS,
};

const FDT_BEGIN_NODE: u32 = 0x1;
const FDT_END_NODE: u32 = 0x2;
const FDT_PROP: u32 = 0x3;
const FDT_NOP: u32 = 0x4;
const FDT_END: u32 = 0x9;
const MAX_FDT_DEPTH: usize = 64;
const MAX_FIT_SIZE: usize = 16 * 1024 * 1024;
const MTD5_STAGE_N1: &str = "ubi";
const MTD5_YOCTO: &str = "persist";
const BOOT0_FIXED_BYTES: u64 = 0x0010_0000;
const BOOT0_SLOTS: usize = 8;
const FIT_ARENA_START: u64 = 0x4200_0000;
const FIT_ARENA_SIZE: u64 = 0x0100_0000;
const FIT_FDT_LOAD: u64 = 0x4300_0000;
const UBI_EC_HDR_MAGIC: u32 = 0x5542_4923;
const UBI_VID_HDR_MAGIC: u32 = 0x5542_4921;
const UBI_LAYOUT_VOLUME_ID: u32 = 0x7FFF_EFFF;
const UBI_LAYOUT_VOLUME_COMPAT: u8 = 5;
const UBI_VTBL_RECORD_SIZE: usize = 172;
const UBI_VTBL_RECORD_CRC_LEN: usize = 168;
const UBI_VTBL_MAX_RECORDS: usize = 128;
const UBI_AUTORESIZE_FLAG: u8 = 0x01;

const SPL_REQUIRED_CONFIG: &[&str] = &[
    "CONFIG_SPL_LOAD_FIT=y",
    "CONFIG_SPL_FIT_HASH_VERIFY=y",
    "CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES=y",
    "CONFIG_SPL_CRC32=y",
    "# CONFIG_SPL_RAW_IMAGE_SUPPORT is not set",
    "# CONFIG_SPL_LEGACY_IMAGE_FORMAT is not set",
    "CONFIG_SPL_SUNXI_SPI_NAND=y",
    "CONFIG_SPL_SUNXI_SPI_NAND_MFR=0xcd",
    "CONFIG_SPL_SUNXI_SPI_NAND_DEVID=0x71",
    "CONFIG_SPL_SUNXI_SPI_NAND_DEVID2=0x71",
    "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=2048",
    "CONFIG_SPL_SUNXI_SPI_NAND_OOB_SIZE=64",
    "CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK=64",
    "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_COUNT=65536",
    "CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK=8",
    "CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT=24",
    "CONFIG_SPL_SUNXI_SPI_NAND_IMAGE_OFFSET=0x0",
    "CONFIG_SPL_SUNXI_SPI_NAND_ECC_MASK=0x20",
    "CONFIG_SPL_SUNXI_SPI_NAND_ECC_UNCORRECTABLE=0x20",
    "CONFIG_SUNXI_FEL_RECOVERY=y",
    "CONFIG_SUNXI_AB_FIT_BOOT=y",
    "CONFIG_SUNXI_AB_BOOT_FEL_GUARD=y",
    "CONFIG_WATCHDOG_AUTOSTART=y",
];

const UBOOT_REQUIRED_STRINGS: &[&str] = &[
    "catplay_ab_boot",
    "AB: all FIT slots failed; entering FEL recovery\n",
];

static CRC32_TABLE: [u32; 256] = make_crc32_table();

const fn make_crc32_table() -> [u32; 256] {
    let mut table = [0u32; 256];
    let mut i = 0usize;
    while i < 256 {
        let mut c = i as u32;
        let mut k = 0;
        while k < 8 {
            let mask = (c & 1).wrapping_neg();
            c = (c >> 1) ^ (0xedb8_8320 & mask);
            k += 1;
        }
        table[i] = c;
        i += 1;
    }
    table
}

/// Standard IEEE CRC-32 (same as zlib.crc32) over `data`.
pub fn crc32(data: &[u8]) -> u32 {
    let mut crc = 0xffff_ffffu32;
    for &byte in data {
        let idx = ((crc ^ u32::from(byte)) & 0xff) as usize;
        crc = (crc >> 8) ^ CRC32_TABLE[idx];
    }
    !crc
}

fn sha256(data: &[u8]) -> [u8; 32] {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4,
        0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe,
        0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f,
        0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
        0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
        0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
        0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116,
        0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
        0xc67178f2,
    ];
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
        0x5be0cd19,
    ];
    let bit_len = (data.len() as u64).wrapping_mul(8);
    let mut padded = Vec::with_capacity(data.len() + 72);
    padded.extend_from_slice(data);
    padded.push(0x80);
    while padded.len() % 64 != 56 {
        padded.push(0);
    }
    padded.extend_from_slice(&bit_len.to_be_bytes());
    for chunk in padded.chunks(64) {
        let mut w = [0u32; 64];
        for (i, word) in w.iter_mut().take(16).enumerate() {
            let off = i * 4;
            *word = u32::from_be_bytes([
                chunk[off],
                chunk[off + 1],
                chunk[off + 2],
                chunk[off + 3],
            ]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = h;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let t1 = hh
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(t1);
            d = c;
            c = b;
            b = a;
            a = t1.wrapping_add(t2);
        }
        h[0] = h[0].wrapping_add(a);
        h[1] = h[1].wrapping_add(b);
        h[2] = h[2].wrapping_add(c);
        h[3] = h[3].wrapping_add(d);
        h[4] = h[4].wrapping_add(e);
        h[5] = h[5].wrapping_add(f);
        h[6] = h[6].wrapping_add(g);
        h[7] = h[7].wrapping_add(hh);
    }
    let mut out = [0u8; 32];
    for (i, word) in h.iter().enumerate() {
        out[i * 4..i * 4 + 4].copy_from_slice(&word.to_be_bytes());
    }
    out
}

fn hex(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(bytes.len() * 2);
    for byte in bytes {
        let _ = write!(&mut out, "{byte:02x}");
    }
    out
}

fn sha256_hex(data: &[u8]) -> String {
    hex(&sha256(data))
}

fn json_escape(input: &str) -> String {
    let mut out = String::with_capacity(input.len() + 2);
    for ch in input.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c.is_control() => {
                let _ = write!(&mut out, "\\u{:04x}", c as u32);
            }
            c => out.push(c),
        }
    }
    out
}

fn json_str(input: &str) -> String {
    format!("\"{}\"", json_escape(input))
}

#[derive(Debug, Clone)]
struct FitNode {
    name: String,
    props: BTreeMap<String, Vec<u8>>,
    children: Vec<FitNode>,
}

impl FitNode {
    fn prop(&self, name: &str) -> Option<&[u8]> {
        self.props.get(name).map(Vec::as_slice)
    }

    fn child(&self, name: &str) -> Option<&FitNode> {
        self.children.iter().find(|child| child.name == name)
    }

    fn prop_str(&self, name: &str) -> Result<Option<&str>, String> {
        let Some(raw) = self.prop(name) else {
            return Ok(None);
        };
        let body = raw
            .strip_suffix(&[0])
            .ok_or_else(|| format!("node {:?} property {name:?} is not NUL terminated", self.name))?;
        if body.contains(&0) {
            return Err(format!(
                "node {:?} property {name:?} contains an interior NUL",
                self.name
            ));
        }
        let s = std::str::from_utf8(body)
            .map_err(|e| format!("node {:?} property {name:?} is not UTF-8: {e}", self.name))?;
        Ok(Some(s))
    }

    fn prop_string_list(&self, name: &str) -> Result<Vec<&str>, String> {
        let Some(raw) = self.prop(name) else {
            return Ok(Vec::new());
        };
        if raw.last().copied() != Some(0) {
            return Err(format!(
                "node {:?} string list {name:?} is not NUL terminated",
                self.name
            ));
        }
        let mut out = Vec::new();
        for part in raw.split(|b| *b == 0) {
            if part.is_empty() {
                continue;
            }
            out.push(
                std::str::from_utf8(part)
                    .map_err(|e| format!("node {:?} property {name:?}: {e}", self.name))?,
            );
        }
        Ok(out)
    }

    fn prop_u32(&self, name: &str) -> Result<Option<u32>, String> {
        let Some(raw) = self.prop(name) else {
            return Ok(None);
        };
        if raw.len() != 4 {
            return Err(format!(
                "node {:?} property {name:?} must be one 32-bit cell, got {} bytes",
                self.name,
                raw.len()
            ));
        }
        Ok(Some(u32::from_be_bytes([raw[0], raw[1], raw[2], raw[3]])))
    }
}

fn read_be_u32(data: &[u8], off: usize) -> Result<u32, String> {
    let end = off
        .checked_add(4)
        .ok_or_else(|| "FDT offset overflow".to_string())?;
    let slice = data
        .get(off..end)
        .ok_or_else(|| format!("FDT truncated at {off:#x}"))?;
    Ok(u32::from_be_bytes([slice[0], slice[1], slice[2], slice[3]]))
}

fn align4(off: usize) -> Result<usize, String> {
    let bumped = off
        .checked_add(3)
        .ok_or_else(|| "FDT alignment overflow".to_string())?;
    Ok(bumped & !3)
}

fn read_cstr(data: &[u8], off: usize, limit: usize) -> Result<(&str, usize), String> {
    let window = data
        .get(off..limit)
        .ok_or_else(|| format!("FDT string offset {off:#x} out of bounds"))?;
    let nul = window
        .iter()
        .position(|b| *b == 0)
        .ok_or_else(|| "unterminated string in FDT".to_string())?;
    let s = std::str::from_utf8(&window[..nul])
        .map_err(|e| format!("invalid UTF-8 in FDT string: {e}"))?;
    Ok((s, off + nul + 1))
}

fn parse_fdt(data: &[u8]) -> Result<(FitNode, u32), String> {
    if data.len() < 40 || read_be_u32(data, 0)? != crate::FDT_MAGIC {
        return Err("missing FDT magic 0xd00dfeed".to_string());
    }
    let totalsize = read_be_u32(data, 4)? as usize;
    if totalsize != data.len() {
        return Err(format!(
            "FDT totalsize {totalsize} does not equal input length {}",
            data.len()
        ));
    }
    if totalsize > MAX_FIT_SIZE {
        return Err(format!("FDT totalsize {totalsize} exceeds 16 MiB cap"));
    }
    let off_struct = read_be_u32(data, 8)? as usize;
    let off_strings = read_be_u32(data, 12)? as usize;
    let size_strings = read_be_u32(data, 32)? as usize;
    let size_struct = read_be_u32(data, 36)? as usize;
    let struct_end = off_struct
        .checked_add(size_struct)
        .filter(|end| *end <= totalsize)
        .ok_or_else(|| "FDT struct block out of bounds".to_string())?;
    let strings_end = off_strings
        .checked_add(size_strings)
        .filter(|end| *end <= totalsize)
        .ok_or_else(|| "FDT strings block out of bounds".to_string())?;

    let mut stack: Vec<FitNode> = Vec::new();
    let mut root: Option<FitNode> = None;
    let mut pos = off_struct;
    let mut saw_end = false;
    while pos < struct_end {
        let token = read_be_u32(data, pos)?;
        pos = pos
            .checked_add(4)
            .ok_or_else(|| "FDT cursor overflow".to_string())?;
        match token {
            FDT_BEGIN_NODE => {
                if stack.len() >= MAX_FDT_DEPTH {
                    return Err("FDT nesting depth exceeds limit".to_string());
                }
                let (name, after) = read_cstr(data, pos, struct_end)?;
                pos = align4(after)?;
                stack.push(FitNode {
                    name: name.to_string(),
                    props: BTreeMap::new(),
                    children: Vec::new(),
                });
            }
            FDT_END_NODE => {
                let node = stack
                    .pop()
                    .ok_or_else(|| "unexpected FDT_END_NODE".to_string())?;
                if let Some(parent) = stack.last_mut() {
                    parent.children.push(node);
                } else if root.replace(node).is_some() {
                    return Err("multiple FDT roots".to_string());
                }
            }
            FDT_PROP => {
                let length = read_be_u32(data, pos)? as usize;
                let nameoff = read_be_u32(data, pos + 4)? as usize;
                pos = pos
                    .checked_add(8)
                    .ok_or_else(|| "FDT property header overflow".to_string())?;
                let val_end = pos
                    .checked_add(length)
                    .filter(|end| *end <= struct_end)
                    .ok_or_else(|| "FDT property value out of bounds".to_string())?;
                let value = data
                    .get(pos..val_end)
                    .ok_or_else(|| "FDT property slice failed".to_string())?
                    .to_vec();
                let name_off = off_strings
                    .checked_add(nameoff)
                    .ok_or_else(|| "FDT property name offset overflow".to_string())?;
                let (prop_name, _) = read_cstr(data, name_off, strings_end)?;
                pos = align4(val_end)?;
                let cur = stack
                    .last_mut()
                    .ok_or_else(|| "FDT property outside a node".to_string())?;
                if cur
                    .props
                    .insert(prop_name.to_string(), value)
                    .is_some()
                {
                    return Err(format!(
                        "duplicate FDT property {prop_name:?} in node {:?}",
                        cur.name
                    ));
                }
            }
            FDT_NOP => {}
            FDT_END => {
                saw_end = true;
                break;
            }
            other => return Err(format!("unknown FDT token {other:#x}")),
        }
    }
    if !saw_end || !stack.is_empty() {
        return Err("FDT missing FDT_END or has unclosed nodes".to_string());
    }
    let root = root.ok_or_else(|| "FDT has no root node".to_string())?;
    Ok((root, totalsize as u32))
}

fn require_prop_str<'a>(
    node: &'a FitNode,
    name: &str,
    context: &str,
) -> Result<&'a str, String> {
    node.prop_str(name)?
        .ok_or_else(|| format!("{context}: missing property {name:?}"))
}

fn require_prop_u32(node: &FitNode, name: &str, context: &str) -> Result<u32, String> {
    node.prop_u32(name)?
        .ok_or_else(|| format!("{context}: missing property {name:?}"))
}

fn verify_hash_nodes(
    image: &FitNode,
    payload: &[u8],
    context: &str,
) -> Result<Vec<String>, String> {
    let mut found = Vec::new();
    for child in &image.children {
        if !child.name.starts_with("hash") {
            continue;
        }
        if child.prop("ignore").is_some() {
            return Err(format!(
                "{context}: hash node {:?} carries ignored property",
                child.name
            ));
        }
        let algo = child
            .prop_str("algo")?
            .ok_or_else(|| format!("{context}: hash node {:?} missing algo", child.name))?;
        if algo != "crc32" {
            return Err(format!(
                "{context}: unsupported hash algo {algo:?} in {:?}",
                child.name
            ));
        }
        let value = child
            .prop("value")
            .ok_or_else(|| format!("{context}: hash node {:?} missing value", child.name))?;
        if value.len() != 4 {
            return Err(format!(
                "{context}: crc32 value in {:?} must be 4 bytes",
                child.name
            ));
        }
        let expected = u32::from_be_bytes([value[0], value[1], value[2], value[3]]);
        let actual = crc32(payload);
        if actual != expected {
            return Err(format!(
                "{context}: crc32 mismatch in {:?}: stored {expected:#010x}, actual {actual:#010x}",
                child.name
            ));
        }
        found.push(child.name.clone());
    }
    if found.is_empty() {
        return Err(format!("{context}: FIT image missing required hash node"));
    }
    Ok(found)
}

fn embedded_payload<'a>(image: &'a FitNode, context: &str) -> Result<&'a [u8], String> {
    if image.prop("data-position").is_some()
        || image.prop("data-offset").is_some()
        || image.prop("data-size").is_some()
    {
        return Err(format!(
            "{context}: external FIT data is not allowed for this SPL/write set"
        ));
    }
    image
        .prop("data")
        .filter(|data| !data.is_empty())
        .ok_or_else(|| format!("{context}: missing inline data property"))
}

/// Result of parsing a SHA-256-checked FIT image.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FitImageRecord {
    /// FIT image node name.
    pub node: String,
    /// Image type property.
    pub image_type: String,
    /// Image SHA-256 in lowercase hex.
    pub sha256: String,
    /// Payload length in bytes.
    pub bytes: u64,
    /// Verified hash node names.
    pub hash_nodes: Vec<String>,
}

/// Verified installed Boot0 packed window (1 MiB, eight full-page slots).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Boot0Record {
    /// Packed window length in bytes.
    pub bytes: u64,
    /// SHA-256 of the installed packed window.
    pub window_sha256: String,
    /// SHA-256 of the repeated SPL eGON image inside the slots.
    pub spl_sha256: String,
    /// Length of the repeated SPL eGON image.
    pub spl_bytes: u64,
    /// Number of valid identical slots verified (8).
    pub slots_valid: u32,
}

/// Verified live U-Boot FIT read from a raw mtd1 partition image.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LiveUbootRecord {
    /// FDT totalsize of the live FIT.
    pub bytes: u64,
    /// SHA-256 of the exact FDT bytes (`totalsize`).
    pub sha256: String,
    /// Verified firmware image record.
    pub image: FitImageRecord,
}

/// Result of verifying the complete write set.
#[derive(Debug, Clone)]
pub struct WriteSetReport {
    /// True if all checks passed.
    pub ok: bool,
    /// Built recipe SPL eGON length (not written by the recommended plan).
    pub spl_bytes: u64,
    /// Built recipe SPL eGON SHA-256 (not written by the recommended plan).
    pub spl_sha256: String,
    /// Installed Boot0 window verification.
    pub installed_boot0: Boot0Record,
    /// Optional live mtd1 U-Boot FIT verification.
    pub live_uboot_fit: Option<LiveUbootRecord>,
    /// U-Boot proper raw length.
    pub uboot_bytes: u64,
    /// U-Boot proper raw SHA-256.
    pub uboot_sha256: String,
    /// U-Boot FIT length.
    pub uboot_fit_bytes: u64,
    /// U-Boot FIT SHA-256.
    pub uboot_fit_sha256: String,
    /// Parsed U-Boot FIT image record.
    pub uboot_fit_image: FitImageRecord,
    /// Linux FIT length.
    pub fit_bytes: u64,
    /// Linux FIT SHA-256.
    pub fit_sha256: String,
    /// Linux FIT images.
    pub fit_images: Vec<FitImageRecord>,
    /// Unused headroom left in the 16 MiB U-Boot FIT read arena.
    pub fit_arena_headroom_bytes: u64,
    /// Persist UBI length.
    pub ubi_bytes: u64,
    /// Persist UBI SHA-256.
    pub ubi_sha256: String,
    /// Number of 128 KiB PEBs in the UBI image.
    pub ubi_pebs: u64,
    /// Shared UBI image sequence number.
    pub ubi_image_seq: u32,
    /// Volume table volume name (must be `persist`).
    pub ubi_volume: String,
    /// Reserved PEBs in the volume table record.
    pub ubi_reserved_pebs: u32,
    /// Volume table autoresize flag (must be true).
    pub ubi_autoresize: bool,
    /// Non-fatal notes.
    pub notes: Vec<String>,
}

impl WriteSetReport {
    /// Render a stable JSON report for artifact receipts.
    pub fn to_json(&self) -> String {
        let mut out = String::new();
        let _ = write!(
            &mut out,
            "{{\n  \"ok\": {},\n  \"spl\": {{\"role\": \"built_recipe_spl_not_written\", \"bytes\": {}, \"sha256\": {}}},\n  \"installed_boot0\": {{\"bytes\": {}, \"window_sha256\": {}, \"spl_sha256\": {}, \"spl_bytes\": {}, \"slots_valid\": {}, \"stride\": \"full_page\", \"preserved\": true}},\n",
            self.ok,
            self.spl_bytes,
            json_str(&self.spl_sha256),
            self.installed_boot0.bytes,
            json_str(&self.installed_boot0.window_sha256),
            json_str(&self.installed_boot0.spl_sha256),
            self.installed_boot0.spl_bytes,
            self.installed_boot0.slots_valid,
        );
        match &self.live_uboot_fit {
            Some(live) => {
                let _ = writeln!(
                    &mut out,
                    "  \"live_uboot_fit\": {{\"bytes\": {}, \"sha256\": {}, \"image\": {}}},",
                    live.bytes,
                    json_str(&live.sha256),
                    fit_image_json(&live.image)
                );
            }
            None => out.push_str("  \"live_uboot_fit\": null,\n"),
        }
        let _ = write!(
            &mut out,
            "  \"uboot_proper\": {{\"bytes\": {}, \"sha256\": {}}},\n  \"uboot_fit\": {{\"bytes\": {}, \"sha256\": {}, \"image\": {}}},\n  \"fit\": {{\"bytes\": {}, \"sha256\": {}, \"arena\": {{\"start\": \"0x{:08x}\", \"size\": {}, \"headroom_bytes\": {}}}, \"images\": [",
            self.uboot_bytes,
            json_str(&self.uboot_sha256),
            self.uboot_fit_bytes,
            json_str(&self.uboot_fit_sha256),
            fit_image_json(&self.uboot_fit_image),
            self.fit_bytes,
            json_str(&self.fit_sha256),
            FIT_ARENA_START,
            FIT_ARENA_SIZE,
            self.fit_arena_headroom_bytes,
        );
        for (i, image) in self.fit_images.iter().enumerate() {
            if i > 0 {
                out.push_str(", ");
            }
            out.push_str(&fit_image_json(image));
        }
        let _ = write!(
            &mut out,
            "]}},\n  \"ubi\": {{\"bytes\": {}, \"sha256\": {}, \"pebs\": {}, \"image_seq\": {}, \"volume\": {}, \"reserved_pebs\": {}, \"autoresize\": {}}},\n  \"notes\": [",
            self.ubi_bytes,
            json_str(&self.ubi_sha256),
            self.ubi_pebs,
            self.ubi_image_seq,
            json_str(&self.ubi_volume),
            self.ubi_reserved_pebs,
            self.ubi_autoresize
        );
        for (i, note) in self.notes.iter().enumerate() {
            if i > 0 {
                out.push_str(", ");
            }
            out.push_str(&json_str(note));
        }
        out.push_str("]\n}\n");
        out
    }
}

fn fit_image_json(image: &FitImageRecord) -> String {
    let mut out = String::new();
    let _ = write!(
        &mut out,
        "{{\"node\": {}, \"type\": {}, \"bytes\": {}, \"sha256\": {}, \"hash_nodes\": [",
        json_str(&image.node),
        json_str(&image.image_type),
        image.bytes,
        json_str(&image.sha256),
    );
    for (i, node) in image.hash_nodes.iter().enumerate() {
        if i > 0 {
            out.push_str(", ");
        }
        out.push_str(&json_str(node));
    }
    out.push_str("]}");
    out
}

fn verify_egon_basic(spl: &[u8]) -> Result<(), String> {
    if spl.len() < 0x14 {
        return Err("SPL shorter than eGON header".to_string());
    }
    if &spl[4..12] != b"eGON.BT0" {
        return Err("SPL missing eGON.BT0 magic".to_string());
    }
    let insn = u32::from_le_bytes([spl[0], spl[1], spl[2], spl[3]]);
    if insn & 0xff00_0000 != 0xea00_0000 {
        return Err(format!("SPL is not an ARM branch: {insn:#010x}"));
    }
    let declared = u32::from_le_bytes([spl[16], spl[17], spl[18], spl[19]]) as usize;
    if declared != spl.len() {
        return Err(format!(
            "SPL eGON length {declared} does not equal file length {}",
            spl.len()
        ));
    }
    if !declared.is_multiple_of(512) {
        return Err(format!("SPL eGON length {declared} is not 512-byte aligned"));
    }
    let stored = u32::from_le_bytes([spl[12], spl[13], spl[14], spl[15]]);
    let mut sum = 0u32;
    for (i, word) in spl.chunks(4).enumerate() {
        if i == 3 {
            sum = sum.wrapping_add(0x5f0a_6c39);
        } else {
            let bytes = [word[0], word[1], word[2], word[3]];
            sum = sum.wrapping_add(u32::from_le_bytes(bytes));
        }
    }
    if sum != stored {
        return Err(format!(
            "SPL eGON checksum mismatch: stored {stored:#010x}, computed {sum:#010x}"
        ));
    }
    Ok(())
}

fn check_egon(spl: &[u8], config_text: &str) -> Result<Vec<String>, String> {
    verify_egon_basic(spl)?;
    let lines: BTreeSet<&str> = config_text.lines().map(str::trim).collect();
    let mut missing = Vec::new();
    for required in SPL_REQUIRED_CONFIG {
        if !lines.contains(required) {
            missing.push(*required);
        }
    }
    if !missing.is_empty() {
        return Err(format!(
            "SPL config missing required lines: {}",
            missing.join(", ")
        ));
    }
    Ok(vec![
        "SPL eGON checksum valid".to_string(),
        "SPL resolved config requires FIT + non-ignored image hashes + CRC32 + no raw/legacy fallback"
            .to_string(),
        "SPL binary string literals are not required (SPL serial/console is disabled; LTO may drop them)"
            .to_string(),
    ])
}

fn verify_boot0_packed(data: &[u8]) -> Result<Boot0Record, String> {
    if data.len() as u64 != BOOT0_FIXED_BYTES {
        return Err(format!(
            "installed Boot0 packed window must be {BOOT0_FIXED_BYTES} bytes, got {}",
            data.len()
        ));
    }
    let slot = usize::try_from(ERASEBLOCK_SIZE).map_err(|_| "slot size overflow")?;
    if data.len() != slot * BOOT0_SLOTS {
        return Err("Boot0 window does not contain 8 erase-block slots".to_string());
    }
    let mut first_spl: Option<&[u8]> = None;
    let mut spl_bytes = 0usize;
    for index in 0..BOOT0_SLOTS {
        let block = &data[index * slot..(index + 1) * slot];
        if block.len() < 0x14 {
            return Err(format!("Boot0 slot {index} truncated"));
        }
        let declared = u32::from_le_bytes([block[16], block[17], block[18], block[19]]) as usize;
        if declared < 0x14 || declared > slot || !declared.is_multiple_of(512) {
            return Err(format!(
                "Boot0 slot {index} has invalid eGON declared length {declared}"
            ));
        }
        let image = &block[..declared];
        verify_egon_basic(image)
            .map_err(|e| format!("Boot0 slot {index} invalid eGON SPL: {e}"))?;
        if block[declared..].iter().any(|b| *b != 0xff) {
            return Err(format!(
                "Boot0 slot {index} has non-0xFF bytes after the declared eGON length"
            ));
        }
        match first_spl {
            None => {
                first_spl = Some(image);
                spl_bytes = declared;
            }
            Some(existing) => {
                if existing != image {
                    return Err(format!(
                        "Boot0 slot {index} differs from slot 0 (expected 8 identical full_page copies)"
                    ));
                }
            }
        }
    }
    let spl = first_spl.ok_or_else(|| "Boot0 packed window has no slots".to_string())?;
    Ok(Boot0Record {
        bytes: data.len() as u64,
        window_sha256: sha256_hex(data),
        spl_sha256: sha256_hex(spl),
        spl_bytes: spl_bytes as u64,
        slots_valid: BOOT0_SLOTS as u32,
    })
}

fn contains_bytes(haystack: &[u8], needle: &[u8]) -> bool {
    !needle.is_empty() && haystack.windows(needle.len()).any(|w| w == needle)
}

fn verify_uboot_fit_common(
    fit_bytes: &[u8],
    expected_uboot: Option<&[u8]>,
) -> Result<FitImageRecord, String> {
    if fit_bytes.len() as u64 > 0x0030_0000 {
        return Err(format!(
            "U-Boot FIT {} bytes exceeds 3 MiB uboot partition",
            fit_bytes.len()
        ));
    }
    let (root, _) = parse_fdt(fit_bytes)?;
    let images = root
        .child("images")
        .ok_or_else(|| "U-Boot FIT missing /images".to_string())?;
    let configs = root
        .child("configurations")
        .ok_or_else(|| "U-Boot FIT missing /configurations".to_string())?;
    for config in &configs.children {
        if config.prop("description").is_none() {
            return Err(format!(
                "FIT configuration {:?} missing required description property",
                config.name
            ));
        }
    }
    let default = require_prop_str(configs, "default", "/configurations")?;
    let config = configs
        .child(default)
        .ok_or_else(|| format!("FIT default configuration {default:?} missing"))?;
    let firmware = config.prop_string_list("firmware")?;
    let image_name = firmware
        .first()
        .copied()
        .ok_or_else(|| "FIT configuration missing firmware property".to_string())?;
    let image = images
        .child(image_name)
        .ok_or_else(|| format!("FIT firmware image {image_name:?} missing"))?;
    let context = format!("/images/{image_name}");
    let image_type = require_prop_str(image, "type", &context)?;
    let os = require_prop_str(image, "os", &context)?;
    let arch = require_prop_str(image, "arch", &context)?;
    let compression = require_prop_str(image, "compression", &context)?;
    if image_type != "firmware" || os != "u-boot" || arch != "arm" || compression != "none" {
        return Err(format!(
            "{context}: unexpected type/os/arch/compression = {image_type}/{os}/{arch}/{compression}"
        ));
    }
    let load = require_prop_u32(image, "load", &context)?;
    let entry = require_prop_u32(image, "entry", &context)?;
    if load != 0x4200_0000 || entry != 0x4200_0000 {
        return Err(format!(
            "{context}: load/entry must be 0x42000000, got {load:#010x}/{entry:#010x}"
        ));
    }
    let payload = embedded_payload(image, &context)?;
    if let Some(expected) = expected_uboot {
        if payload != expected {
            return Err(format!(
                "{context}: FIT payload differs from built U-Boot proper ({} vs {} bytes)",
                payload.len(),
                expected.len()
            ));
        }
    }
    let hash_nodes = verify_hash_nodes(image, payload, &context)?;
    Ok(FitImageRecord {
        node: image_name.to_string(),
        image_type: image_type.to_string(),
        sha256: sha256_hex(payload),
        bytes: payload.len() as u64,
        hash_nodes,
    })
}

fn verify_uboot_fit(fit_bytes: &[u8], uboot: &[u8]) -> Result<FitImageRecord, String> {
    verify_uboot_fit_common(fit_bytes, Some(uboot))
}

fn verify_live_uboot_fit(raw: &[u8]) -> Result<LiveUbootRecord, String> {
    if raw.len() < 40 {
        return Err("live mtd1 image shorter than FDT header".to_string());
    }
    let totalsize = read_be_u32(raw, 4)? as usize;
    if totalsize < 40 || totalsize > raw.len() || totalsize > 0x0030_0000 {
        return Err(format!(
            "live mtd1 FIT totalsize {totalsize} invalid for {}-byte partition image",
            raw.len()
        ));
    }
    let fit = &raw[..totalsize];
    let image = verify_uboot_fit_common(fit, None)?;
    Ok(LiveUbootRecord {
        bytes: totalsize as u64,
        sha256: sha256_hex(fit),
        image,
    })
}

fn verify_config_hash_node(config: &FitNode, context: &str) -> Result<(), String> {
    let hash = config
        .child("hash-1")
        .ok_or_else(|| format!("{context}: missing config hash-1 node"))?;
    if hash.prop("ignore").is_some() {
        return Err(format!("{context}: config hash-1 carries ignored property"));
    }
    let algo = hash
        .prop_str("algo")?
        .ok_or_else(|| format!("{context}: config hash-1 missing algo"))?;
    if algo != "crc32" {
        return Err(format!(
            "{context}: config hash-1 algo {algo:?} != crc32"
        ));
    }
    if let Some(value) = hash.prop("value") {
        if value.len() != 4 {
            return Err(format!("{context}: config hash-1 value must be 4 bytes"));
        }
    }
    Ok(())
}

fn verify_linux_fit(fit_bytes: &[u8]) -> Result<Vec<FitImageRecord>, String> {
    let size = fit_bytes.len() as u64;
    if size > FIT_ARENA_SIZE || size > 0x0100_0000 {
        return Err(format!(
            "Linux FIT {size} bytes exceeds 16 MiB slot/FIT arena"
        ));
    }
    let fit_end = FIT_ARENA_START
        .checked_add(size)
        .ok_or_else(|| "Linux FIT arena end overflow".to_string())?;
    if fit_end > FIT_FDT_LOAD {
        return Err(format!(
            "Linux FIT {size} bytes at 0x{FIT_ARENA_START:08x} exceeds FDT load 0x{FIT_FDT_LOAD:08x}"
        ));
    }
    let (root, _) = parse_fdt(fit_bytes)?;
    let images = root
        .child("images")
        .ok_or_else(|| "Linux FIT missing /images".to_string())?;
    let configs = root
        .child("configurations")
        .ok_or_else(|| "Linux FIT missing /configurations".to_string())?;
    let default = require_prop_str(configs, "default", "/configurations")?;
    let config = configs
        .child(default)
        .ok_or_else(|| format!("Linux FIT default configuration {default:?} missing"))?;
    let context = "/configurations/default";
    require_prop_str(config, "description", context)?;
    let compat = config.prop_string_list("compatible")?;
    let expected_compat = [
        "catplay,v851se-yunlian",
        "allwinner,v851se",
        "allwinner,sun8i-v853",
    ];
    if compat != expected_compat {
        return Err(format!(
            "{context}: compatible list {compat:?} != expected {expected_compat:?}"
        ));
    }
    verify_config_hash_node(config, context)?;
    let mut records = Vec::new();
    for (prop, expected_type) in [
        ("kernel", "kernel"),
        ("fdt", "flat_dt"),
        ("ramdisk", "ramdisk"),
    ] {
        let image_name = config
            .prop_string_list(prop)?
            .first()
            .copied()
            .ok_or_else(|| format!("Linux FIT configuration missing {prop} property"))?
            .to_string();
        let image = images
            .child(&image_name)
            .ok_or_else(|| format!("Linux FIT image {image_name:?} missing"))?;
        let ctx = format!("/images/{image_name}");
        let image_type = require_prop_str(image, "type", &ctx)?;
        let compression = require_prop_str(image, "compression", &ctx)?;
        let arch = require_prop_str(image, "arch", &ctx)?;
        if image_type != expected_type || compression != "none" || arch != "arm" {
            return Err(format!(
                "{ctx}: expected type={expected_type} compression=none arch=arm, got {image_type}/{compression}/{arch}"
            ));
        }
        match expected_type {
            "kernel" => {
                let os = require_prop_str(image, "os", &ctx)?;
                if os != "linux" {
                    return Err(format!("{ctx}: kernel os {os:?} != linux"));
                }
                let load = require_prop_u32(image, "load", &ctx)?;
                let entry = require_prop_u32(image, "entry", &ctx)?;
                if load != 0x4000_8000 || entry != 0x4000_8000 {
                    return Err(format!(
                        "{ctx}: kernel load/entry {load:#010x}/{entry:#010x} != 0x40008000/0x40008000"
                    ));
                }
            }
            "flat_dt" => {
                if let Some(os) = image.prop_str("os")? {
                    if os != "linux" {
                        return Err(format!("{ctx}: FDT os {os:?} != linux"));
                    }
                }
                let load = require_prop_u32(image, "load", &ctx)?;
                if load != 0x4300_0000 {
                    return Err(format!("{ctx}: FDT load {load:#010x} != 0x43000000"));
                }
            }
            "ramdisk" => {
                let os = require_prop_str(image, "os", &ctx)?;
                if os != "linux" {
                    return Err(format!("{ctx}: ramdisk os {os:?} != linux"));
                }
                if let Some(load) = image.prop_u32("load")? {
                    if load == 0 {
                        return Err(format!("{ctx}: ramdisk load is zero"));
                    }
                }
            }
            _ => return Err(format!("{ctx}: unexpected role")),
        }
        let payload = embedded_payload(image, &ctx)?;
        let hash_nodes = verify_hash_nodes(image, payload, &ctx)?;
        records.push(FitImageRecord {
            node: image_name,
            image_type: image_type.to_string(),
            sha256: sha256_hex(payload),
            bytes: payload.len() as u64,
            hash_nodes,
        });
    }
    Ok(records)
}

fn ubi_crc32(data: &[u8]) -> u32 {
    let mut crc = 0xffff_ffffu32;
    for &byte in data {
        crc ^= u32::from(byte);
        for _ in 0..8 {
            let mask = 0u32.wrapping_sub(crc & 1);
            crc = (crc >> 1) ^ (0xedb8_8320 & mask);
        }
    }
    crc
}

fn be_u32(data: &[u8], off: usize) -> Result<u32, String> {
    let end = off.checked_add(4).ok_or_else(|| "BE32 offset overflow".to_string())?;
    let slice = data
        .get(off..end)
        .ok_or_else(|| format!("BE32 truncated at {off}"))?;
    Ok(u32::from_be_bytes([slice[0], slice[1], slice[2], slice[3]]))
}

fn be_u64(data: &[u8], off: usize) -> Result<u64, String> {
    let end = off.checked_add(8).ok_or_else(|| "BE64 offset overflow".to_string())?;
    let slice = data
        .get(off..end)
        .ok_or_else(|| format!("BE64 truncated at {off}"))?;
    Ok(u64::from_be_bytes([
        slice[0], slice[1], slice[2], slice[3], slice[4], slice[5], slice[6], slice[7],
    ]))
}

#[derive(Debug, Clone)]
struct UbiCheck {
    pebs: u64,
    image_seq: u32,
    volume_name: String,
    reserved_pebs: u32,
    autoresize: bool,
}

#[derive(Debug, Clone)]
struct UbiPebInfo {
    vol_id: u32,
    lnum: u32,
    vol_type: u8,
    data_size: u32,
    data_pad: u32,
}

fn parse_vtbl_record(rec: &[u8], idx: usize) -> Result<Option<(String, u32, u32)>, String> {
    if rec.len() != UBI_VTBL_RECORD_SIZE {
        return Err(format!("VTBL record {idx}: wrong length"));
    }
    let stored = be_u32(rec, UBI_VTBL_RECORD_CRC_LEN)?;
    let actual = ubi_crc32(&rec[..UBI_VTBL_RECORD_CRC_LEN]);
    if stored != actual {
        return Err(format!(
            "VTBL record {idx}: CRC mismatch stored {stored:#010x}, actual {actual:#010x}"
        ));
    }
    if rec[..UBI_VTBL_RECORD_CRC_LEN].iter().all(|b| *b == 0) {
        return Ok(None);
    }
    let reserved = be_u32(rec, 0)?;
    let alignment = be_u32(rec, 4)?;
    let data_pad = be_u32(rec, 8)?;
    let vol_type = rec[12];
    let upd_marker = rec[13];
    let name_len = u16::from_be_bytes([rec[14], rec[15]]) as usize;
    if name_len > 127 {
        return Err(format!("VTBL record {idx}: name_len {name_len} > 127"));
    }
    if rec[16 + name_len] != 0 {
        return Err(format!("VTBL record {idx}: volume name not NUL terminated"));
    }
    let name = std::str::from_utf8(&rec[16..16 + name_len])
        .map_err(|e| format!("VTBL record {idx}: invalid UTF-8 name: {e}"))?
        .to_string();
    if reserved == 0 || alignment == 0 {
        return Err(format!("VTBL record {idx}: zero reserved PEBs or alignment"));
    }
    if vol_type != 1 && vol_type != 2 {
        return Err(format!("VTBL record {idx}: invalid vol_type {vol_type}"));
    }
    if upd_marker != 0 {
        return Err(format!("VTBL record {idx}: update marker set"));
    }
    let flags = rec[144];
    if flags & !UBI_AUTORESIZE_FLAG != 0 {
        return Err(format!(
            "VTBL record {idx}: unsupported volume flags {flags:#04x}"
        ));
    }
    if data_pad != (ERASEBLOCK_SIZE as u32 - 2 * PAGE_SIZE as u32) % alignment {
        return Err(format!("VTBL record {idx}: data_pad {data_pad} mismatch"));
    }
    Ok(Some((name, reserved, u32::from(flags))))
}

fn verify_ubi(ubi: &[u8]) -> Result<UbiCheck, String> {
    let peb = usize::try_from(ERASEBLOCK_SIZE).map_err(|_| "PEB size overflow")?;
    if ubi.is_empty() || !ubi.len().is_multiple_of(peb) {
        return Err(format!(
            "UBI image length {} is not a positive multiple of {peb}",
            ubi.len()
        ));
    }
    if ubi.len() as u64 > 0x05b0_0000 {
        return Err("UBI image exceeds 91 MiB persist partition".to_string());
    }
    let count = ubi.len() / peb;
    let mut peb_infos: Vec<UbiPebInfo> = Vec::with_capacity(count);
    let mut image_seq: Option<u32> = None;
    let mut layout_lnums: BTreeMap<u32, usize> = BTreeMap::new();
    let mut layout_copies: Vec<Vec<u8>> = Vec::new();
    let vid_off = usize::try_from(PAGE_SIZE).map_err(|_| "vid offset overflow")?;
    let data_off = usize::try_from(2 * PAGE_SIZE).map_err(|_| "data offset overflow")?;
    if data_off + UBI_VTBL_MAX_RECORDS * UBI_VTBL_RECORD_SIZE > peb {
        return Err("UBI data offset/volume table exceeds PEB size".to_string());
    }
    for index in 0..count {
        let base = index.checked_mul(peb).ok_or_else(|| "PEB offset overflow".to_string())?;
        let block = &ubi[base..base + peb];
        if be_u32(block, 0)? != UBI_EC_HDR_MAGIC {
            return Err(format!("UBI PEB {index}: bad EC magic"));
        }
        if block[4] != 1 {
            return Err(format!("UBI PEB {index}: bad EC version {}", block[4]));
        }
        let ec = be_u64(block, 8)?;
        if ec > 0x7fff_ffff {
            return Err(format!("UBI PEB {index}: erase counter {ec} out of range"));
        }
        let ec_vid_off = be_u32(block, 16)?;
        let ec_data_off = be_u32(block, 20)?;
        if ec_vid_off != PAGE_SIZE as u32 || ec_data_off != 2 * PAGE_SIZE as u32 {
            return Err(format!(
                "UBI PEB {index}: vid/data offset {ec_vid_off}/{ec_data_off} != 2048/4096"
            ));
        }
        let seq = be_u32(block, 24)?;
        if seq == 0 {
            return Err(format!("UBI PEB {index}: image_seq is zero"));
        }
        match image_seq {
            None => image_seq = Some(seq),
            Some(existing) if existing != seq => {
                return Err(format!(
                    "UBI PEB {index}: image_seq {seq} differs from {existing}"
                ));
            }
            _ => {}
        }
        let ec_crc = be_u32(block, 60)?;
        let ec_actual = ubi_crc32(&block[..60]);
        if ec_crc != ec_actual {
            return Err(format!(
                "UBI PEB {index}: EC CRC mismatch stored {ec_crc:#010x}, actual {ec_actual:#010x}"
            ));
        }
        let vid = &block[vid_off..vid_off + 64];
        if be_u32(vid, 0)? != UBI_VID_HDR_MAGIC {
            return Err(format!("UBI PEB {index}: bad VID magic"));
        }
        if vid[4] != 1 {
            return Err(format!("UBI PEB {index}: bad VID version {}", vid[4]));
        }
        let vid_crc = be_u32(vid, 60)?;
        let vid_actual = ubi_crc32(&vid[..60]);
        if vid_crc != vid_actual {
            return Err(format!(
                "UBI PEB {index}: VID CRC mismatch stored {vid_crc:#010x}, actual {vid_actual:#010x}"
            ));
        }
        let vol_type = vid[5];
        if vol_type != 1 && vol_type != 2 {
            return Err(format!("UBI PEB {index}: invalid VID vol_type {vol_type}"));
        }
        let compat = vid[7];
        let vol_id = be_u32(vid, 8)?;
        let lnum = be_u32(vid, 12)?;
        let data_size = be_u32(vid, 20)?;
        let data_pad = be_u32(vid, 28)?;
        peb_infos.push(UbiPebInfo {
            vol_id,
            lnum,
            vol_type,
            data_size,
            data_pad,
        });
        if vol_id == UBI_LAYOUT_VOLUME_ID {
            if layout_lnums.insert(lnum, index).is_some() {
                return Err(format!("UBI layout volume lnum {lnum} duplicated"));
            }
            if vol_type != 1 || compat != UBI_LAYOUT_VOLUME_COMPAT {
                return Err(format!(
                    "UBI layout PEB {index}: expected dynamic compat {UBI_LAYOUT_VOLUME_COMPAT}, got type {vol_type} compat {compat}"
                ));
            }
            layout_copies.push(block[data_off..data_off + UBI_VTBL_MAX_RECORDS * UBI_VTBL_RECORD_SIZE].to_vec());
        }
    }
    if layout_lnums.len() != 2 || !layout_lnums.contains_key(&0) || !layout_lnums.contains_key(&1) {
        return Err("UBI layout volume must have exactly lnum 0 and lnum 1".to_string());
    }
    if layout_copies.len() != 2 || layout_copies[0] != layout_copies[1] {
        return Err("UBI layout volume VTBL copies differ".to_string());
    }
    let vtbl = &layout_copies[0];
    let mut records = Vec::new();
    for idx in 0..UBI_VTBL_MAX_RECORDS {
        let start = idx * UBI_VTBL_RECORD_SIZE;
        let rec = &vtbl[start..start + UBI_VTBL_RECORD_SIZE];
        records.push(parse_vtbl_record(rec, idx)?);
    }
    let Some(Some((volume_name, reserved_pebs, flags))) = records.first() else {
        return Err("UBI volume table record 0 (persist) missing".to_string());
    };
    if volume_name != "persist" {
        return Err(format!(
            "UBI volume table record 0 name {volume_name:?} != \"persist\""
        ));
    }
    if *flags & u32::from(UBI_AUTORESIZE_FLAG) == 0 {
        return Err("UBI persist volume lacks autoresize flag".to_string());
    }
    let reserved = *reserved_pebs;
    // Only the persist volume is expected in this minimal write set.
    if records.iter().skip(1).any(|r| r.is_some()) {
        return Err("UBI volume table has unexpected non-empty record beyond persist".to_string());
    }
    let mut data_lnums: BTreeSet<u32> = BTreeSet::new();
    for (index, info) in peb_infos.iter().enumerate() {
        if info.vol_id == UBI_LAYOUT_VOLUME_ID {
            continue;
        }
        if info.vol_id != 0 {
            return Err(format!(
                "UBI PEB {index}: unexpected vol_id {} (expected persist vol_id 0)",
                info.vol_id
            ));
        }
        if info.vol_type != 1 {
            return Err(format!("UBI PEB {index}: persist volume must be dynamic"));
        }
        if info.data_size != 0 {
            return Err(format!(
                "UBI PEB {index}: dynamic persist data_size {} != 0",
                info.data_size
            ));
        }
        if info.data_pad != 0 {
            return Err(format!("UBI PEB {index}: persist data_pad {} != 0", info.data_pad));
        }
        if info.lnum >= reserved {
            return Err(format!(
                "UBI PEB {index}: lnum {} >= reserved_pebs {reserved}",
                info.lnum
            ));
        }
        if !data_lnums.insert(info.lnum) {
            return Err(format!("UBI PEB {index}: duplicate persist lnum {}", info.lnum));
        }
    }
    if data_lnums.len() as u32 != reserved {
        return Err(format!(
            "UBI persist data PEBs {} != reserved_pebs {reserved}",
            data_lnums.len()
        ));
    }
    for (expected, actual) in (0..reserved).zip(data_lnums.iter().copied()) {
        if expected != actual {
            return Err(format!(
                "UBI persist lnum sequence not contiguous from 0: missing {expected}"
            ));
        }
    }
    Ok(UbiCheck {
        pebs: count as u64,
        image_seq: image_seq.ok_or_else(|| "UBI image_seq missing".to_string())?,
        volume_name: volume_name.clone(),
        reserved_pebs: reserved,
        autoresize: true,
    })
}

/// Verify the complete write set from files on disk.
#[allow(clippy::too_many_arguments)]
pub fn verify_write_set(
    spl_path: &Path,
    spl_config_path: &Path,
    uboot_path: &Path,
    uboot_fit_path: &Path,
    fit_path: &Path,
    ubi_path: &Path,
    boot0_packed_path: &Path,
    live_uboot_path: Option<&Path>,
) -> Result<WriteSetReport, String> {
    let read = |path: &Path| -> Result<Vec<u8>, String> {
        fs::read(path).map_err(|e| format!("failed to read {}: {e}", path.display()))
    };
    let spl = read(spl_path)?;
    let config = fs::read_to_string(spl_config_path)
        .map_err(|e| format!("failed to read {}: {e}", spl_config_path.display()))?;
    let uboot = read(uboot_path)?;
    let uboot_fit = read(uboot_fit_path)?;
    let fit = read(fit_path)?;
    let ubi = read(ubi_path)?;
    let boot0_packed = read(boot0_packed_path)?;

    let mut notes = check_egon(&spl, &config)?;
    let installed_boot0 = verify_boot0_packed(&boot0_packed)?;
    if installed_boot0.spl_sha256 == sha256_hex(&spl) {
        notes.push("installed Boot0 SPL equals built recipe SPL (still not written)".to_string());
    } else {
        notes.push(
            "installed Boot0 gp2only SPL differs from the built recipe SPL; recommended write plan preserves mtd0 (built SPL is not written)"
                .to_string(),
        );
    }
    let live_uboot_fit = match live_uboot_path {
        Some(path) => Some(verify_live_uboot_fit(&read(path)?)?),
        None => None,
    };
    for needle in UBOOT_REQUIRED_STRINGS {
        if !contains_bytes(&uboot, needle.as_bytes()) {
            return Err(format!(
                "U-Boot proper binary missing required runtime string {needle:?}"
            ));
        }
    }
    let uboot_image = verify_uboot_fit(&uboot_fit, &uboot)?;
    let fit_images = verify_linux_fit(&fit)?;
    let fit_arena_headroom_bytes = FIT_ARENA_SIZE
        .checked_sub(fit.len() as u64)
        .ok_or_else(|| "Linux FIT exceeds arena".to_string())?;
    let ubi_check = verify_ubi(&ubi)?;
    if ubi_check.pebs != 16 {
        notes.push("UBI image is not the 16-PEB 2 MiB minimal persist image".to_string());
    }
    notes.push("host parsing only; no BootROM, U-Boot, kernel, NAND or hardware boot was executed".to_string());
    Ok(WriteSetReport {
        ok: true,
        spl_bytes: spl.len() as u64,
        spl_sha256: sha256_hex(&spl),
        installed_boot0,
        live_uboot_fit,
        uboot_bytes: uboot.len() as u64,
        uboot_sha256: sha256_hex(&uboot),
        uboot_fit_bytes: uboot_fit.len() as u64,
        uboot_fit_sha256: sha256_hex(&uboot_fit),
        uboot_fit_image: uboot_image,
        fit_bytes: fit.len() as u64,
        fit_sha256: sha256_hex(&fit),
        fit_images,
        fit_arena_headroom_bytes,
        ubi_bytes: ubi.len() as u64,
        ubi_sha256: sha256_hex(&ubi),
        ubi_pebs: ubi_check.pebs,
        ubi_image_seq: ubi_check.image_seq,
        ubi_volume: ubi_check.volume_name,
        ubi_reserved_pebs: ubi_check.reserved_pebs,
        ubi_autoresize: ubi_check.autoresize,
        notes,
    })
}

fn parse_bad_block_spec(spec: &str) -> Result<BTreeSet<u32>, String> {
    let mut set = BTreeSet::new();
    for part in spec.split(',').map(str::trim).filter(|s| !s.is_empty()) {
        let (first, last) = match part.split_once('-') {
            Some((a, b)) => (a.trim(), b.trim()),
            None => (part, part),
        };
        let parse = |raw: &str| -> Result<u32, String> {
            let value = if let Some(hex) = raw
                .strip_prefix("0x")
                .or_else(|| raw.strip_prefix("0X"))
            {
                u32::from_str_radix(hex, 16)
                    .map_err(|e| format!("invalid hex block {raw:?}: {e}"))?
            } else {
                raw.parse::<u32>()
                    .map_err(|e| format!("invalid block {raw:?}: {e}"))?
            };
            if u64::from(value) >= TOTAL_BLOCKS {
                return Err(format!("block {value} out of range 0..={}", TOTAL_BLOCKS - 1));
            }
            Ok(value)
        };
        let first_v = parse(first)?;
        let last_v = parse(last)?;
        if last_v < first_v {
            return Err(format!("descending block range {part:?}"));
        }
        for b in first_v..=last_v {
            set.insert(b);
        }
    }
    Ok(set)
}

fn layout_label_for_mtd5(layout: &str) -> Result<&'static str, String> {
    match layout {
        "stage-n1" => Ok(MTD5_STAGE_N1),
        "yocto" => Ok(MTD5_YOCTO),
        other => Err(format!(
            "unknown layout {other:?}; expected stage-n1 or yocto"
        )),
    }
}

fn partition_index(label: &str, layout: &str) -> Result<usize, String> {
    let mtd5 = layout_label_for_mtd5(layout)?;
    for (i, p) in FIXED_PARTITIONS.iter().enumerate() {
        if p.index == 5 {
            if label == mtd5 {
                return Ok(i);
            }
        } else if p.label == label {
            return Ok(i);
        }
    }
    Err(format!(
        "unknown partition label {label:?} for layout {layout:?}"
    ))
}

#[derive(Debug, Clone, PartialEq)]
enum JsonValue {
    Null,
    Bool(bool),
    Number(i64),
    String(String),
    Array(Vec<JsonValue>),
    Object(BTreeMap<String, JsonValue>),
}

struct JsonParser<'a> {
    bytes: &'a [u8],
    pos: usize,
}

impl<'a> JsonParser<'a> {
    fn new(text: &'a str) -> Self {
        Self {
            bytes: text.as_bytes(),
            pos: 0,
        }
    }

    fn skip_ws(&mut self) {
        while let Some(&b) = self.bytes.get(self.pos) {
            if matches!(b, b' ' | b'\t' | b'\r' | b'\n') {
                self.pos += 1;
            } else {
                break;
            }
        }
    }

    fn parse_value(&mut self) -> Result<JsonValue, String> {
        self.skip_ws();
        let Some(&b) = self.bytes.get(self.pos) else {
            return Err("inventory JSON: unexpected end of input".to_string());
        };
        match b {
            b'{' => self.parse_object(),
            b'[' => self.parse_array(),
            b'"' => Ok(JsonValue::String(self.parse_string()?)),
            b't' => {
                self.expect_literal(b"true")?;
                Ok(JsonValue::Bool(true))
            }
            b'f' => {
                self.expect_literal(b"false")?;
                Ok(JsonValue::Bool(false))
            }
            b'n' => {
                self.expect_literal(b"null")?;
                Ok(JsonValue::Null)
            }
            b'-' | b'0'..=b'9' => self.parse_number(),
            other => Err(format!(
                "inventory JSON: unexpected byte {:?} at offset {}",
                other as char, self.pos
            )),
        }
    }

    fn expect_literal(&mut self, lit: &[u8]) -> Result<(), String> {
        let end = self
            .pos
            .checked_add(lit.len())
            .ok_or_else(|| "inventory JSON: offset overflow".to_string())?;
        let Some(slice) = self.bytes.get(self.pos..end) else {
            return Err("inventory JSON: truncated literal".to_string());
        };
        if slice != lit {
            return Err(format!(
                "inventory JSON: expected literal {:?} at offset {}",
                String::from_utf8_lossy(lit),
                self.pos
            ));
        }
        self.pos = end;
        Ok(())
    }

    fn parse_string(&mut self) -> Result<String, String> {
        if self.bytes.get(self.pos) != Some(&b'"') {
            return Err("inventory JSON: expected string".to_string());
        }
        self.pos += 1;
        let mut out = String::new();
        loop {
            let Some(&b) = self.bytes.get(self.pos) else {
                return Err("inventory JSON: unterminated string".to_string());
            };
            self.pos += 1;
            match b {
                b'"' => return Ok(out),
                b'\\' => {
                    let Some(&esc) = self.bytes.get(self.pos) else {
                        return Err("inventory JSON: unterminated escape".to_string());
                    };
                    self.pos += 1;
                    match esc {
                        b'"' => out.push('"'),
                        b'\\' => out.push('\\'),
                        b'/' => out.push('/'),
                        b'b' => out.push('\u{0008}'),
                        b'f' => out.push('\u{000c}'),
                        b'n' => out.push('\n'),
                        b'r' => out.push('\r'),
                        b't' => out.push('\t'),
                        b'u' => {
                            let end = self
                                .pos
                                .checked_add(4)
                                .ok_or_else(|| "inventory JSON: unicode escape overflow".to_string())?;
                            let Some(hex) = self.bytes.get(self.pos..end) else {
                                return Err("inventory JSON: truncated unicode escape".to_string());
                            };
                            let hex_str = std::str::from_utf8(hex)
                                .map_err(|_| "inventory JSON: invalid unicode escape".to_string())?;
                            let code = u32::from_str_radix(hex_str, 16)
                                .map_err(|_| "inventory JSON: invalid unicode escape".to_string())?;
                            let ch = char::from_u32(code)
                                .ok_or_else(|| "inventory JSON: invalid unicode scalar".to_string())?;
                            out.push(ch);
                            self.pos = end;
                        }
                        other => {
                            return Err(format!(
                                "inventory JSON: unsupported escape \\{}",
                                other as char
                            ));
                        }
                    }
                }
                b if b < 0x20 => {
                    return Err("inventory JSON: control character in string".to_string());
                }
                b if b < 0x80 => out.push(b as char),
                _ => {
                    let start = self.pos - 1;
                    let tail = std::str::from_utf8(&self.bytes[start..])
                        .map_err(|_| "inventory JSON: invalid UTF-8".to_string())?;
                    let ch = tail
                        .chars()
                        .next()
                        .ok_or_else(|| "inventory JSON: invalid UTF-8".to_string())?;
                    out.push(ch);
                    self.pos = start + ch.len_utf8();
                }
            }
        }
    }

    fn parse_number(&mut self) -> Result<JsonValue, String> {
        let start = self.pos;
        if self.bytes.get(self.pos) == Some(&b'-') {
            self.pos += 1;
        }
        let digits_start = self.pos;
        while let Some(&b) = self.bytes.get(self.pos) {
            if b.is_ascii_digit() {
                self.pos += 1;
            } else {
                break;
            }
        }
        if self.pos == digits_start {
            return Err("inventory JSON: expected integer".to_string());
        }
        if matches!(self.bytes.get(self.pos), Some(b'.' | b'e' | b'E')) {
            return Err("inventory JSON: non-integer number not allowed".to_string());
        }
        let raw = std::str::from_utf8(&self.bytes[start..self.pos])
            .map_err(|_| "inventory JSON: invalid number".to_string())?;
        let n = raw
            .parse::<i64>()
            .map_err(|e| format!("inventory JSON: invalid integer {raw:?}: {e}"))?;
        Ok(JsonValue::Number(n))
    }

    fn parse_array(&mut self) -> Result<JsonValue, String> {
        self.pos += 1;
        let mut items = Vec::new();
        self.skip_ws();
        if self.bytes.get(self.pos) == Some(&b']') {
            self.pos += 1;
            return Ok(JsonValue::Array(items));
        }
        loop {
            items.push(self.parse_value()?);
            self.skip_ws();
            match self.bytes.get(self.pos) {
                Some(&b',') => self.pos += 1,
                Some(&b']') => {
                    self.pos += 1;
                    return Ok(JsonValue::Array(items));
                }
                _ => return Err("inventory JSON: expected ',' or ']'".to_string()),
            }
        }
    }

    fn parse_object(&mut self) -> Result<JsonValue, String> {
        self.pos += 1;
        let mut map = BTreeMap::new();
        self.skip_ws();
        if self.bytes.get(self.pos) == Some(&b'}') {
            self.pos += 1;
            return Ok(JsonValue::Object(map));
        }
        loop {
            self.skip_ws();
            let key = self.parse_string()?;
            self.skip_ws();
            if self.bytes.get(self.pos) != Some(&b':') {
                return Err("inventory JSON: expected ':' after object key".to_string());
            }
            self.pos += 1;
            let value = self.parse_value()?;
            if map.insert(key.clone(), value).is_some() {
                return Err(format!("inventory JSON: duplicate object key {key:?}"));
            }
            self.skip_ws();
            match self.bytes.get(self.pos) {
                Some(&b',') => self.pos += 1,
                Some(&b'}') => {
                    self.pos += 1;
                    return Ok(JsonValue::Object(map));
                }
                _ => return Err("inventory JSON: expected ',' or '}'".to_string()),
            }
        }
    }
}

fn parse_json(text: &str) -> Result<JsonValue, String> {
    let mut parser = JsonParser::new(text);
    let value = parser.parse_value()?;
    parser.skip_ws();
    if parser.pos != parser.bytes.len() {
        return Err(format!(
            "inventory JSON: trailing data at offset {}",
            parser.pos
        ));
    }
    Ok(value)
}

#[derive(Debug, Clone)]
struct Inventory {
    bad_blocks: BTreeSet<u32>,
    mtd5_name: String,
}

fn json_obj<'a>(v: &'a JsonValue, context: &str) -> Result<&'a BTreeMap<String, JsonValue>, String> {
    match v {
        JsonValue::Object(m) => Ok(m),
        _ => Err(format!("inventory JSON: {context} is not an object")),
    }
}

fn json_u64(v: &JsonValue, context: &str) -> Result<u64, String> {
    match v {
        JsonValue::Number(n) if *n >= 0 => u64::try_from(*n)
            .map_err(|_| format!("inventory JSON: {context} out of range")),
        _ => Err(format!("inventory JSON: {context} is not a nonnegative integer")),
    }
}

fn parse_inventory(json: &str, layout: &str) -> Result<Inventory, String> {
    let _ = layout_label_for_mtd5(layout)?;
    let root = parse_json(json)?;
    let root_obj = json_obj(&root, "root")?;
    let mtds_val = root_obj
        .get("mtds")
        .ok_or_else(|| "inventory JSON: missing \"mtds\" array".to_string())?;
    let JsonValue::Array(mtds) = mtds_val else {
        return Err("inventory JSON: \"mtds\" is not an array".to_string());
    };
    if mtds.len() != FIXED_PARTITIONS.len() {
        return Err(format!(
            "inventory JSON: expected {} partitions, got {}",
            FIXED_PARTITIONS.len(),
            mtds.len()
        ));
    }
    let mut seen = BTreeSet::new();
    let mut bad_blocks = BTreeSet::new();
    let mut mtd5_name = None;
    for entry in mtds {
        let obj = json_obj(entry, "mtds[] entry")?;
        let index_val = obj
            .get("index")
            .ok_or_else(|| "inventory JSON: partition missing \"index\"".to_string())?;
        let index = usize::try_from(json_u64(index_val, "index")?)
            .map_err(|_| "inventory JSON: index overflow".to_string())?;
        let spec = FIXED_PARTITIONS
            .iter()
            .find(|p| p.index as usize == index)
            .ok_or_else(|| format!("inventory JSON: unexpected partition index {index}"))?;
        if !seen.insert(index) {
            return Err(format!("inventory JSON: duplicate partition index {index}"));
        }
        let name = match obj.get("name") {
            Some(JsonValue::String(s)) => s.as_str(),
            _ => return Err(format!("inventory JSON: mtd{index} missing string \"name\"")),
        };
        if spec.index == 5 {
            if name != MTD5_STAGE_N1 && name != MTD5_YOCTO {
                return Err(format!(
                    "inventory JSON: mtd5 name {name:?} is neither \"ubi\" nor \"persist\""
                ));
            }
            mtd5_name = Some(name.to_string());
        } else if name != spec.label {
            return Err(format!(
                "inventory JSON: mtd{} name {name:?} != expected {:?}",
                spec.index, spec.label
            ));
        }
        let size_val = obj
            .get("size")
            .ok_or_else(|| format!("inventory JSON: mtd{index} missing \"size\""))?;
        let size = json_u64(size_val, "size")?;
        if size != spec.range.size {
            return Err(format!(
                "inventory JSON: mtd{index} size {size} != expected {}",
                spec.range.size
            ));
        }
        if let Some(es_val) = obj.get("erasesize") {
            if json_u64(es_val, "erasesize")? != ERASEBLOCK_SIZE {
                return Err(format!("inventory JSON: mtd{index} erasesize mismatch"));
            }
        }
        let bad_val = obj
            .get("bad_blocks")
            .ok_or_else(|| format!("inventory JSON: mtd{index} missing \"bad_blocks\""))?;
        let JsonValue::Array(bad_list) = bad_val else {
            return Err(format!("inventory JSON: mtd{index} bad_blocks is not an array"));
        };
        let part_blocks = spec.range.size / ERASEBLOCK_SIZE;
        let first_block = spec.range.start / ERASEBLOCK_SIZE;
        for b in bad_list {
            let local = json_u64(b, "bad_blocks[]")?;
            if local >= part_blocks {
                return Err(format!(
                    "inventory JSON: mtd{index} local bad block {local} >= {part_blocks}"
                ));
            }
            let global = first_block
                .checked_add(local)
                .ok_or_else(|| "inventory JSON: global block overflow".to_string())?;
            if global >= TOTAL_BLOCKS {
                return Err(format!("inventory JSON: block {global} out of range"));
            }
            bad_blocks.insert(u32::try_from(global).map_err(|_| "block overflow")?);
        }
    }
    for p in FIXED_PARTITIONS {
        if !seen.contains(&(p.index as usize)) {
            return Err(format!("inventory JSON: missing mtd{} entry", p.index));
        }
    }
    Ok(Inventory {
        bad_blocks,
        mtd5_name: mtd5_name.ok_or_else(|| "inventory JSON: mtd5 missing".to_string())?,
    })
}

/// Parse `v851se_mtd_ubi_tool --list-mtd` JSON and return global bad blocks.
pub fn parse_list_mtd_inventory(json: &str, layout: &str) -> Result<BTreeSet<u32>, String> {
    Ok(parse_inventory(json, layout)?.bad_blocks)
}

fn shell_quote(input: &str) -> String {
    if !input.is_empty()
        && input.bytes().all(|b| {
            b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'.' | b'/' | b':' | b'=' | b'+')
        })
    {
        input.to_string()
    } else {
        format!("'{}'", input.replace('\'', "'\\''"))
    }
}

fn write_step_command(
    tool: &str,
    dev: &str,
    name: &str,
    size: u64,
    input: &str,
    mode: &str,
    dry_run: bool,
) -> String {
    let mut cmd = format!(
        "{} --write-mtd --dev {} --expect-name {} --expect-size {size} --input {} --mode {}",
        shell_quote(tool),
        shell_quote(dev),
        shell_quote(name),
        shell_quote(input),
        shell_quote(mode)
    );
    if dry_run {
        cmd.push_str(" --dry-run");
    }
    cmd
}

/// A single planned partition write.
#[derive(Debug, Clone)]
pub struct PlanStep {
    /// Content/layout partition label.
    pub label: String,
    /// Expected live sysfs partition name in the execution environment.
    pub expect_name: String,
    /// MTD device index.
    pub mtd: u32,
    /// Partition start offset in bytes.
    pub start: u64,
    /// Partition size in bytes.
    pub size: u64,
    /// Source file path.
    pub source: String,
    /// Staged input path on the target.
    pub input: String,
    /// Source file size.
    pub source_bytes: u64,
    /// Source SHA-256.
    pub source_sha256: String,
    /// `fixed` (Boot0), `stream` (bad-block skipping), or `preserve` (identity).
    pub mode: String,
    /// Physical block assignments `(physical block, source offset)`.
    pub assignments: Vec<(u32, u64)>,
    /// Bad blocks skipped in the partition span.
    pub blocks_skipped_bad: Vec<u32>,
    /// Read-back hash over assigned blocks padded to 128 KiB with 0xff.
    pub expected_readback_sha256: String,
    /// Target tool dry-run command.
    pub dry_run_command: String,
    /// Target tool write command.
    pub write_command: String,
}

/// Guarded write plan result.
#[derive(Debug, Clone)]
pub struct WritePlan {
    /// Layout name.
    pub layout: String,
    /// Device-global bad blocks supplied.
    pub bad_blocks: Vec<u32>,
    /// Single read-only preflight command validating all targets before any write.
    pub preflight_command: String,
    /// Steps in planned write order.
    pub steps: Vec<PlanStep>,
}

impl WritePlan {
    /// Render the plan as JSON.
    pub fn to_json(&self) -> String {
        let mut out = String::new();
        let _ = write!(
            &mut out,
            "{{\n  \"ok\": true,\n  \"layout\": {},\n  \"device\": \"FORESEE F35SQA001G 2048+64 B pages, 64 pages/block, 1024 blocks\",\n  \"block_size\": {},\n  \"bad_blocks\": {:?},\n  \"secure_storage\": {{\"mtd\": 2, \"label\": \"secure_storage\", \"range\": \"0x{:08x}..0x{:08x}\", \"blocks\": \"32..39\", \"policy\": \"never written, erased, overlapped or dumped\"}},\n  \"preflight_command\": {},\n  \"steps\": [",
            json_str(&self.layout),
            ERASEBLOCK_SIZE,
            self.bad_blocks,
            SECURE_STORAGE_RANGE.start,
            SECURE_STORAGE_RANGE.end().unwrap_or(0),
            json_str(&self.preflight_command),
        );
        for (i, step) in self.steps.iter().enumerate() {
            if i > 0 {
                out.push(',');
            }
            out.push_str("\n    {");
            let _ = write!(
                &mut out,
                "\"label\": {}, \"expect_name\": {}, \"mtd\": {}, \"start\": \"0x{:08x}\", \"size\": {}, \"source\": {}, \"input\": {}, \"source_bytes\": {}, \"source_sha256\": {}, \"mode\": {}, \"blocks_needed\": {}, \"assignments\": [",
                json_str(&step.label),
                json_str(&step.expect_name),
                step.mtd,
                step.start,
                step.size,
                json_str(&step.source),
                json_str(&step.input),
                step.source_bytes,
                json_str(&step.source_sha256),
                json_str(&step.mode),
                step.assignments.len()
            );
            for (j, (block, off)) in step.assignments.iter().enumerate() {
                if j > 0 {
                    out.push_str(", ");
                }
                let _ = write!(
                    &mut out,
                    "{{\"block\": {block}, \"source_offset\": {off}}}"
                );
            }
            let _ = write!(
                &mut out,
                "], \"blocks_skipped_bad\": {:?}, \"expected_readback_sha256\": {}, \"dry_run_command\": {}, \"write_command\": {}}}",
                step.blocks_skipped_bad,
                json_str(&step.expected_readback_sha256),
                json_str(&step.dry_run_command),
                json_str(&step.write_command)
            );
        }
        out.push_str("\n  ]\n}\n");
        out
    }
}

/// Build a guarded bad-block-aware write plan.
pub fn build_write_plan(
    layout: &str,
    writes: &[(String, String)],
    bad_blocks: &BTreeSet<u32>,
    target_tool: &str,
) -> Result<WritePlan, String> {
    build_write_plan_with(
        layout,
        writes,
        bad_blocks,
        target_tool,
        None,
        &BTreeMap::new(),
    )
}

/// Build a guarded write plan with explicit device label and per-step modes.
pub fn build_write_plan_with(
    layout: &str,
    writes: &[(String, String)],
    bad_blocks: &BTreeSet<u32>,
    target_tool: &str,
    device_mtd5_name: Option<&str>,
    write_modes: &BTreeMap<String, String>,
) -> Result<WritePlan, String> {
    if writes.is_empty() {
        return Err("nothing to write".to_string());
    }
    let layout_mtd5 = layout_label_for_mtd5(layout)?;
    if let Some(name) = device_mtd5_name {
        if name != MTD5_STAGE_N1 && name != MTD5_YOCTO {
            return Err(format!(
                "--device-mtd5-name {name:?} must be \"ubi\" or \"persist\""
            ));
        }
    }
    for mode in write_modes.values() {
        if !matches!(mode.as_str(), "stream" | "fixed" | "preserve") {
            return Err(format!("unknown write mode {mode:?}"));
        }
    }
    let mut seen_labels = BTreeSet::new();
    for (label, _) in writes {
        if !seen_labels.insert(label.clone()) {
            return Err(format!("duplicate --write label {label:?}"));
        }
    }
    for label in write_modes.keys() {
        if !seen_labels.contains(label) {
            return Err(format!(
                "--write-mode label {label:?} does not match any --write entry"
            ));
        }
    }
    let mut steps = Vec::new();
    let mut spans: Vec<(u64, u64, String)> = Vec::new();
    let mut staged_inputs: BTreeMap<String, String> = BTreeMap::new();
    let peb = ERASEBLOCK_SIZE;
    for (label, source) in writes {
        let idx = partition_index(label, layout)?;
        let spec = FIXED_PARTITIONS[idx];
        if spec.index == 2 || spec.label == "secure_storage" {
            return Err(format!(
                "REFUSED: write target {label:?} is the sacred secure_storage region"
            ));
        }
        let range: PartitionRange = spec.range;
        if range.overlaps(SECURE_STORAGE_RANGE) {
            return Err(format!("REFUSED: {label:?} overlaps secure_storage"));
        }
        let data = fs::read(source).map_err(|e| format!("failed to read {source}: {e}"))?;
        if data.is_empty() {
            return Err(format!("{source}: empty source file"));
        }
        let size = data.len() as u64;
        if size > range.size {
            return Err(format!(
                "{label}: source {size} bytes exceeds partition size {}",
                range.size
            ));
        }
        let mode = if spec.index == 0 {
            if let Some(m) = write_modes.get(label) {
                if m != "fixed" {
                    return Err(format!("boot0 only supports fixed mode, got {m:?}"));
                }
            }
            if size != BOOT0_FIXED_BYTES {
                return Err(format!(
                    "boot0 fixed mode requires a packed {BOOT0_FIXED_BYTES}-byte (1 MiB) image, got {size}"
                ));
            }
            "fixed".to_string()
        } else {
            match write_modes.get(label).map(String::as_str) {
                Some("preserve") => {
                    if size != range.size {
                        return Err(format!(
                            "{label}: preserve mode requires a full-partition source of {} bytes, got {size}",
                            range.size
                        ));
                    }
                    "preserve".to_string()
                }
                Some("fixed") => {
                    return Err(format!(
                        "{label}: fixed mode is only supported for the 1 MiB boot0 window"
                    ));
                }
                Some("stream") | None => "stream".to_string(),
                Some(other) => return Err(format!("{label}: unknown write mode {other:?}")),
            }
        };
        let blocks_needed = size.div_ceil(peb);
        let first_block = range.start / peb;
        let last_block_excl = first_block + range.size / peb;
        let mut good = Vec::new();
        let mut skipped = Vec::new();
        for block in first_block..last_block_excl {
            if bad_blocks.contains(&(block as u32)) {
                skipped.push(block as u32);
            } else {
                good.push(block as u32);
            }
        }
        let out_label = if spec.index == 5 {
            layout_mtd5
        } else {
            spec.label
        };
        let expect_name = if spec.index == 5 {
            device_mtd5_name.unwrap_or(out_label).to_string()
        } else {
            spec.label.to_string()
        };
        let mut assignments: Vec<(u32, u64)> = Vec::new();
        if mode == "fixed" || mode == "preserve" {
            let blocks_to_map = if mode == "preserve" {
                range.size / peb
            } else {
                blocks_needed
            };
            for i in 0..blocks_to_map {
                let block = first_block + i;
                if block >= last_block_excl {
                    return Err(format!("{label}: {mode} image exceeds partition blocks"));
                }
                if bad_blocks.contains(&(block as u32)) {
                    continue;
                }
                assignments.push((block as u32, i * peb));
            }
            if mode == "fixed" && assignments.is_empty() {
                return Err(format!("{label}: no good fixed Boot0 blocks available"));
            }
        } else {
            if (good.len() as u64) < blocks_needed {
                return Err(format!(
                    "{label}: needs {blocks_needed} good blocks, only {} available",
                    good.len()
                ));
            }
            for (i, block) in good.into_iter().take(blocks_needed as usize).enumerate() {
                assignments.push((block, i as u64 * peb));
            }
        }
        let used_blocks: Vec<u64> = assignments.iter().map(|(b, _)| u64::from(*b)).collect();
        let span_lo = *used_blocks
            .iter()
            .min()
            .ok_or_else(|| format!("{label}: no assigned block"))?
            * peb;
        let span_hi = (*used_blocks
            .iter()
            .max()
            .ok_or_else(|| format!("{label}: no assigned block"))?
            + 1)
            * peb;
        if span_lo < SECURE_STORAGE_RANGE.end().unwrap_or(0)
            && span_hi > SECURE_STORAGE_RANGE.start
        {
            return Err(format!("{label}: assigned span overlaps secure_storage"));
        }
        for (other_lo, other_hi, other_label) in &spans {
            if span_lo < *other_hi && span_hi > *other_lo {
                return Err(format!(
                    "write spans overlap: {label:?} and {other_label:?}"
                ));
            }
        }
        spans.push((span_lo, span_hi, label.clone()));
        let mut readback = Vec::new();
        for (_, src_off) in &assignments {
            let start = *src_off as usize;
            let end = (start + peb as usize).min(data.len());
            readback.extend_from_slice(&data[start..end]);
            let pad = peb as usize - (end - start);
            readback.resize(readback.len() + pad, 0xff);
        }
        let basename = Path::new(source)
            .file_name()
            .and_then(|s| s.to_str())
            .filter(|s| !s.is_empty() && *s != "." && *s != "..")
            .ok_or_else(|| format!("{source}: source has no safe basename"))?;
        if let Some(previous) = staged_inputs.insert(basename.to_string(), source.clone()) {
            if previous != *source {
                return Err(format!(
                    "staged basename collision: {basename:?} is used by both {previous:?} and {source:?}"
                ));
            }
        }
        let input = format!("/tmp/{basename}");
        let dev = format!("/dev/mtd{}", spec.index);
        let dry_run_command =
            write_step_command(target_tool, &dev, &expect_name, range.size, &input, &mode, true);
        let write_command =
            write_step_command(target_tool, &dev, &expect_name, range.size, &input, &mode, false);
        steps.push(PlanStep {
            label: out_label.to_string(),
            expect_name,
            mtd: spec.index,
            start: range.start,
            size: range.size,
            source: source.clone(),
            input,
            source_bytes: size,
            source_sha256: sha256_hex(&data),
            mode,
            assignments,
            blocks_skipped_bad: skipped,
            expected_readback_sha256: sha256_hex(&readback),
            dry_run_command,
            write_command,
        });
    }
    // Keep the live bootloader (mtd1) intact until payload writes succeed.
    // Payload slots and persist (mtd3 -> mtd4 -> mtd5) come first; mtd1 is
    // last, and a fixed Boot0 image (mtd0, if explicitly requested) after it.
    fn write_order_rank(label: &str) -> u8 {
        match label {
            "fit_a" => 0,
            "fit_b" => 1,
            "persist" | "ubi" => 2,
            "uboot" => 3,
            "boot0" => 4,
            _ => 5,
        }
    }
    steps.sort_by_key(|step| write_order_rank(&step.label));
    let mut preflight_command = format!("{} --preflight", shell_quote(target_tool));
    for step in &steps {
        let dev = format!("/dev/mtd{}", step.mtd);
        let _ = write!(
            &mut preflight_command,
            " --target {} {} {} {} {}",
            shell_quote(&dev),
            shell_quote(&step.expect_name),
            step.size,
            shell_quote(&step.mode),
            shell_quote(&step.input)
        );
    }
    let _ = DEVICE_SIZE;
    Ok(WritePlan {
        layout: layout.to_string(),
        bad_blocks: bad_blocks.iter().copied().collect(),
        preflight_command,
        steps,
    })
}

fn parse_write_pair(raw: &str) -> Result<(String, String), String> {
    let (label, path) = raw
        .split_once('=')
        .ok_or_else(|| format!("--write expects LABEL=PATH, got {raw:?}"))?;
    if label.is_empty() || path.is_empty() {
        return Err(format!("--write expects LABEL=PATH, got {raw:?}"));
    }
    Ok((label.to_string(), path.to_string()))
}

/// Run the write-set CLI. Returns process exit style result.
pub fn run_cli(args: impl IntoIterator<Item = String>) -> Result<Result<String, String>, String> {
    let mut iter = args.into_iter();
    let Some(command) = iter.next() else {
        return Err(usage().to_string());
    };
    match command.as_str() {
        "verify" => {
            let mut spl = None;
            let mut config = None;
            let mut uboot = None;
            let mut uboot_fit = None;
            let mut fit = None;
            let mut ubi = None;
            let mut boot0_packed = None;
            let mut live_uboot = None;
            let mut json = false;
            while let Some(arg) = iter.next() {
                match arg.as_str() {
                    "--spl" => spl = Some(required(&mut iter, "--spl")?),
                    "--spl-config" => config = Some(required(&mut iter, "--spl-config")?),
                    "--u-boot" => uboot = Some(required(&mut iter, "--u-boot")?),
                    "--uboot-fit" => uboot_fit = Some(required(&mut iter, "--uboot-fit")?),
                    "--fit" => fit = Some(required(&mut iter, "--fit")?),
                    "--ubi" => ubi = Some(required(&mut iter, "--ubi")?),
                    "--boot0-packed" => boot0_packed = Some(required(&mut iter, "--boot0-packed")?),
                    "--live-uboot" => live_uboot = Some(required(&mut iter, "--live-uboot")?),
                    "--json" => json = true,
                    other => return Err(format!("unknown verify argument: {other}")),
                }
            }
            let spl = spl.ok_or_else(|| "verify requires --spl".to_string())?;
            let config = config.ok_or_else(|| "verify requires --spl-config".to_string())?;
            let uboot = uboot.ok_or_else(|| "verify requires --u-boot".to_string())?;
            let uboot_fit = uboot_fit.ok_or_else(|| "verify requires --uboot-fit".to_string())?;
            let fit = fit.ok_or_else(|| "verify requires --fit".to_string())?;
            let ubi = ubi.ok_or_else(|| "verify requires --ubi".to_string())?;
            let boot0_packed = boot0_packed
                .ok_or_else(|| "verify requires --boot0-packed".to_string())?;
            match verify_write_set(
                Path::new(&spl),
                Path::new(&config),
                Path::new(&uboot),
                Path::new(&uboot_fit),
                Path::new(&fit),
                Path::new(&ubi),
                Path::new(&boot0_packed),
                live_uboot.as_deref().map(Path::new),
            ) {
                Ok(report) => {
                    if json {
                        Ok(Ok(report.to_json()))
                    } else {
                        let msg = format!(
                            "WRITE-SET VERIFY PASS\n  built-spl {} B {} (not written)\n  installed-boot0 {} B {} (8 slots SPL {} B {})\n  uboot {} B {}\n  uboot-fit {} B {} (payload {} {})\n  fit {} B {} ({} images, arena headroom {} B)\n  ubi {} B {} ({} PEBs vol {} seq {} reserved {} autoresize {})",
                            report.spl_bytes,
                            report.spl_sha256,
                            report.installed_boot0.bytes,
                            report.installed_boot0.window_sha256,
                            report.installed_boot0.spl_bytes,
                            report.installed_boot0.spl_sha256,
                            report.uboot_bytes,
                            report.uboot_sha256,
                            report.uboot_fit_bytes,
                            report.uboot_fit_sha256,
                            report.uboot_fit_image.node,
                            report.uboot_fit_image.sha256,
                            report.fit_bytes,
                            report.fit_sha256,
                            report.fit_images.len(),
                            report.fit_arena_headroom_bytes,
                            report.ubi_bytes,
                            report.ubi_sha256,
                            report.ubi_pebs,
                            report.ubi_volume,
                            report.ubi_image_seq,
                            report.ubi_reserved_pebs,
                            report.ubi_autoresize
                        );
                        Ok(Ok(msg))
                    }
                }
                Err(err) => Ok(Err(err)),
            }
        }
        "plan" => {
            let mut layout = "yocto".to_string();
            let mut bad_spec = String::new();
            let mut inventory: Option<String> = None;
            let mut writes = Vec::new();
            let mut target_tool = "v851se_mtd_ubi_tool".to_string();
            let mut device_mtd5_name: Option<String> = None;
            let mut write_modes: BTreeMap<String, String> = BTreeMap::new();
            let mut json = false;
            while let Some(arg) = iter.next() {
                match arg.as_str() {
                    "--layout" => layout = required(&mut iter, "--layout")?,
                    "--device-mtd5-name" => {
                        device_mtd5_name = Some(required(&mut iter, "--device-mtd5-name")?)
                    }
                    "--write-mode" => {
                        let raw = required(&mut iter, "--write-mode")?;
                        let (label, mode) = raw
                            .split_once('=')
                            .ok_or_else(|| format!("--write-mode expects LABEL=MODE, got {raw:?}"))?;
                        if label.is_empty() || mode.is_empty() {
                            return Err(format!("--write-mode expects LABEL=MODE, got {raw:?}"));
                        }
                        if write_modes
                            .insert(label.to_string(), mode.to_string())
                            .is_some()
                        {
                            return Err(format!("duplicate --write-mode label {label:?}"));
                        }
                    }
                    "--bad-blocks" => bad_spec = required(&mut iter, "--bad-blocks")?,
                    "--inventory" => inventory = Some(required(&mut iter, "--inventory")?),
                    "--write" => writes.push(parse_write_pair(&required(&mut iter, "--write")?)?),
                    "--target-tool" => target_tool = required(&mut iter, "--target-tool")?,
                    "--json" => json = true,
                    other => return Err(format!("unknown plan argument: {other}")),
                }
            }
            let _ = layout_label_for_mtd5(&layout)?;
            let mut bad = parse_bad_block_spec(&bad_spec)?;
            if let Some(path) = inventory {
                let text = fs::read_to_string(&path)
                    .map_err(|e| format!("failed to read {path}: {e}"))?;
                let inv = parse_inventory(&text, &layout)?;
                bad.extend(inv.bad_blocks);
                match device_mtd5_name {
                    Some(explicit) if explicit != inv.mtd5_name => {
                        return Err(format!(
                            "--device-mtd5-name {explicit:?} conflicts with inventory mtd5 name {:?}",
                            inv.mtd5_name
                        ));
                    }
                    Some(_) => {}
                    None => device_mtd5_name = Some(inv.mtd5_name),
                }
            }
            match build_write_plan_with(
                &layout,
                &writes,
                &bad,
                &target_tool,
                device_mtd5_name.as_deref(),
                &write_modes,
            ) {
                Ok(plan) => {
                    if json {
                        Ok(Ok(plan.to_json()))
                    } else {
                        let mut out = format!(
                            "WRITE PLAN layout={} bad_blocks={:?}\nPREFLIGHT: {}\n",
                            plan.layout, plan.bad_blocks, plan.preflight_command
                        );
                        for step in &plan.steps {
                            let _ = writeln!(
                                &mut out,
                                "  mtd{} {} (device name {}) @0x{:08x} size={} mode={} src={} blocks={} sha256={}",
                                step.mtd,
                                step.label,
                                step.expect_name,
                                step.start,
                                step.size,
                                step.mode,
                                step.source,
                                step.assignments.len(),
                                step.source_sha256
                            );
                        }
                        Ok(Ok(out))
                    }
                }
                Err(err) => Ok(Err(err)),
            }
        }
        "--help" | "-h" => Ok(Ok(usage().to_string())),
        other => Err(format!("unknown command {other:?}\n{}", usage())),
    }
}

fn required(iter: &mut impl Iterator<Item = String>, flag: &str) -> Result<String, String> {
    iter.next()
        .ok_or_else(|| format!("missing value for {flag}"))
}

fn usage() -> &'static str {
    "usage:\n  v851se-write-set verify --spl FILE --spl-config FILE --u-boot FILE --uboot-fit FILE --fit FILE --ubi FILE --boot0-packed FILE [--live-uboot FILE] [--json]\n  v851se-write-set plan [--layout yocto|stage-n1] [--device-mtd5-name NAME] [--bad-blocks LIST] [--inventory list-mtd.json] [--write-mode LABEL=MODE] --write LABEL=PATH ... [--target-tool NAME] [--json]"
}

#[cfg(test)]
mod tests {
    use super::*;

    const FDT_BEGIN: u32 = 1;
    const FDT_END_NODE: u32 = 2;
    const FDT_PROP: u32 = 3;
    const FDT_END: u32 = 9;

    struct FdtBuilder {
        strings: Vec<u8>,
        st: Vec<u8>,
    }

    impl FdtBuilder {
        fn new() -> Self {
            Self {
                strings: Vec::new(),
                st: Vec::new(),
            }
        }

        fn push_u32(&mut self, v: u32) {
            self.st.extend_from_slice(&v.to_be_bytes());
        }

        fn name(&mut self, name: &str) {
            self.push_u32(FDT_BEGIN);
            self.st.extend_from_slice(name.as_bytes());
            self.st.push(0);
            while !self.st.len().is_multiple_of(4) {
                self.st.push(0);
            }
        }

        fn end(&mut self) {
            self.push_u32(FDT_END_NODE);
        }

        fn prop(&mut self, name: &str, value: &[u8]) {
            let off = self.strings.len() as u32;
            self.strings.extend_from_slice(name.as_bytes());
            self.strings.push(0);
            self.push_u32(FDT_PROP);
            self.push_u32(value.len() as u32);
            self.push_u32(off);
            self.st.extend_from_slice(value);
            while !self.st.len().is_multiple_of(4) {
                self.st.push(0);
            }
        }

        fn finish(mut self) -> Vec<u8> {
            self.push_u32(FDT_END);
            let off_struct = 40u32;
            let size_struct = self.st.len() as u32;
            let off_strings = off_struct + size_struct;
            let size_strings = self.strings.len() as u32;
            let total = off_strings + size_strings;
            let mut out = Vec::with_capacity(total as usize);
            for field in [
                crate::FDT_MAGIC,
                total,
                off_struct,
                off_strings,
                40,
                17,
                16,
                0,
                size_strings,
                size_struct,
            ] {
                out.extend_from_slice(&field.to_be_bytes());
            }
            out.extend_from_slice(&self.st);
            out.extend_from_slice(&self.strings);
            out
        }
    }

    fn build_uboot_fit(payload: &[u8], tamper: bool, ignore: bool, no_hash: bool) -> Vec<u8> {
        let mut b = FdtBuilder::new();
        b.name("");
        b.name("images");
        b.name("uboot");
        b.prop("data", payload);
        b.prop("type", b"firmware\0");
        b.prop("arch", b"arm\0");
        b.prop("os", b"u-boot\0");
        b.prop("compression", b"none\0");
        b.prop("load", &0x4200_0000u32.to_be_bytes());
        b.prop("entry", &0x4200_0000u32.to_be_bytes());
        if !no_hash {
            b.name("hash-1");
            b.prop("algo", b"crc32\0");
            let mut crc = crc32(payload);
            if tamper {
                crc ^= 1;
            }
            b.prop("value", &crc.to_be_bytes());
            if ignore {
                b.prop("ignore", b"");
            }
            b.end();
        }
        b.end();
        b.end();
        b.name("configurations");
        b.prop("default", b"conf-1\0");
        b.name("conf-1");
        b.prop("description", b"test\0");
        b.prop("firmware", b"uboot\0");
        b.end();
        b.end();
        b.end();
        b.finish()
    }

    #[test]
    fn crc_and_sha_vectors() {
        assert_eq!(crc32(b"123456789"), 0xcbf4_3926);
        assert_eq!(
            sha256_hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        assert_eq!(
            sha256_hex(b""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
    }

    #[test]
    fn uboot_fit_accepts_exact_payload() -> Result<(), Box<dyn std::error::Error>> {
        let payload = b"u-boot-proper-test-payload";
        let fit = build_uboot_fit(payload, false, false, false);
        let rec = verify_uboot_fit(&fit, payload)?;
        assert_eq!(rec.node, "uboot");
        assert_eq!(rec.bytes, payload.len() as u64);
        assert_eq!(rec.hash_nodes, vec!["hash-1"]);
        Ok(())
    }

    #[test]
    fn uboot_fit_rejects_tamper_ignore_and_missing_hash() {
        let payload = b"u-boot-proper-test-payload";
        assert!(verify_uboot_fit(&build_uboot_fit(payload, true, false, false), payload).is_err());
        assert!(verify_uboot_fit(&build_uboot_fit(payload, false, true, false), payload).is_err());
        assert!(verify_uboot_fit(&build_uboot_fit(payload, false, false, true), payload).is_err());
        assert!(verify_uboot_fit(&build_uboot_fit(payload, false, false, false), b"other").is_err());
    }

    #[allow(clippy::too_many_arguments)]
    fn build_linux_fit_ext(
        payloads: [&[u8]; 3],
        kernel_load: u32,
        kernel_entry: u32,
        kernel_arch: &str,
        kernel_os: &str,
        fdt_load: u32,
        config_hash: bool,
        compat: &[&str],
    ) -> Vec<u8> {
        let mut b = FdtBuilder::new();
        b.name("");
        b.name("images");
        for (name, typ, payload) in [
            ("kernel-1", "kernel", payloads[0]),
            ("fdt-v851se-yunlian.dtb", "flat_dt", payloads[1]),
            ("ramdisk-1", "ramdisk", payloads[2]),
        ] {
            b.name(name);
            b.prop("data", payload);
            b.prop("type", format!("{typ}\0").as_bytes());
            b.prop("compression", b"none\0");
            let (arch, os) = if typ == "kernel" {
                (kernel_arch, kernel_os)
            } else {
                ("arm", "linux")
            };
            b.prop("arch", format!("{arch}\0").as_bytes());
            b.prop("os", format!("{os}\0").as_bytes());
            if typ == "kernel" {
                b.prop("load", &kernel_load.to_be_bytes());
                b.prop("entry", &kernel_entry.to_be_bytes());
            } else if typ == "flat_dt" {
                b.prop("load", &fdt_load.to_be_bytes());
            }
            b.name("hash-1");
            b.prop("algo", b"crc32\0");
            b.prop("value", &crc32(payload).to_be_bytes());
            b.end();
            b.end();
        }
        b.end();
        b.name("configurations");
        b.prop("default", b"conf-v851se-yunlian.dtb\0");
        b.name("conf-v851se-yunlian.dtb");
        b.prop("description", b"test\0");
        let mut compat_bytes = Vec::new();
        for item in compat {
            compat_bytes.extend_from_slice(item.as_bytes());
            compat_bytes.push(0);
        }
        b.prop("compatible", &compat_bytes);
        b.prop("kernel", b"kernel-1\0");
        b.prop("fdt", b"fdt-v851se-yunlian.dtb\0");
        b.prop("ramdisk", b"ramdisk-1\0");
        if config_hash {
            b.name("hash-1");
            b.prop("algo", b"crc32\0");
            b.end();
        }
        b.end();
        b.end();
        b.end();
        b.finish()
    }

    fn build_linux_fit(payloads: [&[u8]; 3]) -> Vec<u8> {
        build_linux_fit_ext(
            payloads,
            0x4000_8000,
            0x4000_8000,
            "arm",
            "linux",
            0x4300_0000,
            true,
            &[
                "catplay,v851se-yunlian",
                "allwinner,v851se",
                "allwinner,sun8i-v853",
            ],
        )
    }

    #[test]
    fn linux_fit_verifies_three_images() -> Result<(), Box<dyn std::error::Error>> {
        let fit = build_linux_fit([b"kernel", b"dtb", b"rootfs"]);
        let images = verify_linux_fit(&fit)?;
        assert_eq!(images.len(), 3);
        assert_eq!(images[0].node, "kernel-1");
        assert_eq!(images[1].node, "fdt-v851se-yunlian.dtb");
        assert_eq!(images[2].node, "ramdisk-1");
        Ok(())
    }

    #[test]
    fn linux_fit_rejects_missing_or_wrong_properties() {
        let p = [&b"kernel"[..], &b"dtb"[..], &b"rootfs"[..]];
        let good = build_linux_fit([b"kernel", b"dtb", b"rootfs"]);
        assert!(verify_linux_fit(&good).is_ok());
        let cases = [
            build_linux_fit_ext(p, 0x4000_8000, 0x4000_8000, "arm", "linux", 0x4300_0000, true, &["other"]),
            build_linux_fit_ext(p, 0x4000_8000, 0x4000_8000, "arm", "linux", 0x4300_0000, false, &["catplay,v851se-yunlian", "allwinner,v851se", "allwinner,sun8i-v853"]),
            build_linux_fit_ext(p, 0x4000_0000, 0x4000_8000, "arm", "linux", 0x4300_0000, true, &["catplay,v851se-yunlian", "allwinner,v851se", "allwinner,sun8i-v853"]),
            build_linux_fit_ext(p, 0x4000_8000, 0x4000_0000, "arm", "linux", 0x4300_0000, true, &["catplay,v851se-yunlian", "allwinner,v851se", "allwinner,sun8i-v853"]),
            build_linux_fit_ext(p, 0x4000_8000, 0x4000_8000, "aarch64", "linux", 0x4300_0000, true, &["catplay,v851se-yunlian", "allwinner,v851se", "allwinner,sun8i-v853"]),
            build_linux_fit_ext(p, 0x4000_8000, 0x4000_8000, "arm", "u-boot", 0x4300_0000, true, &["catplay,v851se-yunlian", "allwinner,v851se", "allwinner,sun8i-v853"]),
            build_linux_fit_ext(p, 0x4000_8000, 0x4000_8000, "arm", "linux", 0x4200_0000, true, &["catplay,v851se-yunlian", "allwinner,v851se", "allwinner,sun8i-v853"]),
        ];
        for fit in cases {
            assert!(verify_linux_fit(&fit).is_err());
        }
    }

    fn put_be32(buf: &mut [u8], off: usize, value: u32) {
        buf[off..off + 4].copy_from_slice(&value.to_be_bytes());
    }

    fn put_be64(buf: &mut [u8], off: usize, value: u64) {
        buf[off..off + 8].copy_from_slice(&value.to_be_bytes());
    }

    fn build_test_ubi(
        pebs: usize,
        image_seq: u32,
        volume_name: &str,
        flags: u8,
        break_ec_crc: bool,
        break_vid_crc: bool,
    ) -> Vec<u8> {
        let peb = ERASEBLOCK_SIZE as usize;
        let mut img = vec![0u8; pebs * peb];
        let reserved = (pebs - 2) as u32;
        for i in 0..pebs {
            let base = i * peb;
            img[base..base + 4].copy_from_slice(b"UBI#");
            img[base + 4] = 1;
            put_be64(&mut img, base + 8, 0);
            put_be32(&mut img, base + 16, 2048);
            put_be32(&mut img, base + 20, 4096);
            put_be32(&mut img, base + 24, image_seq);
            let ec_crc = ubi_crc32(&img[base..base + 60]);
            put_be32(&mut img, base + 60, if break_ec_crc && i == 0 { ec_crc ^ 1 } else { ec_crc });
            let vo = base + 2048;
            img[vo..vo + 4].copy_from_slice(b"UBI!");
            img[vo + 4] = 1;
            img[vo + 5] = 1;
            img[vo + 6] = 0;
            if i < 2 {
                img[vo + 7] = UBI_LAYOUT_VOLUME_COMPAT;
                put_be32(&mut img, vo + 8, UBI_LAYOUT_VOLUME_ID);
                put_be32(&mut img, vo + 12, i as u32);
            } else {
                img[vo + 7] = 0;
                put_be32(&mut img, vo + 8, 0);
                put_be32(&mut img, vo + 12, (i - 2) as u32);
            }
            let vid_crc = ubi_crc32(&img[vo..vo + 60]);
            put_be32(
                &mut img,
                vo + 60,
                if break_vid_crc && i == 2 { vid_crc ^ 1 } else { vid_crc },
            );
            if i < 2 {
                let vt = base + 4096;
                for r in 0..UBI_VTBL_MAX_RECORDS {
                    let rec = vt + r * UBI_VTBL_RECORD_SIZE;
                    if r == 0 {
                        put_be32(&mut img, rec, reserved);
                        put_be32(&mut img, rec + 4, 1);
                        img[rec + 12] = 1;
                        let name = volume_name.as_bytes();
                        img[rec + 14..rec + 16].copy_from_slice(&(name.len() as u16).to_be_bytes());
                        img[rec + 16..rec + 16 + name.len()].copy_from_slice(name);
                        img[rec + 144] = flags;
                    }
                    let crc = ubi_crc32(&img[rec..rec + 168]);
                    put_be32(&mut img, rec + 168, crc);
                }
            }
        }
        img
    }

    #[test]
    fn ubi_verifies_crcs_layout_volume_and_persist_flags() -> Result<(), Box<dyn std::error::Error>> {
        let spec = build_test_ubi(16, 599_367_326, "persist", 1, false, false);
        let check = verify_ubi(&spec)?;
        assert_eq!(check.pebs, 16);
        assert_eq!(check.image_seq, 599_367_326);
        assert_eq!(check.volume_name, "persist");
        assert_eq!(check.reserved_pebs, 14);
        assert!(check.autoresize);
        assert!(verify_ubi(&build_test_ubi(16, 599_367_326, "persist", 1, true, false)).is_err());
        assert!(verify_ubi(&build_test_ubi(16, 599_367_326, "persist", 1, false, true)).is_err());
        assert!(verify_ubi(&build_test_ubi(16, 599_367_326, "rootfs", 1, false, false)).is_err());
        assert!(verify_ubi(&build_test_ubi(16, 599_367_326, "persist", 0, false, false)).is_err());
        let mut bad_seq = build_test_ubi(16, 599_367_326, "persist", 1, false, false);
        let base = (ERASEBLOCK_SIZE as usize) * 3;
        put_be32(&mut bad_seq, base + 24, 7);
        let ec_crc = ubi_crc32(&bad_seq[base..base + 60]);
        put_be32(&mut bad_seq, base + 60, ec_crc);
        assert!(verify_ubi(&bad_seq).is_err());
        assert!(verify_ubi(b"UBI#").is_err());
        Ok(())
    }

    fn make_test_spl(length: usize) -> Vec<u8> {
        let mut spl = vec![0u8; length];
        spl[0..4].copy_from_slice(&0xea00_0016u32.to_le_bytes());
        spl[4..12].copy_from_slice(b"eGON.BT0");
        spl[16..20].copy_from_slice(&(length as u32).to_le_bytes());
        let mut sum = 0x5f0a_6c39u32;
        for (i, chunk) in spl.chunks(4).enumerate() {
            if i != 3 {
                sum = sum.wrapping_add(u32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]));
            }
        }
        spl[12..16].copy_from_slice(&sum.to_le_bytes());
        spl
    }

    fn make_packed_boot0(spl: &[u8]) -> Vec<u8> {
        let slot = ERASEBLOCK_SIZE as usize;
        let mut img = vec![0xffu8; slot * BOOT0_SLOTS];
        for i in 0..BOOT0_SLOTS {
            img[i * slot..i * slot + spl.len()].copy_from_slice(spl);
        }
        img
    }

    #[test]
    fn boot0_packed_verifies_all_eight_slots() -> Result<(), Box<dyn std::error::Error>> {
        let spl = make_test_spl(57344);
        let packed = make_packed_boot0(&spl);
        let rec = verify_boot0_packed(&packed)?;
        assert_eq!(rec.bytes, 1_048_576);
        assert_eq!(rec.spl_bytes, 57344);
        assert_eq!(rec.slots_valid, 8);
        let mut bad = packed.clone();
        let slot = ERASEBLOCK_SIZE as usize;
        bad[7 * slot + 100] ^= 1;
        assert!(verify_boot0_packed(&bad).is_err());
        let mut bad_tail = packed.clone();
        bad_tail[slot - 1] = 0;
        assert!(verify_boot0_packed(&bad_tail).is_err());
        assert!(verify_boot0_packed(&packed[..packed.len() - 1]).is_err());
        Ok(())
    }

    #[test]
    fn secure_storage_and_capacity_are_rejected() -> Result<(), Box<dyn std::error::Error>> {
        let bad = BTreeSet::new();
        let writes = vec![(
            "secure_storage".to_string(),
            env!("CARGO_MANIFEST_DIR").to_string() + "/Cargo.toml",
        )];
        let Err(err) = build_write_plan("yocto", &writes, &bad, "tool") else {
            return Err("secure_storage was not rejected".into());
        };
        assert!(err.contains("REFUSED"));
        let tmp = std::env::temp_dir().join(format!("v851se-write-set-big-{}", std::process::id()));
        let _ = fs::create_dir_all(&tmp);
        let big = tmp.join("big.bin");
        fs::write(&big, vec![0x55; 3 * 1024 * 1024 + 1])?;
        let writes = vec![("uboot".to_string(), big.to_string_lossy().to_string())];
        assert!(build_write_plan("yocto", &writes, &bad, "tool").is_err());
        let _ = fs::remove_file(&big);
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[test]
    fn plan_skips_bad_blocks_and_rejects_capacity() -> Result<(), Box<dyn std::error::Error>> {
        let tmp = std::env::temp_dir().join(format!("v851se-write-set-{}", std::process::id()));
        let _ = fs::create_dir_all(&tmp);
        let uboot = tmp.join("uboot.itb");
        fs::write(&uboot, vec![0x55; 131_072])?;
        let bad: BTreeSet<u32> = [8].into_iter().collect();
        let writes = vec![("uboot".to_string(), uboot.to_string_lossy().to_string())];
        let plan = build_write_plan("yocto", &writes, &bad, "v851se_mtd_ubi_tool")?;
        assert_eq!(plan.steps[0].assignments, vec![(9, 0)]);
        assert_eq!(plan.steps[0].blocks_skipped_bad, vec![8]);
        assert!(plan.preflight_command.contains("--preflight"));
        let _ = fs::remove_file(&uboot);
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[test]
    fn plan_rejects_duplicate_labels_boot0_size_and_basename_collision()
    -> Result<(), Box<dyn std::error::Error>> {
        let tmp = std::env::temp_dir().join(format!("v851se-write-set-guards-{}", std::process::id()));
        let a_dir = tmp.join("a");
        let b_dir = tmp.join("b");
        let _ = fs::create_dir_all(&a_dir);
        let _ = fs::create_dir_all(&b_dir);
        let uboot = a_dir.join("uboot.itb");
        let fit_a = a_dir.join("img.bin");
        let fit_b = b_dir.join("img.bin");
        fs::write(&uboot, vec![0x55; 131_072])?;
        fs::write(&fit_a, vec![0x66; 131_072])?;
        fs::write(&fit_b, vec![0x77; 131_072])?;
        let bad = BTreeSet::new();
        let dup = vec![
            ("uboot".to_string(), uboot.to_string_lossy().to_string()),
            ("uboot".to_string(), uboot.to_string_lossy().to_string()),
        ];
        assert!(build_write_plan("yocto", &dup, &bad, "tool").is_err());
        let boot0 = tmp.join("boot0.bin");
        fs::write(&boot0, vec![0xaa; 1024])?;
        let writes = vec![("boot0".to_string(), boot0.to_string_lossy().to_string())];
        assert!(build_write_plan("yocto", &writes, &bad, "tool").is_err());
        let collision = vec![
            ("fit_a".to_string(), fit_a.to_string_lossy().to_string()),
            ("fit_b".to_string(), fit_b.to_string_lossy().to_string()),
        ];
        let err = build_write_plan("yocto", &collision, &bad, "tool").err();
        assert!(err.is_some_and(|e| e.contains("basename collision")));
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[test]
    fn plan_preserve_mode_keeps_block_identity_and_skips_bad_block()
    -> Result<(), Box<dyn std::error::Error>> {
        let tmp = std::env::temp_dir().join(format!("v851se-write-set-preserve-{}", std::process::id()));
        let _ = fs::create_dir_all(&tmp);
        let full = tmp.join("uboot-full.bin");
        fs::write(&full, vec![0x44; 3 * 1024 * 1024])?;
        let bad: BTreeSet<u32> = [10].into_iter().collect();
        let writes = vec![("uboot".to_string(), full.to_string_lossy().to_string())];
        let mut modes = BTreeMap::new();
        modes.insert("uboot".to_string(), "preserve".to_string());
        let plan = build_write_plan_with(
            "yocto",
            &writes,
            &bad,
            "v851se_mtd_ubi_tool",
            None,
            &modes,
        )?;
        assert_eq!(plan.steps[0].mode, "preserve");
        assert_eq!(plan.steps[0].assignments.len(), 23);
        assert_eq!(plan.steps[0].assignments[2], (11, 3 * ERASEBLOCK_SIZE));
        assert_eq!(plan.steps[0].blocks_skipped_bad, vec![10]);
        let short = tmp.join("short.bin");
        fs::write(&short, vec![0x44; 131_072])?;
        let writes = vec![("uboot".to_string(), short.to_string_lossy().to_string())];
        assert!(build_write_plan_with("yocto", &writes, &bad, "tool", None, &modes).is_err());
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[test]
    fn plan_orders_payloads_before_live_uboot() -> Result<(), Box<dyn std::error::Error>> {
        let tmp = std::env::temp_dir().join(format!("v851se-write-set-order-{}", std::process::id()));
        let _ = fs::create_dir_all(&tmp);
        let uboot = tmp.join("uboot.itb");
        let fit_a = tmp.join("fit-a.bin");
        let fit_b = tmp.join("fit-b.bin");
        let persist = tmp.join("persist.ubi");
        fs::write(&uboot, vec![0x55; 131_072])?;
        fs::write(&fit_a, vec![0x66; 131_072])?;
        fs::write(&fit_b, vec![0x77; 131_072])?;
        fs::write(&persist, vec![0x5a; 131_072])?;
        let writes = vec![
            ("uboot".to_string(), uboot.to_string_lossy().to_string()),
            ("fit_a".to_string(), fit_a.to_string_lossy().to_string()),
            ("fit_b".to_string(), fit_b.to_string_lossy().to_string()),
            ("persist".to_string(), persist.to_string_lossy().to_string()),
        ];
        let plan = build_write_plan_with(
            "yocto",
            &writes,
            &BTreeSet::new(),
            "v851se_mtd_ubi_tool",
            Some("persist"),
            &BTreeMap::new(),
        )?;
        let labels: Vec<&str> = plan.steps.iter().map(|s| s.label.as_str()).collect();
        assert_eq!(labels, vec!["fit_a", "fit_b", "persist", "uboot"]);
        let mtds: Vec<u32> = plan.steps.iter().map(|s| s.mtd).collect();
        assert_eq!(mtds, vec![3, 4, 5, 1]);
        let preflight = plan.preflight_command;
        let pos = |needle: &str| -> Result<usize, Box<dyn std::error::Error>> {
            preflight
                .find(needle)
                .ok_or_else(|| format!("preflight missing {needle}").into())
        };
        let pos_fit_a = pos("/dev/mtd3")?;
        let pos_fit_b = pos("/dev/mtd4")?;
        let pos_persist = pos("/dev/mtd5")?;
        let pos_uboot = pos("/dev/mtd1")?;
        assert!(pos_fit_a < pos_fit_b && pos_fit_b < pos_persist && pos_persist < pos_uboot);
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[test]
    fn plan_mtd5_device_label_and_chip_global_bad_block()
    -> Result<(), Box<dyn std::error::Error>> {
        let tmp = std::env::temp_dir().join(format!("v851se-write-set-mtd5-{}", std::process::id()));
        let _ = fs::create_dir_all(&tmp);
        let ubi = tmp.join("persist.ubi");
        fs::write(&ubi, vec![0x5a; 2_097_152])?;
        let bad: BTreeSet<u32> = [972].into_iter().collect();
        let writes = vec![("persist".to_string(), ubi.to_string_lossy().to_string())];
        let plan = build_write_plan_with(
            "yocto",
            &writes,
            &bad,
            "v851se_mtd_ubi_tool",
            Some("persist"),
            &BTreeMap::new(),
        )?;
        assert_eq!(plan.steps[0].expect_name, "persist");
        assert_eq!(plan.steps[0].assignments.len(), 16);
        assert_eq!(plan.steps[0].blocks_skipped_bad, vec![972]);
        assert!(plan.steps[0].write_command.contains("--expect-name persist"));
        let writes = vec![("ubi".to_string(), ubi.to_string_lossy().to_string())];
        let restore = build_write_plan_with(
            "stage-n1",
            &writes,
            &bad,
            "v851se_mtd_ubi_tool",
            Some("persist"),
            &BTreeMap::new(),
        )?;
        assert_eq!(restore.steps[0].label, "ubi");
        assert_eq!(restore.steps[0].expect_name, "persist");
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    #[test]
    fn boot0_plan_is_fixed_and_skips_bad_without_shift() -> Result<(), Box<dyn std::error::Error>> {
        let tmp = std::env::temp_dir().join(format!("v851se-write-set-boot0-{}", std::process::id()));
        let _ = fs::create_dir_all(&tmp);
        let boot0 = tmp.join("boot0.bin");
        fs::write(&boot0, vec![0xaa; 8 * ERASEBLOCK_SIZE as usize])?;
        let bad: BTreeSet<u32> = [2].into_iter().collect();
        let writes = vec![("boot0".to_string(), boot0.to_string_lossy().to_string())];
        let plan = build_write_plan("yocto", &writes, &bad, "v851se_mtd_ubi_tool")?;
        assert_eq!(plan.steps[0].mode, "fixed");
        assert_eq!(plan.steps[0].assignments.len(), 7);
        assert_eq!(plan.steps[0].assignments[2], (3, 3 * ERASEBLOCK_SIZE));
        assert_eq!(plan.steps[0].blocks_skipped_bad, vec![2]);
        let _ = fs::remove_file(&boot0);
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }

    fn valid_inventory_json(mtd5_name: &str, local_bad: &[u32]) -> String {
        let bad = local_bad
            .iter()
            .map(u32::to_string)
            .collect::<Vec<_>>()
            .join(",");
        format!(
            r#"{{
  "mtds":[
    {{"bad_blocks":[],"name":"boot0","size":1048576,"erasesize":131072,"index":0,"writesize":2048,"oobsize":64,"offset":0}},
    {{"index":1,"name":"uboot","size":3145728,"erasesize":131072,"writesize":2048,"oobsize":64,"offset":1048576,"bad_blocks":[]}},
    {{"index":2,"name":"secure_storage","size":1048576,"erasesize":131072,"writesize":2048,"oobsize":64,"offset":4194304,"bad_blocks":[]}},
    {{"index":3,"name":"fit_a","size":16777216,"erasesize":131072,"writesize":2048,"oobsize":64,"offset":5242880,"bad_blocks":[]}},
    {{"index":4,"name":"fit_b","size":16777216,"erasesize":131072,"writesize":2048,"oobsize":64,"offset":22020096,"bad_blocks":[]}},
    {{"offset":38797312,"bad_blocks":[{bad}],"oobsize":64,"writesize":2048,"erasesize":131072,"size":95420416,"name":"{mtd5_name}","index":5}}
  ]
}}"#
        )
    }

    #[test]
    fn parses_list_mtd_inventory_json_robustly() -> Result<(), Box<dyn std::error::Error>> {
        let json = valid_inventory_json("persist", &[676]);
        let inv = parse_inventory(&json, "yocto")?;
        assert_eq!(inv.bad_blocks, [972].into_iter().collect());
        assert_eq!(inv.mtd5_name, "persist");
        let reordered = json.replace("\"mtds\":[{", "\"mtds\":[{\"extra\":true,");
        let bad = parse_list_mtd_inventory(&reordered, "yocto")?;
        assert_eq!(bad, [972].into_iter().collect());
        let missing = json.replace("\"bad_blocks\":[676]", "\"x\":[676]");
        assert!(parse_list_mtd_inventory(&missing, "yocto").is_err());
        let unknown = json.replace("\"name\":\"uboot\"", "\"name\":\"not_uboot\"");
        assert!(parse_list_mtd_inventory(&unknown, "yocto").is_err());
        assert!(parse_list_mtd_inventory("{bad json", "yocto").is_err());
        Ok(())
    }
}
