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

    def complete_tree(self, root):
        base = self.populate(root)['resolved_config'].parent.parent
        for variant in ('main', 'fel', 'staging', 'staging-proper'):
            path = base / f'v851-{variant}/.config'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'synthetic generated Kconfig')
        for variant in ('main', 'fel', 'staging'):
            for suffix in ('spl/sunxi-spl.bin', 'spl/u-boot-spl'):
                path = base / f'v851-{variant}' / suffix
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'synthetic built file')
        for variant in ('main', 'staging-proper'):
            for suffix in ('u-boot.bin', 'u-boot'):
                path = base / f'v851-{variant}' / suffix
                path.write_bytes(b'synthetic built file')
        dtb = root / 'tmp/deploy/images/v851se-yunlian/devicetree/v851se-yunlian.dtb'
        dtb.parent.mkdir(parents=True)
        dtb.write_bytes(b'synthetic DTS compile')
        return base

    def test_complete_chain_selection_requires_all_variants_and_dtb(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            base = self.complete_tree(root)
            files = mod.select_generated(root)
            self.assertEqual(files['staging-proper_proper_elf'], base / 'v851-staging-proper/u-boot')
            self.assertEqual(files['dtb'].name, 'v851se-yunlian.dtb')
            (base / 'v851-fel/spl/u-boot-spl').unlink()
            with self.assertRaisesRegex(ValueError, 'fel_spl_elf'):
                mod.select_generated(root)

    def test_complete_chain_dtb_cannot_escape_private_root(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as external:
            root = Path(d)
            self.complete_tree(root)
            dtb = root / 'tmp/deploy/images/v851se-yunlian/devicetree/v851se-yunlian.dtb'
            outside = Path(external) / 'other-board.dtb'
            outside.write_bytes(b'external')
            dtb.unlink()
            dtb.symlink_to(outside)
            with self.assertRaisesRegex(ValueError, 'dtb'):
                mod.select_generated(root)

    def test_workflow_exports_all_private_build_variants(self):
        workflow = (ROOT / '.github/workflows/v851se-image.yml').read_text()
        for pattern in ('build/v851-*/.config', 'build/v851-*/spl/u-boot-spl',
                        'build/v851-*/spl/sunxi-spl.bin', 'build/v851-*/u-boot.bin',
                        'build/v851-*/u-boot'):
            self.assertIn(pattern, workflow)
        self.assertIn('libfdt1', workflow)
        self.assertNotIn('v851se-build-output/', workflow.split('name: Upload selected experimental open components')[1])

    def test_fit_light_requires_rootless_dtb_and_no_fit_ramdisk(self):
        valid = {'rootfs_bootargs': {
            'default_fit_ramdisk_declared': False,
            'compiled_dtb_root_device_class': 'not-declared-in-dtb',
            'rootfs_bootability_verified': False,
            'rootfs_storage_location_verified': False,
        }}
        self.assertTrue(mod.verify_yunlian_rootfs_policy(valid)['requires_coordinator_media_mapping_review'])
        for changes in (
            {'default_fit_ramdisk_declared': True},
            {'compiled_dtb_root_device_class': 'initrd'},
            {'compiled_dtb_root_device_class': 'other-explicit'},
            {'rootfs_storage_location_verified': True},
            {'rootfs_bootability_verified': True},
        ):
            wrong = {'rootfs_bootargs': {**valid['rootfs_bootargs'], **changes}}
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValueError, 'Yunlian'):
                    mod.verify_yunlian_rootfs_policy(wrong)

    def test_staging_requires_resolved_boot_contract(self):
        workflow = (ROOT / '.github/workflows/v851se-image.yml').read_text()
        self.assertIn('v851se-compiled-boot-export.py', workflow)
        self.assertIn("steps.boot-contract.outcome == 'success'", workflow)
        self.assertIn('boot-compiled-contract.json', workflow)


if __name__ == '__main__':
    unittest.main()
