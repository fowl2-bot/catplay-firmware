"""Optional *native C* test of the pinned U-Boot SPI-NAND SPL implementation.

Needs V851SE_UBOOT_TREE=/path/to/exact-60-patch-host-checkout and
V851SE_HOST_CC=/path/to/native-gcc. The host executable only calls our mock
SPI NAND controller; neither sysfs nor actual NAND/device paths are opened.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


class NativeSpiNandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source_tree = os.environ.get('V851SE_UBOOT_TREE')
        host_cc = os.environ.get('V851SE_HOST_CC')
        if not source_tree or not host_cc:
            raise unittest.SkipTest('requires explicit pinned patched U-Boot tree and host C compiler')
        cls.tree = Path(source_tree).resolve()
        cls.compiler = host_cc
        cls.source = cls.tree / 'drivers/mtd/nand/spi/spl.c'
        cls.header = cls.tree / 'include/linux/mtd/spinand_spl.h'
        if not cls.source.is_file() or not cls.header.is_file():
            raise AssertionError('real U-Boot SPI-NAND SPL sources missing')
        revision = subprocess.run(['git', '-C', str(cls.tree), 'rev-parse', 'HEAD'],
                                  check=True, capture_output=True, text=True).stdout.strip()
        if revision != '3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7':
            raise AssertionError('U-Boot checkout does not match pinned base revision')
        source = cls.source.read_text()
        for marker in ('spinand_spl_map_block(', 'spinand_spl_block_isbad(',
                       'spinand_spl_read(', 'return -ENOSPC;',
                       '-EBADMSG'):
            if marker not in source:
                raise AssertionError('pinned SPI-NAND reader source contract changed')

    def compile_and_run(self, *, sanitized: bool):
        with tempfile.TemporaryDirectory(prefix='v851se-host-spinand-') as work:
            exe = Path(work) / 'spl-spinand-host-only'
            command = [
                self.compiler, '-std=c11', '-O1' if sanitized else '-O2',
                '-Wall', '-Wextra', '-Werror',
                # GCC 12 flags guarded benchmark timer reads as potentially
                # uninitialised at -O2. The same `nand->bench` guards the
                # assignment and use; this is not an observed hardware bug.
                '-Wno-error=maybe-uninitialized',
                '-I' + str(ROOT / 'spinand-harness-shims'),
                '-DV851SE_REAL_SPINAND_HEADER="' + str(self.header) + '"',
                str(ROOT / 'test_spinand_spl_host.c'), str(self.source),
                '-o', str(exe),
            ]
            if sanitized:
                command[1:1] = ['-g', '-fsanitize=address,undefined',
                                '-fno-omit-frame-pointer']
            compiler = subprocess.run(command, capture_output=True, text=True,
                                      timeout=60)
            self.assertEqual(compiler.returncode, 0,
                             'real pinned SPI-NAND SPL reader native compile failed:\n'
                             + compiler.stderr[-2000:])
            self.assertTrue(exe.is_file())
            env = os.environ.copy()
            if sanitized:
                env.update(ASAN_OPTIONS='detect_leaks=1', UBSAN_OPTIONS='halt_on_error=1')
            result = subprocess.run([str(exe)], capture_output=True, text=True,
                                    timeout=15, env=env)
            self.assertEqual(result.returncode, 0,
                             'actual C reader / fake controller regression or sanitizer failure:\n'
                             + (result.stderr or result.stdout)[-2000:])
            self.assertEqual(result.stdout.strip(),
                             'PASS 14 native tests against pinned U-Boot spinand SPL reader')

    def test_real_reader_compiled_and_exercised_with_fake_transport(self):
        self.compile_and_run(sanitized=False)

    def test_real_reader_with_address_and_undefined_behavior_sanitizers(self):
        if os.environ.get('V851SE_SANITIZERS') != '1':
            self.skipTest('native sanitizer runtime is opt-in: V851SE_SANITIZERS=1')
        self.compile_and_run(sanitized=True)


if __name__ == '__main__':
    unittest.main()
