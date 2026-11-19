#!/usr/bin/env python3
"""Match public, non-opaque V851SE components to a CI text-only build manifest.

The manifest is evidence of producer-reported hashes, not a signature or
reproducible-build proof. FIT/EROFS/UBI/firmware must not be retrieved here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

ALLOWED = {
    'spl': 'v851se-yunlian-u-boot-spl.egon.bin',
    'u-boot': 'v851se-yunlian-u-boot-proper.bin',
    'dtb': 'v851se-yunlian.dtb',
}


def validate(manifest: dict, artifacts: dict[str, bytes],
             expected_sha: str | None = None) -> dict[str, object]:
    if manifest.get('status') != 'BUILD VALIDATED (NOT HARDWARE TESTED)':
        raise ValueError('report did not validate a build')
    if manifest.get('build_exit_code') != 0 or manifest.get('problems') != []:
        raise ValueError('report has build failure or problems')
    provenance = manifest.get('provenance')
    if not isinstance(provenance, dict) or provenance.get('machine') != 'v851se-yunlian':
        raise ValueError('not a V851SE Yunlian build report')
    head = provenance.get('firmware_git_revision')
    if not isinstance(head, str) or len(head) != 40 or any(c not in '0123456789abcdef' for c in head):
        raise ValueError('missing exact firmware source SHA')
    if expected_sha is not None and head != expected_sha:
        raise ValueError('build report source SHA does not match expected revision')
    if not isinstance(manifest.get('artifacts'), list):
        raise ValueError('missing build artifact list')

    verified: list[str] = []
    records = manifest['artifacts']
    for name, data in artifacts.items():
        if name not in ALLOWED:
            raise ValueError('artifact type is not approved for public inspection')
        expected_name = ALLOWED[name]
        exact = [item for item in records if isinstance(item, dict) and
                 isinstance(item.get('path'), str) and
                 item['path'].endswith('/' + expected_name)]
        if len(exact) != 1:
            raise ValueError(f'expected exactly one manifest record for {name}')
        item = exact[0]
        # The board DTB may be in a nested devicetree directory, but no
        # reference-board artifacts or stock dumps may substitute for it.
        if (name == 'dtb' and '/devicetree/' not in item['path']) or (
                name != 'dtb' and '/v851se-yunlian/' not in item['path']):
            raise ValueError(f'wrong {name} artifact provenance path')
        if not isinstance(item.get('bytes'), int) or item['bytes'] <= 0:
            raise ValueError(f'invalid {name} artifact size in manifest')
        if item['bytes'] != len(data):
            raise ValueError(f'build artifact size mismatch for {name}')
        digest = item.get('sha256')
        if not isinstance(digest, str) or len(digest) != 64:
            raise ValueError(f'missing SHA256 for {name}')
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f'build artifact SHA256 mismatch for {name}')
        verified.append(name)

    fit_entries = [entry for entry in records if isinstance(entry, dict) and
                   isinstance(entry.get('path'), str) and
                   entry['path'].endswith('/fitImage')]
    if len(fit_entries) > 1:
        raise ValueError('multiple primary fitImage records in build report')
    if fit_entries:
        item = fit_entries[0]
        if (not isinstance(item.get('bytes'), int) or
                not 0 < item['bytes'] <= 0x1000000):
            raise ValueError('FIT reported size exceeds 16 MiB staging budget')
        sha = item.get('sha256')
        if not isinstance(sha, str) or len(sha) != 64:
            raise ValueError('FIT digest missing from report')
        # C2A's bundled FIT should be the same bytes as the deploy fitImage.
        for alias in records:
            if not isinstance(alias, dict) or not isinstance(alias.get('path'), str):
                continue
            if alias['path'].endswith('/v851se-yunlian.fitImage'):
                if alias.get('bytes') != item['bytes'] or alias.get('sha256') != sha:
                    raise ValueError('FIT copy and deployed fitImage hashes differ')
    return {
        'public_components_match_report': True,
        'verified_public_components': sorted(verified),
        'build_source_revision': head,
        'build_report_lists_fit': len(fit_entries) == 1,
        'fit_manifest_bytes': fit_entries[0]['bytes'] if fit_entries else None,
        'reported_fit_fits_16m_staging': bool(fit_entries),
        'fit_payload_hashes_reverified': False,
        'build_bitwise_reproducibility_verified': False,
        'bootrom_or_hardware_verified': False,
        'flashable': False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--spl', type=Path)
    parser.add_argument('--u-boot', type=Path)
    parser.add_argument('--dtb', type=Path)
    parser.add_argument('--expected-head', metavar='40-CHAR-SHA')
    args = parser.parse_args()
    paths = {'spl': args.spl, 'u-boot': args.u_boot, 'dtb': args.dtb}
    if not any(paths.values()):
        parser.error('provide at least one public component')
    content = {name: path.read_bytes() for name, path in paths.items() if path}
    # Hard-restrict basename so a stock dump or opaque firmware cannot be
    # accidentally claimed to match a similarly named manifest record.
    for name, path in paths.items():
        if path and path.name != ALLOWED[name]:
            parser.error(f'{name} must use exact public component filename')
    result = validate(json.loads(args.manifest.read_text()), content, args.expected_head)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
