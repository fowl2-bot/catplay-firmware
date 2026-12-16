from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD_FW = ROOT / ".ci" / "build-fw.py"
STAGE = ROOT / "meta-catplay" / "scripts" / "stage-reviewed-source.py"
PIN = ROOT / "meta-catplay" / "recipes-apps" / "reviewed-source-pin.json"
BBCLASS = ROOT / "meta-catplay" / "classes" / "catplay-src-bundle-local.bbclass"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        text=True,
        capture_output=True,
    )


def _init_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    module = repo / "usb" / "catplay_iap2_usb_host" / "g_iphone"
    module.mkdir(parents=True)
    (module / "Makefile").write_text("obj-m += g_iphone.o\n", encoding="utf-8")
    (module / "g_iphone.c").write_text("int x;\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _bundle(repo: Path, commit: str, out: Path, name: str, path: str | None = None) -> None:
    cmd = ["git", "-C", str(repo), "-c", "tar.umask=0022", "archive", "--format=tar", commit]
    if path:
        cmd += ["--", path]
    tar = subprocess.run(cmd, check=True, capture_output=True).stdout
    gz = subprocess.run(["gzip", "-n"], input=tar, check=True, capture_output=True).stdout
    (out / name).write_bytes(gz)


def _load_build_fw():
    spec = importlib.util.spec_from_file_location("build_fw_under_test", BUILD_FW)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _MockD:
    def __init__(self, vars):
        self.vars = dict(vars)
        self.set_calls = {}

    def getVar(self, name):
        return self.vars.get(name)

    def setVar(self, name, value):
        self.vars[name] = value
        self.set_calls[name] = value


class _BBFatal(Exception):
    pass


def _mock_bb(mark_dependency):
    bb = types.ModuleType("bb")
    bb.parse = types.SimpleNamespace(mark_dependency=mark_dependency)

    def fatal(msg):
        raise _BBFatal(str(msg))

    bb.fatal = fatal
    bb.utils = types.SimpleNamespace()
    return bb


def _extract_bbclass_python(bbclass_text: str) -> str:
    import textwrap
    m = re.search(r"^python\s*\(\)\s*\{\n(.*?)^\}\n", bbclass_text, re.M | re.S)
    assert m, "anonymous python() block not found in bbclass"
    return textwrap.dedent(m.group(1))


def _run_bbclass(bbclass_text: str, d_vars: dict) -> tuple[_MockD, list[str], dict | None]:
    code = _extract_bbclass_python(bbclass_text)
    # BitBake executes anonymous python bodies as functions; wrap to allow top-level returns.
    indented = "\n".join(("    " + line if line else line) for line in code.splitlines())
    wrapped = "def __bbclass_anon(d, bb):\n" + indented + "\n__bbclass_anon(d, bb)\n"
    d = _MockD(d_vars)
    deps: list[str] = []

    def mark_dependency(_d, path):
        deps.append(path)

    bb = _mock_bb(mark_dependency)
    old_bb = sys.modules.get("bb")
    old_bb_parse = sys.modules.get("bb.parse")
    old_bb_utils = sys.modules.get("bb.utils")
    sys.modules["bb"] = bb
    sys.modules["bb.parse"] = bb.parse
    sys.modules["bb.utils"] = bb.utils
    exc = None
    try:
        exec(compile(wrapped, str(BBCLASS), "exec"), {"d": d, "bb": bb, "__name__": "__bbclass_test__"})
    except _BBFatal as e:
        exc = {"type": "fatal", "msg": str(e)}
    finally:
        if old_bb is None:
            sys.modules.pop("bb", None)
        else:
            sys.modules["bb"] = old_bb
        if old_bb_parse is None:
            sys.modules.pop("bb.parse", None)
        else:
            sys.modules["bb.parse"] = old_bb_parse
        if old_bb_utils is None:
            sys.modules.pop("bb.utils", None)
        else:
            sys.modules["bb.utils"] = old_bb_utils
    return d, deps, exc


class ReviewedSourceProvenanceTests(unittest.TestCase):
    def test_pin_has_exact_runtime_receipts(self) -> None:
        pin = json.loads(PIN.read_text(encoding="utf-8"))
        self.assertEqual(pin["version"], 1)
        runtime = pin["runtime"]
        self.assertRegex(runtime["commit"], r"^[0-9a-f]{40}$")
        bundles = runtime["bundles"]
        self.assertEqual(set(bundles), {"catplay.tar.gz", "catplay-g-iphone.tar.gz"})
        for info in bundles.values():
            self.assertIsInstance(info["size"], int)
            self.assertGreater(info["size"], 0)
            self.assertRegex(info["sha256"], r"^[0-9a-f]{64}$")

    # --- build-fw.py gate ---

    def test_build_fw_fails_closed_without_ci_when_unreviewed(self) -> None:
        mod = _load_build_fw()
        args = mod.parse_args(["--firmware-dir", str(ROOT), "--alias", "test", "--machine", "v851se-yunlian"])
        old = os.environ.get("CI")
        os.environ.pop("CI", None)
        try:
            with self.assertRaises(ValueError) as ctx:
                mod.execute(args)
        finally:
            if old is None:
                os.environ.pop("CI", None)
            else:
                os.environ["CI"] = old
        self.assertIn("--reviewed-catplay", str(ctx.exception))

    def test_build_fw_fails_closed_with_ci_false_when_unreviewed(self) -> None:
        mod = _load_build_fw()
        args = mod.parse_args(["--firmware-dir", str(ROOT), "--alias", "test", "--machine", "v851se-yunlian"])
        old = os.environ.get("CI")
        os.environ["CI"] = "false"
        try:
            with self.assertRaises(ValueError) as ctx:
                mod.execute(args)
        finally:
            if old is None:
                os.environ.pop("CI", None)
            else:
                os.environ["CI"] = old
        self.assertIn("--reviewed-catplay", str(ctx.exception))

    def test_build_fw_succeeds_with_reviewed_catplay(self) -> None:
        mod = _load_build_fw()
        with tempfile.TemporaryDirectory() as td:
            catplay_dir = Path(td) / "catplay"
            catplay_dir.mkdir()
            args = mod.parse_args([
                "--firmware-dir", str(ROOT), "--alias", "test", "--machine", "v851se-yunlian",
                "--reviewed-catplay", "--catplay-dir", str(catplay_dir),
            ])
            old = os.environ.get("CI")
            os.environ.pop("CI", None)
            sentinel = RuntimeError("passed-gate")
            orig = mod.cache_lock
            try:
                mod.cache_lock = lambda *_a, **_k: (_ for _ in ()).throw(sentinel)  # type: ignore[assignment]
                with self.assertRaises(RuntimeError) as ctx:
                    mod.execute(args)
            finally:
                mod.cache_lock = orig
                if old is None:
                    os.environ.pop("CI", None)
                else:
                    os.environ["CI"] = old
            self.assertEqual(str(ctx.exception), "passed-gate")

    def test_build_fw_allow_unreviewed_propagates_dev_override(self) -> None:
        mod = _load_build_fw()
        cmd = mod.worker_command("ctr", "run", "tok", allow_unreviewed_source=True)
        env_pairs = [cmd[i + 1] for i, v in enumerate(cmd) if v == "--env" and i + 1 < len(cmd)]
        self.assertIn("CATPLAY_ALLOW_UNREVIEWED_SOURCE=1", env_pairs)
        self.assertNotIn("CATPLAY_ALLOW_UNREVIEWED_SOURCE=", env_pairs)

    def test_build_fw_reviewed_mode_does_not_propagate_dev_override(self) -> None:
        mod = _load_build_fw()
        cmd = mod.worker_command("ctr", "run", "tok", allow_unreviewed_source=False)
        env_pairs = [cmd[i + 1] for i, v in enumerate(cmd) if v == "--env" and i + 1 < len(cmd)]
        self.assertIn("CATPLAY_ALLOW_UNREVIEWED_SOURCE=", env_pairs)
        self.assertNotIn("CATPLAY_ALLOW_UNREVIEWED_SOURCE=1", env_pairs)

    def test_build_fw_allow_unreviewed_rejected_with_reviewed(self) -> None:
        mod = _load_build_fw()
        args = mod.parse_args(["--reviewed-catplay", "--catplay-dir", "/tmp/x", "--allow-unreviewed-source",
                               "--firmware-dir", str(ROOT), "--alias", "a", "--machine", "m"])
        with self.assertRaises(ValueError) as ctx:
            mod.execute(args)
        self.assertIn("cannot be combined", str(ctx.exception))

    def test_build_fw_allow_unreviewed_succeeds_past_gate(self) -> None:
        mod = _load_build_fw()
        args = mod.parse_args(["--firmware-dir", str(ROOT), "--alias", "test", "--machine", "v851se-yunlian", "--allow-unreviewed-source"])
        old = os.environ.get("CI")
        os.environ.pop("CI", None)
        sentinel = RuntimeError("passed-gate")
        orig = mod.cache_lock
        try:
            mod.cache_lock = lambda *_a, **_k: (_ for _ in ()).throw(sentinel)  # type: ignore[assignment]
            with self.assertRaises(RuntimeError) as ctx:
                mod.execute(args)
        finally:
            mod.cache_lock = orig
            if old is None:
                os.environ.pop("CI", None)
            else:
                os.environ["CI"] = old
        self.assertEqual(str(ctx.exception), "passed-gate")

    # --- bbclass ---

    def _write_pin(self, root: Path, bundles: dict, version: int = 1, commit: str = "a" * 40) -> Path:
        pin_path = root / "reviewed-source-pin.json"
        pin_path.write_text(json.dumps({"version": version, "runtime": {"commit": commit, "bundles": bundles}}), encoding="utf-8")
        return pin_path

    def _write_bundle(self, path: Path, data: bytes) -> dict:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return {"size": len(data), "sha256": _sha256(data)}

    def test_bbclass_uses_thisdir_pin_independent_of_recipe_depth(self) -> None:
        text = BBCLASS.read_text(encoding="utf-8")
        self.assertIn('CATPLAY_REVIEWED_SOURCE_PIN := "${THISDIR}/../recipes-apps/reviewed-source-pin.json"', text)
        self.assertIn('CATPLAY_SRC_BUNDLE := "${THISDIR}/../recipes-apps/files/${CATPLAY_SRC_BUNDLE_NAME}"', text)
        self.assertNotIn('d.getVar("FILE")', text)
        # Prove expansion independence: with a nested recipe FILE path, THISDIR-resolved paths still work.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Simulate bbclass at meta-catplay/classes, pin at meta-catplay/recipes-apps/
            classes = root / "meta-catplay" / "classes"
            classes.mkdir(parents=True)
            bundle = root / "meta-catplay" / "recipes-apps" / "files" / "catplay.tar.gz"
            info = self._write_bundle(bundle, b"bundle-data")
            pin_path = self._write_pin(root / "meta-catplay" / "recipes-apps", {"catplay.tar.gz": info})
            # Nested recipe FILE depth should not matter; we pass already-expanded THISDIR-based paths.
            d_vars = {
                "CATPLAY_SRC_BUNDLE": str(bundle),
                "CATPLAY_SRC_BUNDLE_NAME": "catplay.tar.gz",
                "CATPLAY_ALLOW_UNREVIEWED_SOURCE": "0",
                "CATPLAY_REVIEWED_SOURCE_PIN": str(pin_path),
                "FILE": str(root / "meta-catplay" / "recipes-apps" / "catplay" / "catplay_1.0.bb"),
            }
            d, deps, exc = _run_bbclass(text, d_vars)
            self.assertIsNone(exc)
            self.assertEqual(d.getVar("CATPLAY_SRC_BUNDLE_SHA256"), info["sha256"])
            self.assertIn(str(pin_path), deps)
            self.assertIn(str(bundle), deps)

    def test_bbclass_valid_pinned_bundle(self) -> None:
        text = BBCLASS.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "files" / "catplay.tar.gz"
            info = self._write_bundle(bundle, b"ok")
            pin_path = self._write_pin(root, {"catplay.tar.gz": info})
            d, deps, exc = _run_bbclass(text, {
                "CATPLAY_SRC_BUNDLE": str(bundle),
                "CATPLAY_SRC_BUNDLE_NAME": "catplay.tar.gz",
                "CATPLAY_ALLOW_UNREVIEWED_SOURCE": "0",
                "CATPLAY_REVIEWED_SOURCE_PIN": str(pin_path),
            })
            self.assertIsNone(exc)
            self.assertEqual(d.getVar("CATPLAY_SRC_BUNDLE_SHA256"), info["sha256"])
            self.assertEqual(deps.count(str(pin_path)), 1)
            self.assertEqual(deps.count(str(bundle)), 1)

    def test_bbclass_size_mismatch_fatals(self) -> None:
        text = BBCLASS.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "files" / "catplay.tar.gz"
            info = self._write_bundle(bundle, b"ok")
            info["size"] = info["size"] + 1
            pin_path = self._write_pin(root, {"catplay.tar.gz": info})
            _, _, exc = _run_bbclass(text, {
                "CATPLAY_SRC_BUNDLE": str(bundle),
                "CATPLAY_SRC_BUNDLE_NAME": "catplay.tar.gz",
                "CATPLAY_ALLOW_UNREVIEWED_SOURCE": "0",
                "CATPLAY_REVIEWED_SOURCE_PIN": str(pin_path),
            })
            self.assertIsNotNone(exc)
            self.assertEqual(exc["type"], "fatal")
            self.assertIn("size mismatch", exc["msg"])

    def test_bbclass_sha256_mismatch_fatals(self) -> None:
        text = BBCLASS.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "files" / "catplay.tar.gz"
            info = self._write_bundle(bundle, b"ok")
            info["sha256"] = "0" * 64
            pin_path = self._write_pin(root, {"catplay.tar.gz": info})
            _, _, exc = _run_bbclass(text, {
                "CATPLAY_SRC_BUNDLE": str(bundle),
                "CATPLAY_SRC_BUNDLE_NAME": "catplay.tar.gz",
                "CATPLAY_ALLOW_UNREVIEWED_SOURCE": "0",
                "CATPLAY_REVIEWED_SOURCE_PIN": str(pin_path),
            })
            self.assertIsNotNone(exc)
            self.assertIn("sha256 mismatch", exc["msg"])

    def test_bbclass_missing_pin_fatals(self) -> None:
        text = BBCLASS.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "files" / "catplay.tar.gz"
            self._write_bundle(bundle, b"ok")
            _, _, exc = _run_bbclass(text, {
                "CATPLAY_SRC_BUNDLE": str(bundle),
                "CATPLAY_SRC_BUNDLE_NAME": "catplay.tar.gz",
                "CATPLAY_ALLOW_UNREVIEWED_SOURCE": "0",
                "CATPLAY_REVIEWED_SOURCE_PIN": str(root / "missing.json"),
            })
            self.assertIsNotNone(exc)
            self.assertEqual(exc["type"], "fatal")

    def test_bbclass_corrupt_pin_fatals(self) -> None:
        text = BBCLASS.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "files" / "catplay.tar.gz"
            self._write_bundle(bundle, b"ok")
            pin_path = root / "reviewed-source-pin.json"
            pin_path.write_text("{not json", encoding="utf-8")
            _, _, exc = _run_bbclass(text, {
                "CATPLAY_SRC_BUNDLE": str(bundle),
                "CATPLAY_SRC_BUNDLE_NAME": "catplay.tar.gz",
                "CATPLAY_ALLOW_UNREVIEWED_SOURCE": "0",
                "CATPLAY_REVIEWED_SOURCE_PIN": str(pin_path),
            })
            self.assertIsNotNone(exc)
            self.assertEqual(exc["type"], "fatal")

    def test_bbclass_unlisted_bundle_fatals(self) -> None:
        text = BBCLASS.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "files" / "catplay.tar.gz"
            info = self._write_bundle(bundle, b"ok")
            pin_path = self._write_pin(root, {"other.tar.gz": info})
            _, _, exc = _run_bbclass(text, {
                "CATPLAY_SRC_BUNDLE": str(bundle),
                "CATPLAY_SRC_BUNDLE_NAME": "catplay.tar.gz",
                "CATPLAY_ALLOW_UNREVIEWED_SOURCE": "0",
                "CATPLAY_REVIEWED_SOURCE_PIN": str(pin_path),
            })
            self.assertIsNotNone(exc)
            self.assertIn("not listed", exc["msg"])

    def test_bbclass_marks_dependency_for_bundle_and_pin(self) -> None:
        text = BBCLASS.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "files" / "catplay.tar.gz"
            info = self._write_bundle(bundle, b"ok")
            pin_path = self._write_pin(root, {"catplay.tar.gz": info})
            _, deps, exc = _run_bbclass(text, {
                "CATPLAY_SRC_BUNDLE": str(bundle),
                "CATPLAY_SRC_BUNDLE_NAME": "catplay.tar.gz",
                "CATPLAY_ALLOW_UNREVIEWED_SOURCE": "0",
                "CATPLAY_REVIEWED_SOURCE_PIN": str(pin_path),
            })
            self.assertIsNone(exc)
            self.assertIn(str(pin_path), deps)
            self.assertIn(str(bundle), deps)

    def test_bbclass_dev_override_hashes_without_pin(self) -> None:
        text = BBCLASS.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bundle = root / "files" / "catplay.tar.gz"
            info = self._write_bundle(bundle, b"dev-bundle")
            d, deps, exc = _run_bbclass(text, {
                "CATPLAY_SRC_BUNDLE": str(bundle),
                "CATPLAY_SRC_BUNDLE_NAME": "catplay.tar.gz",
                "CATPLAY_ALLOW_UNREVIEWED_SOURCE": "1",
                "CATPLAY_REVIEWED_SOURCE_PIN": str(root / "missing-pin.json"),
            })
            self.assertIsNone(exc)
            self.assertEqual(d.getVar("CATPLAY_SRC_BUNDLE_SHA256"), info["sha256"])
            self.assertIn(str(bundle), deps)
            self.assertNotIn(str(root / "missing-pin.json"), deps)

    # --- stage-reviewed-source.py ---

    def _make_stage_fixture(self, root: Path):
        repo = root / "repo"
        commit = _init_repo(repo)
        pin = json.loads(PIN.read_text(encoding="utf-8"))
        pin["runtime"]["commit"] = commit
        bundle_dir = root / "bundles"
        bundle_dir.mkdir()
        _bundle(repo, commit, bundle_dir, "catplay.tar.gz")
        _bundle(repo, commit, bundle_dir, "catplay-g-iphone.tar.gz", "usb/catplay_iap2_usb_host/g_iphone")
        for name in pin["runtime"]["bundles"]:
            data = (bundle_dir / name).read_bytes()
            pin["runtime"]["bundles"][name] = {"size": len(data), "sha256": _sha256(data)}
        layer = root / "meta-catplay"
        (layer / "recipes-apps").mkdir(parents=True)
        (layer / "scripts").mkdir(parents=True)
        (layer / "recipes-apps" / "reviewed-source-pin.json").write_text(json.dumps(pin), encoding="utf-8")
        stage = layer / "scripts" / "stage-reviewed-source.py"
        stage.write_text(STAGE.read_text(encoding="utf-8"), encoding="utf-8")
        create = layer / "scripts" / "create-src-bundle.sh"
        create.write_text((ROOT / "meta-catplay" / "scripts" / "create-src-bundle.sh").read_text(encoding="utf-8"), encoding="utf-8")
        os.chmod(create, 0o755)
        out = root / "out"
        out.mkdir()
        return repo, out, pin, stage

    def test_stage_happy_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, out, pin, stage = self._make_stage_fixture(Path(td))
            proc = subprocess.run([sys.executable, str(stage), str(repo), "--output-dir", str(out)],
                                  check=True, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0)
            for name, info in pin["runtime"]["bundles"].items():
                data = (out / name).read_bytes()
                self.assertEqual(len(data), info["size"])
                self.assertEqual(_sha256(data), info["sha256"])

    def test_stage_mismatch_leaves_dest_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, out, pin, stage = self._make_stage_fixture(root)
            # Pre-populate dest with sentinel content
            sentinel = b"sentinel"
            for name in pin["runtime"]["bundles"]:
                (out / name).write_bytes(sentinel)
            # Corrupt the pin so staging fails
            pin_path = root / "meta-catplay" / "recipes-apps" / "reviewed-source-pin.json"
            bad = json.loads(pin_path.read_text(encoding="utf-8"))
            bad["runtime"]["bundles"]["catplay.tar.gz"]["sha256"] = "0" * 64
            pin_path.write_text(json.dumps(bad), encoding="utf-8")
            proc = subprocess.run([sys.executable, str(stage), str(repo), "--output-dir", str(out)],
                                  capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("reviewed bundle mismatch", proc.stdout + proc.stderr)
            for name in pin["runtime"]["bundles"]:
                self.assertEqual((out / name).read_bytes(), sentinel)

    def test_stage_lockfile_handling_and_no_leftover_temp_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo, out, pin, stage = self._make_stage_fixture(root)
            subprocess.run([sys.executable, str(stage), str(repo), "--output-dir", str(out)],
                           check=True, capture_output=True, text=True)
            lock = out / ".reviewed-source.lock"
            self.assertTrue(lock.exists())
            leftovers = sorted(p.name for p in out.glob(".reviewed-source*"))
            self.assertEqual(leftovers, [".reviewed-source.lock"])
            self.assertEqual(list(out.glob("*.new")), [])
            self.assertEqual(list(out.glob("*.tmp")), [])
            # also no temp dirs after a failure
            pin_path = root / "meta-catplay" / "recipes-apps" / "reviewed-source-pin.json"
            bad = json.loads(pin_path.read_text(encoding="utf-8"))
            bad["runtime"]["bundles"]["catplay-g-iphone.tar.gz"]["size"] = 1
            pin_path.write_text(json.dumps(bad), encoding="utf-8")
            proc = subprocess.run([sys.executable, str(stage), str(repo), "--output-dir", str(out)],
                                  capture_output=True, text=True)
            self.assertNotEqual(proc.returncode, 0)
            leftovers = sorted(p.name for p in out.glob(".reviewed-source*"))
            self.assertEqual(leftovers, [".reviewed-source.lock"])

    # --- workflow ---

    def test_yocto_baseline_uses_reviewed_pin_not_hardcoded_54ab42d6(self) -> None:
        text = (ROOT / ".github" / "workflows" / "yocto-baseline.yml").read_text(encoding="utf-8")
        self.assertNotIn("54ab42d657330d49eacb13099de6563a2922a240", text)
        self.assertIn("reviewed-source-pin.json", text)
        self.assertIn("stage-reviewed-source.py", text)
        self.assertIn("--reviewed-catplay", text)
        self.assertIn('--catplay-dir "$GITHUB_WORKSPACE/catplay-source"', text)

    def test_ci_workflows_use_reviewed_pin_not_hardcoded_121702b(self) -> None:
        for name in ("v851se-image.yml", "v851se-components.yml", "v851se-wireless.yml"):
            text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            self.assertNotIn("121702b6d6f92d508a426461cb44cfc10282a5a8", text, name)
            self.assertIn("reviewed-source-pin.json", text, name)
            self.assertIn("stage-reviewed-source.py", text, name)
            self.assertIn("--reviewed-catplay", text, name)


if __name__ == "__main__":
    unittest.main()
