#!/usr/bin/env python3
"""Validate the *compiled* public V851SE experimental DTB, without a device.

Call after `bitbake v851s3-dtb`; do not supply the private stock DTB.
Reuses the existing bounded FDT parser; no new DT library or private data.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import runpy
import struct

ROOT = Path(__file__).resolve().parents[1]
DTB_PARSER = ROOT / 'tools/carlinkit-diag/dtb-summary.py'


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def ints(value: bytes) -> tuple[int, ...]:
    require(len(value) % 4 == 0, 'Invalid DT integer cell count')
    return struct.unpack('>' + 'I' * (len(value) // 4), value)


def text(value: bytes) -> str:
    return value.rstrip(b'\0').decode('utf-8')


def check(dtb: Path) -> None:
    parse_dtb = runpy.run_path(str(DTB_PARSER))['parse_dtb']
    nodes = parse_dtb(dtb.read_bytes())

    def at(path: str) -> dict[str, bytes]:
        require(path in nodes, f'Compiled DTB missing {path}')
        return nodes[path]

    def enabled(path: str) -> dict[str, bytes]:
        props = at(path)
        require(text(props.get('status', b'okay')) == 'okay', f'{path} disabled')
        return props

    # The V853 common .dtsi supplies no clock-frequency for the fixed osc24M.
    # DTC compiles that omission silently; fixed-clock will not probe without it.
    dcxo = enabled('/dcxo-clk')
    require(text(dcxo['compatible']) == 'fixed-clock' and
            ints(dcxo.get('clock-frequency', b'')) == (24000000,),
            'Missing/incorrect 24 MHz fixed-clock frequency on V851SE')

    root = at('/')
    require(ints(at('/soc/pinctrl@2000000')['#address-cells']) == (0,),
            'Pinctrl interrupt provider must not require child address cells')
    require(ints(at('/soc/interrupt-controller@3021000')['#address-cells']) == (0,),
            'GIC interrupt provider must not require child address cells')
    require(b'catplay,v851se-yunlian\0' in root.get('compatible', b''),
            'Not the experimental Yunlian DTB')
    require(ints(at('/memory@40000000')['reg']) == (0x40000000, 0x04000000),
            'Wrong 64 MiB physical RAM description')

    spi = enabled('/soc/spi@4025000')
    require(ints(spi['allwinner,sample-mode']) == (1,), 'Wrong SPI0 sample mode')
    require(ints(spi['allwinner,sample-delay']) == (27,), 'Wrong SPI0 delay')
    nand_path = '/soc/spi@4025000/flash@0'
    nand = enabled(nand_path)
    require(text(nand['compatible']) == 'spi-nand', 'Wrong NAND compatible')
    require(not any(p.startswith(nand_path + '/') for p in nodes),
            'Do not encode guessed NAND partitions in this experimental DT')
    require(text(at('/soc/spif@4f00000')['status']) == 'disabled',
            'SPIF must stay off when stock SPI0 is used')

    aliases = at('/aliases')
    require(text(aliases['i2c0']) == '/i2c-gpio', 'GPIO-I2C alias mismatch')
    require(text(aliases['i2c3']) == '/soc/i2c@2502c00', 'TWI3 alias mismatch')
    gpio = enabled('/i2c-gpio')
    require(text(gpio['compatible']) == 'i2c-gpio', 'GPIO-I2C controller missing')
    twi3 = enabled('/soc/i2c@2502c00')
    require(ints(twi3['clock-frequency']) == (100000,),
            'TWI3 source clock speed changed from observed 100 kHz')
    require(ints(gpio['i2c-gpio,delay-us']) == (5,),
            'PH13/PH14 software I2C delay setting changed')

    phandle_to_node = {ints(p['phandle'])[0]: p for p in nodes.values() if 'phandle' in p}

    def pinctrl(path: str, expected_function: str, expected_mux: int) -> tuple[str, ...]:
        props = enabled(path)
        groups = []
        for phandle in ints(props['pinctrl-0']):
            pin_node = phandle_to_node.get(phandle)
            require(pin_node is not None, f'Missing pinctrl phandle in {path}')
            require(text(pin_node.get('function', b'')) == expected_function,
                    f'Wrong pinctrl function in {path}; expected {expected_function}')
            require(ints(pin_node.get('allwinner,pinmux', b'')) == (expected_mux,),
                    f'Wrong pinctrl mux in {path}; expected {expected_mux}')
            groups.extend(s.decode('ascii') for s in pin_node['pins'].split(b'\0') if s)
        return tuple(groups)

    pio_id = next(ints(p['phandle'])[0] for p in nodes.values()
                  if p.get('compatible', b'').startswith(b'allwinner,sun8i-v853-pinctrl\0'))
    # GPIO_OPEN_DRAIN=6 and GPIO_ACTIVE_HIGH=0 (dt-bindings/gpio/gpio.h).
    require(ints(gpio['sda-gpios']) == (pio_id, 7, 14, 6),
            'Software I2C SDA must remain PH14 open-drain')
    require(ints(gpio['scl-gpios']) == (pio_id, 7, 13, 6),
            'Software I2C SCL must remain PH13 open-drain')

    require(pinctrl('/soc/i2c@2502c00', 'i2c3', 4) == ('PA8', 'PA9'), 'TWI3 wrong pins')
    require(pinctrl('/soc/spi@4025000', 'spi0', 4) == tuple(f'PC{i}' for i in range(6)),
            'SPI0 NAND wrong pinctrl')
    # Public stock-FDT summary confirms PE0..PE4 only. The common V853 DTSI
    # currently also selects PE5; accept (but never assert) that extra pin.
    # A future evidence-backed PE5 removal should not fail this contract.
    mmc_pins = pinctrl('/soc/mmc@4021000', 'sdc1', 6)
    require(mmc_pins in (tuple(f'PE{i}' for i in range(5)),
                         tuple(f'PE{i}' for i in range(6))),
            'SDIO1 must keep observed PE0-PE4; reference PE5 is unverified')
    require(ints(enabled('/soc/mmc@4021000')['bus-width']) == (4,),
            'SDIO1 bus width changed')
    mmc = enabled('/soc/mmc@4021000')
    require(all(field in mmc for field in ('cap-sdio-irq', 'non-removable', 'no-mmc', 'no-sd',
                                           'keep-power-in-suspend', 'ignore-pm-notify')),
            'SDIO1 must remain a non-removable Wi-Fi-only host with IRQ support')
    require(ints(mmc['max-frequency']) == (50000000,), 'SDIO1 frequency bound changed')
    pwrseq = enabled('/wifi-pwrseq')
    regulator = enabled('/regulator-vcc-wifi')
    require(ints(mmc.get('mmc-pwrseq', b'')) == (ints(pwrseq['phandle'])[0],),
            'SDIO1 missing Wi-Fi reset power sequence phandle')
    require(ints(mmc.get('vmmc-supply', b'')) == (ints(regulator['phandle'])[0],),
            'SDIO1 missing Wi-Fi PE9 regulator phandle')
    require(ints(regulator['regulator-min-microvolt']) == (3300000,) and
            ints(regulator['regulator-max-microvolt']) == (3300000,),
            'Wi-Fi supply changed from provisional fixed 3.3 V')
    require('enable-active-high' in regulator, 'Wi-Fi PE9 enable polarity changed')
    require(ints(pwrseq['post-power-on-delay-ms']) == (100,),
            'Wi-Fi power-on settle delay changed')
    require(ints(pwrseq['reset-gpios']) == (pio_id, 0, 11, 1),
            'Wi-Fi PA11 reset GPIO lost')
    require(ints(regulator['gpio']) == (pio_id, 4, 9, 0),
            'Wi-Fi PE9 chip enable GPIO lost')

    require(pinctrl('/soc/serial@2500800', 'uart2', 6) ==
            ('PE10', 'PE11', 'PE12', 'PE13'), 'UART2 pinctrl changed')
    require('uart-has-rtscts' in enabled('/soc/serial@2500800'),
            'UART2 controller RTS/CTS declaration missing')
    bt = enabled('/soc/serial@2500800/bluetooth')
    require(text(bt['compatible']) == 'aic,aic-bt', 'AIC serdev binding lost')
    require(ints(bt['max-speed']) == (115200,), 'AIC HCI UART speed changed')
    require('uart-has-rtscts' in bt, 'AIC UART hardware flow control missing')

    usb = enabled('/soc/usb@4100000')
    require(text(usb['dr_mode']) == 'peripheral', 'CarPlay gadget needs peripheral USB')
    require(text(usb['compatible']) == 'allwinner,sun8i-a33-musb',
            'MUSB compatible changed')
    require('usb-role-switch' in usb, 'USB role-switch DT contract missing')
    phy = enabled('/soc/phy@4100400')
    require(text(phy['compatible']) == 'allwinner,sun8i-v853-usb-phy',
            'Expected V853 USB PHY binding missing')
    require(ints(usb['phys']) == (ints(phy['phandle'])[0], 0),
            'MUSB controller is not linked to USB0 PHY')
    require('clocks' in usb and 'resets' in usb and 'clocks' in phy and 'resets' in phy,
            'USB controller/PHY clock or reset phandles lost')
    # Our pinned sunxi MUSB role-switch implementation switches host mode to
    # *two separately instantiated* generic EHCI/OHCI children. These are
    # part of the compiled V853 DTSI, despite the parent being peripheral at
    # boot. A valid MUSB peripheral cannot prove host switching will work;
    # missing host children would make PHY handoff fail with -ENODEV.
    for child_path, compatible, reg in (
        ('/soc/usb@4100000/usb@4101000', 'generic-ehci', (0x4101000, 0x100)),
        ('/soc/usb@4100000/usb@4101400', 'generic-ohci', (0x4101400, 0x100)),
    ):
        child = enabled(child_path)
        require(text(child.get('compatible', b'')) == compatible,
                f'MUSB role-switch {compatible} host child compatible missing')
        require(ints(child.get('reg', b'')) == reg,
                f'MUSB role-switch {compatible} host register address changed')
        require('clocks' in child and 'resets' in child and 'interrupts' in child,
                f'MUSB role-switch {compatible} host clocks/resets/IRQ missing')
        require(ints(child.get('phys', b'')) == (ints(phy['phandle'])[0], 0),
                f'MUSB role-switch {compatible} child is not linked to PHY0')
    print(f'V851SE compiled DTB invariants: PASS ({dtb.stat().st_size} bytes; no hardware proof)')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dtb', type=Path, help='CatPlay-built public v851se-yunlian.dtb')
    check(parser.parse_args().dtb)
