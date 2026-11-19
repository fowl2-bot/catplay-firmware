#!/usr/bin/env python3
"""Compile-only, negative kernel DTB fixtures with pinned public bindings.

The test never touches the board or changes the checked-in DTS. It requires
external CPP/DTC binaries and either cached public headers or an HTTPS fetch.

Example:
 python3 .ci/check-v851se-kernel-dtb-contract-test.py \\
  --cpp cpp --dtc dtc --header-cache /tmp/pinned-headers
"""
from __future__ import annotations

import argparse
from pathlib import Path
import runpy
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parent
COMPILER = runpy.run_path(str(SCRIPTS / 'check-v851se-kernel-dts-compile.py'))
CHECKER = runpy.run_path(str(SCRIPTS / 'check-v851se-kernel-dtb.py'))


class CompiledBoardFixtures(unittest.TestCase):
    cpp: str
    dtc: str
    cache: Path | None

    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix='v851se-dtb-fixtures-')
        cls.root = Path(cls.temporary.name)
        cls.headers = cls.root / 'include'
        COMPILER['stage_public_headers'](cls.headers, cls.cache)
        COMPILER['stage_patch_headers'](cls.headers)
        cls.source = COMPILER['SRC'].read_text()

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def compile(self, extra: str, suffix: str):
        src = self.root / f'{suffix}.dts'
        dtb = self.root / f'{suffix}.dtb'
        src.write_text(self.source + '\n' + extra + '\n')
        COMPILER['compile_dtb'](src, self.headers, dtb, self.cpp, self.dtc,
                                yocto_dtc=True)
        return dtb

    def test_current_compiled_board(self):
        CHECKER['check'](self.compile('', 'current'))

    def test_mutated_hardware_contracts_rejected(self):
        changes = (
            ('wifi-pa11-polarity',
             '&wifi_pwrseq { reset-gpios = <&pio 0 11 GPIO_ACTIVE_HIGH>; };',
             'Wi-Fi PA11 reset GPIO'),
            ('wifi-pe9-polarity',
             '&reg_vcc_wifi { gpio = <&pio 4 9 GPIO_ACTIVE_LOW>; };',
             'Wi-Fi PE9 chip enable GPIO'),
            ('wrong-sdio-mux', '&mmc1_pins { function = "gpio_in"; };',
             'Wrong pinctrl function'),
            ('wrong-uart-mux', '&uart2_pe10_pins { allwinner,pinmux = <5>; };',
             'Wrong pinctrl mux'),
            ('missing-sdio-sequence', '&mmc1 { /delete-property/ mmc-pwrseq; };',
             'SDIO1 missing Wi-Fi reset power sequence'),
            ('missing-udc-role', '&usb_otg { /delete-property/ usb-role-switch; };',
             'USB role-switch DT contract missing'),
            ('i2c-not-open-drain',
             '&gpio_i2c0 { sda-gpios = <&pio 7 14 GPIO_ACTIVE_HIGH>; };',
             'Software I2C SDA must remain PH14 open-drain'),
            ('twi3-speed', '&i2c3 { clock-frequency = <400000>; };',
             'TWI3 source clock speed changed'),
        )
        for suffix, change, message in changes:
            with self.subTest(case=suffix):
                dtb = self.compile(change, suffix)
                with self.assertRaisesRegex(AssertionError, message):
                    CHECKER['check'](dtb)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--cpp', default='cpp')
    cli.add_argument('--dtc', default='dtc')
    cli.add_argument('--header-cache', type=Path)
    args = cli.parse_args()
    CompiledBoardFixtures.cpp = args.cpp
    CompiledBoardFixtures.dtc = args.dtc
    CompiledBoardFixtures.cache = args.header_cache
    unittest.main(argv=[__file__], verbosity=2)
