#!/usr/bin/env python3
"""Shared geometry, safety guards, write-plan model, device backends and
executor for the Phase-3 F35SQA001G NAND flasher toolkit.

SAFETY INVARIANT (ironclad): the ``secure_storage`` region
0x00400000..0x00500000 (blocks 32..39, ``/dev/mtd2``) is sacred read-only
factory data.  Nothing in this module may ever erase, write or overwrite
it -- regardless of the partition labels, custom addresses or forged plan
objects involved.  The guard is enforced at *four* independent layers:

1. plan build time  (``assert_region_writable`` / ``assert_label_not_sacred``)
2. step span guard  (re-asserted over the true assigned-block span,
                     including bad-block shift)
3. executor time    (``assert_block_writable`` per block, label re-check)
4. device backends  (``erase_block``/``write_page`` refuse sacred blocks)

This tool is strictly offline: it never issues USB, ``jLap``, ``xfel`` or
any other live-hardware command.
"""
from __future__ import annotations

import hashlib
import re
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Geometry -- FORESEE F35SQA001G (soldered, 1 plane)
# ---------------------------------------------------------------------------
PAGE_SIZE = 2048
SPARE_SIZE = 64
PAGES_PER_BLOCK = 64
RAW_STRIDE = PAGE_SIZE + SPARE_SIZE            # 2112
BLOCK_MAIN = PAGE_SIZE * PAGES_PER_BLOCK       # 131072 (128 KiB)
BLOCK_RAW = RAW_STRIDE * PAGES_PER_BLOCK       # 135168
TOTAL_BLOCKS = 1024
DEVICE_MAIN = BLOCK_MAIN * TOTAL_BLOCKS        # 134217728 (128 MiB)
RAW_TOTAL = BLOCK_RAW * TOTAL_BLOCKS           # 138412032
ERASED = 0xFF

# ---------------------------------------------------------------------------
# Sacred secure_storage region -- NEVER TOUCH
# ---------------------------------------------------------------------------
SACRED_LABEL = "secure_storage"
SACRED_START = 0x00400000
SACRED_END = 0x00500000
SACRED_FIRST_BLOCK = 32
SACRED_LAST_BLOCK = 39
SACRED_LABELS = frozenset({"securestorage", "mtd2"})

# ---------------------------------------------------------------------------
# Boot0 strides
# ---------------------------------------------------------------------------
# EMPIRICAL: the stock Boot0 on our unit (45,056 bytes across all 8 copies)
# uses full_page (2048 B/page) stride; brom_1024_per_page failed checksum.
BOOT0_STRIDES = ("full_page", "brom_1024_per_page")
STRIDE_WIDTHS = {"full_page": PAGE_SIZE, "brom_1024_per_page": 1024}


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------
class SecureStorageViolation(RuntimeError):
    """Raised when anything would touch the sacred secure_storage region."""


class PlanError(ValueError):
    """Raised for invalid write plans, files or arguments."""


class PreflightError(RuntimeError):
    """Raised when the device pre-check (geometry/partition table) fails."""


class ReadBackMismatch(RuntimeError):
    """Raised when post-write read-back verification fails."""


class Boot0Error(ValueError):
    """Raised for invalid eGON.BT0 SPL images or packing requests."""


class BackupError(ValueError):
    """Raised for invalid raw NAND backups."""


# ---------------------------------------------------------------------------
# spinand-reader import (read-only dependency)
# ---------------------------------------------------------------------------
_SPINAND_READER_DIR = Path(__file__).resolve().parent.parent / "spinand-reader"
_verify_mod = None


def verify_module():
    """Import and cache ``verify_boot0_raw_layout`` from ../spinand-reader."""
    global _verify_mod
    if _verify_mod is None:
        p = str(_SPINAND_READER_DIR)
        if p not in sys.path:
            sys.path.insert(0, p)
        import verify_boot0_raw_layout as mod  # noqa: E402
        _verify_mod = mod
    return _verify_mod


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def normalize_label(label: str) -> str:
    return re.sub(r"[^0-9a-z]", "", str(label).lower())


def parse_int(value: str) -> int:
    return int(str(value), 0)


def parse_block_spec(spec: str, total_blocks: int = TOTAL_BLOCKS) -> frozenset:
    """Parse '3,7-9,0x20' into a frozenset of block numbers."""
    blocks: set = set()
    for part in str(spec).split(","):
        part = part.strip()
        if not part:
            continue
        match = re.fullmatch(r"(0[xX][0-9a-fA-F]+|[0-9]+)(?:-(0[xX][0-9a-fA-F]+|[0-9]+))?", part)
        if not match:
            raise PlanError(f"invalid block spec near {part!r}")
        first = int(match.group(1), 0)
        last = int(match.group(2), 0) if match.group(2) else first
        if last < first:
            raise PlanError(f"descending block range {part!r}")
        for block in range(first, last + 1):
            if block >= total_blocks:
                raise PlanError(f"block {block} out of range 0..{total_blocks - 1}")
            blocks.add(block)
    return frozenset(blocks)


def sha256_file(path: Path, offset: int = 0, length: Optional[int] = None) -> str:
    size = path.stat().st_size
    if length is None:
        length = size - offset
    if offset < 0 or length < 0 or offset + length > size:
        raise PlanError(f"{path}: cannot hash [{offset}, {offset + length}) of {size} bytes")
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        stream.seek(offset)
        remaining = length
        while remaining:
            chunk = stream.read(min(1 << 20, remaining))
            if not chunk:
                raise PlanError(f"{path}: unexpected EOF")
            digest.update(chunk)
            remaining -= len(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Guards (layer 1)
# ---------------------------------------------------------------------------
def assert_label_not_sacred(label: str) -> None:
    if normalize_label(label) in SACRED_LABELS:
        raise SecureStorageViolation(
            f"REFUSED: partition label {label!r} refers to secure_storage/mtd2, "
            f"the sacred read-only factory region 0x{SACRED_START:08x}..0x{SACRED_END:08x} "
            f"(blocks {SACRED_FIRST_BLOCK}..{SACRED_LAST_BLOCK}); it must never be written")


def assert_block_writable(block: int) -> None:
    """Executor/device-level guard: refuse any operation on blocks 32..39."""
    if SACRED_FIRST_BLOCK <= block <= SACRED_LAST_BLOCK:
        raise SecureStorageViolation(
            f"REFUSED: block {block} is inside the sacred secure_storage range "
            f"{SACRED_FIRST_BLOCK}..{SACRED_LAST_BLOCK} (0x{SACRED_START:08x}..0x{SACRED_END:08x})")


def assert_region_writable(label: str, start: int, size: int) -> None:
    """Plan-level guard over a byte region [start, start+size).

    The sacred name check and the sacred byte-overlap check run FIRST, so
    even a malformed or unaligned request that would touch secure_storage
    (e.g. 0x003F0000..0x00410000) fails as a SecureStorageViolation before
    any geometry validation has a chance to mask it.
    """
    if size <= 0:
        raise PlanError(f"region {label!r}: size must be positive")
    assert_label_not_sacred(label)
    if start < SACRED_END and start + size > SACRED_START:
        raise SecureStorageViolation(
            f"REFUSED: region {label!r} [0x{start:x}, 0x{start + size:x}) overlaps the sacred "
            f"secure_storage region 0x{SACRED_START:08x}..0x{SACRED_END:08x} "
            f"(blocks {SACRED_FIRST_BLOCK}..{SACRED_LAST_BLOCK})")
    if start % BLOCK_MAIN or size % BLOCK_MAIN:
        raise PlanError(
            f"region {label!r}: start/size must be {BLOCK_MAIN}-byte (128 KiB) aligned, "
            f"got start=0x{start:x} size=0x{size:x}")
    if start < 0 or start + size > DEVICE_MAIN:
        raise PlanError(f"region {label!r}: [0x{start:x}, 0x{start + size:x}) exceeds the 128 MiB device")
    first_block = start // BLOCK_MAIN
    last_exclusive = first_block + size // BLOCK_MAIN
    if first_block <= SACRED_LAST_BLOCK and last_exclusive > SACRED_FIRST_BLOCK:
        raise SecureStorageViolation(
            f"REFUSED: region {label!r} covers blocks "
            f"{first_block}..{last_exclusive - 1}, intersecting the sacred "
            f"secure_storage blocks {SACRED_FIRST_BLOCK}..{SACRED_LAST_BLOCK}")


# ---------------------------------------------------------------------------
# Fixed partition table
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Partition:
    label: str
    index: Optional[int]          # /dev/mtdN (None for custom partitions)
    start: int
    size: int
    writable: bool = True
    sacred: bool = False

    @property
    def end(self) -> int:
        return self.start + self.size

    @property
    def first_block(self) -> int:
        return self.start // BLOCK_MAIN

    @property
    def block_count(self) -> int:
        return self.size // BLOCK_MAIN

    @property
    def blocks(self) -> range:
        return range(self.first_block, self.first_block + self.block_count)

    def to_dict(self) -> dict:
        return {"label": self.label, "mtd": self.index, "start": f"0x{self.start:08x}",
                "size": f"0x{self.size:x}", "writable": self.writable, "sacred": self.sacred}


STAGE_N1_PARTITIONS: Tuple[Partition, ...] = (
    Partition("boot0", 0, 0x00000000, 0x00100000),
    Partition("uboot", 1, 0x00100000, 0x00300000),
    Partition("secure_storage", 2, 0x00400000, 0x00100000, writable=False, sacred=True),
    Partition("fit_a", 3, 0x00500000, 0x01000000),
    Partition("fit_b", 4, 0x01500000, 0x01000000),
    Partition("ubi", 5, 0x02500000, 0x05B00000),
)
YOCTO_PARTITIONS: Tuple[Partition, ...] = (
    Partition("boot0", 0, 0x00000000, 0x00100000),
    Partition("uboot", 1, 0x00100000, 0x00300000),
    Partition("secure_storage", 2, 0x00400000, 0x00100000, writable=False, sacred=True),
    Partition("fit_a", 3, 0x00500000, 0x01000000),
    Partition("fit_b", 4, 0x01500000, 0x01000000),
    Partition("persist", 5, 0x02500000, 0x05B00000),
)
LAYOUT_PARTITIONS: Dict[str, Tuple[Partition, ...]] = {
    "stage-n1": STAGE_N1_PARTITIONS,
    "yocto": YOCTO_PARTITIONS,
}
LAYOUT_MTD5_LABEL: Dict[str, str] = {
    "stage-n1": "ubi",
    "yocto": "persist",
}
DEFAULT_LAYOUT = "stage-n1"
# Default FIXED_PARTITIONS matches the live Stage-N1 NAND layout (mtd5 "ubi").
FIXED_PARTITIONS: Tuple[Partition, ...] = STAGE_N1_PARTITIONS
FIXED_BY_LABEL: Dict[str, Partition] = {p.label: p for p in FIXED_PARTITIONS}


def partitions_for_layout(layout: str = DEFAULT_LAYOUT) -> Tuple[Partition, ...]:
    """Return the fixed partition table for ``stage-n1`` ('ubi') or ``yocto`` ('persist')."""
    if layout not in LAYOUT_PARTITIONS:
        raise ValueError(f"unknown layout {layout!r}; expected one of {sorted(LAYOUT_PARTITIONS)}")
    return LAYOUT_PARTITIONS[layout]


def mtd5_label_for_layout(layout: str = DEFAULT_LAYOUT) -> str:
    """Return the expected mtd5 label for ``layout`` ('ubi' for stage-n1, 'persist' for yocto)."""
    if layout not in LAYOUT_MTD5_LABEL:
        raise ValueError(f"unknown layout {layout!r}; expected one of {sorted(LAYOUT_MTD5_LABEL)}")
    return LAYOUT_MTD5_LABEL[layout]


def preflight_partition_table(parts: Sequence[Partition], layout: str = DEFAULT_LAYOUT) -> None:
    """Pre-check of MTD partition labels/sizes/offsets against the selected layout."""
    expected_table = partitions_for_layout(layout)
    actual = {p.label: p for p in parts}
    for expected in expected_table:
        found = actual.get(expected.label)
        if found is None:
            raise PreflightError(
                f"device partition table lacks required {layout!r} partition {expected.label!r}"
            )
        if (found.index, found.start, found.size) != (expected.index, expected.start, expected.size):
            raise PreflightError(
                f"partition {expected.label!r} mismatch: device reports "
                f"mtd{found.index} @ 0x{found.start:x} size 0x{found.size:x}, expected "
                f"mtd{expected.index} @ 0x{expected.start:x} size 0x{expected.size:x}")


# ---------------------------------------------------------------------------
# Boot0 synthetic wrap (main-only image -> raw 2048+64 pages)
# ---------------------------------------------------------------------------
def wrap_boot0_main_with_spare(main: bytes, bad_blocks: Iterable[int] = (),
                               blocks: int = 8) -> bytes:
    """Wrap a main-area Boot0 window into synthetic raw pages (spare = 0xFF).

    Blocks listed in ``bad_blocks`` get a factory bad-block marker (0x00 in
    the first spare byte of page 0) so ``verify_boot0_raw_layout`` reports
    them as factory bad.
    """
    if len(main) != blocks * BLOCK_MAIN:
        raise ValueError(f"main window must be {blocks * BLOCK_MAIN} bytes, got {len(main)}")
    bad = set(bad_blocks)
    out = bytearray(b"\xff" * (blocks * BLOCK_RAW))
    for block in range(blocks):
        for page in range(PAGES_PER_BLOCK):
            base = block * BLOCK_RAW + page * RAW_STRIDE
            src = block * BLOCK_MAIN + page * PAGE_SIZE
            out[base:base + PAGE_SIZE] = main[src:src + PAGE_SIZE]
        if block in bad:
            out[block * BLOCK_RAW + PAGE_SIZE] = 0x00
    return bytes(out)


# ---------------------------------------------------------------------------
# Write-step / plan model
# ---------------------------------------------------------------------------
@dataclass
class WriteStep:
    label: str
    start: int                       # device byte offset (block aligned)
    size: int                        # bytes consumed from the source
    source: Path
    mode: str                        # 'fixed' | 'stream' | 'preserve'
    source_offset: int = 0           # offset inside the source file
    partition: Optional[Partition] = None
    assignments: List[Tuple[int, int]] = field(default_factory=list)  # (block, src offset)
    expected_readback_sha256: str = ""
    source_sha256: str = ""
    note: str = ""
    bad_hint: frozenset = frozenset()  # bad blocks known at plan time

    def __post_init__(self) -> None:
        if self.mode not in ("fixed", "stream", "preserve"):
            raise PlanError(f"step {self.label!r}: unknown mode {self.mode!r}")

    def nominal_blocks(self) -> range:
        first = self.start // BLOCK_MAIN
        return range(first, first + (self.size + BLOCK_MAIN - 1) // BLOCK_MAIN)

    def span(self) -> Tuple[int, int]:
        blocks = [b for b, _ in self.assignments] or list(self.nominal_blocks())
        return min(blocks) * BLOCK_MAIN, (max(blocks) + 1) * BLOCK_MAIN

    def to_dict(self) -> dict:
        lo, hi = self.span()
        return {
            "label": self.label,
            "mtd": self.partition.index if self.partition else None,
            "start": f"0x{self.start:08x}",
            "span": f"0x{lo:08x}..0x{hi:08x}",
            "size": self.size,
            "mode": self.mode,
            "source": str(self.source),
            "source_offset": self.source_offset,
            "blocks_written": [b for b, _ in self.assignments],
            "blocks_skipped_bad": sorted(set(self.nominal_blocks()) & set(self.bad_hint or [])),
            "expected_readback_sha256": self.expected_readback_sha256,
            "source_sha256": self.source_sha256,
            "note": self.note,
        }


def build_step(label: str, start: int, size: int, source: Path, mode: str,
               bad_blocks: Iterable[int], partition: Optional[Partition] = None,
               source_offset: int = 0, note: str = "",
               pool: Optional[range] = None) -> WriteStep:
    """Create a guarded, bad-block-aware, fully assigned write step.

    ``pool`` bounds the blocks a stream step may flow into (defaults to
    the step's own minimal window; planners pass the partition's full
    block range so bad blocks are skipped inside the partition).
    """
    bad = frozenset(bad_blocks)
    if size <= 0:
        raise PlanError(f"step {label!r}: source contributes no data")
    # Early sacred pre-check: an unaligned or otherwise malformed request
    # that would touch secure_storage must fail as a SecureStorageViolation,
    # never as a geometry error.
    assert_label_not_sacred(label)
    if start < SACRED_END and start + size > SACRED_START:
        raise SecureStorageViolation(
            f"REFUSED: step {label!r} [0x{start:x}, 0x{start + size:x}) overlaps the "
            f"sacred secure_storage region 0x{SACRED_START:08x}..0x{SACRED_END:08x} "
            f"(blocks {SACRED_FIRST_BLOCK}..{SACRED_LAST_BLOCK})")
    if start % BLOCK_MAIN:
        raise PlanError(f"step {label!r}: start 0x{start:x} is not {BLOCK_MAIN}-byte aligned")
    if not Path(source).is_file():
        raise PlanError(f"step {label!r}: source file missing: {source}")
    if source_offset + size > Path(source).stat().st_size:
        raise PlanError(f"step {label!r}: source {source} too small for offset 0x{source_offset:x} + 0x{size:x}")

    first = start // BLOCK_MAIN
    nblocks = (size + BLOCK_MAIN - 1) // BLOCK_MAIN
    block_range = range(first, first + nblocks)
    if mode == "fixed":
        if size % BLOCK_MAIN:
            raise PlanError(f"step {label!r}: fixed mode requires a block-multiple size")
        assignments = [(b, source_offset + (b - first) * BLOCK_MAIN)
                       for b in block_range if b not in bad]
    elif mode == "preserve":
        # Full-partition raw restore: chunk k stays at physical block k; a
        # known factory bad block is skipped without shifting later blocks.
        if size % BLOCK_MAIN:
            raise PlanError(f"step {label!r}: preserve mode requires a block-multiple size")
        assignments = [(b, source_offset + (b - first) * BLOCK_MAIN)
                       for b in block_range if b not in bad]
    else:  # stream
        candidate_pool = pool if pool is not None else block_range
        good = [b for b in candidate_pool if b not in bad]
        if len(good) < nblocks:
            raise PlanError(
                f"step {label!r}: needs {nblocks} good blocks but only {len(good)} of "
                f"{len(candidate_pool)} are good (bad: {sorted(set(candidate_pool) & bad)})")
        assignments = [(b, source_offset + i * BLOCK_MAIN)
                       for i, b in enumerate(good[:nblocks])]

    step = WriteStep(label=label, start=start, size=size, source=Path(source), mode=mode,
                     source_offset=source_offset, partition=partition,
                     assignments=assignments, note=note)
    step.bad_hint = bad

    # IRONCLAD guard over the true span (includes bad-block shift for stream)
    lo, hi = step.span()
    assert_region_writable(label, lo, hi - lo)

    # Pre-compute expected read-back hash over the assigned (good) blocks and
    # the SHA-256 of the source slice this step actually consumes.
    h_read = hashlib.sha256()
    with open(source, "rb") as stream:
        for block, src_off in assignments:
            stream.seek(src_off)
            avail = source_offset + size - src_off
            data = stream.read(min(BLOCK_MAIN, avail)).ljust(BLOCK_MAIN, b"\xff")
            h_read.update(data)
    step.expected_readback_sha256 = h_read.hexdigest()
    step.source_sha256 = sha256_file(Path(source), source_offset, size)
    return step


def assert_steps_disjoint(steps: Sequence[WriteStep]) -> None:
    spans = sorted((s.span()[0], s.span()[1], s.label) for s in steps)
    for (lo_a, hi_a, label_a), (lo_b, hi_b, label_b) in zip(spans, spans[1:]):
        if lo_b < hi_a:
            raise PlanError(
                f"steps {label_a!r} and {label_b!r} overlap at 0x{lo_b:08x}; "
                f"each region must be written exactly once")


@dataclass
class NandPlan:
    steps: List[WriteStep]
    bad_blocks: frozenset
    metadata: Dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "bad_blocks": sorted(self.bad_blocks),
            "steps": [s.to_dict() for s in self.steps],
            "secure_storage": {
                "protected": True,
                "range": f"0x{SACRED_START:08x}..0x{SACRED_END:08x}",
                "blocks": f"{SACRED_FIRST_BLOCK}..{SACRED_LAST_BLOCK}",
                "mtd": 2,
                "policy": "never written, erased, overlapped or dumped",
            },
            **{k: v for k, v in self.metadata.items()},
        }


# ---------------------------------------------------------------------------
# Device backends
# ---------------------------------------------------------------------------
class NandSimDevice:
    """Dict-backed synthetic raw NAND (138,412,032 B with spare) + MTD view.

    Only touched blocks are materialised.  Factory bad blocks expose their
    marker (0x00 in spare byte 0 of page 0) in raw reads.  The backend itself
    refuses any erase/write touching blocks 32..39 (guard layer 4).
    """

    page_size = PAGE_SIZE
    spare_size = SPARE_SIZE
    pages_per_block = PAGES_PER_BLOCK
    total_blocks = TOTAL_BLOCKS

    def __init__(self, factory_bad_blocks: Iterable[int] = (),
                 layout: str = DEFAULT_LAYOUT) -> None:
        self._blocks: Dict[int, bytearray] = {}
        self.factory_bad = set(factory_bad_blocks)
        self.layout = layout
        partitions_for_layout(layout)
        self.erase_log: List[int] = []
        self.write_log: List[int] = []
        self.write_hook: Optional[Callable[[int, bytes], bytes]] = None

    # -- MTD view ----------------------------------------------------------
    def partitions(self) -> Tuple[Partition, ...]:
        return partitions_for_layout(self.layout)

    def is_bad(self, block: int) -> bool:
        return block in self.factory_bad

    # -- raw block storage ---------------------------------------------------
    def _materialize(self, block: int) -> bytearray:
        arr = self._blocks.get(block)
        if arr is None:
            arr = bytearray(b"\xff" * BLOCK_RAW)
            if block in self.factory_bad:
                arr[PAGE_SIZE] = 0x00  # factory bad marker, spare byte 0 of page 0
            self._blocks[block] = arr
        return arr

    def erase_block(self, block: int) -> None:
        assert_block_writable(block)
        self.erase_log.append(block)
        arr = bytearray(b"\xff" * BLOCK_RAW)
        if block in self.factory_bad:
            arr[PAGE_SIZE] = 0x00  # markers survive erase
        self._blocks[block] = arr

    def write_page(self, page: int, main: bytes) -> None:
        if len(main) != PAGE_SIZE:
            raise ValueError(f"write_page: expected {PAGE_SIZE} main bytes, got {len(main)}")
        block, in_block = divmod(page, PAGES_PER_BLOCK)
        assert_block_writable(block)
        if self.write_hook is not None:
            main = self.write_hook(page, main)
        arr = self._materialize(block)
        base = in_block * RAW_STRIDE
        arr[base:base + PAGE_SIZE] = main
        self.write_log.append(page)

    def read_page(self, page: int) -> bytes:
        block, in_block = divmod(page, PAGES_PER_BLOCK)
        arr = self._blocks.get(block)
        if arr is None:
            return b"\xff" * PAGE_SIZE
        base = in_block * RAW_STRIDE
        return bytes(arr[base:base + PAGE_SIZE])

    def read_page_raw(self, page: int) -> bytes:
        block, in_block = divmod(page, PAGES_PER_BLOCK)
        arr = self._blocks.get(block)
        if arr is None:
            raw = b"\xff" * RAW_STRIDE
            if block in self.factory_bad and in_block == 0:
                raw = b"\xff" * PAGE_SIZE + b"\x00" + b"\xff" * (SPARE_SIZE - 1)
            return raw
        base = in_block * RAW_STRIDE
        return bytes(arr[base:base + RAW_STRIDE])

    def read_block_raw(self, block: int) -> bytes:
        return b"".join(self.read_page_raw(block * PAGES_PER_BLOCK + p) for p in range(PAGES_PER_BLOCK))

    def read_block_main(self, block: int) -> bytes:
        return b"".join(self.read_page(block * PAGES_PER_BLOCK + p) for p in range(PAGES_PER_BLOCK))

    def read_main_range(self, start: int, end: int) -> bytes:
        """Main-area bytes of [start, end); missing pages read as erased."""
        if start % PAGE_SIZE or end % PAGE_SIZE:
            raise ValueError("main range must be page aligned")
        return b"".join(self.read_page(p) for p in range(start // PAGE_SIZE, end // PAGE_SIZE))


class FileBackedNandDevice:
    """128 MiB main-area file backend for offline ``--simulate-device`` runs.

    Realistic bookkeeping: pages may only be written after their block has
    been erased; erase writes 0xFF across the whole block.
    """

    page_size = PAGE_SIZE
    spare_size = SPARE_SIZE
    pages_per_block = PAGES_PER_BLOCK
    total_blocks = TOTAL_BLOCKS

    def __init__(self, path: Path, factory_bad_blocks: Iterable[int] = (),
                 layout: str = DEFAULT_LAYOUT) -> None:
        self.path = Path(path)
        existed = self.path.exists()
        self.handle = open(self.path, "r+b" if existed else "w+b")
        self.handle.truncate(DEVICE_MAIN)
        self.factory_bad = set(factory_bad_blocks)
        self.layout = layout
        partitions_for_layout(layout)
        self.erased: set = set()
        self.erase_log: List[int] = []
        self.write_log: List[int] = []

    def partitions(self) -> Tuple[Partition, ...]:
        return partitions_for_layout(self.layout)

    def is_bad(self, block: int) -> bool:
        return block in self.factory_bad

    def close(self) -> None:
        self.handle.close()

    def erase_block(self, block: int) -> None:
        assert_block_writable(block)
        self.handle.seek(block * BLOCK_MAIN)
        self.handle.write(b"\xff" * BLOCK_MAIN)
        self.erased.add(block)
        self.erase_log.append(block)

    def write_page(self, page: int, main: bytes) -> None:
        if len(main) != PAGE_SIZE:
            raise ValueError(f"write_page: expected {PAGE_SIZE} main bytes, got {len(main)}")
        block, in_block = divmod(page, PAGES_PER_BLOCK)
        assert_block_writable(block)
        if block not in self.erased:
            raise RuntimeError(f"write_page: block {block} has not been erased first")
        self.handle.seek(block * BLOCK_MAIN + in_block * PAGE_SIZE)
        self.handle.write(main)
        self.write_log.append(page)

    def read_page(self, page: int) -> bytes:
        block, in_block = divmod(page, PAGES_PER_BLOCK)
        self.handle.seek(block * BLOCK_MAIN + in_block * PAGE_SIZE)
        data = self.handle.read(PAGE_SIZE)
        return data.ljust(PAGE_SIZE, b"\xff")

    def read_page_raw(self, page: int) -> bytes:
        block, in_block = divmod(page, PAGES_PER_BLOCK)
        spare = b"\xff" * SPARE_SIZE
        if block in self.factory_bad and in_block == 0:
            spare = b"\x00" + b"\xff" * (SPARE_SIZE - 1)
        return self.read_page(page) + spare

    def read_block_raw(self, block: int) -> bytes:
        return b"".join(self.read_page_raw(block * PAGES_PER_BLOCK + p) for p in range(PAGES_PER_BLOCK))

    def read_block_main(self, block: int) -> bytes:
        return b"".join(self.read_page(block * PAGES_PER_BLOCK + p) for p in range(PAGES_PER_BLOCK))

    def read_main_range(self, start: int, end: int) -> bytes:
        if start % PAGE_SIZE or end % PAGE_SIZE:
            raise ValueError("main range must be page aligned")
        return b"".join(self.read_page(p) for p in range(start // PAGE_SIZE, end // PAGE_SIZE))


# ---------------------------------------------------------------------------
# Executor (guard layers 3 + read-back verification)
# ---------------------------------------------------------------------------
class NandExecutor:
    def __init__(self, device, layout: str = DEFAULT_LAYOUT) -> None:
        self.device = device
        self.layout = layout
        partitions_for_layout(layout)

    def preflight(self) -> None:
        d = self.device
        if (d.page_size, d.spare_size, d.pages_per_block, d.total_blocks) != \
                (PAGE_SIZE, SPARE_SIZE, PAGES_PER_BLOCK, TOTAL_BLOCKS):
            raise PreflightError(
                "device geometry does not match the F35SQA001G profile "
                f"(2048+64 B pages, 64 pages/block, 1024 blocks)")
        preflight_partition_table(d.partitions(), layout=self.layout)

    def execute(self, plan: NandPlan) -> dict:
        """Erase, write and verify every step in order; halt on first mismatch."""
        self.preflight()
        results = []
        for step in plan.steps:
            result = self._execute_step(step)
            results.append(result)
            if result["status"] != "ok":
                raise ReadBackMismatch(
                    f"read-back verification failed for {step.label!r}: {result['detail']}")
        return {
            "status": "ok",
            "steps": results,
            "bad_blocks_skipped": sorted(plan.bad_blocks),
        }

    def read_block_main(self, block: int) -> bytes:
        return self.device.read_block_main(block)

    def _execute_step(self, step: WriteStep) -> dict:
        # Guard layer 3: re-assert name and every single block, whatever the
        # plan claims.  A forged plan object cannot get past this.
        assert_label_not_sacred(step.label)
        written: List[int] = []
        skipped: List[int] = []
        mismatch: Optional[dict] = None
        h_act = hashlib.sha256()
        with open(step.source, "rb") as stream:
            for block, src_off in step.assignments:
                assert_block_writable(block)
                if self.device.is_bad(block):
                    skipped.append(block)
                    continue
                avail = step.source_offset + step.size - src_off
                stream.seek(src_off)
                expected = stream.read(min(BLOCK_MAIN, avail)).ljust(BLOCK_MAIN, b"\xff")
                self.device.erase_block(block)
                for page in range(PAGES_PER_BLOCK):
                    if page * PAGE_SIZE >= avail:
                        break
                    self.device.write_page(block * PAGES_PER_BLOCK + page,
                                           expected[page * PAGE_SIZE:(page + 1) * PAGE_SIZE])
                actual = self.read_block_main(block)
                h_act.update(actual)
                if actual != expected:
                    for page in range(PAGES_PER_BLOCK):
                        if actual[page * PAGE_SIZE:(page + 1) * PAGE_SIZE] != \
                                expected[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]:
                            mismatch = {
                                "block": block, "page": page,
                                "expected_sha256": hashlib.sha256(expected).hexdigest(),
                                "actual_sha256": hashlib.sha256(actual).hexdigest(),
                            }
                            break
                    break
                written.append(block)
        status = "mismatch" if mismatch else "ok"
        if mismatch is None and h_act.hexdigest() != step.expected_readback_sha256:
            status = "mismatch"
            mismatch = {
                "detail": "compacted read-back hash differs from the plan expectation "
                          "(a runtime-discovered bad block was skipped?)",
                "expected_readback_sha256": step.expected_readback_sha256,
                "actual_readback_sha256": h_act.hexdigest(),
            }
        return {
            "label": step.label,
            "status": status,
            "blocks_written": written,
            "blocks_skipped_bad": skipped,
            "readback_sha256": h_act.hexdigest(),
            "expected_readback_sha256": step.expected_readback_sha256,
            "detail": mismatch,
        }


# ---------------------------------------------------------------------------
# Target script emission (only ever called with a validated plan)
# ---------------------------------------------------------------------------
def _step_dd_lines_sh(step: WriteStep) -> Tuple[str, List[str]]:
    if not step.source_offset:
        return shlex.quote(str(step.source)), []
    if step.size % 4096 or step.source_offset % 4096:
        raise PlanError(f"step {step.label!r}: cannot emit a dd slice for a non-4KiB-aligned range")
    slice_name = f"{step.label}_slice.bin"
    lines = [
        f"dd if={shlex.quote(str(step.source))} of={slice_name} bs=4096 "
        f"skip={step.source_offset // 4096} count={step.size // 4096} status=none",
    ]
    return slice_name, lines


def _render_sh(plan: NandPlan, title: str) -> str:
    lines = [
        "#!/bin/sh",
        f"# {title}",
        "# Generated by the Phase-3 offline planner. The plan was validated and",
        "# dry-run verified offline before this script was emitted.",
        "# Target: FORESEE F35SQA001G SPI-NAND (2048+64 B pages, 64 pages/block,",
        "# 1024 blocks, 128 MiB).",
        "# IRONCLAD GUARD: secure_storage (partition index 2, 0x00400000..0x00500000,",
        "# blocks 32..39) is sacred read-only factory data. This script never",
        "# erases, writes or dumps it. Do not edit this script to do so.",
        "set -eu",
    ]
    total = len(plan.steps)
    for i, step in enumerate(plan.steps, 1):
        assert step.partition is not None and step.partition.index is not None
        idx = step.partition.index
        src_arg, dd_lines = _step_dd_lines_sh(step)
        lines.append(f'echo "[{i}/{total}] {step.label}: erase + write + verify (mtd{idx})"')
        lines.extend(dd_lines)
        lines.append(f"flash_erase -q /dev/mtd{idx} 0 0")
        lines.append(f"nandwrite --pad --quiet /dev/mtd{idx} {src_arg}")
        lines.append(f'actual="$(nanddump --omit-oob --omitbad /dev/mtd{idx} | sha256sum | cut -d" " -f1)"')
        lines.append(f'expected="{step.expected_readback_sha256}"')
        lines.append(
            f'[ "$actual" = "$expected" ] || {{ echo "FATAL: read-back mismatch on '
            f'{step.label} (mtd{idx})" >&2; exit 1; }}')
    lines.append('echo "flash plan applied and verified"')
    return "\n".join(lines) + "\n"


def _render_ps1(plan: NandPlan, title: str) -> str:
    lines = [
        f"# {title}",
        "# Generated by the Phase-3 offline planner (validated + dry-run verified).",
        "# IRONCLAD GUARD: secure_storage (partition index 2, 0x00400000..0x00500000,",
        "# blocks 32..39) is sacred read-only factory data. This script never",
        "# erases, writes or dumps it. Do not edit this script to do so.",
        "$ErrorActionPreference = 'Stop'",
        "$Remote = 'ssh root@10.42.0.2'   # adjust host/user to your target link",
    ]
    total = len(plan.steps)
    for i, step in enumerate(plan.steps, 1):
        assert step.partition is not None and step.partition.index is not None
        idx = step.partition.index
        src_arg = str(step.source)
        if step.source_offset:
            if step.size % 4096 or step.source_offset % 4096:
                raise PlanError(f"step {step.label!r}: non-4KiB-aligned slice cannot be emitted")
            src_arg = f"{step.label}_slice.bin"
            lines.append(
                f"dd if={str(step.source)!r} of={src_arg!r} bs=4096 "
                f"skip={step.source_offset // 4096} count={step.size // 4096} status=none")
        lines.append(f"Write-Host '[{i}/{total}] {step.label}: erase + write + verify (mtd{idx})'")
        lines.append(f"& $Remote 'flash_erase -q /dev/mtd{idx} 0 0'")
        lines.append(f"& $Remote 'nandwrite --pad --quiet /dev/mtd{idx} {src_arg}'")
        lines.append(
            f"$actual = ((& $Remote 'nanddump --omit-oob --omitbad /dev/mtd{idx} | sha256sum')"
            f").Trim().Split(' ')[0]")
        lines.append(f"$expected = '{step.expected_readback_sha256}'")
        lines.append(
            f"if ($actual -ne $expected) {{ throw \"FATAL: read-back mismatch on "
            f"{step.label} (mtd{idx})\" }}")
    lines.append("Write-Host 'flash plan applied and verified'")
    return "\n".join(lines) + "\n"


def emit_target_scripts(plan: NandPlan, out_dir: Path,
                        kinds: Iterable[str] = ("sh", "ps1"),
                        title: str = "Phase-3 NAND flash plan") -> Dict[str, Path]:
    """Emit target execution scripts; only meaningful with a validated plan.

    Re-asserts every guard before writing anything.  Steps that do not map
    onto a fixed /dev/mtdN partition (custom partitions, raw writes spanning
    partition boundaries) make emission fail loudly instead of guessing.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    layout = str(plan.metadata.get("layout") or DEFAULT_LAYOUT)
    valid_parts = partitions_for_layout(layout)
    for step in plan.steps:
        if step.partition is None or step.partition.index is None or \
                step.partition not in valid_parts:
            raise PlanError(
                f"step {step.label!r} does not map onto a fixed /dev/mtdN partition "
                f"for layout {layout!r}; refusing to emit a target script for it")
        if step.mode == "preserve":
            raise PlanError(
                f"step {step.label!r}: generic flash_erase/nandwrite scripts cannot "
                f"preserve physical block indices; use v851se_mtd_ubi_tool --mode preserve")
        lo, hi = step.span()
        assert_region_writable(step.label, lo, hi - lo)
    rendered: Dict[str, str] = {}
    if "sh" in kinds:
        rendered["flash_plan.sh"] = _render_sh(plan, title)
    if "ps1" in kinds:
        rendered["flash_plan.ps1"] = _render_ps1(plan, title)
    paths: Dict[str, Path] = {}
    for name, content in rendered.items():
        target = out_dir / name
        target.write_text(content)
        paths[name] = target
    return paths
