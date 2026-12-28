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
        'LINUX_VERSION', 'C2A_ROOTFS_OFFSET', 'C2A_ROOTFS_FSTYPE',
        'UBI_VOLNAME', 'IMAGE_FSTYPES', 'C2A_SYSTEM_IMAGE',
        'C2A_WIC_INITRAMFS_EXT', 'C2A_BUNDLE_ARTIFACTS',
        'C2A_USE_FITIMAGE', 'C2A_FLASH_PARTITIONS', 'C2A_OTA_PARTITIONS')
EXPECTED_BOOTARGS = 'console=ttyS0,115200 root=/dev/initrd rootfstype=erofs ro'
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
                              ('C2A_BOOTARGS', EXPECTED_BOOTARGS),
                              ('C2A_APPEND', EXPECTED_BOOTARGS),
                              ('INITRAMFS_IMAGE', 'c2a-initrd-image'),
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
        'bootargs': EXPECTED_BOOTARGS, 'fit_ramdisk_declared': False,
        'rootfs_storage_location_verified': False, 'rootfs_bootability_verified': False,
        'bitbake_compilation_performed': False, 'flashable': False,
        'limitations': 'No target build, private production FIT, measured NAND, or booted rootfs verified',
    }


def inspect_rootfs_artifacts(system: dict[str, str], initrd: dict[str, str],
                             bundle: dict[str, str], fit: dict[str, str]) -> dict:
    """Check source/effective artifacts, not the existence of deployed images.

    A standalone EROFS file and `persist` UBI volume are insufficient evidence
    for a bootable root device. Refuse a silently activated flash layout.
    """
    if (system.get('C2A_SYSTEM_IMAGE') != 'c2a-system-image' or
            system.get('C2A_ROOTFS_FSTYPE') != 'ubi' or
            system.get('UBI_VOLNAME') != 'persist' or
            'ubi' not in system.get('IMAGE_FSTYPES', '').split()):
        raise ContractError('unexpected system image / UBI persistence type')
    if ('erofs-lz4hc' not in initrd.get('IMAGE_FSTYPES', '').split() or
            initrd.get('INITRAMFS_IMAGE') != 'c2a-initrd-image'):
        raise ContractError('standalone EROFS image contract missing')
    if (fit.get('INITRAMFS_IMAGE') != 'c2a-initrd-image' or
            fit.get('C2A_BOOTARGS') != EXPECTED_BOOTARGS):
        raise ContractError('FIT must declare c2a-initrd-image and verified bootargs')
    if (bundle.get('C2A_USE_FITIMAGE') != '1' or
            bundle.get('C2A_WIC_INITRAMFS_EXT') != 'erofs-lz4hc'):
        raise ContractError('FIT / standalone EROFS bundling contract drift')
    if any(x.get('C2A_FLASH_PARTITIONS') for x in (system, bundle)) or any(
            x.get('C2A_OTA_PARTITIONS') for x in (system, bundle)):
        raise ContractError('unexpected unreviewed NAND flash / OTA partition map')
    artifacts: dict[str, tuple[str, str]] = {}
    for item in bundle.get('C2A_BUNDLE_ARTIFACTS', '').split():
        fields = item.split(',')
        if len(fields) != 3:
            raise ContractError('malformed artifact bundle entry')
        source, name, needed = fields
        if name in artifacts or needed not in ('0', '1'):
            raise ContractError('duplicate or unexpected artifact inclusion flag')
        artifacts[name] = (source, needed)
    for suffix, enabled in (('.fitImage', '1'), ('.initrd.bin', '1'),
                            ('.c2aflash', '0'), ('.c2aota', '0'), ('.wic', '0')):
        matched = [(name, source, required) for name, (source, required) in artifacts.items()
                   if name == 'v851se-yunlian' + suffix]
        if len(matched) != 1 or matched[0][2] != enabled:
            raise ContractError(f'unexpected artifact bundle requirement for {suffix}')
        if suffix == '.initrd.bin' and not matched[0][1].endswith(
                '/c2a-initrd-image-v851se-yunlian.erofs-lz4hc'):
            raise ContractError('standalone EROFS bundle source mismatch')
    return {'status': 'PASS_EFFECTIVE_IMAGE_LAYOUT_ONLY',
            'system_image_type': 'ubi', 'system_ubi_volume_name': 'persist',
            'separate_readonly_image_type': 'erofs-lz4hc',
            'fit_contains_initramfs': False,
            'bundle_requires_separate_erofs': True,
            'flash_image_bundle_enabled': False,
            'external_erofs_partition_map_verified': False,
            'rootfs_storage_location_verified': False,
            'rootfs_bootability_verified': False,
            'target_image_generated': False, 'flashable': False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dtb-env', required=True, type=Path)
    parser.add_argument('--kernel-env', required=True, type=Path)
    parser.add_argument('--report', required=True, type=Path)
    parser.add_argument('--system-env', type=Path)
    parser.add_argument('--initrd-env', type=Path)
    parser.add_argument('--bundle-env', type=Path)
    parser.add_argument('--fit-env', type=Path)
    args = parser.parse_args()
    try:
        result = inspect(read_effective(args.dtb_env), read_effective(args.kernel_env))
        media = (args.system_env, args.initrd_env, args.bundle_env, args.fit_env)
        if any(media):
            if not all(media):
                raise ContractError('all four optional effective image environments are required')
            result['image_layout'] = inspect_rootfs_artifacts(
                read_effective(args.system_env), read_effective(args.initrd_env),
                read_effective(args.bundle_env), read_effective(args.fit_env))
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
