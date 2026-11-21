"""Fail-closed stock gadget binary audit, without shipping private firmware."""
import importlib.util
from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[1] / 'stock_gadget_binary_audit.py'
spec = importlib.util.spec_from_file_location('stock_gadget_binary_audit', SOURCE)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class StockGadgetBinaryAuditTests(unittest.TestCase):
    def test_rejects_unpinned_image_before_parsing(self):
        with self.assertRaisesRegex(ValueError, 'hash mismatch'):
            module.audit(b'ANDROID!' + b'\0' * 8192)

    def test_fixed_addresses_and_hashes_are_pinned(self):
        self.assertEqual(module.MAKE, 0xc01c8cd0)
        self.assertEqual(module.BASE, 0xc0008000)
        self.assertEqual(len(module.EXPECTED_BOOT_SHA256), 64)
        self.assertEqual(len(module.EXPECTED_RAW_SHA256), 64)

    def test_private_bytes_never_printed(self):
        source = SOURCE.read_text()
        self.assertNotIn('print(raw)', source)
        self.assertNotIn('print(image)', source)
        self.assertNotIn('write_bytes', source)


if __name__ == '__main__':
    unittest.main()
