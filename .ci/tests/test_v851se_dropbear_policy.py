"""Behavioural offline tests for V851SE Dropbear ownership and rc-link removal.

Runs the real v851se-init script in a private temp root with stubbed
dropbear/start-stop-daemon/key helper, and executes the actual rootfs
postprocess shell function against a temp rootfs tree. No host service,
real dropbear, network or device is touched.
"""
from __future__ import annotations

from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
DROPBEAR_DIR = ROOT / "meta-carplay/recipes-core/dropbear"
INIT_SOURCE = DROPBEAR_DIR / "v851se-init"
BBAPPEND = ROOT / "meta-carplay/recipes-core/dropbear_%.bbappend"
RO_CLASS = ROOT / "meta-carplay/classes/c2a-x-ro.bbclass"


class DropbearInitBehaviourTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="v851se-dropbear-", dir="/tmp")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "start-stop-daemon.log"
        self.stub_start = self.bin / "start-stop-daemon"
        self.stub_start.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\n" "$*" >> "{self.log}"\n'
            "exit 0\n"
        )
        self.stub_start.chmod(0o755)
        self.key_log = self.root / "dropbearkey.log"
        self.stub_key = self.bin / "dropbearkey"
        self.stub_key.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\n" "$*" >> "{self.key_log}"\n'
            'mode=""\n'
            'type=""\n'
            'out=""\n'
            'while [ $# -gt 0 ]; do\n'
            '  case "$1" in\n'
            '    -t) mode="gen"; shift; type="$1"; shift;;\n'
            '    -y) mode="verify"; shift;;\n'
            '    -f) shift; out="$1"; shift;;\n'
            '    *) shift;;\n'
            '  esac\n'
            "done\n"
            '[ -n "$out" ] || exit 2\n'
            'if [ "$mode" = "verify" ]; then\n'
            '  grep -q "^per-boot-key$" "$out" 2>/dev/null\n'
            '  exit $?\n'
            "fi\n"
            'if [ "${FAIL_KEYGEN:-0}" = "1" ]; then\n'
            '  printf "partial" > "$out"\n'
            '  printf "partial-pub\\n" > "${out}.pub"\n'
            "  exit 1\n"
            "fi\n"
            'printf "per-boot-key\\n" > "$out"\n'
            'printf "%s public\\n" "$type" > "${out}.pub"\n'
            "exit 0\n"
        )
        self.stub_key.chmod(0o755)
        self.daemon = self.root / "usr/sbin/dropbear"
        self.daemon.parent.mkdir(parents=True)
        self.daemon.write_text("#!/bin/sh\nexit 0\n")
        self.daemon.chmod(0o755)
        self.check_key = self.root / "usr/sbin/c2a-device-identity"
        self.check_key.write_text(
            "#!/bin/sh\n"
            '[ "${KEY_OK:-0}" = "1" ] || exit 1\n'
            "exit 0\n"
        )
        self.check_key.chmod(0o755)
        self.default_file = self.root / "default-dropbear"
        self.pidfile = self.root / "run/dropbear.pid"
        self.pidfile.parent.mkdir()
        self.persist_key = self.root / "persist/c2a_identity_v1/ssh/dropbear_rsa_host_key"
        self.persist_key.parent.mkdir(parents=True)
        self.persist_key.write_text("persistent-key\n")
        self.fallback_key = self.root / "tmp/dropbear_diag_host_key"
        self.fallback_key.parent.mkdir()
        self.service_path = self.root / "no-var-service-dropbear"
        script = INIT_SOURCE.read_text()
        replacements = [
            (
                "PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin",
                f"PATH={self.bin}:/usr/bin:/bin",
            ),
            ("DAEMON=/usr/sbin/dropbear", f"DAEMON={self.daemon}"),
            ("PIDFILE=/var/run/dropbear.pid", f"PIDFILE={self.pidfile}"),
            ("/etc/default/dropbear", str(self.default_file)),
            ("/var/service/dropbear", str(self.service_path)),
            (
                "/persist/c2a_identity_v1/ssh/dropbear_rsa_host_key",
                str(self.persist_key),
            ),
            ("/usr/sbin/c2a-device-identity", str(self.check_key)),
            ("/tmp/dropbear_diag_host_key", str(self.fallback_key)),
        ]
        for old, new in replacements:
            self.assertIn(old, script, old)
            script = script.replace(old, new)
        self.script = self.root / "dropbear-init"
        self.script.write_text(script)

    def run_init(self, action: str, env: dict[str, str] | None = None):
        full_env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.root),
        }
        if env:
            full_env.update(env)
        if self.log.exists():
            self.log.unlink()
        proc = subprocess.run(
            ["sh", str(self.script), action],
            env=full_env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        calls = self.log.read_text().splitlines() if self.log.exists() else []
        return proc, calls

    def test_rc_style_start_without_owner_is_refused(self):
        for env in ({}, {"C2A_SSH_MODE": "wifi"}, {"C2A_SSH_OWNER": "someone", "C2A_SSH_MODE": "wifi"}):
            proc, calls = self.run_init("start", env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(calls, [], env)
            self.assertFalse(self.fallback_key.exists())
        self.assertIn("start refused", proc.stderr)

    def test_owner_wifi_uses_wlan0_root_blank_and_persistent_or_ephemeral_key(self):
        proc, calls = self.run_init(
            "start",
            {"C2A_SSH_OWNER": "carlinkit_otalib", "C2A_SSH_MODE": "wifi", "KEY_OK": "1"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(calls), 1)
        self.assertIn("-B -l wlan0", calls[0])
        self.assertIn(str(self.persist_key), calls[0])
        self.assertNotIn(" -w ", " " + calls[0] + " ")

        proc, calls = self.run_init(
            "start",
            {"C2A_SSH_OWNER": "carlinkit_otalib", "C2A_SSH_MODE": "wifi", "KEY_OK": "0"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(calls), 1)
        self.assertIn("-B -l wlan0", calls[0])
        self.assertIn(str(self.fallback_key), calls[0])
        self.assertTrue(self.fallback_key.exists())

    def test_owner_diagnostics_uses_only_supplied_interface_and_rejects_invalid(self):
        proc, calls = self.run_init(
            "start",
            {
                "C2A_SSH_OWNER": "carlinkit_otalib",
                "C2A_SSH_MODE": "diagnostics",
                "C2A_DIAGNOSTICS_IFACE": "usb1",
                "KEY_OK": "1",
            },
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(calls), 1)
        self.assertIn("-B -l usb1", calls[0])
        self.assertNotIn("usb0", calls[0])

        for bad in ("", "usb0;reboot", "usb 0", "1234567890123456"):
            proc, calls = self.run_init(
                "start",
                {
                    "C2A_SSH_OWNER": "carlinkit_otalib",
                    "C2A_SSH_MODE": "diagnostics",
                    "C2A_DIAGNOSTICS_IFACE": bad,
                    "KEY_OK": "1",
                },
            )
            self.assertNotEqual(proc.returncode, 0, bad)
            self.assertEqual(calls, [], bad)

    def test_corrupt_or_partial_ephemeral_key_is_regenerated_atomically(self):
        self.fallback_key.write_bytes(b"partial-killed-keygen")
        proc, calls = self.run_init(
            "start",
            {"C2A_SSH_OWNER": "carlinkit_otalib", "C2A_SSH_MODE": "wifi", "KEY_OK": "0"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.fallback_key.read_bytes(), b"per-boot-key\n")
        self.assertFalse(list(self.fallback_key.parent.glob("dropbear_diag_host_key.tmp.*")))
        key_calls = self.key_log.read_text().splitlines()
        self.assertTrue(
            any("-t ed25519 -f " in line for line in key_calls),
            key_calls,
        )
        self.assertFalse(any("-t rsa " in line for line in key_calls), key_calls)

    def test_stale_keygen_temps_and_orphaned_pub_are_removed(self):
        stale = [
            self.fallback_key.parent / "dropbear_diag_host_key.tmp.12345",
            self.fallback_key.parent / "dropbear_diag_host_key.tmp.12345.pub",
            self.fallback_key.parent / "dropbear_diag_host_key.tmp.999.tmp54321",
        ]
        for path in stale:
            path.write_text("stale")
        self.persist_key.unlink()
        proc, calls = self.run_init(
            "start",
            {"C2A_SSH_OWNER": "carlinkit_otalib", "C2A_SSH_MODE": "wifi", "KEY_OK": "0"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.fallback_key.read_bytes(), b"per-boot-key\n")
        for path in stale:
            self.assertFalse(path.exists(), path)
        self.assertEqual(
            list(self.fallback_key.parent.glob("dropbear_diag_host_key.tmp.*")),
            [],
        )

    def test_failed_atomic_keygen_leaves_no_partial_final_key(self):
        proc, calls = self.run_init(
            "start",
            {
                "C2A_SSH_OWNER": "carlinkit_otalib",
                "C2A_SSH_MODE": "wifi",
                "KEY_OK": "0",
                "FAIL_KEYGEN": "1",
            },
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(calls, [])
        self.assertFalse(self.fallback_key.exists())
        self.assertFalse(list(self.fallback_key.parent.glob("dropbear_diag_host_key.tmp.*")))
        key_calls = self.key_log.read_text().splitlines()
        self.assertTrue(
            any("-t ed25519 -f " in line for line in key_calls),
            key_calls,
        )
        self.assertFalse(any("-t rsa " in line for line in key_calls), key_calls)

    def test_restart_requires_owner_and_stop_is_allowed(self):
        proc, calls = self.run_init("restart", {})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(calls, [])
        proc, calls = self.run_init("stop", {})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("-K "))


class RootfsRcLinkCleanupTests(unittest.TestCase):
    def test_actual_rootfs_postprocess_shell_removes_dropbear_rc_links(self):
        cls = RO_CLASS.read_text()
        match = re.search(r"remove_v851se_dropbear_rc_links\s*\(\)\s*\{", cls)
        self.assertIsNotNone(match)
        start = match.start()
        brace = cls.index("{", start)
        body = cls[start : cls.index("\n}", brace) + 2]
        with tempfile.TemporaryDirectory(prefix="v851se-rootfs-", dir="/tmp") as tmp:
            rootfs = Path(tmp)
            etc = rootfs / "etc"
            (etc / "init.d").mkdir(parents=True)
            (etc / "init.d/dropbear").write_text("#!/bin/sh\n")
            for runlevel in ("S", "0", "1", "2", "3", "4", "5", "6"):
                d = etc / f"rc{runlevel}.d"
                d.mkdir()
                (d / "S10dropbear").symlink_to("../init.d/dropbear")
                (d / "K10dropbear").symlink_to("../init.d/dropbear")
                (d / "S20hostapd").symlink_to("../init.d/hostapd")
            script = f'IMAGE_ROOTFS="{rootfs}"\nsysconfdir="/etc"\n{body}\nremove_v851se_dropbear_rc_links\n'
            proc = subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            remaining = sorted(str(p.relative_to(rootfs)) for p in rootfs.rglob("*") if p.is_symlink())
            self.assertEqual(
                remaining,
                sorted(f"etc/rc{rl}.d/S20hostapd" for rl in ("S", "0", "1", "2", "3", "4", "5", "6")),
            )
        self.assertIn('INITSCRIPT_PACKAGES:v851se-yunlian = ""', BBAPPEND.read_text())
        self.assertIn("ROOTFS_POSTPROCESS_COMMAND:append:v851se-yunlian", cls)


if __name__ == "__main__":
    unittest.main()
