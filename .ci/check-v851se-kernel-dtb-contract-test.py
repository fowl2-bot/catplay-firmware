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
ARTIFACTS = runpy.run_path(str(SCRIPTS / 'check-v851se-kernel-artifacts.py'))
FDT_READER = runpy.run_path(str(SCRIPTS.parent / 'tools/carlinkit-diag/dtb-summary.py'))['parse_dtb']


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

    def test_real_compiled_reserved_memory_and_unplaced_dynamic_pool(self):
        dts = '''
/ {
    reserved-memory {
        #address-cells = <1>;
        #size-cells = <1>;
        ranges;
        firmware@42000000 { reg = <0x42000000 0x100000>; no-map; };
        dynamic-pool { size = <0x400000>; alignment = <0x200000>; reusable; };
    };
};
'''
        dtb = self.compile(dts, 'reserved-ram-fdt')
        CHECKER['check'](dtb)
        regions, dynamic = ARTIFACTS['fdt_reserved_memory_regions'](FDT_READER(dtb.read_bytes()))
        self.assertEqual((('reserved-memory:firmware@42000000:0',
                           0x42000000, 0x42100000),), regions)
        self.assertEqual(1, dynamic)
        self.assertTrue(ARTIFACTS['check_placement'](
            0x40009000, 0x40400000, dtb.stat().st_size, regions))
        # Exercise the full post-BitBake contract with a *synthetic* kernel
        # Image/.config/System.map and a genuinely recompiled public FDT.
        config = self.root / 'synthetic.config'
        raw_image = self.root / 'synthetic.Image'
        map_path = self.root / 'synthetic.System.map'
        config.write_text(''.join(f'CONFIG_{k}={v}\n' for k, v in ARTIFACTS['REQUIRED'].items()))
        raw_image.write_bytes(b'\x01' * 4096)
        map_path.write_text('c0008000 T _text\nc0300000 B __bss_start\n'
                            'c0400000 B __bss_stop\n')
        evidence = ARTIFACTS['check'](config, raw_image, map_path, dtb)
        self.assertEqual(1, evidence['fdt_reserved_memory_fixed_in_ram_count'])
        self.assertEqual(1, evidence['fdt_reserved_memory_dynamic_unplaced_count'])

    def test_compiled_reserved_memory_conflict_detected(self):
        dts = '''
/ {
    reserved-memory {
        #address-cells = <1>;
        #size-cells = <1>;
        ranges;
        firmware@40300000 { reg = <0x40300000 0x100000>; no-map; };
    };
};
'''
        dtb = self.compile(dts, 'overlap-ram-fdt')
        regions, _ = ARTIFACTS['fdt_reserved_memory_regions'](FDT_READER(dtb.read_bytes()))
        with self.assertRaisesRegex(AssertionError, 'overlaps'):
            ARTIFACTS['check_placement'](0x40009000, 0x40400000,
                                          dtb.stat().st_size, regions)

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
