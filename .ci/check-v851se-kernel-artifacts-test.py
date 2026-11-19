#!/usr/bin/env python3
"""Host-only negative fixtures for V851SE resolved kernel/Image checks."""
from __future__ import annotations

import importlib.util
import struct
from pathlib import Path
import tempfile
import unittest

MODULE_PATH = Path(__file__).with_name('check-v851se-kernel-artifacts.py')
spec = importlib.util.spec_from_file_location('kernel_artifacts', MODULE_PATH)
assert spec and spec.loader
contract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contract)


class KernelArtifactTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / '.config'
        self.image = self.root / 'Image'
        self.sysmap = self.root / 'System.map'
        self.dtb = self.root / 'v851se-yunlian.dtb'
        self.config.write_text(''.join(f'CONFIG_{key}={value}\n' for key, value in contract.REQUIRED.items()))
        self.image.write_bytes(b'\x01' * 4096)
        self.sysmap.write_text('c0008000 T _text\nc0300000 B __bss_start\nc0400000 B __bss_stop\n')
        self.dtb.write_bytes(b'fake DTB - injected validator for host-only tests')

    def run_contract(self):
        return contract.check(self.config, self.image, self.sysmap, self.dtb,
                              dtb_validator=lambda path: None)

    def test_valid_kernel_artifact_layout(self):
        result = self.run_contract()
        self.assertEqual('0x40400000', result['bss_end'])
        self.assertEqual('0x43000000', result['fdt_load'])

    def test_wrong_mmc_symbol_fails(self):
        self.config.write_text(self.config.read_text().replace('CONFIG_MMC_SUNXI=y',
                                                               'CONFIG_MMC_SUNXI=m'))
        with self.assertRaisesRegex(AssertionError, 'CONFIG_MMC_SUNXI'):
            self.run_contract()

    def test_duplicate_config_fails(self):
        with self.config.open('a') as file:
            file.write('CONFIG_CMA_SIZE_MBYTES=32\n')
        with self.assertRaisesRegex(AssertionError, 'duplicate'):
            self.run_contract()

    def test_image_and_bss_overlap_reserved_dtb_address(self):
        self.sysmap.write_text('c0008000 T _text\nc2000000 B __bss_start\nc3100000 B __bss_stop\n')
        with self.assertRaisesRegex(AssertionError, 'provisional FDT'):
            self.run_contract()

    def test_kernel_end_beyond_bss_cannot_overlap_fdt(self):
        self.sysmap.write_text('c0008000 T _text\nc0300000 B __bss_start\n'
                               'c0400000 B __bss_stop\nc3100000 B _end\n')
        with self.assertRaisesRegex(AssertionError, 'provisional FDT'):
            self.run_contract()

    def test_missing_map_symbol_fails(self):
        self.sysmap.write_text('c0008000 T _text\nc0400000 B __bss_start\n')
        with self.assertRaisesRegex(AssertionError, '__bss_stop'):
            self.run_contract()

    def test_oversized_dtb_fails(self):
        self.dtb.write_bytes(b'x' * (contract.END - contract.FDT_LOAD + 1))
        with self.assertRaisesRegex(AssertionError, 'DTB does not fit'):
            self.run_contract()

    def test_nominal_top_cma_candidate_overlaps_provisional_fdt(self):
        # A potential dynamic allocator clash, NOT a declared fixed-CMA base.
        result = self.run_contract()
        self.assertTrue(result['cma_top_candidate_fdt_overlap_possible'])
        self.assertEqual('0x43000000', result['upper_16m_cma_candidate_start'])

    def test_extra_fit_region_inside_free_ram(self):
        result = contract.check(self.config, self.image, self.sysmap, self.dtb,
                                dtb_validator=lambda path: None,
                                extra_regions=(contract.parse_extra_region('fit@0x41000000+0x100000'),))
        self.assertEqual(1, result['supplied_extra_region_count'])

    def test_extra_fit_overlaps_kernel_fails(self):
        with self.assertRaisesRegex(AssertionError, 'overlaps'):
            contract.check(self.config, self.image, self.sysmap, self.dtb,
                           dtb_validator=lambda path: None,
                           extra_regions=(contract.parse_extra_region('fit@0x40200000+0x100000'),))

    def test_extra_fit_overlaps_fdt_fails(self):
        with self.assertRaisesRegex(AssertionError, 'overlaps'):
            contract.check(self.config, self.image, self.sysmap, self.dtb,
                           dtb_validator=lambda path: None,
                           extra_regions=(contract.parse_extra_region('fit@0x43000000+0x100000'),))

    def test_extra_fit_outside_ram_fails(self):
        with self.assertRaisesRegex(AssertionError, 'outside 64 MiB RAM'):
            contract.check(self.config, self.image, self.sysmap, self.dtb,
                           dtb_validator=lambda path: None,
                           extra_regions=(contract.parse_extra_region('fit@0x43f00000+0x200000'),))

    def test_invalid_or_duplicate_region_fails(self):
        for value in ('fit@0x41000000', 'fit@0x41000000+0x0',
                      'fdt@0x41000000+0x1000', 'FIT@0x41000000+0x1000'):
            with self.subTest(value=value), self.assertRaises(AssertionError):
                contract.parse_extra_region(value)
        with self.assertRaisesRegex(AssertionError, 'Duplicate'):
            contract.check(self.config, self.image, self.sysmap, self.dtb,
                           dtb_validator=lambda path: None,
                           extra_regions=(contract.parse_extra_region('fit@0x41000000+0x1000'),
                                          contract.parse_extra_region('fit@0x42000000+0x1000')))

    @staticmethod
    def make_reserve_map(*ranges):
        # Simplified FDT header+reserve-map fixture: only header parsing is
        # under test; the structural FDT is tested by the compiled-DTB checker.
        reservations = b''.join(struct.pack('>QQ', start, size) for start, size in ranges)
        reservations += struct.pack('>QQ', 0, 0)
        struct_offset = 40 + len(reservations)
        header = struct.pack('>10I', 0xD00DFEED, struct_offset, struct_offset,
                             struct_offset, 40, 17, 16, 0, 0, 0)
        return header + reservations

    def test_fdt_memreserve_empty_and_non_dram(self):
        self.assertEqual((), contract.fdt_memory_reservations(self.make_reserve_map()))
        self.assertEqual((), contract.fdt_memory_reservations(
            self.make_reserve_map((0x01000000, 0x4000))))

    def test_fdt_memreserve_reports_real_ddr(self):
        self.assertEqual((('fdt-reserve-0', 0x42000000, 0x42100000),),
                         contract.fdt_memory_reservations(
                             self.make_reserve_map((0x42000000, 0x100000))))

    def test_fdt_memreserve_intersecting_dram_boundary_rejected(self):
        with self.assertRaisesRegex(AssertionError, 'DRAM boundary'):
            contract.fdt_memory_reservations(
                self.make_reserve_map((0x3fff0000, 0x20000)))

    def test_fdt_memreserve_zero_length_rejected(self):
        with self.assertRaisesRegex(AssertionError, 'zero-length'):
            contract.fdt_memory_reservations(
                self.make_reserve_map((0x42000000, 0)))

    def test_fdt_memreserve_unterminated_rejected(self):
        blob = bytearray(self.make_reserve_map((0x42000000, 0x100000)))
        blob[-16:] = struct.pack('>QQ', 0x42200000, 0x100000)
        with self.assertRaisesRegex(AssertionError, 'Unterminated'):
            contract.fdt_memory_reservations(blob)

    def test_fdt_memreserve_collision_with_kernel_rejected(self):
        reserves = contract.fdt_memory_reservations(
            self.make_reserve_map((0x40300000, 0x10000)))
        with self.assertRaisesRegex(AssertionError, 'overlaps'):
            contract.check_placement(0x40009000, 0x40400000, 1024, reserves)

    def test_missing_image_fails(self):
        self.image.unlink()
        with self.assertRaisesRegex(AssertionError, 'Missing required'):
            self.run_contract()

    def test_dtb_validator_is_not_skipped(self):
        def invalid(_path):
            raise AssertionError('invalid compiled board')
        with self.assertRaisesRegex(AssertionError, 'invalid compiled board'):
            contract.check(self.config, self.image, self.sysmap, self.dtb,
                           dtb_validator=invalid)


if __name__ == '__main__':
    unittest.main()
