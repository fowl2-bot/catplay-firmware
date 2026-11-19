import importlib.util
from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[1] / 'v851se-rust-diagnostics.py'
spec = importlib.util.spec_from_file_location('rust_diagnostics', SOURCE)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class RustDiagnosticsTests(unittest.TestCase):
    def test_realistic_rust_command_keeps_target_not_huge_cfg(self):
        log = ('2026-11-18Z | rustc --crate-name compiler_builtins --target arm-oe-linux-musleabihf '
               '-C target-cpu=cortex-a7 --cfg ' + 'x'*12000 + '\n'
               '2026-11-18Z | rustc-LLVM ERROR: Do not know how to soften this operator\'s operand!\n'
               '2026-11-18Z | error: <inline asm>:5:1: target does not support Thumb mode\n'
               '2026-11-18Z | .thumb\n')
        lines = module.extract(log)
        self.assertEqual(len(lines), 4)
        self.assertIn('--target arm-oe-linux-musleabihf', lines[0])
        self.assertIn('target-cpu=cortex-a7', lines[0])
        self.assertLess(len(lines[0]), 150)
        self.assertEqual(lines[-1], '.thumb')

    def test_ansi_and_dedup(self):
        self.assertEqual(module.extract('\x1b[31mRUSTFLAGS=-C opt-level=s\x1b[0m\nRUSTFLAGS=-C opt-level=s'), ['RUSTFLAGS=-C opt-level=s'])

if __name__ == '__main__':
    unittest.main()
