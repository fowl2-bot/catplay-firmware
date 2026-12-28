#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Independent raw UBI image verifier for the FORESEE F35SQA001G target.

Reads a raw UBI flash image and verifies, WITHOUT trusting the builder:

* every 128 KiB physical erase block's EC header ("UBI#" magic, version,
  CRC32 over bytes 0..59 vs byte 60) and VID header ("UBI!" magic, CRC32);
* the internal layout volume (vol_id 0x7FFFEFFF): exactly two PEBs with
  lnum 0/1, both volume-table copies present, identical, all 128 records
  CRC-checked, unused records canonically empty;
* volume table records ``rootfs`` (vol_id 0) and ``persist`` (vol_id 1):
  sane vol_type/alignment/data_pad/upd_marker, reserved PEB counts;
* the complete data mapping: contiguous lnums 0..N-1 per volume, no
  duplicate (vol_id, lnum), every PEB accounted for, static volume
  data_size/data_crc validated per LEB;
* header field consistency: identical vid_hdr_offset/data_offset and
  image_seq across all PEBs, EC within kernel limits;
* compatibility with the Stage-N1 read-only attach gate in nand_init.c
  (ubi_layout_vid_offset): a PEB scan must find the layout volume VID
  header at vid_hdr_offset 2048 with valid CRCs;
* the total PEB budget: 2 layout + sum(reserved) + kernel bad-block
  reserve must fit within the 728 PEB "ubi" partition
  (0x02500000..0x08000000).

Fails closed: any mismatch or overrun makes the process exit non-zero
with a FAIL line per problem found.

CRC convention (kernel crc32_le / mtd-utils mtd_crc32 / nand_init.c):
    stored_crc == zlib.crc32(data) ^ 0xFFFFFFFF
(reflected poly 0xEDB88320, init 0xFFFFFFFF, no final inversion).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import struct
import sys
import zlib

# ---- FORESEE F35SQA001G geometry (defaults, overridable for tests) -------
PEB_SIZE = 131072
MIN_IO_SIZE = 2048
SUB_PAGE_SIZE = 2048
VID_HDR_OFFSET = 2048
DATA_OFFSET = 4096
LEB_SIZE = PEB_SIZE - DATA_OFFSET          # 126976

UBI_PARTITION_OFFSET = 0x02500000
UBI_PARTITION_END = 0x08000000
UBI_PARTITION_BYTES = UBI_PARTITION_END - UBI_PARTITION_OFFSET  # 0x05B00000
TOTAL_PEBS = UBI_PARTITION_BYTES // PEB_SIZE                     # 728
DEFAULT_BEB_LIMIT = 20                    # kernel CONFIG_MTD_UBI_BEB_LIMIT
LAYOUT_PEBS = 2

# ---- UBI on-media constants ----------------------------------------------
UBI_VERSION = 1
UBI_EC_HDR_MAGIC = 0x55424923
UBI_VID_HDR_MAGIC = 0x55424921
UBI_CRC32_INIT = 0xFFFFFFFF
UBI_MAX_ERASECOUNTER = 0x7FFFFFFF
UBI_VID_DYNAMIC = 1
UBI_VID_STATIC = 2
UBI_LAYOUT_VOLUME_ID = 0x7FFFEFFF
UBI_LAYOUT_VOLUME_COMPAT = 5              # UBI_COMPAT_REJECT
UBI_MAX_VOLUMES = 128
VTBL_RECORD_SIZE = 172
VTBL_RECORD_CRC_LEN = 168
EC_HDR_SIZE = 64
VID_HDR_SIZE = 64

VTBL_MAX_RECORDS = min(UBI_MAX_VOLUMES, LEB_SIZE // VTBL_RECORD_SIZE)  # 128


class VerifyReport:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.info: list[str] = []
        self.pebs = 0
        self.image_bytes = 0
        self.sha256 = ""
        self.volumes: dict[int, dict] = {}
        self.layout_pebs: list[int] = []
        self.ec_headers: list[dict] = []
        self.vid_headers: list[dict] = []

    def error(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)

    @property
    def ok(self) -> bool:
        return not self.errors


def ubi_crc32(data: bytes) -> int:
    """UBI stored CRC convention: init 0xFFFFFFFF, reflected, no final xor.

    Byte-for-byte what nand_init.c's valid_ubi_header() computes.
    """
    crc = 0xFFFFFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xEDB88320 & (0 - (crc & 1) & 0xFFFFFFFF))
    return crc & 0xFFFFFFFF


def be32(buf: bytes, off: int) -> int:
    return struct.unpack_from(">I", buf, off)[0]


def be64(buf: bytes, off: int) -> int:
    return struct.unpack_from(">Q", buf, off)[0]


# --------------------------------------------------------------------------
# Single-PEB header parsing
# --------------------------------------------------------------------------
def parse_ec_hdr(peb: bytes, pnum: int) -> dict:
    """Return EC header fields or raise ValueError on any mismatch.

    Implements exactly the checks nand_init.c's valid_ubi_header() makes
    for the read-only attach gate: magic, version==1, and the CRC32 over
    bytes 0..59 compared against the big-endian word at offset 60.
    """
    if len(peb) < EC_HDR_SIZE:
        raise ValueError(f"PEB {pnum}: shorter than an EC header")
    magic = be32(peb, 0)
    if magic != UBI_EC_HDR_MAGIC:
        raise ValueError(f"PEB {pnum}: bad EC magic 0x{magic:08X}")
    version = peb[4]
    if version != UBI_VERSION:
        raise ValueError(f"PEB {pnum}: bad EC version {version}")
    stored = be32(peb, 60)
    if ubi_crc32(peb[:60]) != stored:
        raise ValueError(f"PEB {pnum}: EC header CRC mismatch "
                         f"(stored 0x{stored:08X})")
    return {
        "ec": be64(peb, 8),
        "vid_hdr_offset": be32(peb, 16),
        "data_offset": be32(peb, 20),
        "image_seq": be32(peb, 24),
    }


def parse_vid_hdr(peb: bytes, vid_offset: int, pnum: int) -> dict:
    if vid_offset + VID_HDR_SIZE > len(peb):
        raise ValueError(f"PEB {pnum}: VID header outside PEB")
    vid = peb[vid_offset:vid_offset + VID_HDR_SIZE]
    magic = be32(vid, 0)
    if magic != UBI_VID_HDR_MAGIC:
        raise ValueError(f"PEB {pnum}: bad VID magic 0x{magic:08X}")
    if vid[4] != UBI_VERSION:
        raise ValueError(f"PEB {pnum}: bad VID version {vid[4]}")
    stored = be32(vid, 60)
    if ubi_crc32(vid[:60]) != stored:
        raise ValueError(f"PEB {pnum}: VID header CRC mismatch "
                         f"(stored 0x{stored:08X})")
    return {
        "vol_type": vid[5],
        "copy_flag": vid[6],
        "compat": vid[7],
        "vol_id": be32(vid, 8),
        "lnum": be32(vid, 12),
        "data_size": be32(vid, 20),
        "used_ebs": be32(vid, 24),
        "data_pad": be32(vid, 28),
        "data_crc": be32(vid, 32),
        "sqnum": be64(vid, 40),
    }


def parse_vtbl_record(rec: bytes) -> dict:
    if len(rec) != VTBL_RECORD_SIZE:
        raise ValueError(f"volume table record has {len(rec)} bytes")
    stored = be32(rec, 168)
    if ubi_crc32(rec[:VTBL_RECORD_CRC_LEN]) != stored:
        raise ValueError(f"volume table record CRC mismatch "
                         f"(stored 0x{stored:08X})")
    name_len = struct.unpack_from(">H", rec, 14)[0]
    name_bytes = rec[16:16 + 128]
    if name_len > 127:
        raise ValueError(f"volume table name_len {name_len} exceeds 127")
    if name_len and name_bytes[name_len] != 0:
        raise ValueError("volume table name is not zero-terminated")
    name = name_bytes[:name_len].decode("utf-8", "replace") if name_len else ""
    return {
        "reserved_pebs": be32(rec, 0),
        "alignment": be32(rec, 4),
        "data_pad": be32(rec, 8),
        "vol_type": rec[12],
        "upd_marker": rec[13],
        "name_len": name_len,
        "name": name,
        "flags": rec[144],
        "raw": rec,
    }


def empty_vtbl_record_bytes() -> bytes:
    rec = b"\x00" * VTBL_RECORD_SIZE
    return rec[:VTBL_RECORD_CRC_LEN] + struct.pack(">I", ubi_crc32(rec[:VTBL_RECORD_CRC_LEN]))


# --------------------------------------------------------------------------
# Whole-image verification
# --------------------------------------------------------------------------
def verify_image(path: str, expect_volumes: list | None = None,
                 peb_size: int = PEB_SIZE,
                 vid_hdr_offset: int = VID_HDR_OFFSET,
                 data_offset: int = DATA_OFFSET,
                 total_pebs: int = TOTAL_PEBS,
                 beb_limit: int = DEFAULT_BEB_LIMIT) -> VerifyReport:
    """Verify a raw UBI image. Returns a VerifyReport; empty errors == pass."""
    rep = VerifyReport()
    leb_size = peb_size - data_offset
    if expect_volumes is None:
        expect_volumes = [("rootfs", 0), ("persist", 1)]

    size = os.path.getsize(path)
    rep.image_bytes = size
    if size == 0:
        rep.error("image is empty")
        return rep
    if size % peb_size:
        rep.error(f"image size {size} is not a multiple of the "
                  f"{peb_size}-byte PEB size (truncated or corrupt image)")
        return rep
    n_pebs = size // peb_size
    rep.pebs = n_pebs
    if n_pebs > total_pebs:
        rep.error(f"image has {n_pebs} PEBs, overrunning the {total_pebs}-PEB "
                  f"ubi partition (0x{UBI_PARTITION_OFFSET:08X}.."
                  f"0x{UBI_PARTITION_END:08X})")
    if size > UBI_PARTITION_BYTES:
        rep.error(f"image is {size} bytes, larger than the 0x"
                  f"{UBI_PARTITION_BYTES:X}-byte ubi partition")

    reserve = -(-total_pebs * beb_limit // 1024)   # ceil
    max_usable = total_pebs - reserve

    with open(path, "rb") as fh:
        chunks = [fh.read(peb_size) for _ in range(n_pebs)]
    rep.sha256 = hashlib.sha256(b"".join(chunks)).hexdigest()

    # ---- pass 1: EC + VID headers on every PEB ---------------------------
    vid_offsets = set()
    data_offsets = set()
    image_seqs = set()
    peb_map = {}          # pnum -> vid dict
    layout_pebs = {}      # lnum -> pnum
    for pnum, peb in enumerate(chunks):
        try:
            ec = parse_ec_hdr(peb, pnum)
        except ValueError as exc:
            rep.error(str(exc))
            continue
        rep.ec_headers.append(ec)
        if ec["ec"] > UBI_MAX_ERASECOUNTER:
            rep.error(f"PEB {pnum}: erase counter {ec['ec']} exceeds "
                      f"kernel limit 0x{UBI_MAX_ERASECOUNTER:X}")
        vid_offsets.add(ec["vid_hdr_offset"])
        data_offsets.add(ec["data_offset"])
        image_seqs.add(ec["image_seq"])
        try:
            vid = parse_vid_hdr(peb, ec["vid_hdr_offset"], pnum)
        except ValueError as exc:
            rep.error(str(exc))
            continue
        rep.vid_headers.append(vid)
        peb_map[pnum] = vid
        if vid["vol_id"] == UBI_LAYOUT_VOLUME_ID:
            layout_pebs.setdefault(vid["lnum"], []).append(pnum)

    if len(vid_offsets) > 1:
        rep.error(f"inconsistent vid_hdr_offset across PEBs: "
                  f"{sorted(vid_offsets)}")
    elif vid_offsets and vid_hdr_offset not in vid_offsets:
        rep.error(f"vid_hdr_offset {next(iter(vid_offsets))} does not match "
                  f"the expected {vid_hdr_offset}")
    if len(data_offsets) > 1:
        rep.error(f"inconsistent data_offset across PEBs: "
                  f"{sorted(data_offsets)}")
    elif data_offsets and data_offset not in data_offsets:
        rep.error(f"data_offset {next(iter(data_offsets))} does not match "
                  f"the expected {data_offset}")
    if len(image_seqs) > 1:
        rep.error(f"inconsistent image_seq across PEBs: "
                  f"{sorted(hex(s) for s in image_seqs)} "
                  f"(interrupted or mixed flash)")

    # ---- pass 2: layout volume / volume table ----------------------------
    if layout_pebs.get(0) and layout_pebs.get(1):
        layout_peb_nums = sorted(layout_pebs[0] + layout_pebs[1])
        rep.layout_pebs = layout_peb_nums
        for lnum, pnums in layout_pebs.items():
            if len(pnums) > 1:
                rep.error(f"layout volume lnum {lnum} duplicated at PEBs "
                          f"{pnums}")
        vtbls = []
        for lnum in (0, 1):
            pnum = layout_pebs[lnum][0]
            vid = peb_map[pnum]
            if vid["vol_type"] != UBI_VID_DYNAMIC:
                rep.error(f"layout volume copy lnum {lnum} at PEB {pnum} has "
                          f"vol_type {vid['vol_type']}, expected dynamic(1)")
            if vid["compat"] != UBI_LAYOUT_VOLUME_COMPAT:
                rep.error(f"layout volume copy lnum {lnum} at PEB {pnum} has "
                          f"compat {vid['compat']}, expected "
                          f"{UBI_LAYOUT_VOLUME_COMPAT} (UBI_COMPAT_REJECT)")
            vtbl = chunks[pnum][data_offset:data_offset +
                                VTBL_MAX_RECORDS * VTBL_RECORD_SIZE]
            if len(vtbl) < VTBL_MAX_RECORDS * VTBL_RECORD_SIZE:
                rep.error(f"layout volume copy lnum {lnum} at PEB {pnum} is "
                          f"truncated")
                continue
            vtbls.append(vtbl)
        if len(vtbls) == 2 and vtbls[0] != vtbls[1]:
            rep.error("the two volume table copies differ")
        if vtbls:
            vtbl = vtbls[0]
            canonical_empty = empty_vtbl_record_bytes()
            records = {}
            for idx in range(VTBL_MAX_RECORDS):
                rec = vtbl[idx * VTBL_RECORD_SIZE:(idx + 1) * VTBL_RECORD_SIZE]
                try:
                    parsed = parse_vtbl_record(rec)
                except ValueError as exc:
                    rep.error(f"volume table record {idx}: {exc}")
                    continue
                if parsed["raw"] == canonical_empty:
                    continue
                records[idx] = parsed
                if idx >= UBI_MAX_VOLUMES:
                    rep.error(f"volume table record {idx}: volume ID beyond "
                              f"the user-volume range")
                if parsed["vol_type"] not in (UBI_VID_DYNAMIC, UBI_VID_STATIC):
                    rep.error(f"volume table record {idx} ({parsed['name']}): "
                              f"invalid vol_type {parsed['vol_type']}")
                if parsed["reserved_pebs"] == 0:
                    rep.error(f"volume table record {idx} ({parsed['name']}): "
                              f"reserved_pebs is zero")
                if parsed["reserved_pebs"] > max_usable:
                    rep.error(f"volume table record {idx} ({parsed['name']}): "
                              f"reserved_pebs {parsed['reserved_pebs']} alone "
                              f"exceeds the {max_usable} usable PEBs")
                if parsed["alignment"] == 0:
                    rep.error(f"volume table record {idx} ({parsed['name']}): "
                              f"alignment is zero")
                expected_pad = leb_size % parsed["alignment"]
                if parsed["data_pad"] != expected_pad:
                    rep.error(f"volume table record {idx} ({parsed['name']}): "
                              f"data_pad {parsed['data_pad']} != leb_size mod "
                              f"alignment ({expected_pad})")
                if parsed["upd_marker"]:
                    rep.error(f"volume table record {idx} ({parsed['name']}): "
                              f"upd_marker set (interrupted update)")
                if parsed["flags"]:
                    rep.error(f"volume table record {idx} ({parsed['name']}): "
                              f"unexpected flags 0x{parsed['flags']:02X}")
            rep.volumes = records
    else:
        rep.error("layout volume (vol_id 0x7FFFEFFF) copies at lnum 0 AND lnum 1 "
                  "are both required; found lnums "
                  f"{sorted(layout_pebs.keys())}")

    # ---- pass 3: expected volumes + data mapping ------------------------
    used_pebs = {}
    for name, vol_id in expect_volumes:
        rec = rep.volumes.get(vol_id)
        if rec is None:
            rep.error(f"expected volume {name} (id {vol_id}) missing from "
                      f"the volume table")
            continue
        if rec["name"] != name:
            rep.error(f"volume id {vol_id} is named {rec['name']!r}, "
                      f"expected {name!r}")
        vol_pebs = {pnum: vid for pnum, vid in peb_map.items()
                    if vid["vol_id"] == vol_id}
        lnums = sorted(vid["lnum"] for vid in vol_pebs.values())
        if not lnums:
            rep.error(f"volume {name} (id {vol_id}) has no data PEBs in the "
                      f"image")
            continue
        for lnum in lnums:
            key = (vol_id, lnum)
            if key in used_pebs:
                rep.error(f"volume {name} lnum {lnum} maps to multiple PEBs")
            used_pebs[key] = name
        if lnums != list(range(len(lnums))):
            rep.error(f"volume {name} (id {vol_id}) lnum sequence is not "
                      f"contiguous from 0: {lnums}")
        reserved = rec["reserved_pebs"]
        if len(lnums) > reserved:
            rep.error(f"volume {name} (id {vol_id}) uses {len(lnums)} LEBs but "
                      f"reserves only {reserved}")
        if len(lnums) < reserved:
            rep.warn(f"volume {name} (id {vol_id}) declares {reserved} PEBs "
                     f"but the image only carries {len(lnums)} LEBs")
        usable = leb_size - rec["data_pad"]
        if rec["vol_type"] == UBI_VID_STATIC:
            total = 0
            for lnum in lnums:
                vid = next(v for v in vol_pebs.values() if v["lnum"] == lnum)
                pnum = next(p for p, v in vol_pebs.items() if v is vid)
                if vid["data_size"] == 0 or vid["data_size"] > usable:
                    rep.error(f"volume {name} LEB {lnum} (PEB {pnum}): invalid "
                              f"static data_size {vid['data_size']}")
                    continue
                if vid["used_ebs"] != len(lnums):
                    rep.error(f"volume {name} LEB {lnum} (PEB {pnum}): "
                              f"used_ebs {vid['used_ebs']} != LEB count "
                              f"{len(lnums)}")
                data = chunks[pnum][data_offset:data_offset + vid["data_size"]]
                if ubi_crc32(data) != vid["data_crc"]:
                    rep.error(f"volume {name} LEB {lnum} (PEB {pnum}): static "
                              f"data CRC mismatch")
                total += vid["data_size"]
            rep.info.append(f"volume {name}: static, {len(lnums)} LEBs, "
                            f"{total} bytes of data")
        else:
            for lnum in lnums:
                vid = next(v for v in vol_pebs.values() if v["lnum"] == lnum)
                pnum = next(p for p, v in vol_pebs.items() if v is vid)
                if vid["data_size"] != 0:
                    rep.error(f"volume {name} LEB {lnum} (PEB {pnum}): dynamic "
                              f"volume has nonzero data_size "
                              f"{vid['data_size']} (wear-leveling copy)")
                if vid["data_pad"] != rec["data_pad"]:
                    rep.error(f"volume {name} LEB {lnum} (PEB {pnum}): VID "
                              f"data_pad {vid['data_pad']} != vtbl data_pad "
                              f"{rec['data_pad']}")
            rep.info.append(f"volume {name}: dynamic, {len(lnums)}/"
                            f"{reserved} LEBs")

    # ---- pass 4: no orphan PEBs ------------------------------------------
    expected_ids = {vid for _, vid in expect_volumes}
    for pnum, vid in peb_map.items():
        if vid["vol_id"] == UBI_LAYOUT_VOLUME_ID:
            continue
        if vid["vol_id"] in expected_ids:
            continue
        if vid["vol_id"] not in rep.volumes:
            rep.error(f"PEB {pnum}: vol_id {vid['vol_id']} has no "
                      f"volume table record")
        elif not rep.volumes[vid["vol_id"]]["reserved_pebs"]:
            rep.error(f"PEB {pnum}: vol_id {vid['vol_id']} maps into an "
                      f"empty volume table record")

    # ---- pass 5: budget ----------------------------------------------------
    declared = LAYOUT_PEBS + sum(rec["reserved_pebs"]
                                  for rec in rep.volumes.values())
    if declared > max_usable:
        rep.error(f"volume budget overrun: layout({LAYOUT_PEBS}) + declared "
                  f"volumes = {declared} PEBs exceeds the {max_usable} usable "
                  f"PEBs ({total_pebs} total minus {reserve} bad-block "
                  f"reserve at {beb_limit}/1024)")

    # ---- pass 6: nand_init.c read-only attach gate emulation ---------------
    found_offset = None
    for pnum, peb in enumerate(chunks):
        try:
            ec = parse_ec_hdr(peb, pnum)
        except ValueError:
            continue
        voff = ec["vid_hdr_offset"]
        # nand_init.c ubi_layout_vid_offset() bounds:
        if voff < EC_HDR_SIZE or voff > peb_size - VID_HDR_SIZE:
            continue
        try:
            vid = parse_vid_hdr(peb, voff, pnum)
        except ValueError:
            continue
        if vid["vol_id"] == UBI_LAYOUT_VOLUME_ID:
            found_offset = voff
            break
    if found_offset is None:
        rep.error("nand_init.c attach gate: no PEB with a valid EC header and "
                  "layout-volume VID header (attach would refuse)")
    elif found_offset != vid_hdr_offset:
        rep.error(f"nand_init.c attach gate: layout VID header found at "
                  f"vid_hdr_offset {found_offset}, expected "
                  f"{vid_hdr_offset}")

    return rep


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify a raw UBI image for the FORESEE F35SQA001G "
                    "Stage-N1 target (fails closed)")
    parser.add_argument("image", help="raw UBI image file")
    parser.add_argument("--peb-size", type=int, default=PEB_SIZE)
    parser.add_argument("--vid-hdr-offset", type=int, default=VID_HDR_OFFSET)
    parser.add_argument("--data-offset", type=int, default=None,
                        help="data offset (default: derived from "
                             "--vid-hdr-offset)")
    parser.add_argument("--total-pebs", type=int, default=TOTAL_PEBS)
    parser.add_argument("--beb-limit", type=int, default=DEFAULT_BEB_LIMIT,
                        help="kernel max_beb_per1024 (default 20)")
    parser.add_argument("--expect", action="append", default=[],
                        metavar="NAME@ID",
                        help="expected volume as NAME@ID "
                             "(default rootfs@0 persist@1)")
    args = parser.parse_args(argv)

    expect = []
    for item in args.expect or ["rootfs@0", "persist@1"]:
        name, _, vid = item.partition("@")
        expect.append((name, int(vid)))

    data_offset = args.data_offset
    if data_offset is None:
        # derive like libubigen: round_up(vid_hdr_offset + 64, min_io)
        data_offset = -(-(args.vid_hdr_offset + VID_HDR_SIZE) // MIN_IO_SIZE) * MIN_IO_SIZE

    rep = verify_image(args.image, expect_volumes=expect,
                       peb_size=args.peb_size,
                       vid_hdr_offset=args.vid_hdr_offset,
                       data_offset=data_offset,
                       total_pebs=args.total_pebs,
                       beb_limit=args.beb_limit)

    print(f"image: {args.image}")
    print(f"  bytes={rep.image_bytes} pebs={rep.pebs} "
          f"sha256={rep.sha256[:16]}...")
    for line in rep.info:
        print(f"  {line}")
    if rep.layout_pebs:
        print(f"  layout volume at PEBs {rep.layout_pebs}")
    for warn in rep.warnings:
        print(f"  WARNING: {warn}")
    if rep.errors:
        for err in rep.errors:
            print(f"FAIL: {err}")
        print(f"VERIFY FAILED: {len(rep.errors)} error(s)")
        return 1
    print("VERIFY OK: UBI layout, volume table, headers, CRCs, nand_init "
          "compatibility and PEB budget all valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
