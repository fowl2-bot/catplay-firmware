"""Source-only guards for Yunlian's candidate external EROFS root.

These tests cannot replace BitBake-expanded metadata, the real generated FIT
or a booted device. They only keep the declared root device tied to the
partition map defined in the kernel device tree.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
MACHINE = ROOT / 'meta-sunxi/conf/machine/v851se-yunlian.conf'
LIGHT = ROOT / 'meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs-light.conf'
PARENT = ROOT / 'meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs.conf'
DTS = ROOT / 'meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts'

EXPECTED_BOOTARGS = 'console=ttyS0,115200 root=/dev/mtdblock_bbt_ro2 rootfstype=erofs ro'


def assign(content: str, key: str) -> str:
    entries = re.findall(r'^' + re.escape(key) + r'\s*=\s*"([^"\n]*)"\s*$', content, re.M)
    if len(entries) != 1:
        raise ValueError(f'expected exactly one direct {key} assignment')
    return entries[0]


def partition_labels(dts: str) -> list[str]:
    return re.findall(r'\blabel\s*=\s*"([^"]+)"\s*;', dts)


class YunlianRootPolicy(unittest.TestCase):
    def test_fit_light_disables_ramdisk_and_parent_is_contradictory(self):
        self.assertIn('require conf/system/include/c2a/machine-boot/fit-erofs.conf', LIGHT.read_text())
        self.assertEqual(assign(LIGHT.read_text(), 'INITRAMFS_IMAGE'), '')
        self.assertIn('root=/dev/initrd', assign(PARENT.read_text(), 'C2A_APPEND'))

    def test_machine_root_names_defined_partition(self):
        source = MACHINE.read_text()
        dts = DTS.read_text()
        self.assertIn('require conf/system/include/c2a/machine-boot/fit-erofs-light.conf', source)
        bootargs = assign(source, 'C2A_APPEND')
        self.assertEqual(bootargs, EXPECTED_BOOTARGS)
        self.assertEqual(assign(source, 'C2A_BOOTARGS'), '${C2A_APPEND}')
        self.assertIn('console=ttyS0,115200', bootargs)
        uart0 = re.search(r'&uart0\s*\{([^}]*)\}', dts)
        self.assertIsNotNone(uart0)
        self.assertIn('status = "okay";', uart0.group(1))
        self.assertIn('pinctrl-0 = <&uart0_ph9_pins>;', uart0.group(1))
        labels = partition_labels(dts)
        self.assertEqual(labels, ['boot0', 'uboot', 'rootfs', 'persist'])
        root_device = re.search(r'\broot=(\S+)', bootargs)
        self.assertIsNotNone(root_device)
        self.assertEqual(root_device.group(1), f'/dev/mtdblock_bbt_ro{labels.index("rootfs")}')
        self.assertNotIn('require conf/machine/include/v851s3/flash-nand.conf', source)
        self.assertNotRegex(source, r'^\s*C2A_ROOTFS_OFFSET\s*=', 'Cannot assign unverified NAND root offset')
        self.assertIn('bootargs = C2A_BOOTARGS;', dts)
        self.assertIn('label = "persist";', dts)
        self.assertIn('CONFIG_MTD_UBI=y', (ROOT / 'meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig').read_text())

    def test_no_implicit_fallback_to_full_fit_erofs(self):
        source = MACHINE.read_text()
        for line in source.splitlines():
            if line.lstrip().startswith('require conf/system/include/c2a/machine-boot/'):
                self.assertEqual(line.strip(), 'require conf/system/include/c2a/machine-boot/fit-erofs-light.conf')


if __name__ == '__main__':
    unittest.main()
