"""Deliberately fail-closed source-only root-media/DRAM proof fixtures."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('root_media_proof', ROOT / '.ci/v851se-root-medium-proof.py')
proof = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(proof)


class RootMediumProofTests(unittest.TestCase):
    def sources(self):
        names = (
            'meta-sunxi/conf/machine/v851se-yunlian.conf',
            'meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts',
            'meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/sun8i-v851s-yunlian.dts',
            'meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs-light.conf',
            'meta-carplay/conf/system/include/c2a/persist/ubifs.conf',
            'meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig',
        )
        return [(ROOT / n).read_text() for n in names]

    def test_actual_sources_pass_but_cannot_claim_boot(self):
        output = proof.inspect_sources(*self.sources())
        self.assertEqual(output['dram_bytes'], 64 * 1024 * 1024)
        self.assertEqual(output['fdt_load_offset_mib'], 48)
        self.assertEqual(output['maximum_non_cma_memory_mib_if_reservation_succeeds'], 48)
        self.assertFalse(output['actual_cma_base_verified'])
        self.assertFalse(output['rootfs_bootability_verified'])
        self.assertFalse(output['flashable'])

    def test_mtd_partition_or_unreviewed_root_fails(self):
        for index, before, after in (
            (0, 'C2A_APPEND = "quiet"', 'C2A_APPEND = "root=/dev/mtdblock4 quiet"'),
            (0, 'require conf/system/include/c2a/persist/ubifs.conf',
             'require conf/system/include/v851s3/flash-nand.conf'),
            (1, 'memory@40000000', 'memory@40000000 { partition@0 {} }; /*'),
            (3, 'INITRAMFS_IMAGE = ""', 'INITRAMFS_IMAGE = "c2a-initrd-image"'),
        ):
            with self.subTest(index=index, before=before):
                src = self.sources()
                self.assertIn(before, src[index])
                src[index] = src[index].replace(before, after, 1)
                with self.assertRaises(proof.ProofError):
                    proof.inspect_sources(*src)

    def test_later_overrides_cannot_hide_unreviewed_root_or_ramdisk(self):
        for index, extra in (
            (0, '\nC2A_APPEND:append = " root=/dev/mtdblock4"\n'),
            (0, '\nC2A_BOOTARGS:append = " root=/dev/ubiblock0_0"\n'),
            (0, '\nUBOOT_DTB_LOADADDRESS:append = "0x44000000"\n'),
            (0, '\nC2A_KERNEL_EXTRA_CONFIG[CONFIG_CMA_SIZE_MBYTES]:append = "32"\n'),
            (3, '\nINITRAMFS_IMAGE:append = "c2a-initrd-image"\n'),
            (4, '\nUBI_VOLNAME:append = "rootfs"\n'),
            (4, '\nUBINIZE_ARGS += "-p 262144"\n'),
        ):
            with self.subTest(index=index, extra=extra):
                src = self.sources()
                src[index] += extra
                with self.assertRaises(proof.ProofError):
                    proof.inspect_sources(*src)

    def test_duplicate_dram_and_literal_bootargs_cannot_hide(self):
        for index, extra in (
            (1, '\n/ { memory@40000000 { reg = <0x40000000 0x08000000>; }; };\n'),
            (2, '\n/ { chosen { bootargs = "root=/dev/mtdblock0"; }; };\n'),
            (1, '\n/ { fixed-partitions { }; };\n'),
            (1, '\n/ { chosen { bootargs = "root=/dev/mtdblock2"; }; };\n'),
        ):
            with self.subTest(index=index, extra=extra):
                src = self.sources()
                src[index] += extra
                with self.assertRaises(proof.ProofError):
                    proof.inspect_sources(*src)

    def test_format_include_must_be_active_and_unique(self):
        for before, after in (
            ('require conf/system/include/c2a/machine-boot/fit-erofs-light.conf',
             '# require conf/system/include/c2a/machine-boot/fit-erofs-light.conf'),
            ('require conf/system/include/c2a/persist/ubifs.conf',
             '# require conf/system/include/c2a/persist/ubifs.conf'),
            ('require conf/system/include/c2a/persist/ubifs.conf',
             'include conf/system/include/v851s3/flash-nand.conf'),
        ):
            with self.subTest(before=before, after=after):
                src = self.sources()
                self.assertIn(before, src[0])
                src[0] = src[0].replace(before, after, 1)
                with self.assertRaises(proof.ProofError):
                    proof.inspect_sources(*src)

    def test_duplicate_kernel_source_flags_rejected(self):
        for extra in ('\nCONFIG_MTD_UBI_BLOCK=y\n', '\n# CONFIG_EROFS_FS is not set\n'):
            with self.subTest(extra=extra):
                src = self.sources()
                src[5] += extra
                with self.assertRaises(proof.ProofError):
                    proof.inspect_sources(*src)

    def test_64m_memory_or_cma_change_fails(self):
        for index, before, after in (
            (0, 'UBOOT_DTB_LOADADDRESS = "0x43000000"',
             'UBOOT_DTB_LOADADDRESS = "0x44000000"'),
            (0, 'CONFIG_CMA_SIZE_MBYTES] = "16"', 'CONFIG_CMA_SIZE_MBYTES] = "32"'),
            (1, '0x04000000', '0x08000000'),
        ):
            with self.subTest(index=index):
                src = self.sources()
                self.assertIn(before, src[index])
                src[index] = src[index].replace(before, after, 1)
                with self.assertRaises(proof.ProofError):
                    proof.inspect_sources(*src)

    def test_unverified_ubi_geometry_or_kernel_block_support_fails(self):
        for index, before, after in (
            (4, 'UBI_VOLNAME = "persist"', 'UBI_VOLNAME = "rootfs"'),
            (4, 'UBINIZE_ARGS = "-m 2048 -p 131072 -s 2048"',
             'UBINIZE_ARGS = "-m 4096 -p 262144 -s 4096"'),
            (5, '# CONFIG_MTD_UBI_BLOCK is not set', 'CONFIG_MTD_UBI_BLOCK=y'),
        ):
            with self.subTest(index=index):
                src = self.sources()
                self.assertIn(before, src[index])
                src[index] = src[index].replace(before, after, 1)
                with self.assertRaises(proof.ProofError):
                    proof.inspect_sources(*src)


if __name__ == '__main__':
    unittest.main()
