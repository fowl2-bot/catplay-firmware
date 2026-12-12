#!/usr/bin/env python3
"""Offline adapter: measure a FIT's real extents and feed the #996 layout checker.

Derives the FDT size and every external payload extent from a given
(synthetic or locally generated) FIT using the existing libfdt-backed ``Fdt``
reader in ``check-v851se-fit.py`` (no second FDT parser), then reuses the
``FitLayout`` / ``LoaderWindow`` logic of ``check-v851se-boot-layout.py`` to
reject:

* external data that does not fit in the file, overlaps the FDT structure or
  has a bad offset/length;
* misaligned or overlapping payload extents;
* a file shorter than its aligned extent (truncated external data);
* an aligned extent larger than the *explicit* loader read window, even when
  the slot capacity and the apparent file size would both accept it;
* optional caller-supplied manifest claims that disagree with the measurement.

The loader read window and slot capacity are mandatory explicit inputs: this
module carries no board or diagnostic geometry defaults. Exit zero means only
that the measured extents are consistent with the supplied synthetic limits:
it never proves hashes, bootability, physical media behaviour or flashability.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import sys


def _load(filename: str, name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve annotations through sys.modules during class creation.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


fit_check = _load('check-v851se-fit.py', 'v851se_fit_extents_fit_reader')
layout = _load('check-v851se-boot-layout.py', 'v851se_fit_extents_layout')
LayoutError = layout.LayoutError

CLAIM_KEYS = frozenset({'fit_file_bytes', 'fdt_bytes', 'aligned_extent_bytes', 'payloads'})


def measure_fit(data: bytes, library: str | None = None,
                tree_factory=None) -> tuple[int, int, list, int]:
    """Return ``(file_bytes, fdt_bytes, external_payloads, embedded_count)``.

    ``tree_factory`` exists so offline logic tests can run without libfdt; the
    default is the upstream-libfdt-backed ``Fdt`` reader.
    """
    if not data:
        raise LayoutError('FIT input is empty')
    try:
        tree = (tree_factory or fit_check.Fdt)(data, library)
        images = list(tree.children(tree.path('/images')))
        if not images:
            raise LayoutError('FIT contains no images')
        payloads = []
        embedded = 0
        for node in images:
            identity = tree.name(node)
            inline = tree.prop(node, 'data')
            position = tree.prop(node, 'data-position')
            offset = tree.prop(node, 'data-offset')
            if inline is not None and (position is not None or offset is not None) \
                    or position is not None and offset is not None:
                raise LayoutError(f'ambiguous embedded/external FIT data: {identity}')
            if position is None and offset is None:
                if not inline:
                    raise LayoutError(f'FIT image has no or empty data: {identity}')
                embedded += 1  # lives inside the FDT structure, already in fdt_bytes
                continue
            size = fit_check.u32(tree.prop(node, 'data-size'), 'data-size')
            if not size:
                raise LayoutError(f'empty FIT external data: {identity}')
            # Same placement rule as check-v851se-fit.py image_bytes():
            # data-position is absolute, data-offset follows the 4-byte-aligned FDT.
            absolute = (fit_check.u32(position, 'data-position') if position is not None
                        else ((tree.total + 3) & ~3) + fit_check.u32(offset, 'data-offset'))
            if absolute < tree.total:
                raise LayoutError(f'FIT external data overlaps the FDT structure: {identity}')
            if absolute > len(data) or size > len(data) - absolute:
                raise LayoutError(
                    f'FIT external data {identity} extent {absolute}+{size} exceeds '
                    f'the {len(data)}-byte file')
            payloads.append(layout.FitPayload(identity=identity, offset=absolute,
                                              size=size, external=True))
        return len(data), tree.total, payloads, embedded
    except (ValueError, RuntimeError, OSError) as exc:
        if isinstance(exc, LayoutError):
            raise
        raise LayoutError(f'cannot measure FIT: {exc}') from exc


def check_claims(claims: object, measured: dict[str, object]) -> int:
    """Reject manifest claims that disagree with the measurement; return count."""
    if not isinstance(claims, dict):
        raise LayoutError('manifest claims must be a JSON object')
    unknown = sorted(set(claims) - CLAIM_KEYS)
    if unknown:
        raise LayoutError(f'unknown manifest claim: {", ".join(unknown)}')
    if not claims:
        raise LayoutError('manifest claims are empty')
    for key, claimed in claims.items():
        actual = measured[key]
        if key == 'payloads':
            try:
                claimed = sorted(({'identity': str(p['identity']), 'offset': int(p['offset']),
                                   'size': int(p['size']), 'external': bool(p['external'])}
                                  for p in claimed), key=lambda p: p['identity'])
            except (KeyError, TypeError, ValueError) as exc:
                raise LayoutError(f'malformed payload manifest claim: {exc}') from exc
        if claimed != actual:
            raise LayoutError(
                f'manifest claim mismatch for {key}: claimed {claimed!r}, measured {actual!r}')
    return len(claims)


def verify_fit_extents(data: bytes, *, read_bytes: int, slot_bytes: int,
                       read_offset: int = 0, alignment: int = 4,
                       library: str | None = None, claims: object = None,
                       tree_factory=None) -> dict[str, object]:
    file_bytes, fdt_bytes, payloads, embedded = measure_fit(data, library, tree_factory)
    fit = layout.FitLayout(header_bytes=fdt_bytes, payloads=tuple(payloads),
                           alignment=alignment)
    loader = layout.LoaderWindow(read_bytes=read_bytes, slot_bytes=slot_bytes,
                                 read_offset=read_offset)
    fit.check_available(file_bytes)  # truncated file vs aligned extent
    extent = fit.required_bytes
    measured = {
        'fit_file_bytes': file_bytes,
        'fdt_bytes': fdt_bytes,
        'aligned_extent_bytes': extent,
        'payloads': sorted(({'identity': p.identity, 'offset': p.offset,
                             'size': p.size, 'external': p.external} for p in payloads),
                           key=lambda p: p['identity']),
    }
    claims_checked = 0 if claims is None else check_claims(claims, measured)
    loader.check(extent)  # truncated loader read, independent of slot/file size
    return {
        'status': layout.STATUS,
        'measured': measured,
        'embedded_payloads': embedded,
        'external_payloads': len(payloads),
        'alignment': alignment,
        'loader': {
            'read_bytes': read_bytes,
            'slot_bytes': slot_bytes,
            'read_offset': read_offset,
            'read_headroom_bytes': read_bytes - extent,
            'slot_headroom_bytes': slot_bytes - read_offset - extent,
        },
        'manifest_claims_checked': claims_checked,
        'hashes_verified': False,
        'board_defaults_applied': False,
        'bootability_verified': False,
        'flashable': False,
    }


def _int(text: str) -> int:
    try:
        return int(text, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f'not an integer: {text}') from exc


def main(argv: list[str] | None = None, *, tree_factory=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fit', required=True, type=Path,
                        help='local FIT to measure; never uploaded')
    parser.add_argument('--loader-read-bytes', required=True, type=_int,
                        help='explicit bootloader read length')
    parser.add_argument('--slot-bytes', required=True, type=_int,
                        help='explicit FIT slot capacity, independent of the read length')
    parser.add_argument('--read-offset', type=_int, default=0)
    parser.add_argument('--alignment', type=_int, default=4,
                        help='external payload/extent alignment (power of two)')
    parser.add_argument('--claims', type=Path,
                        help='optional JSON manifest claims compared with the measurement')
    parser.add_argument('--libfdt', help='explicit installed libfdt.so.1 path')
    parser.add_argument('--json', action='store_true', help='emit the full report')
    args = parser.parse_args(argv)
    try:
        claims = None if args.claims is None else json.loads(args.claims.read_text())
        report = verify_fit_extents(
            args.fit.read_bytes(), read_bytes=args.loader_read_bytes,
            slot_bytes=args.slot_bytes, read_offset=args.read_offset,
            alignment=args.alignment, library=args.libfdt, claims=claims,
            tree_factory=tree_factory)
    except (OSError, json.JSONDecodeError, LayoutError) as exc:
        print(f'V851SE FIT-extent check failed: {exc}', file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        measured = report['measured']
        print(f'V851SE FIT extents: {report["status"]} (synthetic only, NOT bootable)')
        print(f'FDT {measured["fdt_bytes"]} B; aligned extent {measured["aligned_extent_bytes"]} B; '
              f'file {measured["fit_file_bytes"]} B; {report["external_payloads"]} external payload(s)')
        print(f'loader read {report["loader"]["read_bytes"]} B '
              f'(headroom {report["loader"]["read_headroom_bytes"]} B); '
              f'slot {report["loader"]["slot_bytes"]} B')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
