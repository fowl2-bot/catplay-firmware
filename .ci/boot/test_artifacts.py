"""Synthetic build-only eGON/FIT/RAM bounds fixtures; no stock images."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import struct
import unittest

SCRIPT = Path(__file__).with_name('check-v851se-artifacts.py')
spec = importlib.util.spec_from_file_location('v851se_artifacts', SCRIPT)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def synthetic_egon(size: int = 8192) -> bytes:
    assert size % 512 == 0
    image = bytearray(size)
    struct.pack_into('<I', image, 0, mod.EGON_BRANCH)
    image[4:12] = b'eGON.BT0'
    struct.pack_into('<I', image, 16, size)
    image[20:24] = b'SPL\x02'
    struct.pack_into('<I', image, 12, mod.STAMP)
    struct.pack_into('<I', image, 12,
                     sum(word[0] for word in struct.iter_unpack('<I', image)) & 0xffffffff)
    return bytes(image)


def synthetic_fit(size: int = 4096) -> bytes:
    image = bytearray(size)
    struct.pack_into('>10I', image, 0, mod.FDT_MAGIC, size, 0x100, 0x300,
                     0x28, 17, 16, 0, 0x100, 0x100)
    return bytes(image)


class ArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = mod.CONFIG.read_text()
        cls.egon = synthetic_egon()
        cls.fit = synthetic_fit()

    def test_valid_synthetic_image_still_not_bootable(self) -> None:
        result = mod.validate(self.egon, self.config, b'x' * (512 * 1024), self.fit)
        self.assertEqual(result['egon_bytes'], 8192)
        self.assertEqual(result['egon_sram_budget_bytes'], 0x1e000)
        self.assertEqual(result['egon_sram_headroom_bytes'], 0x1e000 - 8192)
        self.assertEqual(result['fdt_totalsize'], 4096)
        self.assertFalse(result['bootable'])
        self.assertFalse(result['fit_image_hashes_verified'])
        self.assertFalse(result['memory']['runtime_load_addresses_proven'])

    def test_variant_sram_addresses_do_not_alias_main(self) -> None:
        config = self.config.replace('CONFIG_SPL_TEXT_BASE=0x20060',
                                     'CONFIG_SPL_TEXT_BASE=0x28060')
        config = config.replace('CONFIG_EGON_MAX_SIZE=0x1e000',
                                'CONFIG_EGON_MAX_SIZE=0x18000')
        result = mod.egon_check(self.egon, config, 'fel')
        self.assertEqual(result['egon_sram_start'], 0x28000)
        self.assertEqual(result['egon_sram_end'], 0x28000 + len(self.egon))
        self.assertEqual(mod.egon_check(self.egon, config, 'staging'), result)
        with self.assertRaisesRegex(AssertionError, 'variant'):
            mod.egon_check(self.egon, self.config, 'fel')
        with self.assertRaisesRegex(AssertionError, 'variant'):
            mod.egon_check(self.egon, config, 'main')

    def test_unknown_variant_rejected(self) -> None:
        with self.assertRaisesRegex(AssertionError, 'unknown.*variant'):
            mod.egon_check(self.egon, self.config, 'stock')

    def test_egon_payload_mutation_detected(self) -> None:
        changed = bytearray(self.egon)
        changed[110] ^= 0x20
        with self.assertRaisesRegex(AssertionError, 'checksum'):
            mod.egon_check(bytes(changed), self.config)

    def test_egon_length_mismatch_rejected(self) -> None:
        changed = bytearray(self.egon)
        struct.pack_into('<I', changed, 16, len(changed) - 512)
        with self.assertRaisesRegex(AssertionError, 'declared length'):
            mod.egon_check(bytes(changed), self.config)

    def test_stock_boot0_header_rejected(self) -> None:
        changed = bytearray(self.egon)
        struct.pack_into('<I', changed, 20, 48)
        with self.assertRaisesRegex(AssertionError, 'U-Boot SPL'):
            mod.egon_check(bytes(changed), self.config)

    def test_bad_egon_branch_rejected(self) -> None:
        changed = bytearray(self.egon)
        changed[0] ^= 1
        with self.assertRaisesRegex(AssertionError, '96-byte ARM'):
            mod.egon_check(bytes(changed), self.config)

    def test_egon_size_limit_rejected(self) -> None:
        changed = bytearray(self.egon)
        changed.extend(b'\x00' * (0x1e000 + 512 - len(changed)))
        struct.pack_into('<I', changed, 16, len(changed))
        with self.assertRaisesRegex(AssertionError, 'SRAM size'):
            mod.egon_check(bytes(changed), self.config)

    def test_fit_bad_magic_rejected(self) -> None:
        changed = bytearray(self.fit)
        changed[0] ^= 1
        with self.assertRaisesRegex(AssertionError, 'not an FDT'):
            mod.fit_header_check(bytes(changed))

    def test_fit_truncated_declared_length_rejected(self) -> None:
        changed = bytearray(self.fit)
        struct.pack_into('>I', changed, 4, len(changed) + 16)
        with self.assertRaisesRegex(AssertionError, 'FDT total size'):
            mod.fit_header_check(bytes(changed))

    def test_fit_invalid_string_block_rejected(self) -> None:
        changed = bytearray(self.fit)
        struct.pack_into('>I', changed, 12, len(changed) - 32)
        with self.assertRaisesRegex(AssertionError, 'strings block'):
            mod.fit_header_check(bytes(changed))

    def test_ram_static_bounds_and_ab_post_reloc_arena(self) -> None:
        result = mod.memory_check(self.config, 512 * 1024, len(self.fit))
        self.assertEqual(result['dram_end_exclusive'], '0x44000000')
        self.assertEqual(result['boot_mode'], 'catplay_ab_boot_post_reloc')
        self.assertEqual(result['ranges_checked']['fit']['start'], '0x42000000')
        self.assertEqual(result['fit_arena']['start'], '0x42000000')
        self.assertEqual(result['fit_arena']['end_exclusive'], '0x43000000')
        self.assertEqual(result['ranges_checked']['u-boot_pre_reloc']['start'], '0x42000000')
        self.assertEqual(result['spl_pre_reloc_fit_window']['start'], '0x41000000')

    def test_legacy_pre_reloc_bootm_window_still_enforced(self) -> None:
        legacy = self.config.replace(
            'CONFIG_BOOTCOMMAND="catplay_ab_boot"',
            'CONFIG_BOOTCOMMAND="bootm 0x41000000"',
        )
        result = mod.memory_check(legacy, 512 * 1024, len(self.fit))
        self.assertEqual(result['boot_mode'], 'bootm_pre_reloc')
        self.assertEqual(result['ranges_checked']['fit']['start'], '0x41000000')
        self.assertEqual(result['ranges_checked']['u-boot']['start'], '0x42000000')
        with self.assertRaisesRegex(AssertionError, 'FIT staging'):
            mod.memory_check(legacy, 512 * 1024, 17 * 1024 * 1024)

    def test_caller_supplied_manifest_disjoint_64mb(self) -> None:
        metadata = {
            'kernel': {'load': '0x40008000', 'size': 4 * 1024 * 1024},
            'fdt': {'load': '0x41ff4000', 'size': 49152},
            'initrd': {'load': '0x417b7000', 'size': 8_638_464},
        }
        result = mod.memory_check(self.config, 512 * 1024, len(self.fit), metadata)
        self.assertEqual(result['load_map_source'], 'caller-supplied')
        self.assertFalse(result['runtime_load_addresses_proven'])

    def test_caller_supplied_initrd_overlapping_ab_arena_rejected(self) -> None:
        metadata = {
            'kernel': {'load': '0x40008000', 'size': 4 * 1024 * 1024},
            'fdt': {'load': '0x41ff4000', 'size': 4096},
            'initrd': {'load': '0x41f00000', 'size': 2 * 1024 * 1024},
        }
        with self.assertRaisesRegex(AssertionError, 'RAM regions overlap'):
            mod.memory_check(self.config, 512 * 1024, len(self.fit), metadata)

    def test_fit_staging_must_not_exceed_slot_budget(self) -> None:
        with self.assertRaisesRegex(AssertionError, 'FIT staging'):
            mod.memory_check(self.config, 512 * 1024, 17 * 1024 * 1024)

    def test_manifest_collision_with_spl_bss_rejected(self) -> None:
        metadata = {
            'kernel': {'load': '0x43e00000', 'size': 4096},
            'fdt': {'load': '0x40800000', 'size': 4096},
            'initrd': {'load': '0x40c00000', 'size': 4096},
        }
        with self.assertRaisesRegex(AssertionError, 'RAM regions overlap'):
            mod.memory_check(self.config, 512 * 1024, len(self.fit), metadata)

    def test_manifest_outside_64m_rejected(self) -> None:
        metadata = {
            'kernel': {'load': '0x43ff0000', 'size': 0x20000},
            'fdt': {'load': '0x40800000', 'size': 4096},
            'initrd': {'load': '0x40c00000', 'size': 4096},
        }
        with self.assertRaisesRegex(AssertionError, 'outside 64 MiB'):
            mod.memory_check(self.config, None, None, metadata)

    def test_manifest_unknown_region_rejected(self) -> None:
        with self.assertRaisesRegex(AssertionError, 'kernel, FDT, initrd'):
            mod.memory_check(self.config, None, None, {'kernel': {'load': 1, 'size': 1}})


if __name__ == '__main__':
    unittest.main()
