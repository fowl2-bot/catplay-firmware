#!/usr/bin/env python3
"""Offline V851SE U-Boot quilt patch-stack application test (no firmware build).

Requires an independently acquired *pinned* U-Boot git repository and GNU
patch. Creates a temporary detached git worktree, applies every v851s recipe
patch in BitBake source order with fuzz=0 and tears down the worktree. Never
modifies the supplied source checkout, devices, or firmware images.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
RECIPE_DIR = ROOT / "meta-sunxi/recipes-bsp/u-boot"
RECIPE = RECIPE_DIR / "u-boot_%.bbappend"
PIN = "3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7"
RECIPE_VARIABLES = (
    "C2A_UBOOT_SHARED_FILES", "C2A_UBOOT_V851_FILES", "C2A_UBOOT_V821_FILES",
)


def recipe_patches(recipe: str, directory: Path = RECIPE_DIR) -> list[Path]:
    assert f'C2A_UBOOT_SRCREV = "{PIN}"' in recipe, "pinned U-Boot revision changed"
    assert 'C2A_UBOOT_COMMON_FILES = "${C2A_UBOOT_SHARED_FILES} ${C2A_UBOOT_V851_FILES} ${C2A_UBOOT_V821_FILES}"' in recipe, (
        "V851S patch ordering changed"
    )
    patches: list[Path] = []
    seen: set[str] = set()
    for var in RECIPE_VARIABLES:
        match = re.search(rf"^{var}\s*=\s*\"([^\"]*)\"", recipe, re.MULTILINE)
        assert match, f"missing patch list {var}"
        for item in re.findall(r"file://([^\s\\]+\.patch)", match[1]):
            assert item not in seen, f"duplicate patch {item}"
            seen.add(item)
            target = next((folder / item for folder in
                           (directory / "files/v851s3", directory / "files")
                           if (folder / item).is_file()), None)
            assert target, f"missing patch {item}"
            patches.append(target)
    assert len(patches) == 60, f"unexpected V851S patch stack length {len(patches)}"
    assert patches[-15].name == "0061-v851s-spl-require-fit-image-hashes.patch", (
        "V851S optional FIT hash guard not ordered after base SPL loader"
    )
    assert patches[-14].name == "0062-v851s-conditional-mmc-new-mode.patch", (
        "V851S conditional MMC mode patch must follow SoC/board selections"
    )
    return patches


def check_mmc_selection(kconfig: str) -> None:
    """NCAT2 and V851S must not force a disabled MMC driver dependency."""
    for symbol in ("SUNXI_GEN_NCAT2", "MACH_SUN8I_V851S"):
        stanza = re.search(rf"(?ms)^config {symbol}\n(?P<body>.*?)(?=^config |\Z)",
                           kconfig)
        assert stanza, f"missing Kconfig symbol {symbol}"
        selects = re.findall(r"^\s*select MMC_SUNXI_HAS_NEW_MODE(?: if [^\n]+)?$",
                             stanza['body'], flags=re.MULTILINE)
        assert selects == ["\tselect MMC_SUNXI_HAS_NEW_MODE if MMC_SUNXI"], (
            f"disabled MMC must not select unsupported new mode in {symbol}"
        )


def run(args: list[str], cwd: Path | None = None) -> str:
    result = subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def verify(source: Path, patch_tool: Path) -> dict[str, object]:
    patches = recipe_patches(RECIPE.read_text())
    assert patch_tool.is_file(), f"missing GNU patch tool {patch_tool}"
    assert run(["git", "-C", str(source), "cat-file", "-t", PIN]) == "commit", (
        "pinned upstream U-Boot object unavailable"
    )
    with tempfile.TemporaryDirectory(prefix="v851se-patchstack-") as tmp:
        checkout = Path(tmp) / "uboot"
        run(["git", "-C", str(source), "worktree", "add", "--detach", str(checkout), PIN])
        try:
            for index, patch in enumerate(patches, 1):
                try:
                    run([str(patch_tool), "-p1", "--batch", "--forward",
                         "--fuzz=0", "-i", str(patch)], checkout)
                except subprocess.CalledProcessError as error:
                    detail = (error.stdout or "")[-1000:] + (error.stderr or "")[-1000:]
                    raise AssertionError(f"failed patch {index}/{len(patches)} "
                                         f"{patch.name}: {detail}") from error
            # Check exact final post-patch C source (without an actual compiler).
            loader = (checkout / "arch/arm/mach-sunxi/spl_spi_sunxi.c").read_text()
            fit = (checkout / "common/spl/spl_fit.c").read_text()
            assert "Never read NAND using geometry/ECC for a different chip" in loader
            assert "ret = -ENODEV;" in loader
            assert "CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES" in fit
            assert "FIT image missing required hash" in fit
            check_mmc_selection((checkout / "arch/arm/mach-sunxi/Kconfig").read_text())
        finally:
            run(["git", "-C", str(source), "worktree", "remove", "--force", str(checkout)])
    return {"upstream_rev": PIN, "patches_applied": len(patches),
            "patch_fuzz": 0, "uboot_compiled": False, "flashable": False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="local git clone containing pinned U-Boot object")
    parser.add_argument("--patch-tool", type=Path, default=Path(shutil.which("patch") or "/missing-patch"))
    parser.add_argument("--json", action="store_true")
    opts = parser.parse_args()
    result = verify(opts.source, opts.patch_tool)
    if opts.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"V851SE quilt stack: {result['patches_applied']} patches applied cleanly "
              f"(fuzz=0); SOURCE ONLY, NOT COMPILED/FLASHABLE")


if __name__ == "__main__":
    main()
