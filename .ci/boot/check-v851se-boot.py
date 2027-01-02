#!/usr/bin/env python3
"""Host-only V851SE SPL contract regression checks (not boot validation).

Checks the *source patch* and experimental defconfig without any private NAND
images or device connections. An unknown chip/format must be rejected by SPL.
Exit zero means these source invariants hold; it never opens the restore gate.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
SPL_PATCH = ROOT / "meta-sunxi/recipes-bsp/u-boot/files/v851s3/spl/0039-sunxi-spinand-spl-loader.patch"
DEFCONFIG = ROOT / "meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig"
FIT_HASH_PATCH = ROOT / "meta-sunxi/recipes-bsp/u-boot/files/v851s3/spl/0061-v851s-spl-require-fit-image-hashes.patch"
NAND_READER_PATCH = ROOT / "meta-sunxi/recipes-bsp/u-boot/files/shared/nand/0038-spinand-spl-nodm-poc.patch"
RECIPE = ROOT / "meta-sunxi/recipes-bsp/u-boot/u-boot_%.bbappend"

# Evidence from the stock, ECC-corrected MTD data stream (NOT physical OOB).
# The 2 KiB hypothesis derives from pinned TinyVision multi-plane code.
STOCK_LOGICAL = (4096, 128, 64, 32768, 4, 12)
PHYSICAL_HYPOTHESIS = (2048, 64, 64, 65536, 8, 24)
# The FIT read window may be enlarged in whole erase blocks, bounded by the
# 16 MiB SPL staging ceiling; the partition map is cross-checked by
# .ci/v851se-root-medium-proof.py.
MAX_FIT_BLOCKS = 64
NAND_KEYS = (
    "PAGE_SIZE", "OOB_SIZE", "PAGES_PER_BLOCK", "PAGE_COUNT",
    "FIRST_BLOCK", "BLOCK_COUNT",
)


def config_values(text: str) -> dict[str, int]:
    values: dict[str, int] = {}
    for line in text.splitlines():
        match = re.fullmatch(r"CONFIG_SPL_SUNXI_SPI_NAND_([A-Z_]+)=(0x[0-9a-fA-F]+|[0-9]+)", line)
        if match:
            if match[1] in values:
                raise AssertionError(f"duplicate NAND config: {match[1]}")
            values[match[1]] = int(match[2], 0)
    return values


def candidate_geometry(values: dict[str, int]) -> tuple[int, ...]:
    return tuple(values[key] for key in NAND_KEYS)


def added_source(patch: str) -> str:
    """Read added C source from the existing quilt patch, not firmware bytes."""
    return "\n".join(line[1:] for line in patch.splitlines()
                     if line.startswith("+") and not line.startswith("+++"))


def verify_patch_hunks(patch: str) -> None:
    """Catch broken unified-diff counts after patch-on-patch edits."""
    lines = patch.splitlines()
    starts = [idx for idx, line in enumerate(lines) if line.startswith("@@ ")]
    assert starts, "no unified diff hunks found"
    for index, start in enumerate(starts):
        match = re.match(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@", lines[start])
        assert match, f"malformed hunk: {lines[start]}"
        before = after = 0
        end = starts[index + 1] if index + 1 < len(starts) else len(lines)
        for line in lines[start + 1:end]:
            if line.startswith(("diff --git ", "-- ")):
                break
            if line.startswith("+"):
                after += 1
            elif line.startswith("-"):
                before += 1
            elif line.startswith(" "):
                before += 1
                after += 1
            elif line.startswith("\\"):
                continue
        expected = (int(match[1] or 1), int(match[2] or 1))
        assert (before, after) == expected, f"bad hunk counts: {lines[start]} expected {expected}, got {(before, after)}"


def check_hash_guard_patch(patch: str, recipe: str) -> None:
    verify_patch_hunks(patch)
    assert "file://spl/0061-v851s-spl-require-fit-image-hashes.patch" in recipe, (
        "required FIT hash patch missing from V851S build recipe"
    )
    source = added_source(patch)
    assert re.search(
        r"if \(IS_ENABLED\(CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES\)\).*?"
        r"fdt_for_each_subnode\(subnode, fit, node\).*?"
        r"if \(fdt_getprop\(fit, subnode, \"ignore\", NULL\)\) \{"
        r"\s*puts\([^;]+;\s*return -EPERM;.*?"
        r"if \(!found_hash\) \{\s*puts\([^;]+;\s*return -EPERM;",
        source, flags=re.DOTALL,
    ), "missing/ignored FIT hash must abort in SPL"
    assert "config SPL_FIT_REQUIRE_IMAGE_HASHES" in source, "hash policy Kconfig option missing"
    assert "depends on SPL_FIT_HASH_VERIFY" in source, "hash policy needs image verification"


def check_optional_benchmark_timer(patch: str) -> None:
    """Uninstrumented builds must neither call the timer nor retain warning."""
    verify_patch_hunks(patch)
    source = added_source(patch)
    assert re.search(
        r"#ifdef CONFIG_SPL_SUNXI_SPI_NAND_BENCH_RTC\s*"
        r"ulong start_ms = get_timer\(0\);\s*#endif",
        source,
    ), "optional SPI-NAND benchmark timer must be conditional"
    assert re.search(
        r"#ifdef CONFIG_SPL_SUNXI_SPI_NAND_BENCH_RTC.*?"
        r"get_timer\(start_ms\).*?#endif",
        source, flags=re.DOTALL,
    ), "SPI-NAND benchmark timer consumers must also be conditional"


def check_nand_reader(patch: str) -> None:
    """Guard existing ECC/bad-block invariants, not physical chip compatibility."""
    verify_patch_hunks(patch)
    source = added_source(patch)
    # Uncorrectable on-die ECC status must not silently yield data.
    assert re.search(
        r"return check_ecc && \(status & nand->ecc_mask\) ==\s*"
        r"nand->ecc_uncorrectable \? -EBADMSG : 0;",
        source,
    ), "NAND ECC uncorrectable read must fail"
    # Marker reads must bypass ECC, use the first two raw OOB bytes and
    # restore the original feature configuration on success or failure.
    assert re.search(
        r"static int spinand_spl_block_isbad.*?"
        r"cfg & ~SPINAND_CFG_ECC_ENABLE\).*?"
        r"spinand_spl_load_page\(nand, block \* nand->pages_per_block, false\);.*?"
        r"spinand_spl_read_cache\(nand, nand->page_size,\s*marker, sizeof\(marker\)\);.*?"
        r"if \(ecc_enabled\) \{\s*restore = spinand_spl_set_feature\(nand, SPINAND_CFG_REG, cfg\);.*?"
        r"return marker\[0\] != 0xff \|\| marker\[1\] != 0xff;",
        source, flags=re.DOTALL,
    ), "NAND raw OOB marker/ecc-restore check must fail closed"
    assert re.search(
        r"bad = spinand_spl_block_isbad\(nand, block\);\s*"
        r"if \(bad < 0\)\s*return bad;.*?"
        r"if \(!bad && !logical\) \{\s*\*physical = block;\s*return 0;\s*\}.*?"
        r"if \(!bad\)\s*logical--;.*?return -ENOSPC;",
        source, flags=re.DOTALL,
    ), "NAND bad-block skipping or exhaustion fail-closed path lost"
    assert "if (offset > capacity || len > capacity - offset)" in source, (
        "NAND logical offset/size must be bounded without overflow"
    )
    assert re.search(r"restore = spinand_spl_set_feature\(nand, SPINAND_CFG_REG,\s*saved_cfg\);",
                     source), "NAND ECC original feature state must be restored"
    assert "SPINAND_PROGRAM_EXEC" not in source and "SPINAND_BLOCK_ERASE" not in source, (
        "SPL reader must not gain program/erase operations"
    )


def check_resolved_config(resolved: str, source: str) -> None:
    """Validate actual olddefconfig output; a source defconfig alone is weak.

    Call this only on the V851SE main SPL build's resolved .config, never the
    FEL/staging variants. A PASS is compile-configuration evidence, not boot.
    """
    expected = (
        "CONFIG_SPL_SUNXI_SPI_NAND=y",
        "CONFIG_SPL_LOAD_FIT=y",
        "CONFIG_SPL_FIT_HASH_VERIFY=y",
        "CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES=y",
        "# CONFIG_SPL_RAW_IMAGE_SUPPORT is not set",
        "# CONFIG_SPL_LEGACY_IMAGE_FORMAT is not set",
    )
    # Work only with complete config lines so a comment or partial match
    # cannot spoof this gate.
    lines = set(resolved.splitlines())
    for line in expected:
        assert line in lines, f"resolved U-Boot config missing {line}"
    assert "CONFIG_SPL_RAW_IMAGE_SUPPORT=y" not in lines
    assert "CONFIG_SPL_LEGACY_IMAGE_FORMAT=y" not in lines

    actual_values = config_values(resolved)
    source_values = config_values(source)
    for name in (*NAND_KEYS, "MFR", "DEVID", "ECC_MASK", "ECC_UNCORRECTABLE"):
        assert actual_values.get(name) == source_values.get(name), (
            f"resolved NAND config differs from experimental defconfig: {name}"
        )

    def setting_number(text: str, key: str) -> int:
        match = re.search(rf"^CONFIG_{re.escape(key)}=(0x[0-9a-fA-F]+|[0-9]+)$", text,
                          re.MULTILINE)
        assert match, f"resolved config missing numeric {key}"
        return int(match[1], 0)

    assert 'CONFIG_DEFAULT_DEVICE_TREE="sun8i-v851s-yunlian"' in lines, (
        "resolved U-Boot tree is not the V851SE Yunlian board"
    )
    assert "CONFIG_MACH_SUN8I_V851S=y" in lines, "wrong resolved V851 SoC"
    for name in ("SPL_TEXT_BASE", "EGON_MAX_SIZE", "SUNXI_MINIMUM_DRAM_MB"):
        assert setting_number(resolved, name) == setting_number(source, name), (
            f"resolved boot memory config differs: {name}"
        )


def check_contract(patch: str, defconfig: str) -> dict[str, object]:
    verify_patch_hunks(patch)
    source = added_source(patch)
    # The ID check used to be commented out, so keep regression assertions
    # attached to the actual fail-closed branch and not merely a stray token.
    assert re.search(
        r"if \(id\[0\] != CONFIG_SPL_SUNXI_SPI_NAND_MFR \|\|\s*"
        r"id\[1\] != CONFIG_SPL_SUNXI_SPI_NAND_DEVID\) \{\s*"
        r"/\*[^\n]*\*/\s*ret = -ENODEV;\s*goto out;\s*\}",
        source,
    ), "chip ID mismatch must abort before reading payload"
    assert re.search(
        r"if \(IS_ENABLED\(CONFIG_SPL_LOAD_FIT\) &&\s*"
        r"image_get_magic\(header\) == FDT_MAGIC\).*?"
        r"\} else if \(IS_ENABLED\(CONFIG_SPL_LEGACY_IMAGE_FORMAT\) &&\s*"
        r"image_get_magic\(header\) == IH_MAGIC\) \{.*?"
        r"\} else \{\s*/\*[^\n]*\*/\s*ret = -EINVAL;\s*\}",
        source, flags=re.DOTALL,
    ), "unknown payload format must be rejected, not treated as raw U-Boot"
    assert "spl_load_simple_fit(spl_image" in source
    assert "spl_parse_image_header(spl_image" in source
    assert "CONFIG_SPL_SUNXI_SPI_NAND_QUAD" in source
    assert "Offline-built; not yet flash-tested on hardware." in defconfig, (
        "V851SE defconfig must keep its offline, not hardware-tested warning"
    )
    # V851SE must not fall back to undocumented executable raw images.
    assert "# CONFIG_SPL_RAW_IMAGE_SUPPORT is not set" in defconfig, (
        "raw-image fallback must be explicitly disabled on V851SE"
    )
    assert "# CONFIG_SPL_LEGACY_IMAGE_FORMAT is not set" in defconfig, (
        "V851SE is FIT-only until a separate legacy image protocol is reviewed"
    )
    assert "CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES=y" in defconfig, (
        "V851SE must reject FITs without image hash nodes"
    )

    values = config_values(defconfig)
    configured = candidate_geometry(values)
    geometry, first, count = configured[:4], configured[4], configured[5]
    assert geometry in (STOCK_LOGICAL[:4], PHYSICAL_HYPOTHESIS[:4]), (
        "unreviewed NAND geometry: " + str(configured)
    )
    assert first == (STOCK_LOGICAL if geometry == STOCK_LOGICAL[:4]
                     else PHYSICAL_HYPOTHESIS)[4], (
        "unreviewed NAND read offset: " + str(configured)
    )
    assert 1 <= count <= MAX_FIT_BLOCKS, (
        "unreviewed NAND read window: " + str(configured)
    )
    assert values["MFR"] != 0 and values["DEVID"] != 0, (
        "compile-only chip ID placeholders unexpectedly removed"
    )
    # Even if these coincide with a candidate table, chip identity is *not*
    # verified on the target. Never report restore/boot success from this.
    return {
        "source_contract": "PASS (static, no compiler or hardware)",
        "nand_config_geometry": "stock MTD logical (unverified raw)" if geometry == STOCK_LOGICAL[:4]
            else "candidate physical (unverified raw)",
        "candidate_nand_identity_verified": False,
        "physical_bootrom_scan_verified": False,
        "stock_sunxi_package_supported_by_spl": False,
        "ram_only_rom_fel_entry_verified": False,
        "restore_grade_backup": False,
        "flashable": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print machine-readable gate state")
    parser.add_argument("--resolved-config", type=Path, metavar="UBOOT_CONFIG",
                        help="also verify main SPL's Kconfig-generated .config")
    args = parser.parse_args()
    source_config = DEFCONFIG.read_text()
    status = check_contract(SPL_PATCH.read_text(), source_config)
    check_hash_guard_patch(FIT_HASH_PATCH.read_text(), RECIPE.read_text())
    check_nand_reader(NAND_READER_PATCH.read_text())
    check_optional_benchmark_timer(SPL_PATCH.read_text())
    status["resolved_config_validated"] = False
    if args.resolved_config:
        # Do not accidentally certify the source defconfig as a compiled
        # .config; only accept the V851SE main build's resolved Kconfig file.
        assert (args.resolved_config.name == ".config" and
                args.resolved_config.parent.name == "v851-main"), (
            "--resolved-config must point to main build's v851-main/.config"
        )
        check_resolved_config(args.resolved_config.read_text(), source_config)
        status["resolved_config_validated"] = True
    if args.json:
        print(json.dumps(status, indent=2))
    else:
        print("V851SE SPL source contract: PASS (offline/static ONLY; NOT FLASHABLE)")
        print("Unresolved: chip identity, physical scan, stock package loading, ROM FEL, recovery-grade backup")


if __name__ == "__main__":
    main()
