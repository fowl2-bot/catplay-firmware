#!/usr/bin/env python3
"""Fail-closed metadata validation of *real* built AIC8800 kernel modules.

Input: private, local BitBake `image/lib/modules/.../*.ko` exports.
Output: text/JSON metadata only. Never serialise or publish module bytes.
This checks module identity/vermagic, not symbol resolution, probe or radio RF.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Callable

EXPECTED_MODULES = frozenset(("aic8800_bsp.ko", "aic8800_fdrv.ko", "aic8800_btlpm.ko"))
MODINFO_LINE = re.compile(r"^\s*\[\s*[0-9a-fA-F]+\]\s+([A-Za-z][A-Za-z0-9_]*)=(.*)$", re.M)


class AbiError(ValueError):
    pass


def read_modinfo(path: Path) -> str:
    try:
        result = subprocess.run(
            ["readelf", "-p", ".modinfo", str(path)],
            text=True, capture_output=True, check=False,
        )
    except FileNotFoundError as exc:
        raise AbiError("readelf is required for real ELF module verification") from exc
    if result.returncode:
        raise AbiError(f"readelf failed on {path.name}: {result.stderr.strip()}")
    return result.stdout


def read_elf_header(path: Path) -> str:
    try:
        result = subprocess.run(["readelf", "-h", str(path)], text=True,
                                capture_output=True, check=False)
    except FileNotFoundError as exc:
        raise AbiError("readelf is required for target ELF header verification") from exc
    if result.returncode:
        raise AbiError(f"readelf header check failed on {path.name}: {result.stderr.strip()}")
    return result.stdout


def verify_arm_elf(header: str, name: str) -> None:
    # The V851SE userspace is Cortex-A7 (ARM32 little-endian). A stale host
    # ELF, ARM64 module, linked executable, or big-endian module is not a
    # valid install artifact regardless of its textual .modinfo fields.
    required = (
        (r"(?m)^\s*Class:\s*ELF32\s*$", "ELF32"),
        (r"(?m)^\s*Data:\s*2's complement, little endian\s*$", "little-endian"),
        (r"(?m)^\s*Type:\s*REL\s+\(", "relocatable ELF"),
        (r"(?m)^\s*Machine:\s*ARM\s*$", "ARM32"),
    )
    for pattern, meaning in required:
        if not re.search(pattern, header):
            raise AbiError(f"{name}: expected {meaning} kernel module ELF header")


def inspect_modules(root: Path, reader: Callable[[Path], str] = read_modinfo,
                    header_reader: Callable[[Path], str] = read_elf_header) -> dict:
    """Validate the three Kbuild modules' actual .modinfo kernel ABI contracts."""
    root = root.resolve()
    if not root.is_dir():
        raise AbiError(f"module export root is absent: {root}")
    modules: dict[str, Path] = {}
    # Do NOT traverse the entire Yocto build root: downloaded sources and
    # sstate-cache may contain millions of unrelated files. Only inspect the
    # AIC install image for this machine; nothing outside it is an ABI proof.
    for image_dir in root.glob("tmp*/work/*/aic8800/*/image"):
      for path in image_dir.rglob("*.ko"):
        if path.name not in EXPECTED_MODULES:
            continue
        if path.name in modules:
            raise AbiError(f"duplicate module export: {path.name}")
        if not path.is_file() or not path.resolve().is_relative_to(root):
            raise AbiError(f"module is absent or leaves export root: {path.name}")
        modules[path.name] = path
    if set(modules) != EXPECTED_MODULES:
        candidates = sorted(root.glob("tmp*/work/*/aic8800/*/image"))
        hint = (
            "no AIC install-image workdir retained; check RM_WORK_EXCLUDE for rm_work"
            if not candidates else
            "retained AIC install-image dirs: " + ", ".join(str(p.relative_to(root)) for p in candidates[:3])
        )
        raise AbiError(
            f"missing AIC modules: {sorted(EXPECTED_MODULES - set(modules))}; "
            f"found: {sorted(modules)}; {hint}"
        )

    report = []
    all_versions = set()
    for name, path in sorted(modules.items()):
        parts = path.relative_to(root).parts
        # The module MUST come from the target recipe's install image, not
        # from an unrelated host kernel or a sstate/manifest cache.
        image_positions = [i for i, part in enumerate(parts) if part == "image"]
        if len(image_positions) != 1:
            raise AbiError(f"expected exactly one BitBake image path for {name}")
        if "aic8800" not in parts[:image_positions[0]]:
            raise AbiError(f"module not from aic8800 target recipe: {name}")
        suffix = parts[image_positions[0] + 1:]
        # usrmerge distributions can stage nonarch modules under /usr/lib.
        # Only the two standard module roots are accepted, not arbitrary dirs.
        if suffix[:1] == ("usr",):
            suffix = suffix[1:]
        if len(suffix) < 4 or suffix[:2] != ("lib", "modules"):
            raise AbiError(f"not a target /lib/modules or /usr/lib/modules install: {name}")
        installed_kernel = suffix[2]
        if not re.match(r"^7\.2\.13(?:[-+._A-Za-z0-9]*)$", installed_kernel):
            raise AbiError(f"unexpected kernel module install version: {installed_kernel}")

        verify_arm_elf(header_reader(path), name)
        raw = reader(path)
        info = dict(MODINFO_LINE.findall(raw))
        vermagic = info.get("vermagic", "").strip()
        if not vermagic:
            raise AbiError(f"missing ELF .modinfo vermagic: {name}")
        if vermagic.split()[0] != installed_kernel:
            raise AbiError(f"vermagic/install kernel version mismatch for {name}: {vermagic!r} vs {installed_kernel!r}")
        all_versions.add(vermagic)
        report.append({
            "module": name,
            "installed_kernel": installed_kernel,
            "vermagic": vermagic,
            "depends": info.get("depends", ""),
            "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        })
    if len(all_versions) != 1:
        raise AbiError(f"AIC module vermagic differs across modules: {sorted(all_versions)}")
    return {
        "machine": "v851se-yunlian", "inspection": "built ELF .modinfo only",
        "not_booted": True, "not_flashable": True,
        "module_count": len(report), "modules": report,
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--report", type=Path, required=True)
    args = p.parse_args()
    try:
        report = inspect_modules(args.root)
    except AbiError as exc:
        print(f"AIC8800 ABI inspection FAILED: {exc}", file=sys.stderr)
        return 1
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"Checked {report['module_count']} compiled AIC8800 modules against kernel vermagic (not device-tested)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
