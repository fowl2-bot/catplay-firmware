"""Fail-closed source-only F35SQA001G root-media/layout proof fixtures."""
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
            'meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs.conf',
            'meta-carplay/conf/system/include/c2a/persist/ubifs.conf',
            'meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig',
            'meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig',
        )
        return [(ROOT / name).read_text() for name in names]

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

    def test_actual_sources_pass_f35sqa001g_layout(self):
        output = proof.inspect_sources(*self.sources())
        self.assertEqual(output['status'], 'PASS_SOURCE_F35SQA001G_LAYOUT_OFFLINE_ONLY')
        self.assertEqual(output['dram_bytes'], 64 * 1024 * 1024)
        self.assertEqual(output['root']['device'], '/dev/initrd')
        self.assertEqual([p['label'] for p in output['partitions']],
                         ['boot0', 'uboot', 'secure_storage', 'fit_a', 'fit_b', 'persist'])
        self.assertEqual(output['fit']['read_offset_bytes'], 0x100000)
        self.assertEqual(output['fit']['read_window_bytes'], 0x300000)
        self.assertEqual(output['ubi']['peb_size'], 0x20000)
        self.assertEqual(output['ubi']['leb_size'], 0x1f000)
        self.assertEqual(output['ubi']['pebs'], 728)
        self.assertFalse(output['flashable'])

    def test_machine_root_cannot_target_secure_storage(self):
        for before, after in (
            ('C2A_APPEND = "console=ttyS0,115200 root=/dev/initrd rootfstype=erofs ro"',
             'C2A_APPEND = "console=ttyS0,115200 root=/dev/mtdblock_bbt_ro2 rootfstype=erofs ro"'),
            ('C2A_APPEND = "console=ttyS0,115200 root=/dev/initrd rootfstype=erofs ro"',
             'C2A_APPEND = "console=ttyS0,115200 root=/dev/mtdblock2 rootfstype=erofs ro"'),
            ('rootfstype=erofs ro"', 'rootfstype=erofs rw"'),
        ):
            with self.subTest(after=after):
                self.assertRejected(self.mutate(0, before, after))

    def test_partition_table_and_secure_storage_protection(self):
        for index, before, after in (
            (1, 'reg = <0x00100000 0x00300000>;', 'reg = <0x00100000 0x00800000>;'),
            (1, 'label = "secure_storage";\n                reg = <0x00400000 0x00100000>;\n                read-only;',
                'label = "secure_storage";\n                reg = <0x00400000 0x00100000>;'),
            (2, 'reg = <0x00100000 0x00300000>;', 'reg = <0x00100000 0x00400000>;'),
            (1, 'label = "persist";', 'label = "data";'),
        ):
            with self.subTest(index=index, before=before):
                self.assertRejected(self.mutate(index, before, after))

    def test_ubi_geometry_must_match_f35sqa001g(self):
        for before, after in (
            ('UBINIZE_ARGS = "-m 2048 -p 131072 -s 2048"',
             'UBINIZE_ARGS = "-m 4096 -p 262144 -s 4096"'),
            ('MKUBIFS_ARGS = "-m 2048 -e 126976 -c 728 -x zlib"',
             'MKUBIFS_ARGS = "-m 4096 -e 253952 -c 128 -x zlib"'),
        ):
            with self.subTest(before=before):
                self.assertRejected(self.mutate(0, before, after))

    def test_spl_read_window_must_match_uboot_slot(self):
        for before, after in (
            ('CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK=8',
             'CONFIG_SPL_SUNXI_SPI_NAND_FIRST_BLOCK=4'),
            ('CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT=24',
             'CONFIG_SPL_SUNXI_SPI_NAND_BLOCK_COUNT=32'),
        ):
            with self.subTest(before=before):
                self.assertRejected(self.mutate(6, before, after))


if __name__ == '__main__':
    unittest.main()
