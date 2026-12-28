"""#991 reproducibility records: hermetic shallow reuse, no private mirror or hardware."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / ".ci/check-uboot-shallow-reuse.py"
SPEC = importlib.util.spec_from_file_location("uboot_shallow_reuse", SOURCE)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

MANIFEST = ROOT / "docs/V851SE-991-BUILD-INPUTS.json"


def git_env(home: Path) -> dict:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }


@unittest.skipUnless(shutil.which("git"), "git is required to synthesize a shallow tarball")
class ShallowReuseTests(unittest.TestCase):
    def make_tarball(self, directory: Path) -> tuple[Path, str]:
        home = directory / "home"
        home.mkdir()
        env = git_env(home)
        origin = directory / "origin"
        subprocess.run(["git", "init", "-q", str(origin)], check=True, env=env)
        (origin / "tracked.txt").write_text("one\n")
        subprocess.run(["git", "-C", str(origin), "add", "tracked.txt"], check=True, env=env)
        subprocess.run(["git", "-C", str(origin), "commit", "-qm", "synthetic shallow base"],
                       check=True, env=env)
        revision = subprocess.run(["git", "-C", str(origin), "rev-parse", "HEAD"],
                                  check=True, capture_output=True, text=True, env=env).stdout.strip()
        clone = directory / "clone"
        subprocess.run(["git", "clone", "-q", "--depth", "1", "file://" + str(origin), str(clone)],
                       check=True, env=env)
        tarball = directory / "gitshallow_synthetic.tar.gz"
        with tarfile.open(tarball, "w:gz") as archive:
            archive.add(clone, arcname=".")
        return tarball, revision

    def test_resolves_pinned_commit_without_network(self):
        with tempfile.TemporaryDirectory() as temporary:
            tarball, revision = self.make_tarball(Path(temporary))
            result = MODULE.proof(tarball, MODULE.sha256_file(tarball), revision)
            self.assertEqual(result["resolved_revision"], revision)
            self.assertEqual(result["object_type"], "commit")
            self.assertTrue(result["shallow_marker_contains_pin"])
            self.assertFalse(result["network_allowed"])

    def test_wrong_tarball_hash_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            tarball, revision = self.make_tarball(Path(temporary))
            with self.assertRaisesRegex(ValueError, "tarball sha256"):
                MODULE.proof(tarball, "0" * 64, revision)

    def test_unknown_revision_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            tarball, _ = self.make_tarball(Path(temporary))
            with self.assertRaises(RuntimeError):
                MODULE.proof(tarball, None, "0" * 40)


class BuildInputManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(MANIFEST.read_text())

    def test_every_recorded_input_matches_historical_committed_file(self):
        # docs/V851SE-991-BUILD-INPUTS.json is the immutable provenance record
        # for the 20261222073712 candidate, which was built from local commit
        # 0260330 (committed unchanged at c15cd0ce). Later commits legitimately
        # changed some of these recipe paths; verify the recorded commit blobs,
        # not today's working tree.
        inputs = self.data["inputs"]
        self.assertEqual(len(inputs), 10)
        commit = inputs[0]["recorded_in_repo_commit"]
        probe = subprocess.run(
            ["git", "-C", str(ROOT), "cat-file", "-e",
             f"{commit}:{inputs[0]['path']}"], capture_output=True)
        if probe.returncode != 0:
            self.skipTest("checkout lacks the recorded provenance commit")
        for item in inputs:
            commit = item["recorded_in_repo_commit"]
            blob = subprocess.run(
                ["git", "-C", str(ROOT), "show", f"{commit}:{item['path']}"],
                check=True, capture_output=True).stdout
            self.assertEqual(len(blob), item["bytes"], item["path"])
            self.assertEqual(hashlib.sha256(blob).hexdigest(),
                             item["sha256"], item["path"])
            oid = subprocess.run(
                ["git", "-C", str(ROOT), "rev-parse", f"{commit}:{item['path']}"],
                check=True, capture_output=True, text=True).stdout.strip()
            self.assertEqual(oid, item["recorded_git_blob_0260330"], item["path"])

    def test_regulatory_country_and_source_are_recorded(self):
        regulatory = self.data["regulatory"]
        self.assertEqual(regulatory["configured_country"], "AU")
        self.assertIn("hostapd_templates.rs", regulatory["configured_country_source"])
        self.assertIn("built_artifact_country", regulatory)
        self.assertIs(regulatory["match"], False)

    def test_uboot_pin_and_local_tarball_are_recorded(self):
        uboot = self.data["uboot"]
        self.assertEqual(uboot["pin"], MODULE.UBOOT_REV)
        self.assertRegex(uboot["tarball"]["sha256"], r"^[0-9a-f]{64}$")
        self.assertGreater(uboot["tarball"]["bytes"], 0)
        self.assertFalse(uboot["tarball"]["shared_mirror_written"])
        self.assertEqual(uboot["resolution"]["resolved_revision"], MODULE.UBOOT_REV)

    def test_artifacts_have_hash_and_size_or_symlink_target(self):
        artifacts = self.data["artifacts"]
        self.assertEqual(len(artifacts["files"]), 27)
        for item in artifacts["files"]:
            self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
            self.assertGreaterEqual(item["bytes"], 0)
        for item in artifacts["symlinks"]:
            self.assertTrue(item["target"])

    def test_rootfs_manifest_disposition_is_recorded(self):
        manifests = self.data["manifest_files"]
        self.assertEqual(manifests["rootfs_manifest_bytes"], 0)
        self.assertIn("c2a-x-persist", manifests["rootfs_manifest_disposition"])
        self.assertGreater(manifests["initrd_manifest"]["bytes"], 0)


if __name__ == "__main__":
    unittest.main()
