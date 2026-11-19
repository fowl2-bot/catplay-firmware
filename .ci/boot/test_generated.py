"""Opt-in private generated-boot-chain integration checks (never upload FIT).

For actual local test reconstructed from open-source components, set all:
V851SE_COMPONENT_BUILD_ROOT, V851SE_COMPONENT_FIT, V851SE_COMPONENT_DTB,
V851SE_READELF and V851SE_LIBFDT. No fixture paths are embedded in Git.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).with_name('check-v851se-generated.py')
spec = importlib.util.spec_from_file_location('v851se_generated_components', SCRIPT)
assert spec and spec.loader
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


class GeneratedComponentIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        values = [os.environ.get(name) for name in (
            'V851SE_COMPONENT_BUILD_ROOT', 'V851SE_COMPONENT_FIT',
            'V851SE_COMPONENT_DTB', 'V851SE_READELF', 'V851SE_LIBFDT')]
        if not all(values):
            raise unittest.SkipTest('no complete trusted component/FIT/DTB fixture supplied')
        cls.build, cls.fit, cls.dtb = [Path(v) for v in values[:3]]
        cls.readelf, cls.libfdt = values[3:]
        cls.main_config = (cls.build / 'v851-main/.config').read_text()
        if any(not p.exists() for p in (cls.build, cls.fit, cls.dtb)):
            raise unittest.SkipTest('requested local private artifact fixture unavailable')

    def run_checker(self, *, fit=None, dtb=None, build=None):
        return check.validate(build or self.build, fit or self.fit, dtb or self.dtb,
                              self.readelf, self.libfdt)

    def test_real_compiled_components_fit_and_dtb(self):
        result = self.run_checker()
        self.assertTrue(result['resolved_main_kconfig_verified'])
        self.assertEqual(set(result['spl_variants']), {'main', 'fel', 'staging'})
        self.assertEqual(set(result['u_boot_proper_variants']), {'main', 'staging-proper'})
        self.assertTrue(result['fit']['default_fit_fdt_identical_to_deploy_dtb'])
        self.assertFalse(result['fit_input_generation_provenance_attested'])
        self.assertFalse(result['hardware_boot_verified'])
        self.assertEqual(result['rootfs_bootargs']['compiled_dtb_root_device_class'],
                         'not-declared-in-dtb')
        self.assertFalse(result['rootfs_bootargs']['rootfs_bootability_verified'])
        self.assertFalse(result['flashable'])

    def test_real_gzip_fit_fdt_matches_after_expansion(self):
        path = os.environ.get('V851SE_COMPONENT_FIT_GZIP')
        if not path:
            self.skipTest('no real mkimage-generated gzip-FDT fixture supplied')
        result = self.run_checker(fit=Path(path))
        self.assertTrue(result['fit']['default_fit_fdt_identical_to_deploy_dtb'])
        self.assertEqual(result['fit']['default_fit_fdt_compression'], 'gzip')
        self.assertEqual(result['fit']['default_fit_fdt_expanded_bytes'],
                         len(self.dtb.read_bytes()))

    def test_real_legacy_dtb_with_no_fit_ramdisk_rejected(self):
        path = os.environ.get('V851SE_LEGACY_NO_RAMDISK_FIT')
        dtb = os.environ.get('V851SE_LEGACY_YOCTO_DTB')
        if not path or not dtb:
            self.skipTest('genuine previous Yocto DTB and test FIT not supplied')
        fit = Path(path)
        prior = Path(dtb)
        # Critically, payload/hashes/loads pass standalone and only the
        # chosen rootfs-vs-FIT configuration check rejects this FIT.
        verifier = check.module('check-v851se-fit.py')
        content = fit.read_bytes()
        result = verifier.verify_fit(content, self.main_config, self.libfdt)
        self.assertEqual(result['hash_count'], 2)
        with self.assertRaisesRegex(ValueError, 'root=/dev/initrd but default FIT has no ramdisk'):
            self.run_checker(fit=fit, dtb=prior)

    def test_real_external_fit_header_remains_small(self):
        path = os.environ.get('V851SE_COMPONENT_FIT_EXTERNAL')
        if not path:
            self.skipTest('no real mkimage-generated external-data fixture supplied')
        result = self.run_checker(fit=Path(path))
        self.assertLess(result['fit']['memory']['fit_header_bytes'], 0x100000)
        self.assertGreater(result['fit']['memory']['fit_header_bytes'], 0)
        self.assertFalse(result['fit']['memory']['fit_header_exceeds_spl_malloc_simple_budget'])

    def test_different_compiled_board_dtb_rejected(self):
        image = self.dtb.read_bytes()
        # A changed DTB of the same size still cannot be silently certified
        # as the exact board FDT shipped inside the FIT.
        other = image[:-1] + bytes((image[-1] ^ 1,))
        relation = check.fit_board_dtb_agreement(
            self.fit.read_bytes(), other, self.libfdt, self.main_config)
        self.assertTrue(relation['default_fit_fdt_present'])
        self.assertFalse(relation['default_fit_fdt_identical_to_deploy_dtb'])

    def test_valid_changed_dtb_fails_entire_contract(self):
        image = self.dtb.read_bytes()
        target = b'Yunlian'
        self.assertIn(target, image)
        alternate = image.replace(target, b'Yunlian'.replace(b'n', b'x', 1), 1)
        # Change only a board model string, not the compatible or RAM node;
        # the standalone board-DTB validator must still accept it.
        module = check.module('check-v851se-dtb.py')
        self.assertTrue(module.verify_dtb(alternate, self.libfdt)['dtb_contract'].startswith('PASS'))
        with tempfile.TemporaryDirectory() as temp:
            new_dtb = Path(temp) / 'different-but-valid-board.dtb'
            new_dtb.write_bytes(alternate)
            with self.assertRaisesRegex(ValueError, 'default FDT differs'):
                self.run_checker(dtb=new_dtb)

    def test_corrupted_real_generated_fit_hash_rejected(self):
        data = bytearray(self.fit.read_bytes())
        # The test-FIT contains the real compiled U-Boot payload.
        uboot = (self.build / 'v851-main/u-boot.bin').read_bytes()
        pos = data.find(uboot[:128])
        self.assertGreaterEqual(pos, 0)
        data[pos + 50] ^= 0x80
        with tempfile.TemporaryDirectory() as temp:
            modified = Path(temp) / 'test-only-corrupt.itb'
            modified.write_bytes(data)
            with self.assertRaisesRegex(ValueError, 'payload hash mismatch'):
                self.run_checker(fit=modified)

    def test_missing_default_fdt_rejected_even_when_crc_valid(self):
        mkimage = os.environ.get('V851SE_MKIMAGE')
        if not mkimage:
            self.skipTest('V851SE_MKIMAGE missing for real producer fixture')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'uboot.bin').write_bytes(
                (self.build / 'v851-main/u-boot.bin').read_bytes())
            (root / 'no-fdt.its').write_text('''/dts-v1/;
/ {
  description = "Synthetic FIT missing FDT for contract rejection";
  #address-cells = <1>;
  images {
    firmware-1 {
      data = /incbin/("uboot.bin");
      type = "firmware";
      arch = "arm";
      os = "u-boot";
      compression = "none";
      load = <0x42000000>;
      entry = <0x42000000>;
      hash-1 { algo = "crc32"; };
    };
  };
  configurations {
    default = "conf-1";
    conf-1 {
      description = "Synthetic firmware-only FIT without FDT";
      firmware = "firmware-1";
    };
  };
};
''')
            subprocess.run([mkimage, '-f', 'no-fdt.its', 'no-fdt.itb'],
                           cwd=root, check=True, capture_output=True, text=True)
            with self.assertRaisesRegex(ValueError, 'lacks a board FDT'):
                self.run_checker(fit=root / 'no-fdt.itb')

    def test_missing_fit_never_substituted(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(FileNotFoundError):
                self.run_checker(fit=Path(temp) / 'missing.itb')

    def test_missing_variant_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            incomplete = Path(temp)
            for variant in ('main', 'fel', 'staging-proper'):
                (incomplete / f'v851-{variant}').symlink_to(
                    self.build / f'v851-{variant}', target_is_directory=True)
            with self.assertRaises(FileNotFoundError):
                self.run_checker(build=incomplete)


if __name__ == '__main__':
    unittest.main()
