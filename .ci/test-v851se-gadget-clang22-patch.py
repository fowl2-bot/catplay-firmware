#!/usr/bin/env python3
"""Offline verification: recipe-local strict-prototype fix applies to pinned source.

Only reads the ignored generated CatPlay gadget bundle. Source outputs and
patch fixtures remain in the repository's ignored build/ directory; never
starts BitBake, an external service or a device connection.
"""
from pathlib import Path
import hashlib
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / 'meta-catplay/recipes-apps/files/catplay-g-iphone.tar.gz'
PATCH = ROOT / 'meta-catplay/recipes-apps/src/0001-v851se-clang22-strict-prototypes.patch'
RECIPE = ROOT / 'meta-catplay/recipes-apps/catplay-g-iphone_git.bb'
SOURCE_MEMBER = 'usb/catplay_iap2_usb_host/g_iphone/gadget/iphone_class.c'
ARCHIVE_SHA = '304ff8ed7373d890e260ed265d754dad4c6eaafac0bd0a51eff02e1fdc85e812'


class GadgetClang22PatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ARCHIVE.is_file():
            raise RuntimeError('pinned generated CatPlay gadget source bundle absent')
        cls.patch_bin = os.environ.get('V851SE_PATCH_BIN') or shutil.which('patch')
        cls.git_bin = shutil.which('git')
        if not cls.patch_bin and not cls.git_bin:
            raise RuntimeError('GNU patch or Git apply required for strict source applicability evidence')
        cls.scratch = ROOT / 'build'
        cls.scratch.mkdir(exist_ok=True)
        with tarfile.open(ARCHIVE, 'r:gz') as archive:
            cls.original = archive.extractfile(SOURCE_MEMBER).read()

    def strict_apply(self, temp: str, dry_run: bool) -> subprocess.CompletedProcess:
        if self.patch_bin:
            cmd = [self.patch_bin, '--batch', '--forward', '--fuzz=0', '-p1', '-d', temp, '-i', str(PATCH)]
            if dry_run:
                cmd.append('--dry-run')
        else:
            # This pinned patch intentionally has zero context lines; git apply
            # requires --unidiff-zero for those hunks. Source SHA and exact
            # unique old tokens are checked separately, and --check rejects
            # offsets with mismatched source. Never allow a three-way merge.
            cmd = [self.git_bin, '-C', temp, 'apply', '--unidiff-zero']
            if dry_run:
                cmd.append('--check')
            cmd.append(str(PATCH))
        return subprocess.run(cmd, capture_output=True, text=True, timeout=15)

    def test_source_pin_and_recipe_locality(self):
        self.assertEqual(hashlib.sha256(ARCHIVE.read_bytes()).hexdigest(), ARCHIVE_SHA)
        recipe = RECIPE.read_text()
        self.assertIn('SRC_URI:append = " file://' + PATCH.name + '"', recipe)
        self.assertIn('FILESEXTRAPATHS:prepend := "${THISDIR}/src:"', recipe)
        self.assertIn('inherit module', recipe)
        self.assertNotIn('-Wno-error=strict-prototypes', recipe)

    def test_exact_hunks_apply_without_fuzz(self):
        original = self.original.decode('utf-8')
        self.assertEqual(original.count('int iphone_class_register()'), 1)
        self.assertEqual(original.count('void iphone_class_unregister()'), 1)
        with tempfile.TemporaryDirectory(prefix='issue87-gadget-patch-', dir=self.scratch) as temp:
            target = Path(temp) / 'gadget/iphone_class.c'
            target.parent.mkdir(parents=True)
            target.write_bytes(self.original)
            for dry_run in (True, False):
                proc = self.strict_apply(temp, dry_run)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            expected = original.replace('int iphone_class_register()', 'int iphone_class_register(void)').replace(
                'void iphone_class_unregister()', 'void iphone_class_unregister(void)')
            self.assertEqual(target.read_text(), expected)

    def test_source_drift_is_not_silently_accepted(self):
        with tempfile.TemporaryDirectory(prefix='issue87-gadget-negative-', dir=self.scratch) as temp:
            target = Path(temp) / 'gadget/iphone_class.c'
            target.parent.mkdir(parents=True)
            target.write_bytes(self.original.replace(b'int iphone_class_register()', b'int renamed_register(void)'))
            proc = self.strict_apply(temp, True)
            self.assertNotEqual(proc.returncode, 0, 'source drift must make patch fail closed')


if __name__ == '__main__':
    unittest.main(verbosity=2)
