"""Offline contracts for the restart-required bt_backend prop (#1185).

Only source files and shell execution with host stubs are used. No target
build, device, service, network or boot action is performed.
"""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
OTALIB = ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib"
PROPS = OTALIB / "props.tsv"
PROPS_RS = OTALIB / "src/web/props.rs"
CATPLAY_INIT = ROOT / "meta-catplay/recipes-apps/files/catplay.sh"


class BtBackendPropTests(unittest.TestCase):
    def test_props_tsv_declares_restart_required_enum_default_bluez(self):
        text = PROPS.read_text()
        self.assertIn("\nbt_backend\tenum\tbluez,kernel\tbluez\n", text)
        rows = [line for line in text.splitlines() if line.startswith("bt_backend\t")]
        self.assertEqual(rows, ["bt_backend\tenum\tbluez,kernel\tbluez"])
        comments = "\n".join(
            line for line in text.splitlines() if line.startswith("#")
        )
        self.assertIn("bt_backend", comments)
        self.assertIn("Restart-required", comments)
        self.assertIn("CATPLAY_BT_BACKEND", comments)
        # The generated definitions are embedded directly; enum validation is
        # driven by the row above rather than a separate Rust allowlist.
        self.assertIn('include_str!("../../props.tsv")', PROPS_RS.read_text())

    def test_init_script_exports_default_bluez_when_prop_is_unset(self):
        for label, contents in (
            ("missing-file", None),
            ("absent-row", "# name\ttype\tspec\tvalue\nssh_enabled\tbool\t-\ttrue\n"),
            ("explicit-bluez", "bt_backend\tenum\tbluez,kernel\tbluez\n"),
        ):
            with self.subTest(case=label):
                with tempfile.TemporaryDirectory(prefix="v851se-bt-backend-", dir="/tmp") as tmp:
                    tmp_path = Path(tmp)
                    props = tmp_path / "props.tsv"
                    if contents is not None:
                        props.write_text(contents)
                    env = self.run_init(tmp_path, "start", props=props,
                                         inherited={"CATPLAY_BT_BACKEND": "kernel"})
                    self.assertEqual(env, ["bluez"])

    def test_init_script_exports_explicit_kernel_without_downgrade(self):
        with tempfile.TemporaryDirectory(prefix="v851se-bt-backend-", dir="/tmp") as tmp:
            tmp_path = Path(tmp)
            props = tmp_path / "props.tsv"
            props.write_text(
                "# name\ttype\tspec\tvalue\n"
                "ssh_enabled\tbool\t-\ttrue\n"
                "bt_backend\tenum\tbluez,kernel\tkernel\n"
            )
            env = self.run_init(tmp_path, "start", props=props)
            self.assertEqual(env, ["kernel"])

    def test_init_script_rejects_invalid_explicit_value_and_definition(self):
        cases = (
            ("bad-value", "bt_backend\tenum\tbluez,kernel\tbogus\n", "invalid bt_backend definition"),
            ("empty-value", "bt_backend\tenum\tbluez,kernel\t\n", "invalid bt_backend definition"),
            ("wrong-type", "bt_backend\tbool\t-\tkernel\n", "invalid bt_backend definition"),
            ("wrong-spec", "bt_backend\tenum\tbluez\tkernel\n", "invalid bt_backend definition"),
            ("extra-column", "bt_backend\tenum\tbluez,kernel\tkernel\textra\n", "invalid bt_backend definition"),
            ("doubled-tab-columns", "bt_backend\t\tenum\tbluez,kernel\tkernel\n", "invalid bt_backend definition"),
            ("doubled-tab-before-value", "bt_backend\tenum\tbluez,kernel\t\tkernel\n", "invalid bt_backend definition"),
            ("leading-tab", "\tbt_backend\tenum\tbluez,kernel\tkernel\n", "invalid bt_backend definition"),
            ("trailing-tab", "bt_backend\tenum\tbluez,kernel\tkernel\t\n", "invalid bt_backend definition"),
            ("leading-space", " bt_backend\tenum\tbluez,kernel\tkernel\n", "invalid bt_backend definition"),
            ("leading-space-bluez", " bt_backend\tenum\tbluez,kernel\tbluez\n", "invalid bt_backend definition"),
            ("space-separated", "bt_backend enum bluez,kernel kernel\n", "invalid bt_backend definition"),
            ("trailing-space", "bt_backend\tenum\tbluez,kernel\tkernel \n", "invalid bt_backend definition"),
            ("duplicate",
             "bt_backend\tenum\tbluez,kernel\tbluez\n"
             "bt_backend\tenum\tbluez,kernel\tkernel\n",
             "duplicate bt_backend"),
        )
        for label, contents, error in cases:
            with self.subTest(case=label):
                with tempfile.TemporaryDirectory(prefix="v851se-bt-backend-", dir="/tmp") as tmp:
                    tmp_path = Path(tmp)
                    props = tmp_path / "props.tsv"
                    props.write_text(contents)
                    result = self.run_init_raw(tmp_path, "start", props=props)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(error, result.stderr)
                    self.assertEqual(self.starts(tmp_path), [])
                    self.assertFalse((tmp_path / "proc-env").exists())

    def test_init_script_rejects_symlink_props_file(self):
        with tempfile.TemporaryDirectory(prefix="v851se-bt-backend-", dir="/tmp") as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "real-props.tsv"
            target.write_text("bt_backend\tenum\tbluez,kernel\tkernel\n")
            props = tmp_path / "props.tsv"
            props.symlink_to(target)
            result = self.run_init_raw(tmp_path, "start", props=props)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("symlink", result.stderr)
            self.assertEqual(self.starts(tmp_path), [])

    def test_backend_change_applies_only_after_restart_not_reload(self):
        with tempfile.TemporaryDirectory(prefix="v851se-bt-backend-", dir="/tmp") as tmp:
            tmp_path = Path(tmp)
            props = tmp_path / "props.tsv"
            props.write_text("bt_backend\tenum\tbluez,kernel\tbluez\n")
            self.assertEqual(self.run_init(tmp_path, "start", props=props), ["bluez"])
            before = (tmp_path / "start-stop-daemon.log").read_text()

            props.write_text("bt_backend\tenum\tbluez,kernel\tkernel\n")
            reload = self.run_init_raw(tmp_path, "reload", props=props)
            self.assertEqual(reload.returncode, 0)
            # reload never restarts or re-exports for the running process.
            self.assertEqual((tmp_path / "start-stop-daemon.log").read_text(), before)
            self.assertEqual((tmp_path / "proc-env").read_text().splitlines(), ["bluez"])

            result = self.run_init_raw(tmp_path, "restart", props=props)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((tmp_path / "proc-env").read_text().splitlines(),
                             ["bluez", "kernel"])
            self.assertIn("stop", (tmp_path / "start-stop-daemon.log").read_text())

    def test_restart_validates_before_stopping_running_service(self):
        with tempfile.TemporaryDirectory(prefix="v851se-bt-backend-", dir="/tmp") as tmp:
            tmp_path = Path(tmp)
            props = tmp_path / "props.tsv"
            props.write_text("bt_backend\tenum\tbluez,kernel\tbluez\n")
            self.assertEqual(self.run_init(tmp_path, "start", props=props), ["bluez"])
            before = (tmp_path / "start-stop-daemon.log").read_text()

            props.write_text("bt_backend\tenum\tbluez,kernel\tbogus\n")
            result = self.run_init_raw(tmp_path, "restart", props=props)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("invalid bt_backend", result.stderr)
            # No stop was issued and the existing process env is unchanged.
            self.assertEqual((tmp_path / "start-stop-daemon.log").read_text(), before)
            self.assertNotIn("stop", (tmp_path / "start-stop-daemon.log").read_text())
            self.assertEqual((tmp_path / "proc-env").read_text().splitlines(), ["bluez"])

    def test_reload_and_stop_do_not_invoke_backend_resolution(self):
        script = CATPLAY_INIT.read_text()
        subprocess.run(["sh", "-n", str(CATPLAY_INIT)], check=True)
        reload_body = script.split("    reload)", 1)[1].split("    status)", 1)[0]
        stop_body = script.split("    stop)", 1)[1].split("    restart)", 1)[0]
        self.assertNotIn("start_catplay", reload_body)
        self.assertNotIn("resolve_bt_backend", reload_body)
        self.assertNotIn("CATPLAY_BT_BACKEND", reload_body)
        self.assertNotIn("resolve_bt_backend", stop_body)
        self.assertIn("Restart-required", script)

    def make_init(self, tmp_path):
        fake = tmp_path / "fake-catplay"
        proc_env = tmp_path / "proc-env"
        fake.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"${{CATPLAY_BT_BACKEND-<unset>}}\" >> '{proc_env}'\n"
        )
        fake.chmod(0o755)
        capture = tmp_path / "start-stop-daemon.log"
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir(exist_ok=True)
        stub = bin_dir / "start-stop-daemon"
        stub.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$*\" >> '{capture}'\n"
            "case \" $* \" in\n"
            "  *' --start '*)\n"
            "    for last in \"$@\"; do :; done\n"
            "    exec /bin/sh -c \"$last\"\n"
            "    ;;\n"
            "esac\n"
            "exit 0\n"
        )
        stub.chmod(0o755)
        script = CATPLAY_INIT.read_text()
        script = script.replace(". /etc/init.d/functions\n", "")
        script = script.replace("catplay_bin=/usr/bin/catplay_c2a", f"catplay_bin={fake}")
        script = script.replace("pidfile=/var/run/catplay.pid", f"pidfile={tmp_path / 'catplay.pid'}")
        script = script.replace("logfile=/var/log/catplay.log", f"logfile={tmp_path / 'catplay.log'}")
        script = script.replace(
            "props_file=/persist/c2a_config/props.tsv",
            f"props_file={tmp_path / 'props.tsv'}",
        )
        script = script.replace("snapshot_dir=/run/catplay", f"snapshot_dir={tmp_path / 'snapshot'}")
        init = tmp_path / "catplay-init"
        init.write_text(script)
        return init, bin_dir, proc_env, capture

    def run_init_raw(self, tmp_path, action, props):
        init, bin_dir, _, _ = self.make_init(tmp_path)
        if props is not None:
            # props is already at tmp_path/props.tsv in these callers.
            self.assertEqual(props, tmp_path / "props.tsv")
        env = dict(os.environ)
        env["PATH"] = f"{bin_dir}:{env['PATH']}"
        return subprocess.run(
            ["/bin/sh", str(init), action],
            env=env, capture_output=True, text=True,
        )

    def run_init(self, tmp_path, action, props, inherited=None):
        result = self.run_init_raw(tmp_path, action, props)
        if inherited:
            # Re-run with inherited environment only when explicitly requested.
            init, bin_dir, proc_env, _ = self.make_init(tmp_path)
            env = dict(os.environ, **inherited)
            env["PATH"] = f"{bin_dir}:{env['PATH']}"
            if proc_env.exists():
                proc_env.unlink()
            result = subprocess.run(
                ["/bin/sh", str(init), action],
                env=env, capture_output=True, text=True,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        proc_env = tmp_path / "proc-env"
        return proc_env.read_text().splitlines()

    def starts(self, tmp_path):
        proc_env = tmp_path / "proc-env"
        return proc_env.read_text().splitlines() if proc_env.exists() else []


if __name__ == "__main__":
    unittest.main()
