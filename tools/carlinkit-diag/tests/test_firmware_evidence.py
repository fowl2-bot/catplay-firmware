import importlib.util
import struct
import unittest
from pathlib import Path
SRC = Path(__file__).resolve().parents[1] / 'firmware_evidence.py'
spec = importlib.util.spec_from_file_location('firmware_evidence', SRC)
import sys
sys.path.insert(0, str(SRC.parent))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class FirmwareEvidenceTests(unittest.TestCase):
    def test_uimage_arm(self):
        raw = bytearray(64)
        struct.pack_into('>7I4B32s',raw,0,0x27051956,0,0,234,0x40000000,0x40000000,0,5,2,2,0,b'Linux test')
        out=mod.parse_boot_header(raw)
        self.assertEqual(out['architecture'],'ARM')
        self.assertFalse(out['header_crc32_matches'])
        self.assertEqual(out['load_address'],'0x40000000')

    def test_android_is_container_not_os(self):
        raw=bytearray(128)
        raw[:8]=b'ANDROID!'
        struct.pack_into('<10I',raw,8,4096,0,0,0,0,0,0,2048,0,0)
        raw[48:58]=b'v851se-xyz'
        out=mod.parse_boot_header(raw)
        self.assertEqual(out['page_size'],2048)
        self.assertIn('does NOT imply',out['type'])

    def test_unknown(self):
        self.assertIsNone(mod.parse_boot_header(b'invalid'))
