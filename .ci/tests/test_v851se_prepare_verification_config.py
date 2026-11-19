"""CI-only workdir retention must never contaminate source or public uploads."""
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('verify_cfg', ROOT / '.ci/v851se-prepare-verification-config.py')
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

class VerifyConfigTests(unittest.TestCase):
    def test_isolated_config_and_no_distro_changes(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            source, dst = root/'source', root/'ci'
            source.mkdir()
            (source/'local.conf').write_text('require conf/local/include/c2a/common.conf\n')
            (source/'bblayers.conf').write_text('BBLAYERS = "test"\n')
            mod.prepare(source, dst)
            self.assertIn(mod.CONF, (dst/'local.conf').read_text())
            self.assertEqual((source/'local.conf').read_text(), 'require conf/local/include/c2a/common.conf\n')
            self.assertEqual((source/'bblayers.conf').read_bytes(), (dst/'bblayers.conf').read_bytes())
            self.assertEqual(mod.KEEP, ('linux-sunxi','u-boot'))
            with self.assertRaisesRegex(ValueError, 'already has files'):
                mod.prepare(source, dst)

    def test_rejects_overwrite_of_source(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            with self.assertRaisesRegex(ValueError, 'cannot mutate source'):
                mod.prepare(root, root)

    def test_ci_workflow_requires_retain_and_private_evidence(self):
        s = (ROOT/'.github/workflows/v851se-image.yml').read_text()
        self.assertIn('v851se-prepare-verification-config.py', s)
        self.assertIn('--config-dir "$RUNNER_TEMP/v851se-ci-config"', s)
        # Cached sstate may skip the compile entirely; rm_work exceptions
        # alone cannot restore a removed workdir. Rebuild these exact inputs.
        self.assertIn('--unglitch-recipe linux-sunxi', s)
        self.assertIn('--unglitch-recipe u-boot', s)
        self.assertIn('RM_WORK_EXCLUDE', (ROOT/'.ci/v851se-prepare-verification-config.py').read_text())
        self.assertNotIn('v851se-build-output', s.split('name: Upload selected experimental open components')[1])
