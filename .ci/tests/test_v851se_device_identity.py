"""Offline identity policy tests. Real ARM generators optional via QEMU wrappers."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / 'meta-carplay/recipes-core'
SOURCE = BASE / 'c2a-device-identity/c2a-device-identity'

class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ('persist', 'proc/self', 'sys/class/ubi/ubi2', 'etc', 'var/lib/dbus', 'bin'):
            (self.root/name).mkdir(parents=True, mode=0o755)
            (self.root/name).chmod(0o755)
        self.p = self.root/'persist'
        self.store = self.p/'c2a_identity_v1'
        self.key = self.store/'ssh/dropbear_rsa_host_key'
        self.mid = self.store/'machine-id'
        self.mountinfo = self.root/'proc/self/mountinfo'
        (self.root/'proc/cmdline').write_text('quiet')
        (self.root/'proc/mtd').write_text('mtd6: 01000000 00020000 "persist"\n')
        (self.root/'sys/class/ubi/ubi2/mtd_num').write_text('6\n')
        self.mount('ubifs', '/dev/ubi2_0')
        for name in ('etc/machine-id','var/lib/dbus/machine-id'):
            (self.root/name).symlink_to(self.mid)
        # Substitute only absolute roots, PATH and expected uid in a private
        # copy. Production script has no environment-controlled test bypass.
        uid = os.getuid()
        script = SOURCE.read_text()
        for old, new in [('PERSIST=/persist', f'PERSIST={self.p}'),
                         ('PROC=/proc', f'PROC={self.root}/proc'),
                         ('SYS=/sys', f'SYS={self.root}/sys'),
                         ('/var/lib/dbus', f'{self.root}/var/lib/dbus'),
                         ('/etc/machine-id', f'{self.root}/etc/machine-id'),
                         ('"0:$2"', f'"{uid}:$2"'),
                         ('"$(id -u)" = 0', f'"$(id -u)" = {uid}'),
                         ('PATH=/usr/sbin:', f'PATH={self.root}/bin:/usr/sbin:')]:
            script = script.replace(old,new)
        self.script = self.root/'identity'
        self.script.write_text(script)
        for cmd, stub in {'dropbearkey': '''if [ "$1" = -t ]; then
    printf 'key:' > "$4"; cat /proc/sys/kernel/random/uuid >> "$4"
else
    grep -q '^key:' "$3"
fi''', 'dbus-uuidgen': "tr -d '-' < /proc/sys/kernel/random/uuid"}.items():
            path = self.root/'bin'/cmd
            real = os.environ.get('C2A_TEST_'+cmd.upper().replace('-','_'))
            path.write_text('#!/bin/sh\n' + (f'exec "{real}" "$@"' if real else stub) + '\n')
            path.chmod(0o755)
        # Test does not issue a global sync on host storage.
        (self.root/'bin/sync').write_text('#!/bin/sh\nexit 0\n')
        (self.root/'bin/sync').chmod(0o755)

    def mount(self, fs, source, opts='rw'):
        self.mountinfo.write_text(f'42 12 0:9 / {self.p} {opts} - {fs} {source} {opts}\n')

    def run_identity(self, action, success=True):
        r = subprocess.run(['sh',str(self.script),action],capture_output=True,timeout=30)
        self.assertEqual(r.returncode==0,success,r.stderr.decode(errors='replace'))
        return r

    def enroll(self):
        self.run_identity('enroll')
        self.run_identity('check-ssh')
        self.run_identity('check-dbus')

    def test_enroll_reuse_and_no_reenrollment(self):
        self.run_identity('check-ssh',False)
        self.run_identity('check-dbus',False)
        self.assertFalse(self.store.exists())
        self.enroll()
        before = self.key.read_bytes(), self.mid.read_bytes()
        for _ in range(3):
            self.run_identity('check-ssh'); self.run_identity('check-dbus')
        self.run_identity('enroll',False)
        self.assertEqual(before,(self.key.read_bytes(),self.mid.read_bytes()))

    def test_corrupt_and_missing_fail_closed_independently(self):
        self.enroll()
        self.key.write_bytes(b'broken')
        self.run_identity('check-ssh',False); self.run_identity('check-dbus')
        self.run_identity('enroll',False)
        self.assertEqual(self.key.read_bytes(),b'broken')
        self.key.unlink()
        self.run_identity('check-ssh',False)
        self.assertFalse(self.key.exists())
        for bad in (b'', b'0'*32, b'6199d9c6103b6e0629d80d4500000000', b'a'*32+b'\x00', b'G'*32):
            self.mid.write_bytes(bad)
            self.run_identity('check-dbus',False)
            self.assertEqual(self.mid.read_bytes(),bad)

    def test_mount_and_recovery_fail_closed(self):
        self.enroll()
        before=self.key.read_bytes()
        for fs,dev,opts in [('tmpfs','tmpfs','rw'),('ubifs','/dev/ubi3_0','rw'),('ubifs','/dev/ubi2_0','ro'),('jffs2','/dev/mtdblock7','rw')]:
            self.mount(fs,dev,opts)
            self.run_identity('check-ssh',False); self.run_identity('check-dbus',False)
        self.mount('jffs2','/dev/mtdblock6')
        self.run_identity('check-ssh')
        self.mount('ubifs','/dev/ubi2_0')
        for boot in ('quiet c2a_boot=recovery','c2a_no_ovl','quiet\tc2a_boot=recovery'):
            (self.root/'proc/cmdline').write_text(boot)
            self.run_identity('check-ssh',False); self.run_identity('check-dbus',False)
        (self.root/'proc/cmdline').write_text('quiet')
        self.mountinfo.write_text(self.mountinfo.read_text()*2)
        self.run_identity('check-ssh',False)
        self.assertEqual(self.key.read_bytes(),before)

    def test_persist_backing_must_be_one_real_writable_volume(self):
        self.enroll()
        before = self.key.read_bytes()
        # A symlink to the real directory is not a persistent mount.
        real = self.root/'persist-real'
        self.p.rename(real)
        self.p.symlink_to(real)
        self.run_identity('check-ssh', False)
        self.run_identity('check-dbus', False)
        self.p.unlink(); real.rename(self.p)
        self.run_identity('check-ssh')
        # A backup partition is not the persist partition.
        (self.root/'proc/mtd').write_text('mtd6: 01000000 00020000 "persist-backup"\n')
        self.run_identity('check-ssh', False)
        self.run_identity('check-dbus', False)
        (self.root/'proc/mtd').write_text('mtd6: 01000000 00020000 "persist"\n')
        # The right MTD with the wrong UBI volume is not the persist backing.
        self.mount('ubifs', '/dev/ubi2_1')
        self.run_identity('check-ssh', False)
        self.run_identity('check-dbus', False)
        self.mount('ubifs', '/dev/ubi2_0')
        self.run_identity('check-ssh')
        self.run_identity('check-dbus')
        self.assertEqual(self.key.read_bytes(), before)

    def test_unsafe_store_or_partial_enrollment(self):
        self.store.mkdir(mode=0o755)
        self.run_identity('enroll',False)
        self.run_identity('check-ssh',False)
        self.store.rmdir()
        self.enroll()
        self.key.chmod(0o644)
        self.run_identity('check-ssh',False)
        self.key.chmod(0o600)
        self.key.unlink(); self.key.symlink_to(self.mid)
        self.run_identity('check-ssh',False)
        (self.root/'etc/machine-id').unlink()
        self.run_identity('check-dbus',False)

    def test_independent_devices(self):
        self.enroll()
        with tempfile.TemporaryDirectory() as _:
            other = IdentityTests('test_independent_devices')
            other.setUp()
            try:
                other.enroll()
                self.assertNotEqual(self.key.read_bytes(),other.key.read_bytes())
                self.assertNotEqual(self.mid.read_bytes(),other.mid.read_bytes())
            finally:
                other.doCleanups()

    def test_recipe_and_all_init_start_paths(self):
        drop=(BASE/'dropbear/v851se-init').read_text()
        drop_active='\n'.join(
            line for line in drop.splitlines() if not line.lstrip().startswith('#')
        )
        dbus=(BASE/'dbus/v851se-init').read_text()
        self.assertNotIn('gen_keys',drop)
        # Open-access decision (#991): no key enrollment required on either
        # interface; persistent host key is used when enrolled, otherwise a
        # per-boot tmpfs key. Wi-Fi starts only when Rust invokes it from the
        # persisted WebUI setting; diagnostics binds its supplied USB iface.
        self.assertNotIn('check_key || exit 1',drop)
        self.assertIn('DROPBEAR_RSAKEY=/persist/c2a_identity_v1/ssh/',drop)
        self.assertIn('if [ -n "$SSH_IFACE" ] && ! check_key; then',drop)
        self.assertIn('DROPBEAR_RSAKEY=/tmp/dropbear_diag_host_key',drop)
        self.assertIn('-B -l "$SSH_IFACE"',drop)
        self.assertIn('SSH_IFACE="wlan0"',drop)
        self.assertIn('C2A_SSH_OWNER',drop)
        self.assertIn('C2A_SSH_MODE',drop)
        self.assertIn('C2A_DIAGNOSTICS_IFACE',drop)
        self.assertIn('start refused',drop)
        self.assertIn('restart refused',drop)
        self.assertNotIn('DROPBEAR_EXTRA_ARGS',drop)
        self.assertNotIn('C2A_DIAGNOSTICS_IFACE:-usb0',drop)
        self.assertIn('INITSCRIPT_PACKAGES:v851se-yunlian = ""',(BASE/'dropbear_%.bbappend').read_text())
        self.assertNotIn('" -w',drop_active)
        self.assertNotIn('-w ',drop_active)
        self.assertNotIn('dbus-uuidgen --ensure',dbus)
        self.assertEqual(dbus.count('start_it_up || exit $?'),2)
        self.assertIn('check-dbus || return 1',dbus)
        self.assertIn('check-dbus || exit 1',dbus)
        for p in (BASE/'dropbear_%.bbappend',BASE/'dbus_%.bbappend'):
            self.assertIn('c2a-device-identity',p.read_text())
            self.assertIn('v851se-yunlian',p.read_text())

if __name__ == '__main__':
    unittest.main()
