#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FORESEE F35SQA001G UBIFS rootfs + persist UBI image builder (offline).

Builds a Stage-N1 UBI container image for the FORESEE F35SQA001G SPI-NAND
(page 2048 + 64 OOB, 64 pages/block -> 128 KiB PEB) on the V851SE ``ubi``
MTD partition (0x02500000..0x08000000, 91 MiB = 728 PEBs).

The image contains:

* volume 0 ``rootfs``  (UBIFS, dynamic or static) with the runtime
  ``/opt/catplay`` payload plus generated Stage-N1 hooks
  (``start-bt.sh`` / ``start-wifi.sh`` preserving the proven 6-module
  AIC8800 load order, runtime AP credentials from
  ``/mnt/persist/catplay/hostapd.conf`` - never hardcoded);
* volume 1 ``persist`` (UBIFS, dynamic) pre-populated with the
  OverlayFS ``upper/`` and ``work/`` directories and an example
  ``catplay/hostapd.conf.example`` (placeholders only, never read at
  runtime).

Three build paths, selected automatically:

1. host ``mkfs.ubifs`` + ``ubinize`` present  -> run them;
2. pre-built UBIFS payloads supplied via ``--rootfs-image`` /
   ``--persist-image`` -> wrap them with the pure-Python UBI container
   packer (byte-compatible with mtd-utils libubigen/ubinize layout);
3. ``--synthetic`` -> deterministic dummy payloads for offline tests.

When the host tools are missing for a real build the builder emits the
ubinize-ready staging trees and ``ubinize.cfg`` and FAILS with a clear
explanation instead of silently producing a non-bootable image.

Safety: this tool is purely offline. It performs no USB, jLap, xfel or
other hardware access and writes only inside its output directory.

UBI on-media CRC convention (verified against Linux ``crc32_le``, i.e.
``crc32(UBI_CRC32_INIT=0xFFFFFFFF, data, len)`` with no pre/post
inversion, mtd-utils ``mtd_crc32`` and the Stage-N1 PID 1 check in
``nand_init.c``)::

    stored_crc = zlib.crc32(data) ^ 0xFFFFFFFF
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import zlib

# --------------------------------------------------------------------------
# FORESEE F35SQA001G geometry / partition budget
# --------------------------------------------------------------------------
CHIP_NAME = "FORESEE F35SQA001G"
PAGE_SIZE = 2048
OOB_SIZE = 64
PAGES_PER_BLOCK = 64
PEB_SIZE = PAGE_SIZE * PAGES_PER_BLOCK          # 131072 (128 KiB)
MIN_IO_SIZE = PAGE_SIZE                          # 2048
SUB_PAGE_SIZE = PAGE_SIZE                        # 2048

UBI_OFFSET = 0x02500000
UBI_END = 0x08000000
UBI_BYTES = UBI_END - UBI_OFFSET                 # 0x05B00000 (91 MiB)
TOTAL_PEBS = UBI_BYTES // PEB_SIZE               # 728
assert UBI_BYTES == TOTAL_PEBS * PEB_SIZE

# libubigen.c defaults for min_io == sub_page == 2048:
#   vid_hdr_offs = round_up(UBI_EC_HDR_SIZE, sub_page)          -> 2048
#   data_offs    = round_up(vid_hdr_offs + UBI_VID_HDR_SIZE, min_io) -> 4096
#   leb_size     = peb_size - data_offs                         -> 126976
VID_HDR_OFFSET = 2048
DATA_OFFSET = 4096
LEB_SIZE = PEB_SIZE - DATA_OFFSET                # 126976
assert VID_HDR_OFFSET + 64 <= DATA_OFFSET

DEFAULT_BEB_PER1024 = 20                         # kernel CONFIG_MTD_UBI_BEB_LIMIT


def ceil_div(a: int, b: int) -> int:
    return -(-a // b)


def bad_block_reserve(pebs: int = TOTAL_PEBS, per1024: int = DEFAULT_BEB_PER1024) -> int:
    """Conservative (rounded up) UBI bad-block PEB reserve."""
    return ceil_div(pebs * per1024, 1024)


RESERVE_PEBS = bad_block_reserve()               # 15
LAYOUT_PEBS = 2                                  # volume table copies at PEB 0/1
MAX_USABLE_PEBS = TOTAL_PEBS - RESERVE_PEBS      # 713 for layout + volumes

# --------------------------------------------------------------------------
# UBI on-media constants (Linux drivers/mtd/ubi/ubi-media.h)
# --------------------------------------------------------------------------
UBI_VERSION = 1
UBI_EC_HDR_MAGIC = 0x55424923                    # "UBI#"
UBI_VID_HDR_MAGIC = 0x55424921                  # "UBI!"
UBI_CRC32_INIT = 0xFFFFFFFF
UBI_MAX_ERASECOUNTER = 0x7FFFFFFF

UBI_VID_DYNAMIC = 1                             # VID header volume type
UBI_VID_STATIC = 2

UBI_LAYOUT_VOLUME_ID = 0x7FFFFFFF - 4096         # 0x7FFFEFFF
UBI_LAYOUT_VOLUME_NAME = "layout volume"
UBI_LAYOUT_VOLUME_COMPAT = 5                    # UBI_COMPAT_REJECT

UBI_MAX_VOLUMES = 128
UBI_VOL_NAME_MAX = 127
VTBL_RECORD_SIZE = 172                           # sizeof(struct ubi_vtbl_record)
VTBL_RECORD_CRC_LEN = VTBL_RECORD_SIZE - 4      # 168
EC_HDR_SIZE = 64
VID_HDR_SIZE = 64

VTBL_MAX_RECORDS = min(UBI_MAX_VOLUMES, LEB_SIZE // VTBL_RECORD_SIZE)  # 128
VTBL_BYTES = VTBL_MAX_RECORDS * VTBL_RECORD_SIZE                        # 22016

# --------------------------------------------------------------------------
# Stage-N1 runtime constants (nand_init.c / l3b-start.sh contract)
# --------------------------------------------------------------------------
KERNEL_RELEASE = "7.2.13-c2a"
MODULE_ORDER = (
    "aic8800_bsp",
    "aic8800_fdrv",
    "crc_ccitt",
    "btrtl",
    "hci_uart",
    "aic8800_btlpm",
)
BT_MODULES = MODULE_ORDER[:2]                   # start-bt.sh: modules 1-2
WIFI_MODULES = MODULE_ORDER[2:]                  # start-wifi.sh: modules 3-6
PERSIST_CONF_REL = "catplay/hostapd.conf"       # runtime AP config (persist vol)

DEFAULT_PERSIST_SIZE = 64 * LEB_SIZE            # 7.75 MiB in 64 LEBs


class BuildError(Exception):
    """Fatal, user-facing build error."""


def ubi_crc32(data: bytes) -> int:
    """UBI stored CRC: reflected CRC-32, init 0xFFFFFFFF, no final inversion.

    Equal to kernel crc32(UBI_CRC32_INIT, ...), mtd-utils mtd_crc32() and the
    bitwise loop in nand_init.c valid_ubi_header().
    """
    return (zlib.crc32(data) & 0xFFFFFFFF) ^ UBI_CRC32_INIT


# --------------------------------------------------------------------------
# On-media header packers (libubigen-compatible)
# --------------------------------------------------------------------------
def pack_ec_hdr(ec: int, vid_hdr_offset: int, data_offset: int,
                image_seq: int, version: int = UBI_VERSION) -> bytes:
    if not 0 <= ec <= UBI_MAX_ERASECOUNTER:
        raise BuildError(f"erase counter out of range: {ec}")
    hdr = struct.pack(">I", UBI_EC_HDR_MAGIC)
    hdr += bytes([version]) + b"\x00" * 3
    hdr += struct.pack(">Q", ec)
    hdr += struct.pack(">III", vid_hdr_offset, data_offset, image_seq)
    hdr += b"\x00" * 32
    assert len(hdr) == 60
    return hdr + struct.pack(">I", ubi_crc32(hdr))


def pack_vid_hdr(vol_type: int, vol_id: int, lnum: int, compat: int = 0,
                 copy_flag: int = 0, data_size: int = 0, used_ebs: int = 0,
                 data_pad: int = 0, data_crc: int = 0, sqnum: int = 0,
                 version: int = UBI_VERSION) -> bytes:
    hdr = struct.pack(">I", UBI_VID_HDR_MAGIC)
    hdr += bytes([version, vol_type, copy_flag, compat])
    hdr += struct.pack(">II", vol_id, lnum)
    hdr += b"\x00" * 4                            # padding1
    hdr += struct.pack(">IIII", data_size, used_ebs, data_pad, data_crc)
    hdr += b"\x00" * 4                            # padding2
    hdr += struct.pack(">Q", sqnum)
    hdr += b"\x00" * 12                           # padding3
    assert len(hdr) == 60
    return hdr + struct.pack(">I", ubi_crc32(hdr))


def pack_vtbl_record(reserved_pebs: int, alignment: int, data_pad: int,
                     vol_type: int, name: str, flags: int = 0,
                     upd_marker: int = 0) -> bytes:
    name_bytes = name.encode("utf-8")
    if len(name_bytes) > UBI_VOL_NAME_MAX:
        raise BuildError(f"volume name too long: {name!r}")
    rec = struct.pack(">III", reserved_pebs, alignment, data_pad)
    rec += bytes([vol_type, upd_marker])
    rec += struct.pack(">H", len(name_bytes))
    rec += name_bytes + b"\x00" * (128 - len(name_bytes))
    rec += bytes([flags])
    rec += b"\x00" * 23
    assert len(rec) == VTBL_RECORD_CRC_LEN
    return rec + struct.pack(">I", ubi_crc32(rec))


def pack_empty_vtbl_record() -> bytes:
    rec = b"\x00" * VTBL_RECORD_CRC_LEN
    return rec + struct.pack(">I", ubi_crc32(rec))


def build_volume_table(volume_records: dict) -> bytes:
    """128 volume-table records; indices without a record stay canonical-empty."""
    out = bytearray()
    for idx in range(VTBL_MAX_RECORDS):
        if idx in volume_records:
            out += volume_records[idx]
        else:
            out += pack_empty_vtbl_record()
    assert len(out) == VTBL_BYTES
    return bytes(out)


# --------------------------------------------------------------------------
# Pure-Python UBI container packer (ubinize/libubigen-compatible layout)
# --------------------------------------------------------------------------
def pack_data_peb(payload_chunk: bytes, vol_type: int, vol_id: int, lnum: int,
                  used_ebs: int, data_pad: int, ec: int, image_seq: int) -> bytes:
    """One data PEB: 0xFF header area, EC hdr @0, VID hdr @2048, data @4096."""
    if len(payload_chunk) > LEB_SIZE - data_pad:
        raise BuildError(f"LEB {lnum} payload too large: {len(payload_chunk)}")
    if vol_type == UBI_VID_STATIC:
        data_size = len(payload_chunk)
        data_crc = ubi_crc32(payload_chunk)
    else:
        data_size = 0
        data_crc = 0
    vid = pack_vid_hdr(vol_type, vol_id, lnum, data_size=data_size,
                       used_ebs=used_ebs, data_pad=data_pad, data_crc=data_crc)
    peb = bytearray(b"\xff" * DATA_OFFSET)
    peb[0:EC_HDR_SIZE] = pack_ec_hdr(ec, VID_HDR_OFFSET, DATA_OFFSET, image_seq)
    peb[VID_HDR_OFFSET:VID_HDR_OFFSET + VID_HDR_SIZE] = vid
    peb += payload_chunk
    peb += b"\xff" * (PEB_SIZE - DATA_OFFSET - len(payload_chunk))
    assert len(peb) == PEB_SIZE
    return bytes(peb)


def pack_layout_peb(vtbl: bytes, lnum: int, ec: int, image_seq: int) -> bytes:
    """Layout volume PEB (volume table copy; lnum 0 -> PEB 0, lnum 1 -> PEB 1)."""
    vid = pack_vid_hdr(UBI_VID_DYNAMIC, UBI_LAYOUT_VOLUME_ID, lnum,
                       compat=UBI_LAYOUT_VOLUME_COMPAT)
    peb = bytearray(b"\xff" * DATA_OFFSET)
    peb[0:EC_HDR_SIZE] = pack_ec_hdr(ec, VID_HDR_OFFSET, DATA_OFFSET, image_seq)
    peb[VID_HDR_OFFSET:VID_HDR_OFFSET + VID_HDR_SIZE] = vid
    peb += vtbl
    peb += b"\xff" * (PEB_SIZE - DATA_OFFSET - len(vtbl))
    assert len(peb) == PEB_SIZE
    return bytes(peb)


def pack_ubi_image(rootfs_payload: bytes, persist_payload: bytes,
                   rootfs_reserved_pebs: int, persist_reserved_pebs: int,
                   rootfs_type: int = UBI_VID_DYNAMIC,
                   persist_type: int = UBI_VID_DYNAMIC,
                   ec: int = 0, image_seq: int = 0x43415450) -> bytes:
    """Pack a full ubinize-style UBI image: layout PEBs 0/1, then data from PEB 2.

    Mirrors ubinize.c: data volume PEBs are written sequentially starting at
    PEB 2, in volume-id order, and the volume table is written to PEBs 0/1.
    """
    vtbl_records = {
        0: pack_vtbl_record(rootfs_reserved_pebs, 1, 0, rootfs_type, "rootfs"),
        1: pack_vtbl_record(persist_reserved_pebs, 1, 0, persist_type, "persist"),
    }
    vtbl = build_volume_table(vtbl_records)

    chunks = [pack_layout_peb(vtbl, 0, ec, image_seq),
              pack_layout_peb(vtbl, 1, ec, image_seq)]

    usable = LEB_SIZE  # alignment 1 -> data_pad 0
    for vol_id, payload, reserved, vol_type in (
            (0, rootfs_payload, rootfs_reserved_pebs, rootfs_type),
            (1, persist_payload, persist_reserved_pebs, persist_type)):
        lebs = ceil_div(len(payload), usable) if payload else 0
        if lebs > reserved:
            raise BuildError(
                f"volume {vol_id} payload needs {lebs} LEBs but only "
                f"{reserved} are reserved")
        if lebs == 0:
            raise BuildError(f"volume {vol_id} payload is empty")
        for lnum in range(lebs):
            chunk = payload[lnum * usable:(lnum + 1) * usable]
            chunks.append(pack_data_peb(chunk, vol_type, vol_id, lnum,
                                        used_ebs=lebs, data_pad=0,
                                        ec=ec, image_seq=image_seq))

    total = LAYOUT_PEBS + ceil_div(len(rootfs_payload), usable) \
        + ceil_div(len(persist_payload), usable)
    if total > MAX_USABLE_PEBS:
        raise BuildError(
            f"image needs {total} PEBs but only {MAX_USABLE_PEBS} are usable "
            f"({TOTAL_PEBS} total minus {RESERVE_PEBS} bad-block reserve)")
    return b"".join(chunks)


def synthetic_payload(pebs: int, seed: int) -> bytes:
    """Deterministic dummy payload for offline tests (never for hardware)."""
    out = bytearray()
    for lnum in range(pebs):
        out += struct.pack("<I", seed + lnum) + b"\xa5" * (LEB_SIZE - 8) \
            + struct.pack("<I", seed + lnum)
        # (keeps the 2048-byte page alignment of LEB_SIZE chunks)
    return bytes(out[:pebs * LEB_SIZE])


# --------------------------------------------------------------------------
# Stage-N1 runtime hooks
# --------------------------------------------------------------------------
HOOK_HEADER_NOTE = """\
#!/bin/busybox sh
# Stage-N1 hook generated by build_ubi_rootfs.py.
#
# Proven 6-module AIC8800 load order (WIFI-BT-FIX-EVIDENCE.md):
#   1 aic8800_bsp    2 aic8800_fdrv    3 crc_ccitt
#   4 btrtl          5 hci_uart        6 aic8800_btlpm
"""

START_BT_TEMPLATE = HOOK_HEADER_NOTE + """\
# Modules 1-2 load here: aic8800_bsp runs aicbt_init() during the
# aic8800_fdrv power-on handshake. Modules 3-6 continue in start-wifi.sh,
# so running start-bt.sh first keeps the global sequence intact.
#
# This hook returns after setup, performs no USB gadget changes and
# always exits 0 so the staged application still launches.

STAGE="${{CATPLAY_STAGE:-/opt/catplay}}"
ROOTFS="${{CATPLAY_ROOTFS:-}}"
KREL="{krel}"

module_dir=""
for d in "$STAGE/modules" "$ROOTFS/lib/modules/$KREL" "/lib/modules/$KREL"; do
    if [ -n "$d" ] && [ -d "$d" ]; then
        module_dir="$d"
        break
    fi
done
if [ -z "$module_dir" ]; then
    echo "start-bt: no AIC8800 module directory found"
    exit 0
fi

loaded() {{
    /bin/busybox grep -qw "$1" /proc/modules 2>/dev/null
}}

for m in {bt_list}; do
    if loaded "$m"; then
        echo "start-bt: $m already loaded"
    elif /bin/busybox insmod "$module_dir/$m.ko" 2>/dev/null; then
        echo "start-bt: loaded $m"
    else
        echo "start-bt: insmod $m failed"
    fi
done
exit 0
"""

START_WIFI_TEMPLATE = HOOK_HEADER_NOTE + """\
# Modules 3-6 load here; modules 1-2 (aic8800_bsp, aic8800_fdrv) load in
# start-bt.sh. Running start-bt.sh first keeps the proven sequence intact.
#
# AP credentials are read at RUNTIME from
#   ${{CATPLAY_PERSIST:-/mnt/persist}}/catplay/hostapd.conf
# Nothing is hardcoded into this hook or into the image: if the file is
# missing, or is still the shipped example, hostapd is NOT started.
#
# This hook returns after setup, performs no USB gadget changes and
# always exits 0 so the staged application still launches.

STAGE="${{CATPLAY_STAGE:-/opt/catplay}}"
ROOTFS="${{CATPLAY_ROOTFS:-}}"
PERSIST="${{CATPLAY_PERSIST:-/mnt/persist}}"
KREL="{krel}"
HOSTAPD_CONF="$PERSIST/{conf_rel}"

module_dir=""
for d in "$STAGE/modules" "$ROOTFS/lib/modules/$KREL" "/lib/modules/$KREL"; do
    if [ -n "$d" ] && [ -d "$d" ]; then
        module_dir="$d"
        break
    fi
done

if [ -n "$module_dir" ]; then
    loaded() {{
        /bin/busybox grep -qw "$1" /proc/modules 2>/dev/null
    }}
    for m in {wifi_list}; do
        if loaded "$m"; then
            echo "start-wifi: $m already loaded"
        elif /bin/busybox insmod "$module_dir/$m.ko" 2>/dev/null; then
            echo "start-wifi: loaded $m"
        else
            echo "start-wifi: insmod $m failed"
        fi
    done
else
    echo "start-wifi: no AIC8800 module directory found"
fi

# Wait for the AIC8800 network interface (bounded, fail-soft).
i=0
while [ "$i" -lt 20 ]; do
    if [ -d /sys/class/net/wlan0 ]; then
        break
    fi
    /bin/busybox sleep 1
    i=$((i + 1))
done
if [ ! -d /sys/class/net/wlan0 ]; then
    echo "start-wifi: wlan0 did not appear"
    exit 0
fi
/bin/busybox ip link set wlan0 up 2>/dev/null || true

# Runtime AP configuration must come from persistent storage.
if [ ! -r "$HOSTAPD_CONF" ]; then
    echo "start-wifi: $HOSTAPD_CONF not readable; AP not started"
    exit 0
fi
if /bin/busybox grep -q "CHANGE_ME_" "$HOSTAPD_CONF"; then
    echo "start-wifi: $HOSTAPD_CONF still contains placeholders; AP not started"
    exit 0
fi

hostapd_bin=""
for c in "$STAGE/bin/hostapd" "$ROOTFS/usr/sbin/hostapd" "/usr/sbin/hostapd"; do
    if [ -x "$c" ]; then
        hostapd_bin="$c"
        break
    fi
done
if [ -z "$hostapd_bin" ]; then
    echo "start-wifi: no hostapd binary found; AP not started"
    exit 0
fi

mkdir -p /run 2>/dev/null || true
if "$hostapd_bin" -B -P /run/hostapd.pid "$HOSTAPD_CONF" 2>/dev/null; then
    echo "start-wifi: hostapd started from $HOSTAPD_CONF"
else
    echo "start-wifi: hostapd failed to start"
fi
exit 0
"""

HOSTAPD_EXAMPLE = """\
# Example only. Copy to {conf_path} on the persist volume and fill in
# real credentials; start-wifi.sh refuses to launch hostapd while any
# CHANGE_ME_ marker remains. The builder never embeds credentials and
# this file is never read at runtime.

interface=wlan0
# Adjust the driver line to the hostapd build shipped in the stage.
driver=nl80211
ssid=CHANGE_ME_SSID
channel=CHANGE_ME_CHANNEL
wpa=2
wpa_passphrase=CHANGE_ME_PASSPHRASE
wpa_key_mgmt=WPA-PSK
rsn_pairwise=CCMP
"""


def render_start_bt() -> str:
    return START_BT_TEMPLATE.format(
        krel=KERNEL_RELEASE,
        bt_list=" ".join(BT_MODULES),
    )


def render_start_wifi() -> str:
    return START_WIFI_TEMPLATE.format(
        krel=KERNEL_RELEASE,
        wifi_list=" ".join(WIFI_MODULES),
        conf_rel=PERSIST_CONF_REL,
    )


def render_hostapd_example() -> str:
    return HOSTAPD_EXAMPLE.format(conf_path=f"/mnt/persist/{PERSIST_CONF_REL}")


# --------------------------------------------------------------------------
# Staging assembly
# --------------------------------------------------------------------------
def safe_extract_tar(tar_path: str, dest: str) -> None:
    """Extract a tar/tar.gz stage payload, rejecting path escapes."""
    with tarfile.open(tar_path, "r:*") as tf:
        for member in tf.getmembers():
            name = member.name
            if name.startswith("/") or ".." in name.split("/"):
                raise BuildError(f"unsafe path in stage tar: {name!r}")
            if member.issym() or member.islnk():
                target = member.linkname
                if target.startswith("/") or ".." in target.split("/"):
                    raise BuildError(f"unsafe link in stage tar: {name!r}")
        tf.extractall(dest)


def locate_stage_root(extract_dir: str) -> str:
    """Accept payloads with an optional single top-level directory."""
    if os.path.exists(os.path.join(extract_dir, "catplay_c2a")) or \
            os.path.exists(os.path.join(extract_dir, "bin", "catplay_c2a")):
        return extract_dir
    entries = [e for e in os.listdir(extract_dir)
               if not e.startswith(".") and
               os.path.isdir(os.path.join(extract_dir, e))]
    if len(entries) == 1:
        cand = os.path.join(extract_dir, entries[0])
        if os.path.exists(os.path.join(cand, "catplay_c2a")) or \
                os.path.exists(os.path.join(cand, "bin", "catplay_c2a")):
            return cand
    raise BuildError(
        "stage payload has no executable 'catplay_c2a' at its root or in bin/ "
        "(Stage-N1 runtime contract from l3b-start.sh)")


def copy_tree(src: str, dst: str) -> None:
    shutil.copytree(src, dst, dirs_exist_ok=True,
                    symlinks=True)


def check_stage_hooks(stage_root: str) -> None:
    present = [h for h in ("start-bt.sh", "start-wifi.sh")
               if os.path.exists(os.path.join(stage_root, h))]
    if present:
        raise BuildError(
            f"stage payload already ships {', '.join(present)}; refusing to "
            f"overwrite proven hooks (remove them or pass --force-hooks)")


def assemble_staging(stage_root: str, out_dir: str, force_hooks: bool) -> dict:
    """Build rootfs-staging/opt/catplay and persist-staging under out_dir."""
    if not force_hooks:
        check_stage_hooks(stage_root)

    rootfs_staging = os.path.join(out_dir, "rootfs-staging", "opt", "catplay")
    os.makedirs(rootfs_staging, exist_ok=True)
    copy_tree(stage_root, rootfs_staging)

    for name, content, mode in (
            ("start-bt.sh", render_start_bt(), 0o755),
            ("start-wifi.sh", render_start_wifi(), 0o755)):
        path = os.path.join(rootfs_staging, name)
        if os.path.lexists(path):
            if not force_hooks:
                raise BuildError(f"refusing to overwrite existing {path}")
            os.unlink(path)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.chmod(path, mode)

    persist_staging = os.path.join(out_dir, "persist-staging")
    for sub in ("upper", "work", "catplay"):
        os.makedirs(os.path.join(persist_staging, sub), exist_ok=True)
    example = os.path.join(persist_staging, "catplay", "hostapd.conf.example")
    with open(example, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_hostapd_example())

    missing = [m for m in MODULE_ORDER
               if not os.path.exists(
                   os.path.join(rootfs_staging, "modules", f"{m}.ko"))]
    return {"rootfs_staging": os.path.join(out_dir, "rootfs-staging"),
            "stage_dir": rootfs_staging,
            "persist_staging": persist_staging,
            "missing_modules": missing}


def estimate_stage_bytes(rootfs_staging: str) -> int:
    total = 0
    for dirpath, _, files in os.walk(os.path.join(rootfs_staging, "opt")):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                total += 0
    return total


# --------------------------------------------------------------------------
# ubinize.cfg emission
# --------------------------------------------------------------------------
def render_ubinize_cfg(rootfs_vol_size: int, persist_vol_size: int,
                       rootfs_type: str, note: str | None = None) -> str:
    rootfs_pebs = ceil_div(rootfs_vol_size, LEB_SIZE)
    persist_pebs = ceil_div(persist_vol_size, LEB_SIZE)
    budget = LAYOUT_PEBS + rootfs_pebs + persist_pebs
    note_block = ""
    if note:
        note_block = f"#\n# NOTE: {note}\n"
    return f"""\
# Generated by build_ubi_rootfs.py for {CHIP_NAME} - regenerate, do not edit.
#
# Geometry: peb_size={PEB_SIZE} min_io_size={MIN_IO_SIZE}
#           sub_page_size={SUB_PAGE_SIZE} vid_hdr_offset={VID_HDR_OFFSET}
#           leb_size={LEB_SIZE}
# Budget:   {TOTAL_PEBS} PEBs total, {RESERVE_PEBS} reserved for bad blocks
#           (kernel default {DEFAULT_BEB_PER1024}/1024), {LAYOUT_PEBS} for the
#           layout volume -> {MAX_USABLE_PEBS} usable; this image declares
#           {budget} PEBs.
{note_block}#
# Flash with the ubinize invocation:
#   ubinize -p {PEB_SIZE} -m {MIN_IO_SIZE} -s {SUB_PAGE_SIZE}
#           -O {VID_HDR_OFFSET} -o ubi.img ubinize.cfg

[rootfs-volume]
mode=ubi
image=rootfs.ubifs
vol_id=0
vol_type={rootfs_type}
vol_size={rootfs_vol_size}
vol_name=rootfs
vol_alignment=1

[persist-volume]
mode=ubi
image=persist.ubifs
vol_id=1
vol_type=dynamic
vol_size={persist_vol_size}
vol_name=persist
vol_alignment=1
"""


# --------------------------------------------------------------------------
# Host tool detection / real-tool pipeline
# --------------------------------------------------------------------------
def find_host_tools(tools_bin: str | None) -> dict:
    search = ([tools_bin] if tools_bin else []) + os.environ.get("PATH", "").split(os.pathsep)
    found = {}
    for tool in ("mkfs.ubifs", "ubinize"):
        for d in search:
            if not d:
                continue
            cand = os.path.join(d, tool)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                found[tool] = cand
                break
        else:
            found[tool] = None
    return found


def run_tool(cmd: list) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise BuildError(
            f"command failed ({proc.returncode}): {' '.join(cmd)}\n"
            f"stdout: {proc.stdout}\nstderr: {proc.stderr}")


def budget_check(rootfs_pebs: int, persist_pebs: int, what: str) -> None:
    total = LAYOUT_PEBS + rootfs_pebs + persist_pebs
    if total > MAX_USABLE_PEBS:
        raise BuildError(
            f"{what}: layout({LAYOUT_PEBS}) + rootfs({rootfs_pebs}) + "
            f"persist({persist_pebs}) = {total} PEBs exceeds the "
            f"{MAX_USABLE_PEBS} usable PEB budget "
            f"({TOTAL_PEBS} total minus {RESERVE_PEBS} bad-block reserve)")


def build_with_real_tools(tools: dict, out_dir: str, staging: dict,
                           persist_size: int, rootfs_type: str,
                           mkfs_extra: list, ubinize_extra: list) -> str:
    rootfs_staging = os.path.join(staging["rootfs_staging"], "opt", "catplay")
    stage_bytes = estimate_stage_bytes(staging["rootfs_staging"])
    persist_pebs = ceil_div(persist_size, LEB_SIZE)
    rootfs_max_pebs = MAX_USABLE_PEBS - LAYOUT_PEBS - persist_pebs
    rootfs_count = min(rootfs_max_pebs, ceil_div(int(stage_bytes * 1.35), LEB_SIZE) + 8)
    if rootfs_count < 1:
        raise BuildError("no PEB budget left for rootfs")

    common = ["-m", str(MIN_IO_SIZE), "-e", str(LEB_SIZE), "-x", "none"] + mkfs_extra
    for name, src_dir, count in (
            ("rootfs", rootfs_staging, rootfs_count),
            ("persist", staging["persist_staging"], persist_pebs)):
        run_tool([tools["mkfs.ubifs"], *common, "-c", str(count),
                  "-r", src_dir, "-o", os.path.join(out_dir, f"{name}.ubifs")])

    rootfs_img = os.path.join(out_dir, "rootfs.ubifs")
    persist_img = os.path.join(out_dir, "persist.ubifs")
    rootfs_vol_size = ceil_div(os.path.getsize(rootfs_img), LEB_SIZE) * LEB_SIZE
    persist_vol_size = persist_pebs * LEB_SIZE
    budget_check(ceil_div(rootfs_vol_size, LEB_SIZE), persist_pebs, "real build")

    cfg = os.path.join(out_dir, "ubinize.cfg")
    with open(cfg, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_ubinize_cfg(rootfs_vol_size, persist_vol_size, rootfs_type))

    image = os.path.join(out_dir, "ubi.img")
    cmd = [tools["ubinize"], "-p", str(PEB_SIZE), "-m", str(MIN_IO_SIZE),
           "-s", str(SUB_PAGE_SIZE), "-O", str(VID_HDR_OFFSET),
           "-o", "ubi.img", *ubinize_extra, "ubinize.cfg"]
    proc = subprocess.run(cmd, cwd=out_dir, capture_output=True, text=True)
    if proc.returncode != 0:
        raise BuildError(
            f"ubinize failed ({proc.returncode}): {' '.join(cmd)}\n"
            f"stdout: {proc.stdout}\nstderr: {proc.stderr}")
    return image


# --------------------------------------------------------------------------
# Verification integration
# --------------------------------------------------------------------------
def verify_image(path: str, expect: list) -> list:
    """Run the independent verifier; returns its error list (empty = pass)."""
    sys_path_saved = list(sys.path)
    try:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        if script_dir not in sys.path:
            sys.path.insert(0, script_dir)
        import verify_ubi_image  # noqa: PLC0415
    finally:
        sys.path[:] = sys_path_saved
    report = verify_ubi_image.verify_image(
        path,
        expect_volumes=expect,
        beb_limit=DEFAULT_BEB_PER1024,
    )
    return report.errors


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_report(out_dir: str, lines: list) -> str:
    path = os.path.join(out_dir, "ubi-build-report.txt")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def _human(nbytes: int) -> str:
    mib = nbytes / (1024 * 1024)
    return f"{nbytes} bytes ({mib:.2f} MiB)"


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a FORESEE F35SQA001G UBI rootfs+persist image "
                    f"({CHIP_NAME}, {TOTAL_PEBS} PEBs)")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--stage-dir", help="runtime /opt/catplay payload directory "
                                         "(must contain catplay_c2a or bin/catplay_c2a)")
    src.add_argument("--stage-tar", help="tar/tar.gz of the same payload")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--rootfs-vol-type", choices=("dynamic", "static"),
                        default="dynamic",
                        help="volume 0 type (UBIFS payload -> dynamic)")
    parser.add_argument("--persist-size", type=int, default=DEFAULT_PERSIST_SIZE,
                        help=f"persist volume size in bytes (default "
                             f"{DEFAULT_PERSIST_SIZE} = 64 LEBs)")
    parser.add_argument("--image-seq", type=lambda x: int(x, 0), default=None,
                        help="UBI image sequence number (default: deterministic)")
    parser.add_argument("--ec", type=int, default=0,
                        help="erase counter written to EC headers (default 0)")
    parser.add_argument("--tools-bin", default=None,
                        help="extra directory to search for mkfs.ubifs/ubinize")
    parser.add_argument("--rootfs-image", default=None,
                        help="pre-built UBIFS payload for volume 0 "
                             "(pure-Python pack path)")
    parser.add_argument("--persist-image", default=None,
                        help="pre-built UBIFS payload for volume 1 "
                             "(pure-Python pack path)")
    parser.add_argument("--synthetic", action="store_true",
                        help="pack deterministic dummy payloads (offline tests "
                             "only, NOT for hardware)")
    parser.add_argument("--synthetic-rootfs-pebs", type=int, default=3)
    parser.add_argument("--synthetic-persist-pebs", type=int, default=2)
    parser.add_argument("--mkfs-extra", nargs="*", default=[],
                        help="extra flags passed to mkfs.ubifs")
    parser.add_argument("--ubinize-extra", nargs="*", default=[],
                        help="extra flags passed to ubinize")
    parser.add_argument("--force-hooks", action="store_true",
                        help="overwrite payload-provided start-bt/start-wifi hooks")
    parser.add_argument("--skip-verify", action="store_true",
                        help="skip the independent UBI verification step")
    args = parser.parse_args(argv)

    out_dir = os.path.abspath(args.output_dir)
    os.makedirs(out_dir, exist_ok=True)

    # ---- resolve the stage payload ---------------------------------------
    if args.stage_dir:
        stage_src = os.path.abspath(args.stage_dir)
        if not os.path.isdir(stage_src):
            raise BuildError(f"--stage-dir is not a directory: {stage_src}")
        extract_dir = stage_src
    else:
        if not os.path.isfile(args.stage_tar):
            raise BuildError(f"--stage-tar is not a file: {args.stage_tar}")
        extract_dir = tempfile.mkdtemp(prefix="catplay-stage-", dir=out_dir)
        safe_extract_tar(args.stage_tar, extract_dir)
    stage_root = locate_stage_root(extract_dir)

    staging = assemble_staging(stage_root, out_dir, args.force_hooks)
    if staging["missing_modules"]:
        print(f"WARNING: stage payload lacks AIC8800 modules under "
              f"modules/: {', '.join(staging['missing_modules'])}; "
              f"hooks will search CATPLAY_ROOTFS/lib/modules/{KERNEL_RELEASE} "
              f"at runtime", file=sys.stderr)

    persist_pebs = ceil_div(args.persist_size, LEB_SIZE)
    if args.persist_size % LEB_SIZE:
        print(f"WARNING: --persist-size rounded up to {persist_pebs} LEBs",
              file=sys.stderr)

    rootfs_type = {"dynamic": UBI_VID_DYNAMIC, "static": UBI_VID_STATIC}[args.rootfs_vol_type]
    tools = find_host_tools(args.tools_bin)

    # ---- select the build path -------------------------------------------
    image = None
    notes = []
    mode = None
    if args.synthetic:
        mode = "synthetic"
    elif tools["mkfs.ubifs"] and tools["ubinize"]:
        mode = "host-tools"
    elif args.rootfs_image and args.persist_image:
        mode = "prebuilt-payloads"
    else:
        mode = "emit-only"

    if mode == "host-tools":
        print(f"mkfs.ubifs: {tools['mkfs.ubifs']}")
        print(f"ubinize:     {tools['ubinize']}")
        image = build_with_real_tools(
            tools, out_dir, staging, args.persist_size, args.rootfs_vol_type,
            args.mkfs_extra, args.ubinize_extra)
    elif mode == "prebuilt-payloads":
        rootfs_payload = open(args.rootfs_image, "rb").read()
        persist_payload = open(args.persist_image, "rb").read()
        rootfs_reserved = ceil_div(len(rootfs_payload), LEB_SIZE)
        persist_reserved = persist_pebs
        budget_check(rootfs_reserved, persist_reserved, "prebuilt payloads")
        image = os.path.join(out_dir, "ubi.img")
        blob = pack_ubi_image(
            rootfs_payload, persist_payload,
            rootfs_reserved, persist_reserved,
            rootfs_type=rootfs_type,
            ec=args.ec,
            image_seq=args.image_seq if args.image_seq is not None else 0x43415450)
        with open(image, "wb") as fh:
            fh.write(blob)
        with open(os.path.join(out_dir, "ubinize.cfg"), "w",
                  encoding="utf-8", newline="\n") as fh:
            fh.write(render_ubinize_cfg(rootfs_reserved * LEB_SIZE,
                                        persist_reserved * LEB_SIZE,
                                        args.rootfs_vol_type,
                                        note="sizes reflect the pre-built "
                                             "payloads wrapped into ubi.img"))
        notes.append("prebuilt payloads wrapped with the pure-Python "
                     "libubigen-compatible packer")
    elif mode == "synthetic":
        rootfs_pebs = args.synthetic_rootfs_pebs
        persist_reserved = args.synthetic_persist_pebs
        budget_check(rootfs_pebs, persist_reserved, "synthetic build")
        image = os.path.join(out_dir, "ubi.img")
        blob = pack_ubi_image(
            synthetic_payload(rootfs_pebs, seed=0x52524F00),      # "RO\0\0"
            synthetic_payload(persist_reserved, seed=0x50455200),  # "PE\0\0"
            rootfs_pebs, persist_reserved,
            rootfs_type=rootfs_type,
            ec=args.ec,
            image_seq=args.image_seq if args.image_seq is not None else 0x53594E54)  # "SYNT"
        with open(image, "wb") as fh:
            fh.write(blob)
        with open(os.path.join(out_dir, "ubinize.cfg"), "w",
                  encoding="utf-8", newline="\n") as fh:
            fh.write(render_ubinize_cfg(rootfs_pebs * LEB_SIZE,
                                        persist_reserved * LEB_SIZE,
                                        args.rootfs_vol_type,
                                        note="SYNTHETIC test sizes; rebuild "
                                             "with mtd-utils for real "
                                             "payloads"))
        notes.append("SYNTHETIC dummy payloads - offline test image, "
                     "NOT flashable to hardware")

    if mode == "emit-only":
        # Emit ubinize-ready staging + cfg, then fail closed with a clear
        # explanation: a real build cannot proceed without mkfs.ubifs.
        stage_bytes = estimate_stage_bytes(staging["rootfs_staging"])
        rootfs_vol_size = (ceil_div(int(stage_bytes * 1.35), LEB_SIZE) + 8) * LEB_SIZE
        persist_vol_size = persist_pebs * LEB_SIZE
        budget_check(ceil_div(rootfs_vol_size, LEB_SIZE), persist_pebs,
                     "emit-only estimate")
        with open(os.path.join(out_dir, "ubinize.cfg"), "w",
                  encoding="utf-8", newline="\n") as fh:
            fh.write(render_ubinize_cfg(rootfs_vol_size, persist_vol_size,
                                        args.rootfs_vol_type))
        missing = [t for t, p in tools.items() if not p]
        raise BuildError(
            "host mtd-utils tools unavailable: " +
            ", ".join(f"{t} not found on PATH"
                      + (f" or in --tools-bin {args.tools_bin}" if args.tools_bin else "")
                      for t in missing) +
            f".\nEmitted ubinize-ready staging and ubinize.cfg in {out_dir}. "
            "To finish the real build either:\n"
            "  1. install mtd-utils (mkfs.ubifs + ubinize) and re-run, or\n"
            "  2. build rootfs.ubifs/persist.ubifs on a host with mtd-utils "
            "and re-run with --rootfs-image/--persist-image.\n"
            "No ubi.img was produced; refusing to build a real rootfs image "
            "without mkfs.ubifs.")

    # ---- verify + report --------------------------------------------------
    expect = [("rootfs", 0), ("persist", 1)]
    if not args.skip_verify:
        errors = verify_image(image, expect)
        if errors:
            for err in errors:
                print(f"VERIFY FAIL: {err}", file=sys.stderr)
            raise BuildError("independent UBI verification failed; "
                             "the image was NOT accepted")

    lines = [f"chip: {CHIP_NAME}",
             f"peb_size={PEB_SIZE} min_io_size={MIN_IO_SIZE} "
             f"sub_page_size={SUB_PAGE_SIZE}",
             f"vid_hdr_offset={VID_HDR_OFFSET} leb_size={LEB_SIZE}",
             f"partition: 0x{UBI_OFFSET:08X}..0x{UBI_END:08X} "
             f"({TOTAL_PEBS} PEBs, bad-block reserve {RESERVE_PEBS})",
             f"mode: {mode}"] + [f"note: {n}" for n in notes]
    if staging["missing_modules"]:
        lines.append("missing stage modules: " + ", ".join(staging["missing_modules"]))
    if image:
        lines.append(f"image: {os.path.basename(image)} size={os.path.getsize(image)} "
                     f"sha256={sha256_of(image)}")
        print(f"image: {image} ({_human(os.path.getsize(image))})")
    for extra in ("rootfs.ubifs", "persist.ubifs"):
        p = os.path.join(out_dir, extra)
        if os.path.isfile(p):
            lines.append(f"payload: {extra} size={os.path.getsize(p)} "
                         f"sha256={sha256_of(p)}")
    report = write_report(out_dir, lines)
    print(f"report: {report}")
    print("BUILD OK")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BuildError as exc:
        print(f"BUILD ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
