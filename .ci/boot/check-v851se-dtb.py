#!/usr/bin/env python3
"""Validate declared Yunlian DRAM in an actual generated DTB, offline.

Reuses upstream libfdt through check-v851se-fit.py; no new FDT parser or
hardware access. Runtime CMA and U-Boot relocation remain unverified.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path

MODULE = Path(__file__).with_name('check-v851se-fit.py')
spec = importlib.util.spec_from_file_location('v851se_fit_libfdt', MODULE)
assert spec and spec.loader
fit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fit)


def cells(data: bytes | None, count: int, label: str) -> int:
    if data is None or len(data) != 4 * count:
        raise ValueError(f'{label} requires exactly {count} 32-bit FDT cells')
    return int.from_bytes(data, 'big')


def verify_dtb(blob: bytes, library: str | None = None) -> dict[str, object]:
    tree = fit.Fdt(blob, library)
    root = tree.path('/')
    compatibles = tree.prop(root, 'compatible') or b''
    if compatibles.split(b'\x00', 1)[0] != b'catplay,v851se-yunlian':
        raise ValueError('DTB compatible is not the experimental Yunlian board')
    address_cells = cells(tree.prop(root, '#address-cells'), 1, 'root address-cells')
    size_cells = cells(tree.prop(root, '#size-cells'), 1, 'root size-cells')
    if address_cells not in (1, 2) or size_cells not in (1, 2):
        raise ValueError('unexpected DRAM cell widths')
    memory_ranges = []
    for node in tree.children(root):
        if tree.prop(node, 'device_type') != b'memory\x00':
            continue
        data = tree.prop(node, 'reg')
        stride = (address_cells + size_cells) * 4
        if data is None or len(data) < stride or len(data) % stride:
            raise ValueError('malformed memory/reg property')
        for i in range(0, len(data), stride):
            addr = int.from_bytes(data[i:i + address_cells * 4], 'big')
            size = int.from_bytes(data[i + address_cells * 4:i + stride], 'big')
            if size <= 0 or addr + size > 1 << 64:
                raise ValueError('invalid DRAM region in DTB')
            memory_ranges.append((addr, size))
    if memory_ranges != [(fit.DRAM_START, fit.DRAM_END - fit.DRAM_START)]:
        raise ValueError('DTB declared memory differs from exact 64 MiB Yunlian model')

    reserved_found = 0
    fixed_reserved_found = 0
    dynamic_reserved = 0
    try:
        reserved = tree.path('/reserved-memory')
    except ValueError:
        reserved = None
    if reserved is not None:
        for node in tree.children(reserved):
            reserved_found += 1
            if tree.prop(node, 'reg') is not None:
                fixed_reserved_found += 1
            if tree.prop(node, 'size') is not None:
                dynamic_reserved += 1
    return {
        'dtb_contract': 'PASS (real FDT / declared 64 MiB)',
        'dtb_bytes': len(blob),
        'declared_dram_start': hex(fit.DRAM_START),
        'declared_dram_end_exclusive': hex(fit.DRAM_END),
        'declared_dram_bytes': fit.DRAM_END - fit.DRAM_START,
        'reserved_memory_nodes': reserved_found,
        'fixed_reserved_memory_nodes': fixed_reserved_found,
        'dynamic_reserved_memory_nodes': dynamic_reserved,
        'kernel_cma_base_verified': False,
        'runtime_ram_size_verified': False,
        'fit_loads_verified': False,
        'bootable': False,
        'flashable': False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dtb', type=Path, required=True, help='real generated board DTB')
    parser.add_argument('--libfdt', help='explicit libfdt.so.1 path when not system-installed')
    args = parser.parse_args()
    print(json.dumps(verify_dtb(args.dtb.read_bytes(), args.libfdt), indent=2))


if __name__ == '__main__':
    main()
