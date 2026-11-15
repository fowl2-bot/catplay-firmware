#!/usr/bin/env python3
"""Offline evidence extractor for the 3 supplied firmware variants.

Never executes payloads or writes firmware. Only safe header metadata and hashes
are emitted; firmware bytes, embedded credentials and full cmdlines are excluded.
"""
from __future__ import annotations
import argparse
import json
import struct
import zlib
from pathlib import Path
from carlinkit_diag import inspect

OS_NAMES = {5: 'Linux'}
ARCH_NAMES = {2: 'ARM', 5: 'MIPS'}

def parse_boot_header(data: bytes) -> dict | None:
    if data.startswith(b'ANDROID!') and len(data) >= 128:
        try:
            kernel_size, kernel_addr, ramdisk_size, ramdisk_addr, second_size, second_addr, tags_addr, page_size, dt_size, unused = struct.unpack_from('<10I', data, 8)
        except struct.error:
            return None
        board = data[48:64].split(b'\x00', 1)[0].decode('ascii', 'replace')
        return {
            'type': 'Android boot image container (does NOT imply Android OS)',
            'board_name': board, 'page_size': page_size,
            'kernel_size': kernel_size, 'ramdisk_size': ramdisk_size,
            'second_size': second_size, 'dt_size': dt_size,
        }
    if data.startswith(b'\x27\x05\x19\x56') and len(data) >= 64:
        vals = struct.unpack_from('>7I4B32s', data)
        _, hdr_crc, _timestamp, body_size, load, entry, body_crc, os, arch, typ, comp, name = vals
        header = bytearray(data[:64])
        header[4:8] = b'\0' * 4
        return {
            'type': 'U-Boot legacy uImage',
            'header_crc32_matches': zlib.crc32(header) == hdr_crc,
            'payload_crc32_matches': len(data) >= 64 + body_size and zlib.crc32(data[64:64 + body_size]) == body_crc,
            'name': name.split(b'\x00', 1)[0].decode('ascii', 'replace'),
            'size': body_size, 'load_address': f'0x{load:08x}',
            'entry_address': f'0x{entry:08x}',
            'os': OS_NAMES.get(os, f'{os}'),
            'architecture': ARCH_NAMES.get(arch, f'{arch}'),
            'image_type': typ, 'compression_id': comp,
        }
    return None

def evidence(path: Path) -> dict:
    image = inspect(path)
    blob = path.read_bytes()
    result = {
        'source_filename': path.name, 'size': image['size'],
        'sha256': image['sha256'], 'container': image['container'],
        'entries': [],
    }
    for e in image.get('entries', []):
        raw = blob[e['offset']:e['offset'] + e['size']]
        row = {'name': e['name'], 'offset': e['offset'], 'size': e['size'],
               'sha256': e['sha256'], 'magic': e['magic'].get('format')}
        if 'cpio_crc_valid' in e:
            row['cpio_crc_valid'] = e['cpio_crc_valid']
        if 'embedded_md5_matches' in e:
            row['embedded_md5_matches'] = e['embedded_md5_matches']
        boot = parse_boot_header(raw)
        if boot: row['boot_header'] = boot
        if e['name'] == 'sw-description':
            # Only names of sections. Do not expose script content or arbitrary strings.
            whitelisted = ('upgrade_recovery', 'upgrade_kernel', 'upgrade_usr')
            text = raw.decode('utf-8', 'replace')
            row['update_stages_present'] = [step for step in whitelisted if step in text]
            row['recovery_replaced_during_update'] = 'upgrade_recovery' in text and 'filename = "recovery"' in text
        result['entries'].append(row)
    return result

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('images', type=Path, nargs='+')
    ap.add_argument('--output', type=Path)
    args = ap.parse_args()
    result = {'notice': 'Offline static evidence only. Never flash a candidate using this metadata.',
              'images': [evidence(path) for path in args.images]}
    doc = json.dumps(result, indent=2) + '\n'
    if args.output:
        args.output.write_text(doc, encoding='utf8')
        print(f'Saved: {args.output}')
    else:
        print(doc, end='')

if __name__ == '__main__':
    main()
