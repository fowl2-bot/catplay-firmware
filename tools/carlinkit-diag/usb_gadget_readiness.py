#!/usr/bin/env python3
"""Offline review of stock USB-ADB prerequisites; never changes device state.

Under the 2026-11-19 coordinator decision, a *manual power cycle* is an
acceptable fallback for the future strictly volatile USB experiment. A
recovery-grade watchdog and independent NAND recovery are not preconditions.
The two phases enforce separate read-only and state-change approvals; neither
phase performs any action or approves physical access in this program.
"""
import argparse
import json
from pathlib import Path
import sys

STOCK_UDC = "4100000.udc-controller"

READ_ONLY_CHECKS = (
    ("live_readonly_approval", "explicit user approval for live read-only session not recorded"),
    ("dongle_physically_attached", "stock dongle is not attached and identified"),
    ("wifi_route_independent", "dongle Wi-Fi route is not independent of host Internet"),
    ("wifi_adb_connected", "existing or separately approved temporary TCP ADB not connected"),
)
SWITCH_CHECKS = (
    ("separate_device_change_approval", "separate user approval for volatile USB state change absent"),
    ("stock_images_verified", "exact stock 4.9.191 identity not established"),
    ("stock_gadget_ownership_verified", "current sunxi UDC owner unverified"),
    ("stock_descriptor_baseline_verified", "saved complete stock USB descriptor baseline absent"),
    ("host_descriptor_restore_verification_ready", "host descriptor restore comparison not ready"),
    ("single_existing_adbd_verified", "single existing stock adbd and PID not verified"),
    ("tcp_adb_independent_of_usb", "TCP ADB must work while USB iPhone gadget is active"),
    ("ffs_adb_initialized_by_existing_adbd", "existing daemon has not initialised FunctionFS adb"),
    ("usb_g1_config_complete", "USB ADB configfs g1 has not been verified complete"),
    ("power_cycle_available", "user cannot manually power-cycle and re-establish stock boot"),
    ("short_bounded_trial", "short trial/restore sequence not approved"),
)
# Backwards-compatible list for existing synthetic tests; not an execution gate.
CHECKS = READ_ONLY_CHECKS + SWITCH_CHECKS


def assess(snapshot, phase="usb-switch"):
    if not isinstance(snapshot, dict):
        raise ValueError("snapshot must be a JSON object")
    if phase not in ("read-only", "usb-switch"):
        raise ValueError("unknown phase")
    checks = READ_ONLY_CHECKS if phase == "read-only" else CHECKS
    blockers = [reason for key, reason in checks if snapshot.get(key) is not True]
    if phase == "usb-switch":
        # The UDC names must come from the *current* read-only observation.
        if snapshot.get("udc_names") != [STOCK_UDC]:
            blockers.append("expected sole stock UDC not observed in current session")
        if snapshot.get("sunxi_bound_udc") != STOCK_UDC:
            blockers.append("expected stock iPhone UDC binding not observed")
        if snapshot.get("g1_bound_udc") != "":
            blockers.append("existing g1 USB ADB gadget not proven unbound")
    return {
        "mode": "offline_review_only", "phase": phase, "blocked": bool(blockers),
        "blockers": blockers, "effect": "none", "device_commands": False,
        "rollback_posture": "short bounded trial; manual power-cycle fallback acceptable",
        "note": "Review only. No approved device commands or watchdog reliability are implied",
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--snapshot", type=Path, help="private hand-reviewed observations JSON")
    p.add_argument("--phase", choices=("read-only", "usb-switch"), default="usb-switch")
    args = p.parse_args(argv)
    try:
        snapshot = json.loads(args.snapshot.read_text(encoding="utf-8")) if args.snapshot else {}
        result = assess(snapshot, phase=args.phase)
    except (OSError, ValueError):
        print("Offline evidence invalid; no private content printed", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
