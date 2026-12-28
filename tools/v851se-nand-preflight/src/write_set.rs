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
    "CONFIG_WATCHDOG_AUTOSTART=y",
];

const SPL_REQUIRED_STRINGS: &[&str] = &[
    "FIT image missing required hash\n",
    "FIT image hash is marked ignored\n",
    "## Checking hash(es) for Image ",
    "No raw-image fallback: vendor sunxi-package is not a FIT.\n",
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

/// Result of verifying the complete write set.
#[derive(Debug, Clone)]
pub struct WriteSetReport {
    /// True if all checks passed.
    pub ok: bool,
    /// SPL eGON length.
    pub spl_bytes: u64,
    /// SPL eGON SHA-256.
    pub spl_sha256: String,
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
    /// Persist UBI length.
    pub ubi_bytes: u64,
    /// Persist UBI SHA-256.
    pub ubi_sha256: String,
    /// Number of 128 KiB PEBs in the UBI image.
    pub ubi_pebs: u64,
    /// Non-fatal notes.
    pub notes: Vec<String>,
}

impl WriteSetReport {
    /// Render a stable JSON report for artifact receipts.
    pub fn to_json(&self) -> String {
        let mut out = String::new();
        let _ = write!(
            &mut out,
            "{{\n  \"ok\": {},\n  \"spl\": {{\"bytes\": {}, \"sha256\": {}}},\n  \"uboot_proper\": {{\"bytes\": {}, \"sha256\": {}}},\n  \"uboot_fit\": {{\"bytes\": {}, \"sha256\": {}, \"image\": {}}},\n  \"fit\": {{\"bytes\": {}, \"sha256\": {}, \"images\": [",
            self.ok,
            self.spl_bytes,
            json_str(&self.spl_sha256),
            self.uboot_bytes,
            json_str(&self.uboot_sha256),
            self.uboot_fit_bytes,
            json_str(&self.uboot_fit_sha256),
            fit_image_json(&self.uboot_fit_image),
            self.fit_bytes,
            json_str(&self.fit_sha256),
        );
        for (i, image) in self.fit_images.iter().enumerate() {
            if i > 0 {
                out.push_str(", ");
            }
            out.push_str(&fit_image_json(image));
        }
        let _ = write!(
            &mut out,
            "]}},\n  \"ubi\": {{\"bytes\": {}, \"sha256\": {}, \"pebs\": {}}},\n  \"notes\": [",
            self.ubi_bytes,
            json_str(&self.ubi_sha256),
            self.ubi_pebs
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

fn check_egon(spl: &[u8], config_text: &str) -> Result<Vec<String>, String> {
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
            sum = sum.wrapping_add(u32::from_le_bytes([word[0], word[1], word[2], word[3]]));
        }
    }
    if sum != stored {
        return Err(format!(
            "SPL eGON checksum mismatch: stored {stored:#010x}, computed {sum:#010x}"
        ));
    }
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
    let mut missing_strings = Vec::new();
    for needle in SPL_REQUIRED_STRINGS {
        if !contains_bytes(spl, needle.as_bytes()) {
            missing_strings.push(*needle);
        }
    }
    if !missing_strings.is_empty() {
        return Err(format!(
            "SPL binary missing compiled requirement strings: {}",
            missing_strings.join(", ")
        ));
    }
    let notes = vec![
        "SPL eGON checksum valid".to_string(),
        "SPL resolved config requires FIT + non-ignored image hashes + CRC32 + no raw/legacy fallback"
            .to_string(),
        "SPL binary contains mandatory-hash and no-raw-fallback strings".to_string(),
    ];
    Ok(notes)
}

fn contains_bytes(haystack: &[u8], needle: &[u8]) -> bool {
    !needle.is_empty() && haystack.windows(needle.len()).any(|w| w == needle)
}

fn verify_uboot_fit(
    fit_bytes: &[u8],
    uboot: &[u8],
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
    if image_type != "firmware"
        || os != "u-boot"
        || arch != "arm"
        || compression != "none"
    {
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
    if payload != uboot {
        return Err(format!(
            "{context}: FIT payload differs from built U-Boot proper ({} vs {} bytes)",
            payload.len(),
            uboot.len()
        ));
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

fn verify_linux_fit(fit_bytes: &[u8]) -> Result<Vec<FitImageRecord>, String> {
    if fit_bytes.len() as u64 > 0x0100_0000 {
        return Err(format!(
            "Linux FIT {} bytes exceeds 16 MiB slot",
            fit_bytes.len()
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
    require_prop_str(config, "description", "/configurations/default")?;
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
        let context = format!("/images/{image_name}");
        let image_type = require_prop_str(image, "type", &context)?;
        let compression = require_prop_str(image, "compression", &context)?;
        if image_type != expected_type || compression != "none" {
            return Err(format!(
                "{context}: expected type={expected_type} compression=none, got {image_type}/{compression}"
            ));
        }
        if let Some(load) = image.prop_u32("load")? {
            if expected_type == "kernel" && load != 0x4000_8000 {
                return Err(format!("{context}: kernel load {load:#010x} != 0x40008000"));
            }
            if expected_type == "flat_dt" && load != 0x4300_0000 {
                return Err(format!("{context}: FDT load {load:#010x} != 0x43000000"));
            }
        }
        let payload = embedded_payload(image, &context)?;
        let hash_nodes = verify_hash_nodes(image, payload, &context)?;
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

fn verify_ubi(ubi: &[u8]) -> Result<u64, String> {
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
    for index in 0..count {
        let base = index * peb;
        if &ubi[base..base + 4] != b"UBI#" {
            return Err(format!("UBI PEB {index} missing UBI# EC magic"));
        }
        let vid_off = u32::from_be_bytes([
            ubi[base + 16],
            ubi[base + 17],
            ubi[base + 18],
            ubi[base + 19],
        ]);
        let data_off = u32::from_be_bytes([
            ubi[base + 20],
            ubi[base + 21],
            ubi[base + 22],
            ubi[base + 23],
        ]);
        if vid_off != PAGE_SIZE as u32 || data_off != 2 * PAGE_SIZE as u32 {
            return Err(format!(
                "UBI PEB {index} vid/data offset {vid_off}/{data_off} != 2048/4096"
            ));
        }
    }
    Ok(count as u64)
}

/// Verify the complete write set from files on disk.
pub fn verify_write_set(
    spl_path: &Path,
    spl_config_path: &Path,
    uboot_path: &Path,
    uboot_fit_path: &Path,
    fit_path: &Path,
    ubi_path: &Path,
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

    let mut notes = check_egon(&spl, &config)?;
    for needle in UBOOT_REQUIRED_STRINGS {
        if !contains_bytes(&uboot, needle.as_bytes()) {
            return Err(format!(
                "U-Boot proper binary missing required runtime string {needle:?}"
            ));
        }
    }
    let uboot_image = verify_uboot_fit(&uboot_fit, &uboot)?;
    let fit_images = verify_linux_fit(&fit)?;
    let ubi_pebs = verify_ubi(&ubi)?;
    if verify_ubi(&ubi)? != 16 {
        notes.push("UBI image is not the 16-PEB 2 MiB minimal persist image".to_string());
    }
    notes.push("host parsing only; no BootROM, U-Boot, kernel, NAND or hardware boot was executed".to_string());
    Ok(WriteSetReport {
        ok: true,
        spl_bytes: spl.len() as u64,
        spl_sha256: sha256_hex(&spl),
        uboot_bytes: uboot.len() as u64,
        uboot_sha256: sha256_hex(&uboot),
        uboot_fit_bytes: uboot_fit.len() as u64,
        uboot_fit_sha256: sha256_hex(&uboot_fit),
        uboot_fit_image: uboot_image,
        fit_bytes: fit.len() as u64,
        fit_sha256: sha256_hex(&fit),
        fit_images,
        ubi_bytes: ubi.len() as u64,
        ubi_sha256: sha256_hex(&ubi),
        ubi_pebs,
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

/// Parse `v851se_mtd_ubi_tool --list-mtd` JSON and return global bad blocks.
pub fn parse_list_mtd_inventory(json: &str, layout: &str) -> Result<BTreeSet<u32>, String> {
    let mut set = BTreeSet::new();
    let mut search = json;
    while let Some(pos) = search.find("\"name\"") {
        let after = &search[pos + 6..];
        let colon = after
            .find(':')
            .ok_or_else(|| "inventory: missing ':' after name".to_string())?;
        let rest = after[colon + 1..].trim_start();
        let rest = rest
            .strip_prefix('"')
            .ok_or_else(|| "inventory: name is not a string".to_string())?;
        let end = rest
            .find('"')
            .ok_or_else(|| "inventory: unterminated name".to_string())?;
        let name = &rest[..end];
        search = &rest[end + 1..];
        let bad_marker = "\"bad_blocks\"";
        let Some(bad_pos) = search.find(bad_marker) else {
            continue;
        };
        let bad_after = &search[bad_pos + bad_marker.len()..];
        let open = bad_after
            .find('[')
            .ok_or_else(|| "inventory: bad_blocks missing '['".to_string())?;
        let close = bad_after[open + 1..]
            .find(']')
            .ok_or_else(|| "inventory: bad_blocks missing ']'".to_string())?;
        let list = &bad_after[open + 1..open + 1 + close];
        search = &bad_after[open + 1 + close + 1..];
        let idx = match partition_index(name, layout) {
            Ok(i) => i,
            Err(_) => {
                if list.trim().is_empty() {
                    continue;
                }
                return Err(format!(
                    "inventory: bad_blocks for unknown partition {name:?}"
                ));
            }
        };
        let first_block = FIXED_PARTITIONS[idx].range.start / ERASEBLOCK_SIZE;
        for raw in list.split(',').map(str::trim).filter(|s| !s.is_empty()) {
            let local: u32 = raw
                .parse()
                .map_err(|e| format!("inventory: invalid bad block {raw:?}: {e}"))?;
            let global = first_block + u64::from(local);
            if global >= TOTAL_BLOCKS {
                return Err(format!("inventory: block {global} out of range"));
            }
            set.insert(global as u32);
        }
    }
    Ok(set)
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
        "{tool} --write-mtd --dev {dev} --expect-name {name} --expect-size {size} --input {input} --mode {mode}"
    );
    if dry_run {
        cmd.push_str(" --dry-run");
    }
    cmd
}

/// A single planned partition write.
#[derive(Debug, Clone)]
pub struct PlanStep {
    /// Partition label.
    pub label: String,
    /// MTD device index.
    pub mtd: u32,
    /// Partition start offset in bytes.
    pub start: u64,
    /// Partition size in bytes.
    pub size: u64,
    /// Source file path.
    pub source: String,
    /// Source file size.
    pub source_bytes: u64,
    /// Source SHA-256.
    pub source_sha256: String,
    /// `fixed` (Boot0) or `stream` (bad-block skipping).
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
    /// Bad blocks supplied (device-global block numbers).
    pub bad_blocks: Vec<u32>,
    /// Steps in planned write order.
    pub steps: Vec<PlanStep>,
}

impl WritePlan {
    /// Render the plan as JSON.
    pub fn to_json(&self) -> String {
        let mut out = String::new();
        let _ = write!(
            &mut out,
            "{{\n  \"ok\": true,\n  \"layout\": {},\n  \"device\": \"FORESEE F35SQA001G 2048+64 B pages, 64 pages/block, 1024 blocks\",\n  \"block_size\": {},\n  \"bad_blocks\": {:?},\n  \"secure_storage\": {{\"mtd\": 2, \"label\": \"secure_storage\", \"range\": \"0x{:08x}..0x{:08x}\", \"blocks\": \"32..39\", \"policy\": \"never written, erased, overlapped or dumped\"}},\n  \"steps\": [",
            json_str(&self.layout),
            ERASEBLOCK_SIZE,
            self.bad_blocks,
            SECURE_STORAGE_RANGE.start,
            SECURE_STORAGE_RANGE.end().unwrap_or(0),
        );
        for (i, step) in self.steps.iter().enumerate() {
            if i > 0 {
                out.push(',');
            }
            out.push_str("\n    {");
            let _ = write!(
                &mut out,
                "\"label\": {}, \"mtd\": {}, \"start\": \"0x{:08x}\", \"size\": {}, \"source\": {}, \"source_bytes\": {}, \"source_sha256\": {}, \"mode\": {}, \"blocks_needed\": {}, \"assignments\": [",
                json_str(&step.label),
                step.mtd,
                step.start,
                step.size,
                json_str(&step.source),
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
    if writes.is_empty() {
        return Err("nothing to write".to_string());
    }
    let mut steps = Vec::new();
    let mut spans: Vec<(u64, u64, String)> = Vec::new();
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
        let mode = if spec.label == "boot0" { "fixed" } else { "stream" };
        let out_label = if spec.index == 5 {
            layout_label_for_mtd5(layout)?
        } else {
            spec.label
        };
        let mut assignments: Vec<(u32, u64)> = Vec::new();
        if mode == "fixed" {
            for i in 0..blocks_needed {
                let block = first_block + i;
                if block >= last_block_excl {
                    return Err(format!("{label}: fixed image exceeds partition blocks"));
                }
                if bad_blocks.contains(&(block as u32)) {
                    continue;
                }
                assignments.push((block as u32, i * peb));
            }
            if assignments.is_empty() {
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
        let dev = format!("/dev/mtd{}", spec.index);
        let input = format!(
            "/tmp/{}",
            Path::new(source)
                .file_name()
                .and_then(|s| s.to_str())
                .unwrap_or("image.bin")
        );
        let dry_run_command =
            write_step_command(target_tool, &dev, out_label, range.size, &input, mode, true);
        let write_command =
            write_step_command(target_tool, &dev, out_label, range.size, &input, mode, false);
        steps.push(PlanStep {
            label: out_label.to_string(),
            mtd: spec.index,
            start: range.start,
            size: range.size,
            source: source.clone(),
            source_bytes: size,
            source_sha256: sha256_hex(&data),
            mode: mode.to_string(),
            assignments,
            blocks_skipped_bad: skipped,
            expected_readback_sha256: sha256_hex(&readback),
            dry_run_command,
            write_command,
        });
    }
    let _ = DEVICE_SIZE;
    Ok(WritePlan {
        layout: layout.to_string(),
        bad_blocks: bad_blocks.iter().copied().collect(),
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
            let mut json = false;
            while let Some(arg) = iter.next() {
                match arg.as_str() {
                    "--spl" => spl = Some(required(&mut iter, "--spl")?),
                    "--spl-config" => config = Some(required(&mut iter, "--spl-config")?),
                    "--u-boot" => uboot = Some(required(&mut iter, "--u-boot")?),
                    "--uboot-fit" => uboot_fit = Some(required(&mut iter, "--uboot-fit")?),
                    "--fit" => fit = Some(required(&mut iter, "--fit")?),
                    "--ubi" => ubi = Some(required(&mut iter, "--ubi")?),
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
            match verify_write_set(
                Path::new(&spl),
                Path::new(&config),
                Path::new(&uboot),
                Path::new(&uboot_fit),
                Path::new(&fit),
                Path::new(&ubi),
            ) {
                Ok(report) => {
                    if json {
                        Ok(Ok(report.to_json()))
                    } else {
                        let msg = format!(
                            "WRITE-SET VERIFY PASS\n  spl {} B {}\n  uboot {} B {}\n  uboot-fit {} B {} (payload {} {})\n  fit {} B {} ({} images)\n  ubi {} B {} ({} PEBs)",
                            report.spl_bytes,
                            report.spl_sha256,
                            report.uboot_bytes,
                            report.uboot_sha256,
                            report.uboot_fit_bytes,
                            report.uboot_fit_sha256,
                            report.uboot_fit_image.node,
                            report.uboot_fit_image.sha256,
                            report.fit_bytes,
                            report.fit_sha256,
                            report.fit_images.len(),
                            report.ubi_bytes,
                            report.ubi_sha256,
                            report.ubi_pebs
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
            let mut json = false;
            while let Some(arg) = iter.next() {
                match arg.as_str() {
                    "--layout" => layout = required(&mut iter, "--layout")?,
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
                bad.extend(parse_list_mtd_inventory(&text, &layout)?);
            }
            match build_write_plan(&layout, &writes, &bad, &target_tool) {
                Ok(plan) => {
                    if json {
                        Ok(Ok(plan.to_json()))
                    } else {
                        let mut out = format!(
                            "WRITE PLAN layout={} bad_blocks={:?}\n",
                            plan.layout, plan.bad_blocks
                        );
                        for step in &plan.steps {
                            let _ = writeln!(
                                &mut out,
                                "  mtd{} {} @0x{:08x} size={} mode={} src={} blocks={} sha256={}",
                                step.mtd,
                                step.label,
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
    "usage:\n  v851se-write-set verify --spl FILE --spl-config FILE --u-boot FILE --uboot-fit FILE --fit FILE --ubi FILE [--json]\n  v851se-write-set plan [--layout yocto|stage-n1] [--bad-blocks LIST] [--inventory list-mtd.json] --write LABEL=PATH ... [--target-tool NAME] [--json]"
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

    fn build_linux_fit(payloads: [&[u8]; 3]) -> Vec<u8> {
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
            let load = if typ == "kernel" {
                0x4000_8000u32
            } else {
                0x4300_0000u32
            };
            if typ != "ramdisk" {
                b.prop("load", &load.to_be_bytes());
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
        b.prop("kernel", b"kernel-1\0");
        b.prop("fdt", b"fdt-v851se-yunlian.dtb\0");
        b.prop("ramdisk", b"ramdisk-1\0");
        b.end();
        b.end();
        b.end();
        b.finish()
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
        let _ = fs::remove_file(&uboot);
        let _ = fs::remove_dir_all(&tmp);
        Ok(())
    }


    #[test]
    fn ubi_requires_be_offsets_and_magic() -> Result<(), Box<dyn std::error::Error>> {
        let peb = ERASEBLOCK_SIZE as usize;
        let mut img = vec![0u8; peb];
        img[0..4].copy_from_slice(b"UBI#");
        img[16..20].copy_from_slice(&(PAGE_SIZE as u32).to_be_bytes());
        img[20..24].copy_from_slice(&((2 * PAGE_SIZE) as u32).to_be_bytes());
        assert_eq!(verify_ubi(&img)?, 1);
        img[0..4].copy_from_slice(b"NOPE");
        assert!(verify_ubi(&img).is_err());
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

    #[test]
    fn parses_list_mtd_inventory_local_blocks() -> Result<(), Box<dyn std::error::Error>> {
        let json = r#"{
  "mtds":[
    {"index":0,"name":"boot0","size":1048576,"erasesize":131072,"writesize":2048,"oobsize":64,"offset":0,"bad_blocks":[]},
    {"index":5,"name":"persist","size":95420416,"erasesize":131072,"writesize":2048,"oobsize":64,"offset":38797312,"bad_blocks":[380,381]}
  ]
}"#;
        let bad = parse_list_mtd_inventory(json, "yocto")?;
        assert_eq!(bad, [676, 677].into_iter().collect());
        Ok(())
    }
}
