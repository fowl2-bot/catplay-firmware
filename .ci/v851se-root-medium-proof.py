#!/usr/bin/env python3
"""Source-grounded V851SE root-medium/64 MiB preflight; never infers a flash map.

Only validates build-only assumptions. Physical NAND layout, production FIT,
boot arguments and actual Linux CMA placement require separately verified data.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

DRAM_START = 0x40000000
DRAM_END = 0x44000000
EXPECTED_CMA_MIB = 16
EXPECTED_FDT_LOAD = 0x43000000


class ProofError(ValueError):
    pass


def match_one(text: str, name: str, expression: str) -> str:
    found = re.findall(expression, text, re.M)
    if len(found) != 1:
        raise ProofError(f'{name} missing or ambiguous')
    return found[0]


def source_value(text: str, name: str, expression: str) -> str:
    """Reject later BitBake overrides/append operations, not just changed literals.

    This remains a *source-only* assertion; inherited/layer overrides must also
    be checked against actual pinned `bitbake -e` outputs.
    """
    assignments = re.findall(
        rf'(?m)^\s*{re.escape(name)}(?=[\s:_+?.=\[])[^\n]*?(?:=)', text
    )
    if len(assignments) != 1:
        raise ProofError(f'{name} missing or overridden in local source')
    return match_one(text, name, expression)


def without_dts_comments(text: str) -> str:
    return re.sub(r'/\*.*?\*/|//[^\n]*', '', text, flags=re.S)


def inspect_sources(machine: str, linux_dts: str, boot_dts: str,
                    light_fit: str, persist: str, kernel_config: str) -> dict:
    memory_node = r'\bmemory@40000000\s*\{[^{}]*\breg\s*=\s*<0x40000000\s+0x04000000>\s*;'
    for name, source in [('Linux DT', linux_dts), ('U-Boot DT', boot_dts)]:
        dts = without_dts_comments(source)
        if len(re.findall(r'\bmemory@[0-9a-fA-F]+\s*\{', dts)) != 1 or not re.search(memory_node, dts):
            raise ProofError(f'{name} requires exactly one matching 64 MiB DRAM node')
        if re.search(r'\bpartition@[0-9a-fA-F]+\b|\bfixed-partitions\b', dts):
            raise ProofError(f'{name} introduced an unreviewed NAND partition')
    if re.search(r'\bbootargs\s*=', without_dts_comments(boot_dts)):
        raise ProofError('U-Boot DTS gained unreviewed bootargs')
    linux_live = without_dts_comments(linux_dts)
    if (len(re.findall(r'\bbootargs\s*=', linux_live)) != 1 or
            len(re.findall(r'\bbootargs\s*=\s*C2A_BOOTARGS\s*;', linux_live)) != 1):
        raise ProofError('Linux DTS bootargs no longer sourced uniquely from C2A_BOOTARGS')
    for path in ('machine-boot/fit-erofs-light.conf', 'persist/ubifs.conf'):
        expression = rf'^require\s+conf/system/include/c2a/{re.escape(path)}\s*$'
        if len(re.findall(expression, machine, re.M)) != 1:
            raise ProofError(f'expected active and unique machine format include: {path}')
    if re.search(r'(?m)^\s*(?:require|include)\s+.*flash-(?:nand|nor)\.conf\s*$', machine):
        raise ProofError('reference flash partition machinery imported without review')
    bootargs = source_value(machine, 'C2A_APPEND', r'^C2A_APPEND\s*=\s*"([^"]*)"\s*$')
    if bootargs != 'quiet' or source_value(machine, 'C2A_BOOTARGS',
            r'^C2A_BOOTARGS\s*=\s*"([^"]*)"\s*$') != '${C2A_APPEND}':
        raise ProofError('rootless preflight bootargs changed without root-medium proof')
    if source_value(light_fit, 'INITRAMFS_IMAGE', r'^INITRAMFS_IMAGE\s*=\s*"([^"]*)"\s*$'):
        raise ProofError('FIT now includes a ramdisk; run full 64 MiB payload validation')
    cma = int(source_value(machine, 'C2A_KERNEL_EXTRA_CONFIG[CONFIG_CMA_SIZE_MBYTES]',
                        r'^C2A_KERNEL_EXTRA_CONFIG\[CONFIG_CMA_SIZE_MBYTES\]\s*=\s*"(\d+)"\s*$'))
    if cma != EXPECTED_CMA_MIB:
        raise ProofError('CMA request changed without actual placement/memory review')
    fdt = int(source_value(machine, 'UBOOT_DTB_LOADADDRESS',
                        r'^UBOOT_DTB_LOADADDRESS\s*=\s*"(0x[0-9a-fA-F]+)"\s*$'), 16)
    if fdt != EXPECTED_FDT_LOAD or not DRAM_START <= fdt < DRAM_END:
        raise ProofError('FDT load candidate changed without complete FIT review')
    for key, expected in (
        ('C2A_ROOTFS_FSTYPE', 'ubi'),
        ('UBI_VOLNAME', 'persist'),
        ('UBINIZE_ARGS', '-m 2048 -p 131072 -s 2048'),
        ('MKUBIFS_ARGS', '-m 2048 -e 126976 -c 128 -x zlib'),
    ):
        value = source_value(persist, key, rf'^{key}\s*=\s*"([^"]*)"\s*$')
        if value != expected:
            raise ProofError(f'{key} changed without physical NAND/root-medium review')
    if len(re.findall(r'(?m)^(?:# )?CONFIG_MTD_UBI_BLOCK\b[^\n]*$', kernel_config)) != 1 or not re.search(
            r'(?m)^# CONFIG_MTD_UBI_BLOCK is not set$', kernel_config):
        raise ProofError('UBI block source baseline altered; validate real target Kconfig')
    if len(re.findall(r'(?m)^(?:# )?CONFIG_EROFS_FS\b[^\n]*$', kernel_config)) != 1 or not re.search(
            r'(?m)^CONFIG_EROFS_FS=y$', kernel_config):
        raise ProofError('EROFS source baseline altered; validate real target Kconfig')
    return {
        'status': 'PASS_SOURCE_PRECONDITIONS_NOT_BOOTABLE',
        'dram_start': hex(DRAM_START), 'dram_end_exclusive': hex(DRAM_END),
        'dram_bytes': DRAM_END - DRAM_START,
        'fdt_load_candidate': hex(fdt),
        'fdt_load_offset_mib': (fdt - DRAM_START) // (1024 * 1024),
        'top16_cma_overlap_hypothesis_only': True,
        'cma_requested_mib': cma,
        'maximum_non_cma_memory_mib_if_reservation_succeeds': 64 - cma,
        'actual_cma_base_verified': False,
        'production_fit_placements_verified': False,
        'fit_initramfs_declared': False, 'effective_bootargs_expected': bootargs,
        'standalone_erofs_external_root_mapping_verified': False,
        'ubi_volume_name': 'persist', 'ubi_image_geometry_verified_against_hardware': False,
        'source_kernel_ubi_block_enabled': False,
        'actual_target_kernel_config_verified': False,
        'physical_nand_id_geometry_ecc_oob_verified': False,
        'bootrom_spl_scan_and_recovery_verified': False,
        'rootfs_bootability_verified': False, 'flashable': False,
        'next_proofs': [
            'independent physical SPI-NAND ID/partition/ECC/OOB and safe restore evidence',
            'real target kernel EROFS, MTD/UBI/block and device-node capabilities',
            'matching exact-source FIT and DTB, kernel payload sizes and load/decompression addresses',
            'actual CMA placement and DRAM/SPL/FIT/DTB overlap analysis under 64 MiB',
            'approved mountable external root medium/bootargs or sized bundled recovery ramdisk',
        ],
    }


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', required=True, type=Path)
    args = parser.parse_args()
    try:
        result = inspect_sources(*(
            (root / name).read_text() for name in (
                'meta-sunxi/conf/machine/v851se-yunlian.conf',
                'meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts',
                'meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/sun8i-v851s-yunlian.dts',
                'meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs-light.conf',
                'meta-carplay/conf/system/include/c2a/persist/ubifs.conf',
                'meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig',
            )
        ))
    except (OSError, ProofError) as exc:
        parser.exit(1, f'V851SE root-medium preflight failed: {exc}\n')
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print('V851SE root-medium source assumptions PASS; physical root and flashability NOT VERIFIED')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
