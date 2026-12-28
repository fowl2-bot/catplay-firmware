#!/usr/bin/env python3
"""Verify generated FIT image payload hashes and load ranges offline.

Uses the system's existing libfdt library, not an ad-hoc FDT parser. The FIT
stays local and no payloads, keys, hashes or private image names are printed.
Unsigned hashes detect damage, NOT malicious replacement or ROM bootability.
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import c_char_p, c_int, c_size_t, c_void_p, POINTER
from ctypes.util import find_library
import hashlib
import json
import re
from pathlib import Path
import struct
import zlib

FIT_MAGIC = 0xD00DFEED
DRAM_START, DRAM_END = 0x40000000, 0x44000000
# Pre-relocation SPL/FEL firmware FIT window (U-Boot proper links at 0x42000000).
# Post-relocation catplay_ab_boot reads Linux FIT slots into [0x42000000, 0x43000000)
# with initrd_high/fdt_high=0x42000000; see tools/v851se-nand-preflight v851se-boot-mem-check.
FIT_STAGING_START, FIT_STAGING_END = 0x41000000, 0x42000000
# Real values in v851se_yunlian_defconfig; the active SPL uses these before
# its kernel/U-Boot handoff. The SPL stack grows downward from its pointer,
# with a build-dependent extent, so an exact stack-region proof is unavailable.
SPL_BSS_START, SPL_BSS_END = 0x43e00000, 0x43e80000
SPL_STACK_POINTER = 0x43c00000
SPL_MALLOC_SIMPLE_BYTES = 0x100000  # v851-main/.config: 1 MiB after DDR stack relocation
SPL_MALLOC_START = SPL_STACK_POINTER - SPL_MALLOC_SIMPLE_BYTES
SPL_FALLBACK_FIT_BUFFER = 0x42000000  # weak spl_get_load_buffer() -> CONFIG_TEXT_BASE
CMA_TOP16_HYPOTHESIS = (0x43000000, DRAM_END)
FDT_NOTFOUND = -1


class Fdt:
    """Small ctypes interface to the installed *upstream* libfdt library."""

    def __init__(self, data: bytes, library: str | None = None):
        if len(data) < 40 or struct.unpack_from('>I', data)[0] != FIT_MAGIC:
            raise ValueError('not an FDT/FIT header')
        size = struct.unpack_from('>I', data, 4)[0]
        if not 40 <= size <= len(data):
            raise ValueError('FIT totalsize outside file')
        path = library or find_library('fdt')
        if not path:
            raise RuntimeError('libfdt is required (install libfdt1 or set --libfdt)')
        self.lib = ctypes.CDLL(path)
        self.lib.fdt_check_full.argtypes = [c_void_p, c_size_t]
        self.lib.fdt_check_full.restype = c_int
        self.lib.fdt_path_offset.argtypes = [c_void_p, c_char_p]
        self.lib.fdt_path_offset.restype = c_int
        self.lib.fdt_first_subnode.argtypes = [c_void_p, c_int]
        self.lib.fdt_first_subnode.restype = c_int
        self.lib.fdt_next_subnode.argtypes = [c_void_p, c_int]
        self.lib.fdt_next_subnode.restype = c_int
        self.lib.fdt_get_name.argtypes = [c_void_p, c_int, POINTER(c_int)]
        self.lib.fdt_get_name.restype = c_void_p
        self.lib.fdt_getprop.argtypes = [c_void_p, c_int, c_char_p, POINTER(c_int)]
        self.lib.fdt_getprop.restype = c_void_p
        self._buf = ctypes.create_string_buffer(data)
        self._ptr = c_void_p(ctypes.addressof(self._buf))
        self.data = data
        self.total = size
        code = self.lib.fdt_check_full(self._ptr, size)
        if code < 0:
            raise ValueError(f'libfdt rejects FIT structure (code={code})')

    def path(self, name: str) -> int:
        node = self.lib.fdt_path_offset(self._ptr, name.encode('ascii'))
        if node < 0:
            raise ValueError(f'missing FIT path {name}')
        return node

    def children(self, parent: int):
        node = self.lib.fdt_first_subnode(self._ptr, parent)
        while node >= 0:
            yield node
            node = self.lib.fdt_next_subnode(self._ptr, node)
        if node != FDT_NOTFOUND:
            raise ValueError(f'invalid FIT subnode traversal ({node})')

    def name(self, node: int) -> str:
        length = c_int()
        ptr = self.lib.fdt_get_name(self._ptr, node, ctypes.byref(length))
        if not ptr or length.value <= 0:
            raise ValueError('invalid FIT node name')
        return ctypes.string_at(ptr, length.value).decode('ascii', errors='strict')

    def prop(self, node: int, name: str) -> bytes | None:
        length = c_int()
        ptr = self.lib.fdt_getprop(self._ptr, node, name.encode('ascii'), ctypes.byref(length))
        if not ptr:
            if length.value == FDT_NOTFOUND:
                return None
            raise ValueError(f'invalid FIT property {name} ({length.value})')
        if length.value < 0:
            raise ValueError(f'negative FIT property size {name}')
        return ctypes.string_at(ptr, length.value)


def u32(data: bytes | None, name: str) -> int:
    if data is None or len(data) != 4:
        raise ValueError(f'{name} must be one FDT big-endian u32 cell')
    return struct.unpack('>I', data)[0]


def textprop(value: bytes | None, name: str) -> str:
    if value is None or not value.endswith(b'\x00') or value.count(b'\x00') != 1:
        raise ValueError(f'{name} must be a single NUL-terminated string')
    try:
        return value[:-1].decode('ascii')
    except UnicodeDecodeError as exc:
        raise ValueError(f'{name} is non-ASCII') from exc


def image_bytes(tree: Fdt, node: int) -> bytes:
    embedded = tree.prop(node, 'data')
    pos = tree.prop(node, 'data-position')
    offset = tree.prop(node, 'data-offset')
    external = pos is not None or offset is not None
    if embedded is not None and external or pos is not None and offset is not None:
        raise ValueError('ambiguous embedded/external FIT data')
    if embedded is not None:
        if not embedded:
            raise ValueError('empty FIT image data')
        return embedded
    size = u32(tree.prop(node, 'data-size'), 'data-size')
    if not size:
        raise ValueError('empty FIT external data')
    absolute = (u32(pos, 'data-position') if pos is not None
                else ((tree.total + 3) & ~3) + u32(offset, 'data-offset') if offset is not None
                else None)
    if absolute is None or absolute < tree.total or absolute > len(tree.data) or size > len(tree.data) - absolute:
        raise ValueError('FIT external data exceeds file or overlaps FDT structure')
    return tree.data[absolute:absolute + size]


def fit_configurations(tree: Fdt, images: list[int],
                       config: str) -> dict[str, object]:
    """Validate every config SPL could select, not just its default.

    Pinned U-Boot boot/common_fit.c:fit_find_config_node() checks the
    description of every /configurations child and may select a non-default
    config based on board_fit_config_name_match(). Even an unused bad config
    can abort lookup. Validate references before trusting any FIT image hashes.
    """
    image_names = {tree.name(node) for node in images}
    configs = tree.path('/configurations')
    options = {tree.name(node): node for node in tree.children(configs)}
    if not options:
        raise ValueError('FIT has no configurations')
    default = textprop(tree.prop(configs, 'default'), 'FIT default configuration')
    if default not in options:
        raise ValueError('FIT default configuration does not exist')
    all_refs = 0
    default_refs = 0
    for option, selected in options.items():
        desc = textprop(tree.prop(selected, 'description'),
                        'FIT configuration description')
        if not desc:
            raise ValueError('FIT configuration description must be nonempty')
        seen: set[str] = set()
        fields: set[str] = set()
        for field in ('kernel', 'firmware', 'fdt', 'ramdisk', 'fpga', 'loadables'):
            raw = tree.prop(selected, field)
            if raw is None:
                continue
            if not raw.endswith(b'\x00') or raw.startswith(b'\x00'):
                raise ValueError(f'invalid FIT configuration {field} reference')
            try:
                paths = [value.decode('ascii') for value in raw[:-1].split(b'\x00')]
            except UnicodeDecodeError as exc:
                raise ValueError(f'invalid FIT configuration {field} reference') from exc
            for name in paths:
                if not name or name not in image_names:
                    raise ValueError('FIT configuration references missing image')
                seen.add(name)
            fields.add(field)
        if not ({'firmware', 'loadables'} & fields or
                ('kernel' in fields and 'CONFIG_SPL_OS_BOOT=y' in config.splitlines())):
            raise ValueError('FIT configuration has no bootable firmware/kernel for selected SPL policy')
        all_refs += len(seen)
        if option == default:
            default_refs = len(seen)
    return {'configurations_checked': len(options),
            'all_configuration_refs_checked': all_refs,
            'default_configuration_refs_checked': default_refs,
            'default_configuration_is_only_runtime_candidate': len(options) == 1,
            'runtime_selected_configuration_verified': False}


def loaded_payload_size(tree: Fdt, node: int, payload: bytes,
                        config: str) -> tuple[int, bool]:
    """Conservatively bound each image's *post-decompression* footprint.

    SPL's gzip loader uses CONFIG_SYS_BOOTM_LEN as the destination ceiling.
    Never count just the compressed FIT size as its DRAM load extent. Use
    zlib's bounded incremental inflater to cap output before allocating more
    than that window; this is still a host model, not emulated U-Boot gunzip.
    """
    raw = tree.prop(node, 'compression')
    mode = 'none' if raw is None else textprop(raw, 'image compression')
    if mode == 'none':
        return len(payload), False
    if mode != 'gzip':
        raise ValueError('unsupported FIT image compression in V851SE SPL')
    if 'CONFIG_SPL_GZIP=y' not in config.splitlines():
        raise ValueError('gzip FIT image but SPL gzip is disabled')
    ceiling_match = re.search(r'^CONFIG_SYS_BOOTM_LEN=(0x[0-9a-fA-F]+|[0-9]+)$',
                              config, flags=re.MULTILINE)
    if not ceiling_match:
        raise ValueError('missing SPL gunzip output ceiling')
    ceiling = int(ceiling_match[1], 0)
    if not 0 < ceiling <= 0x1000000:
        raise ValueError('SPL gunzip output ceiling outside reviewed 16 MiB model')
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        output = inflater.decompress(payload, ceiling + 1)
        if len(output) > ceiling:
            raise ValueError('decompressed FIT image exceeds SPL bootm ceiling')
        output += inflater.flush(ceiling + 1 - len(output))
    except zlib.error as exc:
        raise ValueError('invalid compressed FIT payload') from exc
    if len(output) > ceiling:
        raise ValueError('decompressed FIT image exceeds SPL bootm ceiling')
    if not inflater.eof or inflater.unused_data or inflater.unconsumed_tail:
        raise ValueError('incomplete or trailing gzip FIT payload')
    if not output:
        raise ValueError('empty decompressed FIT image')
    return len(output), True


def memory_ranges(tree: Fdt, image_nodes: list[tuple[int, bytes]],
                  config: str) -> dict[str, object]:
    # FIT payload load addresses are a *build-time requirement*, not a proof
    # that the running SPL U-Boot/kernel will use/retain these ranges.
    # U-Boot SPL load_simple_fit() stages compressed *input* at the
    # aligned CONFIG_SYS_LOAD_ADDR, known from the generated V851SE main
    # config as 0x42000000. A compressed image cannot safely overlap its
    # own decompressed destination. Other-image temporal overlap needs a
    # runtime load-order model, which this offline checker does not claim.
    gzip_scratch = 0x42000000
    scratch_match = re.search(r'^CONFIG_SYS_LOAD_ADDR=(0x[0-9a-fA-F]+|[0-9]+)$',
                              config, re.MULTILINE)
    if scratch_match and int(scratch_match[1], 0) != gzip_scratch:
        raise ValueError('unreviewed gzip scratch placement in resolved SPL config')
    # The weak FIT header allocator tries malloc_cache_aligned(), then
    # spl_get_load_buffer(0, size) at CONFIG_TEXT_BASE. With 1 MiB malloc
    # this fallback is mandatory for >1 MiB header/FDT. It is not proven
    # that any smaller allocation succeeds, and the fallback may overlap
    # loaded images. These are source/link model checks, not a live heap trace.
    for key, expected in (('SPL_STACK_R_MALLOC_SIMPLE_LEN', SPL_MALLOC_SIMPLE_BYTES),
                          ('TEXT_BASE', SPL_FALLBACK_FIT_BUFFER)):
        match = re.search(rf'^CONFIG_{key}=(0x[0-9a-fA-F]+|[0-9]+)$',
                          config, re.MULTILINE)
        if match and int(match[1], 0) != expected:
            raise ValueError(f'unreviewed V851SE malloc/FIT fallback address for CONFIG_{key}')
    if '# CONFIG_SPL_SYS_MALLOC_SIMPLE is not set' in config.splitlines():
        raise ValueError('SPL malloc model changed from simple allocator')
    fallback_required_by_size = tree.total > SPL_MALLOC_SIMPLE_BYTES
    observed: list[tuple[int, int]] = []
    # Text-only source-derived memory evidence for the kernel's separate
    # Image/System.map/CMA validator; never include FIT node names, payload
    # bytes, SHA digests or opaque vendor firmware in this report.
    placements: list[dict[str, object]] = []
    entries = 0
    potential_cma_top_overlap = 0
    gzip_images = 0
    expanded_total = 0
    for node, payload in image_nodes:
        size, compressed = loaded_payload_size(tree, node, payload, config)
        if compressed:
            gzip_images += 1
            expanded_total += size
        raw_load = tree.prop(node, 'load')
        if raw_load is None:
            continue  # auto-placed FDTs need linker/runtime evidence elsewhere
        if len(raw_load) not in (4, 8):
            raise ValueError('FIT load address must be one or two FDT cells')
        start = int.from_bytes(raw_load, 'big')
        if compressed and max(start, gzip_scratch) < min(
            start + size, gzip_scratch + len(payload)
        ):
            raise ValueError('gzip scratch input overlaps its decompressed destination')
        if not DRAM_START <= start < DRAM_END or size > DRAM_END - start:
            raise ValueError('FIT load range exceeds minimum 64 MiB DRAM')
        if max(start, FIT_STAGING_START) < min(start + size, FIT_STAGING_END):
            raise ValueError('FIT loaded payload overlaps staged FIT / decompression window')
        if max(start, SPL_MALLOC_START) < min(start + size, SPL_STACK_POINTER):
            raise ValueError('FIT payload overlaps active 1 MiB SPL malloc arena')
        if (fallback_required_by_size and
                max(start, SPL_FALLBACK_FIT_BUFFER) < min(
                    start + size, SPL_FALLBACK_FIT_BUFFER + tree.total)):
            raise ValueError('FIT header fallback buffer overlaps image load range')
        if max(start, SPL_BSS_START) < min(start + size, SPL_BSS_END):
            raise ValueError('FIT payload overwrites active SPL BSS')
        if start <= SPL_STACK_POINTER < start + size:
            raise ValueError('FIT payload crosses active SPL stack pointer')
        if max(start, CMA_TOP16_HYPOTHESIS[0]) < min(start + size, CMA_TOP16_HYPOTHESIS[1]):
            potential_cma_top_overlap += 1
        for low, high in observed:
            if max(low, start) < min(high, start + size):
                raise ValueError('FIT image load ranges overlap')
        entry_prop = tree.prop(node, 'entry')
        if entry_prop is not None:
            if len(entry_prop) not in (4, 8):
                raise ValueError('FIT entry address is malformed')
            entry = int.from_bytes(entry_prop, 'big')
            if not start <= entry < start + size:
                raise ValueError('FIT entry outside image load range')
            entries += 1
        observed.append((start, start + size))
        type_bytes = tree.prop(node, 'type')
        try:
            kind = textprop(type_bytes, 'FIT image type') if type_bytes else None
        except ValueError:
            kind = None
        # Only role categories, never arbitrary image names/metadata.
        role = kind if kind in ('kernel', 'flat_dt', 'ramdisk', 'firmware') else 'other'
        placements.append({'role': role,
                           'start': hex(start), 'end_exclusive': hex(start + size),
                           'load_bytes': size, 'stored_bytes': len(payload),
                           'compression': 'gzip' if compressed else 'none'})
    return {'explicit_load_placements': placements,
            'fit_header_bytes': tree.total,
            'fit_header_exceeds_spl_malloc_simple_budget': fallback_required_by_size,
            'spl_malloc_simple_budget_bytes': SPL_MALLOC_SIMPLE_BYTES,
            'spl_malloc_arena_start': hex(SPL_MALLOC_START),
            'spl_malloc_arena_end_exclusive': hex(SPL_STACK_POINTER),
            'fit_header_runtime_allocation_verified': False,
            'gzip_images_decompressed_and_bounded': gzip_images,
            'validated_gzip_expanded_bytes': expanded_total,
            'explicit_load_ranges_checked': len(observed),
            'entry_points_checked': entries,
            'auto_placed_images_not_proven': len(observed) != len(image_nodes),
            'overlap_with_hypothetical_top_16m_cma': potential_cma_top_overlap,
            'actual_cma_placement_verified': False,
            'spl_stack_extent_verified': False}


def verify_fit(data: bytes, config: str, library: str | None = None) -> dict[str, object]:
    if len(data) > 0x1000000:
        raise ValueError('FIT exceeds configured 16 MiB staging budget')
    tree = Fdt(data, library)
    images = tree.path('/images')
    image_nodes = list(tree.children(images))
    if not image_nodes:
        raise ValueError('FIT contains no images')
    checked: list[tuple[int, bytes]] = []
    hashes = 0
    algorithms: set[str] = set()
    for node in image_nodes:
        payload = image_bytes(tree, node)
        # Match U-Boot's fit_image_verify_with_data(): hash nodes begin 'hash'.
        hash_nodes = [child for child in tree.children(node) if tree.name(child).startswith('hash')]
        if not hash_nodes:
            raise ValueError('FIT image missing mandatory hash')
        for hash_node in hash_nodes:
            if tree.prop(hash_node, 'ignore') is not None:
                raise ValueError('ignored FIT image hash is forbidden')
            algo = textprop(tree.prop(hash_node, 'algo'), 'hash algorithm')
            if algo == 'crc32':
                if 'CONFIG_SPL_CRC32=y' not in config.splitlines():
                    raise ValueError('FIT CRC32 cannot be verified by configured SPL')
                actual = struct.pack('>I', zlib.crc32(payload))
            elif algo == 'sha256':
                if 'CONFIG_SPL_SHA256=y' not in config.splitlines():
                    raise ValueError('FIT SHA256 is unsupported by configured SPL')
                actual = hashlib.sha256(payload).digest()
            elif algo == 'sha1':
                if 'CONFIG_SPL_SHA1=y' not in config.splitlines():
                    raise ValueError('FIT SHA1 is unsupported by configured SPL')
                actual = hashlib.sha1(payload).digest()
            else:
                raise ValueError('unknown or unsupported FIT hash algorithm')
            if tree.prop(hash_node, 'value') != actual:
                raise ValueError('FIT payload hash mismatch')
            algorithms.add(algo)
            hashes += 1
        checked.append((node, payload))
    # This is the default configuration, not a guarantee that the runtime
    # board/SPL compatible selector chooses it.
    references = fit_configurations(tree, image_nodes, config)
    memory = memory_ranges(tree, checked, config)
    return {'fit_contract': 'PASS (libfdt and all payload hashes)',
            'fit_bytes': len(data), 'fdt_bytes': tree.total,
            'image_count': len(checked), 'hash_count': hashes,
            'algorithms': sorted(algorithms), 'memory': memory,
            'configuration': references,
            'signed_or_authenticated': False,
            'bootrom_or_spl_execution_verified': False, 'flashable': False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fit', type=Path, required=True, help='local generated FIT; never uploaded')
    parser.add_argument('--resolved-config', type=Path, help='actual v851-main/.config')
    parser.add_argument('--libfdt', help='explicit installed libfdt.so.1 path')
    args = parser.parse_args()
    base = Path(__file__).resolve().parents[2]
    if args.resolved_config:
        if args.resolved_config.name != '.config' or args.resolved_config.parent.name != 'v851-main':
            parser.error('resolved .config must come from v851-main/.config')
        config = args.resolved_config.read_text()
    else:
        config = (base / 'meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig').read_text()
    print(json.dumps(verify_fit(args.fit.read_bytes(), config, args.libfdt), indent=2))


if __name__ == '__main__':
    main()
