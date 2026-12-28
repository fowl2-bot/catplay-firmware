#!/usr/bin/env python3
"""Source-grounded V851SE candidate boot-layout preflight; never proves boot.

Cross-checks the sources that must agree on the candidate root medium:

* the kernel DTS SPI-NAND partition table (the only runtime MTD map),
* the SPL SPI-NAND read window (where the FIT is actually read from),
* the machine bootargs and UBI geometry overrides,
* the kernel features the root/persist path needs.

Every geometry value is parsed from those sources; this script does not carry
its own board flash defaults. Exit zero means only that the sources are
mutually consistent. Physical NAND ID/geometry/ECC/OOB, BootROM scanning,
real boot, CMA placement and recovery remain unverified, and no image is
flashable.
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

# Canonical F35SQA001G 6-partition layout: (label, bytes, read_only), in MTD order.
EXPECTED_PARTITIONS = (
    ('boot0', 0x00100000, True),
    ('uboot', 0x00300000, True),
    ('secure_storage', 0x00100000, True),
    ('fit_a', 0x01000000, False),
    ('fit_b', 0x01000000, False),
    ('persist', 0x05b00000, False),
)
PERSIST_BEB_PER_1024 = 20   # CONFIG_MTD_UBI_BEB_LIMIT in v851s_defconfig
UBI_LAYOUT_PEBS = 2        # one layout volume with two copies
MIN_PERSIST_LEBS = 64      # capacity floor for persistent state
# Historical full-image CI text manifest value (not derivable from source and
# not proof of the current FIT): used only to show the read window has headroom.
PRIOR_OBSERVED_FIT_BYTES = 3733855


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


def dts_node(text: str, name: str) -> str:
    """Body of one board-DT override; nested children end indented, not at column 0."""
    match = re.search(rf'&{re.escape(name)}\s*\{{(.*?)\n\}};',
                      without_dts_comments(text), re.S)
    if match is None:
        raise ProofError(f'board DT node &{name} missing')
    return match.group(1)


def uboot_values(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith('CONFIG_') and '=' in line:
            key, value = line.split('=', 1)
            if key in result:
                raise ProofError(f'duplicate U-Boot key {key}')
            result[key] = value
    return result


def number(values: dict[str, str], name: str) -> int:
    try:
        return int(values[f'CONFIG_{name}'], 0)
    except (KeyError, ValueError) as exc:
        raise ProofError(f'missing or non-numeric CONFIG_{name}') from exc


def nand_geometry(values: dict[str, str]) -> dict[str, int]:
    page = number(values, 'SPL_SUNXI_SPI_NAND_PAGE_SIZE')
    oob = number(values, 'SPL_SUNXI_SPI_NAND_OOB_SIZE')
    per_block = number(values, 'SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK')
    page_count = number(values, 'SPL_SUNXI_SPI_NAND_PAGE_COUNT')
    erase = page * per_block
    total = page * page_count
    if not 0 < oob < page or per_block <= 2 or total <= 0:
        raise ProofError('implausible SPI-NAND geometry')
    return {'page_size': page, 'oob_size': oob, 'erase_bytes': erase,
            'pages_per_block': per_block, 'page_count': page_count,
            'total_bytes': total}


def parse_partitions(dts_text: str, name: str = 'Linux DT') -> list[dict[str, object]]:
    dts = without_dts_comments(dts_text)
    if len(re.findall(r'\bfixed-partitions\b', dts)) != 1:
        raise ProofError(f'{name} requires exactly one fixed-partitions node')
    nodes = re.findall(r'\b[a-z0-9_]+@([0-9a-fA-F]+)\s*\{([^{}]*)\}', dts)
    part_nodes = [n for n in nodes if re.search(r'\blabel\s*=', n[1])]
    if len(part_nodes) != len(EXPECTED_PARTITIONS):
        raise ProofError(f'{name} partition count differs from F35SQA001G 6-partition layout')
    partitions = []
    for address, body in part_nodes:
        labels = re.findall(r'\blabel\s*=\s*"([^"]+)"\s*;', body)
        regs = re.findall(r'\breg\s*=\s*<\s*(0x[0-9a-fA-F]+)\s+(0x[0-9a-fA-F]+)\s*>\s*;', body)
        if len(labels) != 1 or len(regs) != 1:
            raise ProofError(f'{name} partition needs exactly one label and two-cell reg')
        offset, size = (int(regs[0][0], 16), int(regs[0][1], 16))
        if int(address, 16) != offset:
            raise ProofError(f'{name} partition node address disagrees with reg: {labels[0]}')
        if not size:
            raise ProofError(f'zero-sized {name} partition: {labels[0]}')
        partitions.append({'label': labels[0], 'offset': offset, 'size': size,
                           'read_only': re.search(r'\bread-only\s*;', body) is not None})
    labels = [partition['label'] for partition in partitions]
    if tuple(labels) != tuple(label for label, _, _ in EXPECTED_PARTITIONS):
        raise ProofError(f'{name} partition labels/order differ: {labels}')
    if len(set(labels)) != len(labels):
        raise ProofError(f'duplicate {name} partition label')
    expected_offset = 0
    for partition, (_, expected_size, expected_ro) in zip(partitions, EXPECTED_PARTITIONS):
        if partition['offset'] != expected_offset:
            raise ProofError(f'{name} partition is not contiguous: {partition["label"]}')
        if partition['size'] != expected_size:
            raise ProofError(f'{name} partition size differs: {partition["label"]}')
        if partition['read_only'] != expected_ro:
            raise ProofError(f'unexpected read-only flag in {name}: {partition["label"]}')
        expected_offset += expected_size
    return partitions


def require_config(text: str, name: str, value: str | None) -> None:
    set_lines = re.findall(rf'(?m)^CONFIG_{re.escape(name)}=.*$', text)
    unset_lines = re.findall(rf'(?m)^# CONFIG_{re.escape(name)} is not set$', text)
    if value is None:
        if set_lines or len(unset_lines) != 1:
            raise ProofError(f'kernel config must disable CONFIG_{name} exactly once')
    elif set_lines != [f'CONFIG_{name}={value}'] or unset_lines:
        raise ProofError(f'kernel config must set CONFIG_{name}={value} exactly once')


def kernel_options(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    tokens = text.split()
    index = 0
    while index < len(tokens):
        key = tokens[index]
        if not key.startswith('-') or len(key) != 2:
            raise ProofError(f'unsupported option form: {key}')
        if index + 1 >= len(tokens) or tokens[index + 1].startswith('-'):
            raise ProofError(f'option {key} requires a value')
        if key[1] in result:
            raise ProofError(f'duplicate option {key}')
        result[key[1]] = tokens[index + 1]
        index += 2
    return result


def inspect_sources(machine: str, linux_dts: str, boot_dts: str,
                    light_fit: str, persist: str, kernel_config: str,
                    uboot_config: str) -> dict:
    values = uboot_values(uboot_config)
    nand = nand_geometry(values)
    erase = nand['erase_bytes']
    page = nand['page_size']

    memory_node = r'\bmemory@40000000\s*\{[^{}]*\breg\s*=\s*<0x40000000\s+0x04000000>\s*;'
    for name, source in [('Linux DT', linux_dts), ('U-Boot DT', boot_dts)]:
        dts = without_dts_comments(source)
        if len(re.findall(r'\bmemory@[0-9a-fA-F]+\s*\{', dts)) != 1 or not re.search(memory_node, dts):
            raise ProofError(f'{name} requires exactly one matching 64 MiB DRAM node')
    boot_dts_live = without_dts_comments(boot_dts)
    if re.search(r'\bbootargs\s*=', boot_dts_live):
        raise ProofError('U-Boot DTS gained unreviewed bootargs')

    partitions = parse_partitions(linux_dts, 'Linux DT')
    uboot_partitions = parse_partitions(boot_dts, 'U-Boot DT')
    if partitions != uboot_partitions:
        raise ProofError('U-Boot DT and Linux DT partition tables diverge')
    if partitions[0]['offset'] != 0:
        raise ProofError('first partition must start at NAND offset zero')
    if partitions[-1]['offset'] + partitions[-1]['size'] != nand['total_bytes']:
        raise ProofError('partition map must cover declared 128 MiB NAND exactly')
    for partition in partitions:
        if partition['offset'] % erase or partition['size'] % erase:
            raise ProofError(f'partition is not erase-block aligned: {partition["label"]}')
    index = {partition['label']: number for number, partition in enumerate(partitions)}
    uboot = partitions[index['uboot']]
    first = number(values, 'SPL_SUNXI_SPI_NAND_FIRST_BLOCK')
    count = number(values, 'SPL_SUNXI_SPI_NAND_BLOCK_COUNT')
    if uboot['offset'] != first * erase or uboot['size'] != count * erase:
        raise ProofError('SPL read window differs from the U-Boot FIT slot (must preserve secure_storage)')

    linux_live = without_dts_comments(linux_dts)
    if (len(re.findall(r'\bbootargs\s*=', linux_live)) != 1 or
            len(re.findall(r'\bbootargs\s*=\s*C2A_BOOTARGS\s*;', linux_live)) != 1):
        raise ProofError('Linux DTS bootargs no longer sourced uniquely from C2A_BOOTARGS')

    for path in ('machine-boot/fit-erofs.conf', 'persist/ubifs.conf'):
        expression = rf'^require\s+conf/system/include/c2a/{re.escape(path)}\s*$'
        if len(re.findall(expression, machine, re.M)) != 1:
            raise ProofError(f'expected active and unique machine format include: {path}')
    if re.search(r'(?m)^\s*(?:require|include)\s+.*flash-(?:nand|nor)\.conf\s*$', machine):
        raise ProofError('reference flash partition machinery imported without review')

    bootargs = source_value(machine, 'C2A_APPEND', r'^C2A_APPEND\s*=\s*"([^"]*)"\s*$')
    if source_value(machine, 'C2A_BOOTARGS', r'^C2A_BOOTARGS\s*=\s*"([^"]*)"\s*$') != '${C2A_APPEND}':
        raise ProofError('C2A_BOOTARGS must remain exactly C2A_APPEND')
    tokens = bootargs.split()
    roots = [token for token in tokens if token.startswith('root=')]
    fstypes = [token for token in tokens if token.startswith('rootfstype=')]
    expected_root = '/dev/initrd'
    if roots != [f'root={expected_root}'] or fstypes != ['rootfstype=erofs']:
        raise ProofError(f'bootargs must name one {expected_root} erofs root (never mtd2/secure_storage)')
    if 'ro' not in tokens or 'rw' in tokens or any(token.startswith(('ubi', 'mtdblock')) for token in tokens):
        raise ProofError('bootargs must be a read-only initrd EROFS root policy')
    consoles = [token for token in tokens if token.startswith('console=')]
    if consoles != ['console=ttyS0,115200']:
        raise ProofError('bootargs must name exactly the UART0 ttyS0 console')
    uart_overrides = sorted(re.findall(r'&(uart\d+)\s*\{', without_dts_comments(linux_dts)))
    if uart_overrides != ['uart0', 'uart2']:
        raise ProofError('board DT must override exactly UART0 (console) and UART2 (BT)')
    uart0 = dts_node(linux_dts, 'uart0')
    if 'status = "okay";' not in uart0 or 'pinctrl-0 = <&uart0_ph9_pins>;' not in uart0:
        raise ProofError('UART0 console must be enabled on the PH9/PH10 pins')
    uart2 = dts_node(linux_dts, 'uart2')
    if 'status = "okay";' not in uart2 or 'compatible = "aic,aic-bt";' not in uart2:
        raise ProofError('UART2 must stay the enabled Bluetooth serdev UART')
    machine_live = re.sub(r'(?m)^[ \t]*#.*$', '', machine)
    if re.search(r'(?m)^\s*INITRAMFS_IMAGE(?=[\s:_+?.=\[])', machine_live):
        raise ProofError('machine overrides INITRAMFS_IMAGE outside fit-erofs policy')

    cma = int(source_value(machine, 'C2A_KERNEL_EXTRA_CONFIG[CONFIG_CMA_SIZE_MBYTES]',
                           r'^C2A_KERNEL_EXTRA_CONFIG\[CONFIG_CMA_SIZE_MBYTES\]\s*=\s*"(\d+)"\s*$'))
    if cma != EXPECTED_CMA_MIB:
        raise ProofError('CMA request changed without actual placement/memory review')
    fdt = int(source_value(machine, 'UBOOT_DTB_LOADADDRESS',
                           r'^UBOOT_DTB_LOADADDRESS\s*=\s*"(0x[0-9a-fA-F]+)"\s*$'), 16)
    if fdt != EXPECTED_FDT_LOAD or not DRAM_START <= fdt < DRAM_END:
        raise ProofError('FDT load candidate changed without complete FIT review')

    # UBI geometry: F35SQA001G 2048 B page / 128 KiB PEB / 91 MiB 'persist' (mtd5).
    base_ubinize = source_value(persist, 'UBINIZE_ARGS', r'^UBINIZE_ARGS\s*=\s*"([^"]*)"\s*$')
    ubinize = kernel_options(source_value(machine, 'UBINIZE_ARGS',
                                         r'^UBINIZE_ARGS\s*=\s*"([^"]*)"\s*$'))
    mkubifs = kernel_options(source_value(machine, 'MKUBIFS_ARGS',
                                         r'^MKUBIFS_ARGS\s*=\s*"([^"]*)"\s*$'))
    if not base_ubinize:
        raise ProofError('shared persist include lost its baseline UBINIZE_ARGS')
    volume_name = source_value(persist, 'UBI_VOLNAME', r'^UBI_VOLNAME\s*=\s*"([^"]*)"\s*$')
    if volume_name != 'persist':
        raise ProofError('persist UBI volume name must stay "persist" for boot_persist')
    persist_pebs = partitions[index['persist']]['size'] // erase
    if int(ubinize.get('m', 0)) != page or int(ubinize.get('p', 0)) != erase:
        raise ProofError('UBINIZE geometry differs from the F35SQA001G NAND geometry')
    if int(ubinize.get('s', 0)) != page:
        raise ProofError('UBINIZE sub-page size must equal the MTD page size')
    leb_size = erase - 2 * page
    if int(mkubifs.get('m', 0)) != page or int(mkubifs.get('e', 0)) != leb_size:
        raise ProofError('MKUBIFS geometry differs from PEB minus two header pages')
    bad_block_max = persist_pebs * PERSIST_BEB_PER_1024 // 1024
    usable_pebs = persist_pebs - bad_block_max - UBI_LAYOUT_PEBS
    if usable_pebs < MIN_PERSIST_LEBS:
        raise ProofError('ubi partition has insufficient usable PEBs')
    if int(mkubifs.get('c', 0)) > persist_pebs:
        raise ProofError('MKUBIFS maximum LEB count exceeds the ubi partition')

    for name, value in (('MTD_SPI_NAND', 'y'), ('MTD_UBI', 'y'),
                        ('UBIFS_FS', 'y'), ('EROFS_FS', 'y'),
                        ('MTD_BLOCK_BBT_RO', 'y'), ('MTD_OF_PARTS', 'y')):
        require_config(kernel_config, name, value)
    require_config(kernel_config, 'MTD_UBI_BLOCK', None)

    return {
        'status': 'PASS_SOURCE_F35SQA001G_LAYOUT_OFFLINE_ONLY',
        'dram_start': hex(DRAM_START), 'dram_end_exclusive': hex(DRAM_END),
        'dram_bytes': DRAM_END - DRAM_START,
        'fdt_load_candidate': hex(fdt),
        'fdt_load_offset_mib': (fdt - DRAM_START) // (1024 * 1024),
        'top16_cma_overlap_hypothesis_only': True,
        'cma_requested_mib': cma,
        'maximum_non_cma_memory_mib_if_reservation_succeeds': 64 - cma,
        'actual_cma_base_verified': False,
        'nand': nand,
        'partitions': partitions,
        'root': {'device': expected_root, 'partition': 'fit_a/fit_b',
                 'fstype': 'erofs', 'read_only': True},
        'fit': {'partition': 'uboot',
                'read_offset_bytes': first * erase,
                'read_window_bytes': count * erase,
                'prior_observed_fit_bytes': PRIOR_OBSERVED_FIT_BYTES},
        'ubi': {'partition': 'persist', 'page_size': page, 'peb_size': erase,
                'pebs': persist_pebs, 'bad_block_max': bad_block_max,
                'layout_overhead_pebs': UBI_LAYOUT_PEBS, 'usable_pebs': usable_pebs,
                'leb_size': leb_size, 'max_leb_count': int(mkubifs.get('c', 0)),
                'min_required_lebs': MIN_PERSIST_LEBS},
        'fit_initramfs_declared': True,
        'effective_bootargs': bootargs,
        'console': {'device': 'ttyS0', 'uart': 'uart0', 'pins': 'PH9/PH10',
                    'bt_uart': 'uart2', 'bt_uart_is_console': False,
                    'usb_gadget_console_proven': False},
        'ubi_volume_name': volume_name,
        'ubi_image_geometry_verified_against_hardware': False,
        'source_kernel_ubi_block_enabled': False,
        'actual_target_kernel_config_verified': False,
        'physical_nand_id_geometry_ecc_oob_verified': False,
        'bootrom_spl_scan_and_recovery_verified': False,
        'production_fit_placements_verified': False,
        'rootfs_bootability_verified': False, 'flashable': False,
        'next_proofs': [
            'independent physical SPI-NAND ID/partition/ECC/OOB and safe restore evidence',
            'real target kernel EROFS, MTD/UBI/block and device-node capabilities',
            'matching exact-source FIT and DTB, kernel payload sizes and load/decompression addresses',
            'actual CMA placement and DRAM/SPL/FIT/DTB overlap analysis under 64 MiB',
            'measured EROFS rootfs and FIT sizes against their partition/read-window budgets',
            'a booted candidate on hardware with a verified restore path',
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
                'meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs.conf',
                'meta-carplay/conf/system/include/c2a/persist/ubifs.conf',
                'meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig',
                'meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig',
            )
        ))
    except (OSError, ProofError) as exc:
        parser.exit(1, f'V851SE root-medium preflight failed: {exc}\n')
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print('V851SE root-medium candidate layout PASS; physical root and flashability NOT VERIFIED')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
