"""Pure-text fixture tests: never contact a USB controller."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / "usb_descriptor_baseline.py"
spec = importlib.util.spec_from_file_location("usb_descriptor_baseline", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def descriptor(order=(0, 1), packet=64):
    parts = ["Bus 001 Device 004: ID 05ac:12a8 Apple Inc. iPhone",
             "Device Descriptor:", "  bcdUSB 2.00", "  bDeviceClass 0",
             "  bDeviceSubClass 0", "  bDeviceProtocol 0", "  bMaxPacketSize0 64",
             "  idVendor 0x05ac Apple", "  idProduct 0x12a8 iPhone", "  bcdDevice 1.00",
             "  iSerial 3 SECRET_SN_FROM_DONGLE", "  bNumConfigurations 4"]
    for conf in (1, 2, 3, 4):
        parts += ["Configuration Descriptor:", f"  bConfigurationValue {conf}",
                  "  bNumInterfaces 2", "  bmAttributes 0x80", "  MaxPower 500mA"]
        for interface in order:
            parts += ["Interface Descriptor:", f"  bInterfaceNumber {interface}",
                      "  bAlternateSetting 0", "  bNumEndpoints 1", "  bInterfaceClass 255",
                      "  bInterfaceSubClass 1", "  bInterfaceProtocol 1",
                      "  iInterface 4 PRIVATE_LOCATION", "Endpoint Descriptor:",
                      f"  bEndpointAddress 0x8{interface + 1} EP 1 IN", "  bmAttributes 0x02 Bulk",
                      f"  wMaxPacketSize 0x{packet:04x} 1x {packet} bytes", "  bInterval 0"]
    return "\n".join(parts)


class DescriptorComparisonTests(unittest.TestCase):
    def test_nested_class_specific_field_is_not_duplicate_endpoint_attribute(self):
        raw = descriptor().replace('  bInterval 0', '  bInterval 0\n    bmAttributes 0x01', 1)
        parsed = mod.parse_lsusb(raw)
        self.assertEqual(parsed[3]["fields"]["bmAttributes"], 2)

    def test_same_structure_and_different_private_serial(self):
        a = descriptor()
        b = a.replace("SECRET_SN_FROM_DONGLE", "DIFFERENT_PRIVATE_SN")
        result = mod.compare(a, b)
        self.assertTrue(result["structural_match"])
        self.assertFalse(result["proves_usb_functionality"])
        self.assertNotIn("SECRET", str(result))
        self.assertNotIn("PRIVATE", str(result))
        self.assertEqual(result["baseline_sha256"], result["restored_sha256"])

    def test_interface_reorder_detected(self):
        result = mod.compare(descriptor((0, 1)), descriptor((1, 0)))
        self.assertFalse(result["structural_match"])
        self.assertEqual(result["reason"], "descriptor_numeric_fields_changed")

    def test_endpoint_size_change_detected(self):
        result = mod.compare(descriptor(), descriptor(packet=32))
        self.assertFalse(result["structural_match"])

    def test_missing_interface_and_endpoint_rejected(self):
        with self.assertRaises(mod.IncompleteCapture):
            mod.parse_lsusb(descriptor().split("Interface Descriptor:")[0])
        with self.assertRaises(mod.IncompleteCapture):
            mod.parse_lsusb(descriptor().replace("  bNumEndpoints 1", "  bNumEndpoints 2"))

    def test_truncated_configuration_rejected(self):
        with self.assertRaises(mod.IncompleteCapture):
            mod.parse_lsusb(descriptor().replace("  bNumConfigurations 4", "  bNumConfigurations 3"))

    def test_other_usb_device_cannot_pass_as_stock(self):
        with self.assertRaises(mod.IncompleteCapture):
            mod.parse_lsusb(descriptor().replace("0x12a8", "0x1234"))

    def test_duplicate_config_and_partial_four_config_rejected(self):
        with self.assertRaises(mod.IncompleteCapture):
            mod.parse_lsusb(descriptor().replace("  bConfigurationValue 4", "  bConfigurationValue 1"))
        with self.assertRaises(mod.IncompleteCapture):
            mod.parse_lsusb(descriptor().split("Configuration Descriptor:")[-1])

    def test_duplicate_device_rejected(self):
        with self.assertRaises(mod.IncompleteCapture):
            mod.parse_lsusb(descriptor() + "\n" + descriptor())

    def test_cli_does_not_expose_private_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "private-a.txt", Path(tmp) / "private-b.txt"
            a.write_text(descriptor())
            b.write_text(descriptor((1, 0)))
            p = subprocess.run([sys.executable, str(SRC), str(a), str(b)],
                               text=True, capture_output=True, check=True)
            self.assertIn('"structural_match": false', p.stdout)
            self.assertNotIn("SECRET_SN", p.stdout)
            self.assertNotIn(str(a), p.stdout)


if __name__ == "__main__":
    unittest.main()
