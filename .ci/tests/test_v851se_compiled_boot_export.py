import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / '.ci/v851se-compiled-boot-export.py'
spec = importlib.util.spec_from_file_location('v851se_compiled_boot', SOURCE)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class BootExportTests(unittest.TestCase):
    def populate(self, root):
        result = {
            'resolved_config': root / 'tmp/work/cortexa7/u-boot/2026.04/build/v851-main/.config',
            'spl': root / 'tmp/deploy/images/v851se-yunlian/v851se-yunlian-u-boot-spl.egon.bin',
            'u_boot': root / 'tmp/deploy/images/v851se-yunlian/v851se-yunlian-u-boot-proper.bin',
            'fit': root / 'tmp/deploy/images/v851se-yunlian/fitImage',
        }
        for path in result.values():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'synthetic')
        return result

    def test_real_main_config_is_required(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            result = self.populate(root)
            self.assertEqual(mod.select(root), result)
            result['resolved_config'].unlink()
            with self.assertRaisesRegex(ValueError, 'main U-Boot'):
                mod.select(root)

    def test_missing_fit_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.populate(root)['fit'].unlink()
            with self.assertRaisesRegex(ValueError, 'compiled fit artifact'):
                mod.select(root)

    def test_ambiguous_resolved_config_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            config = self.populate(root)['resolved_config']
            duplicate = config.parents[3] / '2027.01/build/v851-main/.config'
            duplicate.parent.mkdir(parents=True)
            duplicate.write_bytes(b'other')
            with self.assertRaisesRegex(ValueError, 'found 2'):
                mod.select(root)

    def test_escaping_spl_is_rejected(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as external:
            root = Path(d)
            original = self.populate(root)['spl']
            original.unlink()
            outside = Path(external) / 'spl.bin'
            outside.write_bytes(b'private')
            original.symlink_to(outside)
            with self.assertRaisesRegex(ValueError, 'escaping'):
                mod.select(root)

    def test_staging_requires_resolved_boot_contract(self):
        workflow = (ROOT / '.github/workflows/v851se-image.yml').read_text()
        self.assertIn('v851se-compiled-boot-export.py', workflow)
        self.assertIn("steps.boot-contract.outcome == 'success'", workflow)
        self.assertIn('boot-compiled-contract.json', workflow)


if __name__ == '__main__':
    unittest.main()
