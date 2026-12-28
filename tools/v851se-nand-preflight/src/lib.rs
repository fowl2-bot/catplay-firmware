//! Read-only offline NAND geometry and fixed-partition preflight for V851SE
//! builds targeting the soldered FORESEE `F35SQA001G` SPI-NAND.
//!
//! Accepts **only a compiled, merged FDT/DTB** (never raw DTS text), so
//! preprocessor directives (`#include`, `#define`, `#if`), `/include/`,
//! `/delete-property/`, `/delete-node/`, and `&label` / `&{/path}` overlays
//! are all resolved by `dtc` before validation.
//!
//! Safety invariants enforced at compile time (`const` assertions) and at
//! runtime on untrusted DTB/Kconfig inputs:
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

pub mod boot_mem;
pub mod write_set;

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
            None => write!(
                f,
                "[0x{start:08x}, <overflow +{size:#x}>)",
                start = self.start,
                size = self.size
            ),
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
    /// JEDEC device ID byte 2.
    pub devid2: u8,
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
    devid2: EXPECTED_JEDEC_DEVID2,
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
    /// Whether the DTB node must carry `read-only`.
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
        label: "persist",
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
    assert!(F35SQA001G_GEOMETRY.devid2 == 0x71);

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

/// Partition parsed from a compiled FDT/DTB blob.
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
    /// JEDEC device ID byte 1 (`CONFIG_SPL_SUNXI_SPI_NAND_DEVID`).
    pub devid: Option<u64>,
    /// Optional JEDEC device ID byte 2 (`CONFIG_SPL_SUNXI_SPI_NAND_DEVID2` / `--devid2`).
    pub devid2: Option<u64>,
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
            devid2: overrides.devid2.or(self.devid2),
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

/// Errors returned while parsing untrusted DTB or Kconfig inputs.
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
    /// Whether JEDEC `devid2` (`0x71`) was explicitly checked.
    pub devid2_verified: bool,
    /// Non-fatal informational notes (e.g. unverified `devid2`).
    pub notes: Vec<String>,
    /// Parsed candidate partitions in document/MTD order.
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

fn validate_unit_addr_matches_start(node_name: &str, start: u64) -> Result<(), ParseError> {
    let Some((_, addr_hex)) = node_name.split_once('@') else {
        return Err(ParseError(format!(
            "partition node {node_name:?} is missing required '@<addr>' unit address"
        )));
    };
    if addr_hex.is_empty() || !addr_hex.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(ParseError(format!(
            "partition node {node_name:?} has invalid unit address (must be ASCII hex digits)"
        )));
    }
    let unit_addr = u64::from_str_radix(addr_hex, 16).map_err(|e| {
        ParseError(format!(
            "partition node {node_name:?} has invalid hex unit address: {e}"
        ))
    })?;
    if unit_addr != start {
        return Err(ParseError(format!(
            "partition node {node_name:?} unit address {unit_addr:#x} does not match reg start {start:#x}"
        )));
    }
    Ok(())
}

// ---------------------------------------------------------------------------
// Strict FDT/DTB parser (compiled, merged DTB input only)
// ---------------------------------------------------------------------------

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

struct DtbNode {
    name: String,
    props: BTreeMap<String, Vec<u8>>,
    children: Vec<DtbNode>,
}

/// Strictly parse fixed partitions from a compiled, merged FDT/DTB blob.
///
/// Rejects raw DTS text and any non-DTB bytes, trailing bytes past `totalsize`,
/// duplicate properties in any node, multiple roots, multiple nodes named
/// `partitions*` or carrying `compatible = "fixed-partitions"`, disabled/non-okay
/// ancestors, `#address-cells`/`#size-cells != 1`, non-8-byte `reg`, missing or
/// mismatched `@<addr>` unit addresses, unexpected properties, and nested
/// children inside partitions.
pub fn parse_dtb_partitions(data: &[u8]) -> Result<Vec<ParsedPartition>, ParseError> {
    if data.len() < 4 || read_be_u32(data, 0)? != FDT_MAGIC {
        return Err(ParseError(
            "only compiled, merged DTB input is accepted (missing FDT magic 0xd00dfeed); \
             compile DTS first with: dtc -I dts -O dtb -o <out.dtb> <in.dts>"
                .into(),
        ));
    }
    if data.len() < 40 {
        return Err(ParseError("DTB shorter than 40-byte header".into()));
    }
    let totalsize = read_be_u32(data, 4)? as usize;
    let off_struct = read_be_u32(data, 8)? as usize;
    let off_strings = read_be_u32(data, 12)? as usize;
    let size_strings = read_be_u32(data, 32)? as usize;
    let size_struct = read_be_u32(data, 36)? as usize;

    if totalsize < 40 || totalsize > data.len() {
        return Err(ParseError("DTB totalsize out of bounds".into()));
    }
    if totalsize != data.len() {
        return Err(ParseError(format!(
            "DTB has {} trailing byte(s) past totalsize ({totalsize})",
            data.len() - totalsize
        )));
    }
    let struct_end = off_struct
        .checked_add(size_struct)
        .filter(|end| *end <= totalsize)
        .ok_or_else(|| ParseError("DTB struct block out of bounds".into()))?;
    let strings_end = off_strings
        .checked_add(size_strings)
        .filter(|end| *end <= totalsize)
        .ok_or_else(|| ParseError("DTB strings block out of bounds".into()))?;

    let mut stack: Vec<DtbNode> = Vec::new();
    let mut root: Option<DtbNode> = None;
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
                stack.push(DtbNode {
                    name: name.to_string(),
                    props: BTreeMap::new(),
                    children: Vec::new(),
                });
            }
            FDT_END_NODE => {
                let node = stack
                    .pop()
                    .ok_or_else(|| ParseError("unexpected FDT_END_NODE".into()))?;
                if let Some(parent) = stack.last_mut() {
                    parent.children.push(node);
                } else {
                    if root.is_some() {
                        return Err(ParseError("DTB contains multiple root nodes".into()));
                    }
                    root = Some(node);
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

                let cur = stack
                    .last_mut()
                    .ok_or_else(|| ParseError("DTB property outside any node".into()))?;
                if cur
                    .props
                    .insert(prop_name.to_string(), val.to_vec())
                    .is_some()
                {
                    return Err(ParseError(format!(
                        "duplicate property {prop_name:?} in DTB node {:?}",
                        cur.name
                    )));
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
    let Some(root) = root else {
        return Err(ParseError("DTB has no root node".into()));
    };

    fn collect_partition_nodes<'a>(
        node: &'a DtbNode,
        ancestors: &mut Vec<&'a DtbNode>,
        out: &mut Vec<(Vec<&'a DtbNode>, &'a DtbNode)>,
    ) -> Result<(), ParseError> {
        if matches!(
            node.name.as_str(),
            "__overlay__" | "__fixups__" | "__local_fixups__" | "__overrides__"
        ) || node.name.starts_with("fragment@")
        {
            return Err(ParseError(format!(
                "unmerged overlay node {:?} is forbidden in DTB input",
                node.name
            )));
        }
        if ancestors.len() == 1 && node.name == "chosen" {
            if let Some(bootargs) = node.props.get("bootargs") {
                let text = String::from_utf8_lossy(bootargs);
                if text.contains("mtdparts=") {
                    return Err(ParseError(
                        "/chosen/bootargs contains forbidden 'mtdparts=' override".into(),
                    ));
                }
            }
        }
        let is_named = node.name.starts_with("partitions");
        let is_compat = node
            .props
            .get("compatible")
            .is_some_and(|v| v.split(|b| *b == 0).any(|s| s == b"fixed-partitions"));
        if is_named || is_compat {
            out.push((ancestors.clone(), node));
        }
        ancestors.push(node);
        for child in &node.children {
            collect_partition_nodes(child, ancestors, out)?;
        }
        ancestors.pop();
        Ok(())
    }

    let mut ancestors = Vec::new();
    let mut found = Vec::new();
    collect_partition_nodes(&root, &mut ancestors, &mut found)?;
    let (p_ancestors, pnode) = match found.as_slice() {
        [] => return Err(ParseError("no 'partitions' node found in DTB".into())),
        [(anc, only)] => (anc, *only),
        _ => {
            return Err(ParseError(format!(
                "found {} 'partitions*' / fixed-partitions nodes in DTB (expected exactly 1)",
                found.len()
            )));
        }
    };

    // Every ancestor of `partitions` must have status absent or exact "okay".
    for anc in p_ancestors {
        if let Some(status) = anc.props.get("status") {
            if status.as_slice() != b"okay\0" {
                let shown = String::from_utf8_lossy(status);
                return Err(ParseError(format!(
                    "ancestor node {:?} of 'partitions' is not enabled (status={shown:?})",
                    anc.name
                )));
            }
        }
    }

    // Strict allow-list on the DTB `partitions` container node.
    for key in pnode.props.keys() {
        if !matches!(key.as_str(), "compatible" | "#address-cells" | "#size-cells") {
            return Err(ParseError(format!(
                "unexpected property {key:?} in DTB 'partitions' node"
            )));
        }
    }
    match pnode.props.get("compatible") {
        Some(v) if v == b"fixed-partitions\0" => {}
        Some(_) => {
            return Err(ParseError(
                "DTB 'partitions' compatible must be exact string \"fixed-partitions\"".into(),
            ));
        }
        None => {
            return Err(ParseError(
                "DTB 'partitions' node is missing required compatible = \"fixed-partitions\"".into(),
            ));
        }
    }
    for cell_prop in ["#address-cells", "#size-cells"] {
        match pnode.props.get(cell_prop) {
            Some(v) if v.len() == 4 && read_be_u32(v, 0)? == 1 => {}
            Some(_) => {
                return Err(ParseError(format!(
                    "DTB 'partitions' {cell_prop} must be 32-bit cell <1>"
                )));
            }
            None => {
                return Err(ParseError(format!(
                    "DTB 'partitions' node is missing required {cell_prop} = <1>"
                )));
            }
        }
    }

    if pnode.children.is_empty() {
        return Err(ParseError(
            "DTB 'partitions' node contains no partition children".into(),
        ));
    }

    let mut parts = Vec::with_capacity(pnode.children.len());
    for child in &pnode.children {
        if !child.name.contains('@') {
            return Err(ParseError(format!(
                "DTB partition child {:?} is missing required '@<addr>' unit address",
                child.name
            )));
        }
        if !child.children.is_empty() {
            return Err(ParseError(format!(
                "unexpected nested child node inside DTB partition {:?}",
                child.name
            )));
        }
        for key in child.props.keys() {
            if !matches!(key.as_str(), "reg" | "label" | "read-only") {
                return Err(ParseError(format!(
                    "unexpected property {key:?} in DTB partition {:?}",
                    child.name
                )));
            }
        }

        let (start, size) = match child.props.get("reg") {
            Some(v) if v.len() == 8 => (read_be_u32(v, 0)? as u64, read_be_u32(v, 4)? as u64),
            Some(v) => {
                return Err(ParseError(format!(
                    "DTB partition {:?} reg must be exactly 8 bytes, got {}",
                    child.name,
                    v.len()
                )));
            }
            None => {
                return Err(ParseError(format!(
                    "DTB partition {:?} is missing required reg property",
                    child.name
                )));
            }
        };
        validate_unit_addr_matches_start(&child.name, start)?;

        let label = match child.props.get("label") {
            Some(v) => {
                let nul_end = v.iter().position(|b| *b == 0).ok_or_else(|| {
                    ParseError(format!(
                        "DTB partition {:?} label is not NUL-terminated",
                        child.name
                    ))
                })?;
                if nul_end + 1 != v.len() {
                    return Err(ParseError(format!(
                        "DTB partition {:?} label contains trailing bytes",
                        child.name
                    )));
                }
                let s = std::str::from_utf8(&v[..nul_end])
                    .map_err(|e| ParseError(format!("invalid UTF-8 in DTB label: {e}")))?;
                if s.is_empty() {
                    return Err(ParseError(format!(
                        "DTB partition {:?} has empty label",
                        child.name
                    )));
                }
                s.to_string()
            }
            None => child
                .name
                .split('@')
                .next()
                .unwrap_or(&child.name)
                .to_string(),
        };

        let read_only = match child.props.get("read-only") {
            None => false,
            Some(v) if v.is_empty() || v.as_slice() == [0] => true,
            Some(_) => {
                return Err(ParseError(format!(
                    "DTB partition {:?} read-only must be empty or \"\"",
                    child.name
                )));
            }
        };

        parts.push(ParsedPartition {
            node: child.name.clone(),
            label,
            range: PartitionRange::new(start, size),
            read_only,
        });
    }

    Ok(parts)
}

const CHECKED_KCONFIG_KEYS: [&str; 11] = [
    "CONFIG_SPL_SUNXI_SPI_NAND_MFR",
    "CONFIG_SPL_SUNXI_SPI_NAND_DEVID",
    "CONFIG_SPL_SUNXI_SPI_NAND_DEVID2",
    "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE",
    "CONFIG_SPL_SUNXI_SPI_NAND_OOB_SIZE",
    "CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK",
    "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_COUNT",
    "CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK",
    "CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT",
    "CONFIG_MTDPARTS_DEFAULT",
    "CONFIG_BOOTARGS",
];

fn line_mentions_key(line: &str, key: &str) -> bool {
    let bytes = line.as_bytes();
    let mut start = 0;
    while let Some(rel) = line.get(start..).and_then(|s| s.find(key)) {
        let idx = start + rel;
        let end = idx + key.len();
        let prev_ok = idx == 0
            || bytes
                .get(idx - 1)
                .is_some_and(|b| !(b.is_ascii_alphanumeric() || *b == b'_'));
        let next_ok = end == bytes.len()
            || bytes
                .get(end)
                .is_some_and(|b| !(b.is_ascii_alphanumeric() || *b == b'_'));
        if prev_ok && next_ok {
            return true;
        }
        start = end;
    }
    false
}

/// Parse SPI-NAND geometry settings from a U-Boot defconfig or `.config`.
///
/// Any non-comment line that mentions a checked key must be strictly
/// `KEY=value` (rejecting `export<TAB>`, `:=`, `+=`, `?=`, `override`, etc.).
/// Rejects `mtdparts=` in `CONFIG_MTDPARTS_DEFAULT` and `CONFIG_BOOTARGS`,
/// duplicate geometry keys, and invalid integer values.
pub fn parse_kconfig_geometry(input: &str) -> Result<CandidateGeometry, ParseError> {
    let mut geo = CandidateGeometry::default();
    for (lineno, line) in input.lines().enumerate() {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }
        let mentioned = CHECKED_KCONFIG_KEYS
            .iter()
            .copied()
            .find(|k| line_mentions_key(trimmed, k));
        let Some(key) = mentioned else {
            continue;
        };
        let Some(val_raw) = trimmed.strip_prefix(key).and_then(|s| s.strip_prefix('=')) else {
            return Err(ParseError(format!(
                "line {}: non-canonical assignment for {key} (must be exact 'KEY=value')",
                lineno + 1
            )));
        };
        let val = val_raw.trim().trim_matches('"');
        if matches!(key, "CONFIG_MTDPARTS_DEFAULT" | "CONFIG_BOOTARGS") {
            if val.contains("mtdparts=") {
                return Err(ParseError(format!(
                    "line {}: {key} contains forbidden 'mtdparts=' override",
                    lineno + 1
                )));
            }
            continue;
        }
        let target = match key {
            "CONFIG_SPL_SUNXI_SPI_NAND_MFR" => &mut geo.mfr,
            "CONFIG_SPL_SUNXI_SPI_NAND_DEVID" => &mut geo.devid,
            "CONFIG_SPL_SUNXI_SPI_NAND_DEVID2" => &mut geo.devid2,
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE" => &mut geo.page_size,
            "CONFIG_SPL_SUNXI_SPI_NAND_OOB_SIZE" => &mut geo.oob_size,
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK" => &mut geo.pages_per_block,
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_COUNT" => &mut geo.page_count,
            "CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK" => &mut geo.first_block,
            "CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT" => &mut geo.block_count,
            _ => continue,
        };
        if target.is_some() {
            return Err(ParseError(format!(
                "line {}: duplicate geometry key {key}",
                lineno + 1
            )));
        }
        let parsed = parse_u64(val).map_err(|e| {
            ParseError(format!("line {}: invalid value for {key}: {e}", lineno + 1))
        })?;
        *target = Some(parsed);
    }
    Ok(geo)
}

/// Validate parsed partitions and optional NAND geometry against the board contract.
///
/// When `require_complete_geometry` is `true` (used whenever `--config` is passed),
/// all 8 core Kconfig geometry keys (`MFR`, `DEVID`, `PAGE_SIZE`, `OOB_SIZE`,
/// `PAGES_PER_BLOCK`, `PAGE_COUNT`, `FIRST_BLOCK`, `BLOCK_COUNT`) must be present.
pub fn validate_candidate(
    partitions: Vec<ParsedPartition>,
    geometry: CandidateGeometry,
    require_complete_geometry: bool,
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

    // Enforce exact partition order / MTD index matching FIXED_PARTITIONS.
    for (idx, spec) in FIXED_PARTITIONS.iter().enumerate() {
        if let Some(actual) = partitions.get(idx) {
            if actual.label != spec.label {
                violations.push(Violation::new(
                    "PARTITION_ORDER_MISMATCH",
                    format!(
                        "mtd{idx} expected {:?}, got {:?}",
                        spec.label, actual.label
                    ),
                ));
            }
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
                format!(
                    "protected partition {:?} must be marked read-only",
                    spec.label
                ),
            ));
        }
        if !spec.read_only && found.read_only {
            violations.push(Violation::new(
                "WRITABLE_MARKED_READ_ONLY",
                format!(
                    "writable partition {:?} must not be marked read-only",
                    spec.label
                ),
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

    let (devid2_verified, notes) =
        validate_geometry(geometry, require_complete_geometry, &mut violations);

    ValidationReport {
        ok: violations.is_empty(),
        devid2_verified,
        notes,
        partitions,
        violations,
    }
}

fn validate_geometry(
    geo: CandidateGeometry,
    require_complete: bool,
    violations: &mut Vec<Violation>,
) -> (bool, Vec<String>) {
    let mut notes = Vec::new();
    let core_checks: [(&str, Option<u64>, u64); 8] = [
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
        ("first_block", geo.first_block, SPL_UBOOT_FIRST_BLOCK),
        ("block_count", geo.block_count, SPL_UBOOT_BLOCK_COUNT),
    ];

    for (name, actual, expected) in core_checks {
        match actual {
            Some(val) if val == expected => {}
            Some(val) => violations.push(Violation::new(
                "GEOMETRY_MISMATCH",
                format!(
                    "NAND geometry mismatch for {name}: got {val} ({val:#x}), expected {expected} ({expected:#x})"
                ),
            )),
            None if require_complete => violations.push(Violation::new(
                "MISSING_GEOMETRY_KEY",
                format!("required NAND geometry key {name} is missing from config"),
            )),
            None => {}
        }
    }

    let devid2_verified = match geo.devid2 {
        Some(val) if val == u64::from(F35SQA001G_GEOMETRY.devid2) => true,
        Some(val) => {
            violations.push(Violation::new(
                "GEOMETRY_MISMATCH",
                format!(
                    "NAND geometry mismatch for devid2: got {val} ({val:#x}), expected {} ({:#x})",
                    F35SQA001G_GEOMETRY.devid2, F35SQA001G_GEOMETRY.devid2
                ),
            ));
            true
        }
        None => {
            notes.push(
                "JEDEC devid2 (0x71) is not verified (not present in config or CLI overrides)."
                    .to_string(),
            );
            false
        }
    };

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

    (devid2_verified, notes)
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
    s.push_str(&format!("  \"devid2_verified\": {},\n", report.devid2_verified));
    s.push_str(&format!("  \"layout\": {},\n", json_escape(layout)));
    s.push_str("  \"notes\": [\n");
    for (idx, n) in report.notes.iter().enumerate() {
        let comma = if idx + 1 < report.notes.len() { "," } else { "" };
        s.push_str(&format!("    {}{comma}\n", json_escape(n)));
    }
    s.push_str("  ],\n");
    s.push_str("  \"partitions\": [\n");
    for (idx, p) in report.partitions.iter().enumerate() {
        let comma = if idx + 1 < report.partitions.len() {
            ","
        } else {
            ""
        };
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
        let comma = if idx + 1 < report.violations.len() {
            ","
        } else {
            ""
        };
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

    fn push_u32(v: &mut Vec<u8>, x: u32) {
        v.extend_from_slice(&x.to_be_bytes());
    }

    fn push_name(v: &mut Vec<u8>, name: &str) {
        v.extend_from_slice(name.as_bytes());
        v.push(0);
        while !v.len().is_multiple_of(4) {
            v.push(0);
        }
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

        fn str_off(&mut self, name: &str) -> u32 {
            let off = self.strings.len() as u32;
            self.strings.extend_from_slice(name.as_bytes());
            self.strings.push(0);
            off
        }

        fn begin(&mut self, name: &str) {
            push_u32(&mut self.st, FDT_BEGIN_NODE);
            push_name(&mut self.st, name);
        }

        fn end(&mut self) {
            push_u32(&mut self.st, FDT_END_NODE);
        }

        fn prop(&mut self, name: &str, val: &[u8]) {
            let off = self.str_off(name);
            push_u32(&mut self.st, FDT_PROP);
            push_u32(&mut self.st, val.len() as u32);
            push_u32(&mut self.st, off);
            self.st.extend_from_slice(val);
            while !self.st.len().is_multiple_of(4) {
                self.st.push(0);
            }
        }

        fn finish(mut self) -> Vec<u8> {
            push_u32(&mut self.st, FDT_END);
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

    fn add_part(b: &mut DtbBuilder, lbl: &str, start: u32, size: u32, ro: Option<&[u8]>) {
        b.begin(&format!("{lbl}@{start:x}"));
        let mut lb = lbl.as_bytes().to_vec();
        lb.push(0);
        b.prop("label", &lb);
        let mut reg = Vec::new();
        reg.extend_from_slice(&start.to_be_bytes());
        reg.extend_from_slice(&size.to_be_bytes());
        b.prop("reg", &reg);
        if let Some(val) = ro {
            b.prop("read-only", val);
        }
        b.end();
    }

    fn build_valid_dtb(spi_status: Option<&[u8]>) -> Vec<u8> {
        let mut b = DtbBuilder::new();
        b.begin("");
        b.begin("soc");
        b.begin("spi@4025000");
        if let Some(st) = spi_status {
            b.prop("status", st);
        }
        b.begin("flash@0");
        b.begin("partitions");
        b.prop("compatible", b"fixed-partitions\0");
        b.prop("#address-cells", &1u32.to_be_bytes());
        b.prop("#size-cells", &1u32.to_be_bytes());
        add_part(&mut b, "boot0", 0x0000_0000, 0x0010_0000, Some(b""));
        add_part(&mut b, "uboot", 0x0010_0000, 0x0030_0000, Some(b"\0"));
        add_part(&mut b, "secure_storage", 0x0040_0000, 0x0010_0000, Some(b""));
        add_part(&mut b, "fit_a", 0x0050_0000, 0x0100_0000, None);
        add_part(&mut b, "fit_b", 0x0150_0000, 0x0100_0000, None);
        add_part(&mut b, "persist", 0x0250_0000, 0x05B0_0000, None);
        b.end();
        b.end();
        b.end();
        b.end();
        b.end();
        b.finish()
    }

    #[test]
    fn valid_six_partition_dtb_and_geometry_passes_with_devid2_note() -> Result<(), ParseError> {
        let dtb = build_valid_dtb(Some(b"okay\0"));
        let parts = parse_dtb_partitions(&dtb)?;
        let geo = parse_kconfig_geometry(VALID_KCONFIG)?;
        let report = validate_candidate(parts, geo, true);
        assert!(report.ok, "unexpected violations: {:?}", report.violations);
        assert!(!report.devid2_verified);
        assert!(report.notes.iter().any(|n| n.contains("devid2")));
        assert_eq!(report.partitions.len(), 6);
        assert!(report.partitions[1].read_only);
        Ok(())
    }

    #[test]
    fn valid_dtb_with_absent_ancestor_status_passes() -> Result<(), ParseError> {
        let dtb = build_valid_dtb(None);
        let parts = parse_dtb_partitions(&dtb)?;
        let report = validate_candidate(parts, CandidateGeometry::default(), false);
        assert!(report.ok);
        Ok(())
    }

    #[test]
    fn rejects_disabled_or_fail_ancestor_status() {
        assert!(parse_dtb_partitions(&build_valid_dtb(Some(b"disabled\0"))).is_err());
        assert!(parse_dtb_partitions(&build_valid_dtb(Some(b"fail\0"))).is_err());
        assert!(parse_dtb_partitions(&build_valid_dtb(Some(b"ok\0"))).is_err());
    }

    #[test]
    fn rejects_raw_dts_with_dtc_hint() {
        let err = parse_dtb_partitions(b"/dts-v1/; / { partitions {}; };");
        assert!(err.is_err());
        let msg = err.err().map(|e| e.to_string()).unwrap_or_default();
        assert!(msg.contains("dtc -I dts -O dtb"), "got: {msg}");
    }

    #[test]
    fn rejects_trailing_bytes_past_totalsize() {
        let mut dtb = build_valid_dtb(Some(b"okay\0"));
        dtb.push(0xAA);
        assert!(parse_dtb_partitions(&dtb).is_err());
    }

    #[test]
    fn rejects_second_partitions_star_or_fixed_partitions_node() {
        // Second node named `partitions_extra`
        let mut b = DtbBuilder::new();
        b.begin("");
        b.begin("partitions");
        b.prop("compatible", b"fixed-partitions\0");
        b.prop("#address-cells", &1u32.to_be_bytes());
        b.prop("#size-cells", &1u32.to_be_bytes());
        add_part(&mut b, "boot0", 0, 0x10_0000, Some(b""));
        b.end();
        b.begin("partitions_extra");
        b.end();
        b.end();
        assert!(parse_dtb_partitions(&b.finish()).is_err());

        // Second node with `compatible = "fixed-partitions"` under a different name
        let mut b = DtbBuilder::new();
        b.begin("");
        b.begin("partitions");
        b.prop("compatible", b"fixed-partitions\0");
        b.prop("#address-cells", &1u32.to_be_bytes());
        b.prop("#size-cells", &1u32.to_be_bytes());
        add_part(&mut b, "boot0", 0, 0x10_0000, Some(b""));
        b.end();
        b.begin("alt_map@0");
        b.prop("compatible", b"fixed-partitions\0");
        b.end();
        b.end();
        assert!(parse_dtb_partitions(&b.finish()).is_err());
    }

    #[test]
    fn rejects_dtb_duplicate_reg_non8_reg_bad_cells_bad_compat_and_no_at() {
        // Duplicate reg
        let mut b = DtbBuilder::new();
        b.begin("");
        b.begin("partitions");
        b.prop("compatible", b"fixed-partitions\0");
        b.prop("#address-cells", &1u32.to_be_bytes());
        b.prop("#size-cells", &1u32.to_be_bytes());
        b.begin("boot0@0");
        b.prop("reg", &[0u8; 8]);
        b.prop("reg", &[0u8; 8]);
        b.end();
        b.end();
        b.end();
        assert!(parse_dtb_partitions(&b.finish()).is_err());

        // Non-8-byte reg
        let mut b = DtbBuilder::new();
        b.begin("");
        b.begin("partitions");
        b.prop("compatible", b"fixed-partitions\0");
        b.prop("#address-cells", &1u32.to_be_bytes());
        b.prop("#size-cells", &1u32.to_be_bytes());
        b.begin("boot0@0");
        b.prop("reg", &[0u8; 16]);
        b.end();
        b.end();
        b.end();
        assert!(parse_dtb_partitions(&b.finish()).is_err());

        // #address-cells != 1
        let mut b = DtbBuilder::new();
        b.begin("");
        b.begin("partitions");
        b.prop("compatible", b"fixed-partitions\0");
        b.prop("#address-cells", &2u32.to_be_bytes());
        b.prop("#size-cells", &1u32.to_be_bytes());
        b.begin("boot0@0");
        b.prop("reg", &[0u8; 8]);
        b.end();
        b.end();
        b.end();
        assert!(parse_dtb_partitions(&b.finish()).is_err());

        // compatible != fixed-partitions
        let mut b = DtbBuilder::new();
        b.begin("");
        b.begin("partitions");
        b.prop("compatible", b"wrong-partitions\0");
        b.prop("#address-cells", &1u32.to_be_bytes());
        b.prop("#size-cells", &1u32.to_be_bytes());
        b.begin("boot0@0");
        b.prop("reg", &[0u8; 8]);
        b.end();
        b.end();
        b.end();
        assert!(parse_dtb_partitions(&b.finish()).is_err());

        // Child without `@<addr>`
        let mut b = DtbBuilder::new();
        b.begin("");
        b.begin("partitions");
        b.prop("compatible", b"fixed-partitions\0");
        b.prop("#address-cells", &1u32.to_be_bytes());
        b.prop("#size-cells", &1u32.to_be_bytes());
        b.begin("boot0");
        b.prop("reg", &[0u8; 8]);
        b.end();
        b.end();
        b.end();
        assert!(parse_dtb_partitions(&b.finish()).is_err());
    }

    #[test]
    fn build_5842ffbb_uboot_overlap_fails() -> Result<(), ParseError> {
        let mut b = DtbBuilder::new();
        b.begin("");
        b.begin("partitions");
        b.prop("compatible", b"fixed-partitions\0");
        b.prop("#address-cells", &1u32.to_be_bytes());
        b.prop("#size-cells", &1u32.to_be_bytes());
        add_part(&mut b, "boot0", 0x0000_0000, 0x0010_0000, Some(b""));
        add_part(&mut b, "uboot", 0x0010_0000, 0x0080_0000, Some(b""));
        add_part(&mut b, "rootfs", 0x0090_0000, 0x0100_0000, Some(b""));
        add_part(&mut b, "persist", 0x0190_0000, 0x0200_0000, None);
        b.end();
        b.end();
        let parts = parse_dtb_partitions(&b.finish())?;
        let report = validate_candidate(parts, CandidateGeometry::default(), false);
        assert!(!report.ok);
        assert!(report
            .violations
            .iter()
            .any(|v| v.code == "PROTECTED_OVERLAP" && v.message.contains("secure_storage")));
        Ok(())
    }

    #[test]
    fn rejects_reordered_partitions_and_missing_read_only() -> Result<(), ParseError> {
        let mut b = DtbBuilder::new();
        b.begin("");
        b.begin("partitions");
        b.prop("compatible", b"fixed-partitions\0");
        b.prop("#address-cells", &1u32.to_be_bytes());
        b.prop("#size-cells", &1u32.to_be_bytes());
        add_part(&mut b, "boot0", 0x0000_0000, 0x0010_0000, None);
        add_part(&mut b, "uboot", 0x0010_0000, 0x0030_0000, None);
        add_part(&mut b, "secure_storage", 0x0040_0000, 0x0010_0000, None);
        add_part(&mut b, "fit_b", 0x0150_0000, 0x0100_0000, None);
        add_part(&mut b, "fit_a", 0x0050_0000, 0x0100_0000, None);
        add_part(&mut b, "persist", 0x0250_0000, 0x05B0_0000, None);
        b.end();
        b.end();
        let parts = parse_dtb_partitions(&b.finish())?;
        let report = validate_candidate(parts, CandidateGeometry::default(), false);
        assert!(!report.ok);
        assert!(report
            .violations
            .iter()
            .any(|v| v.code == "PARTITION_ORDER_MISMATCH"));
        let ro_count = report
            .violations
            .iter()
            .filter(|v| v.code == "PROTECTED_NOT_READ_ONLY")
            .count();
        assert_eq!(ro_count, 3);
        Ok(())
    }

    #[test]
    fn rejects_incomplete_and_export_kconfig_lines() -> Result<(), ParseError> {
        let dtb = build_valid_dtb(Some(b"okay\0"));
        let parts = parse_dtb_partitions(&dtb)?;
        for key in [
            "CONFIG_SPL_SUNXI_SPI_NAND_MFR=0xcd\n",
            "CONFIG_SPL_SUNXI_SPI_NAND_DEVID=0x71\n",
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=2048\n",
            "CONFIG_SPL_SUNXI_SPI_NAND_OOB_SIZE=64\n",
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK=64\n",
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_COUNT=65536\n",
            "CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK=8\n",
            "CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT=24\n",
        ] {
            let partial = VALID_KCONFIG.replace(key, "");
            let geo = parse_kconfig_geometry(&partial)?;
            let report = validate_candidate(parts.clone(), geo, true);
            assert!(!report.ok);
            assert!(report
                .violations
                .iter()
                .any(|v| v.code == "MISSING_GEOMETRY_KEY"));
        }
        assert!(parse_kconfig_geometry("export CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=2048").is_err());
        assert!(parse_kconfig_geometry(
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=2048\nCONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=4096"
        )
        .is_err());
        Ok(())
    }

    #[test]
    fn devid2_verified_when_provided_and_rejected_when_wrong() -> Result<(), ParseError> {
        let parts = parse_dtb_partitions(&build_valid_dtb(Some(b"okay\0")))?;
        let mut geo = parse_kconfig_geometry(VALID_KCONFIG)?;
        geo.devid2 = Some(0x71);
        let ok_report = validate_candidate(parts.clone(), geo, true);
        assert!(ok_report.ok);
        assert!(ok_report.devid2_verified);
        assert!(ok_report.notes.is_empty());

        geo.devid2 = Some(0x81);
        let bad_report = validate_candidate(parts, geo, true);
        assert!(!bad_report.ok);
        assert!(bad_report
            .violations
            .iter()
            .any(|v| v.code == "GEOMETRY_MISMATCH" && v.message.contains("devid2")));
        Ok(())
    }

    #[test]
    fn rejects_truncated_dtb_and_overflow_range() {
        assert!(parse_dtb_partitions(&[]).is_err());
        assert!(parse_dtb_partitions(&[0u8; 40]).is_err());
        let mut truncated = build_valid_dtb(Some(b"okay\0"));
        truncated.truncate(45);
        assert!(parse_dtb_partitions(&truncated).is_err());
        assert!(PartitionRange::new(u64::MAX - 4, 16).overlaps(SECURE_STORAGE_RANGE));
    }

    #[test]
    fn rejects_overlay_nodes_and_allows_symbols() -> Result<(), ParseError> {
        for bad_node in [
            "__overlay__",
            "__fixups__",
            "__local_fixups__",
            "__overrides__",
            "fragment@0",
        ] {
            let mut b = DtbBuilder::new();
            b.begin("");
            b.begin(bad_node);
            b.end();
            b.begin("partitions");
            b.prop("compatible", b"fixed-partitions\0");
            b.prop("#address-cells", &1u32.to_be_bytes());
            b.prop("#size-cells", &1u32.to_be_bytes());
            add_part(&mut b, "boot0", 0, 0x10_0000, Some(b""));
            b.end();
            b.end();
            assert!(
                parse_dtb_partitions(&b.finish()).is_err(),
                "expected {bad_node} to be rejected"
            );
        }

        // `__symbols__` stays allowed.
        let mut b = DtbBuilder::new();
        b.begin("");
        b.begin("__symbols__");
        b.prop("spi0", b"/soc/spi@4025000\0");
        b.end();
        b.begin("partitions");
        b.prop("compatible", b"fixed-partitions\0");
        b.prop("#address-cells", &1u32.to_be_bytes());
        b.prop("#size-cells", &1u32.to_be_bytes());
        add_part(&mut b, "boot0", 0x0000_0000, 0x0010_0000, Some(b""));
        add_part(&mut b, "uboot", 0x0010_0000, 0x0030_0000, Some(b""));
        add_part(&mut b, "secure_storage", 0x0040_0000, 0x0010_0000, Some(b""));
        add_part(&mut b, "fit_a", 0x0050_0000, 0x0100_0000, None);
        add_part(&mut b, "fit_b", 0x0150_0000, 0x0100_0000, None);
        add_part(&mut b, "persist", 0x0250_0000, 0x05B0_0000, None);
        b.end();
        b.end();
        let parts = parse_dtb_partitions(&b.finish())?;
        assert_eq!(parts.len(), 6);
        Ok(())
    }

    #[test]
    fn rejects_mtdparts_in_chosen_bootargs() {
        let mut b = DtbBuilder::new();
        b.begin("");
        b.begin("chosen");
        b.prop(
            "bootargs",
            b"console=ttyGS0,115200 mtdparts=spi0.0:1m(boot0)\0",
        );
        b.end();
        b.begin("partitions");
        b.prop("compatible", b"fixed-partitions\0");
        b.prop("#address-cells", &1u32.to_be_bytes());
        b.prop("#size-cells", &1u32.to_be_bytes());
        add_part(&mut b, "boot0", 0, 0x10_0000, Some(b""));
        b.end();
        b.end();
        assert!(parse_dtb_partitions(&b.finish()).is_err());
    }

    #[test]
    fn rejects_non_ascii_hex_unit_address() {
        let mut b = DtbBuilder::new();
        b.begin("");
        b.begin("partitions");
        b.prop("compatible", b"fixed-partitions\0");
        b.prop("#address-cells", &1u32.to_be_bytes());
        b.prop("#size-cells", &1u32.to_be_bytes());
        b.begin("boot0@+0");
        b.prop("reg", &[0u8; 8]);
        b.end();
        b.end();
        b.end();
        assert!(parse_dtb_partitions(&b.finish()).is_err());
    }

    #[test]
    fn rejects_non_canonical_kconfig_and_mtdparts() {
        for bad_line in [
            "export CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=2048",
            "export\tCONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=2048",
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE:=2048",
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE+=2048",
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE?=2048",
            "override CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE=2048",
            "CONFIG_SPL_SUNXI_SPI_NAND_PAGE_SIZE = 2048",
            "CONFIG_MTDPARTS_DEFAULT=\"mtdparts=spi0.0:1m(boot0)\"",
            "CONFIG_BOOTARGS=\"console=ttyGS0,115200 mtdparts=spi0.0:1m(boot0)\"",
        ] {
            assert!(
                parse_kconfig_geometry(bad_line).is_err(),
                "expected {bad_line:?} to fail"
            );
        }
        assert!(parse_kconfig_geometry("CONFIG_BOOTARGS=\"console=ttyGS0,115200\"").is_ok());
        assert!(parse_kconfig_geometry("# CONFIG_MTDPARTS_DEFAULT is not set").is_ok());
    }

    #[test]
    fn json_output_escapes_strings() {
        assert_eq!(json_escape("a\"b\\c\n"), "\"a\\\"b\\\\c\\n\"");
    }
}
