"""Regression for carlinkit-otalib 0001-musl-stat-mtime.patch against src/web/tools.rs."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
RECIPE_DIR = ROOT / 'meta-carlinkit/recipes-bsp/carlinkit-otalib'
PATCH = RECIPE_DIR / 'files/0001-musl-stat-mtime.patch'
SOURCE_FILES = ('src/web/status.rs', 'src/web/tools.rs')


class CarlinkitMuslStatPatchTests(unittest.TestCase):
    def test_patch_applies_with_zero_fuzz_and_no_rejects(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for rel in SOURCE_FILES:
                dest = tmp_path / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(RECIPE_DIR / rel, dest)

            result = subprocess.run(
                ['patch', '-p1', '-F0', '--no-backup-if-mismatch', '-i', str(PATCH)],
                cwd=tmp_path, text=True, capture_output=True)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn('fuzz', output.lower())
            self.assertNotIn('FAILED', output)
            for rel in SOURCE_FILES:
                self.assertEqual(list((tmp_path / rel).parent.glob('*.rej')), [])

            tools = (tmp_path / 'src/web/tools.rs').read_text()
            self.assertIn('fn stat_mtime(st: &libc::stat) -> i64', tools)
            self.assertIn(
                'let age = now_ts.checked_sub(stat_mtime(&before)).ok_or(())?;', tools)
            # PR #1070's max_age_secs contract must survive the patch.
            self.assertIn('max_age_secs.is_some_and(|max_age| age > max_age)', tools)
            self.assertIn('if stat_mtime(&before) < boot_epoch {', tools)
            self.assertIn(
                '|| stat_mtime(&after) != stat_mtime(&before)', tools)

            status = (tmp_path / 'src/web/status.rs').read_text()
            self.assertIn('fn stat_mtime(st: &libc::stat) -> i64', status)
            self.assertIn('stat_mtime(&before)', status)
            self.assertIn('stat_mtime(&after) != stat_mtime(&before)', status)


if __name__ == '__main__':
    unittest.main()
