#!/usr/bin/env python3
"""Host-only negative fixtures for V851SE resolved kernel/Image checks."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import tempfile
import unittest

MODULE_PATH = Path(__file__).with_name('check-v851se-kernel-artifacts.py')
spec = importlib.util.spec_from_file_location('kernel_artifacts', MODULE_PATH)
assert spec and spec.loader
contract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(contract)


class KernelArtifactTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / '.config'
        self.image = self.root / 'Image'
        self.sysmap = self.root / 'System.map'
        self.dtb = self.root / 'v851se-yunlian.dtb'
        self.config.write_text(''.join(f'CONFIG_{key}={value}\n' for key, value in contract.REQUIRED.items()))
        self.image.write_bytes(b'\x01' * 4096)
        self.sysmap.write_text('c0008000 T _text\nc0300000 B __bss_start\nc0400000 B __bss_stop\n')
        self.dtb.write_bytes(b'fake DTB - injected validator for host-only tests')

    def run_contract(self):
        return contract.check(self.config, self.image, self.sysmap, self.dtb,
                              dtb_validator=lambda path: None)

    def test_valid_kernel_artifact_layout(self):
        result = self.run_contract()
        self.assertEqual('0x40400000', result['bss_end'])
        self.assertEqual('0x43000000', result['fdt_load'])

    def test_wrong_mmc_symbol_fails(self):
        self.config.write_text(self.config.read_text().replace('CONFIG_MMC_SUNXI=y',
                                                               'CONFIG_MMC_SUNXI=m'))
        with self.assertRaisesRegex(AssertionError, 'CONFIG_MMC_SUNXI'):
            self.run_contract()

    def test_duplicate_config_fails(self):
        with self.config.open('a') as file:
            file.write('CONFIG_CMA_SIZE_MBYTES=32\n')
        with self.assertRaisesRegex(AssertionError, 'duplicate'):
            self.run_contract()

    def test_image_and_bss_overlap_reserved_dtb_address(self):
        self.sysmap.write_text('c0008000 T _text\nc2000000 B __bss_start\nc3100000 B __bss_stop\n')
        with self.assertRaisesRegex(AssertionError, 'provisional FDT'):
            self.run_contract()

    def test_kernel_end_beyond_bss_cannot_overlap_fdt(self):
        self.sysmap.write_text('c0008000 T _text\nc0300000 B __bss_start\n'
                               'c0400000 B __bss_stop\nc3100000 B _end\n')
        with self.assertRaisesRegex(AssertionError, 'provisional FDT'):
            self.run_contract()

    def test_missing_map_symbol_fails(self):
        self.sysmap.write_text('c0008000 T _text\nc0400000 B __bss_start\n')
        with self.assertRaisesRegex(AssertionError, '__bss_stop'):
            self.run_contract()

    def test_oversized_dtb_fails(self):
        self.dtb.write_bytes(b'x' * (contract.END - contract.FDT_LOAD + 1))
        with self.assertRaisesRegex(AssertionError, 'DTB does not fit'):
            self.run_contract()

    def test_missing_image_fails(self):
        self.image.unlink()
        with self.assertRaisesRegex(AssertionError, 'Missing required'):
            self.run_contract()

    def test_dtb_validator_is_not_skipped(self):
        def invalid(_path):
            raise AssertionError('invalid compiled board')
        with self.assertRaisesRegex(AssertionError, 'invalid compiled board'):
            contract.check(self.config, self.image, self.sysmap, self.dtb,
                           dtb_validator=invalid)


if __name__ == '__main__':
    unittest.main()
