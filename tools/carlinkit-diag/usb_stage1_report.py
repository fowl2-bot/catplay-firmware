#!/usr/bin/env python3
"""Offline, allowlisted interpretation of a private Windows stock USB Stage 1 JSON.

No USB access, ADB, shell commands or outbound networking. Do not print target
PID, network address, serial, credentials, raw shell output or unknown fields.
Command exit codes are *not* proof on this vendor's ADB PTY implementation.
"""
import argparse
import json
from pathlib import Path
import re
import sys

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
UDC = re.compile(r"^[A-Za-z0-9_.-]{3,80}$")
TARGET_UDC = "4100000.udc-controller"
KEYS = ("kernel", "udc", "mounts", "gadget_names", "sunxi_udc",
        "g1_udc", "ffs_ready", "ffs_endpoint_names", "g1_adb_link",
        "adbd_pid", "adbd_ffs_fd")


def snapshot(report):
    if not isinstance(report, dict) or not isinstance(report.get("adb"), dict):
        raise ValueError("invalid Stage 1 report")
    readings = report["adb"]
    if any(not isinstance(readings.get(k), dict) for k in KEYS):
        raise ValueError("missing required Stage 1 readings")

    def output(key):
        raw = readings[key].get("stdout", "")
        if not isinstance(raw, str) or len(raw) > 500000:
            raise ValueError("invalid shell output")
        return ANSI.sub("", raw).strip()

    def state(key):
        # This is the host ADB subprocess status, not the command's exit code.
        return readings[key].get("status") == 0

    def missing(key):
        # The vendor daemon can return a zero shell code despite failed cat/ls.
        text = output(key).lower()
        return ("no such file or directory" in text and
                ("can't open" in text or "cannot access" in text or
                 "no such file or directory" in text))

    kernel = output("kernel") == "4.9.191" if state("kernel") else False
    udc_lines = output("udc").splitlines() if state("udc") else []
    udcs = udc_lines if udc_lines and all(UDC.fullmatch(x) for x in udc_lines) else []
    gadget_lines = output("gadget_names").splitlines() if state("gadget_names") else []
    gadget_names_valid = bool(gadget_lines) and all(UDC.fullmatch(x) for x in gadget_lines)
    gadgets = sorted(set(gadget_lines)) if gadget_names_valid else []
    sunxi_bound = (output("sunxi_udc") == TARGET_UDC and state("sunxi_udc")
                   and not missing("sunxi_udc"))
    g1_state = "unknown"
    if missing("g1_udc") and state("g1_udc"):
        g1_state = "missing_path"
    elif state("g1_udc") and output("g1_udc") == "":
        g1_state = "unbound"
    elif state("g1_udc") and UDC.fullmatch(output("g1_udc")):
        g1_state = "bound"
    ready = "unknown"
    if state("ffs_ready"):
        ready = ("missing_path" if missing("ffs_ready") else
                 output("ffs_ready") if output("ffs_ready") in ("0", "1") else "unknown")
    endpoint_state = "unknown"
    if state("ffs_endpoint_names"):
        endpoint_state = ("missing_path" if missing("ffs_endpoint_names") else
                          "ep0_listed" if "ep0" in output("ffs_endpoint_names").splitlines()
                          else "directory_without_ep0")
    link_state = "unknown"
    if state("g1_adb_link"):
        link_state = ("missing_path" if missing("g1_adb_link") else
                      "listed" if "ffs.adb" in output("g1_adb_link") else "unknown")
    # The stock ADB PTY doubles CR/LF for some commands, producing blank
    # lines between every valid /proc/mounts entry. Ignore *blank* lines, not
    # malformed nonblank entries; those must fail closed as unknown.
    mounts = [line.strip() for line in output("mounts").splitlines() if line.strip()] if state("mounts") else []
    # /proc/mounts is a point-in-time complete list only if readable.
    mounts_readable = bool(mounts) and all(len(line.split()) >= 6 for line in mounts)
    functionfs = ("unknown" if not mounts_readable else
                  "mounted" if any(line.split()[2] == "functionfs" for line in mounts) else
                  "not_mounted_at_capture")
    configfs = ("unknown" if not mounts_readable else
                "mounted" if any(line.split()[2] == "configfs" for line in mounts) else
                "not_mounted_at_capture")
    pids = output("adbd_pid").split() if state("adbd_pid") else []
    adbd_count = len(pids) if pids and all(x.isdecimal() for x in pids) else None
    fd_state = ("not_observed_not_proof_of_absence"
                if state("adbd_ffs_fd") and not output("adbd_ffs_fd") else "unknown")
    if state("adbd_ffs_fd") and "/dev/usb-ffs/adb/ep0" in output("adbd_ffs_fd"):
        fd_state = "ep0_path_listed"
    protocol = readings.get("protocol", {})
    response = (isinstance(protocol, dict) and protocol.get("status") == "adb-response"
                and protocol.get("command") in ("AUTH", "CNXN"))
    transport = (isinstance(readings.get("state"), dict) and
                 readings["state"].get("status") == 0 and
                 readings["state"].get("stdout", "").strip() == "device")
    cleanup = report.get("cleanup", {})
    cleanup = cleanup if isinstance(cleanup, dict) else {}
    stop = cleanup.get("adbStop", {})
    disconnect = cleanup.get("disconnect", {})
    post_tcp = cleanup.get("after")
    # A timeout is not evidence of a positively closed TCP port or killed PID.
    if post_tcp not in ("open", "closed", "timeout", "error"):
        post_tcp = "unknown"
    simple_switch_ready = (kernel and udcs == [TARGET_UDC] and
                           gadget_names_valid and "sunxi" in gadgets and
                           "g1" in gadgets and sunxi_bound and g1_state == "unbound" and
                           ready == "1" and endpoint_state == "ep0_listed" and
                           link_state == "listed" and fd_state == "ep0_path_listed" and
                           transport and response)
    return {
        "scope": "offline_interpretation_of_saved_stage1_only",
        "kernel_4_9_191": kernel,
        "sole_expected_udc_observed": udcs == [TARGET_UDC],
        "stock_sunxi_bound_to_expected_udc": sunxi_bound,
        "known_gadget_names": [x for x in gadgets if x in ("sunxi", "g1")],
        "g1_gadget_absent_from_list": gadget_names_valid and "g1" not in gadgets,
        "g1_udc_attribute": g1_state,
        "ffs_ready": ready,
        "ffs_endpoint_directory": endpoint_state,
        "g1_configuration_ffs_link": link_state,
        "functionfs_mount": functionfs,
        "configfs_mount": configfs,
        "adbd_process_count_in_pidof_snapshot": adbd_count,
        "adbd_ffs_ep0_fd": fd_state,
        "adb_protocol_peer_responded": response,
        "adb_transport_reported_device": transport,
        "temporary_adb_stop_command_succeeded": isinstance(stop, dict) and stop.get("status") == 0,
        "host_adb_disconnect_command_succeeded": isinstance(disconnect, dict) and disconnect.get("status") == 0,
        "tcp_5555_after_cleanup": post_tcp,
        "daemon_definitely_terminated": False,
        "functionfs_kernel_support_disproven": False,
        "immediate_simple_usb_switch_preflight_ready": bool(simple_switch_ready),
        "usb_gadget_change_approved": False,
        "note": "No USB handshake observed; status 0 from vendor ADB shell may conceal command errors"
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("path", type=Path, help="private Stage 1 JSON (never printed)")
    args = p.parse_args(argv)
    try:
        b = args.path.read_bytes()
        if len(b) > 1024 * 1024:
            raise ValueError("oversized report")
        data = json.loads(b.decode("utf-8-sig"))
        print(json.dumps(snapshot(data), indent=2, sort_keys=True))
        return 0
    except (OSError, ValueError, UnicodeDecodeError, KeyError, TypeError):
        print("Saved Stage 1 report unreadable or invalid; no raw content shown", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
