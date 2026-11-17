#!/usr/bin/env python3
"""Offline inventory of V851SE stock Boot0 and U-Boot redundant NAND images.

Reads *only* private ECC-corrected backup files. Does not access devices.
Prints structural facts only: no serials, keys, payload bytes or hashes.
Boot image copy placement is NOT a validated NAND restore procedure.
"""
from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path

BOOT0_SIZE = 1024 * 1024
BOOT0_SLOT = 128 * 1024
UBOOT_SIZE = 3 * 1024 * 1024
UBOOT_SLOT = 1024 * 1024
EGON_MAGIC = b"eGON.BT0"
EGON_CHECKSUM_STAMP = 0x5F0A6C39
UBOOT_MAGIC = b"sunxi-package"


def egon_header_checksum_valid(slot: bytes) -> tuple[bool, int]:
    if slot[4:12] != EGON_MAGIC:
        raise ValueError("Boot0 is missing eGON.BT0 at offset 4")
    if len(slot) != BOOT0_SLOT:
        raise ValueError("Unexpected Boot0 slot length")
    image_length = struct.unpack_from("<I", slot, 16)[0]
    if not (48 <= image_length <= BOOT0_SLOT) or image_length % 4:
        raise ValueError(f"Invalid Boot0 header length {image_length}")
    header_size = struct.unpack_from("<I", slot, 20)[0]
    if header_size != 48:
        raise ValueError(f"Unexpected Boot0 public header size {header_size}")
    stored = struct.unpack_from("<I", slot, 12)[0]
    header = bytearray(slot[:image_length])
    struct.pack_into("<I", header, 12, EGON_CHECKSUM_STAMP)
    calc = sum(word[0] for word in struct.iter_unpack("<I", header)) & 0xFFFFFFFF
    return stored == calc, image_length


def verify(boot0: bytes, uboot: bytes) -> dict:
    if len(boot0) != BOOT0_SIZE or len(uboot) != UBOOT_SIZE:
        raise ValueError("Unexpected MTD bootloader partition size")
    boot0_slots = [
        boot0[start:start + BOOT0_SLOT]
        for start in range(0, BOOT0_SIZE, BOOT0_SLOT)
    ]
    lengths = []
    for idx, slot in enumerate(boot0_slots):
        valid, length = egon_header_checksum_valid(slot)
        if not valid:
            raise ValueError(f"Boot0 copy {idx} fails eGON checksum")
        lengths.append(length)
    if any(slot != boot0_slots[0] for slot in boot0_slots[1:]):
        raise ValueError("Boot0 redundant 128 KiB slots disagree")
    uboot_slots = [
        uboot[start:start + UBOOT_SLOT]
        for start in range(0, UBOOT_SIZE, UBOOT_SLOT)
    ]
    for idx, slot in enumerate(uboot_slots):
        if not slot.startswith(UBOOT_MAGIC):
            raise ValueError(f"U-Boot copy {idx} missing sunxi-package header")
    if any(slot != uboot_slots[0] for slot in uboot_slots[1:]):
        raise ValueError("U-Boot redundant 1 MiB slots disagree")
    if len(set(lengths)) != 1:
        raise ValueError("Boot0 image lengths disagree")
    return {
        "status": "verified-offline",
        "boot0_copy_count": len(boot0_slots),
        "boot0_slot_bytes": BOOT0_SLOT,
        "boot0_image_bytes": lengths[0],
        "boot0_egon_checksums_valid": True,
        "boot0_slots_identical": True,
        "uboot_copy_count": len(uboot_slots),
        "uboot_slot_bytes": UBOOT_SLOT,
        "uboot_copy_magic": "sunxi-package",
        "uboot_slots_identical": True,
        "nand_restore_validated": False,
    }


def selftest() -> None:
    slot = bytearray(b"\xFF" * BOOT0_SLOT)
    slot[:4] = bytes.fromhex("f00000ea")
    slot[4:12] = EGON_MAGIC
    struct.pack_into("<I", slot, 16, 45056)
    struct.pack_into("<I", slot, 20, 48)
    struct.pack_into("<I", slot, 12, EGON_CHECKSUM_STAMP)
    checksum = sum(word[0] for word in
                   struct.iter_unpack("<I", slot[:45056])) & 0xFFFFFFFF
    struct.pack_into("<I", slot, 12, checksum)
    ucopy = UBOOT_MAGIC + b"\x00" * (UBOOT_SLOT - len(UBOOT_MAGIC))
    boot0 = bytes(slot) * 8
    uboot = ucopy * 3
    assert verify(boot0, uboot)["boot0_copy_count"] == 8
    assert verify(boot0, uboot)["uboot_copy_count"] == 3
    try:
        mutated = bytearray(boot0)
        mutated[BOOT0_SLOT + 32] ^= 1
        verify(bytes(mutated), uboot)
    except ValueError:
        pass
    else:
        raise AssertionError("Boot0 mutation not detected")
    try:
        mutated = bytearray(uboot)
        mutated[UBOOT_SLOT + 256] ^= 1
        verify(boot0, bytes(mutated))
    except ValueError:
        pass
    else:
        raise AssertionError("U-Boot mutation not detected")
    print("V851SE redundant bootloader self-test PASS")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boot0", type=Path, help="private Boot0 ECC-corrected MTD image")
    parser.add_argument("--uboot", type=Path, help="private U-Boot ECC-corrected MTD image")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        selftest()
        return
    if not args.boot0 or not args.uboot:
        parser.error("--boot0 and --uboot must be given together")
    print(json.dumps(verify(args.boot0.read_bytes(), args.uboot.read_bytes()), indent=2))


if __name__ == "__main__":
    main()
