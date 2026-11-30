"""Offline BlueZ overlay script hardening tests.

Covers independent review gaps for issue #440:
- daemon/bus readiness validation
- bounded shutdown and exit verification before socket cleanup
- rollback on startup failure
- UID/GID collision detection
- SHA256SUMS verification recorded in receipt
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
OVERLAY = ROOT / "meta-carplay/recipes-connectivity/bluez5"
LOGGED = OVERLAY / "bluetoothd-logged"
VERIFY = OVERLAY / "bluez-overlay-verify.sh"
SHA256SUMS = OVERLAY / "SHA256SUMS"
BBAPPEND = ROOT / "meta-carplay/recipes-connectivity/bluez5_%.bbappend"


def read(p: Path) -> str:
    return p.read_text()


def make_exec(path: Path, content: str) -> None:
    path.write_text(content)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class BlueZOverlayArtifactTests(unittest.TestCase):
    def test_required_scripts_exist(self):
        self.assertTrue(LOGGED.exists(), LOGGED)
        self.assertTrue(VERIFY.exists(), VERIFY)
        self.assertTrue(SHA256SUMS.exists(), SHA256SUMS)

    def test_scripts_are_executable(self):
        for p in (LOGGED, VERIFY):
            self.assertTrue(os.access(p, os.X_OK), p)

    def test_bbappend_installs_overlay_scripts_and_sha256sums(self):
        bb = read(BBAPPEND)
        self.assertIn('file://bluetoothd-logged', bb)
        self.assertIn('file://bluez-overlay-verify.sh', bb)
        self.assertIn('file://SHA256SUMS', bb)
        self.assertIn('bluez-overlay-verify.sh ${D}${libexecdir}/bluetooth/bluez-overlay-verify.sh', bb)
        self.assertIn('SHA256SUMS ${D}${libexecdir}/bluetooth/SHA256SUMS', bb)

    def test_sha256sums_covers_overlay_scripts(self):
        content = read(SHA256SUMS)
        self.assertIn('bluetoothd-logged', content)
        self.assertIn('bluez-overlay-verify.sh', content)
        # verify checksums are valid and match files
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            expected, name = line.split(None, 1)
            name = name.lstrip('*')
            target = OVERLAY / name
            self.assertTrue(target.exists(), name)
            import hashlib
            actual = hashlib.sha256(target.read_bytes()).hexdigest()
            self.assertEqual(expected, actual, name)


class BluetoothdLoggedScriptTests(unittest.TestCase):
    def test_startup_readiness_and_bus_validation_present(self):
        s = read(LOGGED)
        self.assertIn('check_dbus_ready', s)
        self.assertIn('check_daemon_ready', s)
        self.assertIn('wait_for_readiness', s)
        self.assertIn('BLUEZ_READY_TIMEOUT', s)
        self.assertIn('BLUEZ_BUS_TIMEOUT', s)
        self.assertIn('/var/run/dbus/system_bus_socket', s)
        self.assertIn('org.bluez', s)

    def test_bounded_shutdown_exit_verification_and_socket_cleanup(self):
        s = read(LOGGED)
        self.assertIn('bounded_stop', s)
        self.assertIn('BLUEZ_STOP_TIMEOUT', s)
        self.assertIn('SIGKILL', s)
        self.assertIn('cleanup_sockets', s)
        self.assertIn('socket-cleanup', s)
        self.assertRegex(s, r'kill -0.*pid')

    def test_rollback_on_startup_failure(self):
        s = read(LOGGED)
        self.assertIn('rollback_startup', s)
        self.assertIn('readiness-failed', s)
        self.assertIn('rollback_startup "readiness-failed"', s)

    def test_receipt_awareness(self):
        s = read(LOGGED)
        self.assertIn('verify-receipt', s)
        self.assertIn('RECEIPT_FILE', s)


class VerifyScriptTests(unittest.TestCase):
    def run_verify(self, tmp: Path, *, passwd: str, group: str, sha256sums: str | None,
                   files: dict[str, bytes] | None = None, extra_env: dict[str, str] | None = None):
        overlay = tmp / "overlay"
        overlay.mkdir(parents=True, exist_ok=True)
        # copy verify script
        verify = overlay / "bluez-overlay-verify.sh"
        verify.write_text(read(VERIFY))
        verify.chmod(0o755)
        if sha256sums is not None:
            (overlay / "SHA256SUMS").write_text(sha256sums)
        for name, data in (files or {}).items():
            p = overlay / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        passwd_file = tmp / "passwd"
        group_file = tmp / "group"
        passwd_file.write_text(passwd)
        group_file.write_text(group)
        receipt = tmp / "receipt.json"
        env = os.environ.copy()
        env.update({
            "BLUEZ_OVERLAY_DIR": str(overlay),
            "BLUEZ_PASSWD_FILE": str(passwd_file),
            "BLUEZ_GROUP_FILE": str(group_file),
            "BLUEZ_OVERLAY_RECEIPT_DIR": str(tmp),
            "BLUEZ_OVERLAY_RECEIPT_FILE": str(receipt),
            "BLUEZ_EXPECTED_USER": "bluetooth",
            "BLUEZ_EXPECTED_GROUP": "bluetooth",
        })
        if extra_env:
            env.update(extra_env)
        proc = subprocess.run(["/bin/sh", str(verify)], cwd=str(tmp), env=env,
                              capture_output=True, text=True)
        receipt_obj = json.loads(receipt.read_text()) if receipt.exists() else None
        return proc, receipt_obj

    def test_uid_collision_detected_and_recorded(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "artifact").write_bytes(b"ok")
            import hashlib
            h = hashlib.sha256(b"ok").hexdigest()
            proc, receipt = self.run_verify(
                tmp,
                passwd="root:x:0:0::/root:/bin/sh\nother:x:1000:1000::/:/bin/sh\n",
                group="root:x:0:\nbluetooth:x:1000:\n",
                sha256sums=f"{h}  artifact\n",
                files={"artifact": b"ok"},
                extra_env={"BLUEZ_EXPECTED_UID": "1000", "BLUEZ_EXPECTED_GID": ""},
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIsNotNone(receipt)
            self.assertEqual(receipt["status"], "fail")
            self.assertEqual(receipt["uid_collision"], 1)
            self.assertTrue(any(c["kind"] == "uid" for c in receipt["collisions"]))

    def test_gid_collision_detected_and_recorded(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "artifact").write_bytes(b"ok")
            import hashlib
            h = hashlib.sha256(b"ok").hexdigest()
            proc, receipt = self.run_verify(
                tmp,
                passwd="bluetooth:x:100:100::/:/bin/false\n",
                group="other:x:100:\n",
                sha256sums=f"{h}  artifact\n",
                files={"artifact": b"ok"},
                extra_env={"BLUEZ_EXPECTED_UID": "", "BLUEZ_EXPECTED_GID": "100"},
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(receipt["gid_collision"], 1)
            self.assertTrue(any("GID 100 already owned by other" in c["message"] for c in receipt["collisions"]))

    def test_sha256_mismatch_recorded_in_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            proc, receipt = self.run_verify(
                tmp,
                passwd="bluetooth:x:100:100::/:/bin/false\n",
                group="bluetooth:x:100:\n",
                sha256sums="0" * 64 + "  artifact\n",
                files={"artifact": b"tampered"},
                extra_env={"BLUEZ_EXPECTED_UID": "100", "BLUEZ_EXPECTED_GID": "100"},
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(receipt["status"], "fail")
            self.assertEqual(receipt["checksum_failure"], 1)
            self.assertEqual(receipt["artifacts"][0]["status"], "mismatch")
            self.assertEqual(receipt["artifacts"][0]["expected"], "0" * 64)
            self.assertNotEqual(receipt["artifacts"][0]["actual"], "0" * 64)

    def test_missing_artifact_recorded_in_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            proc, receipt = self.run_verify(
                tmp,
                passwd="bluetooth:x:100:100::/:/bin/false\n",
                group="bluetooth:x:100:\n",
                sha256sums="1" * 64 + "  missing-file\n",
                files={},
                extra_env={"BLUEZ_EXPECTED_UID": "100", "BLUEZ_EXPECTED_GID": "100"},
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(receipt["checksum_failure"], 1)
            self.assertEqual(receipt["artifacts"][0]["status"], "missing")

    def test_pass_writes_receipt(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            import hashlib
            data = b"good"
            h = hashlib.sha256(data).hexdigest()
            proc, receipt = self.run_verify(
                tmp,
                passwd="bluetooth:x:100:100::/:/bin/false\n",
                group="bluetooth:x:100:\n",
                sha256sums=f"{h}  artifact\n",
                files={"artifact": data},
                extra_env={"BLUEZ_EXPECTED_UID": "100", "BLUEZ_EXPECTED_GID": "100"},
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertEqual(receipt["status"], "pass")
            self.assertEqual(receipt["uid_collision"], 0)
            self.assertEqual(receipt["gid_collision"], 0)
            self.assertEqual(receipt["checksum_failure"], 0)
            self.assertEqual(receipt["artifacts"][0]["status"], "ok")
            self.assertEqual(receipt["schema"], "bluez-overlay-verify-receipt/v1")


class BluetoothdLoggedBehaviorTests(unittest.TestCase):
    def test_bounded_shutdown_cleans_sockets_after_exit(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bindir = tmp / "bin"
            bindir.mkdir()
            run_dir = tmp / "run-bluetooth"
            run_dir.mkdir()
            log_file = tmp / "bluetooth.log"
            pid_file = run_dir / "bluetoothd-logged.pid"
            receipt_dir = tmp / "receipt"
            receipt_dir.mkdir()

            # Fake bluetoothd: creates a unix socket and sleeps until signaled
            fake_daemon = tmp / "bluetoothd"
            sock = run_dir / "hci0"
            make_exec(fake_daemon, textwrap.dedent(f"""\
                #!/bin/sh
                echo $$ > {tmp}/daemon.pid
                python3 -c "import socket,sys,os; p=sys.argv[1]; os.path.exists(p) and os.unlink(p); s=socket.socket(socket.AF_UNIX); s.bind(p); print('bound')" "{sock}"
                trap 'exit 0' TERM INT
                while :; do sleep 1; done
            """))

            # Fake dbus-send reporting org.bluez ready
            make_exec(bindir / "dbus-send", "#!/bin/sh\nif echo \"$*\" | grep -q NameHasOwner; then echo '   boolean true'; exit 0; fi\necho 'ok'; exit 0\n")

            # Install wrapper in temp as if in libexec/bluetooth
            wrapper = tmp / "bluetoothd-logged"
            wrapper.write_text(read(LOGGED))
            wrapper.chmod(0o755)

            env = os.environ.copy()
            env["PATH"] = str(bindir) + ":" + env.get("PATH", "")
            env["BLUEZ_READY_TIMEOUT"] = "5"
            env["BLUEZ_BUS_TIMEOUT"] = "5"
            env["BLUEZ_STOP_TIMEOUT"] = "2"
            env["BLUEZ_SOCKET_CLEANUP_PATHS"] = str(run_dir / "*")

            # Override paths by copying script to a modified version? Easier to sed in temp.
            s = wrapper.read_text()
            s = s.replace('LOGFILE=/var/log/bluetooth.log', f'LOGFILE={log_file}')
            s = s.replace('RUNDIR=/var/run/bluetooth', f'RUNDIR={run_dir}')
            s = s.replace('RECEIPT_DIR=/var/lib/bluez-overlay', f'RECEIPT_DIR={receipt_dir}')
            s = s.replace('/var/run/dbus/system_bus_socket', str(tmp / "dbus.sock"))
            wrapper.write_text(s)
            wrapper.chmod(0o755)

            # create fake dbus socket
            import socket as sockmod
            dbus_sock = tmp / "dbus.sock"
            # just create a regular file won't pass -S; create a socket
            srv = sockmod.socket(sockmod.AF_UNIX, sockmod.SOCK_STREAM)
            srv.bind(str(dbus_sock))
            try:
                proc = subprocess.Popen(["/bin/sh", str(wrapper)], env=env,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                # wait for daemon pid file
                for _ in range(50):
                    if (tmp / "daemon.pid").exists() and (run_dir / "hci0").exists():
                        break
                    import time
                    time.sleep(0.1)
                self.assertTrue((tmp / "daemon.pid").exists(), "daemon did not start")
                # send TERM to wrapper
                proc.terminate()
                try:
                    out, err = proc.communicate(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    out, err = proc.communicate(timeout=5)
                    self.fail(f"wrapper did not exit on TERM: {err}")
                # socket should be cleaned up
                self.assertFalse((run_dir / "hci0").exists(), f"socket not cleaned up; err={err}")
                self.assertFalse(pid_file.exists(), f"pidfile not cleaned up; err={err}")
            finally:
                srv.close()
                try:
                    os.unlink(dbus_sock)
                except FileNotFoundError:
                    pass

    def test_readiness_failure_triggers_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bindir = tmp / "bin"
            bindir.mkdir()
            run_dir = tmp / "run-bluetooth"
            run_dir.mkdir()
            log_file = tmp / "bluetooth.log"
            receipt_dir = tmp / "receipt"
            receipt_dir.mkdir()

            # Fake bluetoothd: stays alive but never registers on dbus
            fake_daemon = tmp / "bluetoothd"
            make_exec(fake_daemon, textwrap.dedent(f"""\
                #!/bin/sh
                echo $$ > {tmp}/daemon.pid
                trap 'exit 0' TERM INT
                while :; do sleep 1; done
            """))

            # dbus-send says bus ok but NameHasOwner false
            make_exec(bindir / "dbus-send", "#!/bin/sh\nif echo \"$*\" | grep -q NameHasOwner; then echo '   boolean false'; exit 0; fi\necho 'ok'; exit 0\n")
            # gdbus not present; dbus-send present

            wrapper = tmp / "bluetoothd-logged"
            s = read(LOGGED)
            s = s.replace('LOGFILE=/var/log/bluetooth.log', f'LOGFILE={log_file}')
            s = s.replace('RUNDIR=/var/run/bluetooth', f'RUNDIR={run_dir}')
            s = s.replace('RECEIPT_DIR=/var/lib/bluez-overlay', f'RECEIPT_DIR={receipt_dir}')
            s = s.replace('/var/run/dbus/system_bus_socket', str(tmp / "dbus.sock"))
            wrapper.write_text(s)
            wrapper.chmod(0o755)

            env = os.environ.copy()
            env["PATH"] = str(bindir) + ":" + env.get("PATH", "")
            env["BLUEZ_READY_TIMEOUT"] = "2"
            env["BLUEZ_BUS_TIMEOUT"] = "2"
            env["BLUEZ_STOP_TIMEOUT"] = "2"

            import socket as sockmod
            dbus_sock = tmp / "dbus.sock"
            srv = sockmod.socket(sockmod.AF_UNIX, sockmod.SOCK_STREAM)
            srv.bind(str(dbus_sock))
            try:
                proc = subprocess.run(["/bin/sh", str(wrapper)], env=env,
                                      capture_output=True, text=True, timeout=30)
                self.assertNotEqual(proc.returncode, 0)
                combined = proc.stderr + proc.stdout
                self.assertIn('startup-rollback', combined)
                # daemon should have been killed
                daemon_pid_file = tmp / "daemon.pid"
                if daemon_pid_file.exists():
                    dpid = daemon_pid_file.read_text().strip()
                    if dpid:
                        # process should be gone
                        try:
                            os.kill(int(dpid), 0)
                            alive = True
                        except ProcessLookupError:
                            alive = False
                        except PermissionError:
                            alive = True
                        self.assertFalse(alive, "daemon still running after rollback")
            finally:
                srv.close()
                try:
                    os.unlink(dbus_sock)
                except FileNotFoundError:
                    pass


    def _stub_bounded_stop_failure(self, script: str) -> str:
        """Replace bounded_stop with a deterministic failure for state-preservation tests."""
        import re
        pattern = r"bounded_stop\(\) \{.*?^}\n"
        stub = textwrap.dedent("""\
            bounded_stop() {
                pid="$1"
                timeout="$2"
                log "bounded-shutdown stub-fail pid=$pid timeout=${timeout}s"
                return 1
            }
        """)
        replaced, n = re.subn(pattern, stub, script, count=1, flags=re.M | re.S)
        self.assertEqual(n, 1, "bounded_stop() not found for stub replacement")
        return replaced

    def test_signal_shutdown_preserves_state_when_exit_unverified(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bindir = tmp / "bin"
            bindir.mkdir()
            run_dir = tmp / "run-bluetooth"
            run_dir.mkdir()
            log_file = tmp / "bluetooth.log"
            pid_file = run_dir / "bluetoothd-logged.pid"
            receipt_dir = tmp / "receipt"
            receipt_dir.mkdir()

            fake_daemon = tmp / "bluetoothd"
            sock = run_dir / "hci0"
            make_exec(fake_daemon, textwrap.dedent(f"""\
                #!/bin/sh
                echo $$ > {tmp}/daemon.pid
                python3 -c "import socket,sys,os; p=sys.argv[1]; os.path.exists(p) and os.unlink(p); s=socket.socket(socket.AF_UNIX); s.bind(p)" "{sock}"
                trap '' TERM INT
                while :; do sleep 1; done
            """))
            make_exec(bindir / "dbus-send", "#!/bin/sh\nif echo \"$*\" | grep -q NameHasOwner; then echo '   boolean true'; exit 0; fi\necho 'ok'; exit 0\n")

            wrapper = tmp / "bluetoothd-logged"
            s = self._stub_bounded_stop_failure(read(LOGGED))
            s = s.replace('LOGFILE=/var/log/bluetooth.log', f'LOGFILE={log_file}')
            s = s.replace('RUNDIR=/var/run/bluetooth', f'RUNDIR={run_dir}')
            s = s.replace('RECEIPT_DIR=/var/lib/bluez-overlay', f'RECEIPT_DIR={receipt_dir}')
            s = s.replace('/var/run/dbus/system_bus_socket', str(tmp / "dbus.sock"))
            wrapper.write_text(s)
            wrapper.chmod(0o755)

            env = os.environ.copy()
            env["PATH"] = str(bindir) + ":" + env.get("PATH", "")
            env["BLUEZ_READY_TIMEOUT"] = "5"
            env["BLUEZ_BUS_TIMEOUT"] = "5"
            env["BLUEZ_STOP_TIMEOUT"] = "1"
            env["BLUEZ_SOCKET_CLEANUP_PATHS"] = str(run_dir / "*")

            import socket as sockmod
            import time
            dbus_sock = tmp / "dbus.sock"
            srv = sockmod.socket(sockmod.AF_UNIX, sockmod.SOCK_STREAM)
            srv.bind(str(dbus_sock))
            daemon_pid = None
            try:
                proc = subprocess.Popen(["/bin/sh", str(wrapper)], env=env,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for _ in range(50):
                    if (tmp / "daemon.pid").exists() and (run_dir / "hci0").exists():
                        break
                    time.sleep(0.1)
                self.assertTrue((tmp / "daemon.pid").exists(), "daemon did not start")
                daemon_pid = int((tmp / "daemon.pid").read_text().strip())
                proc.terminate()
                try:
                    out, err = proc.communicate(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    out, err = proc.communicate(timeout=5)
                    self.fail(f"wrapper did not exit on TERM: {err}")
                self.assertNotEqual(proc.returncode, 0, f"expected failure, got rc={proc.returncode} err={err}")
                self.assertTrue((run_dir / "hci0").exists(), f"socket removed despite unverified exit; err={err}")
                self.assertTrue(pid_file.exists(), f"pidfile removed despite unverified exit; err={err}")
                combined = (out or "") + (err or "") + log_file.read_text()
                self.assertIn("preserving-state", combined)
                self.assertIn("shutdown exit verification failed", combined)
            finally:
                srv.close()
                try:
                    os.unlink(dbus_sock)
                except FileNotFoundError:
                    pass
                if daemon_pid is not None:
                    try:
                        os.kill(daemon_pid, 9)
                    except ProcessLookupError:
                        pass

    def test_startup_rollback_preserves_state_when_exit_unverified(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bindir = tmp / "bin"
            bindir.mkdir()
            run_dir = tmp / "run-bluetooth"
            run_dir.mkdir()
            log_file = tmp / "bluetooth.log"
            pid_file = run_dir / "bluetoothd-logged.pid"
            receipt_dir = tmp / "receipt"
            receipt_dir.mkdir()

            fake_daemon = tmp / "bluetoothd"
            sock = run_dir / "hci0"
            make_exec(fake_daemon, textwrap.dedent(f"""\
                #!/bin/sh
                echo $$ > {tmp}/daemon.pid
                python3 -c "import socket,sys,os; p=sys.argv[1]; os.path.exists(p) and os.unlink(p); s=socket.socket(socket.AF_UNIX); s.bind(p)" "{sock}"
                trap '' TERM INT
                while :; do sleep 1; done
            """))
            # bus ok but org.bluez never becomes ready
            make_exec(bindir / "dbus-send", "#!/bin/sh\nif echo \"$*\" | grep -q NameHasOwner; then echo '   boolean false'; exit 0; fi\necho 'ok'; exit 0\n")

            wrapper = tmp / "bluetoothd-logged"
            s = self._stub_bounded_stop_failure(read(LOGGED))
            s = s.replace('LOGFILE=/var/log/bluetooth.log', f'LOGFILE={log_file}')
            s = s.replace('RUNDIR=/var/run/bluetooth', f'RUNDIR={run_dir}')
            s = s.replace('RECEIPT_DIR=/var/lib/bluez-overlay', f'RECEIPT_DIR={receipt_dir}')
            s = s.replace('/var/run/dbus/system_bus_socket', str(tmp / "dbus.sock"))
            wrapper.write_text(s)
            wrapper.chmod(0o755)

            env = os.environ.copy()
            env["PATH"] = str(bindir) + ":" + env.get("PATH", "")
            env["BLUEZ_READY_TIMEOUT"] = "2"
            env["BLUEZ_BUS_TIMEOUT"] = "2"
            env["BLUEZ_STOP_TIMEOUT"] = "1"
            env["BLUEZ_SOCKET_CLEANUP_PATHS"] = str(run_dir / "*")

            import socket as sockmod
            dbus_sock = tmp / "dbus.sock"
            srv = sockmod.socket(sockmod.AF_UNIX, sockmod.SOCK_STREAM)
            srv.bind(str(dbus_sock))
            daemon_pid = None
            try:
                proc = subprocess.run(["/bin/sh", str(wrapper)], env=env,
                                      capture_output=True, text=True, timeout=30)
                if (tmp / "daemon.pid").exists():
                    daemon_pid = int((tmp / "daemon.pid").read_text().strip())
                self.assertNotEqual(proc.returncode, 0)
                combined = proc.stderr + proc.stdout + (log_file.read_text() if log_file.exists() else "")
                self.assertIn("startup-rollback", combined)
                self.assertIn("preserving-state", combined)
                # socket/pidfile preserved because exit was not verified
                self.assertTrue((run_dir / "hci0").exists(), f"socket removed despite unverified exit; {combined}")
                self.assertTrue(pid_file.exists(), f"pidfile removed despite unverified exit; {combined}")
            finally:
                srv.close()
                try:
                    os.unlink(dbus_sock)
                except FileNotFoundError:
                    pass
                if daemon_pid is not None:
                    try:
                        os.kill(daemon_pid, 9)
                    except ProcessLookupError:
                        pass


if __name__ == "__main__":
    unittest.main()
