"""Unit tests for release packaging and accidental-binary protections."""
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from check_tracked_files import check_files
from package import package


class RepoToolsTests(unittest.TestCase):
    def test_detect_forbidden_image(self):
        self.assertEqual(len(check_files([Path('vendor.swu')])), 1)
        self.assertEqual(len(check_files([Path('backup/id_ed25519')])), 1)
        self.assertEqual(check_files([Path('README.md'), Path('docs/USB-FIRST-SESSION.md')]), [])

    def test_bundle_contains_tools_and_not_firmware(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'tools.zip'
            package(output)
            with ZipFile(output) as archive:
                names = archive.namelist()
                self.assertIn('carlinkit-diagnostics/windows-usb-session.ps1', names)
                self.assertIn('carlinkit-diagnostics/usb_probe.py', names)
                self.assertIn('carlinkit-diagnostics/docs/USB-FIRST-SESSION.md', names)
                self.assertFalse(any(n.endswith('.swu') for n in names))
                self.assertEqual({n for n in names if n.endswith('.json')}, {
                    'carlinkit-diagnostics/ax-firmware-diff.json',
                    'carlinkit-diagnostics/board-evidence.json',
                    'carlinkit-diagnostics/firmware-inventory.json',
                })
                self.assertTrue(all(not n.startswith('/') for n in names))

    def test_bundle_reproducible(self):
        with tempfile.TemporaryDirectory() as temp:
            a, b = Path(temp) / 'a.zip', Path(temp) / 'b.zip'
            package(a)
            package(b)
            self.assertEqual(a.read_bytes(), b.read_bytes())
