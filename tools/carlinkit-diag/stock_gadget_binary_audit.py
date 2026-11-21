#!/usr/bin/env python3
"""Read-only stock Android boot image discriminator; prints no firmware bytes.

Checks a pinned, private boot image for the hardcoded Android device-name
registration and ENOMEM remapping sequence. Requires optional capstone.
"""
import argparse
import hashlib
from pathlib import Path
import struct
import zlib

EXPECTED_BOOT_SHA256 = 'd25a9b16ce32c67cb0d94488bbd5739a8d548baa1f09806d6f9a14f9e81239c7'
EXPECTED_RAW_SHA256 = '1771cbc3f196443a283505f4b3a051ac4ede91893effafa312817a91677972f6'
BASE = 0xc0008000
MAKE = 0xc01c8cd0


def audit(image: bytes) -> dict[str, object]:
    if hashlib.sha256(image).hexdigest() != EXPECTED_BOOT_SHA256:
        raise ValueError('private boot image hash mismatch; refusing inference')
    if image[:8] != b'ANDROID!':
        raise ValueError('not Android boot image')
    payload_size = struct.unpack_from('<I', image, 8)[0]
    payload = image[2048:2048 + payload_size]
    if len(payload) != payload_size:
        raise ValueError('truncated kernel payload')
    gzip_offset = payload.find(b'\x1f\x8b\x08')
    if gzip_offset < 0:
        raise ValueError('kernel gzip stream missing')
    stream = zlib.decompressobj(31)
    raw = stream.decompress(payload[gzip_offset:])
    if not stream.eof or hashlib.sha256(raw).hexdigest() != EXPECTED_RAW_SHA256:
        raise ValueError('uncompressed stock kernel mismatch')
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    insns = {i.address: (i.mnemonic, i.op_str)
             for i in md.disasm(raw[MAKE-BASE:0xc01c8e90-BASE], MAKE)}
    checks = {
        'android0_literal': struct.unpack_from('<I', raw, 0xc01c8f10-BASE)[0]
            == BASE + raw.index(b'android0\0'),
        'literal_loaded': insns.get(0xc01c8e64, ('', ''))[0] == 'ldr',
        'literal_to_stack': insns.get(0xc01c8e66, ('', '')) == ('str', 'r3, [sp]'),
        'device_create_call': insns.get(0xc01c8e6c, ('', '')) == ('bl', '#0xc0165e0a'),
        'error_branch': insns.get(0xc01c8e7c, ('', '')) == ('blt', '#0xc01c8e3a'),
        'errno_12': insns.get(0xc01c8e40, ('', '')) == ('mvn', 'r7, #0xb'),
    }
    if not all(checks.values()):
        raise ValueError('stock gadget code-path signature mismatch: ' +
                         ', '.join(k for k, v in checks.items() if not v))
    return {'verified': True, 'checks': len(checks),
            'stock_linux': b'Linux version 4.9.191' in raw,
            'duplicate_android0_registration_can_map_to_enomem': True}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('private_boot_image', type=Path)
    args = p.parse_args()
    result = audit(args.private_boot_image.read_bytes())
    for k, v in result.items():
        print(f'{k}={v}')


if __name__ == '__main__':
    main()
