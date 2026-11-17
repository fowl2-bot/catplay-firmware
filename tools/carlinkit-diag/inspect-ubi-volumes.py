#!/usr/bin/env python3
"""Offline inspection of PRIVATE V851SE UBI NAND images.

No network, device connection, or disk writes. Report volume layout, magic
and verification only; never print raw persistent secrets or filesystem data.
The SWU inventory comparison is based on cached SHA-256 metadata, not the
original .swu binary. No inference of restorable NAND semantics.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import zlib
from collections import Counter, defaultdict
from pathlib import Path

PEB = 262144
LEB = 258048
PEBS = 492
LAYOUT_VOL = 0x7FFFEFFF

def be32(b: bytes, offset: int) -> int:
    return struct.unpack_from(">I", b, offset)[0]

def crc32_ubi(b: bytes) -> int:
    return zlib.crc32(b) ^ 0xFFFFFFFF

def get_peb(path: Path, i: int) -> bytes:
    with path.open("rb") as f:
        f.seek(i * PEB)
        buf = f.read(PEB)
    if len(buf) != PEB:
        raise ValueError("short erase block")
    if buf[:4] != b"UBI#" or be32(buf, 60) != crc32_ubi(buf[:60]):
        raise ValueError(f"bad UBI EC header at physical erase block {i}")
    return buf

def read_vid(b: bytes):
    hdr = b[2048:2112]
    if hdr == b"\xff" * 64:
        return None
    if hdr[:4] != b"UBI!" or be32(hdr, 60) != crc32_ubi(hdr[:60]):
        raise ValueError("invalid UBI VID header")
    return {
        "id": be32(hdr, 8),
        "lnum": be32(hdr, 12),
        "sqnum": struct.unpack_from(">Q", hdr, 40)[0],
        "copy_flag": hdr[6],
        "used_ebs": be32(hdr, 20),
    }

def layout_table(layout: bytes) -> list[dict]:
    volumes = []
    for vol in range(128):
        rec = layout[vol*172:(vol+1)*172]
        if len(rec) != 172:
            break
        reserved = be32(rec, 0)
        if reserved == 0:
            continue
        if be32(rec, 168) != crc32_ubi(rec[:168]):
            raise ValueError(f"invalid volume table record for volume {vol}")
        length = struct.unpack_from(">H", rec, 14)[0]
        if length > 127:
            raise ValueError(f"invalid volume name length for volume {vol}")
        name = rec[16:16+length].decode("ascii", errors="replace")
        volumes.append({
            "id": vol, "name": name, "reserved_lebs": reserved,
            "type": "dynamic" if rec[12] == 1 else "static",
        })
    return volumes

def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("image", type=Path, help="private ECC-corrected sys image")
    p.add_argument("--inventory", type=Path, help="public-safe SWU hash metadata JSON")
    p.add_argument("--extract-verified-to", type=Path, help="PRIVATE destination for SHA-verified immutable boot/rootfs/recovery only")
    args = p.parse_args()
    if args.extract_verified_to and not args.inventory:
        raise ValueError("Refusing extraction without known original firmware hashes")
    if args.image.stat().st_size != PEB * PEBS:
        raise ValueError("unexpected sys MTD image size")
    layout = []
    slots = defaultdict(dict)
    with args.image.open("rb") as f:
        for i in range(PEBS):
            b = f.read(PEB)
            if len(b) != PEB:
                raise ValueError(f"short PEB {i}")
            if b[:4] != b"UBI#" or be32(b,60) != crc32_ubi(b[:60]):
                raise ValueError(f"bad EC CRC at PEB {i}")
            vid = read_vid(b)
            if vid is None:
                continue
            if vid["id"] == LAYOUT_VOL:
                if vid["lnum"] not in (0, 1):
                    raise ValueError("unknown UBI layout block index")
                layout.append(b[4096:])
            else:
                key = vid["lnum"]
                vol = vid["id"]
                if key not in slots[vol] or vid["sqnum"] > slots[vol][key][0]:
                    slots[vol][key] = (vid["sqnum"], b[4096:])
    if len(layout) != 2:
        raise ValueError(f"expected two UBI layout volumes, got {len(layout)}")
    if layout[0][:128*172] != layout[1][:128*172]:
        raise ValueError("redundant UBI volume tables disagree")
    volumes = layout_table(layout[0])
    expected = {}
    if args.inventory:
        inventory = json.loads(args.inventory.read_text())
        for img in inventory.get("images", []):
            if img.get("filename") == "firmware.swu":
                expected = {item["name"]: item for item in img["entries"]}
                break
    magic = {"boot": b"ANDROID!", "rootfs": b"hsqs", "recovery": b"\x27\x05\x19\x56",
             "rootfs_data": b"\x31\x18\x10\x06", "UDISK": b"\x31\x18\x10\x06"}
    for v in volumes:
        vid = v["id"]
        lebs = slots[vid]
        if not lebs:
            print(f"{vid}: {v['name']}: no allocated logical erase blocks")
            continue
        first = lebs.get(0)
        prefix = first[1][:16] if first else b""
        fmt = "Android boot image" if prefix.startswith(b"ANDROID!") else (
            "SquashFS" if prefix.startswith(b"hsqs") else (
            "U-Boot legacy uImage" if prefix.startswith(b"\x27\x05\x19\x56") else (
            "UBIFS" if prefix.startswith(b"\x31\x18\x10\x06") else "vendor/unknown")))
        print(f"{vid}: {v['name']}: {fmt}; allocated={len(lebs)} LEBs; reserved={v['reserved_lebs']} LEBs; max-LEB={max(lebs)}")
        if v["name"] in ("boot", "rootfs", "recovery") and len(lebs) == max(lebs)+1:
            payload = b"".join(lebs[n][1] for n in range(max(lebs)+1))
            key = "kernel" if v["name"] == "boot" else v["name"]
            e = expected.get(key)
            if e:
                selected = payload[:e["size"]]
                if len(selected) < e["size"]:
                    print("    SWU comparison: cannot fill expected length")
                else:
                    match = hashlib.sha256(selected).hexdigest() == e["sha256"]
                    print(f"    cached firmware.swu {key}: expected length={e['size']}; exact SHA-256 match={match}")
                    if args.extract_verified_to:
                        if not match:
                            raise ValueError(f"Refusing to extract nonmatching immutable component {key}")
                        dest_dir = args.extract_verified_to.expanduser().resolve()
                        if not dest_dir.is_dir():
                            raise ValueError("Private extraction directory must already exist")
                        if (dest_dir / ".git").exists():
                            raise ValueError("Refusing extraction into a Git repository")
                        suffix = ".squashfs" if key == "rootfs" else ".img"
                        target = dest_dir / ("v851se-stock-" + key + suffix)
                        with target.open("xb") as out:
                            out.write(selected)
                        print(f"    extracted verified {key} to private destination")
            if v["name"] == "recovery":
                length = be32(payload, 12)
                recorded = be32(payload, 24)
                valid = zlib.crc32(payload[64:64+length]) == recorded
                print(f"    embedded U-Boot legacy image data CRC valid={valid}; image length={length+64}")
            if v["name"] == "rootfs":
                used = struct.unpack_from("<Q",payload,40)[0]
                print(f"    SquashFS bytes_used={used}; compression-id={struct.unpack_from('<H',payload,20)[0]}")
    print("Offline inspection completed. Immutable images, if requested, were written only to the supplied private directory; nothing was uploaded.")

if __name__ == "__main__":
    main()
