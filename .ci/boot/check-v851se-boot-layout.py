#!/usr/bin/env python3
"""Offline V851SE candidate boot-layout feasibility checker; never proves boot.

Models four independent limits of a candidate layout and rejects any layout
that silently conflates them:

* the aligned FIT extent, including external payload data that lives past the
  FDT structure;
* the bootloader *read* window, kept separate from the FIT slot/staging
  capacity (a FIT can fit the slot and still be truncated by the read);
* UBI geometry, including two header pages per PEB and a bad-block reserve;
* distinct named UBI volumes with one read-only root and one writable
  persistent volume, plus an explicit root handoff.

Every number is an explicit input. This module intentionally carries no board
or diagnostic geometry defaults. Exit zero means only that the synthetic
assumptions are internally consistent: it is never evidence of bootability,
physical media behaviour or a flashable image.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path

STATUS = 'PASS_SOURCE_PRECONDITIONS_NOT_BOOTABLE'


class LayoutError(ValueError):
    """A candidate layout breaks a modelled limit or is internally inconsistent."""


def align_up(value: int, alignment: int) -> int:
    if alignment <= 0 or alignment & (alignment - 1):
        raise LayoutError('alignment must be a positive power of two')
    if value < 0:
        raise LayoutError('cannot align a negative value')
    return (value + alignment - 1) & ~(alignment - 1)


@dataclass(frozen=True)
class FitPayload:
    """One FIT image payload placed at an absolute offset in the FIT blob."""

    identity: str
    offset: int
    size: int
    external: bool

    def __post_init__(self) -> None:
        if not self.identity:
            raise LayoutError('FIT payload identity must be nonempty')
        if self.size <= 0:
            raise LayoutError(f'FIT payload size must be positive: {self.identity}')
        if self.offset < 0:
            raise LayoutError(f'FIT payload offset must be nonnegative: {self.identity}')

    @property
    def end(self) -> int:
        return self.offset + self.size


@dataclass(frozen=True)
class FitLayout:
    """FDT structure size plus every payload extent that the loader stages."""

    header_bytes: int
    payloads: tuple[FitPayload, ...] = ()
    alignment: int = 4

    def __post_init__(self) -> None:
        if self.header_bytes <= 0:
            raise LayoutError('FIT header size must be positive')
        if self.alignment <= 0 or self.alignment & (self.alignment - 1):
            raise LayoutError('alignment must be a positive power of two')
        identities = [payload.identity for payload in self.payloads]
        if len(set(identities)) != len(identities):
            raise LayoutError('duplicate FIT payload identity')
        for payload in self.payloads:
            if payload.external:
                if payload.offset < self.header_bytes:
                    raise LayoutError(
                        f'external FIT payload overlaps the FDT structure: {payload.identity}')
                if payload.offset % self.alignment:
                    raise LayoutError(
                        f'unaligned external FIT payload: {payload.identity}')
            elif payload.end > self.header_bytes:
                raise LayoutError(
                    f'embedded FIT payload exceeds the FDT structure: {payload.identity}')
        ordered = sorted(self.payloads, key=lambda payload: payload.offset)
        for previous, current in zip(ordered, ordered[1:]):
            if previous.end > current.offset:
                raise LayoutError('overlapping FIT payload extents')

    @property
    def required_bytes(self) -> int:
        end = max([self.header_bytes, *(payload.end for payload in self.payloads)])
        return align_up(end, self.alignment)

    @property
    def external_payloads(self) -> int:
        return sum(payload.external for payload in self.payloads)

    def check_available(self, available_bytes: int) -> None:
        """Reject a FIT file that is shorter than its declared aligned extent."""
        if available_bytes < 0:
            raise LayoutError('available FIT bytes must be nonnegative')
        if available_bytes < self.required_bytes:
            raise LayoutError(
                f'truncated FIT: {available_bytes} available bytes are below the '
                f'{self.required_bytes}-byte aligned extent')


@dataclass(frozen=True)
class LoaderWindow:
    """The bootloader read window and the slot it stages into, kept separate."""

    read_bytes: int
    slot_bytes: int
    read_offset: int = 0

    def __post_init__(self) -> None:
        if self.read_bytes <= 0:
            raise LayoutError('loader read length must be positive')
        if self.slot_bytes <= 0:
            raise LayoutError('FIT slot capacity must be positive')
        if self.read_bytes > self.slot_bytes:
            raise LayoutError('loader read window exceeds FIT slot capacity')
        if self.read_offset < 0:
            raise LayoutError('loader read offset must be nonnegative')
        if self.read_offset + self.read_bytes > self.slot_bytes:
            raise LayoutError('loader read window is not inside the FIT slot')

    def check(self, fit_bytes: int) -> None:
        if fit_bytes <= 0:
            raise LayoutError('FIT extent must be positive')
        if fit_bytes > self.read_bytes:
            raise LayoutError(
                f'FIT aligned extent {fit_bytes} exceeds the loader read window '
                f'{self.read_bytes}')
        if self.read_offset + fit_bytes > self.slot_bytes:
            raise LayoutError(
                f'FIT aligned extent {fit_bytes} exceeds the FIT slot capacity '
                f'{self.slot_bytes} at offset {self.read_offset}')


@dataclass(frozen=True)
class UbiGeometry:
    """UBI on one MTD: two header pages per PEB plus a bad-block reserve."""

    page_size: int
    peb_size: int
    total_pebs: int
    bad_block_max: int
    layout_overhead_pebs: int = 0

    def __post_init__(self) -> None:
        if self.page_size <= 0:
            raise LayoutError('NAND page size must be positive')
        if self.peb_size <= 0:
            raise LayoutError('PEB size must be positive')
        if self.peb_size % self.page_size:
            raise LayoutError('PEB size must be a multiple of page size')
        if self.peb_size <= 2 * self.page_size:
            raise LayoutError('PEB is too small for two UBI header pages')
        if self.total_pebs <= 0:
            raise LayoutError('total PEB count must be positive')
        if not 0 <= self.bad_block_max < self.total_pebs:
            raise LayoutError('bad-block reserve must be below total PEBs')
        if self.layout_overhead_pebs < 0:
            raise LayoutError('UBI layout overhead must be nonnegative')
        if self.bad_block_max + self.layout_overhead_pebs >= self.total_pebs:
            raise LayoutError('no usable PEBs remain after bad-block/layout overhead')

    @property
    def data_pages_per_peb(self) -> int:
        return self.peb_size // self.page_size - 2

    @property
    def leb_size(self) -> int:
        return self.peb_size - 2 * self.page_size

    @property
    def usable_pebs(self) -> int:
        return self.total_pebs - self.bad_block_max - self.layout_overhead_pebs

    @property
    def usable_bytes(self) -> int:
        return self.usable_pebs * self.leb_size


@dataclass(frozen=True)
class UbiVolume:
    """A named volume on the UBI device; identity is the name, not the order."""

    name: str
    role: str
    size_bytes: int
    read_only: bool
    mountpoint: str

    def __post_init__(self) -> None:
        if not self.name:
            raise LayoutError('UBI volume name must be nonempty')
        if not self.mountpoint:
            raise LayoutError(f'UBI volume mountpoint must be nonempty: {self.name}')
        if self.size_bytes <= 0:
            raise LayoutError(f'UBI volume size must be positive: {self.name}')
        if self.role == 'rootfs':
            if not self.read_only:
                raise LayoutError('rootfs volume must be read-only')
            if self.mountpoint != '/':
                raise LayoutError('rootfs volume must be mounted at /')
        elif self.role == 'persist':
            if self.read_only:
                raise LayoutError('persistent volume must be writable')
            if self.mountpoint == '/':
                raise LayoutError('persistent volume must not be mounted as root')
        else:
            raise LayoutError(f'unknown UBI volume role: {self.role}')

    def required_lebs(self, leb_size: int) -> int:
        if leb_size <= 0:
            raise LayoutError('LEB size must be positive')
        return (self.size_bytes + leb_size - 1) // leb_size


@dataclass(frozen=True)
class BootHandoff:
    """How the staged FIT hands control to the read-only root volume."""

    root_volume: str
    persist_volume: str
    root_spec: str
    fit_ramdisk: str | None = None


def check_volumes(volumes: tuple[UbiVolume, ...],
                  geometry: UbiGeometry) -> dict[str, object]:
    if not volumes:
        raise LayoutError('no UBI volumes')
    names = [volume.name for volume in volumes]
    if len(set(names)) != len(names):
        raise LayoutError('duplicate UBI volume name')
    mounts = [volume.mountpoint for volume in volumes]
    if len(set(mounts)) != len(mounts):
        raise LayoutError('duplicate UBI mountpoint')
    roots = [volume for volume in volumes if volume.role == 'rootfs']
    persists = [volume for volume in volumes if volume.role == 'persist']
    if len(roots) != 1:
        raise LayoutError('exactly one rootfs volume is required')
    if len(persists) != 1:
        raise LayoutError('exactly one persistent volume is required')
    used_lebs = sum(volume.required_lebs(geometry.leb_size) for volume in volumes)
    if used_lebs > geometry.usable_pebs:
        raise LayoutError(
            f'UBI volume capacity {used_lebs} LEBs exceeds {geometry.usable_pebs} '
            f'usable PEBs after bad-block/header overhead')
    return {
        'volumes': [
            {
                'name': volume.name,
                'role': volume.role,
                'read_only': volume.read_only,
                'mountpoint': volume.mountpoint,
                'size_bytes': volume.size_bytes,
                'required_lebs': volume.required_lebs(geometry.leb_size),
            }
            for volume in volumes
        ],
        'volume_lebs': used_lebs,
        'usable_pebs': geometry.usable_pebs,
        'headroom_lebs': geometry.usable_pebs - used_lebs,
        'root_volume': roots[0].name,
        'persist_volume': persists[0].name,
    }


def check_handoff(handoff: BootHandoff, fit: FitLayout,
                  volumes: dict[str, object]) -> dict[str, object]:
    root = volumes['root_volume']
    persist = volumes['persist_volume']
    if not handoff.root_spec:
        raise LayoutError('boot handoff root specification must be nonempty')
    if handoff.root_volume != root:
        raise LayoutError('boot handoff root volume is not the rootfs volume')
    if handoff.persist_volume != persist:
        raise LayoutError('boot handoff persistent volume is not the persistent volume')
    if persist != root and persist in handoff.root_spec:
        raise LayoutError('boot handoff must not use the persistent volume as root')
    if root not in handoff.root_spec:
        raise LayoutError('boot handoff does not reference the root volume')
    identities = {payload.identity for payload in fit.payloads}
    if handoff.fit_ramdisk is not None and handoff.fit_ramdisk not in identities:
        raise LayoutError('boot handoff declares a ramdisk missing from the FIT')
    return {
        'root_volume': root,
        'persist_volume': persist,
        'root_spec': handoff.root_spec,
        'fit_ramdisk': handoff.fit_ramdisk,
        'ramdisk_present': handoff.fit_ramdisk is None or handoff.fit_ramdisk in identities,
    }


def verify_layout(*, fit: FitLayout, loader: LoaderWindow, ubi: UbiGeometry,
                  volumes: tuple[UbiVolume, ...], handoff: BootHandoff,
                  available_fit_bytes: int | None = None) -> dict[str, object]:
    """Check one fully parameterised candidate; never asserts bootability."""
    if available_fit_bytes is not None:
        fit.check_available(available_fit_bytes)
    extent = fit.required_bytes
    loader.check(extent)
    checked = check_volumes(volumes, ubi)
    handoff_report = check_handoff(handoff, fit, checked)
    return {
        'status': STATUS,
        'fit': {
            'header_bytes': fit.header_bytes,
            'aligned_extent_bytes': extent,
            'alignment': fit.alignment,
            'payload_count': len(fit.payloads),
            'external_payloads': fit.external_payloads,
        },
        'loader': {
            'read_bytes': loader.read_bytes,
            'slot_bytes': loader.slot_bytes,
            'read_offset': loader.read_offset,
            'read_headroom_bytes': loader.read_bytes - extent,
            'slot_headroom_bytes': loader.slot_bytes - loader.read_offset - extent,
        },
        'ubi': {
            'page_size': ubi.page_size,
            'peb_size': ubi.peb_size,
            'data_pages_per_peb': ubi.data_pages_per_peb,
            'leb_size': ubi.leb_size,
            'total_pebs': ubi.total_pebs,
            'bad_block_max': ubi.bad_block_max,
            'layout_overhead_pebs': ubi.layout_overhead_pebs,
            'usable_pebs': ubi.usable_pebs,
            'usable_bytes': ubi.usable_bytes,
        },
        'capacity': {
            'volume_lebs': checked['volume_lebs'],
            'usable_pebs': checked['usable_pebs'],
            'headroom_lebs': checked['headroom_lebs'],
        },
        'volumes': checked['volumes'],
        'handoff': handoff_report,
        'board_defaults_applied': False,
        'bootability_verified': False,
        'physical_media_verified': False,
        'flashable': False,
    }


def parse_spec(document: dict[str, object]) -> dict[str, object]:
    """Build checker inputs from an explicit JSON document; no hidden defaults."""
    try:
        fit_doc = document['fit']
        loader_doc = document['loader']
        ubi_doc = document['ubi']
        volumes_doc = document['volumes']
        handoff_doc = document['handoff']
        fit = FitLayout(
            header_bytes=int(fit_doc['header_bytes']),
            payloads=tuple(
                FitPayload(identity=str(payload['identity']),
                           offset=int(payload['offset']),
                           size=int(payload['size']),
                           external=bool(payload['external']))
                for payload in fit_doc.get('payloads', [])),
            alignment=int(fit_doc.get('alignment', 4)))
        loader = LoaderWindow(read_bytes=int(loader_doc['read_bytes']),
                              slot_bytes=int(loader_doc['slot_bytes']),
                              read_offset=int(loader_doc.get('read_offset', 0)))
        ubi = UbiGeometry(page_size=int(ubi_doc['page_size']),
                          peb_size=int(ubi_doc['peb_size']),
                          total_pebs=int(ubi_doc['total_pebs']),
                          bad_block_max=int(ubi_doc['bad_block_max']),
                          layout_overhead_pebs=int(ubi_doc.get('layout_overhead_pebs', 0)))
        volumes = tuple(
            UbiVolume(name=str(volume['name']), role=str(volume['role']),
                      size_bytes=int(volume['size_bytes']),
                      read_only=bool(volume['read_only']),
                      mountpoint=str(volume['mountpoint']))
            for volume in volumes_doc)
        handoff = BootHandoff(root_volume=str(handoff_doc['root_volume']),
                              persist_volume=str(handoff_doc['persist_volume']),
                              root_spec=str(handoff_doc['root_spec']),
                              fit_ramdisk=(None if handoff_doc.get('fit_ramdisk') is None
                                           else str(handoff_doc['fit_ramdisk'])))
    except (KeyError, TypeError) as exc:
        raise LayoutError(f'incomplete layout document: {exc}') from exc
    available = document.get('available_fit_bytes')
    return {'fit': fit, 'loader': loader, 'ubi': ubi, 'volumes': volumes,
            'handoff': handoff,
            'available_fit_bytes': None if available is None else int(available)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spec', required=True, type=Path,
                        help='explicit JSON layout document; no media is touched')
    parser.add_argument('--json', action='store_true', help='emit the full report')
    args = parser.parse_args()
    try:
        report = verify_layout(**parse_spec(json.loads(args.spec.read_text())))
    except (OSError, json.JSONDecodeError, LayoutError) as exc:
        parser.exit(1, f'V851SE boot-layout check failed: {exc}\n')
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f'V851SE boot-layout: {report["status"]} (synthetic only, NOT bootable)')
        print(f'FIT {report["fit"]["aligned_extent_bytes"]} B; '
              f'loader read {report["loader"]["read_bytes"]} B; '
              f'slot {report["loader"]["slot_bytes"]} B')
        print(f'UBI LEB {report["ubi"]["leb_size"]} B x {report["ubi"]["usable_pebs"]} usable PEBs; '
              f'{report["capacity"]["volume_lebs"]} LEBs in volumes')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
