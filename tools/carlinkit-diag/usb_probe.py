#!/usr/bin/env python3
"""Passive USB device inventory via Linux sysfs; no USB control transfers."""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path

FIELDS = ("idVendor", "idProduct", "bcdDevice", "bDeviceClass", "bDeviceSubClass",
          "bDeviceProtocol", "bConfigurationValue", "bNumConfigurations", "speed", "manufacturer",
          "product", "serial", "busnum", "devnum", "version", "bMaxPower")
IF_FIELDS = ("bInterfaceNumber", "bInterfaceClass", "bInterfaceSubClass", "bInterfaceProtocol", "interface")
USB_CLASS = {
    0x01: "audio", 0x02: "communications", 0x03: "HID", 0x06: "still-image/PTP",
    0x08: "mass-storage", 0x09: "hub", 0x0A: "CDC-data", 0x0E: "video",
    0xE0: "wireless-controller", 0xEF: "miscellaneous", 0xFF: "vendor-specific"
}
# We do NOT issue USB requests or read raw descriptors. Serial is included by user request.
def read_text(p: Path) -> str | None:
    try:
        return p.read_text(encoding="utf-8", errors="replace").strip()[:256]
    except (OSError, UnicodeError):
        return None

def driver_name(p: Path) -> str | None:
    try:
        return (p / "driver").resolve(strict=True).name if (p / "driver").is_symlink() else None
    except OSError:
        return None

def describe_class(c: str | None, sub: str | None, proto: str | None) -> str:
    try:
        cls = int(c or "", 16)
    except ValueError:
        return "unknown"
    if cls == 0xFF and sub == "42" and proto == "01":
        return "vendor-specific (ADB-compatible interface signature; not proof ADB works)"
    if cls == 0x02 and sub == "02":
        return "communications / ACM (potential serial)"
    return USB_CLASS.get(cls, f"class 0x{cls:02x}")

def scan(root: Path) -> list[dict]:
    if not root.is_dir():
        raise FileNotFoundError(f"USB sysfs directory missing: {root}")
    out = []
    for p in sorted(root.iterdir(), key=lambda x: x.name):
        if not re.fullmatch(r"\d+-\d+(?:\.\d+)*", p.name):
            continue
        vendor = read_text(p / "idVendor")
        product = read_text(p / "idProduct")
        if vendor is None or product is None:
            continue
        d = {"sysfs_name": p.name}
        for k in FIELDS:
            v = read_text(p / k)
            if v is not None:
                d[k] = v
        d["class_description"] = describe_class(d.get("bDeviceClass"), d.get("bDeviceSubClass"), d.get("bDeviceProtocol"))
        d["driver"] = driver_name(p)
        d["interfaces"] = []
        # e.g. 1-2:1.0, 1-2:1.1
        for it in sorted(root.glob(p.name + ":*"), key=lambda x: x.name):
            i = {"sysfs_name": it.name}
            for k in IF_FIELDS:
                v = read_text(it / k)
                if v is not None:
                    i[k] = v
            i["driver"] = driver_name(it)
            i["class_description"] = describe_class(i.get("bInterfaceClass"), i.get("bInterfaceSubClass"), i.get("bInterfaceProtocol"))
            d["interfaces"].append(i)
        out.append(d)
    return out

def collect(root: Path) -> dict:
    return {
        "tool": "carlinkit-usb-probe-v0.3",
        "captured_utc": datetime.now(timezone.utc).isoformat(),
        "method": "Linux sysfs read-only; no device requests performed",
        "identity_note": "USB serial numbers included by user request; a serial may be absent or empty",
        "devices": scan(root),
    }

def diff(current: dict, baseline: dict) -> list[dict]:
    previous = {d["sysfs_name"] + ":" + d.get("idVendor", "") + ":" + d.get("idProduct", "") for d in baseline.get("devices", [])}
    return [d for d in current.get("devices", []) if d["sysfs_name"] + ":" + d.get("idVendor", "") + ":" + d.get("idProduct", "") not in previous]

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=Path("/sys/bus/usb/devices"), help=argparse.SUPPRESS)
    ap.add_argument("--baseline", type=Path, help="JSON file captured BEFORE attaching dongle to WSL")
    ap.add_argument("--output", type=Path, help="Save JSON report including USB serial numbers if exposed")
    ap.add_argument("--json", action="store_true", help="Print JSON instead of a summary")
    args = ap.parse_args()
    try:
        current = collect(args.root)
    except FileNotFoundError as err:
        ap.exit(2, f"{err}\nThis Linux environment may not have USB sysfs; run inside WSL after USB attachment.\n")
    if args.baseline:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        current["new_devices"] = diff(current, baseline)
    if args.output:
        args.output.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(current, indent=2))
    else:
        print("USB sysfs snapshot (serial numbers included when available)")
        targets = current.get("new_devices", current["devices"])
        if args.baseline:
            print(f"New or changed devices vs baseline: {len(targets)}")
        if not targets:
            print("No matching devices; Windows may still own the dongle (usbipd attach needed).")
        for d in targets:
            print(f"{d['sysfs_name']} {d['idVendor']}:{d['idProduct']} {d.get('product', '')} {d.get('manufacturer', '')} serial={d.get('serial', '?')} speed={d.get('speed', '?')}Mbps driver={d.get('driver') or 'none'}")
            for it in d["interfaces"]:
                print(f"  {it['sysfs_name']} {it['class_description']} ({it.get('bInterfaceClass','??')}/{it.get('bInterfaceSubClass','??')}/{it.get('bInterfaceProtocol','??')}) driver={it.get('driver') or 'none'}")
        if args.output:
            print(f"Saved: {args.output}")

if __name__ == "__main__":
    main()
