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

    root = at('/')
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
    enabled('/soc/i2c@2502c00')

    phandle_to_node = {ints(p['phandle'])[0]: p for p in nodes.values() if 'phandle' in p}

    def pinctrl(path: str) -> tuple[str, ...]:
        props = enabled(path)
        groups = []
        for phandle in ints(props['pinctrl-0']):
            pin_node = phandle_to_node.get(phandle)
            require(pin_node is not None, f'Missing pinctrl phandle in {path}')
            groups.extend(s.decode('ascii') for s in pin_node['pins'].split(b'\0') if s)
        return tuple(groups)

    require(pinctrl('/soc/i2c@2502c00') == ('PA8', 'PA9'), 'TWI3 wrong pins')
    require(pinctrl('/soc/spi@4025000') == tuple(f'PC{i}' for i in range(6)),
            'SPI0 NAND wrong pinctrl')
    require(pinctrl('/soc/mmc@4021000') == tuple(f'PE{i}' for i in range(6)),
            'SDIO1 pinctrl changed; verify observed PE0-PE4 before live testing')
    require(ints(enabled('/soc/mmc@4021000')['bus-width']) == (4,),
            'SDIO1 bus width changed')
    pio_id = next(ints(p['phandle'])[0] for p in nodes.values()
                  if p.get('compatible', b'').startswith(b'allwinner,sun8i-v853-pinctrl\0'))
    require(ints(enabled('/wifi-pwrseq')['reset-gpios'])[:3] == (pio_id, 0, 11),
            'Wi-Fi PA11 reset GPIO lost')
    require(ints(enabled('/regulator-vcc-wifi')['gpio'])[:3] == (pio_id, 4, 9),
            'Wi-Fi PE9 chip enable GPIO lost')

    require(pinctrl('/soc/serial@2500800') ==
            ('PE10', 'PE11', 'PE12', 'PE13'), 'UART2 pinctrl changed')
    bt = enabled('/soc/serial@2500800/bluetooth')
    require(text(bt['compatible']) == 'aic,aic-bt', 'AIC serdev binding lost')
    require(ints(bt['max-speed']) == (115200,), 'AIC HCI UART speed changed')
    require('uart-has-rtscts' in bt, 'AIC UART hardware flow control missing')

    usb = enabled('/soc/usb@4100000')
    require(text(usb['dr_mode']) == 'peripheral', 'CarPlay gadget needs peripheral USB')
    require(text(usb['compatible']) == 'allwinner,sun8i-a33-musb',
            'MUSB compatible changed')
    print(f'V851SE compiled DTB invariants: PASS ({dtb.stat().st_size} bytes; no hardware proof)')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dtb', type=Path, help='CatPlay-built public v851se-yunlian.dtb')
    check(parser.parse_args().dtb)
