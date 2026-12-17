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

    def test_armv7_neon_target_features_required_in_resolved_kernel(self):
        for symbol in ('CPU_V7', 'AEABI', 'NEON', 'VFP'):
            with self.subTest(symbol=symbol):
                original = self.config.read_text()
                self.config.write_text(original.replace(f'CONFIG_{symbol}=y',
                                                        f'# CONFIG_{symbol} is not set'))
                with self.assertRaisesRegex(AssertionError, f'CONFIG_{symbol}'):
                    self.run_contract()
                self.config.write_text(original)

    def test_usb_recovery_sysfs_and_erofs_dependencies_required(self):
        for symbol in ('SYSFS', 'DEVTMPFS', 'EROFS_FS', 'IPV6'):
            with self.subTest(symbol=symbol):
                original = self.config.read_text()
                self.config.write_text(original.replace(f'CONFIG_{symbol}=y',
                                                        f'# CONFIG_{symbol} is not set'))
                with self.assertRaisesRegex(AssertionError, f'CONFIG_{symbol}'):
                    self.run_contract()
                self.config.write_text(original)

    def test_gcc_or_non_lto_build_cannot_masquerade_as_clang_target(self):
        # A host GCC olddefconfig can retain the board features while pruning
        # the full LTO policy. That output must not count as a target build.
        for symbol in ('CC_IS_CLANG', 'AS_IS_LLVM', 'LD_IS_LLD', 'LTO',
                       'LTO_CLANG', 'LTO_CLANG_FULL'):
            with self.subTest(symbol=symbol):
                original = self.config.read_text()
                self.config.write_text(original.replace(f'CONFIG_{symbol}=y',
                                                    f'# CONFIG_{symbol} is not set'))
                with self.assertRaisesRegex(AssertionError, f'CONFIG_{symbol}'):
                    self.run_contract()
                self.config.write_text(original)

    def test_unquoted_or_missing_localversion_rejected_for_module_vermagic(self):
        original = self.config.read_text()
        for broken in ('CONFIG_LOCALVERSION=-c2a', 'CONFIG_LOCALVERSION=""'):
            with self.subTest(broken=broken):
                self.config.write_text(original.replace('CONFIG_LOCALVERSION="-c2a"', broken))
                with self.assertRaisesRegex(AssertionError, 'CONFIG_LOCALVERSION'):
                    self.run_contract()
        self.config.write_text(original)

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

    def test_duplicate_system_map_critical_symbol_rejected(self):
        # A concatenated/stale System.map must not silently select one of two
        # contradictory link addresses for the kernel footprint.
        with self.sysmap.open('a') as file:
            file.write('c0500000 B __bss_stop\n')
        with self.assertRaisesRegex(AssertionError, 'duplicate kernel symbol __bss_stop'):
            self.run_contract()

    def test_distinct_arm_head_and_text_use_head_for_image_base(self):
        with self.sysmap.open('a') as file:
            file.write('c0200000 T _stext\nc0400000 B __bss_end\n')
        result = self.run_contract()
        self.assertEqual('0x40400000', result['footprint_end'])

    def test_system_map_without_arm_head_rejected(self):
        self.sysmap.write_text(self.sysmap.read_text().replace('_text', '_stext'))
        with self.assertRaisesRegex(AssertionError, 'System.map needs _text,'):
            self.run_contract()

    def test_system_map_text_outside_loaded_sections_rejected(self):
        original = self.sysmap.read_text()
        for address in ('c0007000', 'c0300000'):
            with self.subTest(address=address):
                self.sysmap.write_text(original + f'{address} T _stext\n')
                with self.assertRaisesRegex(AssertionError, '_stext falls outside'):
                    self.run_contract()

    def test_conflicting_system_map_bss_aliases_rejected(self):
        with self.sysmap.open('a') as file:
            file.write('c0500000 B __bss_end\n')
        with self.assertRaisesRegex(AssertionError, 'aliases __bss_stop and __bss_end'):
            self.run_contract()

    def test_system_map_reversed_bss_rejected(self):
        self.sysmap.write_text('c0008000 T _text\nc0400000 B __bss_start\n'
                               'c0300000 B __bss_stop\n')
        with self.assertRaisesRegex(AssertionError, 'not in expected ARM link order'):
            self.run_contract()

    def test_raw_image_cannot_extend_into_system_map_bss(self):
        # A synthetic stale System.map with BSS starting inside Image must
        # fail even if total linked memory stays below FDT at 0x43000000.
        self.sysmap.write_text('c0008000 T _text\nc0008800 B __bss_start\n'
                               'c0400000 B __bss_stop\n')
        with self.assertRaisesRegex(AssertionError, 'after System.map BSS start'):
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

    def test_optimistic_cma_contiguous_gap_exists_without_other_reservations(self):
        placement = contract.check_placement(0x40009000, 0x40400000, 32768)
        self.assertTrue(placement['optimistic_16m_cma_contiguous_gap_exists'])
        self.assertGreater(placement['longest_unreserved_contiguous_ddr_bytes'],
                           contract.CMA_SIZE)

    def test_fragmented_ddr_has_no_16m_contiguous_cma_candidate(self):
        placement = contract.check_placement(0x40009000, 0x40400000, 32768, (
            contract.parse_extra_region('stage1@0x41000000+0x100000'),
            contract.parse_extra_region('stage2@0x42000000+0x100000'),
        ))
        self.assertFalse(placement['optimistic_16m_cma_contiguous_gap_exists'])
        self.assertLess(placement['longest_unreserved_contiguous_ddr_bytes'],
                        contract.CMA_SIZE)

    def test_known_extra_reservations_reduce_optimistic_free_budget(self):
        base = contract.check_placement(0x40009000, 0x40400000, 32768)
        extra = contract.check_placement(0x40009000, 0x40400000, 32768,
            (contract.parse_extra_region('fit@0x41000000+0x100000'),
             contract.parse_extra_region('staging@0x42000000+0x200000')))
        self.assertEqual(3 * 1024 * 1024,
            base['illustrative_budget_excluding_unmodelled_allocations'] -
            extra['illustrative_budget_excluding_unmodelled_allocations'])
        self.assertEqual(3 * 1024 * 1024,
            extra['known_fixed_region_bytes'] - base['known_fixed_region_bytes'])

    def test_identical_header_and_reserved_node_counted_once_in_budget(self):
        reserve = (('fdt-reserve-0', 0x42000000, 0x42100000),
                   ('reserved-memory:firmware:0', 0x42000000, 0x42100000))
        one = contract.check_placement(0x40009000, 0x40400000, 32768, reserve[:1])
        both = contract.check_placement(0x40009000, 0x40400000, 32768, reserve)
        self.assertEqual(one['known_fixed_region_bytes'], both['known_fixed_region_bytes'])
        self.assertEqual(one['illustrative_budget_excluding_unmodelled_allocations'],
                         both['illustrative_budget_excluding_unmodelled_allocations'])

    def test_exact_fdt_memreserve_self_reference_is_not_double_counted(self):
        baseline = contract.check_placement(0x40009000, 0x40400000, 32768)
        self_reference = contract.check_placement(0x40009000, 0x40400000, 32768,
            (('fdt-reserve-0', contract.FDT_LOAD, contract.FDT_LOAD + 32768),))
        self.assertEqual(baseline['known_fixed_region_bytes'],
                         self_reference['known_fixed_region_bytes'])
        self.assertEqual(baseline['illustrative_budget_excluding_unmodelled_allocations'],
                         self_reference['illustrative_budget_excluding_unmodelled_allocations'])

    def test_partially_overlapping_fdt_reserve_still_fails(self):
        with self.assertRaisesRegex(AssertionError, 'overlaps fdt'):
            contract.check_placement(0x40009000, 0x40400000, 32768,
                (('fdt-reserve-0', contract.FDT_LOAD - 4096, contract.FDT_LOAD + 4096),))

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

    def test_fit_staging_region_enforces_sharper_bound_than_fdt(self):
        # #994: FIT staging starts at 0x41000000, below the provisional FDT
        # address 0x43000000. A kernel footprint ending between them is inside
        # FDT_LOAD but overlaps the staging window once supplied via --region.
        self.sysmap.write_text('c0008000 T _text\nc0300000 B __bss_start\n'
                               'c1001000 B __bss_stop\n')
        result = self.run_contract()
        self.assertEqual('0x41001000', result['footprint_end'])
        with self.assertRaisesRegex(AssertionError, 'overlaps fit'):
            contract.check(self.config, self.image, self.sysmap, self.dtb,
                           dtb_validator=lambda path: None,
                           extra_regions=(contract.parse_extra_region(
                               'fit@0x41000000+0x1000000'),))

    def test_fit_staging_region_disjoint_at_exact_kernel_boundary(self):
        self.sysmap.write_text('c0008000 T _text\nc0300000 B __bss_start\n'
                               'c1000000 B __bss_stop\n')
        result = contract.check(self.config, self.image, self.sysmap, self.dtb,
                                dtb_validator=lambda path: None,
                                extra_regions=(contract.parse_extra_region(
                                    'fit@0x41000000+0x1000000'),))
        self.assertEqual('0x41000000', result['footprint_end'])
        self.assertEqual(1, result['supplied_extra_region_count'])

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

    @staticmethod
    def reserved_nodes(regions=None, dynamic=None):
        root = {'#address-cells': b'\0\0\0\1',
                '#size-cells': b'\0\0\0\1'}
        result = {'/': root, '/reserved-memory': {**root, 'ranges': b''}}
        if regions is not None:
            result['/reserved-memory/firmware@42000000'] = {
                'reg': b''.join(struct.pack('>II', *r) for r in regions)}
        if dynamic is not None:
            result['/reserved-memory/dynamic-pool'] = {'size': struct.pack('>I', dynamic)}
        return result

    def test_reserved_memory_fixed_reg(self):
        fixed, unknown, requested = contract.fdt_reserved_memory_regions(
            self.reserved_nodes(regions=((0x42000000, 0x100000),)))
        self.assertEqual((('reserved-memory:firmware@42000000:0',
                           0x42000000, 0x42100000),), fixed)
        self.assertEqual(0, unknown)
        self.assertEqual(0, requested)

    def test_reserved_memory_multiple_ranges_and_dynamic(self):
        fixed, unknown, requested = contract.fdt_reserved_memory_regions(self.reserved_nodes(
            regions=((0x42000000, 0x100000), (0x42200000, 0x200000)), dynamic=0x400000))
        self.assertEqual(2, len(fixed))
        self.assertEqual(1, unknown)  # cannot infer CMA/runtime allocation base
        self.assertEqual(0x400000, requested)

    def test_reserved_memory_disabled_ignored(self):
        nodes = self.reserved_nodes(regions=((0x42000000, 0x100000),), dynamic=0x100000)
        nodes['/reserved-memory/dynamic-pool']['status'] = b'disabled\0'
        nodes['/reserved-memory/firmware@42000000']['status'] = b'disabled\0'
        self.assertEqual(((), 0, 0), contract.fdt_reserved_memory_regions(nodes))

    def test_reserved_memory_crosses_ram_rejected(self):
        with self.assertRaisesRegex(AssertionError, 'DRAM boundary'):
            contract.fdt_reserved_memory_regions(self.reserved_nodes(
                regions=((0x43ff0000, 0x20000),)))

    def test_reserved_memory_missing_ranges_rejected(self):
        nodes = self.reserved_nodes(regions=((0x42000000, 0x100000),))
        del nodes['/reserved-memory']['ranges']
        with self.assertRaisesRegex(AssertionError, 'empty ranges'):
            contract.fdt_reserved_memory_regions(nodes)

    def test_reserved_memory_dynamic_bad_size_rejected(self):
        with self.assertRaisesRegex(AssertionError, 'Empty dynamic'):
            contract.fdt_reserved_memory_regions(self.reserved_nodes(dynamic=0))

    def test_dynamic_reserved_memory_size_larger_than_ram_rejected(self):
        with self.assertRaisesRegex(AssertionError, 'exceeds all 64 MiB'):
            contract.fdt_reserved_memory_regions(self.reserved_nodes(dynamic=0x4000001))

    def test_dynamic_reserved_memory_alignment_and_ranges(self):
        nodes = self.reserved_nodes(dynamic=0x300000)
        props = nodes['/reserved-memory/dynamic-pool']
        props['alignment'] = struct.pack('>I', 0x100000)
        props['alloc-ranges'] = struct.pack('>II', 0x41000000, 0x500000)
        self.assertEqual(((), 1, 0x300000), contract.fdt_reserved_memory_regions(nodes))
        props['alignment'] = struct.pack('>I', 3)
        with self.assertRaisesRegex(AssertionError, 'non-power-of-two'):
            contract.fdt_reserved_memory_regions(nodes)
        props['alignment'] = struct.pack('>I', 0x100000)
        props['alloc-ranges'] = struct.pack('>I', 0x41000000)
        with self.assertRaisesRegex(AssertionError, 'alloc-ranges'):
            contract.fdt_reserved_memory_regions(nodes)

    def test_dynamic_alloc_ranges_too_small_for_requested_pool_rejected(self):
        nodes = self.reserved_nodes(dynamic=0x300000)
        props = nodes['/reserved-memory/dynamic-pool']
        props['alloc-ranges'] = struct.pack('>II', 0x41000000, 0x200000)
        with self.assertRaisesRegex(AssertionError, 'cannot fit'):
            contract.fdt_reserved_memory_regions(nodes)

    def test_dynamic_alloc_ranges_alignment_makes_requested_pool_impossible(self):
        nodes = self.reserved_nodes(dynamic=0x200000)
        props = nodes['/reserved-memory/dynamic-pool']
        props['alignment'] = struct.pack('>I', 0x200000)
        props['alloc-ranges'] = struct.pack('>II', 0x41100000, 0x200000)
        with self.assertRaisesRegex(AssertionError, 'cannot fit'):
            contract.fdt_reserved_memory_regions(nodes)

    def test_dynamic_alloc_ranges_multiple_windows_find_valid_aligned_slot(self):
        nodes = self.reserved_nodes(dynamic=0x200000)
        props = nodes['/reserved-memory/dynamic-pool']
        props['alignment'] = struct.pack('>I', 0x200000)
        props['alloc-ranges'] = struct.pack('>IIII', 0x41100000, 0x200000,
                                            0x42000000, 0x400000)
        self.assertEqual(((), 1, 0x200000), contract.fdt_reserved_memory_regions(nodes))

    def test_dynamic_requests_do_not_double_subtract_nominal_cma(self):
        # A reserved-memory node may itself be a default CMA pool, so report
        # its requested size without counting it as an *extra* fixed carveout.
        nodes = self.reserved_nodes(dynamic=contract.CMA_SIZE)
        fixed, count, requested = contract.fdt_reserved_memory_regions(nodes)
        self.assertEqual(((), 1, contract.CMA_SIZE), (fixed, count, requested))
        baseline = contract.check_placement(0x40009000, 0x40400000, 32768)
        self.assertEqual(16 * 1024 * 1024, baseline['nominal_cma_bytes'])

    def test_reserved_memory_overlap_with_kernel_rejected(self):
        fixed, _, _ = contract.fdt_reserved_memory_regions(self.reserved_nodes(
            regions=((0x40300000, 0x100000),)))
        with self.assertRaisesRegex(AssertionError, 'overlaps'):
            contract.check_placement(0x40009000, 0x40400000, 1024, fixed)

    def test_duplicate_fdt_header_and_reserved_node_normalized(self):
        self.assertEqual(2, contract.check_placement(0x40009000, 0x40400000, 1024,
            (('fdt-reserve-0', 0x42000000, 0x42100000),
             ('reserved-memory:pool:0', 0x42000000, 0x42100000)))['supplied_extra_region_count'])

    def test_arm_zimage_is_not_uncompressed_image(self):
        # Pinned ARM32 zImage magic at byte 0x24, unlike gzip byte 0.
        blob = bytearray(self.image.read_bytes())
        struct.pack_into('<I', blob, 0x24, 0x016f2818)
        self.image.write_bytes(blob)
        with self.assertRaisesRegex(AssertionError, 'ARM32 zImage'):
            self.run_contract()

    def test_short_image_fails_before_symbol_calculation(self):
        self.image.write_bytes(b'\x01' * 0x27)
        with self.assertRaisesRegex(AssertionError, 'too short'):
            self.run_contract()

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
