#!/usr/bin/env python3
"""Offline-only structural USB descriptor baseline from saved `lsusb -v` text.

Reads two PRIVATE text captures. Reports only allowlisted numeric USB fields and
mismatch categories; never serials, strings, USB paths, host IDs or raw bytes.
No USB, ADB, subprocess, network, sysfs or privileged operations are invoked.

This is NOT a full fidelity descriptor decoder, and structural equality is NOT
proof of operational iAP2/CarPlay restoration. Reject incomplete input.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

FIELDS = {
    "Device Descriptor": ("bcdUSB", "bDeviceClass", "bDeviceSubClass",
                          "bDeviceProtocol", "bMaxPacketSize0", "idVendor",
                          "idProduct", "bcdDevice", "bNumConfigurations"),
    "Configuration Descriptor": ("bConfigurationValue", "bNumInterfaces",
                                 "bmAttributes", "MaxPower"),
    "Interface Descriptor": ("bInterfaceNumber", "bAlternateSetting",
                             "bNumEndpoints", "bInterfaceClass", "bInterfaceSubClass",
                             "bInterfaceProtocol"),
    "Endpoint Descriptor": ("bEndpointAddress", "bmAttributes",
                            "wMaxPacketSize", "bInterval"),
}
HEADER = re.compile(r"^(\s*)(Device Descriptor|Configuration Descriptor|Interface Descriptor|Endpoint Descriptor):\s*$")
FIELD = re.compile(r"^(\s*)([A-Za-z][A-Za-z0-9]*)\s+(0x[0-9a-fA-F]+|[0-9]+\.[0-9]+|[0-9]+)(?:\s|$)")


class IncompleteCapture(ValueError):
    pass


def parse_lsusb(text):
    if not isinstance(text, str) or len(text) > 2_000_000:
        raise IncompleteCapture("invalid or oversized input")
    sections = []
    current = None
    for line in text.splitlines():
        h = HEADER.match(line)
        if h:
            current = {"section": h.group(2), "fields": {}, "indent": len(h.group(1))}
            sections.append(current)
            continue
        m = FIELD.match(line)
        if m and current:
            indent, key, val = m.groups()
            # usbutils nests class-specific details inside endpoint/interface
            # descriptors. Match only direct fields, never nested duplicates.
            if len(indent) != current["indent"] + 2:
                continue
            if key not in FIELDS[current["section"]]:
                continue
            if key in current["fields"]:
                raise IncompleteCapture("duplicate descriptor field")
            # Capture bcdUSB/bcdDevice as literal 4-digit major/minor BCD;
            # not as decimal or a floating point value.
            if key in ("bcdUSB", "bcdDevice"):
                value = val
            else:
                value = int(val, 16 if val.lower().startswith("0x") else 10)
            current["fields"][key] = value
    devices = [s for s in sections if s["section"] == "Device Descriptor"]
    if len(devices) != 1:
        raise IncompleteCapture("expected exactly one USB device descriptor")
    for s in sections:
        needed = FIELDS[s["section"]]
        # MaxPower might be displayed as 500mA and is not always parseable.
        if s["section"] == "Configuration Descriptor":
            needed = tuple(k for k in needed if k != "MaxPower")
        missing = [key for key in needed if key not in s["fields"]]
        if missing:
            raise IncompleteCapture("incomplete " + s["section"] + " fields: " + ",".join(missing))
    device = devices[0]
    stock_identity = device["fields"]
    if (stock_identity["idVendor"], stock_identity["idProduct"],
            stock_identity["bNumConfigurations"]) != (0x05ac, 0x12a8, 4):
        raise IncompleteCapture("not the expected four-configuration stock iPhone gadget")
    cfgs = [s for s in sections if s["section"] == "Configuration Descriptor"]
    if not cfgs or len(cfgs) != device["fields"]["bNumConfigurations"]:
        raise IncompleteCapture("configuration count mismatch or capture truncated")
    if {s["fields"]["bConfigurationValue"] for s in cfgs} != {1, 2, 3, 4}:
        raise IncompleteCapture("stock configuration values must be 1, 2, 3, 4")
    cfg_idx = -1
    current_iface = None
    seen_per_config = {}
    endpoints_per_iface = {}
    for s in sections:
        if s["section"] == "Configuration Descriptor":
            cfg_idx += 1
            seen_per_config[cfg_idx] = set()
            current_iface = None
        elif s["section"] == "Interface Descriptor":
            if cfg_idx < 0:
                raise IncompleteCapture("interface precedes configuration")
            number = s["fields"]["bInterfaceNumber"]
            alternate = s["fields"]["bAlternateSetting"]
            tag = (cfg_idx, number, alternate)
            if tag in endpoints_per_iface:
                raise IncompleteCapture("duplicate interface/alternate tuple")
            endpoints_per_iface[tag] = [s, 0]
            seen_per_config[cfg_idx].add(number)
            current_iface = tag
        elif s["section"] == "Endpoint Descriptor":
            if current_iface is None:
                raise IncompleteCapture("endpoint precedes interface")
            endpoints_per_iface[current_iface][1] += 1
    for idx, cfg in enumerate(cfgs):
        if len(seen_per_config[idx]) != cfg["fields"]["bNumInterfaces"]:
            raise IncompleteCapture("interface count mismatch")
    for iface, endpoint_count in endpoints_per_iface.values():
        if iface["fields"]["bNumEndpoints"] != endpoint_count:
            raise IncompleteCapture("interface endpoint count mismatch")
    # Ordered sections preserve original configuration/interface/endpoint layout.
    return [{"section": s["section"], "fields": s["fields"]} for s in sections]


def compare(baseline, restored):
    a, b = parse_lsusb(baseline), parse_lsusb(restored)
    am = [x["section"] for x in a]
    bm = [x["section"] for x in b]
    if am != bm:
        reason = "descriptor_section_order_or_count_changed"
    elif a != b:
        reason = "descriptor_numeric_fields_changed"
    else:
        reason = "structural_fields_match"
    return {"mode": "offline_numeric_descriptor_comparison_only",
            "baseline_sha256": hashlib.sha256(json.dumps(a, sort_keys=True).encode()).hexdigest(),
            "restored_sha256": hashlib.sha256(json.dumps(b, sort_keys=True).encode()).hexdigest(),
            "baseline_sections": len(a), "restored_sections": len(b),
            "structural_match": a == b,
            "reason": reason,
            "proves_usb_functionality": False,
            "notes": "Host descriptors alone cannot prove iAP2, ADB or recovery; full physical test separately gated"}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline", type=Path)
    p.add_argument("restored", type=Path)
    args = p.parse_args(argv)
    try:
        inputs = [x.read_text(encoding="utf-8", errors="replace") for x in (args.baseline, args.restored)]
        print(json.dumps(compare(*inputs), indent=2, sort_keys=True))
    except (OSError, ValueError):
        print("Incomplete/private USB descriptor capture; comparison refused", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
