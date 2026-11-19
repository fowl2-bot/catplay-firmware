#!/usr/bin/env python3
"""Fail-closed V851SE radio package inventory from a real Yocto image manifest.

Consumes only existing plaintext rootfs package manifests. Does not imply
files are present inside the image, module loadability, hardware operation,
redistribution rights or that a historical build represents the newest HEAD.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

KERNEL_RELEASE = "7.2.13"
ARCH_MACHINE = "v851se_yunlian"
RADIO_RUNTIME = frozenset({
    "aic8800", "aic8800-fw-aic8800d80", "carlinkit-mini-nvram",
    "carlinkit-init", "carlinkit-otalib", "hostapd", "bluez5",
    "busybox", "dbus-1", "wireless-regdb-static",
})
RADIO_MODULES = frozenset({
    f"kernel-module-aic8800-{name}-{KERNEL_RELEASE}"
    for name in ("bsp", "fdrv", "btlpm")
} | {f"kernel-module-hci-uart-{KERNEL_RELEASE}"})
RADIO_REQUIRED = RADIO_RUNTIME | RADIO_MODULES
MODULE_PATTERN = re.compile(r"^kernel-module-(?:aic8800-(?:bsp|fdrv|btlpm)|hci-uart)-(.+)$")


class ManifestError(ValueError):
    pass


def inspect_manifest(path: Path) -> dict:
    if not path.is_file() or path.is_symlink():
        raise ManifestError(f"no regular rootfs package manifest: {path.name}")
    raw = path.read_bytes()
    if not raw:
        raise ManifestError("empty rootfs package manifest")
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError as exc:
        raise ManifestError("manifest must be UTF-8 text") from exc

    packages: dict[str, tuple[str, str]] = {}
    for row, line in enumerate(lines, 1):
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 3:
            raise ManifestError(f"manifest line {row}: expected package, architecture and version")
        pkg, arch, version = fields
        if pkg in packages:
            raise ManifestError(f"duplicate rootfs package: {pkg}")
        packages[pkg] = (arch, version)

    missing = RADIO_REQUIRED - packages.keys()
    if missing:
        raise ManifestError(f"rootfs missing radio packages: {sorted(missing)}")
    for pkg, (arch, _) in packages.items():
        match = MODULE_PATTERN.fullmatch(pkg)
        if match and pkg not in RADIO_MODULES:
            raise ManifestError(f"unexpected radio module kernel version: {pkg}")
    for pkg in RADIO_MODULES:
        arch, _ = packages[pkg]
        if arch != ARCH_MACHINE:
            raise ManifestError(f"radio kernel module {pkg} has wrong architecture {arch}")
    if packages["carlinkit-mini-nvram"][0] not in ("all", ARCH_MACHINE):
        raise ManifestError("NVRAM package has unexpected target architecture")

    return {
        "machine": "v851se-yunlian",
        "kernel_release": KERNEL_RELEASE,
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "package_count": len(packages),
        "required_radio_package_count": len(RADIO_REQUIRED),
        "radio_packages": [
            {"package": name, "architecture": packages[name][0], "version": packages[name][1]}
            for name in sorted(RADIO_REQUIRED)
        ],
        "inspection": "Yocto rootfs text manifest only; build provenance is external",
        "not_hardware_tested": True,
        "not_flashable": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = inspect_manifest(args.manifest)
    except (ManifestError, OSError) as exc:
        print(f"V851SE radio rootfs manifest verification FAILED: {exc}", file=sys.stderr)
        return 1
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    print(f"Checked {report['required_radio_package_count']} required radio packages "
          f"in {report['package_count']} rootfs manifest entries; NOT HARDWARE TESTED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
