"""Source-only guards for Yunlian's explicitly unresolved external EROFS root.

These tests cannot replace BitBake-expanded metadata or the real generated FIT.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
MACHINE = ROOT / 'meta-sunxi/conf/machine/v851se-yunlian.conf'
LIGHT = ROOT / 'meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs-light.conf'
PARENT = ROOT / 'meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs.conf'
DTS = ROOT / 'meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts'


def assign(content: str, key: str) -> str:
    entries = re.findall(r'^' + re.escape(key) + r'\s*=\s*"([^"\n]*)"\s*$', content, re.M)
    if len(entries) != 1:
        raise ValueError(f'expected exactly one direct {key} assignment')
    return entries[0]


class YunlianRootPolicy(unittest.TestCase):
    def test_fit_light_disables_ramdisk_and_parent_is_contradictory(self):
        self.assertIn('require conf/system/include/c2a/machine-boot/fit-erofs.conf', LIGHT.read_text())
        self.assertEqual(assign(LIGHT.read_text(), 'INITRAMFS_IMAGE'), '')
        self.assertIn('root=/dev/initrd', assign(PARENT.read_text(), 'C2A_APPEND'))

    def test_machine_explicitly_overrides_initrd_without_guessing_root(self):
        source = MACHINE.read_text()
        self.assertIn('require conf/system/include/c2a/machine-boot/fit-erofs-light.conf', source)
        self.assertEqual(assign(source, 'C2A_APPEND'), 'quiet')
        self.assertEqual(assign(source, 'C2A_BOOTARGS'), '${C2A_APPEND}')
        self.assertFalse(any(token.startswith('root=') for token in assign(source, 'C2A_APPEND').split()))
        self.assertNotIn('require conf/machine/include/v851s3/flash-nand.conf', source)
        self.assertNotRegex(source, r'^\s*C2A_ROOTFS_OFFSET\s*=', 'Cannot assign unverified NAND root offset')
        self.assertIn('bootargs = C2A_BOOTARGS;', DTS.read_text())

    def test_no_implicit_fallback_to_full_fit_erofs(self):
        source = MACHINE.read_text()
        for line in source.splitlines():
            if line.lstrip().startswith('require conf/system/include/c2a/machine-boot/'):
                self.assertEqual(line.strip(), 'require conf/system/include/c2a/machine-boot/fit-erofs-light.conf')


if __name__ == '__main__':
    unittest.main()
