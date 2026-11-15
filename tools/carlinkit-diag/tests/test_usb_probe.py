import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / 'usb_probe.py'
spec = importlib.util.spec_from_file_location('usb_probe', SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class USBProbeTests(unittest.TestCase):
    def test_scan_and_serial_capture(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            usb = root / '1-2'
            usb.mkdir()
            (usb / 'idVendor').write_text('1234\n')
            (usb / 'idProduct').write_text('abcd\n')
            (usb / 'serial').write_text('SECRET-SERIAL')
            (usb / 'product').write_text('CarPlay dongle')
            r = mod.collect(root)
            self.assertEqual(r['devices'][0]['idVendor'], '1234')
            self.assertEqual(r['devices'][0]['serial'], 'SECRET-SERIAL')
            self.assertEqual(r['devices'][0]['interfaces'], [])

    @unittest.skipIf(os.name == 'nt', 'Linux sysfs interface names contain a colon, which Windows filenames prohibit')
    def test_scan_linux_usb_interface(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            usb = root / '1-2'
            usb.mkdir()
            (usb / 'idVendor').write_text('1234')
            (usb / 'idProduct').write_text('abcd')
            iface = root / '1-2:1.0'
            iface.mkdir()
            (iface / 'bInterfaceClass').write_text('ff')
            (iface / 'bInterfaceSubClass').write_text('42')
            (iface / 'bInterfaceProtocol').write_text('01')
            r = mod.collect(root)
            self.assertEqual(len(r['devices'][0]['interfaces']), 1)
            self.assertIn('ADB-compatible', r['devices'][0]['interfaces'][0]['class_description'])

    def test_diff(self):
        a = {'devices': [{'sysfs_name':'1-1', 'idVendor':'1111', 'idProduct':'2222'}]}
        b = {'devices': a['devices'] + [{'sysfs_name':'1-2', 'idVendor':'3333', 'idProduct':'4444'}]}
        self.assertEqual(len(mod.diff(b, a)), 1)
        self.assertEqual(mod.diff(a, a), [])

    def test_missing_root(self):
        with self.assertRaises(FileNotFoundError):
            mod.scan(Path('/does/not/exist'))

if __name__ == '__main__':
    unittest.main()
