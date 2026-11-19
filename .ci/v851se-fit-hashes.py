#!/usr/bin/env python3
"""Verify real U-Boot FIT payload hash nodes without extracting image binaries.

This checks the FIT file's actual image data (embedded or externally placed),
not signatures/chain-of-trust. Digest checks cannot prove a device boots.
"""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
import struct
import zlib

MACHINE = 'v851se-yunlian'
ROOT = Path(__file__).resolve().parents[1]
DTB = ROOT / 'tools/carlinkit-diag/dtb-summary.py'
MAX_FIT = 32 * 1024 * 1024


def u32(raw: bytes, name: str) -> int:
    if len(raw) != 4:
        raise ValueError(f'FIT {name} must be exactly one 32-bit big-endian cell')
    return struct.unpack('>I', raw)[0]


def extract_payload(blob: bytes, props: dict[str, bytes], dtb_total: int) -> bytes:
    if 'data' in props:
        if any(k in props for k in ('data-position', 'data-offset', 'data-size')):
            raise ValueError('FIT image has ambiguous inline/external payload')
        payload = props['data']
    else:
        if 'data-size' not in props or not any(k in props for k in ('data-position', 'data-offset')):
            raise ValueError('FIT image has no inline or external data')
        size = u32(props['data-size'], 'data-size')
        if 'data-position' in props and 'data-offset' in props:
            raise ValueError('FIT image has ambiguous external payload position')
        if 'data-position' in props:
            offset = u32(props['data-position'], 'data-position')
        elif 'data-offset' in props:
            offset = ((dtb_total + 3) & ~3) + u32(props['data-offset'], 'data-offset')
        else:
            raise ValueError('FIT image has no inline or external data')
        if size > MAX_FIT or offset > len(blob) or size > len(blob) - offset:
            raise ValueError('FIT image external data is missing or beyond file bounds')
        payload = blob[offset:offset + size]
    if not payload or len(payload) > MAX_FIT:
        raise ValueError('FIT image payload empty or exceeds 32 MiB safety cap')
    return payload


def verify(blob: bytes) -> dict:
    if len(blob) > MAX_FIT:
        raise ValueError('FIT exceeds 32 MiB validation cap')
    spec = importlib.util.spec_from_file_location('v851se_fit_dtb_parser', DTB)
    if spec is None or spec.loader is None:
        raise ValueError('missing in-tree bounded FDT parser')
    parser = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(parser)
    nodes = parser.parse_dtb(blob)
    if '/images' not in nodes or '/configurations' not in nodes:
        raise ValueError('not a FIT with /images and /configurations')
    dtb_total = struct.unpack_from('>I', blob, 4)[0]
    image_names = [p for p in nodes if p.startswith('/images/') and p.count('/') == 2]
    configs = [p for p in nodes if p.startswith('/configurations/') and p.count('/') == 2]
    if not image_names or not configs:
        raise ValueError('FIT must contain images and boot configurations')
    result = []
    for path in image_names:
        payload = extract_payload(blob, nodes[path], dtb_total)
        hash_nodes = [p for p in nodes if p.startswith(path + '/hash') and p.count('/') == 3]
        if not hash_nodes:
            raise ValueError(f'FIT image {path} missing required hash node')
        verified = []
        for hash_path in hash_nodes:
            data = nodes[hash_path]
            algo = data.get('algo', b'').rstrip(b'\x00').decode('ascii')
            expected = data.get('value', b'')
            if algo == 'crc32':
                actual = struct.pack('>I', zlib.crc32(payload) & 0xffffffff)
            elif algo in ('sha1', 'sha256', 'sha384', 'sha512'):
                actual = hashlib.new(algo, payload).digest()
            else:
                raise ValueError(f'unsupported FIT image hash algorithm {algo!r}')
            if actual != expected:
                raise ValueError(f'FIT image hash mismatch at {hash_path}: {algo}')
            verified.append(algo)
        result.append({'image': path.removeprefix('/images/'), 'bytes': len(payload),
                       'sha256': hashlib.sha256(payload).hexdigest(), 'hash_algorithms': verified})
    return {'status': 'FIT IMAGE PAYLOAD HASHES VERIFIED (not signed or boot tested)',
            'machine': MACHINE, 'images': result, 'configuration_count': len(configs),
            'hash_node_count': sum(len(i['hash_algorithms']) for i in result),
            'fit_signature_verified': False, 'not_flashable': True}
