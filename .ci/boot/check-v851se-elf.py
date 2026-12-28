#!/usr/bin/env python3
"""Check linked V851SE U-Boot/SPL ELF load segments against DDR/SRAM limits.

Calls external GNU readelf rather than implementing another ELF parser.  Works
on local non-published build products and synthetic unit-test headers.  Cannot
prove runtime relocation, decompression, hardware DRAM or BootROM behavior.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH_ROOTS = {
    'main': 'v851-main', 'fel': 'v851-fel',
    'staging': 'v851-staging', 'staging-proper': 'v851-staging-proper',
}
DRAM_START, DRAM_END = 0x40000000, 0x44000000
# Pre-relocation SPL/FEL firmware FIT window (U-Boot proper links at 0x42000000).
# Post-relocation catplay_ab_boot reads Linux FIT slots into [0x42000000, 0x43000000).
FIT_STAGE_START, FIT_STAGE_END = 0x41000000, 0x42000000
POST_RELOC_AB_FIT_ARENA_START, POST_RELOC_AB_FIT_ARENA_END = 0x42000000, 0x43000000


def config_num(config: str, name: str) -> int:
    match = re.search(rf'^CONFIG_{re.escape(name)}=(0[xX][0-9A-Fa-f]+|[0-9]+)$',
                      config, re.MULTILINE)
    if not match:
        raise ValueError(f'missing CONFIG_{name} in actual resolved config')
    return int(match[1], 0)


def program_headers(elf_header: str, program_headers_text: str) -> tuple[int, list[tuple[int, int, int, int]]]:
    """Parse only ELF class/machine/entry and readelf PT_LOAD descriptors."""
    if not re.search(r'^\s*Class:\s+ELF32\s*$', elf_header, re.MULTILINE):
        raise ValueError('requires 32-bit ELF')
    if not re.search(r'^\s*Machine:\s+ARM\s*$', elf_header, re.MULTILINE):
        raise ValueError('requires ARM machine ELF')
    if not re.search(r'^\s*Data:\s+2.s complement, little endian\s*$', elf_header, re.MULTILINE):
        raise ValueError('requires little-endian ARM ELF')
    if not re.search(r'^\s*Type:\s+EXEC\s+', elf_header, re.MULTILINE):
        raise ValueError('requires linked EXEC ELF, not relocatable objects')
    match = re.search(r'Entry point\s+0x([0-9A-Fa-f]+)', program_headers_text)
    if not match:
        raise ValueError('missing ELF entry point')
    entry = int(match[1], 16)
    segments: list[tuple[int, int, int, int]] = []
    for line in program_headers_text.splitlines():
        parts = line.split()
        if not parts or parts[0] != 'LOAD':
            continue
        if len(parts) < 7:
            raise ValueError('truncated ELF PT_LOAD descriptor')
        try:
            _offset, virtual, physical, file_size, mem_size = (
                int(value, 16) for value in parts[1:6]
            )
        except ValueError as exc:
            raise ValueError('invalid ELF PT_LOAD descriptor') from exc
        if not 0 <= file_size <= mem_size or not mem_size:
            raise ValueError('ELF PT_LOAD file length exceeds nonzero memory length')
        if virtual != physical:
            raise ValueError('ELF VMA/LMA differ: no approved runtime relocator model')
        if physical > 0xffffffff or mem_size > 0x100000000 - physical:
            raise ValueError('ELF PT_LOAD address wraps 32-bit physical address')
        segments.append((physical, physical + mem_size, file_size, mem_size))
    if not segments:
        raise ValueError('no executable ELF load segments')
    for i, (start, end, _, _) in enumerate(segments):
        for other_start, other_end, _, _ in segments[i + 1:]:
            if max(start, other_start) < min(end, other_end):
                raise ValueError('overlapping ELF load segments')
    return entry, segments


def validate(elf_header: str, program_headers_text: str, config: str,
             *, variant: str, kind: str) -> dict[str, object]:
    if variant not in CONFIG_PATH_ROOTS:
        raise ValueError('unknown V851SE linker variant')
    if kind not in ('spl', 'u-boot'):
        raise ValueError('invalid ELF kind')
    if (kind == 'spl' and variant == 'staging-proper') or (
        kind == 'u-boot' and variant not in ('main', 'staging-proper')
    ):
        raise ValueError('ELF kind does not match build variant')
    entry, segments = program_headers(elf_header, program_headers_text)
    output = {'elf_contract': 'PASS (linked ELF physical bounds only)',
              'variant': variant, 'kind': kind, 'entry': hex(entry),
              'load_segments': len(segments),
              'runtime_dram_verified': False, 'flashable': False}
    if kind == 'spl':
        sram_start = 0x20000 if variant == 'main' else 0x28000
        sram_limit = config_num(config, 'EGON_MAX_SIZE')
        expected_limit = 0x1e000 if variant == 'main' else 0x18000
        if sram_limit != expected_limit:
            raise ValueError('SPL variant has unexpected SRAM budget')
        expected_entry = config_num(config, 'SPL_TEXT_BASE')
        if entry != sram_start + 96 or entry != expected_entry:
            raise ValueError('SPL entry does not match variant eGON header')
        sram = [s for s in segments if s[0] < DRAM_START]
        dram = [s for s in segments if s[0] >= DRAM_START]
        if len(sram) != 1 or len(dram) != 1:
            raise ValueError('SPL requires exactly one SRAM and one DDR BSS segment')
        if not sram[0][0] == expected_entry or sram[0][1] > sram_start + sram_limit:
            raise ValueError('linked SPL SRAM load exceeds variant ceiling')
        bss_start = config_num(config, 'SPL_BSS_START_ADDR')
        bss_limit = config_num(config, 'SPL_BSS_MAX_SIZE')
        stack_pointer = config_num(config, 'SPL_STACK_R_ADDR')
        if (dram[0][0] != bss_start or dram[0][1] > bss_start + bss_limit
                or dram[0][2] != 0 or not DRAM_START <= dram[0][0]
                or dram[0][1] > DRAM_END):
            raise ValueError('SPL BSS PT_LOAD outside declared DDR BSS window')
        if dram[0][0] <= stack_pointer < dram[0][1]:
            raise ValueError('SPL linked BSS overlaps declared stack pointer')
        output.update({'sram_segment_start': hex(sram[0][0]),
                       'sram_segment_end_exclusive': hex(sram[0][1]),
                       'sram_segment_bytes': sram[0][3],
                       'bss_start': hex(dram[0][0]), 'bss_end_exclusive': hex(dram[0][1]),
                       'linked_bss_bytes': dram[0][3],
                       'sram_budget_bytes': sram_limit})
    else:
        expected_entry = config_num(config, 'TEXT_BASE')
        if entry != expected_entry or entry != 0x42000000:
            raise ValueError('U-Boot linked entry differs from configured 64 MiB plan')
        for start, end, _, _ in segments:
            if not (0x42000000 <= start < end <= DRAM_END):
                raise ValueError('U-Boot PT_LOAD outside 64 MiB DDR / selected text base')
            if max(start, FIT_STAGE_START) < min(end, FIT_STAGE_END):
                raise ValueError('U-Boot PT_LOAD overlaps staged FIT read window')
        if not any(start <= entry < end for start, end, _, _ in segments):
            raise ValueError('U-Boot entry is not in any PT_LOAD segment')
        output.update({'highest_loaded_address_exclusive': hex(max(s[1] for s in segments)),
                       'linked_memory_bytes': sum(s[3] for s in segments)})
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--elf', type=Path, required=True)
    parser.add_argument('--resolved-config', type=Path, required=True)
    parser.add_argument('--variant', required=True, choices=tuple(CONFIG_PATH_ROOTS))
    parser.add_argument('--kind', required=True, choices=('spl', 'u-boot'))
    parser.add_argument('--readelf', default='readelf', help='GNU readelf executable')
    args = parser.parse_args()
    if (args.resolved_config.name != '.config' or
            args.resolved_config.parent.name != CONFIG_PATH_ROOTS[args.variant]):
        parser.error('resolved .config must come from the matching variant build directory')
    if not args.elf.is_file():
        parser.error('real linked ELF file is missing')
    def read(*opts: str) -> str:
        return subprocess.run([args.readelf, *opts, str(args.elf)],
                              check=True, capture_output=True, text=True).stdout
    print(json.dumps(validate(read('-hW'), read('-lW'), args.resolved_config.read_text(),
                              variant=args.variant, kind=args.kind), indent=2))


if __name__ == '__main__':
    main()
