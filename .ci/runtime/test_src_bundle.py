"""Host-only checks of the deterministic CatPlay local source bundle."""
import hashlib
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "meta-catplay/scripts/create-src-bundle.sh"


def run(*argv, cwd=None):
    subprocess.run(argv, cwd=cwd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class BundleTests(unittest.TestCase):
    def test_source_manifest_is_repeatable_and_excludes_generated_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "engine"
            repo.mkdir()
            run("git", "init", "-q", str(repo))
            run("git", "config", "user.name", "Runtime tests", cwd=repo)
            run("git", "config", "user.email", "test@example.invalid", cwd=repo)
            (repo / ".gitignore").write_text("target/\n*.o\n")
            (repo / "Cargo.toml").write_text("[package]\nname = \"engine\"\n")
            module = repo / "usb/catplay_iap2_usb_host/g_iphone"
            module.mkdir(parents=True)
            (module / "Makefile").write_text("obj-m += g_iphone.o\n")
            (module / "iphone.c").write_text("int iphone;\n")
            run("git", "add", "-A", cwd=repo)
            run("git", "commit", "-qm", "fixture", cwd=repo)

            # Working tree modifications are intentional sources.
            (repo / "Cargo.toml").write_text("[package]\nname = \"edited\"\n")
            (repo / "new-source.rs").write_text("pub const VALUE: u8 = 42;\n")
            (repo / "src/target").mkdir(parents=True)
            (repo / "src/target/cache.bin").write_bytes(b"secret generated output")
            (module / "generated.o").write_bytes(b"private compiled object")

            layer_script = root / "layer/meta-catplay/scripts"
            layer_script.mkdir(parents=True)
            bundled_script = layer_script / SCRIPT.name
            bundled_script.write_bytes(SCRIPT.read_bytes())
            files = root / "layer/meta-catplay/recipes-apps/files"

            run("bash", str(bundled_script), str(repo))
            archives = {p.name: p.read_bytes() for p in files.glob("*.tar.gz")}
            self.assertEqual(set(archives), {"catplay.tar.gz", "catplay-g-iphone.tar.gz"})

            def members(blob):
                with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
                    names = tar.getnames()
                    contents = {
                        name: tar.extractfile(name).read()
                        for name in names
                        if tar.getmember(name).isfile()
                    }
                return names, contents

            names, content = members(archives["catplay.tar.gz"])
            self.assertIn("Cargo.toml", names)
            self.assertIn("new-source.rs", names)
            self.assertIn("usb/catplay_iap2_usb_host/g_iphone/Makefile", names)
            self.assertIn(b'edited', content["Cargo.toml"])
            self.assertNotIn("src/target/cache.bin", names)
            self.assertNotIn("usb/catplay_iap2_usb_host/g_iphone/generated.o", names)
            self.assertFalse(any("/.git/" in name or name.startswith(".git/") for name in names))
            module_names, _ = members(archives["catplay-g-iphone.tar.gz"])
            self.assertEqual(
                module_names,
                ["usb/catplay_iap2_usb_host/g_iphone/Makefile",
                 "usb/catplay_iap2_usb_host/g_iphone/iphone.c"],
            )

            os.utime(repo / "Cargo.toml", (99999999, 99999999))
            run("bash", str(bundled_script), str(repo))
            for filename, original in archives.items():
                self.assertEqual(original, (files / filename).read_bytes(), filename)

    def test_exact_commit_mode_excludes_worktree_and_rejects_nonliteral_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "engine"
            repo.mkdir()
            run("git", "init", "-q", str(repo))
            run("git", "config", "user.name", "Runtime tests", cwd=repo)
            run("git", "config", "user.email", "test@example.invalid", cwd=repo)
            module = repo / "usb/catplay_iap2_usb_host/g_iphone"
            module.mkdir(parents=True)
            (module / "Makefile").write_text("obj-m += g_iphone.o\n")
            source = repo / "source.rs"
            source.write_text("committed\n")
            run("git", "add", "-A", cwd=repo)
            run("git", "commit", "-qm", "first", cwd=repo)
            sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
            source.write_text("later commit\n")
            run("git", "commit", "-qam", "second", cwd=repo)
            source.write_text("dirty\n")
            (repo / "untracked").write_text("not committed")
            out = root / "bundle"
            cmd = ["bash", str(SCRIPT), str(repo), "--commit", sha, "--output-dir", str(out)]
            run(*cmd)
            first = {p.name: p.read_bytes() for p in out.glob("*.tar.gz")}
            with tarfile.open(out / "catplay.tar.gz", "r:gz") as archive:
                self.assertEqual(archive.extractfile("source.rs").read(), b"committed\n")
                self.assertNotIn("untracked", archive.getnames())
            source.write_text("another dirty edit\n")
            run(*cmd)
            self.assertEqual(first, {p.name: p.read_bytes() for p in out.glob("*.tar.gz")})
            for bad in ("HEAD", sha[:8], "f" * 40):
                wrong = cmd.copy()
                wrong[4] = bad
                with self.assertRaises(subprocess.CalledProcessError):
                    run(*wrong)
            self.assertEqual(first, {p.name: p.read_bytes() for p in out.glob("*.tar.gz")})
            # Committed archive attributes may omit or transform source;
            # fail closed and leave prior package intact.
            (repo / ".gitattributes").write_text("source.rs export-ignore\n")
            run("git", "add", ".gitattributes", cwd=repo)
            run("git", "commit", "-qm", "export-ignore", cwd=repo)
            bad = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
            wrong = cmd.copy(); wrong[4] = bad
            with self.assertRaises(subprocess.CalledProcessError):
                run(*wrong)
            self.assertEqual(first, {p.name: p.read_bytes() for p in out.glob("*.tar.gz")})


if __name__ == "__main__":
    unittest.main()
