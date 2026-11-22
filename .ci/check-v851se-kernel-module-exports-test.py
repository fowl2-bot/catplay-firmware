#!/usr/bin/env python3
"""Fixture tests for the real V851SE module export readiness gate."""
from pathlib import Path
import importlib.util
import tempfile
import unittest

FILE = Path(__file__).with_name('check-v851se-kernel-module-exports.py')
spec = importlib.util.spec_from_file_location('module_exports', FILE)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class ModuleExportsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.build = Path(self.tmp.name) / 'build'
        self.staged = Path(self.tmp.name) / 'staged'
        self.config = (b'CONFIG_MODULES=y\nCONFIG_LOCALVERSION="-c2a"\n'
                       b'CONFIG_USB_GADGET=y\nCONFIG_USB_ROLE_SWITCH=y\n'
                       b'CONFIG_USB_MUSB_SUNXI=y\n')
        self.symvers = ''.join(
            f'0x00000000\t{name}\tvmlinux\tEXPORT_SYMBOL_GPL\t\n'
            for name in sorted(mod.REQUIRED_EXPORTS)
        ).encode()
        for root in (self.build, self.staged):
            self.write(root / '.config', self.config)
            self.write(root / 'include/config/kernel.release', b'7.2.13-c2a\n')
            self.write(root / 'include/generated/autoconf.h', b'#define CONFIG_MODULES 1\n')
            self.write(root / 'Module.symvers', self.symvers)
        self.write(self.build / 'include/generated/utsrelease.h', b'#define UTS_RELEASE "7.2.13-c2a"\n')
        self.write(self.staged / 'kernel-abiversion', b'7.2.13-c2a\n')
        self.write(self.staged / 'scripts/module.lds', b'SECTIONS {}\n')

    @staticmethod
    def write(path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def test_real_staged_exports_pass(self):
        result = mod.validate(self.build, self.staged)
        self.assertEqual(result['real_exported_symbol_count'], len(mod.REQUIRED_EXPORTS))
        self.assertIn('external CatPlay gadget .ko not verified', result['result'])

    def test_macro_target_missing_fails(self):
        broken = self.symvers.replace(b'usb_gadget_register_driver_owner',
                                      b'usb_gadget_register_driver_missing')
        self.write(self.build / 'Module.symvers', broken)
        self.write(self.staged / 'Module.symvers', broken)
        with self.assertRaisesRegex(mod.PreflightError, 'usb_gadget_register_driver_owner'):
            mod.validate(self.build, self.staged)

    def test_disabled_usb_role_switch_fails(self):
        broken = self.config.replace(b'CONFIG_USB_ROLE_SWITCH=y\n', b'# CONFIG_USB_ROLE_SWITCH is not set\n')
        self.write(self.build / '.config', broken)
        self.write(self.staged / '.config', broken)
        with self.assertRaisesRegex(mod.PreflightError, 'CONFIG_USB_ROLE_SWITCH=y'):
            mod.validate(self.build, self.staged)

    def test_missing_kernel_symvers_fails(self):
        (self.build / 'Module.symvers').unlink()
        with self.assertRaisesRegex(mod.PreflightError, 'Module.symvers'):
            mod.validate(self.build, self.staged)

    def test_unstaged_kernel_symbols_fails(self):
        (self.staged / 'Module.symvers').unlink()
        with self.assertRaisesRegex(mod.PreflightError, 'Module.symvers'):
            mod.validate(self.build, self.staged)

    def test_missing_gadget_export_fails(self):
        self.write(self.build / 'Module.symvers', self.symvers.replace(b'usb_ep_queue', b'usb_ep_quiet'))
        self.write(self.staged / 'Module.symvers', self.symvers.replace(b'usb_ep_queue', b'usb_ep_quiet'))
        with self.assertRaisesRegex(mod.PreflightError, 'usb_ep_queue'):
            mod.validate(self.build, self.staged)

    def test_offline_replica_never_passes_official_yocto_check(self):
        self.write(self.staged / 'OFFLINE_STAGE_NOT_OFFICIAL.json', b'{"kind":"OFFLINE"}\n')
        with self.assertRaisesRegex(mod.PreflightError, 'not official Yocto'):
            mod.validate(self.build, self.staged)

    def test_mismatched_release_fails(self):
        self.write(self.staged / 'kernel-abiversion', b'7.2.13\n')
        with self.assertRaisesRegex(mod.PreflightError, 'ABI release mismatch'):
            mod.validate(self.build, self.staged)

    def test_missing_module_linker_script_fails(self):
        (self.staged / 'scripts/module.lds').unlink()
        with self.assertRaisesRegex(mod.PreflightError, 'module.lds'):
            mod.validate(self.build, self.staged)

    def test_mismatched_config_fails(self):
        self.write(self.staged / '.config', b'CONFIG_MODULES=y\n')
        with self.assertRaisesRegex(mod.PreflightError, 'staged kernel config differs'):
            mod.validate(self.build, self.staged)

    def test_bad_kconfig_suffix_fails(self):
        self.write(self.build / '.config', b'CONFIG_MODULES=y\nCONFIG_LOCALVERSION=""\n')
        with self.assertRaisesRegex(mod.PreflightError, 'localversion'):
            mod.validate(self.build, self.staged)


if __name__ == '__main__':
    unittest.main()
