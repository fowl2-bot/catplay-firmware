#!/usr/bin/env python3
"""Sanitized USB-only aggregate of prior PRIVATE V851SE Wi-Fi ADB reports.

Pure offline parser: no network, USB, shell, configuration or firmware writes.
Print only allowlisted categories and aggregate counts; no raw commands,
serials, IP addresses, mount options, paths, identifiers or timestamps.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

KNOWN_MODULES = {"aic8800_bsp", "aic8800_fdrv", "evdev", "fm11_drv"}


def summarize_reports(files):
    summary = Counter()
    all_seen_modules = set()
    for path in files:
        report = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(report, dict) or not isinstance(report.get("adb"), dict):
            raise ValueError("unexpected report schema")
        adb = report["adb"]
        summary["reports"] += 1
        modules = adb.get("modules")
        if isinstance(modules, dict) and isinstance(modules.get("stdout"), str):
            summary["module_snapshots"] += 1
            names = set()
            for line in modules["stdout"].splitlines():
                fields = line.split()
                # /proc/modules: name size refcount dependencies state address
                if len(fields) >= 5 and fields[1].isdigit() and fields[2].isdigit():
                    names.add(fields[0])
            all_seen_modules.update(names)
            if any(x.startswith(("g_", "usb_f_", "libcomposite", "udc", "sunxi_udc"))
                   for x in names):
                summary["gadget_module_snapshots"] += 1
        mounts = adb.get("mounts")
        if isinstance(mounts, dict) and isinstance(mounts.get("stdout"), str):
            summary["mount_snapshots"] += 1
            fstypes = set()
            for line in mounts["stdout"].splitlines():
                fields = line.split()
                if len(fields) >= 4:
                    fstypes.add(fields[2])
            if "configfs" in fstypes:
                summary["configfs_mount_snapshots"] += 1
            if "functionfs" in fstypes:
                summary["functionfs_mount_snapshots"] += 1
    return {
        "scope": "offline_previously_saved_reports_only",
        **{key: summary[key] for key in (
            "reports", "module_snapshots", "mount_snapshots",
            "configfs_mount_snapshots", "functionfs_mount_snapshots",
            "gadget_module_snapshots")},
        "known_loaded_modules": sorted(all_seen_modules & KNOWN_MODULES),
        "unclassified_module_names_omitted": len(all_seen_modules - KNOWN_MODULES),
        "conclusion_limit": ("Captures are historical, not a contemporaneous USB preflight; "
                             "mount absence is not kernel capability absence"),
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path, help="private directory with earlier V851SE ADB JSON reports")
    args = p.parse_args(argv)
    try:
        files = sorted(args.directory.glob("v851se-adb-*.json"))
        if not files:
            raise ValueError("no matching historical reports")
        print(json.dumps(summarize_reports(files), indent=2, sort_keys=True))
    except (ValueError, OSError, UnicodeError, json.JSONDecodeError):
        print("Private report parsing failed; no raw report content printed", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
