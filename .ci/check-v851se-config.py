#!/usr/bin/env python3
"""Check the experimental 64 MiB V851SE build configuration before BitBake.

These are consistency checks, NOT boot, recovery, flash or driver validation.
The DRAM/board values are from the private stock FDT; NAND values below
are unverified *raw SPI-NAND placeholders* inferred from MTD virtual geometry.
Passing this check cannot validate the physical chip, its ID, ECC or boot scan.
No private FDT bytes are required by CI.
"""
from __future__ import annotations

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
MACHINE = ROOT / "meta-sunxi/conf/machine/v851se-yunlian.conf"
UBOOT = ROOT / "meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig"
UBOOT_DTS = ROOT / "meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/sun8i-v851s-yunlian.dts"
LINUX_DTS = ROOT / "meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts"
REFERENCE = ROOT / "meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851s_defconfig"

BASE = 0x40000000
SIZE = 0x04000000
END = BASE + SIZE


def config(path: Path) -> dict[str, str]:
    result = {}
    for line in path.read_text().splitlines():
        if line.startswith("CONFIG_") and "=" in line:
            key, value = line.split("=", 1)
            if key in result:
                raise ValueError(f"duplicate key {key} in {path}")
            result[key] = value
    return result


def require(condition: bool, explanation: str) -> None:
    if not condition:
        raise AssertionError(explanation)


def number(values: dict[str, str], name: str) -> int:
    return int(values[f"CONFIG_{name}"], 0)


def dts_node(source: str, name: str) -> str:
    source = re.sub(r'/\*.*?\*/|//[^\n]*', '', source, flags=re.S)
    match = re.search(rf'&{re.escape(name)}\s*\{{(.*?)\n\}};', source, re.S)
    require(match is not None, f"Linux DT node &{name} missing")
    return match.group(1)


def check() -> None:
    machine = MACHINE.read_text()
    values = config(UBOOT)
    expected = {
        "SUNXI_MINIMUM_DRAM_MB": 64,
        "DRAM_CLK": 533,
        "DRAM_ZQ": 0x7B7BF9,
        "DRAM_SUNXI_ODT_EN": 0,
        "DRAM_SUNXI_PARA1": 0xD2,
        "DRAM_SUNXI_PARA2": 0,
        "DRAM_SUNXI_MR0": 0xE73,
        "DRAM_SUNXI_MR1": 2,
        "DRAM_SUNXI_MR2": 0,
        "DRAM_SUNXI_TPR0": 0x471992,
        "DRAM_SUNXI_TPR1": 0x131A10C,
        "DRAM_SUNXI_TPR2": 0x57041,
        "DRAM_SUNXI_TPR3": 0xB4787896,
        "DRAM_SUNXI_TPR4": 0,
        "DRAM_SUNXI_TPR7": 0x1621121E,
        "DRAM_SUNXI_TPR11": 0x22,
        "DRAM_SUNXI_TPR12": 0x77,
        "DRAM_SUNXI_TPR13": 0x34000100,
        # WARNING: these raw SPI NAND fields are only MTD-derived placeholders.
        # TinyVision may translate physical 2 KiB/64 B/128 KiB to virtual 4 KiB/128 B/256 KiB.
        "SPL_SUNXI_SPI_NAND_MFR": 0xd8,
        "SPL_SUNXI_SPI_NAND_DEVID": 0x81,
        "SPL_SUNXI_SPI_NAND_PAGE_SIZE": 4096,
        "SPL_SUNXI_SPI_NAND_OOB_SIZE": 128,
        "SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK": 64,
        "SPL_SUNXI_SPI_NAND_PAGE_COUNT": 32768,
        "SPL_SUNXI_SPI_NAND_SAMPLE_MODE": 1,
        "SPL_SUNXI_SPI_NAND_SAMPLE_DELAY": 27,
        "SPL_SUNXI_SPI_NAND_FIRST_BLOCK": 4,
        "SPL_SUNXI_SPI_NAND_BLOCK_COUNT": 32,
    }
    for key, value in expected.items():
        require(number(values, key) == value, f"Unexpected CONFIG_{key}")
    require(values["CONFIG_SUNXI_DRAM_TYPE_DDR2"] == "y", "Stock DDR2 setting lost")
    require(
        values["CONFIG_DEFAULT_DEVICE_TREE"] == '"sun8i-v851s-yunlian"',
        "Bootloader is not selecting the distinct V851SE board DT",
    )

    for name in ("TEXT_BASE", "SPL_STACK_R_ADDR", "SPL_BSS_START_ADDR"):
        ptr = number(values, name)
        require(BASE <= ptr < END, f"{name} outside 64 MiB DRAM: {ptr:#x}")
    require(number(values, "SPL_BSS_START_ADDR") + number(values, "SPL_BSS_MAX_SIZE") <= END,
            "SPL BSS exceeds 64 MiB RAM")

    page = number(values, "SPL_SUNXI_SPI_NAND_PAGE_SIZE")
    erase = page * number(values, "SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK")
    require(erase == 0x40000, "MTD-derived NAND placeholder changed; physical geometry remains unverified")
    require(page * number(values, "SPL_SUNXI_SPI_NAND_PAGE_COUNT") == 128 * 1024 * 1024,
            "MTD-derived NAND placeholder total changed; physical geometry remains unverified")

    first = number(values, "SPL_SUNXI_SPI_NAND_FIRST_BLOCK")
    count = number(values, "SPL_SUNXI_SPI_NAND_BLOCK_COUNT")
    require(first * erase == 0x100000 and count * erase == 0x800000,
            "MTD-derived U-Boot scan placeholders changed; NOT physical boot scan proof")

    for path in (UBOOT_DTS, LINUX_DTS):
        dts = path.read_text()
        require(re.search(r"reg\s*=\s*<0x40000000\s+0x04000000>", dts) is not None,
                f"Wrong 64 MiB memory node in {path}")
        require("flash@0" in dts and "spi-nand" in dts, f"NAND not defined in {path}")
    require("partition@" not in UBOOT_DTS.read_text(),
            "U-Boot DT must stay partition-free; the SPL raw reader owns the FIT window")
    linux_dts = LINUX_DTS.read_text()
    for label, offset, size in (("boot0", 0x00000000, 0x00100000),
                                ("uboot", 0x00100000, 0x00800000),
                                ("rootfs", 0x00900000, 0x01000000),
                                ("persist", 0x01900000, 0x02000000)):
        require(f'label = "{label}";' in linux_dts,
                f"Candidate NAND partition missing from Linux DT: {label}")
        require(f"reg = <0x{offset:08x} 0x{size:08x}>;" in linux_dts,
                f"Candidate NAND partition offset/size drifted: {label}")
    require(linux_dts.index('label = "boot0";') < linux_dts.index('label = "uboot";')
            < linux_dts.index('label = "rootfs";') < linux_dts.index('label = "persist";'),
            "MTD partition order (and therefore mtdblock_bbt_ro numbering) changed")

    require('require conf/system/include/c2a/machine-boot/fit-erofs-light.conf' in machine.splitlines(),
            "V851SE bundle must build FIT+standalone EROFS, not an absent cpio.gz")
    require('require conf/system/include/c2a/persist/ubifs.conf' in machine.splitlines(),
            "V851SE persistence must select UBI for image validation")
    require('INITRAMFS_IMAGE = ""' in (ROOT / 'meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs-light.conf').read_text(),
            "V851SE light FIT policy must not package a ramdisk")
    require('C2A_APPEND = "console=ttyS0,115200 root=/dev/mtdblock_bbt_ro2 rootfstype=erofs ro"' in machine.splitlines() and
            'C2A_BOOTARGS = "${C2A_APPEND}"' in machine.splitlines(),
            "Yunlian must name the defined EROFS rootfs partition explicitly")
    uart0 = dts_node(linux_dts, 'uart0')
    require('status = "okay";' in uart0 and 'pinctrl-0 = <&uart0_ph9_pins>;' in uart0,
            "UART0 console (serial0/ttyS0) must be enabled on PH9/PH10")
    uart2 = dts_node(linux_dts, 'uart2')
    require('status = "okay";' in uart2,
            "BT UART2 must stay enabled (serdev owns it, not the console)")
    require(re.search(r'&uart2\s*\{.*?compatible = "aic,aic-bt";', linux_dts, re.S) is not None,
            "UART2 must remain the AIC Bluetooth serdev UART")
    require('MKUBIFS_ARGS = "-m 4096 -e 253952 -c 128 -x zlib"' in machine.splitlines() and
            'UBINIZE_ARGS = "-m 4096 -p 262144 -s 4096"' in machine.splitlines(),
            "Persist UBI geometry must match the 256 KiB MTD erase geometry")
    require('RDEPENDS:packagegroup-core-c2a:append = " wpa-supplicant"' in machine.splitlines(),
            "The P2P boot path execs wpa_supplicant, which shared.conf removes")
    require(not any('include/v851s3/flash-nand.conf' in line or 'include/v851s3/bundle/main.conf' in line
                    for line in machine.splitlines()),
            "Must not import reference PCB NAND flash/bundle offsets")
    require('C2A_V851_UBOOT_DEFCONFIG = "v851se_yunlian_defconfig"' in machine,
            "Machine not selecting experimental U-Boot config")
    require('MACHINEOVERRIDES = "v851:v851s:allwinner:armv7ve:v851se:${MACHINE}"' in machine.splitlines(),
            "Machine must retain Cortex-A7 armv7ve for Rust while excluding V851S3 PCB overrides")
    require('C2A_KERNEL_EXTRA_CONFIG[CONFIG_I2C_GPIO] = "y"' in machine,
            "V851SE must enable software I2C separately from hardware TWI3")
    require('gpio_i2c0: i2c-gpio' in LINUX_DTS.read_text(),
            "Missing distinct stock-compatible GPIO I2C bus")
    require('i2c0 = &gpio_i2c0;' in LINUX_DTS.read_text(),
            "GPIO I2C adapter number must be stable for MFi investigation")
    require('FIT_CONF_DEFAULT_DTB = "v851se-yunlian.dtb"' in machine,
            "Machine not selecting experimental kernel DT")
    require('UBOOT_DTB_LOADADDRESS = "0x43000000"' in machine,
            "DTB load address not the reviewed 64 MiB candidate")
    require(not any(line.lstrip().startswith("require ") and "flash-nand.conf" in line
                    for line in machine.splitlines()),
            "Unsafe inherited reference NAND flash recipe")
    require(number(config(REFERENCE), "SUNXI_MINIMUM_DRAM_MB") == 128,
            "Reference V851S3 bootloader config unexpectedly modified")

    print("V851SE configuration consistency checks: PASS (build-only; raw NAND ID/geometry/scan are UNVERIFIED placeholders; NOT flash-safe)")


if __name__ == "__main__":
    check()
