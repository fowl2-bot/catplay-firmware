#!/usr/bin/env python3
"""Fail-closed Cortex-A7 metadata regression fixtures, host-only."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import tempfile
import unittest

CHECKER = Path(__file__).with_name('check-v851se-kernel-config.py')
spec = importlib.util.spec_from_file_location('kernel_source_contract', CHECKER)
assert spec and spec.loader
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)
BASE = check.MACHINE.read_text()


class MachineMetadataTests(unittest.TestCase):
    def test_checked_in_machine(self):
        check.check_machine_overrides(BASE)

    def test_missing_armv7ve_fails(self):
        mutated = BASE.replace('allwinner:armv7ve:v851se', 'allwinner:v851se')
        with self.assertRaisesRegex(AssertionError, 'armv7ve'):
            check.check_machine_overrides(mutated)

    def test_reference_pcb_override_not_reintroduced(self):
        mutated = BASE.replace('allwinner:armv7ve:v851se',
                               'allwinner:v851s3-aic8800d80:armv7ve:v851se')
        with self.assertRaisesRegex(AssertionError, 'reference PCB'):
            check.check_machine_overrides(mutated)

    def test_machine_libgcc_preference_not_lost(self):
        mutated = BASE.replace('PREFERRED_PROVIDER_libgcc:v851se = "compiler-rt"',
                               'PREFERRED_PROVIDER_libgcc:v851se = "libgcc"')
        with self.assertRaisesRegex(AssertionError, 'compiler-rt'):
            check.check_machine_overrides(mutated)

    def test_mmcsunxi_and_cma_not_lost(self):
        for symbol, expected, broken in (
            ('MMC_SUNXI', 'y', 'm'), ('CMA_SIZE_MBYTES', '16', '32'),
            ('I2C_GPIO', 'y', 'n'),
        ):
            with self.subTest(symbol=symbol):
                mutated = BASE.replace(
                    f'C2A_KERNEL_EXTRA_CONFIG[CONFIG_{symbol}] = "{expected}"',
                    f'C2A_KERNEL_EXTRA_CONFIG[CONFIG_{symbol}] = "{broken}"')
                with self.assertRaisesRegex(AssertionError, symbol):
                    check.check_machine_overrides(mutated)

    def test_duplicate_override_rejected(self):
        mutated = BASE + '\nMACHINEOVERRIDES = "v851:v851s:allwinner:armv7ve:v851se:${MACHINE}"\n'
        with self.assertRaisesRegex(AssertionError, 'armv7ve'):
            check.check_machine_overrides(mutated)


class HeadlessFeatureMatrixTests(unittest.TestCase):
    """Re-enabling generic input/HID must fail until the matrix is reviewed."""

    def reject(self, symbol: str) -> None:
        source = check.DEFCONFIG.read_text()
        unset = f'# CONFIG_{symbol} is not set'
        self.assertIn(unset, source)
        with tempfile.NamedTemporaryFile('w', suffix='-defconfig') as handle:
            handle.write(source.replace(unset, f'CONFIG_{symbol}=y', 1))
            handle.flush()
            original = check.DEFCONFIG
            check.DEFCONFIG = Path(handle.name)
            try:
                with self.assertRaisesRegex(AssertionError, 'Input/HID'):
                    check.check()
            finally:
                check.DEFCONFIG = original

    def test_input_evdev_reenable_requires_feature_review(self):
        self.reject('INPUT_EVDEV')

    def test_hid_support_reenable_requires_feature_review(self):
        self.reject('HID_SUPPORT')


if __name__ == '__main__':
    unittest.main()
