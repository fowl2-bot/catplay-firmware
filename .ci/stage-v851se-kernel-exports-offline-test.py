#!/usr/bin/env python3
"""No host compiler or kernel build invoked: isolated staging fixture tests."""
from pathlib import Path
import importlib.util
import json
import tempfile
from unittest import TestCase, main, mock

p = Path(__file__).with_name('stage-v851se-kernel-exports-offline.py')
spec = importlib.util.spec_from_file_location('v851se_offline_stage', p)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class OfflineStageTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.build = self.root / 'build'
        self.source = self.root / 'source'
        self.out = self.root / 'out' / 'offline'
        self.out.parent.mkdir(parents=True)
        self.cpp = self.root / 'cpp'
        self.make(self.cpp, b'fake compiler fixture\n')
        self.make(self.source / 'scripts/module.lds.S', b'SECTIONS {}\n')
        self.make(self.build / '.config', b'CONFIG_MODULES=y\nCONFIG_LOCALVERSION="-c2a"\n')
        self.make(self.build / 'include/config/kernel.release', b'7.2.13-c2a\n')
        self.make(self.build / 'include/generated/utsrelease.h', b'#define UTS_RELEASE "7.2.13-c2a"\n')
        self.make(self.build / 'include/generated/autoconf.h', b'#define CONFIG_MODULES 1\n')
        self.make(self.build / 'include/config/auto.conf', b'CONFIG_MODULES=y\n')
        self.make(self.build / 'arch/arm/include/generated/asm/foo.h', b'test\n')
        self.make(self.build / 'scripts/basic/fixdep', b'fixture\n')
        self.make(self.build / 'System.map', b'0x40000000 _stext\n')
        self.sym = self.root / 'real.symvers'
        self.make(self.sym, (''.join(
            f'0x00000000\tfake_export_{n}\tvmlinux\tEXPORT_SYMBOL_GPL\t\n'
            for n in range(1001)
        ) + '0x00000000\tusb_gadget_unregister_driver\tvmlinux\tEXPORT_SYMBOL_GPL\t\n').encode())

    @staticmethod
    def make(path: Path, content: bytes):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    @mock.patch.object(mod.subprocess, 'run')
    def test_reproducible_offline_bundle_passes(self, runner):
        runner.return_value.stdout = b'SECTIONS {\n /DISCARD/ : {}\n __ksymtab 0 : {}\n}\n'
        result = mod.offline_stage(self.build, self.source, self.sym, self.cpp, self.out)
        self.assertEqual(result['symbols'], 1002)
        self.assertEqual((self.out / 'include/config/kernel.release').read_text().strip(), mod.RELEASE)
        self.assertEqual((self.out / 'Module.symvers').read_bytes(), self.sym.read_bytes())
        self.assertEqual((self.out / 'scripts/module.lds').read_bytes(), runner.return_value.stdout)
        self.assertEqual(json.loads((self.out / 'OFFLINE_STAGE_NOT_OFFICIAL.json').read_text())['kind'],
                         'OFFLINE_KBUILD_PREFLIGHT_ONLY_NOT_YOCTO_STAGING')

    @mock.patch.object(mod.subprocess, 'run')
    def test_existing_bundle_not_overwritten(self, runner):
        runner.return_value.stdout = b'SECTIONS { /DISCARD/ : {} __ksymtab : {} }'
        self.out.mkdir()
        with self.assertRaisesRegex(ValueError, 'refusing to overwrite'):
            mod.offline_stage(self.build, self.source, self.sym, self.cpp, self.out)

    def test_bad_kernel_release_fails(self):
        self.make(self.build / 'include/config/kernel.release', b'7.2.13\n')
        with self.assertRaisesRegex(ValueError, 'kernel release mismatch'):
            mod.checked_release(self.build)

    def test_bad_config_fails(self):
        self.make(self.build / '.config', b'CONFIG_MODULES=y\nCONFIG_LOCALVERSION=""\n')
        with self.assertRaisesRegex(ValueError, 'localversion'):
            mod.checked_release(self.build)

    @mock.patch.object(mod.subprocess, 'run')
    def test_broken_compiler_output_fails(self, runner):
        runner.return_value.stdout = b'NOT A LINKER SCRIPT\n'
        with self.assertRaisesRegex(ValueError, 'missing expected sections'):
            mod.preprocess_module_linker_script(self.source, self.build, self.cpp)

    def test_missing_source_artifact_fails(self):
        (self.build / 'include/generated/utsrelease.h').unlink()
        with self.assertRaisesRegex(ValueError, 'missing or empty real build file'):
            mod.checked_release(self.build)


if __name__ == '__main__':
    main()
