#!/usr/bin/env python3
"""Validate UBI on-flash headers in a private, ECC-corrected sys MTD backup.

A passing result shows UBI EC/VID header structure and CRCs are coherent;
it does NOT establish that live UBIFS volumes form an atomic snapshot, nor
preserve native NAND OOB, bad-block maps, or make the image flash-safe.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import struct
import tempfile
import zlib

PEB_BYTES = 262144
PEBS = 492
UBI_EC_MAGIC = b"UBI#"
UBI_VID_MAGIC = b"UBI!"
ERASED = bytes([255]) * 64


def valid_crc(header: bytes) -> bool:
    if len(header) != 64:
        return False
    expected = struct.unpack_from(">I", header, 60)[0]
    # Linux UBI uses crc32(0xffffffff, data, 60), without final inversion.
    return expected == (zlib.crc32(header[:60]) ^ 0xFFFFFFFF)


def classify_headers(peb: bytes) -> tuple[bool, str]:
    if len(peb) < 4096:
        return False, "short erase block"
    ec = peb[:64]
    if ec[:4] != UBI_EC_MAGIC:
        return False, "missing EC magic"
    if ec[4] != 1:
        return False, "unsupported UBI version"
    if not valid_crc(ec):
        return False, "bad EC CRC"
    vid_offset = struct.unpack_from(">I", ec, 16)[0]
    data_offset = struct.unpack_from(">I", ec, 20)[0]
    if vid_offset != 2048 or data_offset != 4096:
        return False, "unexpected VID/data offsets"
    vid = peb[vid_offset:vid_offset+64]
    if vid == ERASED:
        return True, "empty"
    if vid[:4] != UBI_VID_MAGIC:
        return False, "unexpected VID header"
    if not valid_crc(vid):
        return False, "bad VID CRC"
    return True, "mapped"


def validate_image(path: Path) -> tuple[int, int]:
    if path.stat().st_size != PEBS * PEB_BYTES:
        raise ValueError(f"incorrect image length: {path.stat().st_size}")
    mapped = empty = 0
    with path.open("rb") as source:
        for index in range(PEBS):
            header = source.read(4096)
            source.seek(PEB_BYTES-4096, 1)
            valid, kind = classify_headers(header)
            if not valid:
                raise ValueError(f"block {index}: {kind}")
            if kind == "mapped":
                mapped += 1
            elif kind == "empty":
                empty += 1
    return mapped, empty


def make_header(magic: bytes, offset: int | None = None) -> bytes:
    data = bytearray(64)
    data[:4] = magic
    data[4] = 1
    if offset is not None:
        struct.pack_into(">II", data, 16, 2048, 4096)
    struct.pack_into(">I", data, 60, zlib.crc32(data[:60]) ^ 0xFFFFFFFF)
    return bytes(data)


def self_test() -> None:
    block = bytearray(bytes([255]) * 4096)
    block[:64] = make_header(UBI_EC_MAGIC, offset=2048)
    assert classify_headers(block) == (True, "empty")
    block[2048:2112] = make_header(UBI_VID_MAGIC)
    assert classify_headers(block) == (True, "mapped")
    block[45] ^= 1
    assert classify_headers(block)[0] is False
    print("UBI EC/VID header verifier self-test: PASS")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", nargs="*", type=Path, help="private sys-passN binary images")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.images:
        parser.error("Provide one or more private ECC-corrected sys images")
    for image in args.images:
        mapped, empty = validate_image(image)
        print(f"{image.name}: 492/492 EC CRCs valid, {mapped} mapped VID headers valid, {empty} erased VID slots")
    print("Note: header consistency does NOT imply a consistent live filesystem or restore-grade NAND backup.")


if __name__ == "__main__":
    main()
