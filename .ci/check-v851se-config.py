#!/usr/bin/env python3
"""Check the F35SQA001G 64 MiB V851SE build configuration before BitBake.

These are consistency checks, NOT boot, recovery, flash or driver validation.
Geometry matches the confirmed FORESEE F35SQA001G SPI-NAND (JEDEC cd:71:71):
2048 B pages, 64 B OOB, 64 pages / 128 KiB eraseblocks, 1024 blocks (128 MiB).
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

EXPECTED_PARTITIONS = (
    ("boot0", 0x00000000, 0x00100000),
    ("uboot", 0x00100000, 0x00300000),
    ("secure_storage", 0x00400000, 0x00100000),
    ("fit_a", 0x00500000, 0x01000000),
    ("fit_b", 0x01500000, 0x01000000),
    ("persist", 0x02500000, 0x05b00000),
)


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
        # FORESEE F35SQA001G (JEDEC cd:71:71)
        "SPL_SUNXI_SPI_NAND_MFR": 0xcd,
        "SPL_SUNXI_SPI_NAND_DEVID": 0x71,
        "SPL_SUNXI_SPI_NAND_DEVID2": 0x71,
        "SPL_SUNXI_SPI_NAND_PAGE_SIZE": 2048,
        "SPL_SUNXI_SPI_NAND_OOB_SIZE": 64,
        "SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK": 64,
        "SPL_SUNXI_SPI_NAND_PAGE_COUNT": 65536,
        "SPL_SUNXI_SPI_NAND_CLOCK_HZ": 24000000,
        "SPL_SUNXI_SPI_NAND_FIRST_BLOCK": 8,
        "SPL_SUNXI_SPI_NAND_BLOCK_COUNT": 24,
        "SPL_SUNXI_SPI_NAND_ECC_MASK": 0x20,
        "SPL_SUNXI_SPI_NAND_ECC_UNCORRECTABLE": 0x20,
        "SUNXI_AB_BOOT_SLOT_MAX_SIZE": 0x1000000,
    }
    for key, value in expected.items():
        require(number(values, key) == value, f"Unexpected CONFIG_{key}")
    require(values["CONFIG_SUNXI_DRAM_TYPE_DDR2"] == "y", "Stock DDR2 setting lost")
    require(values["CONFIG_SUNXI_AB_FIT_BOOT"] == "y", "C A/B FIT slot fallback helper disabled")
    require(values["CONFIG_BOOTCOMMAND"] == '"catplay_ab_boot"', "BOOTCOMMAND must invoke catplay_ab_boot")
    require(values["CONFIG_DEFAULT_DEVICE_TREE"] == '"sun8i-v851s-yunlian"',
            "Bootloader is not selecting the distinct V851SE board DT")

    for name in ("TEXT_BASE", "SPL_STACK_R_ADDR", "SPL_BSS_START_ADDR"):
        ptr = number(values, name)
        require(BASE <= ptr < END, f"{name} outside 64 MiB DRAM: {ptr:#x}")
    require(number(values, "SPL_BSS_START_ADDR") + number(values, "SPL_BSS_MAX_SIZE") <= END,
            "SPL BSS exceeds 64 MiB RAM")

    page = number(values, "SPL_SUNXI_SPI_NAND_PAGE_SIZE")
    erase = page * number(values, "SPL_SUNXI_SPI_NAND_PAGES_PER_BLOCK")
    require(erase == 0x20000, "F35SQA001G eraseblock must be 128 KiB")
    require(page * number(values, "SPL_SUNXI_SPI_NAND_PAGE_COUNT") == 128 * 1024 * 1024,
            "F35SQA001G total size must be 128 MiB")

    first = number(values, "SPL_SUNXI_SPI_NAND_FIRST_BLOCK")
    count = number(values, "SPL_SUNXI_SPI_NAND_BLOCK_COUNT")
    require(first * erase == 0x100000 and count * erase == 0x300000,
            "SPL uboot read window must match [0x100000, 0x400000) and never overlap secure_storage")

    for path in (UBOOT_DTS, LINUX_DTS):
        dts = path.read_text()
        require(re.search(r"reg\s*=\s*<0x40000000\s+0x04000000>", dts) is not None,
                f"Wrong 64 MiB memory node in {path}")
        require("flash@0" in dts and "spi-nand" in dts, f"NAND not defined in {path}")
        positions = []
        for label, offset, size in EXPECTED_PARTITIONS:
            require(f'label = "{label}";' in dts,
                    f"F35SQA001G partition missing from {path}: {label}")
            require(f"reg = <0x{offset:08x} 0x{size:08x}>;" in dts,
                    f"F35SQA001G partition offset/size drifted in {path}: {label}")
            positions.append(dts.index(f'label = "{label}";'))
        require(positions == sorted(positions),
                f"MTD partition order changed in {path}")

    linux_dts = LINUX_DTS.read_text()
    require('require conf/system/include/c2a/machine-boot/fit-erofs.conf' in machine.splitlines(),
            "V851SE bundle must build self-contained FIT (kernel+DTB+EROFS) for fit_a/fit_b slots")
    require('require conf/system/include/c2a/persist/ubifs.conf' in machine.splitlines(),
            "V851SE persistence must select UBI for image validation")
    require('C2A_APPEND = "console=ttyS0,115200 root=/dev/initrd rootfstype=erofs ro"' in machine.splitlines() and
            'C2A_BOOTARGS = "${C2A_APPEND}"' in machine.splitlines(),
            "Yunlian must boot EROFS from /dev/initrd (never mtd2/secure_storage)")
    uart0 = dts_node(linux_dts, 'uart0')
    require('status = "okay";' in uart0 and 'pinctrl-0 = <&uart0_ph9_pins>;' in uart0,
            "UART0 console (serial0/ttyS0) must be enabled on PH9/PH10")
    uart2 = dts_node(linux_dts, 'uart2')
    require('status = "okay";' in uart2,
            "BT UART2 must stay enabled (serdev owns it, not the console)")
    require(re.search(r'&uart2\s*\{.*?compatible = "aic,aic-bt";', linux_dts, re.S) is not None,
            "UART2 must remain the AIC Bluetooth serdev UART")
    require('MKUBIFS_ARGS = "-m 2048 -e 126976 -c 728 -x zlib"' in machine.splitlines() and
            'UBINIZE_ARGS = "-m 2048 -p 131072 -s 2048"' in machine.splitlines(),
            "Persist UBI geometry must match F35SQA001G 2048 B page / 128 KiB PEB geometry")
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
    require('gpio_i2c0: i2c-gpio' in linux_dts,
            "Missing distinct stock-compatible GPIO I2C bus")
    require('i2c0 = &gpio_i2c0;' in linux_dts,
            "GPIO I2C adapter number must be stable for MFi investigation")
    require('FIT_CONF_DEFAULT_DTB = "v851se-yunlian.dtb"' in machine,
            "Machine not selecting experimental kernel DT")
    require('UBOOT_DTB_LOADADDRESS = "0x43000000"' in machine,
            "DTB load address not the reviewed 64 MiB candidate")
    require(number(config(REFERENCE), "SUNXI_MINIMUM_DRAM_MB") == 128,
            "Reference V851S3 bootloader config unexpectedly modified")

    print("V851SE F35SQA001G configuration consistency checks: PASS (offline only; NOT flash-tested)")


if __name__ == "__main__":
    check()
