"""V851SE-only source policy for enabling CatPlay ARM NEON cfgs."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BBAPPEND = ROOT / 'meta-catplay/recipes-apps/catplay_git.bbappend'
PATCH = ROOT / 'meta-catplay/recipes-apps/files/0003-catplay-opus-v5te-neon-gate.patch'
RASTER_PATCH = ROOT / 'meta-catplay/recipes-apps/files/0004-catplay-raster-neon-target-abi.patch'


class CatplayNeonPolicyTests(unittest.TestCase):
    def test_bootstrap_is_recipe_and_machine_scoped_and_exported(self):
        text = BBAPPEND.read_text()
        self.assertNotRegex(text, re.compile(r'^RUSTC_BOOTSTRAP\s*[:?+]?=', re.M))
        self.assertRegex(text, re.compile(r'^RUSTC_BOOTSTRAP:v851se\s*=\s*"1"\s*$', re.M))
        self.assertRegex(text, re.compile(r'^export\s+RUSTC_BOOTSTRAP\s*$', re.M))
        self.assertRegex(text, re.compile(r'^do_compile\[vardeps\]\s*\+=\s*"RUSTC_BOOTSTRAP"', re.M))

    def test_source_patches_are_machine_scoped(self):
        text = BBAPPEND.read_text()
        self.assertRegex(
            text,
            re.compile(r'^SRC_URI:append:v851se\s*=\s*" file://0003-catplay-opus-v5te-neon-gate\.patch"', re.M),
        )
        self.assertRegex(
            text,
            re.compile(r'^SRC_URI:append:v851se\s*=\s*" file://0004-catplay-raster-neon-target-abi\.patch"', re.M),
        )
        patch = PATCH.read_text()
        for name in ('celt/mod.rs', 'celt/transform.rs', 'fixed.rs',
                     'silk/math.rs', 'silk/nsq.rs'):
            self.assertIn('carplay/catplay_opus/src/' + name, patch)
        self.assertIn('not(target_feature = "neon")', patch)
        self.assertNotRegex(patch, re.compile(r'^\+.*target_feature = "v5te"\)\]$', re.M))
        raster = RASTER_PATCH.read_text()
        self.assertIn('c2a/catplay_raster/src/pixel_ops.rs', raster)
        self.assertIn('+    #[cfg(all(target_arch = "arm", target_os = "linux", target_feature = "neon"))]', raster)
        self.assertNotIn('target_abi', ''.join(
            line for line in raster.splitlines() if line.startswith('+') and not line.startswith('+++')
        ))


if __name__ == '__main__':
    unittest.main()
