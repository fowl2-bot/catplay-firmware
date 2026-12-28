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
        data = {'C2A_APPEND': mod.EXPECTED_BOOTARGS, 'C2A_BOOTARGS': mod.EXPECTED_BOOTARGS,
                'INITRAMFS_IMAGE': 'c2a-initrd-image', 'MACHINE': 'v851se-yunlian',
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
                           ('INITRAMFS_IMAGE', ''),
                           ('C2A_BOOTARGS', 'root=/dev/mtdblock3'),
                           ('C2A_BOOTARGS', 'quiet'),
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

    def media(self):
        artifacts = ' '.join(f'/tmp/{source},v851se-yunlian{suffix},{enabled}' for source, suffix, enabled in (
            ('fitImage', '.fitImage', 1),
            ('c2a-initrd-image-v851se-yunlian.erofs-lz4hc', '.initrd.bin', 1),
            ('rootfs.c2aflash', '.c2aflash', 0),
            ('rootfs.c2aota', '.c2aota', 0),
            ('rootfs.wic', '.wic', 0),
        ))
        return ({'C2A_SYSTEM_IMAGE': 'c2a-system-image', 'C2A_ROOTFS_FSTYPE': 'ubi',
                 'UBI_VOLNAME': 'persist', 'IMAGE_FSTYPES': 'tar.gz ubi'},
                {'IMAGE_FSTYPES': 'erofs-lz4hc tar.gz', 'INITRAMFS_IMAGE': 'c2a-initrd-image'},
                {'C2A_USE_FITIMAGE': '1', 'C2A_WIC_INITRAMFS_EXT': 'erofs-lz4hc',
                 'C2A_BUNDLE_ARTIFACTS': artifacts},
                {'INITRAMFS_IMAGE': 'c2a-initrd-image', 'C2A_BOOTARGS': mod.EXPECTED_BOOTARGS})

    def test_media_contract_never_claims_mapped_boot(self):
        report = mod.inspect_rootfs_artifacts(*self.media())
        self.assertEqual(report['system_ubi_volume_name'], 'persist')
        self.assertTrue(report['bundle_requires_separate_erofs'])
        self.assertFalse(report['external_erofs_partition_map_verified'])
        self.assertFalse(report['flashable'])

    def test_media_contract_rejects_unreviewed_flash_or_false_fit_ramdisk(self):
        for index, key, value in (
            (0, 'C2A_ROOTFS_FSTYPE', 'erofs'),
            (0, 'UBI_VOLNAME', 'root'),
            (1, 'IMAGE_FSTYPES', 'tar.gz'),
            (2, 'C2A_USE_FITIMAGE', '0'),
            (2, 'C2A_FLASH_PARTITIONS', 'rootfs:0x100000'),
            (3, 'INITRAMFS_IMAGE', ''),
        ):
            sources = self.media()
            sources[index][key] = value
            with self.subTest(key=key, value=value):
                with self.assertRaises(mod.ContractError):
                    mod.inspect_rootfs_artifacts(*sources)

    def test_media_contract_rejects_claim_of_flashable_bundle(self):
        sources = self.media()
        sources[2]['C2A_BUNDLE_ARTIFACTS'] = sources[2]['C2A_BUNDLE_ARTIFACTS'].replace(
            'v851se-yunlian.c2aflash,0', 'v851se-yunlian.c2aflash,1')
        with self.assertRaises(mod.ContractError):
            mod.inspect_rootfs_artifacts(*sources)

    def test_only_final_assignments_not_history_comments(self):
        content = ('# C2A_BOOTARGS="root=/dev/initrd"\n'
                   f'C2A_BOOTARGS="{mod.EXPECTED_BOOTARGS}"\n')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'private.txt'
            p.write_text(content)
            self.assertEqual(mod.read_effective(p)['C2A_BOOTARGS'], mod.EXPECTED_BOOTARGS)
            p.write_text(content + 'C2A_BOOTARGS="root=/dev/initrd"\n')
            with self.assertRaises(mod.ContractError):
                mod.read_effective(p)


if __name__ == '__main__':
    unittest.main()
