"""Deliberately fail-closed source-only root-media/layout proof fixtures.

Every case mutates one real source and requires the proof to reject it. The
positive case only proves internal source consistency, never bootability.
"""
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
            'meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig',
        )
        return [ (ROOT / name).read_text() for name in names ]

    def mutate(self, index, before, after):
        src = self.sources()
        self.assertIn(before, src[index])
        src[index] = src[index].replace(before, after, 1)
        return src

    def append(self, index, extra):
        src = self.sources()
        src[index] += extra
        return src

    def assertRejected(self, src):
        with self.assertRaises(proof.ProofError):
            proof.inspect_sources(*src)

    def test_actual_sources_pass_but_cannot_claim_boot(self):
        output = proof.inspect_sources(*self.sources())
        self.assertEqual(output['status'], 'PASS_SOURCE_CANDIDATE_LAYOUT_NOT_BOOTABLE')
        self.assertEqual(output['dram_bytes'], 64 * 1024 * 1024)
        self.assertEqual(output['fdt_load_offset_mib'], 48)
        self.assertEqual(output['maximum_non_cma_memory_mib_if_reservation_succeeds'], 48)
        self.assertEqual(output['root']['device'], '/dev/mtdblock_bbt_ro2')
        self.assertEqual([p['label'] for p in output['partitions']],
                         ['boot0', 'uboot', 'rootfs', 'persist'])
        self.assertEqual(output['fit']['read_offset_bytes'], 0x100000)
        self.assertEqual(output['fit']['read_window_bytes'], 0x800000)
        self.assertEqual(output['ubi']['peb_size'], 0x40000)
        self.assertEqual(output['ubi']['leb_size'], 0x3e000)
        self.assertEqual(output['ubi']['bad_block_max'], 2)
        self.assertEqual(output['ubi']['usable_pebs'], 124)
        self.assertEqual(output['ubi_volume_name'], 'persist')
        self.assertGreaterEqual(output['ubi']['usable_pebs'], output['ubi']['min_required_lebs'])
        self.assertFalse(output['actual_cma_base_verified'])
        self.assertEqual(output['console']['device'], 'ttyS0')
        self.assertEqual(output['console']['uart'], 'uart0')
        self.assertFalse(output['console']['bt_uart_is_console'])
        self.assertFalse(output['console']['usb_gadget_console_proven'])
        self.assertFalse(output['rootfs_bootability_verified'])
        self.assertFalse(output['ubi_image_geometry_verified_against_hardware'])
        self.assertFalse(output['flashable'])

    def test_machine_root_policy_must_match_defined_partition(self):
        for before, after in (
            ('root=/dev/mtdblock_bbt_ro2', 'root=/dev/mtdblock_bbt_ro3'),
            ('root=/dev/mtdblock_bbt_ro2', 'root=/dev/mtdblock4'),
            ('root=/dev/mtdblock_bbt_ro2', 'root=/dev/initrd'),
            ('rootfstype=erofs ro', 'rootfstype=erofs rw'),
            ('rootfstype=erofs ro', 'rootfstype=ubifs ro'),
        ):
            with self.subTest(after=after):
                self.assertRejected(self.mutate(0, before, after))

    def test_later_overrides_cannot_hide_unreviewed_root_or_ramdisk(self):
        for extra in ('\nC2A_APPEND:append = " root=/dev/mtdblock4"\n',
                      '\nC2A_BOOTARGS:append = " root=/dev/ubiblock0_0"\n',
                      '\nUBOOT_DTB_LOADADDRESS:append = "0x44000000"\n',
                      '\nC2A_KERNEL_EXTRA_CONFIG[CONFIG_CMA_SIZE_MBYTES]:append = "32"\n',
                      '\nINITRAMFS_IMAGE:append = "c2a-initrd-image"\n',
                      '\nUBINIZE_ARGS:append = " -p 131072"\n'):
            with self.subTest(extra=extra):
                self.assertRejected(self.append(0, extra))

    def test_console_policy_must_stay_uart0_and_bt_uart2(self):
        for index, before, after in (
            (0, 'console=ttyS0,115200 ', ''),
            (0, 'console=ttyS0,115200 ', 'console=ttyS1,115200 '),
            (0, 'console=ttyS0,115200 ', 'console=ttyGS0,115200 '),
            (1, '&uart0 {\n    status = "okay";', '&uart0 {\n    status = "disabled";'),
            (1, 'pinctrl-0 = <&uart0_ph9_pins>;', 'pinctrl-0 = <&uart1_pa_pins>;'),
            (1, '&uart2 {\n    status = "okay";', '&uart2 {\n    status = "disabled";'),
            (1, 'compatible = "aic,aic-bt";', 'compatible = "example,not-bt";'),
        ):
            with self.subTest(index=index, before=before):
                self.assertRejected(self.mutate(index, before, after))
        # Any third UART override, or a duplicate, must also be rejected.
        for extra in ('\n&uart1 {\n    status = "okay";\n};\n',
                      '\n&uart0 {\n    status = "disabled";\n};\n'):
            with self.subTest(extra=extra.strip()):
                self.assertRejected(self.append(1, extra))

    def test_partition_table_changes_are_rejected(self):
        for index, before, after in (
            (1, 'label = "persist";', 'label = "data";'),
            (1, 'label = "rootfs";', 'label = "persist";'),
            (1, 'reg = <0x01900000 0x02000000>;', 'reg = <0x01900000 0x01000000>;'),
            (1, 'reg = <0x00900000 0x01000000>;', 'reg = <0x00800000 0x01000000>;'),
            (1, 'reg = <0x00100000 0x00800000>;', 'reg = <0x00100000 0x00400000>;'),
            (1, 'label = "rootfs";\n                reg = <0x00900000 0x01000000>;\n                read-only;',
                'label = "rootfs";\n                reg = <0x00900000 0x01000000>;'),
            (1, 'label = "persist";\n                reg = <0x01900000 0x02000000>;',
                'label = "persist";\n                reg = <0x01900000 0x02000000>;\n                read-only;'),
        ):
            with self.subTest(index=index, before=before):
                self.assertRejected(self.mutate(index, before, after))

    def test_duplicate_dram_and_literal_bootargs_cannot_hide(self):
        for index, extra in (
            (1, '\n/ { memory@40000000 { reg = <0x40000000 0x08000000>; }; };\n'),
            (2, '\n/ { chosen { bootargs = "root=/dev/mtdblock0"; }; };\n'),
            (2, '\n/ { fixed-partitions { }; };\n'),
            (1, '\n/ { chosen { bootargs = "root=/dev/mtdblock2"; }; };\n'),
        ):
            with self.subTest(index=index, extra=extra):
                self.assertRejected(self.append(index, extra))

    def test_format_include_must_be_active_and_unique(self):
        for before, after in (
            ('require conf/system/include/c2a/machine-boot/fit-erofs-light.conf',
             '# require conf/system/include/c2a/machine-boot/fit-erofs-light.conf'),
            ('require conf/system/include/c2a/persist/ubifs.conf',
             '# require conf/system/include/c2a/persist/ubifs.conf'),
            ('require conf/system/include/c2a/persist/ubifs.conf',
             'require conf/machine/include/v851s3/flash-nand.conf'),
        ):
            with self.subTest(before=before):
                self.assertRejected(self.mutate(0, before, after))

    def test_kernel_config_features_rejected_when_missing_or_wrong(self):
        for before, after in (
            ('CONFIG_MTD_SPI_NAND=y', '# CONFIG_MTD_SPI_NAND is not set'),
            ('CONFIG_MTD_UBI=y', '# CONFIG_MTD_UBI is not set'),
            ('CONFIG_UBIFS_FS=y', '# CONFIG_UBIFS_FS is not set'),
            ('CONFIG_EROFS_FS=y', '# CONFIG_EROFS_FS is not set'),
            ('CONFIG_MTD_BLOCK_BBT_RO=y', '# CONFIG_MTD_BLOCK_BBT_RO is not set'),
            ('CONFIG_MTD_OF_PARTS=y', '# CONFIG_MTD_OF_PARTS is not set'),
            ('# CONFIG_MTD_UBI_BLOCK is not set', 'CONFIG_MTD_UBI_BLOCK=y'),
        ):
            with self.subTest(before=before):
                self.assertRejected(self.mutate(5, before, after))

    def test_ubi_geometry_or_ramdisk_must_match_mtd(self):
        for before, after in (
            ('UBINIZE_ARGS = "-m 4096 -p 262144 -s 4096"',
             'UBINIZE_ARGS = "-m 4096 -p 131072 -s 4096"'),
            ('UBINIZE_ARGS = "-m 4096 -p 262144 -s 4096"',
             'UBINIZE_ARGS = "-m 2048 -p 262144 -s 2048"'),
            ('MKUBIFS_ARGS = "-m 4096 -e 253952 -c 128 -x zlib"',
             'MKUBIFS_ARGS = "-m 4096 -e 126976 -c 128 -x zlib"'),
            ('INITRAMFS_IMAGE = ""', 'INITRAMFS_IMAGE = "c2a-initrd-image"'),
        ):
            with self.subTest(before=before):
                index = 3 if 'INITRAMFS' in before else 0
                self.assertRejected(self.mutate(index, before, after))

    def test_spl_read_window_must_match_fit_partition(self):
        for before, after in (
            ('CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK=4',
             'CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK=8'),
            ('CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT=32',
             'CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT=12'),
            ('CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK=64',
             'CONFIG_SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK=128'),
        ):
            with self.subTest(before=before):
                self.assertRejected(self.mutate(6, before, after))

    def test_64m_memory_or_cma_change_fails(self):
        for index, before, after in (
            (0, 'UBOOT_DTB_LOADADDRESS = "0x43000000"',
             'UBOOT_DTB_LOADADDRESS = "0x44000000"'),
            (0, 'CONFIG_CMA_SIZE_MBYTES] = "16"', 'CONFIG_CMA_SIZE_MBYTES] = "32"'),
            (1, '0x04000000', '0x08000000'),
        ):
            with self.subTest(index=index):
                self.assertRejected(self.mutate(index, before, after))


if __name__ == '__main__':
    unittest.main()
