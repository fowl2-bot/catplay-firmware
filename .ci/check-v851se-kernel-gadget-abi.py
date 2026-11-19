#!/usr/bin/env python3
"""Check V851SE CatPlay iAP2 gadget modules from a *real* private Yocto install.

Mirrors the already-developed wireless ABI gate, but for the distinct five
CatPlay USB gadget modules. Never extracts or publishes .ko bytes. Requires
retaining the catplay-g-iphone recipe's install workdir despite rm_work;
bitbake sstate-only completion does not recreate a removed install image.

Output reports file hashes and non-secret ELF/module metadata, NOT proof of
live module insertion, USB enumeration, endpoint availability or MFi pairing.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
from typing import Callable

EXPECTED = frozenset({
    'g_iphone.ko', 'iap2_char.ko', 'iap2_hid.ko',
    'iap2_usb_bulk.ko', 'iap2_scan.ko',
})
MODINFO_LINE = re.compile(r'^\s*\[\s*[0-9a-fA-F]+\]\s+([A-Za-z][A-Za-z0-9_]*)=(.*)$', re.M)


class ModuleAbiError(ValueError):
    pass


def elf32_arm_relocatable(path: Path) -> None:
    """Reject fake/host/ARM64/executable modules before trusting modinfo."""
    with path.open('rb') as stream:
        hdr = stream.read(52)
    if (len(hdr) < 52 or hdr[:4] != b'\x7fELF' or hdr[4] != 1 or
            hdr[5] != 1 or hdr[6] != 1):
        raise ModuleAbiError(f'{path.name}: expected little-endian ELF32 header')
    e_type, e_machine, e_version = struct.unpack_from('<HHI', hdr, 16)
    if (e_type, e_machine, e_version) != (1, 40, 1):
        raise ModuleAbiError(f'{path.name}: expected ARM32 ET_REL kernel module, got '
                             f'type={e_type} machine={e_machine} version={e_version}')


def read_modinfo(path: Path) -> str:
    try:
        proc = subprocess.run(['readelf', '-p', '.modinfo', str(path)],
                              capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise ModuleAbiError('readelf is required for compiled .modinfo verification') from exc
    if proc.returncode:
        raise ModuleAbiError(f'{path.name}: cannot inspect .modinfo: {proc.stderr.strip()}')
    return proc.stdout


def inspect(root: Path, reader: Callable[[Path], str] = read_modinfo,
            expected_kernel: str | None = None) -> dict:
    root = root.resolve()
    if not root.is_dir():
        raise ModuleAbiError(f'BitBake output root missing: {root}')
    found: dict[str, tuple[Path, str]] = {}
    sources: set[Path] = set()
    workdirs = list(root.glob('tmp*/work/*/catplay-g-iphone/*/image'))
    for image_dir in workdirs:
        for path in image_dir.rglob('*.ko'):
            if not path.is_file() or not path.resolve().is_relative_to(root):
                raise ModuleAbiError(f'Module path outside private BitBake root: {path.name}')
            if path.name not in EXPECTED:
                raise ModuleAbiError(f'Unexpected CatPlay USB gadget module: {path.name}')
            if path.name in found:
                raise ModuleAbiError(f'Duplicate gadget module install: {path.name}')
            sources.add(image_dir.resolve())
            relative = path.relative_to(image_dir).parts
            if relative[:1] == ('usr',):
                relative = relative[1:]
            if len(relative) < 4 or relative[:2] != ('lib', 'modules'):
                raise ModuleAbiError(f'{path.name}: installed outside /lib/modules/<kernel>/')
            release = relative[2]
            if not re.fullmatch(r'7\.2\.13(?:[-+._a-zA-Z0-9]*)?', release):
                raise ModuleAbiError(f'{path.name}: unexpected kernel release {release!r}')
            if expected_kernel is not None and release != expected_kernel:
                raise ModuleAbiError(f'{path.name}: installed kernel {release} differs from '
                                     f'kernel.release {expected_kernel}')
            found[path.name] = (path, release)
    # Mixed workdirs (for example partial old and new builds) cannot prove a
    # single coherent kernel/recipe ABI, even if their vermagic happens to match.
    if len(sources) > 1:
        raise ModuleAbiError('Gadget modules originate from multiple BitBake install images')
    if set(found) != EXPECTED:
        hint = ('No catplay-g-iphone install image: check RM_WORK_EXCLUDE for '
                'rm_work and sstate-only task completion' if not workdirs else
                f'Found retained install roots: {len(workdirs)}')
        raise ModuleAbiError(f'Incomplete CatPlay gadget module inventory: '
                             f'missing {sorted(EXPECTED - set(found))}; {hint}')
    rows = []
    vermagic_values = set()
    for name, (path, release) in sorted(found.items()):
        elf32_arm_relocatable(path)
        entries = MODINFO_LINE.findall(reader(path))
        if sum(key == 'vermagic' for key, _ in entries) != 1:
            raise ModuleAbiError(f'{name}: .modinfo must have exactly one vermagic entry')
        fields = dict(entries)
        vermagic = fields.get('vermagic', '').strip()
        if not vermagic or vermagic.split()[0] != release:
            raise ModuleAbiError(f'{name}: .modinfo vermagic {vermagic!r} differs from {release}')
        vermagic_values.add(vermagic)
        rows.append({
            'module': name,
            'installed_kernel': release,
            'vermagic': vermagic,
            'depends': fields.get('depends', ''),
            'bytes': path.stat().st_size,
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
        })
    if len(vermagic_values) != 1:
        raise ModuleAbiError(f'CatPlay gadget modules built against inconsistent ABIs: '
                             f'{sorted(vermagic_values)}')
    return {
        'board': 'v851se-yunlian',
        'not_flashable': True,
        'not_booted': True,
        'provenance': 'real installed kernel ELF .modinfo and ELF32 header only',
        'module_count': len(rows),
        'modules': rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True,
                        help='private BitBake build root containing tmp*/work, not public artifacts')
    parser.add_argument('--kernel-release-file', type=Path,
                        help='build-generated include/config/kernel.release, when available')
    parser.add_argument('--report', type=Path, required=True,
                        help='text-only JSON result; no .ko bytes published')
    args = parser.parse_args()
    try:
        release = args.kernel_release_file.read_text().strip() if args.kernel_release_file else None
        if release is not None and not release:
            raise ModuleAbiError('Empty build-generated kernel.release')
        report = inspect(args.root, expected_kernel=release)
    except (OSError, ModuleAbiError) as exc:
        print(f'Gadget module ABI validation FAILED: {exc}', file=sys.stderr)
        return 1
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, sort_keys=True, indent=2) + '\n')
    print('V851SE CatPlay gadget ABI: 5 ELF32 ARM relocatable modules, '
          'one kernel vermagic; NOT a device/USB proof')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
