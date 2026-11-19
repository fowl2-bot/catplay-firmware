#!/usr/bin/env python3
"""Extract exact, SHA-256-verified private stock adbd for offline reverse engineering.

This tool never contacts the dongle, Wi-Fi, USB or ADB; never executes adbd.
Only known stock rootfs components are extracted to a private new directory.
Do not put that directory in a Git checkout or commit private firmware bytes.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys

ROOTFS_SHA256 = "fd551910bee12595ac5fd9d85f7cc38c200fdafb4b970e807af1fb592a4733bd"
ROOTFS_BYTES = 12976128
STOCK_FILES = ("bin/adbd", "etc/init.d/adbd")
# Only exact, non-secret static markers. Presence does not establish execution.
MARKERS = {
    "usb_g1_udc": b"/sys/kernel/config/usb_gadget/g1/UDC",
    "usb_ffs_ep0": b"/dev/usb-ffs/adb/ep0",
    "usb_udc_class": b"/sys/class/udc",
    "adb_tcp_port_property": b"service.adb.tcp.port",
    "adb_port_env": b"ADB_TRANSPORT_PORT",
}


def digest_file(path):
    sha = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            sha.update(chunk)
    return sha.hexdigest()


def check_source(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError("rootfs must be a regular file")
    if path.stat().st_size != ROOTFS_BYTES or digest_file(path) != ROOTFS_SHA256:
        raise ValueError("private rootfs differs from recorded exact-stock SHA-256 and size")


def check_arm_elf(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError("adbd is not a regular file")
    with path.open("rb") as f:
        h = f.read(52)
    if len(h) < 52 or h[:4] != b"\x7fELF" or h[4:6] != b"\x01\x01":
        raise ValueError("expected ELF32 little-endian stock adbd")
    e_machine = struct.unpack_from("<H", h, 18)[0]
    if e_machine != 40:
        raise ValueError("expected EM_ARM target architecture")
    return {"elf_class": "ELF32", "byte_order": "little", "machine": "EM_ARM"}


def allowlisted_evidence(adbd, init_script):
    # SHA-verified rootfs limits scope; NEVER print raw strings, PID, device ids,
    # command arguments or private paths. Marker presence is not call behaviour.
    blob = adbd.read_bytes()
    text = init_script.read_bytes()
    result = check_arm_elf(adbd)
    result.update({
        "scope": "offline_static_source_markers_only",
        "rootfs_provenance": "exact SHA-256 verified stock 202507291728CA rootfs",
        "adbd_bytes": len(blob),
        "adbd_sha256": hashlib.sha256(blob).hexdigest(),
        "init_script_sha256": hashlib.sha256(text).hexdigest(),
        "init_script_bytes": len(text),
        "adbd_allowlisted_marker_presence": {k: v in blob for k, v in MARKERS.items()},
        "runtime_binding_proven": False,
        "concurrent_usb_tcp_proven": False,
        "configfs_change_approved": False,
        "next": "Inspect exact adbd code xrefs and stock init control flow in offline Ghidra; never infer writes from strings alone",
    })
    return result


def extract(rootfs, output_dir):
    check_source(rootfs)
    if output_dir.exists():
        raise ValueError("private output directory must not already exist")
    if not output_dir.parent.exists() or not output_dir.parent.is_dir():
        raise ValueError("parent of private output directory must exist")
    if any((ancestor / ".git").exists() for ancestor in
           (output_dir.parent, *output_dir.parent.parents)):
        raise ValueError("refusing to extract private firmware within a Git checkout")
    if not shutil.which("unsquashfs"):
        raise ValueError("unsquashfs unavailable; install squashfs-tools locally")
    output_dir.mkdir(mode=0o700)
    try:
        result = subprocess.run(
            ["unsquashfs", "-no-progress", "-d", str(output_dir), str(rootfs), *STOCK_FILES],
            check=False, capture_output=True, text=True, timeout=120,
        )
        if result.returncode != 0:
            raise ValueError("verified rootfs selective extraction failed")
        for name in STOCK_FILES:
            p = output_dir / name
            if not p.is_file() or p.is_symlink():
                raise ValueError("missing or non-regular extracted stock component")
            p.chmod(stat.S_IRUSR | stat.S_IWUSR)
        return allowlisted_evidence(output_dir / STOCK_FILES[0], output_dir / STOCK_FILES[1])
    except Exception:
        # Do not leave a half-extracted rootfs that might be mistaken for valid.
        shutil.rmtree(output_dir)
        raise


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--rootfs", type=Path, required=True, help="existing private stock SquashFS")
    ap.add_argument("--out-dir", type=Path, required=True, help="new private directory outside a checkout")
    args = ap.parse_args(argv)
    old_umask = os.umask(0o077)
    try:
        print(json.dumps(extract(args.rootfs, args.out_dir), indent=2, sort_keys=True))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError):
        print("Offline exact-stock extraction unavailable or invalid; no private data printed", file=sys.stderr)
        return 2
    finally:
        os.umask(old_umask)


if __name__ == "__main__":
    sys.exit(main())
