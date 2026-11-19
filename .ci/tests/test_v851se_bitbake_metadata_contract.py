"""Deterministic tests for real BitBake -e metadata contract parser."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('bitbake_contract', ROOT / '.ci/v851se-bitbake-metadata-contract.py')
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


class EffectiveMetadataTests(unittest.TestCase):
    def valid(self, kernel=False):
        data = {'C2A_APPEND': 'quiet', 'C2A_BOOTARGS': 'quiet',
                'INITRAMFS_IMAGE': '', 'MACHINE': 'v851se-yunlian',
                'MACHINEOVERRIDES': 'v851:v851s:allwinner:armv7ve:v851se:v851se-yunlian',
                'PREFERRED_PROVIDER_virtual/kernel': 'linux-sunxi'}
        if kernel:
            data['LINUX_VERSION'] = '7.2.13'
        return data

    def test_sane_build_only_metadata_cannot_claim_bootability(self):
        report = mod.inspect(self.valid(), self.valid(kernel=True))
        self.assertFalse(report['flashable'])
        self.assertFalse(report['rootfs_bootability_verified'])
        self.assertFalse(report['bitbake_compilation_performed'])

    def test_rejects_missing_real_root_and_fake_initrd(self):
        for key, value in (('C2A_BOOTARGS', 'root=/dev/initrd quiet'),
                           ('INITRAMFS_IMAGE', 'c2a-initrd-image'),
                           ('C2A_BOOTARGS', 'root=/dev/mtdblock3'),
                           ('C2A_ROOTFS_OFFSET', '0x800000'),
                           ('MACHINEOVERRIDES', 'v851s:v851se:v851se-yunlian'),
                           ('PREFERRED_PROVIDER_virtual/kernel', 'linux-letux')):
            with self.subTest(key=key, value=value):
                data = self.valid()
                data[key] = value
                with self.assertRaises(mod.ContractError):
                    mod.inspect(data, self.valid(kernel=True))

    def test_wrong_kernel_version_or_metadata_drifts(self):
        data = self.valid(kernel=True)
        data['LINUX_VERSION'] = '4.9.191'
        with self.assertRaises(mod.ContractError):
            mod.inspect(self.valid(), data)

    def test_only_final_assignments_not_history_comments(self):
        content = '# C2A_BOOTARGS="root=/dev/initrd"\nC2A_BOOTARGS="quiet"\n'
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'private.txt'
            p.write_text(content)
            self.assertEqual(mod.read_effective(p)['C2A_BOOTARGS'], 'quiet')
            p.write_text(content + 'C2A_BOOTARGS="root=/dev/initrd"\n')
            with self.assertRaises(mod.ContractError):
                mod.read_effective(p)


if __name__ == '__main__':
    unittest.main()
