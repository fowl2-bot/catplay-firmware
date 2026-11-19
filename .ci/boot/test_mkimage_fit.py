"""Opt-in integration fixtures using a real mkimage producer and libfdt.

Run with V851SE_MKIMAGE=/path/to/mkimage, V851SE_LIBFDT=/path/to/libfdt.so.1
and dtc on PATH.  No device, proprietary bytes or firmware are involved.
"""
from __future__ import annotations

import importlib.util
import gzip
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).with_name('check-v851se-fit.py')
spec = importlib.util.spec_from_file_location('v851se_real_mkimage', SCRIPT)
assert spec and spec.loader
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)
CONFIG = (Path(__file__).resolve().parents[2] /
          'meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig').read_text()
PAYLOAD = b'NON-BOOTABLE V851SE SYNTHETIC MKIMAGE INPUT\n' * 64


class MkimageFitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mkimage = os.environ.get('V851SE_MKIMAGE') or shutil.which('mkimage')
        cls.libfdt = os.environ.get('V851SE_LIBFDT') or check.find_library('fdt')
        if not cls.mkimage or not cls.libfdt or not shutil.which('dtc'):
            raise unittest.SkipTest('real mkimage/dtc/libfdt not installed; optional offline integration')

    def generate(self, external: bool, compression: str = 'none') -> bytes:
        with tempfile.TemporaryDirectory(prefix='v851se-mkimage-host-fixture-') as name:
            folder = Path(name)
            payload = gzip.compress(PAYLOAD) if compression == 'gzip' else PAYLOAD
            (folder / 'payload.bin').write_bytes(payload)
            (folder / 'fixture.its').write_text('''/dts-v1/;
/ {
  description = "Synthetic non-bootable FIT CRC32 host test";
  #address-cells = <1>;
  images {
    kernel-1 {
      data = /incbin/("payload.bin");
      type = "kernel";
      arch = "arm";
      os = "linux";
      compression = "COMPRESSION";
      load = <0x40008000>;
      entry = <0x40008000>;
      hash-1 { algo = "crc32"; };
    };
  };
  configurations {
    default = "conf-1";
    conf-1 { description = "Synthetic host-only config"; kernel = "kernel-1"; };
  };
};
'''.replace('COMPRESSION', compression))
            cmd = [self.mkimage]
            if external:
                cmd.append('-E')
            cmd.extend(['-f', 'fixture.its', 'fixture.itb'])
            subprocess.run(cmd, cwd=folder, capture_output=True, text=True,
                           check=True)
            return (folder / 'fixture.itb').read_bytes()

    def test_real_mkimage_embedded_crc32(self) -> None:
        content = self.generate(external=False)
        result = check.verify_fit(content, CONFIG, self.libfdt)
        self.assertEqual(result['algorithms'], ['crc32'])
        self.assertEqual(result['hash_count'], 1)
        self.assertFalse(result['signed_or_authenticated'])
        self.assertFalse(result['flashable'])

    def test_real_mkimage_external_crc32(self) -> None:
        content = self.generate(external=True)
        result = check.verify_fit(content, CONFIG, self.libfdt)
        self.assertEqual(result['hash_count'], 1)
        self.assertEqual(result['image_count'], 1)

    def test_real_mkimage_gzip_expansion_bounded(self) -> None:
        for external in (False, True):
            with self.subTest(external=external):
                content = self.generate(external=external, compression='gzip')
                result = check.verify_fit(content, CONFIG, self.libfdt)
                self.assertEqual(result['hash_count'], 1)
                self.assertEqual(result['memory']['gzip_images_decompressed_and_bounded'], 1)
                self.assertEqual(result['memory']['validated_gzip_expanded_bytes'], len(PAYLOAD))

    def test_corrupted_real_mkimage_payload_rejected(self) -> None:
        for external in (False, True):
            with self.subTest(external=external):
                content = bytearray(self.generate(external))
                pos = content.find(PAYLOAD)
                self.assertGreaterEqual(pos, 0)
                content[pos + 4] ^= 0x1
                with self.assertRaisesRegex(ValueError, 'payload hash mismatch'):
                    check.verify_fit(bytes(content), CONFIG, self.libfdt)


if __name__ == '__main__':
    unittest.main()
