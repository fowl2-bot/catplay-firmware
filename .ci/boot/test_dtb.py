"""Synthetic DTB memory/CMA declarations, checked with the real libfdt ABI."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import struct
import unittest

MODULE = Path(__file__).with_name('check-v851se-dtb.py')
spec = importlib.util.spec_from_file_location('v851se_dtb_check', MODULE)
assert spec and spec.loader
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)

from test_fit import fixture


class DtbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.libfdt = os.environ.get('V851SE_LIBFDT') or checker.fit.find_library('fdt')
        if not cls.libfdt:
            raise unittest.SkipTest('upstream libfdt library not available')

    def validate(self, **kwargs):
        return checker.verify_dtb(fixture(memory_start=0x40000000, **kwargs), self.libfdt)

    def test_generated_like_memory_is_64mb(self):
        result = self.validate()
        self.assertEqual(result['declared_dram_bytes'], 67108864)
        self.assertEqual(result['declared_dram_end_exclusive'], '0x44000000')
        self.assertFalse(result['runtime_ram_size_verified'])
        self.assertFalse(result['kernel_cma_base_verified'])
        self.assertFalse(result['flashable'])

    def test_dynamic_cma_size_has_no_proven_base(self):
        result = self.validate(reserved=True)
        self.assertEqual(result['reserved_memory_nodes'], 1)
        self.assertEqual(result['dynamic_reserved_memory_nodes'], 1)
        self.assertFalse(result['kernel_cma_base_verified'])

    def test_missing_memory_node(self):
        blob = fixture(memory_start=0x40000000)
        self.assertEqual(blob.count(b'memory\x00'), 1)
        blob = blob.replace(b'memory\x00', b'memqry\x00', 1)
        with self.assertRaisesRegex(ValueError, 'declared memory differs'):
            checker.verify_dtb(blob, self.libfdt)

    def test_128mb_memory_not_accepted(self):
        with self.assertRaisesRegex(ValueError, 'declared memory differs'):
            self.validate(memory_size=0x08000000)

    def test_32mb_memory_not_accepted(self):
        with self.assertRaisesRegex(ValueError, 'declared memory differs'):
            self.validate(memory_size=0x02000000)

    def test_wrong_physical_start_not_accepted(self):
        with self.assertRaisesRegex(ValueError, 'declared memory differs'):
            checker.verify_dtb(fixture(memory_start=0x41000000), self.libfdt)

    def test_incorrect_compatible_rejected(self):
        with self.assertRaisesRegex(ValueError, 'compatible is not'):
            self.validate(board_compatible='catplay,unrelated')

    def test_malformed_reg_rejected(self):
        with self.assertRaisesRegex(ValueError, 'malformed memory/reg'):
            self.validate(memory_reg=struct.pack('>I', 0x40000000))

    def test_zero_length_memory_rejected(self):
        with self.assertRaisesRegex(ValueError, 'invalid DRAM region'):
            self.validate(memory_size=0)

    def test_real_fdt_structure_corruption_rejected(self):
        contents = bytearray(fixture(memory_start=0x40000000))
        contents[5] ^= 0xff
        with self.assertRaisesRegex(ValueError, 'totalsize outside'):
            checker.verify_dtb(bytes(contents), self.libfdt)


if __name__ == '__main__':
    unittest.main()
