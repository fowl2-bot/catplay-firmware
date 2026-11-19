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
BASELINE = runpy.run_path(str(SCRIPTS / 'check-v851se-kernel-dtb-baseline.py'))['compare']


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

    def compile(self, extra: str, suffix: str, bootargs: str | None = None,
                old_warning_fixture: bool = False):
        src = self.root / f'{suffix}.dts'
        dtb = self.root / f'{suffix}.dtb'
        src.write_text(self.source + '\n' + extra + '\n')
        try:
            COMPILER['compile_dtb'](src, self.headers, dtb, self.cpp, self.dtc,
                                    yocto_dtc=True, bootargs=bootargs)
        except AssertionError as exc:
            # An *old* source fixture without the two interrupt-provider
            # fixes necessarily generates exactly these two DTC warnings.
            # Treat warnings as errors everywhere else, including production.
            if not old_warning_fixture or str(exc).count('Warning (interrupt_provider)') != 2 or not dtb.is_file():
                raise
        return dtb

    def test_current_compiled_board(self):
        CHECKER['check'](self.compile('', 'current'))

    def test_build_bootargs_macro_preserved(self):
        commandline = 'root=/dev/initrd rootfstype=erofs rw quiet'
        candidate = self.compile('', 'with-real-build-bootargs', bootargs=commandline)
        chosen = FDT_READER(candidate.read_bytes())['/chosen']
        self.assertEqual(commandline.encode() + b'\0', chosen['bootargs'])
        CHECKER['check'](candidate)

    def test_bootargs_validation_blocks_cpp_injection(self):
        for bad in ('\n#undef CONFIG_ARM', 'bad\0args', 'x' * 4097):
            with self.subTest(bad=repr(bad)[:50]):
                with self.assertRaisesRegex(AssertionError, 'Invalid C2A_BOOTARGS'):
                    self.compile('', 'invalid-bootargs', bootargs=bad)

    def test_previous_build_diff_is_only_expected_fixes(self):
        # No old compiled DTB in Git. This fixture models an older public
        # Yocto DTB, reversing the five known corrections from a real DTC
        # candidate. The external old Yocto FDT is validated separately.
        old_dts = '''
&dcxo { /delete-property/ clock-frequency; };
&gic { /delete-property/ #address-cells; };
&pio { /delete-property/ #address-cells; };
&spi0 { /delete-property/ allwinner,sample-delay; /delete-property/ allwinner,sample-mode; };
'''
        old = self.compile(old_dts, 'prior-board',
                           bootargs='root=/dev/initrd rootfstype=erofs rw quiet',
                           old_warning_fixture=True)
        current = self.compile('', 'current-board')
        report = BASELINE(old.read_bytes(), current.read_bytes(),
                          expected_bootargs='root=/dev/initrd rootfstype=erofs rw quiet')
        self.assertEqual(6, len(report['allowed_property_changes']))
        self.assertTrue(report['not_flashable'])
        # The regenerated FDT must be rejected if an unrelated pin/GPIO
        # contract changes, even when it still parses as a well-formed FDT.
        altered = self.compile('&reg_vcc_wifi { gpio = <&pio 4 10 0>; };', 'altered-board')
        with self.assertRaisesRegex(AssertionError, 'Unexpected compiled DTB property'):
            BASELINE(old.read_bytes(), altered.read_bytes(),
                     expected_bootargs='root=/dev/initrd rootfstype=erofs rw quiet')

    def test_real_compiled_reserved_memory_and_unplaced_dynamic_pool(self):
        dts = '''
/ {
    reserved-memory {
        #address-cells = <1>;
        #size-cells = <1>;
        ranges;
        firmware@42000000 { reg = <0x42000000 0x100000>; no-map; };
        dynamic-pool { size = <0x400000>; alignment = <0x200000>; alloc-ranges = <0x41000000 0x500000>; reusable; };
    };
};
'''
        dtb = self.compile(dts, 'reserved-ram-fdt')
        CHECKER['check'](dtb)
        regions, dynamic, requested = ARTIFACTS['fdt_reserved_memory_regions'](FDT_READER(dtb.read_bytes()))
        self.assertEqual((('reserved-memory:firmware@42000000:0',
                           0x42000000, 0x42100000),), regions)
        self.assertEqual(1, dynamic)
        self.assertEqual(0x400000, requested)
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
        self.assertEqual(0x400000, evidence['fdt_reserved_memory_dynamic_requested_bytes_unplaced'])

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
        regions, _, _ = ARTIFACTS['fdt_reserved_memory_regions'](FDT_READER(dtb.read_bytes()))
        with self.assertRaisesRegex(AssertionError, 'overlaps'):
            ARTIFACTS['check_placement'](0x40009000, 0x40400000,
                                          dtb.stat().st_size, regions)

    def test_compiled_dynamic_reserved_memory_impossible_window_rejected(self):
        source = '''
/ {
    reserved-memory {
        #address-cells = <1>;
        #size-cells = <1>;
        ranges;
        dynamic-pool { size = <0x300000>; alignment = <0x200000>;
                       alloc-ranges = <0x41100000 0x200000>; };
    };
};
'''
        dtb = self.compile(source, 'dynamic-pool-no-placement')
        CHECKER['check'](dtb)  # peripheral DTS itself remains valid
        with self.assertRaisesRegex(AssertionError, 'cannot fit'):
            ARTIFACTS['fdt_reserved_memory_regions'](FDT_READER(dtb.read_bytes()))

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
            ('usb-host-ehci-compatible', '&ehci0 { compatible = "generic-missing"; };',
             'MUSB role-switch generic-ehci host child compatible missing'),
            ('usb-host-ohci-missing-clocks', '&ohci0 { /delete-property/ clocks; };',
             'MUSB role-switch generic-ohci host clocks/resets/IRQ missing'),
            ('usb-host-ohci-disabled', '&ohci0 { status = "disabled"; };',
             '/soc/usb@4100000/usb@4101400 disabled'),
            ('usb-host-ehci-wrong-phy', '&ehci0 { phys = <&usbphy 1>; };',
             'MUSB role-switch generic-ehci child is not linked to PHY0'),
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
