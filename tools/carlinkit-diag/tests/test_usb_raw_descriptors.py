"""Synthetic-only tests. Never access a USB device."""
import importlib.util
from pathlib import Path
import unittest

SRC = Path(__file__).resolve().parents[1] / "usb_raw_descriptors.py"
spec = importlib.util.spec_from_file_location("usb_raw_descriptors", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def synthetic():
    device = bytearray((18, 1, 0, 2, 0, 0, 0, 64, 0xac, 5, 0xa8, 0x12,
                        0, 1, 1, 2, 3, 4))
    for value in range(1, 5):
        device.extend((9, 2, 25, 0, 1, value, 0, 0x80, 50))
        device.extend((9, 4, 0, 0, 1, 255, 1, 1, 0))
        device.extend((7, 5, 0x81, 2, 64, 0, 0))
    return bytes(device)


class RawDescriptorTests(unittest.TestCase):
    def test_complete(self):
        report = mod.parse_raw(synthetic())
        self.assertTrue(report["complete"])
        self.assertFalse(report["proves_usb_functionality"])
        self.assertEqual([s["value"] for s in report["configurations"]], [1, 2, 3, 4])
        self.assertEqual([s["endpoints"] for s in report["configurations"]], [1] * 4)

    def test_truncated_rejected(self):
        with self.assertRaises(mod.InvalidDescriptor):
            mod.parse_raw(synthetic()[:-1])

    def test_invalid_count_rejected(self):
        raw = bytearray(synthetic())
        raw[22] = 2
        with self.assertRaises(mod.InvalidDescriptor):
            mod.parse_raw(bytes(raw))

    def test_unexpected_identity_rejected(self):
        raw = bytearray(synthetic())
        raw[10] = 0xff
        with self.assertRaises(mod.InvalidDescriptor):
            mod.parse_raw(bytes(raw))


if __name__ == "__main__":
    unittest.main()
