//! Read-only offline NAND geometry and fixed-partition preflight for V851SE
//! builds targeting the soldered FORESEE `F35SQA001G` SPI-NAND.
//!
//! Safety invariants enforced at compile time (`const` assertions) and at
//! runtime on untrusted DTS/DTB/Kconfig inputs:
//! - `secure_storage` (`[0x0040_0000, 0x0050_0000)`, blocks 32..=39) is
//!   protected read-only factory data and may never be overlapped.
//! - Installed `boot0` (`[0x0000_0000, 0x0010_0000)`, blocks 0..=7) and
//!   `uboot` (`[0x0010_0000, 0x0040_0000)`, blocks 8..=31) are protected
//!   read-only boot regions.
//! - Board geometry is FORESEE F35SQA001G (JEDEC `cd:71:71`), 2048+64 byte
//!   pages, 64 pages / 128 KiB eraseblocks, 1024 blocks (128 MiB).
//!
//! No `unsafe`, no panics, and no `unwrap`/`expect` on untrusted input.

#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

/// Verified FORESEE F35SQA001G JEDEC ID bytes (`cd:71:71`).
pub const EXPECTED_JEDEC_MFR: u8 = 0xCD;
/// Second JEDEC ID byte (`0x71`).
pub const EXPECTED_JEDEC_DEVID: u8 = 0x71;
/// Third JEDEC ID byte (`0x71`).
pub const EXPECTED_JEDEC_DEVID2: u8 = 0x71;

/// Main data bytes per SPI-NAND page.
pub const PAGE_SIZE: u64 = 2048;
/// Spare/OOB bytes per SPI-NAND page.
pub const OOB_SIZE: u64 = 64;
/// Pages per eraseblock.
pub const PAGES_PER_BLOCK: u64 = 64;
/// Main data bytes per eraseblock (`128 KiB`).
pub const ERASEBLOCK_SIZE: u64 = 131_072;
/// Total eraseblocks on the device.
pub const TOTAL_BLOCKS: u64 = 1024;
/// Total main pages on the device (`65_536`).
pub const TOTAL_PAGES: u64 = PAGES_PER_BLOCK * TOTAL_BLOCKS;
/// Total main data bytes (`128 MiB`).
pub const DEVICE_SIZE: u64 = 134_217_728;

/// FDT magic header value (big-endian `0xd00dfeed`).
pub const FDT_MAGIC: u32 = 0xD00D_FEED;
const FDT_BEGIN_NODE: u32 = 0x1;
const FDT_END_NODE: u32 = 0x2;
const FDT_PROP: u32 = 0x3;
const FDT_NOP: u32 = 0x4;
const FDT_END: u32 = 0x9;
const MAX_DTB_DEPTH: usize = 64;

/// Half-open byte range `[start, start + size)` on SPI-NAND.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PartitionRange {
    /// Start offset in bytes.
    pub start: u64,
    /// Size in bytes.
    pub size: u64,
}

impl PartitionRange {
    /// Construct a range from byte offset and byte size.
    pub const fn new(start: u64, size: u64) -> Self {
        Self { start, size }
    }

    /// Checked exclusive end byte offset (`start + size`).
    pub const fn end(self) -> Option<u64> {
        self.start.checked_add(self.size)
    }

    /// Return `true` if `self` and `other` overlap on any byte.
    ///
    /// Uses checked addition so `u64` overflow is conservatively treated as
    /// overlapping (`true`).
    pub const fn overlaps(self, other: Self) -> bool {
        if self.size == 0 || other.size == 0 {
            return false;
        }
        let (Some(self_end), Some(other_end)) = (self.end(), other.end()) else {
            return true;
        };
        self.start < other_end && self_end > other.start
    }

    /// Return `true` if both `start` and `size` are aligned to `align`.
    pub const fn is_aligned(self, align: u64) -> bool {
        align != 0 && self.start.is_multiple_of(align) && self.size.is_multiple_of(align)
    }

    /// Return `true` if the range is non-empty and fits within `device_size`.
    pub const fn within_device(self, device_size: u64) -> bool {
        if self.size == 0 {
            return false;
        }
        match self.end() {
            Some(end) => end <= device_size,
            None => false,
        }
    }
}

impl fmt::Display for PartitionRange {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.end() {
            Some(end) => write!(f, "[0x{start:08x}, 0x{end:08x})", start = self.start),
            None => write!(f, "[0x{start:08x}, <overflow +{size:#x}>)", start = self.start, size = self.size),
        }
    }
}

/// Typed SPI-NAND chip geometry.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct NandGeometry {
    /// JEDEC manufacturer ID.
    pub mfr: u8,
    /// JEDEC device ID byte 1.
    pub devid: u8,
    /// Main data bytes per page.
    pub page_size: u64,
    /// Spare/OOB bytes per page.
    pub oob_size: u64,
    /// Pages per eraseblock.
    pub pages_per_block: u64,
    /// Total main pages on the chip.
    pub page_count: u64,
}

/// Canonical board geometry for FORESEE F35SQA001G (`cd:71:71`).
pub const F35SQA001G_GEOMETRY: NandGeometry = NandGeometry {
    mfr: EXPECTED_JEDEC_MFR,
    devid: EXPECTED_JEDEC_DEVID,
    page_size: PAGE_SIZE,
    oob_size: OOB_SIZE,
    pages_per_block: PAGES_PER_BLOCK,
    page_count: TOTAL_PAGES,
};

/// Protected factory `secure_storage` region (`mtd2`, blocks 32..=39).
pub const SECURE_STORAGE_RANGE: PartitionRange = PartitionRange::new(0x0040_0000, 0x0010_0000);
/// Protected installed Boot0 region (`mtd0`, blocks 0..=7).
pub const BOOT0_RANGE: PartitionRange = PartitionRange::new(0x0000_0000, 0x0010_0000);
/// Expected SPL U-Boot FIT slot (first block 8, 24 blocks = 3 MiB).
pub const SPL_UBOOT_FIRST_BLOCK: u64 = 8;
/// Expected SPL U-Boot FIT slot length in eraseblocks.
pub const SPL_UBOOT_BLOCK_COUNT: u64 = 24;

/// Static partition contract entry matching `nand_lib.FIXED_PARTITIONS`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PartitionSpec {
    /// Exact MTD partition label.
    pub label: &'static str,
    /// Expected `/dev/mtdN` index.
    pub index: u32,
    /// Exact byte range.
    pub range: PartitionRange,
    /// Whether the DTS node must carry `read-only;`.
    pub read_only: bool,
    /// Whether overlap with this region is a protected-region violation.
    pub protected: bool,
}

/// Canonical 6-partition F35SQA001G layout matching
/// `tools/v851se-nand-bringup/phase3-flasher/nand_lib.py::FIXED_PARTITIONS`.
pub const FIXED_PARTITIONS: [PartitionSpec; 6] = [
    PartitionSpec {
        label: "boot0",
        index: 0,
        range: BOOT0_RANGE,
        read_only: true,
        protected: true,
    },
    PartitionSpec {
        label: "uboot",
        index: 1,
        range: PartitionRange::new(0x0010_0000, 0x0030_0000),
        read_only: true,
        protected: true,
    },
    PartitionSpec {
        label: "secure_storage",
        index: 2,
        range: SECURE_STORAGE_RANGE,
        read_only: true,
        protected: true,
    },
    PartitionSpec {
        label: "fit_a",
        index: 3,
        range: PartitionRange::new(0x0050_0000, 0x0100_0000),
        read_only: false,
        protected: false,
    },
    PartitionSpec {
        label: "fit_b",
        index: 4,
        range: PartitionRange::new(0x0150_0000, 0x0100_0000),
        read_only: false,
        protected: false,
    },
    PartitionSpec {
        label: "ubi",
        index: 5,
        range: PartitionRange::new(0x0250_0000, 0x05B0_0000),
        read_only: false,
        protected: false,
    },
];

// Helper used exclusively inside compile-time assertions.
const fn str_eq(a: &str, b: &str) -> bool {
    let ab = a.as_bytes();
    let bb = b.as_bytes();
    if ab.len() != bb.len() {
        return false;
    }
    let mut i = 0;
    while i < ab.len() {
        if ab[i] != bb[i] {
            return false;
        }
        i += 1;
    }
    true
}

// Compile-time invariants: the build fails if any constant drifts into an
// overlapping, unaligned, or unprotected layout.
const _: () = {
    assert!(PAGE_SIZE * PAGES_PER_BLOCK == ERASEBLOCK_SIZE);
    assert!(ERASEBLOCK_SIZE * TOTAL_BLOCKS == DEVICE_SIZE);
    assert!(TOTAL_PAGES == PAGES_PER_BLOCK * TOTAL_BLOCKS);
    assert!(F35SQA001G_GEOMETRY.page_size == 2048);
    assert!(F35SQA001G_GEOMETRY.oob_size == 64);
    assert!(F35SQA001G_GEOMETRY.pages_per_block == 64);
    assert!(F35SQA001G_GEOMETRY.mfr == 0xCD);
    assert!(F35SQA001G_GEOMETRY.devid == 0x71);

    assert!(SECURE_STORAGE_RANGE.start == 0x0040_0000);
    assert!(SECURE_STORAGE_RANGE.size == 0x0010_0000);
    assert!(BOOT0_RANGE.start == 0x0000_0000);
    assert!(BOOT0_RANGE.size == 0x0010_0000);

    let spl_slot = PartitionRange::new(
        SPL_UBOOT_FIRST_BLOCK * ERASEBLOCK_SIZE,
        SPL_UBOOT_BLOCK_COUNT * ERASEBLOCK_SIZE,
    );
    assert!(spl_slot.start == FIXED_PARTITIONS[1].range.start);
    assert!(spl_slot.size == FIXED_PARTITIONS[1].range.size);
    assert!(!spl_slot.overlaps(SECURE_STORAGE_RANGE));
    assert!(!spl_slot.overlaps(BOOT0_RANGE));

    let mut cursor: u64 = 0;
    let mut i: usize = 0;
    while i < FIXED_PARTITIONS.len() {
        let p = FIXED_PARTITIONS[i];
        assert!(p.index as usize == i);
        assert!(p.range.is_aligned(ERASEBLOCK_SIZE));
        assert!(p.range.within_device(DEVICE_SIZE));
        assert!(p.range.start == cursor);

        let is_secure = str_eq(p.label, "secure_storage");
        let is_boot0 = str_eq(p.label, "boot0");
        if is_secure {
            assert!(p.range.start == SECURE_STORAGE_RANGE.start);
            assert!(p.range.size == SECURE_STORAGE_RANGE.size);
            assert!(p.read_only && p.protected);
        } else {
            assert!(!p.range.overlaps(SECURE_STORAGE_RANGE));
        }
        if is_boot0 {
            assert!(p.range.start == BOOT0_RANGE.start);
            assert!(p.range.size == BOOT0_RANGE.size);
            assert!(p.read_only && p.protected);
        } else {
            assert!(!p.range.overlaps(BOOT0_RANGE));
        }
        if str_eq(p.label, "uboot") {
            assert!(p.read_only && p.protected);
        }

        let mut j: usize = i + 1;
        while j < FIXED_PARTITIONS.len() {
            assert!(!p.range.overlaps(FIXED_PARTITIONS[j].range));
            j += 1;
        }

        let Some(next) = p.range.end() else {
            panic!("partition range overflow");
        };
        cursor = next;
        i += 1;
    }
    assert!(cursor == DEVICE_SIZE);
};

/// Partition parsed from an untrusted DTS or DTB file.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ParsedPartition {
    /// Device-tree node name (e.g. `uboot@100000`).
    pub node: String,
    /// Partition label (`label` property, or node prefix before `@`).
    pub label: String,
    /// Parsed byte range.
    pub range: PartitionRange,
    /// Whether the `read-only` property was present.
    pub read_only: bool,
}

/// Optional NAND geometry fields parsed from Kconfig or CLI overrides.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct CandidateGeometry {
    /// JEDEC manufacturer ID (`CONFIG_SPL_SUNXI_SPI_NAND_MFR`).
    pub mfr: Option<u64>,
    /// JEDEC device ID (`CONFIG_SPL_SUNXI_SPI_NAND_DEVID`).
    pub devid: Option<u64>,
    /// Page size in bytes (`CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE`).
    pub page_size: Option<u64>,
    /// Spare/OOB bytes per page (`CONFIG_SPL_SUNXI_SPI_NAND_OOB_SIZE`).
    pub oob_size: Option<u64>,
    /// Pages per block (`CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK`).
    pub pages_per_block: Option<u64>,
    /// Total pages (`CONFIG_SPL_SUNXI_SPI_NAND_PAGE_COUNT`).
    pub page_count: Option<u64>,
    /// Explicit eraseblock size override in bytes.
    pub eraseblock_size: Option<u64>,
    /// SPL U-Boot slot first eraseblock (`CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK`).
    pub first_block: Option<u64>,
    /// SPL U-Boot slot eraseblock count (`CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT`).
    pub block_count: Option<u64>,
}

impl CandidateGeometry {
    /// Overlay non-`None` fields from `overrides` onto `self`.
    pub fn with_overrides(self, overrides: Self) -> Self {
        Self {
            mfr: overrides.mfr.or(self.mfr),
            devid: overrides.devid.or(self.devid),
            page_size: overrides.page_size.or(self.page_size),
            oob_size: overrides.oob_size.or(self.oob_size),
            pages_per_block: overrides.pages_per_block.or(self.pages_per_block),
            page_count: overrides.page_count.or(self.page_count),
            eraseblock_size: overrides.eraseblock_size.or(self.eraseblock_size),
            first_block: overrides.first_block.or(self.first_block),
            block_count: overrides.block_count.or(self.block_count),
        }
    }
}

/// Errors returned while parsing untrusted DTS, DTB, or Kconfig inputs.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ParseError(pub String);

impl fmt::Display for ParseError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for ParseError {}

/// Preflight violation reported for a candidate layout or geometry.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Violation {
    /// Machine-readable violation code.
    pub code: &'static str,
    /// Human-readable diagnostic message.
    pub message: String,
}

impl Violation {
    fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
        }
    }
}

/// Outcome of validating a candidate build.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ValidationReport {
    /// `true` iff `violations` is empty.
    pub ok: bool,
    /// Parsed candidate partitions.
    pub partitions: Vec<ParsedPartition>,
    /// All detected layout/geometry violations.
    pub violations: Vec<Violation>,
}

/// Parse a decimal or `0x`/`0X`-prefixed unsigned integer without panicking.
pub fn parse_u64(raw: &str) -> Result<u64, ParseError> {
    let trimmed = raw.trim();
    if let Some(hex) = trimmed
        .strip_prefix("0x")
        .or_else(|| trimmed.strip_prefix("0X"))
    {
        if hex.is_empty() {
            return Err(ParseError(format!("empty hex integer: {raw:?}")));
        }
        u64::from_str_radix(hex, 16)
            .map_err(|e| ParseError(format!("invalid hex integer {raw:?}: {e}")))
    } else if !trimmed.is_empty() {
        trimmed
            .parse::<u64>()
            .map_err(|e| ParseError(format!("invalid decimal integer {raw:?}: {e}")))
    } else {
        Err(ParseError("empty integer value".to_string()))
    }
}

fn strip_dts_comments(input: &str) -> Result<String, ParseError> {
    let bytes = input.as_bytes();
    let mut out = String::with_capacity(input.len());
    let mut i = 0;
    let mut in_string = false;

    while i < bytes.len() {
        let ch = bytes[i];
        if in_string {
            if ch == b'\\' && i + 1 < bytes.len() {
                let s = input
                    .get(i..i + 2)
                    .ok_or_else(|| ParseError("invalid UTF-8 boundary in DTS string".into()))?;
                out.push_str(s);
                i += 2;
                continue;
            }
            if ch == b'"' {
                in_string = false;
            }
            let c = input
                .get(i..)
                .and_then(|s| s.chars().next())
                .ok_or_else(|| ParseError("invalid UTF-8 in DTS".into()))?;
            out.push(c);
            i += c.len_utf8();
            continue;
        }

        if ch == b'"' {
            in_string = true;
            out.push('"');
            i += 1;
        } else if ch == b'/' && i + 1 < bytes.len() && bytes[i + 1] == b'/' {
            i += 2;
            while i < bytes.len() && bytes[i] != b'\n' {
                i += 1;
            }
        } else if ch == b'/' && i + 1 < bytes.len() && bytes[i + 1] == b'*' {
            i += 2;
            let mut closed = false;
            while i + 1 < bytes.len() {
                if bytes[i] == b'*' && bytes[i + 1] == b'/' {
                    i += 2;
                    closed = true;
                    break;
                }
                i += 1;
            }
            if !closed {
                return Err(ParseError("unterminated block comment in DTS".into()));
            }
            out.push(' ');
        } else {
            let c = input
                .get(i..)
                .and_then(|s| s.chars().next())
                .ok_or_else(|| ParseError("invalid UTF-8 in DTS".into()))?;
            out.push(c);
            i += c.len_utf8();
        }
    }
    Ok(out)
}

fn find_matching_brace(text: &str, open_idx: usize) -> Result<usize, ParseError> {
    let bytes = text.as_bytes();
    if bytes.get(open_idx) != Some(&b'{') {
        return Err(ParseError("expected '{'".into()));
    }
    let mut depth: usize = 0;
    let mut in_string = false;
    let mut i = open_idx;
    while i < bytes.len() {
        let b = bytes[i];
        if in_string {
            if b == b'\\' && i + 1 < bytes.len() {
                i += 2;
                continue;
            }
            if b == b'"' {
                in_string = false;
            }
            i += 1;
            continue;
        }
        match b {
            b'"' => in_string = true,
            b'{' => depth = depth.saturating_add(1),
            b'}' => {
                depth = depth.saturating_sub(1);
                if depth == 0 {
                    return Ok(i);
                }
            }
            _ => {}
        }
        i += 1;
    }
    Err(ParseError("unbalanced '{' in DTS".into()))
}

fn find_partitions_block(clean: &str) -> Result<&str, ParseError> {
    let mut search_from = 0;
    while let Some(rel) = clean.get(search_from..).and_then(|s| s.find("partitions")) {
        let idx = search_from + rel;
        let prev_ok = idx == 0
            || clean
                .as_bytes()
                .get(idx - 1)
                .is_some_and(|b| !(b.is_ascii_alphanumeric() || *b == b'_' || *b == b'-'));
        let after = idx + "partitions".len();
        let next_bytes = clean.get(after..).unwrap_or("");
        let ws_len = next_bytes.len() - next_bytes.trim_start().len();
        let brace_idx = after + ws_len;
        if prev_ok && clean.as_bytes().get(brace_idx) == Some(&b'{') {
            let end_idx = find_matching_brace(clean, brace_idx)?;
            return clean
                .get(brace_idx + 1..end_idx)
                .ok_or_else(|| ParseError("invalid partitions slice".into()));
        }
        search_from = after;
    }
    Err(ParseError("no 'partitions { ... }' node found in DTS".into()))
}

fn extract_dts_string_prop(body: &str, prop: &str) -> Option<String> {
    for stmt in body.split(';') {
        let trimmed = stmt.trim();
        let Some(rest) = trimmed.strip_prefix(prop) else {
            continue;
        };
        let rest = rest.trim_start();
        let Some(rest) = rest.strip_prefix('=') else {
            continue;
        };
        let val = rest.trim();
        if let Some(inner) = val.strip_prefix('"').and_then(|s| s.strip_suffix('"')) {
            return Some(inner.to_string());
        }
    }
    None
}

fn extract_dts_reg_pair(body: &str, node_name: &str) -> Result<(u64, u64), ParseError> {
    for stmt in body.split(';') {
        let trimmed = stmt.trim();
        let Some(rest) = trimmed.strip_prefix("reg") else {
            continue;
        };
        let first_after = rest.as_bytes().first();
        if !matches!(first_after, Some(b' ' | b'\t' | b'\r' | b'\n' | b'=')) {
            continue;
        }
        let rest = rest.trim_start();
        let Some(rest) = rest.strip_prefix('=') else {
            continue;
        };
        let rest = rest.trim();
        let Some(inner) = rest.strip_prefix('<').and_then(|s| s.strip_suffix('>')) else {
            return Err(ParseError(format!(
                "partition {node_name:?} reg property is not a single <offset size> cell pair"
            )));
        };
        let cells: Vec<&str> = inner.split_whitespace().collect();
        if cells.len() != 2 {
            return Err(ParseError(format!(
                "partition {node_name:?} expected 2 reg cells, got {}",
                cells.len()
            )));
        }
        let start = parse_u64(cells[0])?;
        let size = parse_u64(cells[1])?;
        return Ok((start, size));
    }
    Err(ParseError(format!(
        "partition {node_name:?} is missing a reg property"
    )))
}

fn has_dts_flag_prop(body: &str, prop: &str) -> bool {
    body.split(';').any(|stmt| stmt.trim() == prop)
}

/// Parse fixed-partition children from an untrusted DTS document.
pub fn parse_dts_partitions(input: &str) -> Result<Vec<ParsedPartition>, ParseError> {
    let clean = strip_dts_comments(input)?;
    let body = find_partitions_block(&clean)?;

    if let Some(compat) = extract_dts_string_prop(body, "compatible") {
        if compat != "fixed-partitions" {
            return Err(ParseError(format!(
                "unexpected partitions compatible value: {compat:?}"
            )));
        }
    }

    let mut parts = Vec::new();
    let mut pos = 0;
    while let Some(rel) = body.get(pos..).and_then(|s| s.find('{')) {
        let open_idx = pos + rel;
        let header = body
            .get(pos..open_idx)
            .ok_or_else(|| ParseError("invalid DTS node header slice".into()))?;
        let close_idx = find_matching_brace(body, open_idx)?;
        let node_body = body
            .get(open_idx + 1..close_idx)
            .ok_or_else(|| ParseError("invalid DTS node body slice".into()))?;
        pos = close_idx + 1;

        let node_name = header
            .split(|c: char| c.is_whitespace() || c == ';' || c == '}')
            .rfind(|tok| !tok.is_empty())
            .unwrap_or("")
            .trim()
            .to_string();
        if node_name.is_empty() || !node_name.contains('@') {
            continue;
        }
        let (start, size) = extract_dts_reg_pair(node_body, &node_name)?;
        let label = extract_dts_string_prop(node_body, "label").unwrap_or_else(|| {
            node_name
                .split('@')
                .next()
                .unwrap_or(&node_name)
                .to_string()
        });
        let read_only = has_dts_flag_prop(node_body, "read-only");
        parts.push(ParsedPartition {
            node: node_name,
            label,
            range: PartitionRange::new(start, size),
            read_only,
        });
    }

    if parts.is_empty() {
        return Err(ParseError(
            "partitions node contains no partition children".into(),
        ));
    }
    Ok(parts)
}

fn read_be_u32(data: &[u8], off: usize) -> Result<u32, ParseError> {
    let end = off
        .checked_add(4)
        .ok_or_else(|| ParseError("DTB offset overflow".into()))?;
    let slice = data
        .get(off..end)
        .ok_or_else(|| ParseError(format!("DTB truncated at offset {off:#x}")))?;
    let arr: [u8; 4] = slice
        .try_into()
        .map_err(|_| ParseError("DTB u32 conversion failed".into()))?;
    Ok(u32::from_be_bytes(arr))
}

fn align4(off: usize) -> Result<usize, ParseError> {
    let bumped = off
        .checked_add(3)
        .ok_or_else(|| ParseError("DTB alignment overflow".into()))?;
    Ok(bumped & !3)
}

fn read_cstr(data: &[u8], off: usize, limit: usize) -> Result<(&str, usize), ParseError> {
    let window = data
        .get(off..limit)
        .ok_or_else(|| ParseError(format!("DTB string offset {off:#x} out of bounds")))?;
    let nul_rel = window
        .iter()
        .position(|b| *b == 0)
        .ok_or_else(|| ParseError("unterminated string in DTB".into()))?;
    let s = std::str::from_utf8(&window[..nul_rel])
        .map_err(|e| ParseError(format!("invalid UTF-8 string in DTB: {e}")))?;
    Ok((s, off + nul_rel + 1))
}

/// Minimal bounds-checked FDT/DTB fixed-partitions parser.
pub fn parse_dtb_partitions(data: &[u8]) -> Result<Vec<ParsedPartition>, ParseError> {
    if data.len() < 40 {
        return Err(ParseError("DTB shorter than 40-byte header".into()));
    }
    let magic = read_be_u32(data, 0)?;
    if magic != FDT_MAGIC {
        return Err(ParseError(format!(
            "not an FDT/DTB blob (magic {magic:#010x})"
        )));
    }
    let totalsize = read_be_u32(data, 4)? as usize;
    let off_struct = read_be_u32(data, 8)? as usize;
    let off_strings = read_be_u32(data, 12)? as usize;
    let size_strings = read_be_u32(data, 32)? as usize;
    let size_struct = read_be_u32(data, 36)? as usize;

    if totalsize > data.len() || totalsize < 40 {
        return Err(ParseError("DTB totalsize out of bounds".into()));
    }
    let struct_end = off_struct
        .checked_add(size_struct)
        .filter(|end| *end <= totalsize)
        .ok_or_else(|| ParseError("DTB struct block out of bounds".into()))?;
    let strings_end = off_strings
        .checked_add(size_strings)
        .filter(|end| *end <= totalsize)
        .ok_or_else(|| ParseError("DTB strings block out of bounds".into()))?;

    struct NodeCtx {
        name: String,
        is_partitions: bool,
        reg: Option<(u64, u64)>,
        label: Option<String>,
        read_only: bool,
    }

    let mut stack: Vec<NodeCtx> = Vec::new();
    let mut parts: Vec<ParsedPartition> = Vec::new();
    let mut pos = off_struct;
    let mut saw_end = false;

    while pos < struct_end {
        let token = read_be_u32(data, pos)?;
        pos = pos
            .checked_add(4)
            .ok_or_else(|| ParseError("DTB struct cursor overflow".into()))?;
        match token {
            FDT_BEGIN_NODE => {
                if stack.len() >= MAX_DTB_DEPTH {
                    return Err(ParseError("DTB exceeds maximum nesting depth".into()));
                }
                let (name, after) = read_cstr(data, pos, struct_end)?;
                pos = align4(after)?;
                stack.push(NodeCtx {
                    name: name.to_string(),
                    is_partitions: name == "partitions",
                    reg: None,
                    label: None,
                    read_only: false,
                });
            }
            FDT_END_NODE => {
                let node = stack
                    .pop()
                    .ok_or_else(|| ParseError("unexpected FDT_END_NODE".into()))?;
                let parent_is_partitions = stack.last().is_some_and(|p| p.is_partitions);
                if parent_is_partitions {
                    let (start, size) = node.reg.ok_or_else(|| {
                        ParseError(format!("DTB partition {:?} missing 8-byte reg", node.name))
                    })?;
                    let label = node.label.unwrap_or_else(|| {
                        node.name
                            .split('@')
                            .next()
                            .unwrap_or(&node.name)
                            .to_string()
                    });
                    parts.push(ParsedPartition {
                        node: node.name,
                        label,
                        range: PartitionRange::new(start, size),
                        read_only: node.read_only,
                    });
                }
            }
            FDT_PROP => {
                let length = read_be_u32(data, pos)? as usize;
                let nameoff = read_be_u32(data, pos + 4)? as usize;
                pos = pos
                    .checked_add(8)
                    .ok_or_else(|| ParseError("DTB prop header overflow".into()))?;
                let val_end = pos
                    .checked_add(length)
                    .filter(|end| *end <= struct_end)
                    .ok_or_else(|| ParseError("DTB property value out of bounds".into()))?;
                let val = data
                    .get(pos..val_end)
                    .ok_or_else(|| ParseError("DTB property slice failed".into()))?;
                let prop_name_off = off_strings
                    .checked_add(nameoff)
                    .ok_or_else(|| ParseError("DTB string offset overflow".into()))?;
                let (prop_name, _) = read_cstr(data, prop_name_off, strings_end)?;
                pos = align4(val_end)?;

                if let Some(cur) = stack.last_mut() {
                    match prop_name {
                        "compatible" => {
                            if val
                                .split(|b| *b == 0)
                                .any(|s| s == b"fixed-partitions")
                            {
                                cur.is_partitions = true;
                            }
                        }
                        "reg" if val.len() == 8 => {
                            let start = read_be_u32(val, 0)? as u64;
                            let size = read_be_u32(val, 4)? as u64;
                            cur.reg = Some((start, size));
                        }
                        "label" => {
                            let end = val.iter().position(|b| *b == 0).unwrap_or(val.len());
                            let s = std::str::from_utf8(&val[..end]).map_err(|e| {
                                ParseError(format!("invalid UTF-8 in DTB label: {e}"))
                            })?;
                            cur.label = Some(s.to_string());
                        }
                        "read-only" => {
                            cur.read_only = true;
                        }
                        _ => {}
                    }
                }
            }
            FDT_NOP => continue,
            FDT_END => {
                saw_end = true;
                break;
            }
            other => {
                return Err(ParseError(format!("unknown FDT token {other:#x}")));
            }
        }
    }

    if !saw_end {
        return Err(ParseError("DTB missing FDT_END token".into()));
    }
    if !stack.is_empty() {
        return Err(ParseError("DTB has unclosed node(s)".into()));
    }
    if parts.is_empty() {
        return Err(ParseError("no fixed-partitions found in DTB".into()));
    }
    Ok(parts)
}

/// Auto-detect DTB vs DTS by magic header and parse fixed partitions.
pub fn parse_layout_bytes(bytes: &[u8]) -> Result<Vec<ParsedPartition>, ParseError> {
    if bytes.len() >= 4 && read_be_u32(bytes, 0)? == FDT_MAGIC {
        parse_dtb_partitions(bytes)
    } else {
        let text = std::str::from_utf8(bytes)
            .map_err(|e| ParseError(format!("layout is neither valid DTB nor UTF-8 DTS: {e}")))?;
        parse_dts_partitions(text)
    }
}

/// Parse SPI-NAND geometry settings from a U-Boot defconfig or `.config`.
pub fn parse_kconfig_geometry(input: &str) -> Result<CandidateGeometry, ParseError> {
    let mut geo = CandidateGeometry::default();
    for (lineno, line) in input.lines().enumerate() {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }
        let Some((key, val)) = trimmed.split_once('=') else {
            continue;
        };
        let key = key.trim();
        let val = val.trim().trim_matches('"');
        let target = match key {
            "CONFIG_SPL_SUNXI_SPI_NAND_MFR" => &mut geo.mfr,
            "CONFIG_SPL_SUNXI_SPI_NAND_DEVID" => &mut geo.devid,
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE" => &mut geo.page_size,
            "CONFIG_SPL_SUNXI_SPI_NAND_OOB_SIZE" => &mut geo.oob_size,
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK" => &mut geo.pages_per_block,
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_COUNT" => &mut geo.page_count,
            "CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK" => &mut geo.first_block,
            "CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT" => &mut geo.block_count,
            _ => continue,
        };
        let parsed = parse_u64(val).map_err(|e| {
            ParseError(format!("line {}: invalid value for {key}: {e}", lineno + 1))
        })?;
        *target = Some(parsed);
    }
    Ok(geo)
}

/// Validate parsed partitions and optional NAND geometry against the board contract.
pub fn validate_candidate(
    partitions: Vec<ParsedPartition>,
    geometry: CandidateGeometry,
) -> ValidationReport {
    let mut violations = Vec::new();
    let mut by_label: BTreeMap<String, &ParsedPartition> = BTreeMap::new();

    for p in &partitions {
        if by_label.insert(p.label.clone(), p).is_some() {
            violations.push(Violation::new(
                "DUPLICATE_LABEL",
                format!("duplicate partition label {:?}", p.label),
            ));
        }
        if p.range.size == 0 {
            violations.push(Violation::new(
                "NON_POSITIVE_SIZE",
                format!("partition {:?} has zero size", p.label),
            ));
            continue;
        }
        if p.range.end().is_none() {
            violations.push(Violation::new(
                "RANGE_OVERFLOW",
                format!("partition {:?} {} overflows u64", p.label, p.range),
            ));
            continue;
        }
        if !p.range.within_device(DEVICE_SIZE) {
            violations.push(Violation::new(
                "OUT_OF_BOUNDS",
                format!(
                    "partition {:?} {} exceeds 128 MiB device [0x00000000, 0x{DEVICE_SIZE:08x})",
                    p.label, p.range
                ),
            ));
        }
        if !p.range.is_aligned(ERASEBLOCK_SIZE) {
            violations.push(Violation::new(
                "UNALIGNED",
                format!(
                    "partition {:?} {} is not {ERASEBLOCK_SIZE}-byte (128 KiB) eraseblock aligned",
                    p.label, p.range
                ),
            ));
        }
        if p.label != "secure_storage" && p.range.overlaps(SECURE_STORAGE_RANGE) {
            violations.push(Violation::new(
                "PROTECTED_OVERLAP",
                format!(
                    "partition {:?} {} overlaps protected secure_storage {}",
                    p.label, p.range, SECURE_STORAGE_RANGE
                ),
            ));
        }
        if p.label != "boot0" && p.range.overlaps(BOOT0_RANGE) {
            violations.push(Violation::new(
                "PROTECTED_OVERLAP",
                format!(
                    "partition {:?} {} overlaps protected boot0 {}",
                    p.label, p.range, BOOT0_RANGE
                ),
            ));
        }
    }

    // Check pairwise overlaps among all candidate partitions.
    let mut ordered: Vec<&ParsedPartition> = partitions.iter().collect();
    ordered.sort_by_key(|p| (p.range.start, p.range.size));
    for pair in ordered.windows(2) {
        let a = pair[0];
        let b = pair[1];
        if a.range.overlaps(b.range) {
            violations.push(Violation::new(
                "PAIRWISE_OVERLAP",
                format!(
                    "partition {:?} {} overlaps {:?} {}",
                    a.label, a.range, b.label, b.range
                ),
            ));
        }
    }

    let expected_labels: BTreeSet<&str> = FIXED_PARTITIONS.iter().map(|p| p.label).collect();
    let extra: Vec<&str> = by_label
        .keys()
        .map(String::as_str)
        .filter(|lbl| !expected_labels.contains(lbl))
        .collect();
    if !extra.is_empty() {
        violations.push(Violation::new(
            "UNEXPECTED_PARTITION",
            format!("unexpected partition(s) not in FIXED_PARTITIONS: {extra:?}"),
        ));
    }

    for spec in &FIXED_PARTITIONS {
        let Some(found) = by_label.get(spec.label) else {
            violations.push(Violation::new(
                "MISSING_PARTITION",
                format!("missing required partition {:?} {}", spec.label, spec.range),
            ));
            continue;
        };
        if found.range != spec.range {
            violations.push(Violation::new(
                "PARTITION_MISMATCH",
                format!(
                    "partition {:?} mismatch: got {}, expected {}",
                    spec.label, found.range, spec.range
                ),
            ));
        }
        if spec.read_only && !found.read_only {
            violations.push(Violation::new(
                "PROTECTED_NOT_READ_ONLY",
                format!("protected partition {:?} must be marked read-only", spec.label),
            ));
        }
        if !spec.read_only && found.read_only {
            violations.push(Violation::new(
                "WRITABLE_MARKED_READ_ONLY",
                format!("writable partition {:?} must not be marked read-only", spec.label),
            ));
        }
    }

    let total = partitions
        .iter()
        .try_fold(0u64, |acc, p| acc.checked_add(p.range.size));
    match total {
        Some(sum) if sum == DEVICE_SIZE => {}
        Some(sum) => violations.push(Violation::new(
            "TOTAL_SIZE_MISMATCH",
            format!("partition sizes sum to {sum:#x}, expected {DEVICE_SIZE:#x} (128 MiB)"),
        )),
        None => violations.push(Violation::new(
            "TOTAL_SIZE_OVERFLOW",
            "partition sizes overflow u64".to_string(),
        )),
    }

    validate_geometry(geometry, &mut violations);

    ValidationReport {
        ok: violations.is_empty(),
        partitions,
        violations,
    }
}

fn validate_geometry(geo: CandidateGeometry, violations: &mut Vec<Violation>) {
    let checks: [(&str, Option<u64>, u64); 6] = [
        ("mfr", geo.mfr, u64::from(F35SQA001G_GEOMETRY.mfr)),
        ("devid", geo.devid, u64::from(F35SQA001G_GEOMETRY.devid)),
        ("page_size", geo.page_size, F35SQA001G_GEOMETRY.page_size),
        ("oob_size", geo.oob_size, F35SQA001G_GEOMETRY.oob_size),
        (
            "pages_per_block",
            geo.pages_per_block,
            F35SQA001G_GEOMETRY.pages_per_block,
        ),
        (
            "page_count",
            geo.page_count,
            F35SQA001G_GEOMETRY.page_count,
        ),
    ];
    for (name, actual, expected) in checks {
        if let Some(val) = actual {
            if val != expected {
                violations.push(Violation::new(
                    "GEOMETRY_MISMATCH",
                    format!(
                        "NAND geometry mismatch for {name}: got {val} ({val:#x}), expected {expected} ({expected:#x})"
                    ),
                ));
            }
        }
    }

    if let Some(eb) = geo.eraseblock_size {
        if eb != ERASEBLOCK_SIZE {
            violations.push(Violation::new(
                "GEOMETRY_MISMATCH",
                format!("NAND eraseblock_size mismatch: got {eb}, expected {ERASEBLOCK_SIZE}"),
            ));
        }
    }

    if let (Some(ps), Some(ppb)) = (geo.page_size, geo.pages_per_block) {
        match ps.checked_mul(ppb) {
            Some(eb) if eb == ERASEBLOCK_SIZE => {}
            Some(eb) => violations.push(Violation::new(
                "GEOMETRY_MISMATCH",
                format!("derived eraseblock size {eb} != {ERASEBLOCK_SIZE}"),
            )),
            None => violations.push(Violation::new(
                "GEOMETRY_MISMATCH",
                "page_size * pages_per_block overflows u64".to_string(),
            )),
        }
    }

    if (geo.first_block.is_some() || geo.block_count.is_some())
        && (geo.first_block != Some(SPL_UBOOT_FIRST_BLOCK)
            || geo.block_count != Some(SPL_UBOOT_BLOCK_COUNT))
    {
        violations.push(Violation::new(
            "SPL_SLOT_MISMATCH",
            format!(
                "SPL uboot slot mismatch: got first_block={:?} block_count={:?}, expected {SPL_UBOOT_FIRST_BLOCK} and {SPL_UBOOT_BLOCK_COUNT}",
                geo.first_block, geo.block_count
            ),
        ));
    }
}

/// Escape a string for JSON output.
pub fn json_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                let code = c as u32;
                out.push_str(&format!("\\u{code:04x}"));
            }
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

/// Render a [`ValidationReport`] as deterministic JSON.
pub fn report_to_json(report: &ValidationReport, layout: &str) -> String {
    let mut s = String::new();
    s.push_str("{\n");
    s.push_str(&format!("  \"ok\": {},\n", report.ok));
    s.push_str(&format!("  \"layout\": {},\n", json_escape(layout)));
    s.push_str("  \"partitions\": [\n");
    for (idx, p) in report.partitions.iter().enumerate() {
        let comma = if idx + 1 < report.partitions.len() { "," } else { "" };
        s.push_str(&format!(
            "    {{\"label\": {}, \"start\": \"0x{:08x}\", \"size\": \"0x{:x}\", \"read_only\": {}}}{comma}\n",
            json_escape(&p.label),
            p.range.start,
            p.range.size,
            p.read_only,
        ));
    }
    s.push_str("  ],\n");
    s.push_str("  \"violations\": [\n");
    for (idx, v) in report.violations.iter().enumerate() {
        let comma = if idx + 1 < report.violations.len() { "," } else { "" };
        s.push_str(&format!(
            "    {{\"code\": {}, \"message\": {}}}{comma}\n",
            json_escape(v.code),
            json_escape(&v.message),
        ));
    }
    s.push_str("  ]\n");
    s.push('}');
    s
}

#[cfg(test)]
mod tests {
    use super::*;

    const VALID_DTS: &str = r#"
/ {
    spi@4025000 {
        flash@0 {
            compatible = "spi-nand";
            partitions {
                compatible = "fixed-partitions";
                #address-cells = <1>;
                #size-cells = <1>;

                boot0@0 {
                    label = "boot0";
                    reg = <0x00000000 0x00100000>;
                    read-only;
                };
                uboot@100000 {
                    label = "uboot";
                    reg = <0x00100000 0x00300000>;
                    read-only;
                };
                secure_storage@400000 {
                    label = "secure_storage";
                    reg = <0x00400000 0x00100000>;
                    read-only;
                };
                fit_a@500000 {
                    label = "fit_a";
                    reg = <0x00500000 0x01000000>;
                };
                fit_b@1500000 {
                    label = "fit_b";
                    reg = <0x01500000 0x01000000>;
                };
                ubi@2500000 {
                    label = "ubi";
                    reg = <0x02500000 0x05b00000>;
                };
            };
        };
    };
};
"#;

    const VALID_KCONFIG: &str = "\
CONFIG_SPL_SUNXI_SPI_NAND_MFR=0xcd
CONFIG_SPL_SUNXI_SPI_NAND_DEVID=0x71
CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=2048
CONFIG_SPL_SUNXI_SPI_NAND_OOB_SIZE=64
CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK=64
CONFIG_SPL_SUNXI_SPI_NAND_PAGE_COUNT=65536
CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK=8
CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT=24
";

    fn build_minimal_dtb(parts: &[(&str, u32, u32, bool)]) -> Vec<u8> {
        let mut strings = Vec::new();
        let mut add_str = |name: &str| -> u32 {
            let off = strings.len() as u32;
            strings.extend_from_slice(name.as_bytes());
            strings.push(0);
            off
        };
        let s_compat = add_str("compatible");
        let s_label = add_str("label");
        let s_reg = add_str("reg");
        let s_ro = add_str("read-only");

        let mut st = Vec::new();
        let push_u32 = |v: &mut Vec<u8>, x: u32| v.extend_from_slice(&x.to_be_bytes());
        let push_name = |v: &mut Vec<u8>, name: &str| {
            v.extend_from_slice(name.as_bytes());
            v.push(0);
            while !v.len().is_multiple_of(4) {
                v.push(0);
            }
        };
        let push_prop = |v: &mut Vec<u8>, nameoff: u32, val: &[u8]| {
            push_u32(v, FDT_PROP);
            push_u32(v, val.len() as u32);
            push_u32(v, nameoff);
            v.extend_from_slice(val);
            while !v.len().is_multiple_of(4) {
                v.push(0);
            }
        };

        push_u32(&mut st, FDT_BEGIN_NODE);
        push_name(&mut st, "");
        push_u32(&mut st, FDT_BEGIN_NODE);
        push_name(&mut st, "partitions");
        push_prop(&mut st, s_compat, b"fixed-partitions\0");
        for (lbl, start, size, ro) in parts {
            push_u32(&mut st, FDT_BEGIN_NODE);
            push_name(&mut st, &format!("{lbl}@{start:x}"));
            let mut lbl_bytes = lbl.as_bytes().to_vec();
            lbl_bytes.push(0);
            push_prop(&mut st, s_label, &lbl_bytes);
            let mut reg = Vec::new();
            reg.extend_from_slice(&start.to_be_bytes());
            reg.extend_from_slice(&size.to_be_bytes());
            push_prop(&mut st, s_reg, &reg);
            if *ro {
                push_prop(&mut st, s_ro, &[]);
            }
            push_u32(&mut st, FDT_END_NODE);
        }
        push_u32(&mut st, FDT_END_NODE);
        push_u32(&mut st, FDT_END_NODE);
        push_u32(&mut st, FDT_END);

        let off_struct = 40u32;
        let size_struct = st.len() as u32;
        let off_strings = off_struct + size_struct;
        let size_strings = strings.len() as u32;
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
        hdr.extend_from_slice(&st);
        hdr.extend_from_slice(&strings);
        hdr
    }

    #[test]
    fn valid_six_partition_dts_and_geometry_passes() -> Result<(), ParseError> {
        let parts = parse_dts_partitions(VALID_DTS)?;
        let geo = parse_kconfig_geometry(VALID_KCONFIG)?;
        let report = validate_candidate(parts, geo);
        assert!(report.ok, "unexpected violations: {:?}", report.violations);
        assert_eq!(report.partitions.len(), 6);
        Ok(())
    }

    #[test]
    fn valid_six_partition_dtb_passes() -> Result<(), ParseError> {
        let dtb = build_minimal_dtb(&[
            ("boot0", 0x0000_0000, 0x0010_0000, true),
            ("uboot", 0x0010_0000, 0x0030_0000, true),
            ("secure_storage", 0x0040_0000, 0x0010_0000, true),
            ("fit_a", 0x0050_0000, 0x0100_0000, false),
            ("fit_b", 0x0150_0000, 0x0100_0000, false),
            ("ubi", 0x0250_0000, 0x05B0_0000, false),
        ]);
        let parts = parse_layout_bytes(&dtb)?;
        let report = validate_candidate(parts, CandidateGeometry::default());
        assert!(report.ok, "unexpected violations: {:?}", report.violations);
        Ok(())
    }

    #[test]
    fn build_5842ffbb_uboot_overlap_fails() -> Result<(), ParseError> {
        let dts = r#"
        partitions {
            compatible = "fixed-partitions";
            partition@0 { label = "boot0"; reg = <0x00 0x100000>; read-only; };
            partition@100000 { label = "uboot"; reg = <0x100000 0x800000>; read-only; };
            partition@900000 { label = "rootfs"; reg = <0x900000 0x1000000>; read-only; };
            partition@1900000 { label = "persist"; reg = <0x1900000 0x2000000>; };
        };
        "#;
        let parts = parse_dts_partitions(dts)?;
        let report = validate_candidate(parts, CandidateGeometry::default());
        assert!(!report.ok);
        assert!(report
            .violations
            .iter()
            .any(|v| v.code == "PROTECTED_OVERLAP" && v.message.contains("secure_storage")));
        Ok(())
    }

    #[test]
    fn missing_read_only_on_protected_regions_fails() -> Result<(), ParseError> {
        let dts = VALID_DTS.replace("read-only;", "");
        let parts = parse_dts_partitions(&dts)?;
        let report = validate_candidate(parts, CandidateGeometry::default());
        assert!(!report.ok);
        let ro_count = report
            .violations
            .iter()
            .filter(|v| v.code == "PROTECTED_NOT_READ_ONLY")
            .count();
        assert_eq!(ro_count, 3);
        Ok(())
    }

    #[test]
    fn mismatched_geometry_fails() -> Result<(), ParseError> {
        let bad_cfg = "\
CONFIG_SPL_SUNXI_SPI_NAND_MFR=0xcd
CONFIG_SPL_SUNXI_SPI_NAND_DEVID=0x81
CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=4096
CONFIG_SPL_SUNXI_SPI_NAND_OOB_SIZE=128
CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK=64
CONFIG_SPL_SUNXI_SPI_NAND_PAGE_COUNT=65536
CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK=8
CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT=64
";
        let parts = parse_dts_partitions(VALID_DTS)?;
        let geo = parse_kconfig_geometry(bad_cfg)?;
        let report = validate_candidate(parts, geo);
        assert!(!report.ok);
        assert!(report.violations.iter().any(|v| v.code == "GEOMETRY_MISMATCH"));
        assert!(report.violations.iter().any(|v| v.code == "SPL_SLOT_MISMATCH"));
        Ok(())
    }

    #[test]
    fn untrusted_inputs_return_err_without_panicking() {
        assert!(parse_dts_partitions("").is_err());
        assert!(parse_dts_partitions("/* unterminated comment").is_err());
        assert!(parse_dts_partitions("partitions { boot0@0 { reg = <0x0>; }; }").is_err());
        assert!(parse_dtb_partitions(&[]).is_err());
        assert!(parse_dtb_partitions(&[0u8; 40]).is_err());
        let mut truncated = build_minimal_dtb(&[("boot0", 0, 0x10_0000, true)]);
        truncated.truncate(45);
        assert!(parse_dtb_partitions(&truncated).is_err());
        assert!(parse_kconfig_geometry("CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=notanumber").is_err());
        assert!(PartitionRange::new(u64::MAX - 4, 16).overlaps(SECURE_STORAGE_RANGE));
    }

    #[test]
    fn json_output_escapes_strings() {
        assert_eq!(json_escape("a\"b\\c\n"), "\"a\\\"b\\\\c\\n\"");
    }
}
