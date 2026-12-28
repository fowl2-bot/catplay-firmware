#!/usr/bin/env python3
"""Offline, protection-preserving raw SPI-NAND FEL reader prototype.

This module implements a *read-only* SPI-NAND page imaging protocol that never
issues a reset, feature-set, write-enable, program or erase opcode.  It is
strictly offline: it operates only on an abstract ``FelSpiTransport`` and never
touches USB, hardware, or the network.  All verification is deterministic and
fail-closed.

Design goals (ISSUE-167):
  * JEDEC ID (0x9f) and feature registers (0xa0 protect, 0xb0 config/ECC,
    0xc0 status) are read non-destructively.
  * Full physical pages (main + spare/OOB) are read from cache column 0.
  * Per-page 0xc0 ECC status is captured and classified.
  * Transfer byte counts and transport errors are checked strictly.
  * OOB bad-block marker bytes are inspected.
  * Dual-pass SHA-256 verification with a per-page JSONL manifest.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union


# ---------------------------------------------------------------------------
# Opcodes
# ---------------------------------------------------------------------------

OPCODE_RDID = 0x9F
OPCODE_GET_FEATURE = 0x0F
OPCODE_FEATURE_PROTECT = 0xA0
OPCODE_FEATURE_CONFIG = 0xB0
OPCODE_FEATURE_STATUS = 0xC0
OPCODE_READ_PAGE_TO_CACHE = 0x13
OPCODE_READ_FROM_CACHE = 0x03

READ_ONLY_ALLOWED = frozenset({
    OPCODE_RDID, OPCODE_GET_FEATURE, OPCODE_READ_PAGE_TO_CACHE, OPCODE_READ_FROM_CACHE,
})
CACHE_CHUNK = 60
ROW_LIMIT = 1 << 24
PLANE_COLUMN = 1 << 12


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ReadOnlyViolation(ValueError):
    """Raised when a forbidden or non-allowlisted opcode is attempted."""


class TransferError(IOError):
    """Raised when a SPI transfer fails or returns the wrong byte count."""


class EccUncorrectableError(RuntimeError):
    """Raised when a page has uncorrectable (or unknown) ECC status."""


class VerificationError(RuntimeError):
    """Raised when dual-pass verification fails."""


# ---------------------------------------------------------------------------
# Policy
# ---------------------------------------------------------------------------


class ReadOnlyPolicy:
    """Hard read-only guard: only allowlisted read opcodes may pass."""

    def __init__(
        self,
        allowed: Optional[Iterable[int]] = None,
        forbidden: Optional[Iterable[int]] = None,
    ) -> None:
        self.allowed = READ_ONLY_ALLOWED if allowed is None else READ_ONLY_ALLOWED.intersection(allowed)
        self.forbidden = frozenset(forbidden or ())

    def check(self, opcode: int) -> None:
        if opcode not in READ_ONLY_ALLOWED or opcode not in self.allowed or opcode in self.forbidden:
            raise ReadOnlyViolation(f"read-only policy rejected opcode {opcode:#04x}")

    # Aliases used by transports / tests.
    check_opcode = check
    allow = check


# ---------------------------------------------------------------------------
# Geometry / profiles
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class SpiNandGeometry:
    page_size: int
    spare_size: int
    pages_per_block: int
    blocks_per_die: int
    ndies: int = 1
    planes_per_die: int = 1
    bad_block_marker_offsets: Tuple[int, ...] = (0,)
    erased_byte: int = 0xFF

    def __post_init__(self) -> None:
        if not isinstance(self.page_size, int) or self.page_size <= 0 or self.page_size > 16384:
            raise ValueError("invalid page_size")
        if not isinstance(self.spare_size, int) or self.spare_size < 0 or self.spare_size > 1024:
            raise ValueError("invalid spare_size")
        if not isinstance(self.pages_per_block, int) or self.pages_per_block <= 0 or self.pages_per_block > 1024:
            raise ValueError("invalid pages_per_block")
        if not isinstance(self.blocks_per_die, int) or self.blocks_per_die <= 0 or self.blocks_per_die > 1 << 20:
            raise ValueError("invalid blocks_per_die")
        if not isinstance(self.ndies, int) or self.ndies <= 0 or self.ndies > 8:
            raise ValueError("invalid ndies")
        if not isinstance(self.planes_per_die, int) or self.planes_per_die not in (1, 2):
            raise ValueError("invalid planes_per_die")
        if self.planes_per_die == 2 and self.raw_page_size > PLANE_COLUMN:
            raise ValueError("raw page overlaps plane-select column bit 12")
        if self.total_pages > ROW_LIMIT:
            raise ValueError("geometry exceeds 24-bit page addressing")
        if not self.bad_block_marker_offsets:
            raise ValueError("bad_block_marker_offsets must not be empty")
        for off in self.bad_block_marker_offsets:
            if not isinstance(off, int) or off < 0:
                raise ValueError("invalid bad_block_marker offset")
        if self.erased_byte < 0 or self.erased_byte > 0xFF:
            raise ValueError("invalid erased_byte")

    @property
    def raw_page_size(self) -> int:
        return self.page_size + self.spare_size

    @property
    def pages_per_die(self) -> int:
        return self.pages_per_block * self.blocks_per_die

    @property
    def total_pages(self) -> int:
        return self.pages_per_die * self.ndies

    @property
    def total_bytes(self) -> int:
        return self.total_pages * self.raw_page_size


@dataclasses.dataclass(frozen=True)
class EccProfile:
    """Configurable interpretation of the 0xc0 feature register."""

    protect_addr: int = OPCODE_FEATURE_PROTECT
    config_addr: int = OPCODE_FEATURE_CONFIG
    status_addr: int = OPCODE_FEATURE_STATUS
    oip_mask: int = 0x01
    ecc_mask: int = 0x30
    ecc_shift: int = 4
    clean_values: frozenset = frozenset({0})
    corrected_values: frozenset = frozenset({1})
    uncorrectable_values: frozenset = frozenset({2, 3})
    poll_timeout: int = 1000
    bad_block_marker_offsets: Optional[Tuple[int, ...]] = None

    def __post_init__(self) -> None:
        if not (0 <= self.oip_mask <= 0xFF) or self.oip_mask == 0:
            raise ValueError("invalid oip_mask")
        if not (0 <= self.ecc_mask <= 0xFF) or self.ecc_mask == 0:
            raise ValueError("invalid ecc_mask")
        if not isinstance(self.ecc_shift, int) or not 0 <= self.ecc_shift <= 7:
            raise ValueError("invalid ecc_shift")
        if (self.ecc_mask >> self.ecc_shift) == 0:
            raise ValueError("ecc_mask/shift produce no field bits")
        buckets = [self.clean_values, self.corrected_values, self.uncorrectable_values]
        seen = set()
        for b in buckets:
            for v in b:
                if v in seen:
                    raise ValueError("overlapping ECC status buckets")
                seen.add(v)
        field_bits = (self.ecc_mask >> self.ecc_shift).bit_length()
        max_field = (1 << field_bits) - 1
        for b in buckets:
            for v in b:
                if not isinstance(v, int) or v < 0 or v > max_field:
                    raise ValueError("ECC status value out of range")
        if self.poll_timeout <= 0 or self.poll_timeout > 100000:
            raise ValueError("invalid poll_timeout")
        if self.bad_block_marker_offsets is not None:
            for off in self.bad_block_marker_offsets:
                if not isinstance(off, int) or off < 0:
                    raise ValueError("invalid bad_block_marker offset")
        for a in (self.protect_addr, self.config_addr, self.status_addr):
            if not (0 <= a <= 0xFF):
                raise ValueError("invalid feature address")

    def is_busy(self, status: int) -> bool:
        return bool(status & self.oip_mask)

    def classify_ecc(self, status: int) -> str:
        field = (status & self.ecc_mask) >> self.ecc_shift
        if field in self.clean_values:
            return "clean"
        if field in self.corrected_values:
            return "corrected"
        if field in self.uncorrectable_values:
            return "uncorrectable"
        return "unknown"

    def is_uncorrectable(self, status: int) -> bool:
        return self.classify_ecc(status) in ("uncorrectable", "unknown")


# ---------------------------------------------------------------------------
# Known ECC profiles
# ---------------------------------------------------------------------------

# 2-bit ECC status field (mask 0x30) used by FORESEE / Winbond class chips.
ECC_PROFILE_2BIT = EccProfile(ecc_mask=0x30, ecc_shift=4, clean_values=frozenset({0}),
                              corrected_values=frozenset({1}), uncorrectable_values=frozenset({2, 3}))
# 3-bit ECC status field (mask 0x70) used by GigaDevice class chips.
ECC_PROFILE_3BIT = EccProfile(ecc_mask=0x70, ecc_shift=4, clean_values=frozenset({0}),
                              corrected_values=frozenset({1, 2}), uncorrectable_values=frozenset({3, 4, 5, 6, 7}))


def ecc_profile_for_jedec(jedec_id: bytes) -> Optional[EccProfile]:
    if not jedec_id:
        return None
    mfr = jedec_id[0]
    # GigaDevice uses 3-bit ECC status.
    if mfr == 0xC8:
        return ECC_PROFILE_3BIT
    # FORESEE / Winbond / most others use 2-bit.
    if mfr in (0xCD, 0xEF, 0xC2, 0x2C, 0x98, 0xA1, 0x9B, 0xC9, 0xE5, 0xD5, 0x6B):
        return ECC_PROFILE_2BIT
    return None


def resolve_ecc_profile(jedec_id: Optional[bytes] = None, profile: Optional[EccProfile] = None) -> EccProfile:
    if profile is not None:
        # validate it's an EccProfile
        if not isinstance(profile, EccProfile):
            raise ValueError("profile must be EccProfile")
        return profile
    if jedec_id is not None:
        p = ecc_profile_for_jedec(bytes(jedec_id))
        if p is None:
            raise ValueError("unknown JEDEC ID %s; explicit verified profile required" % (bytes(jedec_id).hex(),))
        return p
    return EccProfile()

# ---------------------------------------------------------------------------
# Result containers
# ---------------------------------------------------------------------------


@dataclasses.dataclass
class ProbeResult:
    jedec_id: bytes
    protect: int
    config: int
    status: int
    geometry_hint: Optional[SpiNandGeometry] = None
    rdid_no_dummy: bytes = b""
    rdid_dummy0: bytes = b""


@dataclasses.dataclass
class PageReadResult:
    page_index: int
    data: bytes  # main + spare/OOB
    ecc_status: int
    ecc_class: str
    bad_block: bool
    bad_block_markers: List[int]
    transfer_bytes: int


@dataclasses.dataclass
class DumpResult:
    dump_path: Path
    manifest_path: Path
    page_count: int
    byte_count: int
    sha256: str
    pass_hashes: List[str]


# ---------------------------------------------------------------------------
# Transport interface
# ---------------------------------------------------------------------------


class FelSpiTransport:
    """Abstract transport.  Subclasses implement ``_do_xfer``."""

    def __init__(self, policy: Optional[ReadOnlyPolicy] = None) -> None:
        self.policy = policy or ReadOnlyPolicy()
        self.issued_opcodes: List[int] = []
        self.rejected_opcodes: List[int] = []

    # Hard transport-level allowlist (cannot be bypassed via policy).
    TRANSPORT_ALLOWED_OPCODES = READ_ONLY_ALLOWED
    MAX_TX_LEN = 8

    def spi_xfer(self, tx: Union[bytes, Sequence[int]], rx_len: int) -> bytes:
        # Validate rx_len.
        try:
            rx_len_i = int(rx_len)
        except (TypeError, ValueError):
            raise TransferError("invalid rx_len")
        if rx_len_i < 0 or rx_len_i > (1 << 24):
            raise TransferError("invalid rx_len: %r" % (rx_len,))
        # Validate tx.
        try:
            tx_b = bytes(tx)
        except Exception as exc:
            raise TransferError("malformed SPI transfer tx: %r" % (tx,)) from exc
        if not tx_b:
            raise TransferError("empty SPI transfer")
        if len(tx_b) > self.MAX_TX_LEN:
            raise TransferError("oversized SPI transfer: %d bytes" % len(tx_b))
        if any(not isinstance(b, int) or b < 0 or b > 0xFF for b in tx_b):
            raise TransferError("malformed SPI transfer tx bytes")
        opcode = tx_b[0]
        # Transport-level enforcement (independent of policy).
        if opcode not in READ_ONLY_ALLOWED or opcode not in self.TRANSPORT_ALLOWED_OPCODES:
            self.rejected_opcodes.append(opcode)
            raise ReadOnlyViolation(
                "transport rejected non-allowlisted opcode 0x%02x" % opcode
            )
        if len(tx_b) + rx_len_i > 64:
            raise TransferError("SPI command and response exceed the 64-byte FIFO")
        if opcode == OPCODE_READ_FROM_CACHE and (len(tx_b) != 4 or tx_b[3]):
            raise TransferError("invalid cache read framing")
        # Policy enforcement.
        try:
            self.policy.check(opcode)
        except ReadOnlyViolation:
            self.rejected_opcodes.append(opcode)
            raise
        self.issued_opcodes.append(opcode)
        try:
            rx = self._do_xfer(tx_b, rx_len_i)
        except ReadOnlyViolation:
            self.rejected_opcodes.append(opcode)
            raise
        except Exception as exc:  # normalise transport faults
            if isinstance(exc, (TransferError, ReadOnlyViolation)):
                raise
            raise TransferError(str(exc)) from exc
        if rx is None:
            rx = b""
        rx = bytes(rx)
        if len(rx) != rx_len_i:
            raise TransferError(
                "short SPI read: expected %d bytes, got %d" % (rx_len_i, len(rx))
            )
        return rx

    def _do_xfer(self, tx: bytes, rx_len: int) -> bytes:
        raise NotImplementedError("transport must implement _do_xfer")

    # Convenience wrappers used by the reader.
    def xfer(self, tx, rx_len):
        return self.spi_xfer(tx, rx_len)


# ---------------------------------------------------------------------------
# Mock transport (synthetic chips)
# ---------------------------------------------------------------------------


class MockSpiNandTransport(FelSpiTransport):
    """In-memory synthetic SPI-NAND chip for offline testing."""

    def __init__(
        self,
        geometry: SpiNandGeometry,
        jedec_id: Union[bytes, Sequence[int]] = b"\xef\xaa\x21",
        page_data: Optional[Dict[int, Union[bytes, bytearray]]] = None,
        ecc_status: Any = None,
        bad_blocks: Optional[Iterable[int]] = None,
        transfer_errors: Optional[Iterable[int]] = None,
        short_reads: Optional[Iterable[int]] = None,
        oip_polls: Union[int, Callable[[int], int]] = 1,
        feature_values: Optional[Dict[int, int]] = None,
        policy: Optional[ReadOnlyPolicy] = None,
        rdid_dummy: bool = True,
    ) -> None:
        super().__init__(policy=policy)
        self.geometry = geometry
        self.jedec_id = bytes(jedec_id)
        self.rdid_dummy = rdid_dummy
        self.page_data = dict(page_data) if page_data else {}
        # ecc_status may be int, dict, or callable(page_index)->int
        self.ecc_status = ecc_status if ecc_status is not None else 0
        self.bad_blocks = set(bad_blocks or [])
        self.transfer_errors = set(transfer_errors or [])
        self.short_reads = set(short_reads or [])
        self.oip_polls = oip_polls
        self.feature_values = dict(feature_values) if feature_values else {}
        self.feature_values.setdefault(OPCODE_FEATURE_PROTECT, 0x00)
        self.feature_values.setdefault(OPCODE_FEATURE_CONFIG, 0x10)
        self.feature_values.setdefault(OPCODE_FEATURE_STATUS, 0x00)

        self._last_page: Optional[int] = None
        self._poll_remaining: int = 0
        self._page_read_count: Dict[int, int] = {}

        # Apply bad-block markers into page data lazily in _page_bytes.

    # -- helpers --

    def _polls_for(self, page_index: int) -> int:
        if callable(self.oip_polls):
            return int(self.oip_polls(page_index))
        return int(self.oip_polls)

    def _ecc_for(self, page_index: int) -> int:
        es = self.ecc_status
        if callable(es):
            return int(es(page_index))
        if isinstance(es, dict):
            return int(es.get(page_index, 0))
        return int(es)

    def _page_bytes(self, page_index: int) -> bytes:
        if page_index in self.page_data:
            raw = bytes(self.page_data[page_index])
        else:
            # Deterministic synthetic content.
            length = self.geometry.raw_page_size
            base = page_index % 251
            main = bytes((base + i * 31) & 0xFF for i in range(self.geometry.page_size))
            spare = bytes([self.geometry.erased_byte] * self.geometry.spare_size)
            raw = main + spare
        # Apply bad-block marker if requested.
        if page_index in self.bad_blocks:
            ba = bytearray(raw)
            for off in self.geometry.bad_block_marker_offsets:
                if 0 <= off < len(ba) - self.geometry.page_size:
                    ba[self.geometry.page_size + off] = 0x00
            raw = bytes(ba)
        if len(raw) != self.geometry.raw_page_size:
            raise TransferError(
                "mock page %d has wrong size %d (expected %d)"
                % (page_index, len(raw), self.geometry.raw_page_size)
            )
        return raw

    def _do_xfer(self, tx: bytes, rx_len: int) -> bytes:
        op = tx[0]
        if op == OPCODE_RDID:
            wire = (b"\0" if self.rdid_dummy else b"") + self.jedec_id
            offset = len(tx) - 1
            return wire[offset:offset + rx_len].ljust(rx_len, b"\0")

        if op == OPCODE_GET_FEATURE:
            if len(tx) < 2:
                raise TransferError("GET_FEATURE missing register address")
            addr = tx[1]
            # Status register (0xc0) reflects per-page ECC and busy state.
            if addr == OPCODE_FEATURE_STATUS and self._last_page is not None:
                if self._poll_remaining > 1:
                    self._poll_remaining -= 1
                    return bytes([self.feature_values.get(addr, 0) | 0x01])
                if self._poll_remaining > 0:
                    self._poll_remaining = 0
                return bytes([self._ecc_for(self._last_page) & 0xFF])
            # Protect/config/other feature registers.
            if addr == OPCODE_FEATURE_STATUS and self._last_page is None:
                # No page read yet; allow probe_readonly to read status.
                if self._poll_remaining > 0:
                    self._poll_remaining = 0
                return bytes([self.feature_values.get(addr, 0) & 0xFF])
            val = self.feature_values.get(addr, 0)
            return bytes([val & 0xFF])

        if op == OPCODE_READ_PAGE_TO_CACHE:
            if len(tx) < 4:
                raise TransferError("PAGE_READ_TO_CACHE missing address")
            page = (tx[1] << 16) | (tx[2] << 8) | tx[3]
            if page >= self.geometry.total_pages:
                raise TransferError("page index out of range: %d" % page)
            self._last_page = page
            self._poll_remaining = self._polls_for(page)
            self._page_read_count[page] = self._page_read_count.get(page, 0) + 1
            return b""

        if op == OPCODE_READ_FROM_CACHE:
            if self._last_page is None:
                raise TransferError("read from cache before page read")
            page = self._last_page
            if page in self.transfer_errors:
                raise TransferError("simulated transport error on page %d" % page)
            raw = self._page_bytes(page)
            if page in self.short_reads:
                raw = raw[:-1] if raw else raw
            if len(tx) != 4 or tx[3] or rx_len > CACHE_CHUNK:
                raise TransferError("invalid cache read framing")
            column = int.from_bytes(tx[1:3], "big")
            if self.geometry.planes_per_die == 2:
                plane = (page // self.geometry.pages_per_block & 1) << 12
                if column & PLANE_COLUMN != plane:
                    raise TransferError("wrong plane selected")
                column &= ~PLANE_COLUMN
            return raw[column:column + rx_len]

        raise ReadOnlyViolation("mock received non-allowlisted opcode 0x%02x" % op)


# ---------------------------------------------------------------------------
# ECC helpers
# ---------------------------------------------------------------------------


def inspect_bad_block_markers(
    oob: bytes, geometry: SpiNandGeometry, profile: Optional[EccProfile] = None
) -> Tuple[bool, List[int]]:
    prof = profile or EccProfile()
    offsets = prof.bad_block_marker_offsets
    if offsets is None:
        offsets = geometry.bad_block_marker_offsets
    markers: List[int] = []
    bad = False
    for off in offsets:
        if 0 <= off < len(oob):
            b = oob[off]
            markers.append(b)
            if b != geometry.erased_byte:
                bad = True
        else:
            markers.append(-1)
    return bad, markers


def classify_page_ecc(status: int, profile: Optional[EccProfile] = None) -> str:
    prof = profile or EccProfile()
    return prof.classify_ecc(status)


# ---------------------------------------------------------------------------
# Core read functions
# ---------------------------------------------------------------------------


def probe_readonly(
    transport: FelSpiTransport,
    profile: Optional[EccProfile] = None,
) -> ProbeResult:
    no_dummy = transport.spi_xfer(bytes([OPCODE_RDID]), 4)
    dummy0 = transport.spi_xfer(bytes([OPCODE_RDID, 0]), 4)
    # A dummy-cycle part returns an idle byte first, then its ID. On a
    # no-dummy part, the longer command has already clocked out the first ID byte.
    jedec = no_dummy[:3] if no_dummy[0] not in (0, 0xFF) else dummy0[:3]
    if jedec[0] in (0, 0xFF):
        raise ValueError(f"missing JEDEC ID ({no_dummy.hex()}, {dummy0.hex()})")
    prof = resolve_ecc_profile(jedec, profile)
    # Feature registers.
    protect = transport.spi_xfer(bytes([OPCODE_GET_FEATURE, prof.protect_addr]), 1)[0]
    config = transport.spi_xfer(bytes([OPCODE_GET_FEATURE, prof.config_addr]), 1)[0]
    status = transport.spi_xfer(bytes([OPCODE_GET_FEATURE, prof.status_addr]), 1)[0]
    return ProbeResult(
        jedec_id=bytes(jedec),
        protect=protect,
        config=config,
        status=status,
        rdid_no_dummy=no_dummy,
        rdid_dummy0=dummy0,
    )


def read_raw_page(
    transport: FelSpiTransport,
    geometry: SpiNandGeometry,
    page_index: int,
    profile: Optional[EccProfile] = None,
) -> PageReadResult:
    prof = profile or EccProfile()
    if page_index < 0 or page_index >= geometry.total_pages:
        raise ValueError("page_index out of range: %d" % page_index)

    # 1) Page Read to Cache (0x13).
    transport.spi_xfer(
        bytes(
            [
                OPCODE_READ_PAGE_TO_CACHE,
                (page_index >> 16) & 0xFF,
                (page_index >> 8) & 0xFF,
                page_index & 0xFF,
            ]
        ),
        0,
    )

    # 2) Poll OIP on 0xc0 with bounded timeout; capture ECC status.
    status = 0
    for _ in range(prof.poll_timeout):
        status = transport.spi_xfer(
            bytes([OPCODE_GET_FEATURE, prof.status_addr]), 1
        )[0]
        if not prof.is_busy(status):
            break
    else:
        raise TimeoutError(
            "page %d: timed out waiting for OIP clear" % page_index
        )
    ecc_status = status

    # A 4-byte command plus 60 data bytes fits the controller's RX FIFO.
    plane = 0
    if geometry.planes_per_die == 2:
        plane = (page_index // geometry.pages_per_block & 1) << 12
    raw = bytearray()
    for offset in range(0, geometry.raw_page_size, CACHE_CHUNK):
        column = (offset | plane).to_bytes(2, "big")
        raw.extend(transport.spi_xfer(
            bytes([OPCODE_READ_FROM_CACHE]) + column + b"\0",
            min(CACHE_CHUNK, geometry.raw_page_size - offset),
        ))

    oob = raw[geometry.page_size:]
    bad, markers = inspect_bad_block_markers(oob, geometry, prof)

    ecc_class = prof.classify_ecc(ecc_status)
    if prof.is_uncorrectable(ecc_status):
        raise EccUncorrectableError(
            "page %d: uncorrectable ECC status 0x%02x (%s)"
            % (page_index, ecc_status, ecc_class)
        )

    return PageReadResult(
        page_index=page_index,
        data=bytes(raw),
        ecc_status=ecc_status,
        ecc_class=ecc_class,
        bad_block=bad,
        bad_block_markers=markers,
        transfer_bytes=len(raw),
    )


def dump_chip_verified(
    transport: FelSpiTransport,
    geometry: SpiNandGeometry,
    out_dir: Union[str, Path],
    profile: Optional[EccProfile] = None,
    passes: int = 2,
) -> DumpResult:
    prof = profile or EccProfile()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    if passes < 2:
        raise ValueError("passes must be >= 2 for dual-pass verification")

    pass_buffers: List[bytearray] = []
    pass_page_info: List[List[Dict[str, Any]]] = []

    for p in range(passes):
        buf = bytearray()
        page_info: List[Dict[str, Any]] = []
        for idx in range(geometry.total_pages):
            pr = read_raw_page(transport, geometry, idx, prof)
            buf.extend(pr.data)
            block_index = idx // geometry.pages_per_block
            page_in_block = idx % geometry.pages_per_block
            entry = {
                "pass": p,
                "page": idx,
                "block": block_index,
                "page_in_block": page_in_block,
                "ecc_status": pr.ecc_status,
                "ecc_class": pr.ecc_class,
                "bad_block": pr.bad_block,
                "bad_block_markers": pr.bad_block_markers,
                "transfer_bytes": pr.transfer_bytes,
                "page_sha256": hashlib.sha256(pr.data).hexdigest(),
            }
            if page_in_block in (0, 1):
                oob = pr.data[geometry.page_size:]
                bad, markers = inspect_bad_block_markers(oob, geometry, prof)
                entry["factory_bb_marker_page%d" % page_in_block] = markers[0] if markers else None
                entry["factory_bb_bad_page%d" % page_in_block] = bool(bad)
            page_info.append(entry)
        pass_buffers.append(buf)
        pass_page_info.append(page_info)

    # Dual-pass byte equality (length + SHA-256).
    pass_hashes = [hashlib.sha256(bytes(b)).hexdigest() for b in pass_buffers]
    for i in range(1, len(pass_hashes)):
        if len(pass_buffers[i]) != len(pass_buffers[0]):
            raise VerificationError(
                "dual-pass length mismatch: %d vs %d"
                % (len(pass_buffers[0]), len(pass_buffers[i]))
            )
        if pass_buffers[i] != pass_buffers[0] or pass_hashes[i] != pass_hashes[0]:
            raise VerificationError(
                "dual-pass SHA-256 mismatch: %s vs %s"
                % (pass_hashes[0], pass_hashes[i])
            )

    dump_path = out / "spinand_raw_dump.bin"
    manifest_path = out / "spinand_raw_manifest.jsonl"
    hashes_path = out / "spinand_raw_pass_hashes.json"

    with tempfile.TemporaryDirectory(prefix=".spinand_raw.", dir=out) as staging:
        stage = Path(staging)
        with (stage / dump_path.name).open("wb") as fh:
            fh.write(pass_buffers[0])
            fh.flush()
            os.fsync(fh.fileno())
        with (stage / manifest_path.name).open("w", encoding="utf-8") as fh:
            for entry in pass_page_info[0]:
                fh.write(json.dumps(entry, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        with (stage / hashes_path.name).open("w", encoding="utf-8") as fh:
            json.dump({"passes": pass_hashes, "match": True}, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        for path in (dump_path, manifest_path, hashes_path):
            os.replace(stage / path.name, path)

    return DumpResult(
        dump_path=dump_path,
        manifest_path=manifest_path,
        page_count=geometry.total_pages,
        byte_count=len(pass_buffers[0]),
        sha256=pass_hashes[0],
        pass_hashes=pass_hashes,
    )


# ---------------------------------------------------------------------------
# Mock helpers re-exported for tests
# ---------------------------------------------------------------------------

__all__ = [
    "OPCODE_RDID",
    "OPCODE_GET_FEATURE",
    "OPCODE_FEATURE_PROTECT",
    "OPCODE_FEATURE_CONFIG",
    "OPCODE_FEATURE_STATUS",
    "OPCODE_READ_PAGE_TO_CACHE",
    "OPCODE_READ_FROM_CACHE",
    "READ_ONLY_ALLOWED",
    "ReadOnlyViolation",
    "TransferError",
    "EccUncorrectableError",
    "VerificationError",
    "ReadOnlyPolicy",
    "SpiNandGeometry",
    "EccProfile",
    "ProbeResult",
    "PageReadResult",
    "DumpResult",
    "FelSpiTransport",
    "MockSpiNandTransport",
    "probe_readonly",
    "read_raw_page",
    "dump_chip_verified",
    "verify_dump_passes",
    "inspect_bad_block_markers",
    "classify_page_ecc",
]


def verify_dump_passes(
    dump_a: Path,
    dump_b: Path,
    status_a: Path,
    status_b: Path,
    manifest: Path,
    *,
    page_size: int,
    spare_size: int,
    page_count: int,
    start_page: int = 0,
    pages_per_block: int = 64,
    expected_sha256: Optional[str] = None,
    profile: Optional[EccProfile] = None,
) -> dict:
    """Stream two passes and publish a manifest only after all checks succeed."""
    if not 0 < page_size <= 16384 or not 0 <= spare_size <= 1024:
        raise ValueError("invalid page or spare size")
    if not 0 <= start_page < ROW_LIMIT or not 0 < page_count <= ROW_LIMIT - start_page:
        raise ValueError("invalid page range")
    if not 0 < pages_per_block <= 1024:
        raise ValueError("invalid pages per block")
    if profile is not None:
        resolve_ecc_profile(profile=profile)
    if expected_sha256 is not None:
        expected_sha256 = expected_sha256.lower()
        if len(expected_sha256) != 64 or any(c not in "0123456789abcdef" for c in expected_sha256):
            raise ValueError("expected SHA-256 must be 64 hexadecimal digits")

    paths = tuple(map(Path, (dump_a, dump_b, status_a, status_b)))
    manifest = Path(manifest)
    if any(path.resolve() == manifest.resolve() or
           (manifest.exists() and manifest.samefile(path)) for path in paths):
        raise ValueError("manifest must not alias an input file")
    raw_size = page_size + spare_size
    dump_hashes = (hashlib.sha256(), hashlib.sha256())
    status_hashes = (hashlib.sha256(), hashlib.sha256())

    with tempfile.TemporaryDirectory(prefix=".spinand_manifest.", dir=manifest.parent) as staging:
        pending = Path(staging) / manifest.name
        with ExitStack() as stack:
            raw1, raw2, meta1, meta2 = [stack.enter_context(path.open("rb")) for path in paths]
            out = stack.enter_context(pending.open("w", encoding="utf-8"))
            for page in range(start_page, start_page + page_count):
                first, second = raw1.read(raw_size), raw2.read(raw_size)
                s1, s2 = meta1.read(1), meta2.read(1)
                if len(first) != raw_size or len(second) != raw_size or not s1 or not s2:
                    raise VerificationError(f"page {page}: truncated raw dump or status sidecar")
                if first != second:
                    raise VerificationError(f"page {page}: raw bytes differ")
                if s1 != s2:
                    raise VerificationError(f"page {page}: status bytes differ")
                status = s1[0]
                if status & 1:
                    raise VerificationError(f"page {page}: status still has OIP set")
                dump_hashes[0].update(first)
                dump_hashes[1].update(second)
                status_hashes[0].update(s1)
                status_hashes[1].update(s2)
                block, page_in_block = divmod(page, pages_per_block)
                entry = {
                    "page": page, "block": block, "page_in_block": page_in_block,
                    "transfer_bytes": raw_size, "ecc_status": status,
                    "page_sha256": hashlib.sha256(first).hexdigest(),
                }
                if profile is not None:
                    entry["ecc_class"] = profile.classify_ecc(status)
                if page_in_block in (0, 1):
                    marker = first[page_size] if spare_size else None
                    entry[f"factory_bb_marker_page{page_in_block}"] = marker
                    entry[f"factory_bb_bad_page{page_in_block}"] = None if marker is None else marker != 0xFF
                out.write(json.dumps(entry, sort_keys=True) + "\n")

            if any(stream.read(1) for stream in (raw1, raw2, meta1, meta2)):
                raise VerificationError("raw dump or status sidecar contains trailing data")
            digests = [obj.hexdigest() for obj in dump_hashes]
            status_digests = [obj.hexdigest() for obj in status_hashes]
            if digests[0] != digests[1] or status_digests[0] != status_digests[1]:
                raise VerificationError("dual-pass SHA-256 mismatch")
            if expected_sha256 is not None and digests[0] != expected_sha256:
                raise VerificationError("raw dump SHA-256 does not match the expected digest")
            out.flush()
            os.fsync(out.fileno())
        os.replace(pending, manifest)

    return {
        "start_page": start_page, "page_count": page_count, "byte_count": page_count * raw_size,
        "sha256": digests[0], "pass_hashes": digests, "status_pass_hashes": status_digests,
        "manifest": str(manifest),
    }


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    verify = actions.add_parser("verify-dump-passes", help="verify two dumper captures and write a manifest")
    for arg in ("dump-a", "dump-b", "status-a", "status-b", "manifest"):
        verify.add_argument(f"--{arg}", required=True, type=Path)
    for arg in ("page-size", "spare-size", "page-count"):
        verify.add_argument(f"--{arg}", required=True, type=int)
    verify.add_argument("--start-page", type=int, default=0)
    verify.add_argument("--pages-per-block", type=int, default=64)
    verify.add_argument("--expected-sha256")
    verify.add_argument("--jedec-id", help="hex JEDEC ID for ECC decoding")
    args = vars(parser.parse_args())
    del args["action"]
    jedec = args.pop("jedec_id")
    try:
        if jedec is not None:
            args["profile"] = resolve_ecc_profile(bytes.fromhex(jedec))
        report = verify_dump_passes(**args)
    except (OSError, ValueError, VerificationError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
