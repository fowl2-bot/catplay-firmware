#!/usr/bin/env python3
"""Verify real BitBake-installed *and package-split* AIC8800/NVRAM contents.

Reads private artifacts in the CI runner only; writes a JSON text inventory,
never firmware or .ko data. An offline file manifest is NOT a device test or
proof of resolved module ABI/firmware rights.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from typing import Callable
from elf32_allocated_sections import ElfSectionError, allocated_fingerprint
from pathlib import Path
import re
import sys

D80_FIRMWARE = frozenset({
    "fw_patch_table_8800d80_u02.bin", "fw_adid_8800d80_u02.bin",
    "fw_patch_8800d80_u02.bin", "fw_patch_8800d80_u02_ext0.bin",
    "fmacfw_8800d80_h_u02.bin", "fmacfw_8800d80_u02.bin",
})
D80_CONFIG = frozenset({"aic_userconfig_8800d80.txt", "aic_rf_calib.bin"})
KERNEL_MODULES = frozenset({"aic8800_bsp.ko", "aic8800_fdrv.ko", "aic8800_btlpm.ko"})
D80_PATH = ("lib", "firmware", "aic8800_fw", "SDIO", "aic8800D80")
MODULE_PKG = re.compile(r"^kernel-module-aic8800-(bsp|fdrv|btlpm)-7\.2\.13(?:[-+._A-Za-z0-9]*)?$")


class PackageError(ValueError):
    pass


def module_elf_metadata(path: Path) -> tuple[str, str]:
    """Preserve loadable ELF ABI identity when Yocto strips debug symbols."""
    from check_module_abi import AbiError, parse_modinfo, read_elf_header, read_modinfo, verify_arm_elf
    try:
        verify_arm_elf(read_elf_header(path), path.name)
        info = parse_modinfo(read_modinfo(path), path.name)
    except AbiError as exc:
        raise PackageError(f"{path.name}: invalid packaged ELF module: {exc}") from exc
    vermagic = info.get("vermagic", "").strip()
    if not vermagic:
        raise PackageError(f"{path.name}: packaged ELF lacks vermagic")
    return vermagic, info.get("depends", "")


def index_exports(root: Path) -> dict[tuple[str, str, str, tuple[str, ...]], Path]:
    """Index only the private target workdir's file paths (no binaries output)."""
    if not root.is_dir():
        raise PackageError(f"missing private module/package export directory: {root}")
    indexed = {}
    recipe_workdirs: dict[str, set[Path]] = {}
    # Limit scanning to two recipe workdirs. Walking all of /cache/build also
    # traverses populated Yocto downloads/sstate and is much slower and less
    # predictable on warm runners.
    for recipe in ("aic8800", "carlinkit-mini-nvram"):
        for workdir in root.glob(f"tmp*/work/*/{recipe}/*"):
            for stage in ("image", "packages-split"):
                stage_dir = workdir / stage
                if not stage_dir.is_dir():
                    continue
                for entry in stage_dir.rglob("*"):
                    if not entry.is_file():
                        continue
                    recipe_workdirs.setdefault(recipe, set()).add(workdir)
                    if not entry.resolve().is_relative_to(root.resolve()):
                        raise PackageError(f"exported symlink leaves root: {entry.name}")
                    if stage == "image":
                        package = "(install-image)"
                        suffix = entry.relative_to(stage_dir).parts
                    else:
                        subparts = entry.relative_to(stage_dir).parts
                        if len(subparts) < 2:
                            continue
                        package, suffix = subparts[0], subparts[1:]
                    # Standard targets may use /lib or /usr/lib (usrmerge).
                    # Normalize the latter to allow exact manifest checks,
                    # while detecting collisions if *both* paths are present.
                    if suffix[:2] == ("usr", "lib"):
                        suffix = suffix[1:]
                    key = (recipe, stage, package, suffix)
                    if key in indexed:
                        raise PackageError(f"duplicate exported package file: {recipe}/{stage}/{package}/{('/'.join(suffix))}")
                    indexed[key] = entry
    # Never combine image files from one recipe build with packages-split
    # files from a different build (same PN and filenames but different PV,
    # tune or source revision). Exact hashes alone do not establish origin.
    for recipe, workdirs in recipe_workdirs.items():
        if len(workdirs) != 1:
            raise PackageError(f"mixed {recipe} BitBake workdirs across image/packages-split")
    return indexed


def find_set(index: dict, recipe: str, stage: str, package: str, prefix: tuple[str, ...]) -> dict[str, Path]:
    found = {}
    for (r, s, pkg, suffix), path in index.items():
        if r == recipe and s == stage and pkg == package and suffix[:len(prefix)] == prefix:
            if len(suffix) != len(prefix) + 1:
                raise PackageError(f"unexpected nested package file in {recipe}/{package}: {suffix}")
            name = suffix[-1]
            if name in found:
                raise PackageError(f"duplicate packaged filename: {name}")
            found[name] = path
    return found


def verify_pair(index: dict, recipe: str, package: str, prefix: tuple[str, ...], expected: frozenset[str]) -> list[dict]:
    original = find_set(index, recipe, "image", "(install-image)", prefix)
    split = find_set(index, recipe, "packages-split", package, prefix)
    if set(original) != expected or set(split) != expected:
        raise PackageError(
            f"{recipe}/{package}: installed {sorted(original)}, split {sorted(split)}, "
            f"expected {sorted(expected)}"
        )
    result = []
    for name in sorted(expected):
        installed, packaged = original[name], split[name]
        if installed.stat().st_mode & 0o777 != 0o644 or packaged.stat().st_mode & 0o777 != 0o644:
            raise PackageError(f"{recipe}/{name}: file permission must be 0644")
        before = hashlib.sha256(installed.read_bytes()).hexdigest()
        after = hashlib.sha256(packaged.read_bytes()).hexdigest()
        if before != after:
            raise PackageError(f"{recipe}/{name}: package content changed from install image")
        if installed.stat().st_size == 0:
            raise PackageError(f"{recipe}/{name}: empty packaged file")
        result.append({"name": name, "package": package, "bytes": packaged.stat().st_size, "sha256": after})
    return result


def verify_exclusive_firmware_owner(index: dict, recipe: str, owner: str,
                                    expected: frozenset[str]) -> None:
    """No duplicate, unaccounted-for D80 blobs in a different split package.

    Existing verify_pair checks only the *correct* package; without this
    cross-package check a recipe could silently ship extra private blobs in
    its main/debug/other packages despite an exact expected fw split.
    """
    for (r, stage, package, suffix), _ in index.items():
        if r != recipe or stage != "packages-split":
            continue
        if suffix[:len(D80_PATH)] != D80_PATH:
            continue
        if package != owner:
            raise PackageError(f"{recipe}: D80 firmware/config in wrong split package {package}")
        if len(suffix) != len(D80_PATH) + 1 or suffix[-1] not in expected:
            raise PackageError(f"{recipe}: unexpected D80 payload in {owner}")


def inspect_packages(
    root: Path,
    nvram_reference: Path | None = None,
    module_reader: Callable[[Path], tuple[str, str]] = module_elf_metadata,
    fingerprint_reader: Callable[[Path], tuple] = allocated_fingerprint,
) -> dict:
    index = index_exports(root)
    if not index:
        raise PackageError("no retained AIC/NVRAM package images; check RM_WORK_EXCLUDE for rm_work")
    verify_exclusive_firmware_owner(index, "aic8800", "aic8800-fw-aic8800d80", D80_FIRMWARE)
    firmwares = verify_pair(index, "aic8800", "aic8800-fw-aic8800d80", D80_PATH, D80_FIRMWARE)
    # A successful BitBake recipe target does not imply its ${D} survives a
    # warm sstate-only hit. RM_WORK_EXCLUDE preserves existing workdirs, but
    # cannot reconstruct one skipped by do_install. Diagnose that specific
    # failure before reporting a misleading NVRAM packaging defect.
    nvram_workdirs = sorted(root.glob("tmp*/work/*/carlinkit-mini-nvram/*"))
    if not nvram_workdirs:
        raise PackageError(
            "NVRAM workdir absent after successful BitBake: sstate-only task reuse "
            "or rm_work; force --unglitch-recipe carlinkit-mini-nvram and "
            "retain it with RM_WORK_EXCLUDE"
        )
    verify_exclusive_firmware_owner(index, "carlinkit-mini-nvram", "carlinkit-mini-nvram", D80_CONFIG)
    configs = verify_pair(index, "carlinkit-mini-nvram", "carlinkit-mini-nvram", D80_PATH, D80_CONFIG)
    if nvram_reference is not None:
        if not nvram_reference.is_dir():
            raise PackageError(f"NVRAM reference source directory missing: {nvram_reference}")
        for config in configs:
            path = nvram_reference / config["name"]
            if not path.is_file() or path.is_symlink():
                raise PackageError(f"NVRAM tracked input missing or not a regular file: {config['name']}")
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest != config["sha256"]:
                raise PackageError(f"NVRAM packaged bytes differ from tracked source: {config['name']}")

    # Vendor driver recipe inherits OE-Core module.bbclass, which auto-splits
    # the three .ko files into kernel-module-* packages. Require every split
    # package to contain precisely one matching installed module.
    image_modules = {}
    split_modules = {}
    for (recipe, stage, package, suffix), path in index.items():
        if recipe != "aic8800" or len(suffix) < 4 or suffix[:2] != ("lib", "modules") or not suffix[-1].endswith(".ko"):
            continue
        name = suffix[-1]
        if name not in KERNEL_MODULES:
            raise PackageError(f"unexpected AIC module: {name}")
        if not re.match(r"^7\.2\.13(?:[-+._A-Za-z0-9]*)?$", suffix[2]):
            raise PackageError(f"unexpected AIC module kernel install version: {suffix[2]}")
        # OE-Core's split debug package legitimately carries a *second*
        # .ko-named file beneath /lib/modules/.../.debug/. This is debug
        # symbols, NOT a duplicate loadable kernel-module-* package. Ignore
        # exactly that case, while refusing a module placed directly in the
        # wrong package or a disguised runtime module with no .debug parent.
        if stage == "packages-split" and package == "aic8800-dbg" and ".debug" in suffix[3:-1]:
            continue
        if stage == "image":
            if name in image_modules:
                raise PackageError(f"duplicate installed module {name}")
            image_modules[name] = path
        elif stage == "packages-split":
            match = MODULE_PKG.fullmatch(package)
            if not match or name != f"aic8800_{match.group(1)}.ko":
                raise PackageError(f"wrong split module package {package}/{name}")
            if name in split_modules:
                raise PackageError(f"duplicate packaged module {name}")
            split_modules[name] = path
    if set(image_modules) != KERNEL_MODULES or set(split_modules) != KERNEL_MODULES:
        raise PackageError(
            f"AIC module package split incomplete: installed={sorted(image_modules)}, split={sorted(split_modules)}"
        )
    modules = []
    for name in sorted(KERNEL_MODULES):
        installed, packaged = image_modules[name], split_modules[name]
        if installed.stat().st_mode & 0o777 != 0o644 or packaged.stat().st_mode & 0o777 != 0o644:
            raise PackageError(f"module {name}: invalid mode")
        before = hashlib.sha256(installed.read_bytes()).hexdigest()
        after = hashlib.sha256(packaged.read_bytes()).hexdigest()
        if packaged.stat().st_size == 0:
            raise PackageError(f"module {name}: empty runtime package module")
        # Normal OE-Core do_package splits .debug ELF sections. The packaged
        # loadable .ko may differ byte-for-byte from ${D} without indicating
        # corruption. Keep firmware/NVRAM exact-byte checks unchanged, but
        # require ELF32/ARM + identical vermagic/dependencies if stripped.
        if before != after:
            if module_reader(installed) != module_reader(packaged):
                raise PackageError(f"module {name}: packaged ELF ABI differs from compiled install")
            try:
                same_loadable = fingerprint_reader(installed) == fingerprint_reader(packaged)
            except (ElfSectionError, OSError) as exc:
                raise PackageError(f"module {name}: cannot verify stripped ELF loadable sections: {exc}") from exc
            if not same_loadable:
                raise PackageError(f"module {name}: stripped package differs in allocated sections or runtime relocations")
        modules.append({
            "name": name,
            "bytes": packaged.stat().st_size,
            "sha256": after,
            "installed_sha256": before,
            "stripped_or_changed": before != after,
            "abi_compared": before != after,
            "loadable_sections_compared": before != after,
        })
    return {
        "machine": "v851se-yunlian", "package_qa": "offline fileset and split contents",
        "hardware_tested": False, "flashable": False,
        "firmware": firmwares, "nvram": configs, "kernel_modules": modules,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--nvram-reference", type=Path, required=True,
                        help="read-only tracked input files, not published as artifacts")
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = inspect_packages(args.root, nvram_reference=args.nvram_reference)
    except PackageError as exc:
        print(f"V851SE package verification FAILED: {exc}", file=sys.stderr)
        return 1
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print("Validated 6 D80 firmware + 2 NVRAM files + 3 split module packages (private local files, text report only)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
