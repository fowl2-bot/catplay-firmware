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

# Evidence from the stock, ECC-corrected MTD data stream (NOT physical OOB).
# The 2 KiB hypothesis derives from pinned TinyVision multi-plane code.
STOCK_LOGICAL = (4096, 128, 64, 32768, 4, 12)
PHYSICAL_HYPOTHESIS = (2048, 64, 64, 65536, 8, 24)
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
        r"\} else if \(image_get_magic\(header\) == IH_MAGIC\) \{.*?"
        r"\} else \{\s*/\*[^\n]*\*/\s*ret = -EINVAL;\s*\}",
        source, flags=re.DOTALL,
    ), "unknown payload format must be rejected, not treated as raw U-Boot"
    assert "spl_load_simple_fit(spl_image" in source
    assert "spl_parse_image_header(spl_image" in source
    assert "CONFIG_SPL_SUNXI_SPI_NAND_QUAD" in source
    assert "# EXPERIMENTAL" in defconfig and "NOT FLASHABLE" in defconfig

    values = config_values(defconfig)
    configured = candidate_geometry(values)
    assert configured in (STOCK_LOGICAL, PHYSICAL_HYPOTHESIS), (
        "unreviewed NAND geometry: " + str(configured)
    )
    assert values["MFR"] != 0 and values["DEVID"] != 0, (
        "compile-only chip ID placeholders unexpectedly removed"
    )
    # Even if these coincide with a candidate table, chip identity is *not*
    # verified on the target. Never report restore/boot success from this.
    return {
        "source_contract": "PASS (static, no compiler or hardware)",
        "nand_config_geometry": "stock MTD logical (unverified raw)" if configured == STOCK_LOGICAL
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
    args = parser.parse_args()
    status = check_contract(SPL_PATCH.read_text(), DEFCONFIG.read_text())
    if args.json:
        print(json.dumps(status, indent=2))
    else:
        print("V851SE SPL source contract: PASS (offline/static ONLY; NOT FLASHABLE)")
        print("Unresolved: chip identity, physical scan, stock package loading, ROM FEL, recovery-grade backup")


if __name__ == "__main__":
    main()
