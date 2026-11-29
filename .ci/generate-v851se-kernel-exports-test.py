#!/usr/bin/env python3
"""Pure local validation tests; do not call toolchain or build kernel."""
from pathlib import Path
import importlib.util
import unittest

p = Path(__file__).with_name('generate-v851se-kernel-exports.py')
spec = importlib.util.spec_from_file_location('v851se_generate_exports', p)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class ExportTableTests(unittest.TestCase):
    def setUp(self):
        self.entries = ''.join(
            f'0x00000000\t{name}\tvmlinux\tEXPORT_SYMBOL_GPL\t\n'
            for name in sorted(mod.REQUIRED)
        )
        self.entries += ''.join(
            f'0x00000000\tfake_symbol_{i}\tvmlinux\tEXPORT_SYMBOL\t\n'
            for i in range(1000)
        )

    def test_valid_kernel_table(self):
        self.assertEqual(mod.verify_symbols(self.entries.encode()), 1000 + len(mod.REQUIRED))

    def test_missing_expected_export(self):
        with self.assertRaisesRegex(ValueError, 'usb_ep_queue'):
            mod.verify_symbols(self.entries.replace('usb_ep_queue', 'wrong_usb_ep_queue').encode())

    def test_wrong_kernel_source(self):
        with self.assertRaisesRegex(ValueError, 'not a genuine vmlinux'):
            mod.verify_symbols(self.entries.replace('\tvmlinux\t', '\tthirdparty\t', 1).encode())

    def test_partial_kernel_table(self):
        with self.assertRaisesRegex(ValueError, 'partial'):
            mod.verify_symbols(('0x00000000\tclass_create\tvmlinux\tEXPORT_SYMBOL\t\n').encode())


if __name__ == '__main__':
    unittest.main()
