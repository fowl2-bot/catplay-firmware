#!/usr/bin/env python3
"""Synthetic ELF/modinfo negative tests; never claim actual gadget compile."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import struct
import tempfile
import unittest

MODULE = Path(__file__).with_name('check-v851se-kernel-gadget-abi.py')
spec = importlib.util.spec_from_file_location('gadget_abi', MODULE)
assert spec and spec.loader
abi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(abi)


class GadgetAbiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.destination = self.root / 'tmp/work/cortexa7t2hf-neon-oe-linux-musleabi/catplay-g-iphone/git-r0/image/lib/modules/7.2.13-c2a/extra'
        self.destination.mkdir(parents=True)
        elf_header = bytearray(52)
        elf_header[:7] = b'\x7fELF\x01\x01\x01'
        struct.pack_into('<HHI', elf_header, 16, 1, 40, 1)
        self.header = bytes(elf_header)
        for name in abi.EXPECTED:
            (self.destination / name).write_bytes(self.header + b'kernel-module-fixture')
        self.meta = "String dump of section '.modinfo':\n  [ 0] vermagic=7.2.13-c2a SMP mod_unload ARMv7\n [45] depends=\n"

    def inspect(self, reader=None, expected_kernel=None, validate_packages=False,
                kernel_config=None):
        return abi.inspect(self.root, reader=reader or (lambda _: self.meta),
                           expected_kernel=expected_kernel,
                           validate_packages=validate_packages,
                           kernel_config=kernel_config)

    def package(self, name: str, *, owner: str | None = None, debug: bool = False):
        pkg = owner or ('kernel-module-' + name.removesuffix('.ko').replace('_', '-') + '-7.2.13')
        suffix = 'lib/modules/7.2.13-c2a/extra/' + ('.debug/' if debug else '') + name
        target = self.destination.parents[4] / 'packages-split' / pkg / suffix
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((self.destination / name).read_bytes())
        return target

    def package_all(self):
        for name in abi.EXPECTED:
            self.package(name)

    def test_five_modules_match_vermagic(self):
        report = self.inspect(expected_kernel='7.2.13-c2a')
        self.assertEqual(5, report['module_count'])
        self.assertTrue(report['not_flashable'])
        self.assertEqual(set(abi.EXPECTED), {entry['module'] for entry in report['modules']})

    def test_realistic_per_module_package_split(self):
        self.package_all()
        report = self.inspect(validate_packages=True)
        self.assertTrue(report['package_split_validated'])
        self.assertEqual(5, len([row['package'] for row in report['modules']]))

    def test_packaged_elf_may_be_debug_stripped_but_modinfo_stable(self):
        self.package_all()
        (self.destination.parents[4] / 'packages-split' / 'kernel-module-g-iphone-7.2.13' /
         'lib/modules/7.2.13-c2a/extra/g_iphone.ko').write_bytes(self.header + b'stripped-fixture')
        report = self.inspect(validate_packages=True)
        g = next(row for row in report['modules'] if row['module'] == 'g_iphone.ko')
        self.assertNotEqual(g['sha256'], g['packaged_sha256'])

    def test_debug_module_excluded_from_runtime_inventory(self):
        self.package_all()
        self.package('g_iphone.ko', owner='catplay-g-iphone-dbg', debug=True)
        self.assertEqual(5, self.inspect(validate_packages=True)['module_count'])

    def test_runtime_package_owner_mismatch_rejected(self):
        self.package_all()
        path = self.destination.parents[4] / 'packages-split/kernel-module-g-iphone-7.2.13/lib/modules/7.2.13-c2a/extra/g_iphone.ko'
        wrong = self.destination.parents[4] / 'packages-split/wrong-package/lib/modules/7.2.13-c2a/extra/g_iphone.ko'
        wrong.parent.mkdir(parents=True)
        path.rename(wrong)
        with self.assertRaisesRegex(abi.ModuleAbiError, 'unexpected package owner'):
            self.inspect(validate_packages=True)

    def test_missing_split_module_rejected(self):
        self.package_all()
        path = self.destination.parents[4] / 'packages-split/kernel-module-iap2-hid-7.2.13/lib/modules/7.2.13-c2a/extra/iap2_hid.ko'
        path.unlink()
        with self.assertRaisesRegex(abi.ModuleAbiError, 'Incomplete packaged'):
            self.inspect(validate_packages=True)

    def test_package_vermagic_regression_rejected(self):
        self.package_all()
        def reader(path):
            if 'packages-split' in path.parts and path.name == 'g_iphone.ko':
                return self.meta.replace('SMP mod_unload', 'mod_unload')
            return self.meta
        with self.assertRaisesRegex(abi.ModuleAbiError, 'packaged ELF ABI differs'):
            self.inspect(reader=reader, validate_packages=True)

    def test_kernel_config_vermagic_feature_equality(self):
        matching = 'CONFIG_SMP=y\nCONFIG_MODULE_UNLOAD=y\n# CONFIG_MODVERSIONS is not set\n'
        report = self.inspect(kernel_config=matching)
        self.assertTrue(report['resolved_kernel_config_features_validated'])
        self.assertEqual({'CONFIG_SMP': True, 'CONFIG_MODULE_UNLOAD': True,
                          'CONFIG_MODVERSIONS': False},
                         report['resolved_kernel_config_features'])

    def test_inherited_uniprocessor_config_requires_no_smp_or_unload(self):
        # Real inherited tracked defconfig, not a resolved BitBake .config.
        inherited = MODULE.parents[1] / 'meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig'
        original = self.meta
        self.meta = original.replace(' SMP mod_unload ARMv7', ' ARMv7')
        try:
            report = self.inspect(kernel_config=inherited.read_text())
            self.assertTrue(report['resolved_kernel_config_features_validated'])
        finally:
            self.meta = original

    def test_modules_may_agree_but_disagree_with_actual_config(self):
        actual = '# CONFIG_SMP is not set\n# CONFIG_MODULE_UNLOAD is not set\n# CONFIG_MODVERSIONS is not set\n'
        with self.assertRaisesRegex(abi.ModuleAbiError, 'CONFIG_SMP=n'):
            self.inspect(kernel_config=actual)

    def test_kernel_config_module_unload_and_modversions_mismatches(self):
        for changed, message in (
            ('# CONFIG_MODULE_UNLOAD is not set', 'CONFIG_MODULE_UNLOAD=n'),
            ('CONFIG_MODVERSIONS=y', 'CONFIG_MODVERSIONS=y'),
        ):
            config = 'CONFIG_SMP=y\n' + changed + '\n'
            if not changed.startswith('CONFIG_MODVERSIONS'):
                config += '# CONFIG_MODVERSIONS is not set\n'
            else:
                config += 'CONFIG_MODULE_UNLOAD=y\n'
            with self.subTest(config=changed), self.assertRaisesRegex(abi.ModuleAbiError, message):
                self.inspect(kernel_config=config)

    def test_missing_or_duplicate_resolved_config_symbol_rejected(self):
        for bad in ('CONFIG_SMP=y\nCONFIG_MODULE_UNLOAD=y\n',
                    'CONFIG_SMP=y\nCONFIG_SMP=y\nCONFIG_MODULE_UNLOAD=y\n'
                    '# CONFIG_MODVERSIONS is not set\n'):
            with self.assertRaisesRegex(abi.ModuleAbiError, 'missing/duplicate'):
                self.inspect(kernel_config=bad)

    def test_missing_gadget_module_rejected(self):
        (self.destination / 'g_iphone.ko').unlink()
        with self.assertRaisesRegex(abi.ModuleAbiError, 'Incomplete'):
            self.inspect()

    def test_missing_install_image_diagnoses_rm_work(self):
        for p in self.destination.iterdir():
            p.unlink()
        with self.assertRaisesRegex(abi.ModuleAbiError, 'Incomplete'):
            self.inspect()

    def test_wrong_elf_class_or_machine_rejected(self):
        for position, value in ((4, 2), (18, 62)):
            with self.subTest(position=position):
                path = self.destination / 'g_iphone.ko'
                corrupted = bytearray(self.header)
                corrupted[position] = value
                path.write_bytes(corrupted)
                with self.assertRaises(abi.ModuleAbiError):
                    self.inspect()
                path.write_bytes(self.header)

    def test_mixed_old_and_new_install_images_rejected(self):
        original = self.destination / 'iap2_scan.ko'
        other = self.root / 'tmp2/work/another-tune/catplay-g-iphone/old-r0/image/lib/modules/7.2.13-c2a/extra'
        other.mkdir(parents=True)
        original.rename(other / original.name)
        with self.assertRaisesRegex(abi.ModuleAbiError, 'multiple BitBake install images'):
            self.inspect()

    def test_duplicated_vermagic_rejected(self):
        with self.assertRaisesRegex(abi.ModuleAbiError, 'exactly one vermagic'):
            self.inspect(reader=lambda _: self.meta + ' [80] vermagic=7.2.13-c2a SMP mod_unload ARMv7\n')

    def test_usrmerge_module_install_path_allowed(self):
        module = self.destination / 'g_iphone.ko'
        usr = self.destination.parents[3] / 'usr/lib/modules/7.2.13-c2a/extra'
        usr.mkdir(parents=True)
        module.rename(usr / module.name)
        self.assertEqual(5, self.inspect()['module_count'])

    def test_wrong_kernel_release_rejected(self):
        with self.assertRaisesRegex(abi.ModuleAbiError, 'kernel.release'):
            self.inspect(expected_kernel='7.2.13-other')

    def test_inconsistent_vermagic_rejected(self):
        def reader(path):
            if path.name == 'g_iphone.ko':
                return self.meta.replace('SMP mod_unload', 'mod_unload')
            return self.meta
        with self.assertRaisesRegex(abi.ModuleAbiError, 'inconsistent ABIs'):
            self.inspect(reader=reader)

    def test_stale_vermagic_rejected(self):
        with self.assertRaisesRegex(abi.ModuleAbiError, 'vermagic'):
            self.inspect(reader=lambda _: self.meta.replace('7.2.13-c2a', '7.2.12-c2a'))

    def test_unexpected_module_rejected(self):
        (self.destination / 'other.ko').write_bytes(self.header)
        with self.assertRaisesRegex(abi.ModuleAbiError, 'Unexpected'):
            self.inspect()

    def test_empty_modinfo_rejected(self):
        with self.assertRaisesRegex(abi.ModuleAbiError, 'vermagic'):
            self.inspect(reader=lambda _: "String dump of section '.modinfo':\n")


if __name__ == '__main__':
    unittest.main()
