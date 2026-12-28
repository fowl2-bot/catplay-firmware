"""Source-only guards for Yunlian's F35SQA001G FIT/EROFS boot policy."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
MACHINE = ROOT / 'meta-sunxi/conf/machine/v851se-yunlian.conf'
FIT_CONF = ROOT / 'meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs.conf'
DTS = ROOT / 'meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts'

EXPECTED_BOOTARGS = 'console=ttyS0,115200 root=/dev/initrd rootfstype=erofs ro'


def assign(content: str, key: str) -> str:
    entries = re.findall(r'^' + re.escape(key) + r'\s*=\s*"([^"\n]*)"\s*$', content, re.M)
    if len(entries) != 1:
        raise ValueError(f'expected exactly one direct {key} assignment')
    return entries[0]


def partition_labels(dts: str) -> list[str]:
    return re.findall(r'\blabel\s*=\s*"([^"]+)"\s*;', dts)


class YunlianRootPolicy(unittest.TestCase):
    def test_fit_erofs_matches_ab_slots(self):
        self.assertIn('root=/dev/initrd', assign(FIT_CONF.read_text(), 'C2A_APPEND'))

    def test_machine_root_never_points_at_secure_storage(self):
        source = MACHINE.read_text()
        dts = DTS.read_text()
        self.assertIn('require conf/system/include/c2a/machine-boot/fit-erofs.conf', source)
        bootargs = assign(source, 'C2A_APPEND')
        self.assertEqual(bootargs, EXPECTED_BOOTARGS)
        self.assertEqual(assign(source, 'C2A_BOOTARGS'), '${C2A_APPEND}')
        self.assertIn('console=ttyS0,115200', bootargs)
        self.assertNotIn('mtdblock', bootargs)
        uart0 = re.search(r'&uart0\s*\{([^}]*)\}', dts)
        self.assertIsNotNone(uart0)
        self.assertIn('status = "okay";', uart0.group(1))
        self.assertIn('pinctrl-0 = <&uart0_ph9_pins>;', uart0.group(1))
        labels = partition_labels(dts)
        self.assertEqual(labels, ['boot0', 'uboot', 'secure_storage', 'fit_a', 'fit_b', 'persist'])
        self.assertNotIn('require conf/machine/include/v851s3/flash-nand.conf', source)
        self.assertIn('bootargs = C2A_BOOTARGS;', dts)
        self.assertIn('CONFIG_MTD_UBI=y', (ROOT / 'meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig').read_text())

    def test_only_fit_erofs_boot_include(self):
        source = MACHINE.read_text()
        for line in source.splitlines():
            if line.lstrip().startswith('require conf/system/include/c2a/machine-boot/'):
                self.assertEqual(line.strip(), 'require conf/system/include/c2a/machine-boot/fit-erofs.conf')


if __name__ == '__main__':
    unittest.main()
