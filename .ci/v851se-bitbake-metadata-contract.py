#!/usr/bin/env python3
"""Fail-closed Yunlian *effective BitBake metadata* preflight, no target build.

Accepts private text output from `bitbake -e v851s3-dtb` and
`bitbake -e linux-sunxi`. Never writes or uploads those full environments.
A rootless build-only FIT is not a bootable rootfs; do not infer NAND layout.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys


class ContractError(ValueError):
    pass


VARS = ('C2A_APPEND', 'C2A_BOOTARGS', 'INITRAMFS_IMAGE', 'MACHINE',
        'MACHINEOVERRIDES', 'PREFERRED_PROVIDER_virtual/kernel',
        'LINUX_VERSION', 'C2A_ROOTFS_OFFSET')
ASSIGNMENT = re.compile(r'^([A-Za-z][A-Za-z0-9_:/+.-]*)=(.*)$')


def read_effective(path: Path) -> dict[str, str]:
    if not path.is_file() or path.is_symlink():
        raise ContractError('private BitBake environment missing or symlinked')
    found: dict[str, str] = {}
    with path.open('r', encoding='utf-8') as stream:
        for line in stream:
            match = ASSIGNMENT.match(line.rstrip('\n'))
            if not match or match[1] not in VARS:
                continue
            key, value = match.groups()
            if key in found:
                raise ContractError(f'duplicate final assignment for {key}')
            if len(value) < 2 or value[0] != '"' or value[-1] != '"':
                raise ContractError(f'unexpected nonquoted final assignment for {key}')
            found[key] = value[1:-1]
    return found


def inspect(dtb: dict[str, str], kernel: dict[str, str]) -> dict:
    for name, values in (('DTB', dtb), ('kernel', kernel)):
        for key, required in (('MACHINE', 'v851se-yunlian'),
                              ('C2A_BOOTARGS', 'quiet'), ('C2A_APPEND', 'quiet'),
                              ('INITRAMFS_IMAGE', ''),
                              ('PREFERRED_PROVIDER_virtual/kernel', 'linux-sunxi')):
            if values.get(key) != required:
                raise ContractError(f'{name} effective {key} differs from build-only Yunlian policy')
        overrides = values.get('MACHINEOVERRIDES', '').split(':')
        if not {'armv7ve', 'v851se', 'v851se-yunlian'} <= set(overrides):
            raise ContractError(f'{name} lost ARMv7ve or exact machine override')
        if values.get('C2A_ROOTFS_OFFSET'):
            raise ContractError(f'{name} declares an unreviewed NAND rootfs offset')
        if '${' in values['C2A_BOOTARGS']:
            raise ContractError(f'{name} C2A_BOOTARGS did not expand')
    if kernel.get('LINUX_VERSION') != '7.2.13':
        raise ContractError('unexpected pinned kernel version; ABI unverified')
    return {
        'status': 'PASS_EFFECTIVE_BITBAKE_METADATA_ONLY',
        'machine': 'v851se-yunlian', 'kernel_provider': 'linux-sunxi',
        'kernel_version': '7.2.13', 'machine_override_armv7ve': True,
        'bootargs': 'quiet', 'fit_ramdisk_declared': False,
        'rootfs_storage_location_verified': False, 'rootfs_bootability_verified': False,
        'bitbake_compilation_performed': False, 'flashable': False,
        'limitations': 'No target build, private production FIT, measured NAND, or booted rootfs verified',
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dtb-env', required=True, type=Path)
    parser.add_argument('--kernel-env', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    try:
        result = inspect(read_effective(args.dtb_env), read_effective(args.kernel_env))
    except (OSError, UnicodeError, ContractError) as error:
        # Never echo or serialize full environment values or secret-bearing files.
        print(f'V851SE effective BitBake metadata FAILED: {error}', file=sys.stderr)
        return 1
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print('V851SE effective BitBake metadata PASS (build-only; NOT rootfs bootable)')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
