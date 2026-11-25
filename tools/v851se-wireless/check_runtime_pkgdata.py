#!/usr/bin/env python3
"""Verify the BitBake package dependency graph for offline V851SE radio.

Uses *generated target pkgdata*, not assumptions about recipe FILES/RDEPENDS.
Outputs JSON metadata only; does not inspect or publish vendor firmware.
This is not rootfs inclusion or device-modprobe evidence.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

from radio_kernel_release import LEGACY_RELEASE, MODULE_PATTERN, validate_release, read_release, discover_release

KERNEL_VERSION = LEGACY_RELEASE
MODULE_NAMES = ("aic8800-bsp", "aic8800-fdrv", "aic8800-btlpm")
MODULE_PKG_NAMES = tuple(f"kernel-module-{name}-{KERNEL_VERSION}" for name in MODULE_NAMES)
FIRMWARE_PKG = "aic8800-fw-aic8800d80"
NVRAM_PKG = "carlinkit-mini-nvram"
# The real C2A rootfs package manifest uses dbus-1, not a `dbus` binary
# package. Require the actual DBus daemon + library and static regdb, and
# separately the kernel's UART HCI transport expected by the AIC chipset.
REQUIRED_USERSPACE = (
    "hostapd", "bluez5", "busybox", "dbus-1", "libdbus-1-3",
    "wireless-regdb-static", "kernel-module-hci-uart-7.2.13",
)


class PkgdataError(ValueError):
    pass


def pkgdata_lines(path: Path) -> dict[str, str]:
    entries = {}
    for line in path.read_text().splitlines():
        if ": " not in line:
            continue
        key, value = line.split(": ", 1)
        # Pinned OE-Core oe.packagedata.write_if_exists emits one of:
        # RDEPENDS:<pkg>: <value>  (package-specific)
        # RDEPENDS: <value>        (fallback generic)
        # read_subpkgdata_dict strips the exact :<pkg> suffix. Mirror that
        # behaviour instead of falsely reporting every split module missing.
        if key.endswith(":" + path.name):
            key = key[:-(len(path.name) + 1)]
        if key in entries:
            raise PkgdataError(f"duplicate {key} in pkgdata {path.name}")
        entries[key] = value.strip()
    return entries


def require_package(runtime: Path, name: str) -> dict[str, str]:
    path = runtime / name
    if not path.is_file() or path.is_symlink():
        raise PkgdataError(f"missing generated runtime pkgdata for {name}")
    data = pkgdata_lines(path)
    if not data:
        raise PkgdataError(f"empty runtime pkgdata for {name}")
    return data


def required_dependency(metadata: dict[str, str], owner: str, dependency: str) -> None:
    raw = metadata.get("RDEPENDS", "")
    # BitBake may encode versioned deps: "foo (>= 1.0)". Match the complete
    # package name, not only a substring of another module package.
    if re.search(r"(?:^|\s)" + re.escape(dependency) + r"(?=$|\s)", raw) is None:
        raise PkgdataError(f"{owner}: RDEPENDS missing required {dependency}")


def require_kernel_dependency(metadata: dict[str, str], owner: str, release: str) -> None:
    expected = f"kernel-{release}"
    required_dependency(metadata, owner, expected)
    # Reject conflicting release edges even if the expected edge is also present.
    raw = metadata.get("RDEPENDS", "")
    dependencies = re.findall(r"(?:^|\s)(kernel-\d[^\s()]*)(?=$|\s)", raw)
    if any(dep != expected for dep in dependencies):
        raise PkgdataError(f"{owner}: conflicting kernel release dependency")


def inspect_component_pkgdata(runtime: Path, nvram_runtime: Path, kernel_release: str) -> dict:
    """Check genuine per-recipe metadata only; never imply target-wide closure."""
    release = validate_release(kernel_release)
    modules = tuple(f"kernel-module-{name}-{release}" for name in MODULE_NAMES)
    needed = ("aic8800", FIRMWARE_PKG) + modules
    meta = {name: require_package(runtime, name) for name in needed}
    require_package(nvram_runtime, NVRAM_PKG)
    for name in modules:
        required_dependency(meta["aic8800"], "aic8800", name)
        require_kernel_dependency(meta[name], name, release)
    required_dependency(meta[modules[1]], modules[1], modules[0])
    for path in runtime.iterdir():
        if MODULE_PATTERN.fullmatch(path.name) and not path.name.endswith(".packaged") and path.name not in modules:
            raise PkgdataError(f"unexpected radio module kernel version: {path.name}")
    return {"kernel_release": release, "present_packages": sorted((*needed, NVRAM_PKG)),
            "verified_dependencies": {"aic8800": list(modules), modules[1]: [modules[0]]},
            "inspection": "per-recipe generated pkgdata only", "not_target_wide": True}


def inspect_pkgdata(root: Path, kernel_release: str = LEGACY_RELEASE) -> dict:
    release = validate_release(kernel_release)
    modules = tuple(f"kernel-module-{name}-{release}" for name in MODULE_NAMES)
    userspace = REQUIRED_USERSPACE[:-1] + (f"kernel-module-hci-uart-{release}",)
    root = root.resolve()
    if not root.is_dir():
        raise PkgdataError(f"BitBake build directory is absent: {root}")
    # tmp*/pkgdata/<machine>/runtime holds the package *metadata*, which is
    # separate from rm_work-managed recipe image/ and packages-split/ output.
    matches = sorted(root.glob("tmp*/pkgdata/v851se-yunlian/runtime"))
    if len(matches) != 1:
        raise PkgdataError(
            f"expected one v851se-yunlian runtime pkgdata dir, found {len(matches)}"
        )
    runtime = matches[0]
    needed = ("aic8800", FIRMWARE_PKG, NVRAM_PKG) + modules + userspace
    package_meta = {name: require_package(runtime, name) for name in needed}
    for path in runtime.iterdir():
        if MODULE_PATTERN.fullmatch(path.name) and not path.name.endswith(".packaged") and path.name not in needed:
            raise PkgdataError(f"unexpected radio module kernel version: {path.name}")
    for module in modules:
        required_dependency(package_meta["aic8800"], "aic8800", module)
        require_kernel_dependency(package_meta[module], module, release)
    required_dependency(package_meta[modules[1]], modules[1], modules[0])

    result = {
        "machine": "v851se-yunlian", "kernel_version": release,
        "inspection": "BitBake target pkgdata, not rootfs or device",
        "not_booted": True, "not_flashable": True,
        "present_packages": sorted(package_meta),
        "verified_dependencies": {
            "aic8800": list(modules),
            f"kernel-module-aic8800-fdrv-{release}": [
                f"kernel-module-aic8800-bsp-{release}"
            ],
        },
    }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--kernel-release-file", type=Path)
    group.add_argument("--legacy-release", action="store_true", help="explicit historical 7.2.13 only")
    args = parser.parse_args()
    try:
        release = (LEGACY_RELEASE if args.legacy_release else read_release(args.kernel_release_file)
                   if args.kernel_release_file else discover_release(args.root))
        result = inspect_pkgdata(args.root, release)
    except (ValueError, OSError) as exc:
        print(f"V851SE pkgdata verification FAILED: {exc}", file=sys.stderr)
        return 1
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(f"Validated {len(result['present_packages'])} V851SE package metadata entries and AIC module dependency edges")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
