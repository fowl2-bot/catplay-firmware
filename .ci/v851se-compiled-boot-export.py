#!/usr/bin/env python3
"""Validate private compiled U-Boot eGON/FIT and resolved board Kconfig.

The report is JSON only; no SPL/FIT/bootloader bytes are uploaded here.
Passing never establishes physical BootROM compatibility or recovery.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
MACHINE = 'v851se-yunlian'


def select(root: Path) -> dict[str, Path]:
    root = root.resolve(strict=True)
    configs = sorted(root.glob('tmp*/work/**/u-boot/*/build/v851-main/.config'))
    if len(configs) != 1:
        raise ValueError(f'expected one compiled v851-main U-Boot .config; found {len(configs)}')
    files = {'resolved_config': configs[0]}
    for name, relative in (
        ('spl', f'{MACHINE}-u-boot-spl.egon.bin'),
        ('u_boot', f'{MACHINE}-u-boot-proper.bin'),
        ('fit', 'fitImage'),
    ):
        matches = sorted(root.glob(f'tmp*/deploy/images/{MACHINE}/{relative}'))
        if len(matches) != 1:
            raise ValueError(f'expected one compiled {name} artifact; found {len(matches)}')
        files[name] = matches[0]
    for name, path in files.items():
        if not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError(f'missing or escaping compiled boot artifact: {name}')
    return files


def check(root: Path) -> dict:
    files = select(root)
    # Reuse the boot stream's exact reviewers, which enforce eGON checksum,
    # FIT header bounds, memory ranges, NAND ID fail-closed and Kconfig hashes.
    args = [sys.executable, str(ROOT / '.ci/boot/check-v851se-artifacts.py'),
            '--resolved-config', str(files['resolved_config']),
            '--spl', str(files['spl']), '--u-boot', str(files['u_boot']),
            '--fit', str(files['fit'])]
    artifacts = subprocess.run(args, text=True, capture_output=True, check=False)
    if artifacts.returncode:
        raise ValueError('generated eGON/FIT validation failed: ' + artifacts.stderr[-2000:])
    args = [sys.executable, str(ROOT / '.ci/boot/check-v851se-boot.py'),
            '--json', '--resolved-config', str(files['resolved_config'])]
    boot = subprocess.run(args, text=True, capture_output=True, check=False)
    if boot.returncode:
        raise ValueError('generated main U-Boot Kconfig contract failed: ' + boot.stderr[-2000:])
    artifact_details = json.loads(artifacts.stdout)
    source_details = json.loads(boot.stdout)
    fit_spec = importlib.util.spec_from_file_location('v851se_fit_hashes',
        ROOT / '.ci/v851se-fit-hashes.py')
    if fit_spec is None or fit_spec.loader is None:
        raise ValueError('FIT hash verifier missing')
    fit_module = importlib.util.module_from_spec(fit_spec)
    fit_spec.loader.exec_module(fit_module)
    fit_hashes = fit_module.verify(files['fit'].read_bytes())
    if not source_details.get('resolved_config_validated'):
        raise ValueError('boot contract did not validate the compiled main .config')
    return {
        'status': 'VALIDATED COMPILED U-BOOT/FIT — NOT HARDWARE TESTED',
        'machine': MACHINE,
        'artifacts': artifact_details,
        'fit_payload_hashes': fit_hashes,
        'resolved_config': source_details,
        'sources': {name: path.relative_to(root.resolve()).as_posix() for name, path in files.items()},
        'limitations': ['Unknown physical NAND geometry, actual BootROM boot path, FEL and restoration',
                        'Compiled SPL and FIT are NOT a flash-safe firmware release'],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    try:
        report = check(args.root)
    except (OSError, ValueError, AssertionError, KeyError, json.JSONDecodeError) as error:
        report = {'status': 'FAILED COMPILED U-BOOT/FIT CONTRACT', 'machine': MACHINE,
                  'error': str(error), 'not_flashable': True}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
    print(report['status'], file=sys.stderr)
    return 0 if report['status'].startswith('VALIDATED') else 1


if __name__ == '__main__':
    sys.exit(main())
