#!/usr/bin/env python3
"""Offline inspect *generated* V851SE eGON SPL and optional boot artifacts.

Only public/build-local files. No images are flashed, booted, unpacked or
uploaded. Structural checks do not prove BootROM compatibility or recovery.
A load map, if supplied, is caller-supplied metadata, not measured runtime RAM.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import struct

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / 'meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig'
STAMP = 0x5F0A6C39
EGON_HEADER_BYTES = 96  # pinned u-boot/u-boot include/sunxi_image.h boot_file_head
EGON_BRANCH = 0xEA000000 | (EGON_HEADER_BYTES // 4 - 2)
DRAM_START = 0x40000000
DRAM_BYTES = 64 * 1024 * 1024  # minimum declared for compile-only modelling
FDT_MAGIC = 0xD00DFEED


def number(config: str, key: str) -> int:
    match = re.search(rf'^CONFIG_{re.escape(key)}=(0[xX][0-9a-fA-F]+|[0-9]+)$',
                      config, re.MULTILINE)
    assert match, f'missing numeric CONFIG_{key}'
    return int(match[1], 0)


def egon_check(image: bytes, config: str, variant: str = 'main') -> dict[str, int]:
    assert len(image) >= EGON_HEADER_BYTES, 'generated eGON header truncated'
    assert len(image) % 512 == 0, 'generated eGON image length not sector-aligned'
    assert image[4:12] == b'eGON.BT0', 'not an eGON.BT0 image'
    assert struct.unpack_from('<I', image)[0] == EGON_BRANCH, 'not the expected 96-byte ARM eGON branch header'
    assert image[20:23] == b'SPL', 'not a U-Boot SPL eGON header (stock Boot0 not accepted)'
    stored = struct.unpack_from('<I', image, 12)[0]
    length = struct.unpack_from('<I', image, 16)[0]
    assert length == len(image), 'eGON declared length differs from generated artifact'
    assert 0 < length <= number(config, 'EGON_MAX_SIZE'), 'eGON outside configured SRAM size bound'
    assert length <= number(config, 'SPL_MAX_SIZE') + EGON_HEADER_BYTES, (
        'eGON exceeds SPL maximum-size plus 96-byte header'
    )
    words = bytearray(image)
    struct.pack_into('<I', words, 12, STAMP)
    checksum = sum(word[0] for word in struct.iter_unpack('<I', words)) & 0xffffffff
    assert stored == checksum, 'eGON checksum invalid'
    starts = {'main': 0x20000, 'fel': 0x28000, 'staging': 0x28000}
    assert variant in starts, 'unknown V851SE eGON variant'
    sram_start = starts[variant]
    expected_limit = 0x1e000 if variant == 'main' else 0x18000
    assert number(config, 'EGON_MAX_SIZE') == expected_limit, (
        'eGON variant SRAM size differs from compiled build contract'
    )
    assert number(config, 'SPL_TEXT_BASE') == sram_start + EGON_HEADER_BYTES, (
        'eGON variant header and SPL link address disagree'
    )
    assert sram_start + length <= sram_start + number(config, 'EGON_MAX_SIZE'), (
        'SPL executable extends beyond eGON SRAM load area'
    )
    return {'egon_bytes': length, 'egon_header_bytes': EGON_HEADER_BYTES,
            'egon_sram_start': sram_start,
            'egon_sram_end': sram_start + length,
            'egon_sram_budget_bytes': expected_limit,
            'egon_sram_headroom_bytes': expected_limit - length}


def fit_header_check(image: bytes) -> dict[str, int]:
    """Bounded FDT header check only, not FIT signature / payload validation."""
    assert len(image) >= 40, 'FIT/FDT header truncated'
    (magic, size, struct_offset, strings_offset, rsv_offset,
     version, last_comp, _boot_cpu, strings_size, struct_size) = struct.unpack_from('>10I', image)
    assert magic == FDT_MAGIC, 'not an FDT/FIT header'
    assert 40 <= size <= len(image), 'FDT total size outside file'
    assert 16 <= last_comp <= version <= 17, 'FDT version unsupported'
    assert 40 <= rsv_offset < size, 'FDT reserve map outside declared FDT'
    for offset, span, name in ((struct_offset, struct_size, 'structure'),
                               (strings_offset, strings_size, 'strings')):
        assert 40 <= offset <= size and span <= size - offset, f'FDT {name} block outside declared FDT'
    return {'fdt_header_bytes': 40, 'fdt_totalsize': size,
            'fit_images_verified': 0}


def overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return max(a[0], b[0]) < min(a[1], b[1])


def memory_check(config: str, uboot_bytes: int | None, fit_bytes: int | None,
                 load_map: dict | None = None) -> dict[str, object]:
    dram_end = DRAM_START + DRAM_BYTES
    assert number(config, 'SUNXI_MINIMUM_DRAM_MB') == 64, 'RAM floor differs from 64 MiB target'
    stack = number(config, 'SPL_STACK_R_ADDR')
    bss_start = number(config, 'SPL_BSS_START_ADDR')
    bss_end = bss_start + number(config, 'SPL_BSS_MAX_SIZE')
    assert DRAM_START < stack < dram_end, 'SPL stack pointer outside 64 MiB DRAM'
    assert DRAM_START <= bss_start < bss_end <= dram_end, 'SPL BSS outside 64 MiB DRAM'
    assert not bss_start <= stack < bss_end, 'SPL stack pointer collides with BSS'

    text = number(config, 'TEXT_BASE')
    assert DRAM_START <= text < dram_end, 'U-Boot text address outside DRAM'
    budget = number(config, 'SYS_BOOTM_LEN')
    bmatch = re.search(r'^CONFIG_BOOTCOMMAND="bootm (0x[0-9a-fA-F]+)"$', config, re.MULTILINE)
    ab_match = re.search(r'^CONFIG_BOOTCOMMAND="catplay_ab_boot"$', config, re.MULTILINE)
    if ab_match:
        # Post-relocation U-Boot proper (patch 0065) reads fit_a/fit_b into
        # [0x42000000, 0x43000000) after relocating near top of 64 MiB DRAM,
        # keeping relocated initrd/FDT below 0x42000000 clear of kernel BSS
        # and zImage self-relocation. The [0x41000000, 0x42000000) window
        # remains the pre-relocation SPL/FEL firmware FIT window.
        assert 'CONFIG_SUNXI_AB_FIT_BOOT=y' in config.splitlines(), (
            'catplay_ab_boot requires CONFIG_SUNXI_AB_FIT_BOOT=y'
        )
        staging = 0x42000000
        slot_max = number(config, 'SUNXI_AB_BOOT_SLOT_MAX_SIZE')
        assert DRAM_START <= staging and staging + slot_max <= dram_end, (
            'catplay_ab_boot FIT arena outside 64 MiB DRAM'
        )
        assert staging + slot_max <= bss_start, (
            'catplay_ab_boot FIT arena overlaps SPL BSS'
        )
        assert slot_max <= budget, (
            'catplay_ab_boot slot max exceeds SYS_BOOTM_LEN'
        )
        boot_mode = 'catplay_ab_boot_post_reloc'
    elif bmatch:
        staging = int(bmatch[1], 16)
        assert staging >= DRAM_START and staging + budget <= text, (
            'bootm maximum input/decompression budget overlaps U-Boot text'
        )
        boot_mode = 'bootm_pre_reloc'
    else:
        raise AssertionError('unexpected bootm FIT staging command')

    sections: dict[str, tuple[int, int]] = {'spl_bss': (bss_start, bss_end)}
    if uboot_bytes is not None:
        assert 0 < uboot_bytes <= dram_end - text, 'U-Boot body outside 64 MiB DRAM'
        # Pre-relocation U-Boot occupies [text, text + uboot_bytes); in
        # post-relocation catplay_ab_boot mode U-Boot has relocated to top of
        # DRAM before reading the Linux FIT into [0x42000000, 0x43000000).
        if not ab_match:
            sections['u-boot'] = text, text + uboot_bytes
    if fit_bytes is not None:
        max_fit = slot_max if ab_match else budget
        assert 0 < fit_bytes <= max_fit, 'FIT staging exceeds configured slot/bootm budget'
        sections['fit'] = staging, staging + fit_bytes
    if load_map is not None:
        assert set(load_map) == {'kernel', 'fdt', 'initrd'}, (
            'load map must specify kernel, FDT, initrd and no other regions'
        )
        for name, value in load_map.items():
            assert isinstance(value, dict) and set(value) == {'load', 'size'}, f'invalid {name} load map'
            load = value['load']
            size = value['size']
            if isinstance(load, str):
                load = int(load, 0)
            assert isinstance(load, int) and not isinstance(load, bool), f'invalid {name} address'
            assert isinstance(size, int) and not isinstance(size, bool) and size > 0, f'invalid {name} size'
            assert DRAM_START <= load < dram_end and size <= dram_end - load, f'{name} outside 64 MiB DRAM'
            sections[name] = (load, load + size)
    for name, bounds in sections.items():
        assert DRAM_START <= bounds[0] < bounds[1] <= dram_end, f'{name} outside 64 MiB DRAM'
    for index, (name, bounds) in enumerate(sections.items()):
        for other, other_bounds in list(sections.items())[index + 1:]:
            assert not overlap(bounds, other_bounds), f'RAM regions overlap: {name} vs {other}'
    assert all(not (bounds[0] <= stack < bounds[1]) for bounds in sections.values()), (
        'SPL stack pointer falls into a declared load region'
    )
    result_ranges = {name: {'start': hex(a), 'end_exclusive': hex(b)}
                     for name, (a, b) in sections.items()}
    if ab_match and uboot_bytes is not None:
        result_ranges['u-boot_pre_reloc'] = {'start': hex(text), 'end_exclusive': hex(text + uboot_bytes)}
    return {'dram_start': hex(DRAM_START), 'dram_end_exclusive': hex(dram_end),
            'boot_mode': boot_mode,
            'spl_pre_reloc_fit_window': {'start': '0x41000000', 'end_exclusive': '0x42000000'},
            'fit_arena': {'start': hex(staging), 'end_exclusive': hex(staging + (slot_max if ab_match else budget))},
            'spl_stack_pointer': hex(stack),
            'ranges_checked': result_ranges,
            'runtime_load_addresses_proven': False,
            'load_map_source': 'caller-supplied' if load_map else 'not supplied'}


def validate(spl: bytes, config: str, uboot: bytes | None = None,
             fit: bytes | None = None, load_map: dict | None = None,
             variant: str = 'main') -> dict:
    details = egon_check(spl, config, variant)
    if fit is not None:
        details.update(fit_header_check(fit))
    memory = memory_check(config, len(uboot) if uboot is not None else None,
                          len(fit) if fit is not None else None, load_map)
    return {'artifact_contract': 'PASS (file format/ranges only)',
            **details, 'memory': memory,
            'bootrom_execution_verified': False, 'nand_id_geometry_verified': False,
            'fit_image_hashes_verified': False, 'bootable': False, 'flashable': False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spl', type=Path, required=True, help='real generated spl/sunxi-spl.bin')
    parser.add_argument('--u-boot', type=Path, help='real generated u-boot.bin')
    parser.add_argument('--fit', type=Path, help='real generated FIT binary (if present)')
    parser.add_argument('--load-map', type=Path, help='optional caller-supplied build-time JSON placement')
    parser.add_argument('--variant', choices=('main', 'fel', 'staging'), default='main',
                        help='eGON SRAM load variant; non-main requires generated .config')
    parser.add_argument('--resolved-config', type=Path, help='actual matching v851-<variant>/.config')
    opts = parser.parse_args()
    assert opts.variant == 'main' or opts.resolved_config, (
        'FEL/staging require their actual resolved Kconfig (do not use main defconfig)'
    )
    config = CONFIG.read_text() if not opts.resolved_config else opts.resolved_config.read_text()
    if opts.resolved_config:
        expected_parent = 'v851-' + opts.variant
        assert opts.resolved_config.name == '.config' and opts.resolved_config.parent.name == expected_parent, (
            f'resolved config must be from {expected_parent}/.config'
        )
    print(json.dumps(validate(opts.spl.read_bytes(), config,
                              opts.u_boot.read_bytes() if opts.u_boot else None,
                              opts.fit.read_bytes() if opts.fit else None,
                              json.loads(opts.load_map.read_text()) if opts.load_map else None,
                              variant=opts.variant), indent=2))


if __name__ == '__main__':
    main()
