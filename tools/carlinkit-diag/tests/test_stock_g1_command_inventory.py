"""Synthetic image listing tests. Never reads private firmware or runs ADB."""
import importlib.util
from pathlib import Path
from unittest import mock
import json
import subprocess
import sys
import tempfile
import unittest

SRC=Path(__file__).resolve().parents[1]/'stock_g1_command_inventory.py'
spec=importlib.util.spec_from_file_location('stock_g1_command_inventory',SRC)
mod=importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def fixture_entries():
    lines=[]
    for app,path in mod.REQUIRED.items():
        parent=Path(path).parent.as_posix()
        target='busybox' if parent=='bin' else '../../bin/busybox'
        lines.append(f'lrwxrwxrwx root/root 14 2025-01-01 12:00 squashfs-root/{path} -> {target}')
    for path in mod.EXTRA:
        lines.append(f'-rwxr-xr-x root/root 1000 2025-01-01 12:00 squashfs-root/{path}')
    return lines


class StockInventoryTests(unittest.TestCase):
    def test_inventory_positive_and_absent_unavailable_commands(self):
        d=mod.inspect(mod.parse_listing(fixture_entries()))
        self.assertTrue(d['all_image_path_checks_pass'])
        self.assertFalse(d['runtime_path_verified'])
        self.assertFalse(d['compiled_applets_verified'])
        self.assertFalse(d['device_usb_change_authorised_by_this_report'])
        self.assertTrue(all(d['known_missing_command_links'].values()))

    def test_missing_critical_daemon_command_fails_closed(self):
        lines=[x for x in fixture_entries() if 'usr/bin/setsid' not in x]
        d=mod.inspect(mod.parse_listing(lines))
        self.assertFalse(d['external_commands']['setsid']['present_and_points_to_busybox'])
        self.assertFalse(d['all_image_path_checks_pass'])

    def test_wrong_symlink_target_does_not_pass(self):
        lines=[x.replace('-> ../../bin/busybox','-> ../../bin/untrusted') if 'usr/bin/killall' in x else x for x in fixture_entries()]
        self.assertFalse(mod.inspect(mod.parse_listing(lines))['all_image_path_checks_pass'])

    def test_rootfs_size_and_digest_match_required(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'secret-image.squashfs'
            p.write_bytes(b'invalid')
            with self.assertRaisesRegex(ValueError,'wrong stock image'):
                mod.exact_source(p)

    def test_private_unknown_listing_not_output(self):
        lines=fixture_entries()+['-rw root/root 11 now squashfs-root/etc/private/SECRET_DEVICE_KEY']
        self.assertNotIn('SECRET_DEVICE_KEY',json.dumps(mod.inspect(mod.parse_listing(lines))))

    def test_duplicated_entry_is_rejected(self):
        with self.assertRaises(ValueError):
            mod.parse_listing(fixture_entries()+[fixture_entries()[0]])

    def test_script_critical_commands_use_installed_absolute_paths(self):
        s=(SRC.parent/'ondevice-g1-volatile-once.sh').read_text()
        w=(SRC.parent/'windows-g1-volatile-once.ps1').read_text()
        self.assertIn('PATH=/bin:/usr/bin:/sbin:/usr/sbin',s)
        self.assertIn('[ -x /usr/bin/setsid ]',s)
        self.assertIn('[ -x /usr/bin/killall ]',s)
        self.assertIn('/bin/pidof adbd',s)
        self.assertIn('/usr/bin/killall adbd',s)
        self.assertIn('/usr/bin/setsid /bin/sh "$0" restore',s)
        self.assertIn('ADB_TRANSPORT_PORT=5555 /usr/bin/setsid /bin/adbd -D',s)
        self.assertIn("'shell','/usr/bin/setsid','/bin/sh',$remote,'start'",w)
        self.assertNotIn('command -v setsid',s)


if __name__=='__main__':
    unittest.main()
