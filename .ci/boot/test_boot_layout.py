"""Synthetic tests for the offline V851SE boot-layout checker.

No firmware payload, NAND image, UBI image or device is used. Every geometry
value is an explicit fixture parameter; the 9 MiB read / 16 MiB slot pair is
the acceptance case from #996, not a board default.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
import unittest

SCRIPT = Path(__file__).with_name('check-v851se-boot-layout.py')
spec = importlib.util.spec_from_file_location('v851se_boot_layout_check', SCRIPT)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
# dataclasses resolve annotations through sys.modules during class creation.
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

MIB = 1024 * 1024
HEADER = 0x1000
READ_9M = 9 * MIB
SLOT_16M = 16 * MIB


def fit(*, header=HEADER, payloads=(), alignment=4):
    return mod.FitLayout(header_bytes=header, payloads=tuple(payloads),
                         alignment=alignment)


def payload(identity='kernel', offset=0x2000, size=0x1000, external=True):
    return mod.FitPayload(identity=identity, offset=offset, size=size,
                          external=external)


def loader(*, read=READ_9M, slot=SLOT_16M, offset=0):
    return mod.LoaderWindow(read_bytes=read, slot_bytes=slot, read_offset=offset)


def ubi(*, page=2048, peb=128 * 1024, total=512, bad=10, overhead=2):
    return mod.UbiGeometry(page_size=page, peb_size=peb, total_pebs=total,
                           bad_block_max=bad, layout_overhead_pebs=overhead)


def root(size=32 * MIB):
    return mod.UbiVolume('rootfs', 'rootfs', size, True, '/')


def persist(size=16 * MIB, name='persist', mount='/persist'):
    return mod.UbiVolume(name, 'persist', size, False, mount)


def handoff(*, root_volume='rootfs', persist_volume='persist',
            root_spec='ubi0:rootfs', ramdisk='initramfs'):
    return mod.BootHandoff(root_volume, persist_volume, root_spec, ramdisk)


def verify(**overrides):
    kwargs = dict(
        fit=fit(payloads=(payload(identity='initramfs', offset=0x2000),)),
        loader=loader(), ubi=ubi(), volumes=(root(), persist()),
        handoff=handoff())
    kwargs.update(overrides)
    return mod.verify_layout(**kwargs)


class AlignmentTests(unittest.TestCase):
    def test_align_up_rounds_to_power_of_two(self):
        self.assertEqual(mod.align_up(0, 4), 0)
        self.assertEqual(mod.align_up(1, 4), 4)
        self.assertEqual(mod.align_up(0x1000, 0x1000), 0x1000)
        self.assertEqual(mod.align_up(0x1001, 0x1000), 0x2000)

    def test_non_power_of_two_alignment_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'positive power of two'):
            mod.align_up(1, 3)

    def test_negative_value_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'negative'):
            mod.align_up(-1, 4)


class FitExtentTests(unittest.TestCase):
    def test_header_only_extent_is_aligned(self):
        self.assertEqual(fit(header=1001).required_bytes, 1004)

    def test_external_payload_extends_extent_past_header(self):
        layout = fit(payloads=(payload(offset=0x2000, size=0x123),))
        self.assertEqual(layout.required_bytes, 0x2124)
        self.assertEqual(layout.external_payloads, 1)

    def test_embedded_payload_does_not_extend_extent(self):
        layout = fit(payloads=(payload(offset=0x100, size=0x100, external=False),))
        self.assertEqual(layout.required_bytes, HEADER)

    def test_external_payload_inside_header_is_wrong_backing(self):
        with self.assertRaisesRegex(mod.LayoutError, 'external FIT payload overlaps'):
            fit(payloads=(payload(offset=0x800),))

    def test_embedded_payload_past_header_is_wrong_backing(self):
        with self.assertRaisesRegex(mod.LayoutError, 'embedded FIT payload exceeds'):
            fit(payloads=(payload(offset=0xF00, size=0x200, external=False),))

    def test_duplicate_payload_identity_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'duplicate FIT payload identity'):
            fit(payloads=(payload(identity='kernel', offset=0x2000),
                          payload(identity='kernel', offset=0x3000)))

    def test_overlapping_payload_extents_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'overlapping FIT payload'):
            fit(payloads=(payload(identity='a', offset=0x2000, size=0x100),
                          payload(identity='b', offset=0x2048, size=0x100)))

    def test_unaligned_external_payload_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'unaligned external FIT payload'):
            fit(payloads=(payload(offset=0x2002),))

    def test_empty_identity_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'identity must be nonempty'):
            payload(identity='')

    def test_zero_size_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'size must be positive'):
            payload(size=0)

    def test_negative_offset_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'offset must be nonnegative'):
            payload(offset=-4)

    def test_truncated_available_bytes_rejected(self):
        layout = fit(payloads=(payload(offset=0x2000, size=0x123),))
        with self.assertRaisesRegex(mod.LayoutError, 'truncated FIT'):
            layout.check_available(layout.required_bytes - 1)

    def test_exact_available_bytes_accepted(self):
        layout = fit(payloads=(payload(offset=0x2000, size=0x123),))
        layout.check_available(layout.required_bytes)


class LoaderWindowTests(unittest.TestCase):
    def test_small_fit_fits_both_read_and_slot(self):
        loader().check(0x3000)

    def test_fit_that_fits_16m_slot_can_still_exceed_9m_read(self):
        # 9 MiB + one page: well inside the 16 MiB slot, past the 9 MiB read.
        extent = READ_9M + 0x1000
        self.assertLess(extent, SLOT_16M)
        with self.assertRaisesRegex(mod.LayoutError, 'exceeds the loader read window'):
            loader().check(extent)
        loader(read=SLOT_16M).check(extent)

    def test_fit_exceeding_slot_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'exceeds the loader read window'):
            loader(read=SLOT_16M).check(SLOT_16M + 4)

    def test_read_window_larger_than_slot_is_inconsistent(self):
        with self.assertRaisesRegex(mod.LayoutError, 'read window exceeds FIT slot'):
            loader(read=SLOT_16M + 1)

    def test_read_window_outside_slot_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'not inside the FIT slot'):
            loader(read=8 * MIB, slot=SLOT_16M, offset=10 * MIB)

    def test_zero_read_length_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'read length must be positive'):
            loader(read=0)

    def test_zero_slot_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'slot capacity must be positive'):
            loader(slot=0)


class UbiGeometryTests(unittest.TestCase):
    def test_leb_excludes_two_header_pages(self):
        geometry = ubi()
        self.assertEqual(geometry.leb_size, 128 * 1024 - 2 * 2048)
        self.assertEqual(geometry.data_pages_per_peb, 64 - 2)

    def test_usable_pebs_subtract_bad_blocks_and_overhead(self):
        geometry = ubi(total=100, bad=10, overhead=2)
        self.assertEqual(geometry.usable_pebs, 88)
        self.assertEqual(geometry.usable_bytes, 88 * (128 * 1024 - 2 * 2048))

    def test_peb_not_page_multiple_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'multiple of page size'):
            ubi(peb=128 * 1024 + 1)

    def test_peb_too_small_for_headers_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'too small for two UBI header'):
            ubi(page=2048, peb=4096)

    def test_bad_block_reserve_at_total_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'bad-block reserve'):
            ubi(total=10, bad=10, overhead=0)

    def test_negative_overhead_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'overhead must be nonnegative'):
            ubi(overhead=-1)

    def test_zero_total_pebs_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'total PEB count'):
            ubi(total=0, bad=0, overhead=0)

    def test_no_usable_pebs_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'no usable PEBs'):
            ubi(total=10, bad=9, overhead=1)


class VolumeTests(unittest.TestCase):
    def test_read_only_root_and_writable_persist_on_same_ubi(self):
        report = verify()
        self.assertEqual(report['handoff']['root_volume'], 'rootfs')
        self.assertEqual(report['handoff']['persist_volume'], 'persist')
        roles = {volume['role']: volume for volume in report['volumes']}
        self.assertTrue(roles['rootfs']['read_only'])
        self.assertEqual(roles['rootfs']['mountpoint'], '/')
        self.assertFalse(roles['persist']['read_only'])
        self.assertEqual(roles['persist']['mountpoint'], '/persist')

    def test_no_volumes_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'no UBI volumes'):
            mod.check_volumes((), ubi())

    def test_duplicate_volume_name_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'duplicate UBI volume name'):
            mod.check_volumes((root(), persist(name='rootfs')), ubi())

    def test_duplicate_mountpoint_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'duplicate UBI mountpoint'):
            mod.check_volumes((root(), persist(name='p1', mount='/persist'),
                               persist(name='p2', mount='/persist')), ubi())

    def test_missing_rootfs_volume_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'exactly one rootfs'):
            mod.check_volumes((persist(),), ubi())

    def test_two_persistent_volumes_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'exactly one persistent'):
            mod.check_volumes((root(), persist(name='p1', mount='/p1'),
                               persist(name='p2', mount='/p2')), ubi())

    def test_writable_rootfs_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'rootfs volume must be read-only'):
            mod.UbiVolume('rootfs', 'rootfs', MIB, False, '/')

    def test_read_only_persist_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'persistent volume must be writable'):
            mod.UbiVolume('persist', 'persist', MIB, True, '/persist')

    def test_persist_mounted_as_root_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'must not be mounted as root'):
            mod.UbiVolume('persist', 'persist', MIB, False, '/')

    def test_unknown_volume_role_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'unknown UBI volume role'):
            mod.UbiVolume('misc', 'misc', MIB, False, '/misc')

    def test_capacity_exhausted_after_overhead_rejected(self):
        geometry = ubi(total=100, bad=10, overhead=2)
        leb = geometry.leb_size
        volumes = (root(size=64 * leb), persist(size=26 * leb))
        with self.assertRaisesRegex(mod.LayoutError, 'exceeds 88 usable PEBs'):
            mod.check_volumes(volumes, geometry)

    def test_same_volumes_fit_without_bad_block_and_header_reserve(self):
        # The raw PEB count is enough, so only the UBI overhead rejects it above.
        geometry = ubi(total=100, bad=0, overhead=0)
        leb = geometry.leb_size
        report = mod.check_volumes((root(size=64 * leb), persist(size=26 * leb)),
                                   geometry)
        self.assertEqual(report['volume_lebs'], 90)
        self.assertEqual(report['headroom_lebs'], 10)

    def test_exact_capacity_accepted(self):
        geometry = ubi(total=100, bad=10, overhead=2)
        leb = geometry.leb_size
        report = mod.check_volumes((root(size=64 * leb), persist(size=24 * leb)),
                                   geometry)
        self.assertEqual(report['headroom_lebs'], 0)


class HandoffTests(unittest.TestCase):
    def test_ramdisk_handoff_present(self):
        report = verify()
        self.assertTrue(report['handoff']['ramdisk_present'])
        self.assertEqual(report['handoff']['root_spec'], 'ubi0:rootfs')

    def test_no_ramdisk_declared_makes_no_claim(self):
        report = verify(handoff=handoff(ramdisk=None))
        self.assertTrue(report['handoff']['ramdisk_present'])

    def test_declared_ramdisk_missing_from_fit_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'ramdisk missing from the FIT'):
            verify(handoff=handoff(ramdisk='recovery'))

    def test_unknown_root_volume_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'root volume is not the rootfs'):
            verify(handoff=handoff(root_volume='ghost'))

    def test_unknown_persist_volume_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'persistent volume is not'):
            verify(handoff=handoff(persist_volume='ghost'))

    def test_persist_used_as_root_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'must not use the persistent volume as root'):
            verify(handoff=handoff(root_spec='ubi0:persist'))

    def test_root_spec_not_referencing_root_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'does not reference the root volume'):
            verify(handoff=handoff(root_spec='ubi0:something-else'))

    def test_empty_root_spec_rejected(self):
        with self.assertRaisesRegex(mod.LayoutError, 'root specification must be nonempty'):
            verify(handoff=handoff(root_spec=''))


class VerifyReportTests(unittest.TestCase):
    def test_success_is_source_only_and_not_bootable(self):
        report = verify()
        self.assertEqual(report['status'], 'PASS_SOURCE_PRECONDITIONS_NOT_BOOTABLE')
        self.assertFalse(report['board_defaults_applied'])
        self.assertFalse(report['bootability_verified'])
        self.assertFalse(report['physical_media_verified'])
        self.assertFalse(report['flashable'])
        self.assertEqual(report['loader']['read_bytes'], READ_9M)
        self.assertEqual(report['loader']['slot_bytes'], SLOT_16M)
        self.assertEqual(report['loader']['read_headroom_bytes'],
                         READ_9M - report['fit']['aligned_extent_bytes'])

    def test_verify_rejects_truncated_available_fit(self):
        with self.assertRaisesRegex(mod.LayoutError, 'truncated FIT'):
            verify(available_fit_bytes=0x1000)

    def test_read_offset_reduces_reported_slot_headroom(self):
        report = verify(loader=loader(read=READ_9M, slot=SLOT_16M, offset=6 * MIB))
        self.assertEqual(report['loader']['read_offset'], 6 * MIB)
        self.assertEqual(report['loader']['slot_headroom_bytes'],
                         SLOT_16M - 6 * MIB - report['fit']['aligned_extent_bytes'])

    def test_verify_rejects_fit_past_read_window(self):
        layout = fit(payloads=(payload(offset=HEADER, size=READ_9M),))
        with self.assertRaisesRegex(mod.LayoutError, 'exceeds the loader read window'):
            verify(fit=layout, handoff=handoff(ramdisk=None))

    def test_checker_has_no_diagnostic_geometry_constants(self):
        # Parameterisation guard: 9 MiB and 16 MiB must never become defaults.
        leaked = [name for name, value in vars(mod).items()
                  if isinstance(value, int) and value in (READ_9M, SLOT_16M)]
        self.assertEqual(leaked, [])


class SpecDocumentTests(unittest.TestCase):
    DOCUMENT = {
        'fit': {'header_bytes': HEADER, 'alignment': 4,
                'payloads': [{'identity': 'initramfs', 'offset': 0x2000,
                              'size': 0x1000, 'external': True}]},
        'loader': {'read_bytes': READ_9M, 'slot_bytes': SLOT_16M},
        'ubi': {'page_size': 2048, 'peb_size': 128 * 1024, 'total_pebs': 512,
                'bad_block_max': 10, 'layout_overhead_pebs': 2},
        'volumes': [
            {'name': 'rootfs', 'role': 'rootfs', 'size_bytes': 32 * MIB,
             'read_only': True, 'mountpoint': '/'},
            {'name': 'persist', 'role': 'persist', 'size_bytes': 16 * MIB,
             'read_only': False, 'mountpoint': '/persist'}],
        'handoff': {'root_volume': 'rootfs', 'persist_volume': 'persist',
                    'root_spec': 'ubi0:rootfs', 'fit_ramdisk': 'initramfs'},
        'available_fit_bytes': 0x3000,
    }

    def test_document_round_trip(self):
        report = mod.verify_layout(**mod.parse_spec(self.DOCUMENT))
        self.assertEqual(report['status'], mod.STATUS)

    def test_document_missing_section_rejected(self):
        document = dict(self.DOCUMENT)
        del document['ubi']
        with self.assertRaisesRegex(mod.LayoutError, 'incomplete layout document'):
            mod.parse_spec(document)

    def test_document_is_plain_json(self):
        json.loads(json.dumps(self.DOCUMENT))


if __name__ == '__main__':
    unittest.main()
