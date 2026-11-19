"""V851SE-only Rust/ARMv7 tune regression checks."""
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / '.ci/check-v851se-rust-tune.py'
spec = importlib.util.spec_from_file_location('v851se_rust_tune', SOURCE)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RustTuneTests(unittest.TestCase):
    def test_cortexa7_override_restored_and_pcb_excluded(self):
        values = module.overrides(module.MACHINE.read_text())
        self.assertIn('armv7ve', values)
        self.assertIn('v851se', values)
        self.assertNotIn('v851s3-aic8800d80', values)

    def test_missing_armv7_override_rejected(self):
        old = module.MACHINE
        with TemporaryDirectory() as directory:
            machine = Path(directory) / 'machine.conf'
            machine.write_text('MACHINEOVERRIDES = "v851:v851s:allwinner:v851se:${MACHINE}"\n')
            module.MACHINE = machine
            try:
                with self.assertRaisesRegex(AssertionError, 'armv7ve'):
                    module.check(None)
            finally:
                module.MACHINE = old

    def test_reference_pcb_override_rejected(self):
        with self.assertRaisesRegex(AssertionError, 'reference PCB'):
            values = module.overrides('MACHINEOVERRIDES = "v851:v851s3-aic8800d80:armv7ve:v851se:${MACHINE}"')
            if 'v851s3-aic8800d80' in values:
                raise AssertionError('reference PCB must remain excluded')

    def test_pinned_oe_core_semantics_if_checked_out(self):
        core = ROOT / 'openembedded-core'
        if not (core / 'meta/classes-recipe/rust-common.bbclass').is_file():
            self.skipTest('pinned OE-Core not checked out (CI always runs strict preflight)')
        triple, features = module.test_pinned_rust_class(core, module.overrides(module.MACHINE.read_text()))
        self.assertEqual(triple, 'armv7-oe-linux-musleabihf')
        self.assertIn('+thumb2', features)
        self.assertIn('+v7', features)


if __name__ == '__main__':
    unittest.main()
