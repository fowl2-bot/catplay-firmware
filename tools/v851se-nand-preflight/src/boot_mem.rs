//! Build-time DRAM overlap verification for V851SE Yunlian (64 MiB RAM).
//!
//! Checks that kernel Image/BSS, ARM startup page tables, zImage
//! self-relocation, U-Boot downward-relocated ramdisk and FDT (in both
//! allocation orders), FIT read arena, initial FDT load staging, relocated
//! U-Boot + malloc/stack, and top-of-RAM Linux CMA do not overlap.
//!
//! Also parses Linux `System.map` directly so the check can fail a build when
//! real kernel symbols collide with relocated payloads. (Patch `0065` load
//! addresses are asserted separately by `u-boot_%.bbappend` and
//! `tools/v851se-ab-boot-test`; this module does not parse patch `0065`.)

use std::fmt;

/// Page alignment used by U-Boot LMB downward relocation for ramdisk/FDT.
pub const LMB_PAGE_ALIGN: u64 = 4096;
/// ARM zImage `swapper_pg_dir` space directly below `TEXT_OFFSET`.
pub const SWAPPER_PG_DIR_BYTES: u64 = 0x4000;
/// Conservative zImage relocation alignment (head.S aligns to 256 bytes).
pub const ZIMAGE_RELOC_ALIGN: u64 = 0x100;
/// Default zImage `MALLOC_SIZE` (64 KiB) + stack (4 KiB) + reloc stub padding.
pub const DEFAULT_ZIMAGE_RELOC_PAD: u64 = 0x11000;
/// Default U-Boot `CONFIG_SYS_FDT_PAD`.
pub const DEFAULT_FDT_PAD: u64 = 0x3000;
/// ARMv7 LPAE `PGTABLE_SIZE` (`5 * 4096 = 0x5000`) rounded down to 64 KiB
/// in `arch/arm/lib/cache.c:arm_reserve_mmu()`.
pub const DEFAULT_UBOOT_TLB_RESERVE: u64 = 0x1_0000;
/// Conservative U-Boot `mon_len` (`_end - __image_copy_start = 0x49960`
/// rounded up to 4 KiB).
pub const DEFAULT_UBOOT_MON_LEN: u64 = 0x4_a000;
/// V851SE U-Boot `CONFIG_SYS_MALLOC_LEN` (`0x220000`).
pub const DEFAULT_UBOOT_MALLOC_LEN: u64 = 0x22_0000;
/// Conservative allowance for `bd_info` + `gd_t` + `CONFIG_OF_SEPARATE` FDT
/// (`ALIGN(6768, 32) = 0x1a80`, plus struct headers and 16-byte alignment).
pub const DEFAULT_UBOOT_MISC_BYTES: u64 = 0x2000;
/// V851SE `v851se_yunlian_defconfig` `CONFIG_STACK_SIZE` (1 MiB, lowered from
/// U-Boot's 16 MiB default `0x1000000` so `lmb_reserve_uboot_region()` clears
/// `fit_arena` and `fdt_load_staging`).
pub const V851SE_UBOOT_STACK_SIZE: u64 = 0x10_0000;
/// U-Boot's upstream default `CONFIG_STACK_SIZE` (16 MiB), retained only for
/// negative regression checks.
pub const UBOOT_DEFAULT_STACK_SIZE: u64 = 0x100_0000;

/// Half-open physical DRAM range `[start, start + size)`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DramRange {
    /// Human-readable region name.
    pub name: &'static str,
    /// Start physical address.
    pub start: u64,
    /// Size in bytes.
    pub size: u64,
}

impl DramRange {
    /// Construct a named physical DRAM range.
    pub const fn new(name: &'static str, start: u64, size: u64) -> Self {
        Self { name, start, size }
    }

    /// Checked exclusive end physical address.
    pub const fn end(self) -> Option<u64> {
        self.start.checked_add(self.size)
    }

    /// Return `true` if `self` and `other` overlap on any byte (overflow -> true).
    pub const fn overlaps(self, other: Self) -> bool {
        if self.size == 0 || other.size == 0 {
            return false;
        }
        let (Some(a_end), Some(b_end)) = (self.end(), other.end()) else {
            return true;
        };
        self.start < b_end && a_end > other.start
    }

    /// Return `true` if `self` is non-empty and fits within `[dram_base, dram_base + dram_size)`.
    pub const fn within(self, dram_base: u64, dram_size: u64) -> bool {
        if self.size == 0 {
            return false;
        }
        let (Some(end), Some(dram_end)) = (self.end(), dram_base.checked_add(dram_size)) else {
            return false;
        };
        self.start >= dram_base && end <= dram_end
    }
}

impl fmt::Display for DramRange {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.end() {
            Some(end) => write!(
                f,
                "{}: [0x{start:08x}, 0x{end:08x}) ({size} B)",
                self.name,
                start = self.start,
                size = self.size
            ),
            None => write!(
                f,
                "{}: [0x{start:08x}, <overflow +{size:#x}>)",
                self.name,
                start = self.start,
                size = self.size
            ),
        }
    }
}

/// Complete physical inputs for a V851SE Yunlian boot memory-map check.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BootMemoryInput {
    /// DRAM base address (`0x4000_0000`).
    pub dram_base: u64,
    /// Total physical DRAM bytes (`0x0400_0000` = 64 MiB).
    pub dram_size: u64,
    /// Kernel physical load address (`0x4000_8000`).
    pub kernel_load: u64,
    /// Uncompressed kernel `Image` size in bytes.
    pub kernel_image_size: u64,
    /// Kernel physical end including BSS (`_end` / `__bss_stop`).
    pub kernel_end: u64,
    /// Compressed `zImage` / `linux.bin` size in bytes.
    pub zimage_size: u64,
    /// Extra bytes reserved above relocated zImage (malloc + stack + stub).
    pub zimage_reloc_pad: u64,
    /// EROFS ramdisk payload size in bytes.
    pub ramdisk_size: u64,
    /// Compiled DTB size in bytes.
    pub fdt_size: u64,
    /// U-Boot `CONFIG_SYS_FDT_PAD` added when relocating the FDT.
    pub fdt_pad: u64,
    /// Initial FIT FDT `load` address (`0x4300_0000`).
    pub fdt_load: u64,
    /// FIT read arena start address (`0x4200_0000`).
    pub arena_start: u64,
    /// FIT read arena capacity (`0x0100_0000` = 16 MiB).
    pub arena_size: u64,
    /// Actual `fitImage` size in bytes.
    pub fit_size: u64,
    /// U-Boot `initrd_high` cap (`0x4200_0000`).
    pub initrd_high: u64,
    /// U-Boot `fdt_high` cap (`0x4200_0000`).
    pub fdt_high: u64,
    /// U-Boot `bootm_low` (`0x4000_0000`).
    pub bootm_low: u64,
    /// U-Boot `bootm_size` (`0x0200_0000`).
    pub bootm_size: u64,
    /// Optional explicit override for the lowest physical address reserved by
    /// relocated U-Boot + malloc + bookkeeping + `CONFIG_STACK_SIZE`. When
    /// `None`, computed from `uboot_*` fields mirroring `common/board_f.c` and
    /// `lib/lmb.c:lmb_reserve_uboot_region()`.
    pub uboot_low_override: Option<u64>,
    /// ARMv7 MMU/TLB top-of-RAM reservation (including 64 KiB rounding).
    pub uboot_tlb_reserve: u64,
    /// Relocated U-Boot monitor length (`mon_len`, rounded up to 4 KiB).
    pub uboot_mon_len: u64,
    /// U-Boot `CONFIG_SYS_MALLOC_LEN`.
    pub uboot_malloc_len: u64,
    /// U-Boot `bd_info` + `gd_t` + separated FDT reservation allowance.
    pub uboot_misc_bytes: u64,
    /// U-Boot `CONFIG_STACK_SIZE` subtracted from `gd->start_addr_sp` by
    /// `lib/lmb.c:lmb_reserve_uboot_region()`.
    pub uboot_stack_size: u64,
    /// Linux top-of-RAM CMA reservation (`0x0100_0000` = 16 MiB).
    pub cma_size: u64,
}

/// Violation emitted when a boot memory-map invariant fails.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BootMemoryViolation {
    /// Phase or category (`"bounds"`, `"bootm_copy"`, `"zimage_reloc"`, `"linux_runtime"`).
    pub phase: &'static str,
    /// Short machine-readable code.
    pub code: &'static str,
    /// Detailed explanation.
    pub message: String,
}

/// Measured headroom gaps (all non-negative when valid) from a check run.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BootMemoryHeadroom {
    /// Unused bytes left in the FIT read arena (`arena_size - fit_size`).
    pub fit_arena_bytes: Option<u64>,
    /// Gap between conservative `zImage` relocation end and lowest relocated ramdisk/FDT.
    pub zimage_to_initrd_bytes: Option<u64>,
    /// Gap between FIT arena end and initial `fdt_load`.
    pub arena_to_fdt_load_bytes: Option<u64>,
    /// Gap between initial `fdt_load` end and `uboot_low`.
    pub fdt_load_to_uboot_bytes: Option<u64>,
    /// Gap between highest relocated initrd/FDT end and top-of-RAM CMA start.
    pub initrd_to_cma_bytes: Option<u64>,
}

/// Structured result of [`check_boot_memory`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BootMemoryReport {
    /// `true` iff zero violations were found.
    pub ok: bool,
    /// Effective lowest address of U-Boot's LMB-reserved region.
    pub uboot_low: Option<u64>,
    /// All violations detected across every phase and relocation order.
    pub violations: Vec<BootMemoryViolation>,
    /// Key ranges for the FDT-first downward allocation order (FDT above ramdisk).
    pub fdt_first_ranges: Vec<DramRange>,
    /// Key headroom measurements.
    pub headroom: BootMemoryHeadroom,
}

/// Symbols extracted from a Linux `System.map`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SystemMapAddrs {
    /// Virtual `_text` address.
    pub text: u64,
    /// Virtual `_edata` address (optional).
    pub edata: Option<u64>,
    /// Virtual `__bss_stop` or `_end` address.
    pub end: u64,
}

/// Align `val` up to a power-of-two `align`.
pub const fn align_up(val: u64, align: u64) -> Option<u64> {
    if align == 0 || !align.is_power_of_two() {
        return None;
    }
    let mask = align - 1;
    match val.checked_add(mask) {
        Some(v) => Some(v & !mask),
        None => None,
    }
}

/// Align `val` down to a power-of-two `align`.
pub const fn align_down(val: u64, align: u64) -> Option<u64> {
    if align == 0 || !align.is_power_of_two() {
        return None;
    }
    Some(val & !(align - 1))
}

const fn alloc_down(top_limit: u64, size: u64, align: u64) -> Option<u64> {
    let aligned_size = match align_up(size, align) {
        Some(s) => s,
        None => return None,
    };
    let start = match top_limit.checked_sub(aligned_size) {
        Some(s) => s,
        None => return None,
    };
    align_down(start, align)
}

const fn gap_bytes(lower_end: Option<u64>, upper_start: u64) -> Option<u64> {
    match lower_end {
        Some(end) if upper_start >= end => Some(upper_start - end),
        _ => None,
    }
}

/// Compute the real U-Boot LMB reservation floor matching `common/board_f.c`
/// and `lib/lmb.c:lmb_reserve_uboot_region()` (`gd->start_addr_sp - CONFIG_STACK_SIZE`).
pub const fn compute_uboot_lmb_floor(i: BootMemoryInput) -> Option<u64> {
    if let Some(explicit) = i.uboot_low_override {
        return Some(explicit);
    }
    let Some(dram_end) = i.dram_base.checked_add(i.dram_size) else {
        return None;
    };
    let Some(mon_aligned) = align_up(i.uboot_mon_len, LMB_PAGE_ALIGN) else {
        return None;
    };
    let Some(after_tlb) = dram_end.checked_sub(i.uboot_tlb_reserve) else {
        return None;
    };
    let Some(after_mon) = after_tlb.checked_sub(mon_aligned) else {
        return None;
    };
    let Some(after_malloc) = after_mon.checked_sub(i.uboot_malloc_len) else {
        return None;
    };
    let Some(start_addr_sp) = after_malloc.checked_sub(i.uboot_misc_bytes) else {
        return None;
    };
    start_addr_sp.checked_sub(i.uboot_stack_size)
}

/// Canonical V851SE Yunlian parameters (matching `jlap-build` rev/2–rev/5 kernel/initrd
/// sizes and `v851se_yunlian_defconfig` `CONFIG_STACK_SIZE=0x100000`).
pub const V851SE_REV4_CANONICAL: BootMemoryInput = BootMemoryInput {
    dram_base: 0x4000_0000,
    dram_size: 0x0400_0000,
    kernel_load: 0x4000_8000,
    kernel_image_size: 8_381_348,
    kernel_end: 0x4085_6b14,
    zimage_size: 3_705_336,
    zimage_reloc_pad: DEFAULT_ZIMAGE_RELOC_PAD,
    ramdisk_size: 8_638_464,
    fdt_size: 33_056,
    fdt_pad: DEFAULT_FDT_PAD,
    fdt_load: 0x4300_0000,
    arena_start: 0x4200_0000,
    arena_size: 0x0100_0000,
    fit_size: 12_378_555,
    initrd_high: 0x4200_0000,
    fdt_high: 0x4200_0000,
    bootm_low: 0x4000_0000,
    bootm_size: 0x0200_0000,
    uboot_low_override: None,
    uboot_tlb_reserve: DEFAULT_UBOOT_TLB_RESERVE,
    uboot_mon_len: DEFAULT_UBOOT_MON_LEN,
    uboot_malloc_len: DEFAULT_UBOOT_MALLOC_LEN,
    uboot_misc_bytes: DEFAULT_UBOOT_MISC_BYTES,
    uboot_stack_size: V851SE_UBOOT_STACK_SIZE,
    cma_size: 0x0100_0000,
};

/// Compile-time invariant check for a `BootMemoryInput` (returns `true` iff disjoint and in bounds).
pub const fn layout_is_disjoint_const(i: BootMemoryInput) -> bool {
    let Some(dram_end) = i.dram_base.checked_add(i.dram_size) else {
        return false;
    };
    let Some(bootm_end) = i.bootm_low.checked_add(i.bootm_size) else {
        return false;
    };
    let Some(pgdir_start) = i.kernel_load.checked_sub(SWAPPER_PG_DIR_BYTES) else {
        return false;
    };
    let Some(kernel_image_end) = i.kernel_load.checked_add(i.kernel_image_size) else {
        return false;
    };
    let max_kernel_end = if kernel_image_end > i.kernel_end {
        kernel_image_end
    } else {
        i.kernel_end
    };
    let Some(zreloc_start) = align_up(max_kernel_end, ZIMAGE_RELOC_ALIGN) else {
        return false;
    };
    let Some(zreloc_size) = i.zimage_size.checked_add(i.zimage_reloc_pad) else {
        return false;
    };
    let Some(fdt_total) = i.fdt_size.checked_add(i.fdt_pad) else {
        return false;
    };
    let Some(fdt_alloc_size) = align_up(fdt_total, LMB_PAGE_ALIGN) else {
        return false;
    };
    let Some(rd_alloc_size) = align_up(i.ramdisk_size, LMB_PAGE_ALIGN) else {
        return false;
    };
    let Some(cma_start) = dram_end.checked_sub(i.cma_size) else {
        return false;
    };
    let Some(uboot_low) = compute_uboot_lmb_floor(i) else {
        return false;
    };
    let Some(uboot_size) = dram_end.checked_sub(uboot_low) else {
        return false;
    };
    if i.fit_size == 0 || i.fit_size > i.arena_size {
        return false;
    }

    let fdt_cap = if i.fdt_high < bootm_end {
        i.fdt_high
    } else {
        bootm_end
    };
    let rd_cap = if i.initrd_high < bootm_end {
        i.initrd_high
    } else {
        bootm_end
    };
    let Some(fdt1_start) = alloc_down(fdt_cap, fdt_alloc_size, LMB_PAGE_ALIGN) else {
        return false;
    };
    let rd1_cap = if rd_cap < fdt1_start {
        rd_cap
    } else {
        fdt1_start
    };
    let Some(rd1_start) = alloc_down(rd1_cap, rd_alloc_size, LMB_PAGE_ALIGN) else {
        return false;
    };

    let pgdir = DramRange::new("swapper_pg_dir", pgdir_start, SWAPPER_PG_DIR_BYTES);
    let kernel = DramRange::new("kernel_image_bss", i.kernel_load, max_kernel_end - i.kernel_load);
    let zreloc = DramRange::new("zimage_reloc", zreloc_start, zreloc_size);
    let rd = DramRange::new("relocated_ramdisk", rd1_start, rd_alloc_size);
    let fdt = DramRange::new("relocated_fdt", fdt1_start, fdt_alloc_size);
    let arena = DramRange::new("fit_arena", i.arena_start, i.arena_size);
    let fdt_stage = DramRange::new("fdt_load_staging", i.fdt_load, i.fdt_size);
    let uboot = DramRange::new("uboot_relocated", uboot_low, uboot_size);
    let cma = DramRange::new("linux_cma_top", cma_start, i.cma_size);

    pgdir.within(i.dram_base, i.dram_size)
        && kernel.within(i.dram_base, i.dram_size)
        && zreloc.within(i.dram_base, i.dram_size)
        && rd.within(i.dram_base, i.dram_size)
        && fdt.within(i.dram_base, i.dram_size)
        && arena.within(i.dram_base, i.dram_size)
        && fdt_stage.within(i.dram_base, i.dram_size)
        && uboot.within(i.dram_base, i.dram_size)
        && cma.within(i.dram_base, i.dram_size)
        && !zreloc.overlaps(rd)
        && !zreloc.overlaps(fdt)
        && !kernel.overlaps(rd)
        && !kernel.overlaps(fdt)
        && !rd.overlaps(arena)
        && !fdt.overlaps(arena)
        && !arena.overlaps(fdt_stage)
        && !fdt_stage.overlaps(uboot)
        && !arena.overlaps(uboot)
        && !rd.overlaps(cma)
        && !fdt.overlaps(cma)
}

// Compile-time assertion: canonical layout (0x4200_0000 + CONFIG_STACK_SIZE=0x10_0000) MUST be disjoint.
const _: () = assert!(
    layout_is_disjoint_const(V851SE_REV4_CANONICAL),
    "V851SE canonical boot memory layout has an overlap or bounds violation"
);

// Compile-time regression assertion: upstream default CONFIG_STACK_SIZE=0x100_0000 (16 MiB)
// makes lmb_reserve_uboot_region() overlap fit_arena and fdt_load_staging and MUST be rejected.
const _: () = assert!(
    !layout_is_disjoint_const(BootMemoryInput {
        uboot_stack_size: UBOOT_DEFAULT_STACK_SIZE,
        ..V851SE_REV4_CANONICAL
    }),
    "16 MiB CONFIG_STACK_SIZE must be rejected due to LMB overlap with fit_arena/fdt_load_staging"
);

// Compile-time regression assertion: rev/3's 0x4100_0000 MUST be rejected.
const _: () = assert!(
    !layout_is_disjoint_const(BootMemoryInput {
        arena_start: 0x4100_0000,
        initrd_high: 0x4100_0000,
        fdt_high: 0x4100_0000,
        ..V851SE_REV4_CANONICAL
    }),
    "rev/3 0x4100_0000 layout must be rejected as overlapping"
);

fn check_pairwise(
    phase: &'static str,
    ranges: &[DramRange],
    violations: &mut Vec<BootMemoryViolation>,
) {
    for (idx, a) in ranges.iter().enumerate() {
        for b in ranges.iter().skip(idx + 1) {
            if a.overlaps(*b) {
                violations.push(BootMemoryViolation {
                    phase,
                    code: "OVERLAP",
                    message: format!("{a} overlaps {b}"),
                });
            }
        }
    }
}

/// Validate all boot phases and both downward relocation orders.
pub fn check_boot_memory(i: &BootMemoryInput) -> BootMemoryReport {
    let mut violations = Vec::new();
    let Some(dram_end) = i.dram_base.checked_add(i.dram_size) else {
        violations.push(BootMemoryViolation {
            phase: "bounds",
            code: "OVERFLOW",
            message: "dram_base + dram_size overflows u64".to_string(),
        });
        return BootMemoryReport {
            ok: false,
            uboot_low: None,
            violations,
            fdt_first_ranges: Vec::new(),
            headroom: BootMemoryHeadroom {
                fit_arena_bytes: None,
                zimage_to_initrd_bytes: None,
                arena_to_fdt_load_bytes: None,
                fdt_load_to_uboot_bytes: None,
                initrd_to_cma_bytes: None,
            },
        };
    };

    if i.fit_size == 0 || i.fit_size > i.arena_size {
        violations.push(BootMemoryViolation {
            phase: "bounds",
            code: "FIT_EXCEEDS_ARENA",
            message: format!(
                "fit_size ({}) must be in 1..=arena_size ({})",
                i.fit_size, i.arena_size
            ),
        });
    }

    let Some(uboot_low) = compute_uboot_lmb_floor(*i) else {
        violations.push(BootMemoryViolation {
            phase: "bounds",
            code: "OVERFLOW",
            message: "U-Boot LMB reservation floor underflows/overflows u64".to_string(),
        });
        return BootMemoryReport {
            ok: false,
            uboot_low: None,
            violations,
            fdt_first_ranges: Vec::new(),
            headroom: BootMemoryHeadroom {
                fit_arena_bytes: i.arena_size.checked_sub(i.fit_size),
                zimage_to_initrd_bytes: None,
                arena_to_fdt_load_bytes: None,
                fdt_load_to_uboot_bytes: None,
                initrd_to_cma_bytes: None,
            },
        };
    };

    let Some(bootm_end) = i.bootm_low.checked_add(i.bootm_size) else {
        violations.push(BootMemoryViolation {
            phase: "bounds",
            code: "OVERFLOW",
            message: "bootm_low + bootm_size overflows u64".to_string(),
        });
        return BootMemoryReport {
            ok: false,
            uboot_low: Some(uboot_low),
            violations,
            fdt_first_ranges: Vec::new(),
            headroom: BootMemoryHeadroom {
                fit_arena_bytes: i.arena_size.checked_sub(i.fit_size),
                zimage_to_initrd_bytes: None,
                arena_to_fdt_load_bytes: None,
                fdt_load_to_uboot_bytes: None,
                initrd_to_cma_bytes: None,
            },
        };
    };

    let Some(pgdir_start) = i.kernel_load.checked_sub(SWAPPER_PG_DIR_BYTES) else {
        violations.push(BootMemoryViolation {
            phase: "bounds",
            code: "OVERFLOW",
            message: "kernel_load underflows swapper_pg_dir".to_string(),
        });
        return BootMemoryReport {
            ok: false,
            uboot_low: Some(uboot_low),
            violations,
            fdt_first_ranges: Vec::new(),
            headroom: BootMemoryHeadroom {
                fit_arena_bytes: i.arena_size.checked_sub(i.fit_size),
                zimage_to_initrd_bytes: None,
                arena_to_fdt_load_bytes: None,
                fdt_load_to_uboot_bytes: None,
                initrd_to_cma_bytes: None,
            },
        };
    };

    let kernel_image_end = i.kernel_load.saturating_add(i.kernel_image_size);
    let max_kernel_end = kernel_image_end.max(i.kernel_end);
    let zreloc_start = align_up(max_kernel_end, ZIMAGE_RELOC_ALIGN).unwrap_or(max_kernel_end);
    let zreloc_size = i.zimage_size.saturating_add(i.zimage_reloc_pad);
    let fdt_alloc_size = i
        .fdt_size
        .checked_add(i.fdt_pad)
        .and_then(|s| align_up(s, LMB_PAGE_ALIGN))
        .unwrap_or(u64::MAX);
    let rd_alloc_size = align_up(i.ramdisk_size, LMB_PAGE_ALIGN).unwrap_or(u64::MAX);

    let pgdir = DramRange::new("swapper_pg_dir", pgdir_start, SWAPPER_PG_DIR_BYTES);
    let zimage_dest = DramRange::new("kernel_zimage_dest", i.kernel_load, i.zimage_size);
    let kernel_full = DramRange::new(
        "kernel_image_bss",
        i.kernel_load,
        max_kernel_end.saturating_sub(i.kernel_load),
    );
    let zreloc = DramRange::new("zimage_reloc", zreloc_start, zreloc_size);
    let arena = DramRange::new("fit_arena", i.arena_start, i.arena_size);
    let fdt_stage = DramRange::new("fdt_load_staging", i.fdt_load, i.fdt_size);
    let uboot = DramRange::new(
        "uboot_relocated",
        uboot_low,
        dram_end.saturating_sub(uboot_low),
    );
    let cma = DramRange::new(
        "linux_cma_top",
        dram_end.saturating_sub(i.cma_size),
        i.cma_size,
    );

    if i.kernel_end < kernel_image_end {
        violations.push(BootMemoryViolation {
            phase: "bounds",
            code: "KERNEL_END_BEFORE_IMAGE",
            message: format!(
                "kernel_end (0x{:08x}) is below kernel_load + kernel_image_size (0x{:08x})",
                i.kernel_end, kernel_image_end
            ),
        });
    }

    let fdt_cap = i.fdt_high.min(bootm_end);
    let rd_cap = i.initrd_high.min(bootm_end);

    // Order 1: U-Boot relocates FDT first, then ramdisk immediately below FDT.
    let fdt1_start = alloc_down(fdt_cap, fdt_alloc_size, LMB_PAGE_ALIGN);
    let rd1_start = fdt1_start.and_then(|fs| alloc_down(rd_cap.min(fs), rd_alloc_size, LMB_PAGE_ALIGN));

    // Order 2: U-Boot relocates ramdisk first, then FDT immediately below ramdisk.
    let rd2_start = alloc_down(rd_cap, rd_alloc_size, LMB_PAGE_ALIGN);
    let fdt2_start = rd2_start.and_then(|rs| alloc_down(fdt_cap.min(rs), fdt_alloc_size, LMB_PAGE_ALIGN));

    let mut fdt_first_ranges = Vec::new();
    let mut min_reloc_start = None;
    let mut max_reloc_end = None;

    for (order_label, rd_opt, fdt_opt) in [
        ("fdt_first", rd1_start, fdt1_start),
        ("ramdisk_first", rd2_start, fdt2_start),
    ] {
        let (Some(rs), Some(fs)) = (rd_opt, fdt_opt) else {
            violations.push(BootMemoryViolation {
                phase: "bounds",
                code: "RELOC_UNDERFLOW",
                message: format!("{order_label}: cannot place ramdisk/FDT below high caps"),
            });
            continue;
        };
        let rd = DramRange::new("relocated_ramdisk", rs, rd_alloc_size);
        let fdt = DramRange::new("relocated_fdt", fs, fdt_alloc_size);

        let all_checked = [pgdir, kernel_full, zreloc, rd, fdt, arena, fdt_stage, uboot, cma];
        for r in &all_checked {
            if !r.within(i.dram_base, i.dram_size) {
                violations.push(BootMemoryViolation {
                    phase: "bounds",
                    code: "OUT_OF_DRAM",
                    message: format!(
                        "{order_label}: {r} outside DRAM [0x{:08x}, 0x{:08x})",
                        i.dram_base, dram_end
                    ),
                });
            }
        }

        let bootm_copy = [pgdir, zimage_dest, rd, fdt, arena, fdt_stage, uboot];
        let zimage_phase = [pgdir, kernel_full, zreloc, rd, fdt];
        let linux_phase = [pgdir, kernel_full, rd, fdt, cma];

        check_pairwise(
            if order_label == "fdt_first" {
                "bootm_copy_fdt_first"
            } else {
                "bootm_copy_ramdisk_first"
            },
            &bootm_copy,
            &mut violations,
        );
        check_pairwise(
            if order_label == "fdt_first" {
                "zimage_reloc_fdt_first"
            } else {
                "zimage_reloc_ramdisk_first"
            },
            &zimage_phase,
            &mut violations,
        );
        check_pairwise(
            if order_label == "fdt_first" {
                "linux_runtime_fdt_first"
            } else {
                "linux_runtime_ramdisk_first"
            },
            &linux_phase,
            &mut violations,
        );

        let low = rs.min(fs);
        min_reloc_start = Some(match min_reloc_start {
            Some(prev) if prev < low => prev,
            _ => low,
        });
        let high = rd.end().unwrap_or(u64::MAX).max(fdt.end().unwrap_or(u64::MAX));
        max_reloc_end = Some(match max_reloc_end {
            Some(prev) if prev > high => prev,
            _ => high,
        });

        if order_label == "fdt_first" {
            fdt_first_ranges = vec![pgdir, zimage_dest, kernel_full, zreloc, rd, fdt, arena, fdt_stage, uboot, cma];
        }
    }

    let headroom = BootMemoryHeadroom {
        fit_arena_bytes: i.arena_size.checked_sub(i.fit_size),
        zimage_to_initrd_bytes: min_reloc_start.and_then(|s| gap_bytes(zreloc.end(), s)),
        arena_to_fdt_load_bytes: gap_bytes(arena.end(), i.fdt_load),
        fdt_load_to_uboot_bytes: gap_bytes(fdt_stage.end(), uboot_low),
        initrd_to_cma_bytes: gap_bytes(max_reloc_end, cma.start),
    };

    BootMemoryReport {
        ok: violations.is_empty(),
        uboot_low: Some(uboot_low),
        violations,
        fdt_first_ranges,
        headroom,
    }
}

/// Parse `_text`, optional `_edata`, and `__bss_stop`/`_end` from a Linux `System.map`.
pub fn parse_system_map(text: &str) -> Result<SystemMapAddrs, String> {
    let mut text_addr = None;
    let mut edata = None;
    let mut bss_stop = None;
    let mut end = None;

    for line in text.lines() {
        let mut parts = line.split_whitespace();
        let (Some(addr_s), Some(_kind), Some(sym)) = (parts.next(), parts.next(), parts.next())
        else {
            continue;
        };
        if parts.next().is_some() {
            continue;
        }
        let Ok(addr) = u64::from_str_radix(addr_s.trim_start_matches("0x"), 16) else {
            continue;
        };
        match sym {
            "_text" => text_addr = Some(addr),
            "_edata" => edata = Some(addr),
            "__bss_stop" => bss_stop = Some(addr),
            "_end" => end = Some(addr),
            _ => {}
        }
    }

    let Some(t) = text_addr else {
        return Err("System.map missing _text symbol".to_string());
    };
    let Some(e) = bss_stop.or(end) else {
        return Err("System.map missing __bss_stop and _end symbols".to_string());
    };
    if e < t {
        return Err(format!(
            "System.map _end (0x{e:x}) is below _text (0x{t:x})"
        ));
    }
    Ok(SystemMapAddrs {
        text: t,
        edata,
        end: e,
    })
}

/// Convert virtual `System.map` addresses into physical `kernel_end` anchored at `kernel_load`.
pub fn phys_kernel_end(map: &SystemMapAddrs, kernel_load: u64) -> Result<u64, String> {
    let span = map
        .end
        .checked_sub(map.text)
        .ok_or_else(|| "System.map end underflows _text".to_string())?;
    kernel_load
        .checked_add(span)
        .ok_or_else(|| "kernel_load + System.map span overflows u64".to_string())
}

/// Format a [`BootMemoryReport`] as JSON without extra dependencies.
pub fn boot_memory_report_to_json(report: &BootMemoryReport) -> String {
    let mut out = String::new();
    out.push('{');
    out.push_str("\"ok\":");
    out.push_str(if report.ok { "true" } else { "false" });
    out.push_str(",\"uboot_low\":");
    match report.uboot_low {
        Some(addr) => out.push_str(&format!("\"0x{addr:08x}\"")),
        None => out.push_str("null"),
    }
    out.push_str(",\"violations\":[");
    for (idx, v) in report.violations.iter().enumerate() {
        if idx > 0 {
            out.push(',');
        }
        out.push_str(&format!(
            "{{\"phase\":\"{}\",\"code\":\"{}\",\"message\":{}}}",
            v.phase,
            v.code,
            crate::json_escape(&v.message)
        ));
    }
    out.push_str("],\"headroom_bytes\":{");
    let fields = [
        ("fit_arena", report.headroom.fit_arena_bytes),
        ("zimage_to_initrd", report.headroom.zimage_to_initrd_bytes),
        ("arena_to_fdt_load", report.headroom.arena_to_fdt_load_bytes),
        ("fdt_load_to_uboot", report.headroom.fdt_load_to_uboot_bytes),
        ("initrd_to_cma", report.headroom.initrd_to_cma_bytes),
    ];
    for (idx, (k, v)) in fields.iter().enumerate() {
        if idx > 0 {
            out.push(',');
        }
        out.push_str(&format!("\"{k}\":"));
        match v {
            Some(n) => out.push_str(&n.to_string()),
            None => out.push_str("null"),
        }
    }
    out.push_str("},\"ranges_fdt_first\":[");
    for (idx, r) in report.fdt_first_ranges.iter().enumerate() {
        if idx > 0 {
            out.push(',');
        }
        let end_s = r
            .end()
            .map_or_else(|| "\"overflow\"".to_string(), |e| format!("\"0x{e:08x}\""));
        out.push_str(&format!(
            "{{\"name\":\"{}\",\"start\":\"0x{:08x}\",\"end_exclusive\":{},\"bytes\":{}}}",
            r.name, r.start, end_s, r.size
        ));
    }
    out.push_str("]}");
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rev4_canonical_layout_passes_both_orders() {
        let report = check_boot_memory(&V851SE_REV4_CANONICAL);
        assert!(report.ok, "unexpected violations: {:?}", report.violations);
        assert_eq!(report.uboot_low, Some(0x43c8_4000));
        assert_eq!(report.headroom.fit_arena_bytes, Some(4_398_661));
        assert_eq!(report.headroom.arena_to_fdt_load_bytes, Some(0));
        assert!(report.headroom.zimage_to_initrd_bytes.is_some_and(|g| g > 11 * 1024 * 1024));
        assert_eq!(report.headroom.fdt_load_to_uboot_bytes, Some(0x43c8_4000 - 0x4300_8120));
        assert_eq!(report.headroom.initrd_to_cma_bytes, Some(16 * 1024 * 1024));
    }

    #[test]
    fn default_16m_uboot_stack_fails_lmb_overlap() {
        let bad = BootMemoryInput {
            uboot_stack_size: UBOOT_DEFAULT_STACK_SIZE,
            ..V851SE_REV4_CANONICAL
        };
        let report = check_boot_memory(&bad);
        assert!(!report.ok);
        assert_eq!(report.uboot_low, Some(0x42d8_4000));
        assert!(report
            .violations
            .iter()
            .any(|v| v.code == "OVERLAP" && v.message.contains("fit_arena") && v.message.contains("uboot_relocated")));
        assert!(report
            .violations
            .iter()
            .any(|v| v.code == "OVERLAP" && v.message.contains("fdt_load_staging") && v.message.contains("uboot_relocated")));
    }

    #[test]
    fn rev3_0x41000000_fails_with_kernel_and_zimage_overlap() {
        let bad = BootMemoryInput {
            arena_start: 0x4100_0000,
            initrd_high: 0x4100_0000,
            fdt_high: 0x4100_0000,
            ..V851SE_REV4_CANONICAL
        };
        let report = check_boot_memory(&bad);
        assert!(!report.ok);
        assert!(report
            .violations
            .iter()
            .any(|v| v.code == "OVERLAP" && v.message.contains("kernel_image_bss")));
        assert!(report
            .violations
            .iter()
            .any(|v| v.code == "OVERLAP" && v.message.contains("zimage_reloc")));
    }

    #[test]
    fn rejects_oversized_fit_and_fdt_arena_collision() {
        let oversized = BootMemoryInput {
            fit_size: 0x0100_0001,
            ..V851SE_REV4_CANONICAL
        };
        let r1 = check_boot_memory(&oversized);
        assert!(!r1.ok);
        assert!(r1.violations.iter().any(|v| v.code == "FIT_EXCEEDS_ARENA"));

        let fdt_in_arena = BootMemoryInput {
            fdt_load: 0x42ff_f000,
            ..V851SE_REV4_CANONICAL
        };
        let r2 = check_boot_memory(&fdt_in_arena);
        assert!(!r2.ok);
        assert!(r2
            .violations
            .iter()
            .any(|v| v.code == "OVERLAP" && v.message.contains("fdt_load_staging")));
    }

    #[test]
    fn rejects_uboot_overlap_and_cma_collision() {
        let uboot_too_low = BootMemoryInput {
            uboot_low_override: Some(0x4300_4000),
            ..V851SE_REV4_CANONICAL
        };
        let r1 = check_boot_memory(&uboot_too_low);
        assert!(!r1.ok);
        assert!(r1
            .violations
            .iter()
            .any(|v| v.code == "OVERLAP" && v.message.contains("uboot_relocated")));

        let cma_too_big = BootMemoryInput {
            cma_size: 0x0210_0000,
            ..V851SE_REV4_CANONICAL
        };
        let r2 = check_boot_memory(&cma_too_big);
        assert!(!r2.ok);
        assert!(r2
            .violations
            .iter()
            .any(|v| v.code == "OVERLAP" && v.message.contains("linux_cma_top")));
    }

    #[test]
    fn parses_system_map_and_computes_phys_end() -> Result<(), String> {
        let sample = "\
c0004000 A swapper_pg_dir\n\
c0008000 T _text\n\
c08063a4 D _edata\n\
c0856b14 B __bss_stop\n\
c0856b14 B _end\n";
        let addrs = parse_system_map(sample)?;
        assert_eq!(addrs.text, 0xc000_8000);
        assert_eq!(addrs.edata, Some(0xc080_63a4));
        assert_eq!(addrs.end, 0xc085_6b14);
        assert_eq!(phys_kernel_end(&addrs, 0x4000_8000)?, 0x4085_6b14);
        Ok(())
    }

    #[test]
    fn rejects_malformed_system_map() {
        assert!(parse_system_map("c0008000 T _text\n").is_err());
        assert!(parse_system_map("c0856b14 B _end\n").is_err());
        assert!(parse_system_map("c0008000 T _text\nc0007000 B _end\n").is_err());
    }
}
