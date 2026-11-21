#!/usr/bin/env python3
"""Parse a *previously saved*, optionally approved read-only gadget probe log.

This parser is fully OFFLINE: it never invokes ADB, shell, networking, USB or
sysfs. Produces allowlisted facts, never raw logs, serial numbers or unknown
configuration. It cannot assert permissions, watchdog readiness or TCP reachability.
"""
import argparse
import json
from pathlib import Path
import re
import sys

HEADERS = {
    "== running kernel (do not confuse with port kernel) ==": "kernel",
    "== available proc IKCONFIG (existence only) ==": "ikconfig",
    "== UDC(s) ==": "udcs",
    "== specific gadget ownership (UDC names only; no serial strings) ==": "gadgets",
    "== USB FunctionFS endpoint directory names (NOT contents) ==": "endpoints",
    "== current daemon presence (process names only, no args) ==": "daemons",
}
VERSION = re.compile(r"^4\.9\.191$")
UDC = re.compile(r"^[A-Za-z0-9_.-]{3,80}$")
NAME = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
LINK = re.compile(r"^function link: ([A-Za-z0-9_.-]{1,80}) -> (.+)$")


def parse_report(text):
    if not isinstance(text, str) or len(text) > 1024 * 1024:
        raise ValueError("invalid or oversized probe")
    parts = {}
    area = None
    for original in text.splitlines():
        stripped = original.strip()
        if stripped in HEADERS:
            area = HEADERS[stripped]
            if area in parts:
                raise ValueError("duplicate probe section")
            parts[area] = []
        elif stripped.startswith("==") and stripped.endswith("=="):
            area = None  # unknown section: fail closed, no cross-contamination
        elif area is not None:
            parts[area].append(stripped)
    if any(k not in parts for k in ("kernel", "udcs", "gadgets", "endpoints", "daemons")):
        raise ValueError("required probe section missing")
    kernel_values = [x for x in parts["kernel"] if x]
    exact_kernel = len(kernel_values) == 1 and bool(VERSION.fullmatch(kernel_values[0]))
    udcs = [x for x in parts["udcs"] if UDC.fullmatch(x) and x != "sysfs UDC class absent"]
    if len(udcs) != len([x for x in parts["udcs"] if x]):
        udcs = []
    bindings = {}
    ready = "unknown"
    current = None
    awaiting_binding = False
    awaiting_ffs = False
    inventory = {}
    current_config = None
    section = None
    for line in parts["gadgets"]:
        if line in ("gadget: sunxi", "gadget: g1"):
            current = line.split(": ")[1]
            if current in bindings:
                raise ValueError("duplicate gadget heading")
            bindings[current] = None
            awaiting_binding = False
            inventory[current] = {"functions": [], "configs": {}}
            current_config = None
            section = None
        elif line in ("gadget absent: sunxi", "gadget absent: g1"):
            gadget = line.split(": ")[1]
            if gadget in bindings:
                raise ValueError("conflicting gadget heading")
            bindings[gadget] = None
            current = None
            awaiting_binding = False
            current_config = None
            section = None
        elif line == "function instance names:":
            section = "functions"
        elif line == "configuration names and function link targets:":
            section = "configs"
        elif line.startswith("config: "):
            name = line[8:]
            current_config = name if section == "configs" and NAME.fullmatch(name) else None
            if current_config and current and current_config not in inventory[current]["configs"]:
                inventory[current]["configs"][current_config] = []
        elif line.startswith("function link: "):
            m = LINK.fullmatch(line)
            if m and current and current_config and m.group(2) != "[unrecognised target]":
                target = m.group(2)
                # The actual symlink must stay inside the same gadget functions dir.
                if re.fullmatch(r"(?:\.\./){1,3}functions/[A-Za-z0-9_.-]{1,80}", target):
                    inventory[current]["configs"][current_config].append(m.group(1))
        elif section == "functions" and current and NAME.fullmatch(line):
            inventory[current]["functions"].append(line)
        elif line == "bound UDC:":
            if current:
                awaiting_binding = True
        elif line.startswith("bound UDC:"):
            if current:
                value = line[len("bound UDC:"):].strip()
                bindings[current] = value if value == "" or UDC.fullmatch(value) else None
            awaiting_binding = False
        elif awaiting_binding:
            bindings[current] = line if line == "" or UDC.fullmatch(line) else None
            awaiting_binding = False
        elif line == "FunctionFS adb readiness value (not USB handshake proof):":
            awaiting_ffs = True
        elif awaiting_ffs:
            ready = line if line in ("0", "1") else "unknown"
            awaiting_ffs = False
    count = None
    ep0_fd_count = None
    for line in parts["daemons"]:
        match = re.fullmatch(r"adbd process count: ([0-9]{1,3})", line)
        if match:
            count = int(match.group(1))
        match = re.fullmatch(r"adbd open FunctionFS ep0 fd count: ([0-9]{1,3}|unknown)", line)
        if match:
            ep0_fd_count = (int(match.group(1)) if match.group(1) != "unknown" else None)
    found_ep0 = "ep0" in parts["endpoints"]
    # `*_verified` flags not derivable offline are deliberately not emitted.
    return {"scope": "offline_historical_target_probe",
            "stock_kernel_release_seen": exact_kernel,
            "udc_names": udcs,
            "sunxi_bound_udc": bindings.get("sunxi"),
            "g1_bound_udc": bindings.get("g1"),
            "stock_gadget_ownership_verified": (exact_kernel and udcs == ["4100000.udc-controller"]
                                                and bindings.get("sunxi") == udcs[0]
                                                and bindings.get("g1") == ""),
            "functionfs_ep0_name_present": found_ep0,
            "gadget_function_inventory": inventory,
            "sunxi_ffs_adb_instance_seen": "ffs.adb" in inventory.get("sunxi", {}).get("functions", []),
            "ffs_adb_ready_attribute": ready,
            "adbd_process_count": count,
            "adbd_functionfs_ep0_fd_count": ep0_fd_count,
            "network_reachability_proven": False,
            "usb_change_approved": False,
            "note": "This is static log parsing; never evidence of a recovery watchdog or live TCP ADB"}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("path", type=Path, help="private saved text output from separately authorised read-only capture")
    args = p.parse_args(argv)
    try:
        result = parse_report(args.path.read_text(encoding="utf-8", errors="replace"))
        print(json.dumps(result, indent=2, sort_keys=True))
    except (OSError, ValueError):
        print("Offline USB read-only snapshot invalid; no private content printed", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
