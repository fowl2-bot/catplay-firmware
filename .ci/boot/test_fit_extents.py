"""Synthetic tests for the FIT-extent adapter (#1005) over the #996 layout checker.

No firmware, NAND/UBI image, private artifact or device is used. FIT inputs come
from the existing ``test_fit.fixture`` encoder; they are measured by the same
upstream libfdt reader as ``check-v851se-fit.py`` (tests skip without it). A
libfdt-free ``StubTree`` additionally exercises the adapter's own decisions so
they still run on hosts without libfdt. Every limit is an explicit fixture
parameter; the 9 MiB read / 16 MiB slot pair is the #996 acceptance shape, not
a board default.
"""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / 'check-v851se-fit-extents.py'
spec = importlib.util.spec_from_file_location('v851se_fit_extents_check', SCRIPT)
assert spec and spec.loader
adapter = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = adapter
spec.loader.exec_module(adapter)
LayoutError = adapter.LayoutError

fit_spec = importlib.util.spec_from_file_location('v851se_fit_extents_fixtures', HERE / 'test_fit.py')
assert fit_spec and fit_spec.loader
fixtures = importlib.util.module_from_spec(fit_spec)
fit_spec.loader.exec_module(fixtures)

MIB = 1024 * 1024
READ_9M = 9 * MIB
SLOT_16M = 16 * MIB
PAYLOAD_BYTES = len(fixtures.PAYLOAD)
LIBFDT = os.environ.get('V851SE_LIBFDT') or adapter.fit_check.find_library('fdt')


def align4(value):
    return (value + 3) & ~3


class StubTree:
    """libfdt-free stand-in with the ``Fdt`` interface, for adapter-logic tests."""

    def __init__(self, data, images, total=0x100):
        self.data, self.total, self._images = data, total, images

    def path(self, name):
        assert name == '/images'
        return 'images'

    def children(self, parent):
        return iter(range(len(self._images)))

    def name(self, node):
        return self._images[node][0]

    def prop(self, node, name):
        return self._images[node][1].get(name)


def cell(value):
    return struct.pack('>I', value)


def stub_factory(images, total=0x100):
    return lambda data, library: StubTree(data, images, total)


def external_image(name='kernel-1', *, size=0x40, offset=0, position=None):
    props = {'data-size': cell(size)}
    if position is None:
        props['data-offset'] = cell(offset)
    else:
        props['data-position'] = cell(position)
    return (name, props)


def run_stub(file_bytes, images, *, total=0x100, read=READ_9M, slot=SLOT_16M, **kwargs):
    return adapter.verify_fit_extents(
        bytes(file_bytes), read_bytes=read, slot_bytes=slot,
        tree_factory=stub_factory(images, total), **kwargs)


class StubExtentTests(unittest.TestCase):
    def test_external_extent_is_measured_and_reported(self):
        report = run_stub(0x100 + 0x40, [external_image(size=0x40)])
        measured = report['measured']
        self.assertEqual(measured['fdt_bytes'], 0x100)
        self.assertEqual(measured['aligned_extent_bytes'], 0x140)
        self.assertEqual(measured['payloads'],
                         [{'identity': 'kernel-1', 'offset': 0x100, 'size': 0x40, 'external': True}])
        self.assertEqual(report['loader']['read_headroom_bytes'], READ_9M - 0x140)
        self.assertEqual(report['status'], 'PASS_SOURCE_PRECONDITIONS_NOT_BOOTABLE')
        for key in ('hashes_verified', 'bootability_verified', 'flashable',
                    'board_defaults_applied'):
            self.assertFalse(report[key], key)

    def test_data_offset_is_relative_to_aligned_fdt(self):
        report = run_stub(0x104 + 0x10 + 0x40, [external_image(offset=0x10)], total=0x101)
        self.assertEqual(report['measured']['payloads'][0]['offset'], 0x104 + 0x10)

    def test_embedded_image_adds_no_extent(self):
        images = [('kernel-1', {'data': b'abcd'})]
        report = run_stub(0x100, images)
        self.assertEqual(report['embedded_payloads'], 1)
        self.assertEqual(report['measured']['aligned_extent_bytes'], 0x100)

    def test_truncated_read_window_with_slot_and_file_passing(self):
        # File 0x2000 + 0x20 fits the slot and the apparent file size, but
        # the loader would stop before the end of the external data.
        images = [external_image(size=0x20, position=0x2000)]
        file_bytes = 0x2000 + 0x20
        with self.assertRaisesRegex(LayoutError, 'exceeds the loader read window'):
            run_stub(file_bytes, images, read=0x2000, slot=SLOT_16M)
        run_stub(file_bytes, images, read=0x2020, slot=SLOT_16M)

    def test_read_window_larger_than_slot_rejected(self):
        with self.assertRaisesRegex(LayoutError, 'read window exceeds FIT slot'):
            run_stub(0x140, [external_image()], read=SLOT_16M + 4, slot=SLOT_16M)

    def test_external_data_past_file_end_rejected(self):
        with self.assertRaisesRegex(LayoutError, 'exceeds the .*-byte file'):
            run_stub(0x100 + 0x3f, [external_image(size=0x40)])

    def test_position_past_file_end_rejected(self):
        with self.assertRaisesRegex(LayoutError, 'exceeds the .*-byte file'):
            run_stub(0x200, [external_image(position=0x300)])

    def test_huge_length_does_not_wrap(self):
        with self.assertRaisesRegex(LayoutError, 'exceeds the .*-byte file'):
            run_stub(0x200, [external_image(size=0xffffffff, position=0x180)])

    def test_external_data_inside_fdt_rejected(self):
        with self.assertRaisesRegex(LayoutError, 'overlaps the FDT structure'):
            run_stub(0x200, [external_image(position=0x80)])

    def test_zero_length_external_rejected(self):
        with self.assertRaisesRegex(LayoutError, 'empty FIT external data'):
            run_stub(0x200, [external_image(size=0)])

    def test_missing_data_size_rejected(self):
        with self.assertRaisesRegex(LayoutError, 'data-size'):
            run_stub(0x200, [('kernel-1', {'data-offset': cell(0)})])

    def test_ambiguous_data_rejected(self):
        both = ('kernel-1', {'data-offset': cell(0), 'data-position': cell(0x100),
                             'data-size': cell(4)})
        with self.assertRaisesRegex(LayoutError, 'ambiguous'):
            run_stub(0x200, [both])
        mixed = ('kernel-1', {'data': b'abcd', 'data-offset': cell(0), 'data-size': cell(4)})
        with self.assertRaisesRegex(LayoutError, 'ambiguous'):
            run_stub(0x200, [mixed])

    def test_image_without_data_rejected(self):
        with self.assertRaisesRegex(LayoutError, 'no or empty data'):
            run_stub(0x200, [('kernel-1', {})])

    def test_no_images_rejected(self):
        with self.assertRaisesRegex(LayoutError, 'no images'):
            run_stub(0x200, [])

    def test_unaligned_external_payload_rejected(self):
        with self.assertRaisesRegex(LayoutError, 'unaligned external FIT payload'):
            run_stub(0x200, [external_image(position=0x102)])
        # The same placement is accepted when the caller declares byte alignment.
        run_stub(0x200, [external_image(position=0x102)], alignment=2)

    def test_non_power_of_two_alignment_rejected(self):
        with self.assertRaisesRegex(LayoutError, 'power of two'):
            run_stub(0x200, [external_image()], alignment=3)

    def test_overlapping_payloads_rejected(self):
        images = [external_image('kernel-1', size=0x40, position=0x100),
                  external_image('initramfs', size=0x40, position=0x120)]
        with self.assertRaisesRegex(LayoutError, 'overlapping FIT payload extents'):
            run_stub(0x200, images)

    def test_adjacent_payloads_accepted_and_extent_is_last_end(self):
        images = [external_image('kernel-1', size=0x40, position=0x100),
                  external_image('initramfs', size=0x40, position=0x140)]
        report = run_stub(0x180, images)
        self.assertEqual(report['measured']['aligned_extent_bytes'], 0x180)
        self.assertEqual(report['external_payloads'], 2)

    def test_file_shorter_than_aligned_extent_rejected(self):
        # Payload ends at 0x1fe; the 4-byte aligned extent is 0x200 > 0x1fe bytes.
        with self.assertRaisesRegex(LayoutError, 'truncated FIT'):
            run_stub(0x1fe, [external_image(size=0x3e, position=0x1c0)])

    def test_empty_input_rejected(self):
        with self.assertRaisesRegex(LayoutError, 'empty'):
            adapter.verify_fit_extents(b'', read_bytes=READ_9M, slot_bytes=SLOT_16M,
                                       tree_factory=stub_factory([]))

    def test_libfdt_reader_errors_are_layout_errors(self):
        def broken(data, library):
            raise ValueError('libfdt rejects FIT structure (code=-9)')
        with self.assertRaisesRegex(LayoutError, 'cannot measure FIT: libfdt rejects'):
            adapter.verify_fit_extents(b'x' * 64, read_bytes=READ_9M, slot_bytes=SLOT_16M,
                                       tree_factory=broken)

    def test_missing_libfdt_is_layout_error(self):
        def missing(data, library):
            raise RuntimeError('libfdt is required (install libfdt1 or set --libfdt)')
        with self.assertRaisesRegex(LayoutError, 'libfdt is required'):
            adapter.verify_fit_extents(b'x' * 64, read_bytes=READ_9M, slot_bytes=SLOT_16M,
                                       tree_factory=missing)


class StubClaimTests(unittest.TestCase):
    IMAGES = [external_image(size=0x40, position=0x100)]
    GOOD = {'fit_file_bytes': 0x140, 'fdt_bytes': 0x100, 'aligned_extent_bytes': 0x140,
            'payloads': [{'identity': 'kernel-1', 'offset': 0x100, 'size': 0x40,
                          'external': True}]}

    def run_claims(self, claims):
        return run_stub(0x140, self.IMAGES, claims=claims)

    def test_matching_claims_accepted(self):
        self.assertEqual(self.run_claims(self.GOOD)['manifest_claims_checked'], 4)

    def test_each_inconsistent_claim_rejected(self):
        for key, bad in (('fit_file_bytes', 0x13f), ('fdt_bytes', 0xfc),
                         ('aligned_extent_bytes', 0x100),
                         ('payloads', [{'identity': 'kernel-1', 'offset': 0x100,
                                        'size': 0x3c, 'external': True}]),
                         ('payloads', [])):
            with self.subTest(key=key, bad=bad):
                claims = dict(self.GOOD, **{key: bad})
                with self.assertRaisesRegex(LayoutError, f'manifest claim mismatch for {key}'):
                    self.run_claims(claims)

    def test_unknown_empty_and_malformed_claims_rejected(self):
        for claims, message in (({'flashable': True}, 'unknown manifest claim'),
                                ({}, 'empty'), ([], 'JSON object'),
                                ({'payloads': [{'identity': 'kernel-1'}]}, 'malformed payload')):
            with self.subTest(claims=claims):
                with self.assertRaisesRegex(LayoutError, message):
                    self.run_claims(claims)

    def test_claims_cannot_hide_a_truncated_read(self):
        with self.assertRaisesRegex(LayoutError, 'exceeds the loader read window'):
            run_stub(0x140, self.IMAGES, read=0x100, slot=SLOT_16M, claims=self.GOOD)


class NoDefaultsTests(unittest.TestCase):
    def test_no_diagnostic_geometry_constants_leak(self):
        leaked = [name for name, value in vars(adapter).items()
                  if isinstance(value, int) and value in (READ_9M, SLOT_16M)]
        self.assertEqual(leaked, [])

    def test_loader_limits_are_mandatory(self):
        with self.assertRaises(TypeError):
            adapter.verify_fit_extents(b'x', tree_factory=stub_factory([]))

    def test_reuses_existing_fit_reader_and_layout_logic(self):
        self.assertTrue(hasattr(adapter.fit_check, 'Fdt'))
        self.assertTrue(hasattr(adapter.layout, 'FitLayout'))
        self.assertFalse(hasattr(adapter, 'Fdt'))


class StubEntryPointTests(unittest.TestCase):
    """In-process entry point; the FIT file is opaque because the tree is stubbed."""

    def invoke(self, args, images, *, file_bytes=0x140):
        with tempfile.TemporaryDirectory(prefix='v851se-fit-extents-') as name:
            folder = Path(name)
            (folder / 'fit.itb').write_bytes(b'\0' * file_bytes)
            argv = ['--fit', str(folder / 'fit.itb'), *args]
            if '--claims-doc' in argv:
                position = argv.index('--claims-doc')
                (folder / 'claims.json').write_text(argv[position + 1])
                argv[position:position + 2] = ['--claims', str(folder / 'claims.json')]
            import contextlib
            import io
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = adapter.main(argv, tree_factory=stub_factory(images))
            return code, out.getvalue(), err.getvalue()

    LIMITS = ['--loader-read-bytes', str(READ_9M), '--slot-bytes', str(SLOT_16M)]
    IMAGES = [external_image(size=0x40, position=0x100)]

    def test_success_text_and_json(self):
        code, out, err = self.invoke(self.LIMITS, self.IMAGES)
        self.assertEqual((code, err), (0, ''))
        self.assertIn('PASS_SOURCE_PRECONDITIONS_NOT_BOOTABLE', out)
        self.assertIn('NOT bootable', out)
        code, out, _ = self.invoke([*self.LIMITS, '--json'], self.IMAGES)
        report = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(report['measured']['aligned_extent_bytes'], 0x140)
        self.assertFalse(report['flashable'])

    def test_hex_limits_accepted(self):
        code, _, _ = self.invoke(['--loader-read-bytes', '0x900000', '--slot-bytes', '0x1000000'],
                                 self.IMAGES)
        self.assertEqual(code, 0)

    def test_truncated_read_exits_nonzero_with_reason(self):
        code, out, err = self.invoke(['--loader-read-bytes', '0x100', '--slot-bytes', str(SLOT_16M)],
                                     self.IMAGES)
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        self.assertIn('exceeds the loader read window', err)

    def test_truncated_file_exits_nonzero(self):
        code, _, err = self.invoke(self.LIMITS, self.IMAGES, file_bytes=0x13c)
        self.assertEqual(code, 1)
        self.assertIn('exceeds the 316-byte file', err)

    def test_bad_manifest_claim_exits_nonzero(self):
        code, _, err = self.invoke([*self.LIMITS, '--claims-doc', '{"fdt_bytes": 4}'], self.IMAGES)
        self.assertEqual(code, 1)
        self.assertIn('manifest claim mismatch for fdt_bytes', err)

    def test_invalid_claims_json_exits_nonzero(self):
        code, _, err = self.invoke([*self.LIMITS, '--claims-doc', '{not json'], self.IMAGES)
        self.assertEqual(code, 1)
        self.assertIn('failed', err)

    def test_missing_fit_input_exits_nonzero(self):
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = adapter.main(['--fit', '/nonexistent/v851se-fit.itb', *self.LIMITS],
                                tree_factory=stub_factory([]))
        self.assertEqual(code, 1)
        self.assertIn('failed', err.getvalue())

    def test_missing_loader_limits_are_usage_errors(self):
        import contextlib
        import io
        for argv in (['--fit', 'x'], ['--fit', 'x', '--loader-read-bytes', '1'],
                     ['--fit', 'x', '--slot-bytes', '1'],
                     ['--loader-read-bytes', '1', '--slot-bytes', '1']):
            with self.subTest(argv=argv):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as caught:
                        adapter.main(argv, tree_factory=stub_factory([]))
                self.assertEqual(caught.exception.code, 2)


@unittest.skipUnless(LIBFDT, 'upstream libfdt library not installed')
class RealFitExtentTests(unittest.TestCase):
    """Measure real libfdt-parsed FIT bytes from the existing synthetic encoder."""

    def verify(self, data, **overrides):
        kwargs = dict(read_bytes=READ_9M, slot_bytes=SLOT_16M, library=LIBFDT)
        kwargs.update(overrides)
        return adapter.verify_fit_extents(data, **kwargs)

    def test_external_fit_extent_is_measured_from_libfdt(self):
        data = fixtures.fixture(external=True)
        report = self.verify(data)
        fdt_bytes = struct.unpack_from('>I', data, 4)[0]
        measured = report['measured']
        self.assertEqual(measured['fdt_bytes'], fdt_bytes)
        self.assertEqual(measured['fit_file_bytes'], len(data))
        self.assertEqual(measured['payloads'],
                         [{'identity': 'kernel-1', 'offset': align4(fdt_bytes),
                           'size': PAYLOAD_BYTES, 'external': True}])
        self.assertEqual(measured['aligned_extent_bytes'], align4(fdt_bytes) + PAYLOAD_BYTES)
        self.assertEqual(measured['aligned_extent_bytes'], len(data))
        self.assertEqual(report['external_payloads'], 1)

    def test_absolute_position_matches_relative_offset(self):
        # 'data-position' is two bytes longer than 'data-offset', so the
        # absolute variant's FDT totalsize is two bytes larger and the two
        # totals straddle a 4-byte boundary (443 -> 445, aligned 444 -> 448).
        # The variants are therefore not byte-identical and their payload
        # offsets are not expected to be equal; each must start at
        # align4(its own FDT totalsize) with the same identity and size.
        relative_data = fixtures.fixture(external=True)
        absolute_data = fixtures.fixture(external=True, data_position=True)
        relative = self.verify(relative_data)['measured']
        absolute = self.verify(absolute_data)['measured']
        for data, measured in ((relative_data, relative), (absolute_data, absolute)):
            fdt_bytes = struct.unpack_from('>I', data, 4)[0]
            self.assertEqual(measured['fdt_bytes'], fdt_bytes)
            self.assertEqual(measured['payloads'],
                             [{'identity': 'kernel-1', 'offset': align4(fdt_bytes),
                               'size': PAYLOAD_BYTES, 'external': True}])
        self.assertEqual(relative['payloads'][0]['identity'],
                         absolute['payloads'][0]['identity'])
        self.assertEqual(relative['payloads'][0]['size'],
                         absolute['payloads'][0]['size'])

    def test_embedded_fit_extent_is_fdt_only(self):
        data = fixtures.fixture()
        fdt_bytes = struct.unpack_from('>I', data, 4)[0]
        # The synthetic FDT is 435 B, so its aligned extent is 436 B: the
        # unpadded file is shorter than the aligned extent and must be
        # rejected as truncated. Pad the synthetic input to that aligned
        # extent; the measured extent is then still FDT-only.
        with self.assertRaisesRegex(LayoutError, 'truncated FIT'):
            self.verify(data)
        padded = data + b'\x00' * (-len(data) % 4)
        report = self.verify(padded)
        self.assertEqual(report['embedded_payloads'], 1)
        self.assertEqual(report['external_payloads'], 0)
        self.assertEqual(report['measured']['fdt_bytes'], fdt_bytes)
        self.assertEqual(report['measured']['aligned_extent_bytes'], align4(fdt_bytes))
        self.assertEqual(report['measured']['aligned_extent_bytes'], len(padded))

    def test_truncated_external_data_rejected_even_if_slot_and_read_are_large(self):
        data = fixtures.fixture(external=True)
        with self.assertRaisesRegex(LayoutError, 'exceeds the .*-byte file'):
            self.verify(data[:-1])

    def test_truncated_loader_read_rejected_when_file_and_slot_pass(self):
        data = fixtures.fixture(external=True)
        extent = len(data)
        self.assertLess(extent, SLOT_16M)
        with self.assertRaisesRegex(LayoutError, 'exceeds the loader read window'):
            self.verify(data, read_bytes=extent - 4, slot_bytes=SLOT_16M)
        self.assertEqual(self.verify(data, read_bytes=extent, slot_bytes=SLOT_16M)
                         ['loader']['read_headroom_bytes'], 0)

    def test_header_only_read_window_misses_external_payload(self):
        data = fixtures.fixture(external=True)
        fdt_bytes = struct.unpack_from('>I', data, 4)[0]
        with self.assertRaisesRegex(LayoutError, 'exceeds the loader read window'):
            self.verify(data, read_bytes=fdt_bytes, slot_bytes=SLOT_16M)

    def test_misaligned_external_payload_rejected(self):
        data = fixtures.fixture(external=True, data_position=True, external_offset=2)
        with self.assertRaisesRegex(LayoutError, 'unaligned external FIT payload'):
            self.verify(data)
        self.verify(data, alignment=2)

    def test_external_data_shifted_past_declared_file_rejected(self):
        data = bytearray(fixtures.fixture(external=True, data_position=True, external_offset=8))
        # Cut the file inside the shifted payload: position+size now overruns it.
        with self.assertRaisesRegex(LayoutError, 'exceeds the .*-byte file'):
            self.verify(bytes(data[:-4]))

    def test_manifest_claims_checked_against_real_measurement(self):
        data = fixtures.fixture(external=True)
        fdt_bytes = struct.unpack_from('>I', data, 4)[0]
        good = {'fit_file_bytes': len(data), 'fdt_bytes': fdt_bytes,
                'aligned_extent_bytes': len(data)}
        self.assertEqual(self.verify(data, claims=good)['manifest_claims_checked'], 3)
        with self.assertRaisesRegex(LayoutError, 'manifest claim mismatch for aligned_extent_bytes'):
            self.verify(data, claims=dict(good, aligned_extent_bytes=fdt_bytes))

    def test_invalid_fdt_header_rejected(self):
        bad = bytearray(fixtures.fixture(external=True))
        bad[0] = 0
        with self.assertRaisesRegex(LayoutError, 'cannot measure FIT: not an FDT/FIT header'):
            self.verify(bytes(bad))

    def test_truncated_fdt_rejected(self):
        with self.assertRaisesRegex(LayoutError, 'cannot measure FIT'):
            self.verify(fixtures.fixture(external=True)[:60])


class CommandLineTests(unittest.TestCase):
    """The real script as a subprocess, so argv, exit codes and stderr are exercised."""

    def run_cli(self, args, *, data=None, claims=None):
        with tempfile.TemporaryDirectory(prefix='v851se-fit-extents-cli-') as name:
            folder = Path(name)
            argv = [sys.executable, str(SCRIPT)]
            if data is not None:
                (folder / 'fit.itb').write_bytes(data)
                argv += ['--fit', str(folder / 'fit.itb')]
            if claims is not None:
                (folder / 'claims.json').write_text(claims)
                argv += ['--claims', str(folder / 'claims.json')]
            return subprocess.run(argv + args, capture_output=True, text=True, check=False)

    LIMITS = ['--loader-read-bytes', str(READ_9M), '--slot-bytes', str(SLOT_16M)]

    def test_missing_required_limits_are_usage_errors(self):
        result = self.run_cli([], data=b'\0' * 64)
        self.assertEqual(result.returncode, 2)
        self.assertIn('--loader-read-bytes', result.stderr)

    def test_missing_fit_input_fails_closed(self):
        result = self.run_cli(['--fit', '/nonexistent/v851se-fit.itb', *self.LIMITS])
        self.assertEqual(result.returncode, 1)
        self.assertIn('V851SE FIT-extent check failed', result.stderr)

    def test_empty_fit_fails_closed(self):
        result = self.run_cli(self.LIMITS, data=b'')
        self.assertEqual(result.returncode, 1)
        self.assertIn('FIT input is empty', result.stderr)

    def test_unloadable_libfdt_fails_closed(self):
        header = struct.pack('>10I', 0xD00DFEED, 40, 40, 40, 40, 17, 16, 0, 0, 0)
        result = self.run_cli([*self.LIMITS, '--libfdt', '/nonexistent/libfdt.so.1'], data=header)
        self.assertEqual(result.returncode, 1)
        self.assertIn('V851SE FIT-extent check failed', result.stderr)

    @unittest.skipUnless(LIBFDT, 'upstream libfdt library not installed')
    def test_cli_success_and_failures_on_real_fit(self):
        data = fixtures.fixture(external=True)
        extent = len(data)
        ok = self.run_cli([*self.LIMITS, '--libfdt', LIBFDT, '--json'], data=data)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        report = json.loads(ok.stdout)
        self.assertEqual(report['measured']['aligned_extent_bytes'], extent)
        self.assertFalse(report['flashable'])

        text = self.run_cli([*self.LIMITS, '--libfdt', LIBFDT], data=data)
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn('NOT bootable', text.stdout)

        truncated_read = self.run_cli(['--loader-read-bytes', str(extent - 4),
                                       '--slot-bytes', str(SLOT_16M), '--libfdt', LIBFDT],
                                      data=data)
        self.assertEqual(truncated_read.returncode, 1)
        self.assertIn('exceeds the loader read window', truncated_read.stderr)

        truncated_file = self.run_cli([*self.LIMITS, '--libfdt', LIBFDT], data=data[:-1])
        self.assertEqual(truncated_file.returncode, 1)
        self.assertIn('exceeds the', truncated_file.stderr)

        wrong_claim = self.run_cli([*self.LIMITS, '--libfdt', LIBFDT], data=data,
                                   claims=json.dumps({'aligned_extent_bytes': extent - 4}))
        self.assertEqual(wrong_claim.returncode, 1)
        self.assertIn('manifest claim mismatch', wrong_claim.stderr)

        misaligned = self.run_cli([*self.LIMITS, '--libfdt', LIBFDT],
                                  data=fixtures.fixture(external=True, data_position=True,
                                                        external_offset=2))
        self.assertEqual(misaligned.returncode, 1)
        self.assertIn('unaligned external FIT payload', misaligned.stderr)


if __name__ == '__main__':
    unittest.main()
