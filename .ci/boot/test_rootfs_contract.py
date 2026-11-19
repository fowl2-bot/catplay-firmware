"""Offline FIT ramdisk versus generated FDT root args; no stock device input."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import unittest

SCRIPT = Path(__file__).with_name('check-v851se-generated.py')
spec = importlib.util.spec_from_file_location('v851se_root_contract', SCRIPT)
assert spec and spec.loader
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

from test_fit import fixture


class RootfsBootargsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.libfdt = os.environ.get('V851SE_LIBFDT') or check.module(
            'check-v851se-fit.py').find_library('fdt')
        if not cls.libfdt:
            raise unittest.SkipTest('native upstream libfdt unavailable')

    def inspect(self, *, args=None, ramdisk=None, config=None):
        dtb = fixture(memory_start=0x40000000, bootargs=args)
        fit = fixture(include_kernel_ref=False, firmware_ref='kernel-1',
                      ramdisk_ref=ramdisk)
        return check.bootargs_rootfs_contract(fit, dtb, self.libfdt)

    def test_no_dtb_chosen_is_unknown_not_successful_rootfs(self):
        r = self.inspect()
        self.assertEqual(r['compiled_dtb_root_device_class'], 'not-declared-in-dtb')
        self.assertFalse(r['rootfs_bootability_verified'])
        self.assertFalse(r['rootfs_storage_location_verified'])

    def test_genuine_prior_dtb_style_initrd_without_ramdisk_rejected(self):
        with self.assertRaisesRegex(ValueError, 'root=/dev/initrd but default FIT has no ramdisk'):
            self.inspect(args='root=/dev/initrd rootfstype=erofs rw quiet')

    def test_ramdisk_reference_makes_initrd_structurally_possible(self):
        r = self.inspect(args='root=/dev/initrd rootfstype=erofs', ramdisk='kernel-1')
        self.assertTrue(r['default_fit_ramdisk_declared'])
        self.assertEqual(r['compiled_dtb_root_device_class'], 'initrd')
        self.assertFalse(r['rootfs_bootability_verified'])

    def test_external_root_is_unproven_not_invalid(self):
        r = self.inspect(args='console=ttyS0 root=/dev/mtdblock5 rootfstype=erofs')
        self.assertEqual(r['compiled_dtb_root_device_class'], 'other-explicit')
        self.assertFalse(r['rootfs_storage_location_verified'])

    def test_multiple_root_args_rejected(self):
        with self.assertRaisesRegex(ValueError, 'multiple root='):
            self.inspect(args='root=/dev/initrd root=/dev/mtdblock3')

    def test_rootless_bootargs_remain_unknown(self):
        r = self.inspect(args='console=ttyS0 quiet')
        self.assertTrue(r['compiled_dtb_bootargs_present'])
        self.assertEqual(r['compiled_dtb_root_device_class'], 'not-declared-in-dtb')
        self.assertFalse(r['rootfs_bootability_verified'])


if __name__ == '__main__':
    unittest.main()
