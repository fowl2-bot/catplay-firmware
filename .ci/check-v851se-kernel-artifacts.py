#!/usr/bin/env python3
"""Fail-closed V851SE *actual* kernel/DT build evidence inspection.

Run on nonprivate Yocto `virtual/kernel v851s3-dtb` build outputs. Reuses
check-v851se-kernel-dtb.py to inspect the compiled board FDT. A pass proves
that these files satisfy a narrow build contract, NOT that the image boots,
fits alongside a real FIT/initrd, has working peripherals or is flash-safe.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
from pathlib import Path
import re

BASE = 0x40000000
SIZE = 0x04000000
ENTRY = 0x40008000
FDT_LOAD = 0x43000000
END = BASE + SIZE

REQUIRED = {
    'ARCH_SUNXI': 'y',
    'I2C_GPIO': 'y',
    'I2C_MV64XXX': 'y',
    'MMC': 'y',
    'MMC_SUNXI': 'y',
    'PWRSEQ_SIMPLE': 'y',
    'REGULATOR_FIXED_VOLTAGE': 'y',
    'CFG80211': 'y',
    'BT_HCIUART': 'm',
    'BT_HCIUART_AIC': 'y',
    'BT_HCIUART_SERDEV': 'y',
    'BT_HCIUART_H4': 'y',
    'SPI_SUN6I': 'y',
    'MTD_SPI_NAND': 'y',
    'MTD_UBI': 'y',
    'USB_MUSB_HDRC': 'y',
    'USB_MUSB_SUNXI': 'y',
    'USB_GADGET': 'y',
    'USB_CONFIGFS': 'y',
    'USB_CONFIGFS_ACM': 'y',
    'USB_CONFIGFS_NCM': 'y',
    'USB_F_ACM': 'y',
    'USB_F_NCM': 'y',
    'USB_ROLE_SWITCH': 'y',
    'USB_PHY': 'y',
    'PHY_SUN4I_USB': 'y',
    'USB_MUSB_DUAL_ROLE': 'y',
    'CONFIGFS_FS': 'y',
    'DMA_SUN6I': 'y',
    'CMA': 'y',
    'CMA_SIZE_SEL_MBYTES': 'y',
    'CMA_SIZE_MBYTES': '16',
    'CRYPTO_DEV_SUN8I_CE': 'y',
    'CRYPTO_DEV_SUN8I_CE_TRNG': 'y',
    'CRYPTO_AES': 'y',
    'CRYPTO_CTR': 'y',
    'CRYPTO_USER_API_SKCIPHER': 'y',
}


def require(condition: bool, detail: str) -> None:
    if not condition:
        raise AssertionError(detail)


def check_config(source: str) -> None:
    found: dict[str, str | None] = {}
    for line in source.splitlines():
        enabled = re.fullmatch(r'(CONFIG_[A-Z0-9_]+)=(.+)', line)
        disabled = re.fullmatch(r'# (CONFIG_[A-Z0-9_]+) is not set', line)
        if enabled or disabled:
            name = (enabled or disabled).group(1).removeprefix('CONFIG_')
            require(name not in found, f'duplicate CONFIG_{name} in resolved .config')
            found[name] = enabled.group(2) if enabled else None
    for name, expected in REQUIRED.items():
        require(found.get(name) == expected,
                f'resolved CONFIG_{name} is {found.get(name)!r}, expected {expected!r}')
    require(found.get('USB_DWC2') != 'y',
            'Board expects the MUSB USB controller, not DWC2')


def mapped_symbols(source: str) -> dict[str, int]:
    result = {}
    for line in source.splitlines():
        match = re.fullmatch(r'([0-9a-fA-F]{8,16})\s+[a-zA-Z]\s+([\w.$]+)', line)
        if match and match.group(2) in ('_text', '_stext', '__bss_start', '__bss_stop', '__bss_end', '_end'):
            name = match.group(2)
            require(name not in result, f'duplicate kernel symbol {name}')
            result[name] = int(match.group(1), 16)
    return result


def check_image(image: Path, map_text: str) -> tuple[int, int, int]:
    require(image.is_file() and image.stat().st_size > 0, 'Missing/empty uncompressed ARM Image')
    with image.open('rb') as f:
        magic = f.read(4)
    require(magic != b'\x7fELF' and not magic.startswith(b'\x1f\x8b\x08')
            and magic != b'\xd0\x0d\xfe\xed',
            'Expected raw ARM Image, not ELF, gzip or FIT/FDT')
    symbols = mapped_symbols(map_text)
    image_text = symbols.get('_text', symbols.get('_stext'))
    bss_start = symbols.get('__bss_start')
    bss_stop = symbols.get('__bss_stop', symbols.get('__bss_end'))
    mapped_end = symbols.get('_end', bss_stop)
    require(image_text is not None and bss_start is not None and bss_stop is not None,
            'System.map needs _text (or _stext), __bss_start and __bss_stop (or __bss_end)')
    require(image_text <= bss_start <= bss_stop <= mapped_end,
            'System.map section symbols are not in expected ARM link order')
    require(mapped_end - image_text < SIZE,
            'Kernel linked image plus BSS exceeds physical 64 MiB DRAM')
    image_end = ENTRY + image.stat().st_size
    mapped_bss_end = ENTRY + (bss_stop - image_text)
    mapped_kernel_end = ENTRY + (mapped_end - image_text)
    footprint_end = max(image_end, mapped_bss_end, mapped_kernel_end)
    require(ENTRY >= BASE and footprint_end <= FDT_LOAD,
            f'Kernel Image/BSS crosses provisional FDT address: end {footprint_end:#x}, DTB {FDT_LOAD:#x}')
    return image_end, mapped_bss_end, footprint_end


def check(config: Path, image: Path, system_map: Path, dtb: Path,
          dtb_validator=None) -> dict[str, int | str]:
    for path in (config, image, system_map, dtb):
        require(path.is_file(), f'Missing required kernel/board build artifact: {path}')
    check_config(config.read_text())
    image_end, bss_end, footprint_end = check_image(image, system_map.read_text())
    require(dtb.stat().st_size > 0 and FDT_LOAD + dtb.stat().st_size <= END,
            f'Compiled board DTB does not fit inside 64 MiB RAM at {FDT_LOAD:#x}')
    if dtb_validator is None:
        module_path = Path(__file__).with_name('check-v851se-kernel-dtb.py')
        spec = importlib.util.spec_from_file_location('v851se_compiled_dtb', module_path)
        require(spec is not None and spec.loader is not None, 'Cannot load compiled board DTB validator')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        dtb_validator = module.check
    dtb_validator(dtb)
    return {
        'image_bytes': image.stat().st_size,
        'image_end': f'{image_end:#x}',
        'bss_end': f'{bss_end:#x}',
        'footprint_end': f'{footprint_end:#x}',
        'fdt_load': f'{FDT_LOAD:#x}',
        'dtb_bytes': dtb.stat().st_size,
        'image_sha256': hashlib.sha256(image.read_bytes()).hexdigest(),
        'dtb_sha256': hashlib.sha256(dtb.read_bytes()).hexdigest(),
    }


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('config', 'image', 'system-map', 'dtb'):
        cli.add_argument('--' + name, type=Path, required=True)
    args = cli.parse_args()
    for name, value in check(args.config, args.image, args.system_map, args.dtb).items():
        print(f'{name}={value}')
    print('V851SE real kernel/DT artifact contract: PASS (build-only, not a boot test)')
