"""Real-artifact selection fails closed before the compiled kernel validator."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / 'v851se-compiled-kernel-export.py'
spec = importlib.util.spec_from_file_location('compiled_kernel_export', SOURCE)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class CompiledKernelExportTests(unittest.TestCase):
    def make_tree(self, root):
        b = root / 'tmp/work/cortexa7/linux-sunxi/7.2.13/build'
        dtb = root / 'tmp/deploy/images/v851se-yunlian/devicetree/v851se-yunlian.dtb'
        for name in ('.config', 'System.map', 'arch/arm/boot/Image'):
            file = b / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(b'synthetic fixture')
        dtb.parent.mkdir(parents=True, exist_ok=True)
        dtb.write_bytes(b'synthetic compiled DTB')
        return b, dtb

    def test_selection_happy_path(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            b, dtb = self.make_tree(root)
            self.assertEqual(mod.select(root), {'config': b / '.config',
                'image': b / 'arch/arm/boot/Image', 'system_map': b / 'System.map', 'dtb': dtb})

    def test_missing_config_or_image_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with self.assertRaisesRegex(ValueError, 'one compiled'):
                mod.select(root)
            b, _ = self.make_tree(root)
            (b / 'arch/arm/boot/Image').unlink()
            with self.assertRaisesRegex(ValueError, 'image'):
                mod.select(root)

    def test_ambiguous_kernel_config_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            b, _ = self.make_tree(root)
            extra = b.parent.parent / '7.2.14/build/.config'
            extra.parent.mkdir(parents=True)
            extra.write_text('')
            with self.assertRaisesRegex(ValueError, 'found 2'):
                mod.select(root)

    def test_escaping_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as external:
            root = Path(d)
            b, _ = self.make_tree(root)
            (b / 'System.map').unlink()
            outside = Path(external) / 'map'
            outside.write_text('private')
            (b / 'System.map').symlink_to(outside)
            with self.assertRaisesRegex(ValueError, 'escaping'):
                mod.select(root)


if __name__ == '__main__':
    unittest.main()

class KernelWorkflowSafetyTests(unittest.TestCase):
    def test_raw_kernel_artifacts_are_not_published(self):
        workflow = (SOURCE.parents[1] / '.github/workflows/v851se-image.yml').read_text()
        self.assertIn('v851se-compiled-kernel-export.py', workflow)
        self.assertIn("if: steps.validation.outcome == 'success' && steps.kernel-contract.outcome == 'success' && steps.boot-contract.outcome == 'success'", workflow)
        self.assertIn('kernel-compiled-contract.json', workflow)
        self.assertNotIn('v851se-build-output/', workflow.split('name: Upload selected experimental open components')[1])
