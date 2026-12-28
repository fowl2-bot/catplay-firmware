"""Source contract for the runtime components the V851SE boot path invokes.

Offline only: these are packaged-source assertions, not target execution.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


def read(name: str) -> str:
    return (ROOT / name).read_text()


def assignment(text: str, key: str) -> str:
    found = re.findall(rf'(?m)^{re.escape(key)}\s*=\s*"([^"]*)"', text)
    if len(found) != 1:
        raise AssertionError(f'expected exactly one {key} assignment, found {len(found)}')
    return found[0]


class RootfsComponentContract(unittest.TestCase):
    def test_system_packages_include_boot_path_services(self):
        packages = assignment(read('meta-carplay/conf/distro/include/c2a/common.conf'),
                              'C2A_SYSTEM_PACKAGES')
        for package in ('initscripts', 'busybox', 'bluez5', 'dbus', 'hostapd',
                        'wpa-supplicant', 'c2a-overlay-init'):
            self.assertIn(package, packages.split(), package)

    def test_wpa_supplicant_removed_by_shared_override_but_restored_for_board(self):
        shared = read('meta-sunxi/conf/machine/include/v851s3/shared.conf')
        machine = read('meta-sunxi/conf/machine/v851se-yunlian.conf')
        self.assertIn('C2A_SYSTEM_PACKAGES:remove = "wpa-supplicant"', shared)
        self.assertIn('RDEPENDS:packagegroup-core-c2a:append = " wpa-supplicant"', machine)

    def test_boot_flow_really_execs_wpa_supplicant_and_hostapd(self):
        hostapd = read('meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/hostapd/hostapd_boot.rs')
        self.assertIn('"/usr/sbin/wpa_supplicant"', hostapd)
        self.assertIn('"-ip2p0"', hostapd)
        self.assertIn('hostapd', hostapd)

    def test_persist_mount_path_is_real(self):
        persist = read('meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/boot_persist.rs')
        self.assertIn('"persist MTD partition not found"', persist)
        self.assertIn('"/persist"', persist)
        self.assertIn('/dev/ubi{number}_0', persist)
        self.assertIn('C2A_CORE_MOUNTPOINTS ?= "/persist"',
                      read('meta-carplay/classes/c2a-x-ro.bbclass'))

    def test_persist_volume_name_and_layout_match_machine(self):
        persist = read('meta-carplay/conf/system/include/c2a/persist/ubifs.conf')
        machine = read('meta-sunxi/conf/machine/v851se-yunlian.conf')
        dts = read('meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts')
        self.assertEqual(assignment(persist, 'UBI_VOLNAME'), 'persist')
        self.assertEqual(assignment(machine, 'UBINIZE_ARGS'), '-m 2048 -p 131072 -s 2048')
        self.assertIn('label = "persist";', dts)

    def test_catplay_services_and_init_are_packaged(self):
        bbappend = read('meta-sunxi/recipes-system/c2a-initrd-image.bbappend')
        self.assertIn('PACKAGE_INSTALL:append:v851se-yunlian = " catplay catplay-g-iphone "', bbappend)
        self.assertIn('carlinkit_otalib ultraboot',
                      read('meta-carlinkit/recipes-bsp/carlinkit-init/files/init.sh'))
        self.assertIn('INITSCRIPT_PARAMS = "defaults 01 S"',
                      read('meta-carlinkit/recipes-bsp/carlinkit-init/carlinkit-init_git.bb'))


if __name__ == '__main__':
    unittest.main()
