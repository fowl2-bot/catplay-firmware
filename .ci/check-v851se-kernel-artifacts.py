#!/usr/bin/env python3
"""Fail-closed V851SE *actual* kernel/DT build evidence inspection.

Run on nonprivate Yocto `virtual/kernel v851s3-dtb` build outputs. Reuses
check-v851se-kernel-dtb.py to inspect the compiled board FDT. A pass proves
that these files satisfy a narrow build contract, NOT that the image boots,
fits alongside a real FIT/initrd, has working peripherals or is flash-safe.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import itertools
from pathlib import Path
import re
import runpy
import struct

BASE = 0x40000000
SIZE = 0x04000000
ENTRY = 0x40008000
FDT_LOAD = 0x43000000
END = BASE + SIZE
CMA_SIZE = 16 * 1024 * 1024  # provisional; resolved config check below

REQUIRED = {
    'ARCH_SUNXI': 'y',
    'ARM': 'y',
    # These describe the *actual target compiler*, not only ARM Kconfig options.
    # GCC-based host-only olddefconfig would otherwise pass all board features
    # while silently dropping the required LLVM full-LTO kernel build policy.
    'CC_IS_CLANG': 'y',
    'AS_IS_LLVM': 'y',
    'LD_IS_LLD': 'y',
    'LTO': 'y',
    'LTO_CLANG': 'y',
    'LTO_CLANG_FULL': 'y',
    'LOCALVERSION': '"-c2a"',  # match CatPlay gadget-module release/ABI
    'CPU_V7': 'y',
    'ARM_THUMB': 'y',
    'AEABI': 'y',
    'VFP': 'y',
    'VFPv3': 'y',
    'NEON': 'y',
    'I2C_GPIO': 'y',
    'I2C_MV64XXX': 'y',
    'I2C_CHARDEV': 'y',
    'SERIAL_8250_DW': 'y',
    'MMC': 'y',
    'MMC_SUNXI': 'y',
    'PWRSEQ_SIMPLE': 'y',
    'REGULATOR_FIXED_VOLTAGE': 'y',
    'CFG80211': 'y',
    'BT_HCIUART': 'm',
    'BT_HCIUART_AIC': 'y',
    'BT_HCIUART_SERDEV': 'y',
    'BT_HCIUART_H4': 'y',
    'SPI_SUN6I': 'y',
    'MTD_SPI_NAND': 'y',
    'MTD_UBI': 'y',
    'USB_MUSB_HDRC': 'y',
    'SYSFS': 'y',
    'DEVTMPFS': 'y',
    'DEVTMPFS_MOUNT': 'y',
    'EROFS_FS': 'y',
    'IPV6': 'y',
    'USB_MUSB_SUNXI': 'y',
    'USB_GADGET': 'y',
    'USB_CONFIGFS': 'y',
    'USB_CONFIGFS_ACM': 'y',
    'USB_CONFIGFS_NCM': 'y',
    'USB_F_ACM': 'y',
    'USB_F_NCM': 'y',
    'USB_ROLE_SWITCH': 'y',
    'USB_PHY': 'y',
    'PHY_SUN4I_USB': 'y',
    'USB_MUSB_DUAL_ROLE': 'y',
    'MUSB_PIO_ONLY': 'y',  # current unverified throughput limitation
    'CONFIGFS_FS': 'y',
    'DMA_SUN6I': 'y',
    'CMA': 'y',
    'CMA_SIZE_SEL_MBYTES': 'y',
    'CMA_SIZE_MBYTES': '16',
    'CRYPTO_DEV_SUN8I_CE': 'y',
    'CRYPTO_DEV_SUN8I_CE_TRNG': 'y',
    'CRYPTO_AES': 'y',
    'CRYPTO_CTR': 'y',
    'CRYPTO_USER_API_SKCIPHER': 'y',
}


def require(condition: bool, detail: str) -> None:
    if not condition:
        raise AssertionError(detail)


def check_config(source: str) -> None:
    found: dict[str, str | None] = {}
    for line in source.splitlines():
        enabled = re.fullmatch(r'(CONFIG_[A-Za-z0-9_]+)=(.+)', line)
        disabled = re.fullmatch(r'# (CONFIG_[A-Za-z0-9_]+) is not set', line)
        if enabled or disabled:
            name = (enabled or disabled).group(1).removeprefix('CONFIG_')
            require(name not in found, f'duplicate CONFIG_{name} in resolved .config')
            found[name] = enabled.group(2) if enabled else None
    for name, expected in REQUIRED.items():
        require(found.get(name) == expected,
                f'resolved CONFIG_{name} is {found.get(name)!r}, expected {expected!r}')
    require(found.get('USB_DWC2') != 'y',
            'Board expects the MUSB USB controller, not DWC2')


def mapped_symbols(source: str) -> dict[str, int]:
    result = {}
    for line in source.splitlines():
        match = re.fullmatch(r'([0-9a-fA-F]{8,16})\s+[a-zA-Z]\s+([\w.$]+)', line)
        if match and match.group(2) in ('_text', '_stext', '__bss_start', '__bss_stop', '__bss_end', '_end'):
            name = match.group(2)
            require(name not in result, f'duplicate kernel symbol {name}')
            result[name] = int(match.group(1), 16)
    return result


def check_image(image: Path, map_text: str) -> tuple[int, int, int]:
    require(image.is_file() and image.stat().st_size > 0, 'Missing/empty uncompressed ARM Image')
    with image.open('rb') as f:
        header = f.read(0x28)
    require(len(header) == 0x28,
            'Image too short for ARM32 raw/compressed header validation')
    require(header[:4] != b'\x7fELF' and not header.startswith(b'\x1f\x8b\x08')
            and header[:4] != b'\xd0\x0d\xfe\xed',
            'Expected raw ARM Image, not ELF, gzip or FIT/FDT')
    # ARM zImage is a self-extracting executable, not gzip at byte zero. Pinned
    # Linux arch/arm/boot/compressed/head.S places `_magic_sig` at offset 0x24
    # and compressed/vmlinux.lds.S sets it to 0x016f2818. Accidentally passing
    # deploy/zImage here would give a false physical Image/BSS footprint.
    require(struct.unpack_from('<I', header, 0x24)[0] != 0x016f2818,
            'Expected uncompressed ARM Image; supplied ARM32 zImage header')
    symbols = mapped_symbols(map_text)
    # ARM's linker puts _text in .head.text and _stext in the later .text
    # section. The raw Image starts at _text and includes the entry code.
    image_text = symbols.get('_text')
    code_text = symbols.get('_stext')
    bss_start = symbols.get('__bss_start')
    bss_stop = symbols.get('__bss_stop', symbols.get('__bss_end'))
    mapped_end = symbols.get('_end', bss_stop)
    require(image_text is not None and bss_start is not None and bss_stop is not None,
            'System.map needs _text, __bss_start and __bss_stop (or __bss_end)')
    if '__bss_stop' in symbols and '__bss_end' in symbols:
        require(symbols['__bss_stop'] == symbols['__bss_end'],
                'conflicting System.map aliases __bss_stop and __bss_end')
    require(image_text <= bss_start <= bss_stop <= mapped_end,
            'System.map section symbols are not in expected ARM link order')
    if code_text is not None:
        require(image_text <= code_text < bss_start,
                'System.map _stext falls outside the ARM text and data span')
    require(mapped_end - image_text < SIZE,
            'Kernel linked image plus BSS exceeds physical 64 MiB DRAM')
    image_end = ENTRY + image.stat().st_size
    mapped_bss_start = ENTRY + (bss_start - image_text)
    require(image_end <= mapped_bss_start,
            f'Uncompressed Image payload ends {image_end:#x} after System.map BSS start '
            f'{mapped_bss_start:#x}; verify Image/System.map are from the same kernel build')
    mapped_bss_end = ENTRY + (bss_stop - image_text)
    mapped_kernel_end = ENTRY + (mapped_end - image_text)
    footprint_end = max(image_end, mapped_bss_end, mapped_kernel_end)
    require(ENTRY >= BASE and footprint_end <= FDT_LOAD,
            f'Kernel Image/BSS crosses provisional FDT address: end {footprint_end:#x}, DTB {FDT_LOAD:#x}')
    return image_end, mapped_bss_end, footprint_end


def check_placement(image_end: int, footprint_end: int, dtb_size: int,
                    extra_regions: tuple[tuple[str, int, int], ...] = ()) -> dict[str, str | int | bool]:
    """Validate *supplied* physical ranges; CMA's location is unknown.

    FIT, initrd, staging and hardware DMA buffer positions MUST be supplied
    from actual build metadata to be checked. Do not infer them from the
    bootloader's NAND/flash map or from the Linux .config.
    """
    require(footprint_end >= image_end >= ENTRY, 'Invalid kernel memory footprint')
    regions = [('kernel-image-and-linked-sections', ENTRY, footprint_end),
               ('fdt', FDT_LOAD, FDT_LOAD + dtb_size), *extra_regions]
    # Two FDT mechanisms may record an identical static carveout. Normalize
    # this redundancy but never collapse overlapping *different* ranges.
    explicit = set()
    unique = []
    for region in regions:
        name, begin, end = region
        # A bootloader may put the *loaded DTB itself* in the FDT header's
        # /memreserve/ map. It is already counted as the named FDT region;
        # an exact duplicate does not consume another set of physical bytes.
        # Only the exact loaded FDT location can be coalesced, never a
        # partial overlap or a different /reserved-memory firmware carveout.
        if name.startswith('fdt-reserve-') and (begin, end) == (FDT_LOAD, FDT_LOAD + dtb_size):
            continue
        if name.startswith(('fdt-reserve-', 'reserved-memory:')):
            if (begin, end) in explicit:
                continue
            explicit.add((begin, end))
        unique.append(region)
    regions = unique
    names = set()
    for name, begin, end in regions:
        require(name not in names, f'Duplicate memory region name: {name}')
        names.add(name)
        require(BASE <= begin < end <= END,
                f'{name} physical range {begin:#x}..{end:#x} outside 64 MiB RAM')
    for (first, a, b), (second, c, d) in itertools.combinations(regions, 2):
        require(b <= c or d <= a,
                f'{first} {a:#x}..{b:#x} overlaps {second} {c:#x}..{d:#x}')

    # Compute only an *optimistic* contiguous-gap upper bound. CMA may need
    # more stringent alignment and Linux's memblock allocator has allocations
    # invisible to this build-time checker, so a large gap is not sufficient
    # evidence that a real CMA reservation succeeds.
    gaps = []
    previous_end = BASE
    for _, begin, end in sorted(regions, key=lambda x: x[1]):
        if begin > previous_end:
            gaps.append((previous_end, begin))
        previous_end = max(previous_end, end)
    if previous_end < END:
        gaps.append((previous_end, END))
    longest_gap = max((end - begin for begin, end in gaps), default=0)
    # The normal arm32 CMA pool has no fixed physical base. This range is a
    # candidate if Linux allocates it at the top of 64 MiB RAM; report the
    # conflict, but do NOT claim a real allocator overlap or a boot failure.
    candidate_start = END - CMA_SIZE
    candidate_overlap = FDT_LOAD < END and FDT_LOAD + dtb_size > candidate_start
    known_fixed = sum(end - begin for _, begin, end in regions)
    budget = SIZE - known_fixed - CMA_SIZE
    return {
        'physical_ram_bytes': SIZE,
        'nominal_cma_bytes': CMA_SIZE,
        'upper_16m_cma_candidate_start': f'{candidate_start:#x}',
        'cma_top_candidate_fdt_overlap_possible': candidate_overlap,
        'longest_unreserved_contiguous_ddr_bytes': longest_gap,
        'optimistic_16m_cma_contiguous_gap_exists': longest_gap >= CMA_SIZE,
        'known_fixed_region_bytes': known_fixed,
        'illustrative_budget_excluding_unmodelled_allocations': budget,
        'supplied_extra_region_count': len(extra_regions),
    }


def parse_extra_region(argument: str) -> tuple[str, int, int]:
    """Parse name@physical_address+size supplied by boot/integration.

    For example `--region fit@0x41000000+0x400000`. The caller must know
    that the region is actually loaded at that address before using it.
    """
    match = re.fullmatch(r'([a-z][a-z0-9_-]{0,40})@(0x[0-9a-fA-F]+)\+(0x[0-9a-fA-F]+)', argument)
    require(match is not None, f'Invalid --region {argument!r}; expected name@0xADDRESS+0xSIZE')
    name, start_text, size_text = match.groups()
    require(name not in ('fdt', 'kernel-image-and-linked-sections'),
            'Reserved region name in --region')
    start, size = int(start_text, 16), int(size_text, 16)
    require(size > 0, 'Memory region size must be positive')
    return name, start, start + size


def fdt_memory_reservations(blob: bytes) -> tuple[tuple[str, int, int], ...]:
    """Return physical DDR overlaps from the FDT header's /memreserve/ map.

    Entries wholly outside the observed RAM window are not treated as DDR
    allocations. A partially intersecting range is rejected as ambiguous.
    Fixed `/reserved-memory` subnodes are inspected separately by
    fdt_reserved_memory_regions(); dynamic allocations remain unplaced.
    """
    require(len(blob) >= 40, 'Truncated FDT header')
    magic, total, off_struct, _off_strings, off_rsv, *_ = struct.unpack_from('>10I', blob)
    require(magic == 0xD00DFEED and 40 <= total <= len(blob),
            'Invalid FDT magic or total-size field')
    require(off_rsv >= 40 and off_rsv % 8 == 0 and off_rsv + 16 <= off_struct <= total,
            'Invalid FDT reserve-map offset or bounds')
    result = []
    # FDT's reserve map is terminated by two zero 64-bit integers. A hard
    # bound also makes truncated/untrusted maps fail quickly.
    for i in range(256):
        pos = off_rsv + 16 * i
        require(pos + 16 <= off_struct, 'Unterminated or overlong FDT reserve map')
        start, size = struct.unpack_from('>QQ', blob, pos)
        if start == 0 and size == 0:
            return tuple(result)
        require(size > 0 and start + size <= (1 << 64),
                'Invalid zero-length or overflowing FDT reserve range')
        end = start + size
        if start < END and BASE < end:
            require(BASE <= start and end <= END,
                    f'FDT reserve range {start:#x}..{end:#x} crosses 64 MiB DRAM boundary')
            result.append((f'fdt-reserve-{i}', start, end))
    raise AssertionError('Excessive FDT memory reservation entries')


def fdt_reserved_memory_regions(nodes: dict[str, dict[str, bytes]]) -> tuple[tuple[tuple[str, int, int], ...], int, int]:
    """Find fixed /reserved-memory/reg areas; quantify unplaced carveouts.

    DT reserved-memory is separate from /memreserve/. A child containing
    `size` but no `reg` asks the kernel to allocate a region dynamically;
    without a running kernel's memblock map its physical location is UNKNOWN.
    Disabled nodes are ignored. This never assumes a dynamic CMA base.
    """
    parent = nodes.get('/reserved-memory')
    if parent is None or parent.get('status', b'okay\0').rstrip(b'\0') == b'disabled':
        return (), 0, 0
    root = nodes.get('/')
    require(root is not None, 'FDT reserved-memory has no root node')

    def one_cell(props: dict[str, bytes], prop: str) -> int:
        raw = props.get(prop, b'')
        require(len(raw) == 4, f'Invalid /reserved-memory {prop} cell count')
        return struct.unpack('>I', raw)[0]

    addr_cells, size_cells = one_cell(parent, '#address-cells'), one_cell(parent, '#size-cells')
    require(1 <= addr_cells <= 2 and 1 <= size_cells <= 2,
            'Unsupported /reserved-memory physical address/size cells')
    require((addr_cells, size_cells) == (one_cell(root, '#address-cells'),
                                        one_cell(root, '#size-cells')),
            '/reserved-memory cells must match root cells')
    require(parent.get('ranges', b'missing') == b'',
            '/reserved-memory must contain an empty ranges mapping')

    regions: list[tuple[str, int, int]] = []
    dynamic_count = 0
    dynamic_bytes = 0  # requested, not physically placed or additional to CMA
    prefix = '/reserved-memory/'
    stride = (addr_cells + size_cells) * 4
    for path, props in nodes.items():
        if not path.startswith(prefix) or '/' in path[len(prefix):]:
            continue
        if props.get('status', b'okay\0').rstrip(b'\0') == b'disabled':
            continue
        raw = props.get('reg')
        if raw is None:
            require('size' in props, f'Unplaced reserved-memory child {path} has neither reg nor size')
            require(len(props['size']) == size_cells * 4,
                    f'Invalid dynamic reserved-memory size in {path}')
            requested = int.from_bytes(props['size'], 'big')
            require(requested > 0,
                    f'Empty dynamic reserved-memory size in {path}')
            require(requested <= SIZE,
                    f'Dynamic reserved-memory {path} exceeds all 64 MiB DRAM')
            value = 1  # absent alignment: no additional restriction modeled
            if 'alignment' in props:
                alignment = props['alignment']
                require(len(alignment) == size_cells * 4,
                        f'Invalid dynamic reserved-memory alignment in {path}')
                value = int.from_bytes(alignment, 'big')
                require(value > 0 and (value & (value - 1)) == 0,
                        f'Invalid non-power-of-two reserved-memory alignment in {path}')
            # alloc-ranges is a list of physical (address,size) tuples in the
            # parent's cell format, not a real allocated region. Validate its
            # shape without inventing a physical base or a CMA reservation.
            if 'alloc-ranges' in props:
                allocations = props['alloc-ranges']
                require(len(allocations) > 0 and len(allocations) % stride == 0,
                        f'Invalid reserved-memory alloc-ranges in {path}')
                feasible = False
                for offset in range(0, len(allocations), stride):
                    start = int.from_bytes(allocations[offset:offset + addr_cells * 4], 'big')
                    length = int.from_bytes(allocations[offset + addr_cells * 4:
                                                         offset + stride], 'big')
                    require(length > 0 and start + length <= (1 << 64),
                            f'Invalid alloc-ranges span in {path}')
                    # A requested region cannot be placed outside the only
                    # physical RAM range declared by this board. Alignment
                    # and constrained windows are *necessary* conditions only:
                    # previously occupied kernel/FDT memory is not modeled.
                    low, high = max(start, BASE), min(start + length, END)
                    aligned_low = (low + value - 1) & -value
                    if aligned_low + requested <= high:
                        feasible = True
                require(feasible,
                        f'Dynamic reserved-memory {path} cannot fit its size and alignment '
                        'inside known 64 MiB DDR alloc-ranges')
            dynamic_count += 1
            dynamic_bytes += requested
            continue
        require(len(raw) > 0 and len(raw) % stride == 0,
                f'Invalid reserved-memory reg cells in {path}')
        for i in range(0, len(raw), stride):
            begin = int.from_bytes(raw[i:i + addr_cells * 4], 'big')
            length = int.from_bytes(raw[i + addr_cells * 4:i + stride], 'big')
            require(length > 0 and begin + length <= (1 << 64),
                    f'Invalid reserved-memory range in {path}')
            end = begin + length
            if begin < END and end > BASE:
                require(BASE <= begin and end <= END,
                        f'Reserved-memory {path} crosses 64 MiB DRAM boundary')
                name = f'reserved-memory:{path[len(prefix):]}:{i // stride}'
                regions.append((name, begin, end))
    return tuple(regions), dynamic_count, dynamic_bytes


def check(config: Path, image: Path, system_map: Path, dtb: Path,
          dtb_validator=None,
          extra_regions: tuple[tuple[str, int, int], ...] = ()) -> dict[str, int | str | bool]:
    for path in (config, image, system_map, dtb):
        require(path.is_file(), f'Missing required kernel/board build artifact: {path}')
    check_config(config.read_text())
    image_end, bss_end, footprint_end = check_image(image, system_map.read_text())
    require(dtb.stat().st_size > 0 and FDT_LOAD + dtb.stat().st_size <= END,
            f'Compiled board DTB does not fit inside 64 MiB RAM at {FDT_LOAD:#x}')
    reservations = ()
    reserved_nodes = ()
    dynamic_nodes = 0
    dynamic_bytes = 0
    if dtb_validator is None:
        # Inspect the header reserve map only for real compiled FDT inputs;
        # the injected test validator intentionally uses synthetic placeholders.
        raw_dtb = dtb.read_bytes()
        reservations = fdt_memory_reservations(raw_dtb)
        board_parser = Path(__file__).resolve().parents[1] / 'tools/carlinkit-diag/dtb-summary.py'
        board_reader = runpy.run_path(str(board_parser))['parse_dtb']
        reserved_nodes, dynamic_nodes, dynamic_bytes = fdt_reserved_memory_regions(board_reader(raw_dtb))
        module_path = Path(__file__).with_name('check-v851se-kernel-dtb.py')
        spec = importlib.util.spec_from_file_location('v851se_compiled_dtb', module_path)
        require(spec is not None and spec.loader is not None, 'Cannot load compiled board DTB validator')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        dtb_validator = module.check
    dtb_validator(dtb)
    placement = check_placement(image_end, footprint_end, dtb.stat().st_size,
                                (*extra_regions, *reservations, *reserved_nodes))
    # FDT-derived entries are reported separately from caller-supplied regions.
    placement['supplied_extra_region_count'] = len(extra_regions)
    return {
        **placement,
        'fdt_memreserve_in_ram_count': len(reservations),
        'fdt_reserved_memory_fixed_in_ram_count': len(reserved_nodes),
        'fdt_reserved_memory_dynamic_unplaced_count': dynamic_nodes,
        'fdt_reserved_memory_dynamic_requested_bytes_unplaced': dynamic_bytes,
        'image_bytes': image.stat().st_size,
        'image_end': f'{image_end:#x}',
        'bss_end': f'{bss_end:#x}',
        'footprint_end': f'{footprint_end:#x}',
        'fdt_load': f'{FDT_LOAD:#x}',
        'dtb_bytes': dtb.stat().st_size,
        'image_sha256': hashlib.sha256(image.read_bytes()).hexdigest(),
        'dtb_sha256': hashlib.sha256(dtb.read_bytes()).hexdigest(),
    }


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('config', 'image', 'system-map', 'dtb'):
        cli.add_argument('--' + name, type=Path, required=True)
    cli.add_argument('--region', action='append', default=[],
                     help='Optional verified placement: fit@0xADDRESS+0xSIZE (repeatable)')
    args = cli.parse_args()
    extra_regions = tuple(parse_extra_region(value) for value in args.region)
    for name, value in check(args.config, args.image, args.system_map, args.dtb,
                             extra_regions=extra_regions).items():
        print(f'{name}={value}')
    print('V851SE real kernel/DT artifact contract: PASS (build-only, not a boot test)')
