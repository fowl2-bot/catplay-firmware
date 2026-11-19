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

    def inspect(self, reader=None, expected_kernel=None):
        return abi.inspect(self.root, reader=reader or (lambda _: self.meta),
                           expected_kernel=expected_kernel)

    def test_five_modules_match_vermagic(self):
        report = self.inspect(expected_kernel='7.2.13-c2a')
        self.assertEqual(5, report['module_count'])
        self.assertTrue(report['not_flashable'])
        self.assertEqual(set(abi.EXPECTED), {entry['module'] for entry in report['modules']})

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
