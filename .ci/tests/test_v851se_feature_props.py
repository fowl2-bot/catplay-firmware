"""Offline contracts for the restart-required opt-in CatPlay feature props.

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

BOOL_PROPS = (
    ("now_playing", "CATPLAY_NOW_PLAYING"),
    ("device_time", "CATPLAY_DEVICE_TIME"),
    ("sync_os_clock", "CATPLAY_SYNC_OS_CLOCK"),
    ("telemetry", "CATPLAY_TELEMETRY"),
    ("experimental_features", "CATPLAY_EXPERIMENTAL_FEATURES"),
    ("vehicle_emulator", "CATPLAY_VEHICLE_EMULATOR"),
    ("idle_gap_overlay", "CATPLAY_IDLE_GAP_OVERLAY"),
    ("capture_unknowns", "CATPLAY_CAPTURE_UNKNOWNS"),
)
MANAGED_PROPS = tuple(name for name, _ in BOOL_PROPS) + ("bitstream_splice",)
ENV_VARS = (
    ("CATPLAY_BT_BACKEND",)
    + tuple(env for _, env in BOOL_PROPS)
    + ("CATPLAY_BITSTREAM_SPLICE", "CATPLAY_PRIVATE_SNAPSHOT_EXPORT")
)
BITSTREAM_VALUES = (
    ("off", "off"),
    ("diagnostics", "diagnostics"),
    ("experimental", "bottom-strip"),
)


def bool_row(name, value):
    return f"{name}\tbool\t-\t{value}\n"


def bitstream_row(value):
    return f"bitstream_splice\tenum\toff,diagnostics,experimental\t{value}\n"


def all_bool_rows(value):
    return "".join(bool_row(name, value) for name, _ in BOOL_PROPS)


class FeaturePropsDeclarationTests(unittest.TestCase):
    def test_props_tsv_declares_restart_required_off_defaults(self):
        text = PROPS.read_text()
        expected_rows = [f"{name}\tbool\t-\tfalse" for name, _ in BOOL_PROPS]
        expected_rows.insert(
            len(expected_rows) - 1,
            "bitstream_splice\tenum\toff,diagnostics,experimental\toff",
        )
        for row in expected_rows:
            self.assertIn(f"\n{row}\n", text)
        for name in MANAGED_PROPS:
            rows = [line for line in text.splitlines() if line.startswith(f"{name}\t")]
            self.assertEqual(len(rows), 1, name)
        self.assertEqual(
            [line for line in text.splitlines() if line.split("\t", 1)[0] in MANAGED_PROPS],
            expected_rows,
        )
        comments = "\n".join(
            line for line in text.splitlines() if line.startswith("#")
        )
        self.assertIn("Restart-required", comments)
        for _, env in BOOL_PROPS:
            self.assertIn(env, comments)
        self.assertIn("CATPLAY_BITSTREAM_SPLICE", comments)
        self.assertIn("98846868", comments)
        self.assertIn("experimental/offline", comments)
        self.assertIn("bottom-strip", comments)
        self.assertIn("idle_gap_overlay", comments)
        self.assertIn("vehicle_emulator", comments)
        self.assertIn("not yet wired", comments)
        # Definitions are embedded directly by props.rs; no Rust allowlist.
        self.assertIn('include_str!("../../props.tsv")', PROPS_RS.read_text())


class FeaturePropsInitTests(unittest.TestCase):
    def make_init(self, tmp_path, chown_exit=0):
        fake = tmp_path / "fake-catplay"
        proc_env = tmp_path / "proc-env"
        fmt = "\\t".join(["%s"] * len(ENV_VARS))
        args = " ".join(f'"${{{name}-<unset>}}"' for name in ENV_VARS)
        fake.write_text(f"#!/bin/sh\nprintf '{fmt}\\n' {args} >> '{proc_env}'\n")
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
        chown = bin_dir / "chown"
        chown.write_text(f"#!/bin/sh\nexit {chown_exit}\n")
        chown.chmod(0o755)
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

    def run_init_raw(self, tmp_path, action, props_text=None, inherited=None,
                     chown_exit=0):
        init, bin_dir, _, _ = self.make_init(tmp_path, chown_exit=chown_exit)
        if props_text is not None:
            (tmp_path / "props.tsv").write_text(props_text)
        env = dict(os.environ)
        for name in ENV_VARS:
            env.pop(name, None)
        env["PATH"] = f"{bin_dir}:{env['PATH']}"
        if inherited:
            env.update(inherited)
        return subprocess.run(
            ["/bin/sh", str(init), action],
            env=env, capture_output=True, text=True,
        )

    def env_rows(self, tmp_path):
        proc_env = tmp_path / "proc-env"
        if not proc_env.exists():
            return []
        rows = []
        for line in proc_env.read_text().splitlines():
            values = line.split("\t")
            self.assertEqual(len(values), len(ENV_VARS))
            rows.append(dict(zip(ENV_VARS, values)))
        return rows

    def assert_feature_env(self, row, enabled=(), bitstream="off"):
        for name, env in BOOL_PROPS:
            expected = "1" if name in enabled else "<unset>"
            self.assertEqual(row[env], expected, env)
        self.assertEqual(row["CATPLAY_BITSTREAM_SPLICE"], bitstream)

    def hostile_inherited(self):
        values = {
            "CATPLAY_BT_BACKEND": "kernel",
            "CATPLAY_BITSTREAM_SPLICE": "experimental",
            "CATPLAY_PRIVATE_SNAPSHOT_EXPORT": "1",
        }
        for _, env in BOOL_PROPS:
            values[env] = "1"
        return values

    def test_defaults_are_off_when_props_missing_absent_or_explicit_false(self):
        cases = (
            ("missing-file", None),
            (
                "absent-rows",
                "# name\ttype\tspec\tvalue\n"
                "ssh_enabled\tbool\t-\ttrue\n"
                "bt_backend\tenum\tbluez,kernel\tbluez\n",
            ),
            (
                "explicit-false",
                all_bool_rows("false") + bitstream_row("off"),
            ),
        )
        for label, contents in cases:
            with self.subTest(case=label):
                with tempfile.TemporaryDirectory(prefix="v851se-feature-props-", dir="/tmp") as tmp:
                    tmp_path = Path(tmp)
                    result = self.run_init_raw(
                        tmp_path, "start", props_text=contents,
                        inherited=self.hostile_inherited(),
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    rows = self.env_rows(tmp_path)
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["CATPLAY_BT_BACKEND"], "bluez")
                    self.assert_feature_env(rows[0])

    def test_explicit_true_and_enum_values_export_exact_env(self):
        for prop_value, runtime_value in BITSTREAM_VALUES:
            with self.subTest(bitstream=prop_value):
                contents = (
                    all_bool_rows("true")
                    + bitstream_row(prop_value)
                )
                with tempfile.TemporaryDirectory(prefix="v851se-feature-props-", dir="/tmp") as tmp:
                    tmp_path = Path(tmp)
                    result = self.run_init_raw(tmp_path, "start", props_text=contents)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    rows = self.env_rows(tmp_path)
                    self.assertEqual(len(rows), 1)
                    self.assert_feature_env(
                        rows[0],
                        enabled=tuple(name for name, _ in BOOL_PROPS),
                        bitstream=runtime_value,
                    )

    def test_explicit_false_rows_clear_inherited_values(self):
        with tempfile.TemporaryDirectory(prefix="v851se-feature-props-", dir="/tmp") as tmp:
            tmp_path = Path(tmp)
            result = self.run_init_raw(
                tmp_path, "start",
                props_text=all_bool_rows("false") + bitstream_row("off"),
                inherited=self.hostile_inherited(),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = self.env_rows(tmp_path)
            self.assertEqual(len(rows), 1)
            self.assert_feature_env(rows[0])

    def test_bt_backend_and_snapshot_export_behavior_are_preserved(self):
        contents = (
            "bt_backend\tenum\tbluez,kernel\tkernel\n"
            + all_bool_rows("true")
            + bitstream_row("diagnostics")
        )
        for label, chown_exit, expected_snapshot in (
            ("snapshot-ready", 0, "1"),
            ("snapshot-unavailable", 1, "<unset>"),
        ):
            with self.subTest(case=label):
                with tempfile.TemporaryDirectory(prefix="v851se-feature-props-", dir="/tmp") as tmp:
                    tmp_path = Path(tmp)
                    result = self.run_init_raw(
                        tmp_path, "start", props_text=contents,
                        inherited=self.hostile_inherited(),
                        chown_exit=chown_exit,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    rows = self.env_rows(tmp_path)
                    self.assertEqual(len(rows), 1)
                    row = rows[0]
                    self.assertEqual(row["CATPLAY_BT_BACKEND"], "kernel")
                    self.assertEqual(row["CATPLAY_PRIVATE_SNAPSHOT_EXPORT"], expected_snapshot)
                    self.assert_feature_env(
                        row,
                        enabled=tuple(name for name, _ in BOOL_PROPS),
                        bitstream="diagnostics",
                    )

    def test_invalid_malformed_and_whitespace_padded_rows_refuse_start(self):
        malformed = (
            ("bad-value", lambda name: f"{name}\tbool\t-\tyes\n"),
            ("empty-value", lambda name: f"{name}\tbool\t-\t\n"),
            ("wrong-type", lambda name: f"{name}\tenum\t-\ttrue\n"),
            ("extra-column", lambda name: f"{name}\tbool\t-\ttrue\textra\n"),
            ("doubled-tab-columns", lambda name: f"{name}\t\tbool\t-\ttrue\n"),
            ("doubled-tab-before-value", lambda name: f"{name}\tbool\t-\t\ttrue\n"),
            ("leading-tab", lambda name: f"\t{name}\tbool\t-\ttrue\n"),
            ("leading-space", lambda name: f" {name}\tbool\t-\ttrue\n"),
            ("trailing-tab", lambda name: f"{name}\tbool\t-\ttrue\t\n"),
            ("trailing-space", lambda name: f"{name}\tbool\t-\ttrue \n"),
            ("space-separated", lambda name: f"{name} bool - true\n"),
        )
        for name in MANAGED_PROPS:
            value = "true" if name in {n for n, _ in BOOL_PROPS} else "diagnostics"
            cases = [
                (label, make_row(name))
                for label, make_row in malformed
            ]
            if name == "bitstream_splice":
                cases.extend((
                    ("bad-enum-value", "bitstream_splice\tenum\toff,diagnostics,experimental\tbogus\n"),
                    ("wrong-enum-spec", "bitstream_splice\tenum\toff,diagnostics\tdiagnostics\n"),
                ))
            for label, contents in cases:
                with self.subTest(prop=name, case=label):
                    with tempfile.TemporaryDirectory(prefix="v851se-feature-props-", dir="/tmp") as tmp:
                        tmp_path = Path(tmp)
                        result = self.run_init_raw(tmp_path, "start", props_text=contents)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(f"invalid {name} definition", result.stderr)
                        self.assertEqual(self.env_rows(tmp_path), [])
                        self.assertFalse((tmp_path / "proc-env").exists())
                        log = tmp_path / "start-stop-daemon.log"
                        self.assertFalse(log.exists() and "stop" in log.read_text())

    def test_duplicate_managed_rows_refuse_start(self):
        for name in MANAGED_PROPS:
            if name == "bitstream_splice":
                first = bitstream_row("off")
                second = bitstream_row("diagnostics")
            else:
                first = bool_row(name, "false")
                second = bool_row(name, "true")
            with self.subTest(prop=name):
                with tempfile.TemporaryDirectory(prefix="v851se-feature-props-", dir="/tmp") as tmp:
                    tmp_path = Path(tmp)
                    result = self.run_init_raw(tmp_path, "start", props_text=first + second)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(f"duplicate {name}", result.stderr)
                    self.assertEqual(self.env_rows(tmp_path), [])

    def test_symlink_and_non_regular_props_refuse_start(self):
        with tempfile.TemporaryDirectory(prefix="v851se-feature-props-", dir="/tmp") as tmp:
            tmp_path = Path(tmp)
            target = tmp_path / "real-props.tsv"
            target.write_text(bool_row("now_playing", "true"))
            (tmp_path / "props.tsv").symlink_to(target)
            result = self.run_init_raw(tmp_path, "start")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("symlink", result.stderr)
            self.assertEqual(self.env_rows(tmp_path), [])

        with tempfile.TemporaryDirectory(prefix="v851se-feature-props-", dir="/tmp") as tmp:
            tmp_path = Path(tmp)
            (tmp_path / "props.tsv").mkdir()
            result = self.run_init_raw(tmp_path, "start")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("not a readable regular file", result.stderr)
            self.assertEqual(self.env_rows(tmp_path), [])

    def test_restart_validates_before_stopping_running_service(self):
        cases = (
            ("invalid-value", bool_row("now_playing", "false"), f"now_playing\tbool\t-\tyes\n"),
            ("padded-row", bitstream_row("diagnostics"),
             " bitstream_splice\tenum\toff,diagnostics,experimental\tdiagnostics\n"),
        )
        for label, initial, broken in cases:
            with self.subTest(case=label):
                with tempfile.TemporaryDirectory(prefix="v851se-feature-props-", dir="/tmp") as tmp:
                    tmp_path = Path(tmp)
                    result = self.run_init_raw(tmp_path, "start", props_text=initial)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    before_rows = self.env_rows(tmp_path)
                    log = tmp_path / "start-stop-daemon.log"
                    before_log = log.read_text()

                    result = self.run_init_raw(tmp_path, "restart", props_text=broken)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Restart refused", result.stderr)
                    self.assertEqual(log.read_text(), before_log)
                    self.assertNotIn("stop", log.read_text())
                    self.assertEqual(self.env_rows(tmp_path), before_rows)

    def test_feature_change_applies_only_after_restart_not_reload(self):
        with tempfile.TemporaryDirectory(prefix="v851se-feature-props-", dir="/tmp") as tmp:
            tmp_path = Path(tmp)
            initial = all_bool_rows("false") + bitstream_row("off")
            result = self.run_init_raw(tmp_path, "start", props_text=initial)
            self.assertEqual(result.returncode, 0, result.stderr)
            log = tmp_path / "start-stop-daemon.log"
            before_log = log.read_text()
            before_rows = self.env_rows(tmp_path)
            self.assertEqual(len(before_rows), 1)
            self.assert_feature_env(before_rows[0])

            changed = all_bool_rows("true") + bitstream_row("experimental")
            result = self.run_init_raw(tmp_path, "reload", props_text=changed)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(log.read_text(), before_log)
            self.assertEqual(self.env_rows(tmp_path), before_rows)

            result = self.run_init_raw(tmp_path, "restart", props_text=changed)
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = self.env_rows(tmp_path)
            self.assertEqual(len(rows), 2)
            self.assert_feature_env(
                rows[1],
                enabled=tuple(name for name, _ in BOOL_PROPS),
                bitstream="bottom-strip",
            )
            self.assertIn("stop", log.read_text())

    def test_reload_and_stop_do_not_resolve_feature_props(self):
        script = CATPLAY_INIT.read_text()
        subprocess.run(["sh", "-n", str(CATPLAY_INIT)], check=True)
        reload_body = script.split("    reload)", 1)[1].split("    status)", 1)[0]
        stop_body = script.split("    stop)", 1)[1].split("    restart)", 1)[0]
        for body in (reload_body, stop_body):
            self.assertNotIn("resolve_bt_backend", body)
            self.assertNotIn("feature_env", body)
            self.assertNotIn("CATPLAY_NOW_PLAYING", body)
            self.assertNotIn("CATPLAY_BITSTREAM_SPLICE", body)


if __name__ == "__main__":
    unittest.main()
