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
import shutil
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


def select_generated(root: Path) -> dict[str, Path]:
    """Require one complete *same-workdir* U-Boot build and deployed board FDT.

    The legacy main-source selector remains independently tested; this gate
    also requires the three alternative SPLs, both proper ELFs and the
    standalone compiled board DTB. Never accept an empty/sstate-only workdir.
    """
    files = select(root)
    base = files['resolved_config'].parent.parent
    for variant in ('main', 'fel', 'staging', 'staging-proper'):
        files[f'{variant}_config'] = base / f'v851-{variant}/.config'
    for variant in ('main', 'fel', 'staging'):
        files[f'{variant}_spl'] = base / f'v851-{variant}/spl/sunxi-spl.bin'
        files[f'{variant}_spl_elf'] = base / f'v851-{variant}/spl/u-boot-spl'
    for variant in ('main', 'staging-proper'):
        files[f'{variant}_proper'] = base / f'v851-{variant}/u-boot.bin'
        files[f'{variant}_proper_elf'] = base / f'v851-{variant}/u-boot'
    dtbs = sorted(root.resolve().glob(f'tmp*/deploy/images/{MACHINE}/devicetree/{MACHINE}.dtb'))
    if len(dtbs) != 1:
        raise ValueError(f'expected one deployed compiled Yunlian DTB, found {len(dtbs)}')
    files['dtb'] = dtbs[0]
    for name, path in files.items():
        if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f'missing or escaping private boot build artifact: {name}')
    return files


def verify_yunlian_rootfs_policy(chain: dict) -> dict:
    """The light FIT has *no* RAM root; external EROFS location is unknown.

    Refuse both a newly smuggled FIT ramdisk and arbitrary root= MTD claims
    until a separately reviewed media map/boot policy is provided. This gate
    establishes a consistent *compile-only* image, never bootability.
    """
    root = chain.get('rootfs_bootargs', {})
    if (root.get('default_fit_ramdisk_declared') is not False or
            root.get('compiled_dtb_root_device_class') != 'not-declared-in-dtb'):
        raise ValueError('unapproved Yunlian FIT rootfs medium or explicit root device')
    if root.get('rootfs_bootability_verified') is not False or root.get('rootfs_storage_location_verified') is not False:
        raise ValueError('unsupported Yunlian rootfs bootability or medium claim')
    return {'rootfs_policy': 'UNMAPPED_EXTERNAL_EROFS_BUILD_ONLY',
            'fit_ramdisk_present': False, 'compiled_dtb_root_declared': False,
            'rootfs_storage_location_verified': False,
            'rootfs_bootability_verified': False,
            'requires_coordinator_media_mapping_review': True}


def check(root: Path, readelf: str | None = None, libfdt: str | None = None) -> dict:
    files = select_generated(root)
    tool = readelf or shutil.which('readelf')
    if not tool:
        raise ValueError('GNU readelf required for every real ARM linked ELF')
    # The new boot-owned gate verifies *all* four resolved configs, five ELF
    # binaries, three eGON images, FIT hashes/decoded memory and exact board
    # FDT equivalence. Do not silently downgrade to main-only/header checks.
    spec = importlib.util.spec_from_file_location('v851se_generated_boot',
        ROOT / '.ci/boot/check-v851se-generated.py')
    if spec is None or spec.loader is None:
        raise ValueError('missing full generated-boot verifier')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    chain = module.validate(files['resolved_config'].parent.parent,
                            files['fit'], files['dtb'], tool, libfdt)
    if not chain.get('generated_component_contract', '').startswith('PASS'):
        raise ValueError('complete compiled boot contract did not pass')
    if chain.get('flashable') is not False:
        raise ValueError('invalid release status in boot contract')
    rootfs_policy = verify_yunlian_rootfs_policy(chain)
    return {
        'status': 'VALIDATED FULL COMPILED U-BOOT/FIT/FDT CHAIN — NOT HARDWARE TESTED',
        'machine': MACHINE,
        'generated_chain': chain,
        'rootfs_policy': rootfs_policy,
        'sources': {name: path.relative_to(root.resolve()).as_posix() for name, path in files.items()},
        'limitations': ['FIT CRCs are unsigned, not authenticated; real BootROM/FEL operation unknown',
                        'No actual runtime RAM/CMA allocation, flash geometry or restoration proof'],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--readelf', help='path to native GNU readelf (must support ARM ELF)')
    parser.add_argument('--libfdt', help='path to native libfdt.so.1')
    args = parser.parse_args()
    try:
        report = check(args.root, args.readelf, args.libfdt)
    except (OSError, ValueError, AssertionError, KeyError,
            subprocess.CalledProcessError, RuntimeError, json.JSONDecodeError) as error:
        # Do not expose the private raw FIT path/bytes or ELF command line in
        # reports; carry only the build-owned contract failure category.
        reason = ('GNU readelf rejected an exported linked ELF'
                  if isinstance(error, subprocess.CalledProcessError)
                  else 'required private artifact missing'
                  if isinstance(error, OSError) else str(error))
        report = {'status': 'FAILED COMPILED U-BOOT/FIT CONTRACT', 'machine': MACHINE,
                  'error': reason, 'not_flashable': True}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
    print(report['status'], file=sys.stderr)
    return 0 if report['status'].startswith('VALIDATED') else 1


if __name__ == '__main__':
    sys.exit(main())
