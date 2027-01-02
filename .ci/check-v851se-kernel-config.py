#!/usr/bin/env python3
"""Offline V851SE Linux/DT source invariants; not a substitute for BitBake.

Only public, source-controlled inputs are read. In particular this checker does
not need the private stock DTB or touch a device. The Linux kernel's *resolved*
.config and final DTB must also be inspected after a real kernel/DT build.
"""
from __future__ import annotations

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
MACHINE = ROOT / 'meta-sunxi/conf/machine/v851se-yunlian.conf'
DEFCONFIG = ROOT / 'meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig'
DTS = ROOT / 'meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts'
DTSI = ROOT / 'meta-sunxi/recipes-kernel/linux-sunxi/files/arch/arm/boot/dts/allwinner/sun8i-v853.dtsi'
KERNEL = ROOT / 'meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb'
ROLE_PATCH = ROOT / 'meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/usb/musb/0003-usb-musb-sunxi-expose-userspace-role-switch.patch'
AIC_PATCH = ROOT / 'meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/bluetooth/0002-bluetooth-add-basic-HCI-driver-for-AIC8800.patch'


def require(test: bool, detail: str) -> None:
    if not test:
        raise AssertionError(detail)


def option(source: str, name: str) -> str | None:
    """Return a Kconfig symbol's value, or None for its explicit 'not set'."""
    set_values = re.findall(rf'^CONFIG_{re.escape(name)}=(\S+)$', source, re.M)
    unset = re.findall(rf'^# CONFIG_{re.escape(name)} is not set$', source, re.M)
    require(len(set_values) + len(unset) == 1, f'CONFIG_{name}: missing/duplicate defconfig entry')
    return set_values[0] if set_values else None


def machine_option(source: str, name: str) -> str:
    values = re.findall(
        rf'^C2A_KERNEL_EXTRA_CONFIG\[CONFIG_{re.escape(name)}\]\s*=\s*"([^"]+)"\s*$',
        source, re.M)
    require(len(values) == 1, f'V851SE CONFIG_{name}: missing/duplicate machine override')
    return values[0]


def check_machine_overrides(source: str) -> None:
    """Protect Cortex-A7 Rust target matching without importing reference PCB."""
    assignments = re.findall(r'^MACHINEOVERRIDES\s*=\s*"([^"]+)"\s*$', source, re.M)
    require(assignments == ['v851:v851s:allwinner:armv7ve:v851se:${MACHINE}'],
            'V851SE must keep armv7ve for Rust ARMv7/Thumb target mapping '
            'without selecting reference PCB overrides')
    require(source.splitlines().count('PREFERRED_PROVIDER_libgcc:v851se = "compiler-rt"') == 1,
            'Keep V851SE-only compiler-rt preference verified by integration CI')
    for name, expected in (('I2C_GPIO', 'y'), ('MMC_SUNXI', 'y'),
                           ('CMA_SIZE_MBYTES', '16')):
        require(machine_option(source, name) == expected,
                f'Verify machine CONFIG_{name}={expected} override')


def node_header(source: str, name: str, first_child: str | None = None) -> str:
    """Read direct properties until the first child; enough for these invariants."""
    match = re.search(rf'&{re.escape(name)}\s*\{{(.*?)\n\}};', source, re.S)
    require(match is not None, f'Linux DTS node &{name} missing')
    contents = match.group(1)
    return contents.split(first_child, 1)[0] if first_child else contents


def _strip_dts_comments(source: str) -> str:
    source = re.sub(r'/\*.*?\*/', '', source, flags=re.S)
    return re.sub(r'//[^\n]*', '', source)


def check_partition_map(dts: str) -> None:
    """Validate every direct child of the fixed-partitions node.

    Parse only the partitions block so an unlabelled or overlapping extra
    node cannot be skipped by a global label search.
    """
    source = _strip_dts_comments(dts)
    starts = list(re.finditer(r'\bpartitions\s*\{', source))
    require(len(starts) == 1, 'Candidate NAND partitions node missing or duplicated')
    open_index = starts[0].end() - 1
    depth = 0
    close_index = None
    for index in range(open_index, len(source)):
        if source[index] == '{':
            depth += 1
        elif source[index] == '}':
            depth -= 1
            if depth == 0:
                close_index = index
                break
    require(close_index is not None, 'Candidate NAND partitions node is unterminated')
    block = source[open_index + 1:close_index]

    parsed = []
    index = 0
    while index < len(block):
        while index < len(block) and block[index].isspace():
            index += 1
        if index >= len(block):
            break
        cursor = index
        while cursor < len(block) and block[cursor] not in '{;}':
            cursor += 1
        require(cursor < len(block) and block[cursor] != '}',
                'Candidate NAND partitions node has invalid content')
        if block[cursor] == ';':
            # Top-level property such as compatible/#address-cells.
            index = cursor + 1
            continue
        header = block[index:cursor].strip()
        depth = 0
        end = cursor
        while end < len(block):
            if block[end] == '{':
                depth += 1
            elif block[end] == '}':
                depth -= 1
                if depth == 0:
                    break
            end += 1
        require(end < len(block), 'Candidate NAND partition node is unterminated')
        body = block[cursor + 1:end]
        match = re.fullmatch(r'([A-Za-z0-9_-]+)@([0-9a-fA-F]+)', header)
        require(match is not None,
                f'Candidate NAND partition node has invalid header: {header!r}')
        address = int(match.group(2), 16)

        label_assignments = re.findall(r'\blabel\s*=', body)
        labels = re.findall(r'\blabel\s*=\s*"([^"]+)"\s*;', body)
        reg_assignments = re.findall(r'\breg\s*=', body)
        regs = re.findall(
            r'\breg\s*=\s*<\s*(0x[0-9a-fA-F]+)\s+(0x[0-9a-fA-F]+)\s*>\s*;',
            body)
        require(len(label_assignments) == 1 and len(labels) == 1,
                f'Candidate NAND partition node needs exactly one quoted label: {header}')
        require(len(reg_assignments) == 1 and len(regs) == 1,
                f'Candidate NAND partition node needs exactly one two-cell reg: {header}')
        offset, size = int(regs[0][0], 16), int(regs[0][1], 16)
        require(address == offset,
                f'Candidate NAND partition node address disagrees with reg: {labels[0]}')
        parsed.append((labels[0], offset, size))
        index = end + 1
        while index < len(block) and block[index].isspace():
            index += 1
        if index < len(block) and block[index] == ';':
            index += 1

    require(parsed == [("boot0", 0x00000000, 0x00100000),
                       ("uboot", 0x00100000, 0x00300000),
                       ("secure_storage", 0x00400000, 0x00100000),
                       ("fit_a", 0x00500000, 0x01000000),
                       ("fit_b", 0x01500000, 0x01000000),
                       ("persist", 0x02500000, 0x05b00000)],
            f'Candidate NAND partition map drifted: {parsed}')


def check() -> None:
    machine, base, dts, dtsi, recipe = (
        p.read_text() for p in (MACHINE, DEFCONFIG, DTS, DTSI, KERNEL)
    )
    role_patch, aic_patch = ROLE_PATCH.read_text(), AIC_PATCH.read_text()
    check_machine_overrides(machine)
    require("""C2A_KERNEL_EXTRA_CONFIG[CONFIG_LOCALVERSION] = '"-c2a"'""" in recipe,
            'Keep Kconfig-quoted -c2a localversion for module vermagic')
    # The shared V851S3 config is reference hardware, never patch its global
    # defconfig to force a change on one unrelated Yunlian PCB.
    for key, inherited, board in (
        ('I2C_GPIO', None, 'y'),
        ('MMC_SUNXI', 'm', 'y'),
        ('CMA_SIZE_MBYTES', '32', '16'),
    ):
        require(option(base, key) == inherited, f'Inherited CONFIG_{key} changed unexpectedly')
        require(machine_option(machine, key) == board, f'Board CONFIG_{key} must be {board}')

    # Do not let a reference defconfig switch compiler/linker mode unnoticed:
    # production must resolve all of these under the pinned Clang+LLD toolchain.
    for key in ('CC_IS_CLANG', 'AS_IS_LLVM', 'LD_IS_LLD', 'LTO',
                'LTO_CLANG', 'LTO_CLANG_FULL'):
        require(option(base, key) == 'y',
                f'Pinned Clang/LLD full-LTO baseline requires CONFIG_{key}=y')

    for key in ('ARCH_SUNXI', 'ARM', 'CPU_V7', 'ARM_THUMB', 'AEABI',
                'VFP', 'VFPv3', 'NEON', 'SYSFS', 'DEVTMPFS', 'DEVTMPFS_MOUNT',
                'EROFS_FS', 'IPV6', 'MTD_SPI_NAND', 'MTD_UBI', 'SPI_SUN6I',
                'I2C_MV64XXX', 'I2C_CHARDEV', 'SERIAL_8250_DW',
                'USB_MUSB_HDRC', 'USB_MUSB_SUNXI', 'MUSB_PIO_ONLY',
                'USB_GADGET', 'USB_LIBCOMPOSITE', 'USB_CONFIGFS',
                'USB_CONFIGFS_ACM', 'USB_CONFIGFS_NCM', 'DMA_SUN6I',
                'MMC', 'PWRSEQ_SIMPLE', 'REGULATOR_FIXED_VOLTAGE',
                'PINCTRL_SUN8I_V853', 'PHY_SUN4I_USB', 'USB_PHY',
                'USB_ROLE_SWITCH', 'CONFIGFS_FS', 'USB_F_ACM', 'USB_F_NCM',
                'USB_MUSB_DUAL_ROLE', 'CFG80211',
                'BT_HCIUART_SERDEV', 'BT_HCIUART_H4', 'BT_HCIUART_AIC',
                'CRYPTO_AES', 'CRYPTO_CTR', 'CRYPTO_DEV_SUN8I_CE',
                'CRYPTO_DEV_SUN8I_CE_TRNG', 'CRYPTO_USER_API_SKCIPHER'):
        require(option(base, key) == 'y', f'Baseline needs CONFIG_{key}=y')
    require(option(base, 'BT_HCIUART') == 'm', 'Bluetooth serdev transport module missing')
    require(option(base, 'USB_DWC2') is None,
            'This SoC uses MUSB; do not assume DWC2 gadget support')
    require(option(base, 'DRM') is None and option(base, 'SOUND') is None,
            'Graphics/audio assumptions changed: review feature matrix')
    # The g_iphone HID/audio functions are private USB functions: no kernel HID,
    # evdev or ALSA consumer exists in the packaged runtime (see
    # docs/V851SE-KERNEL-MINIMUMS.md). Re-enabling any of these needs a driver
    # and a consumer, not just a defconfig flip.
    require(option(base, 'INPUT_EVDEV') is None and option(base, 'HID_SUPPORT') is None,
            'Input/HID assumptions changed: review feature matrix')

    require(re.search(r'reg\s*=\s*<0x40000000\s+0x04000000>', dts) is not None,
            'Kernel DT does not declare the observed 64 MiB physical RAM')
    require('"v851se-yunlian.dtb"' in machine, 'Wrong machine FIT DT')
    require('"0x43000000"' in machine, 'Provisional DTB address lost')
    spi = node_header(dts, 'spi0', 'flash@0')
    for property_name, value in [('allwinner,sample-mode', '1'),
                                 ('allwinner,sample-delay', '27')]:
        require(re.search(rf'{re.escape(property_name)}\s*=\s*<{value}>;', spi) is not None,
                f'Stock-derived SPI0 {property_name} setting missing')
    require('status = "okay"' in spi, 'SPI0 NAND controller disabled')
    require('compatible = "spi-nand"' in dts and 'flash@0' in dts,
            'SPI0 NAND child missing')
    # The candidate partition map is CatPlay's own build-only layout
    # (docs/V851SE-BOOT-LAYOUT.md), not an imported stock/reference map. Each
    # node's label and reg are checked together so a label swap cannot pass;
    # physical NAND identity and bootability remain unproven.
    check_partition_map(dts)
    require('status = "disabled"' in node_header(dts, 'spif'),
            'SPIF conflicts with stock-enabled SPI0')
    require('status = "okay"' in node_header(dts, 'mmc1'), 'SDIO1 disabled')
    require('pinctrl-0 = <&mmc1_pins>' in dts, 'SDIO1 pinctrl changed')
    require('reset-gpios = <&pio 0 11 GPIO_ACTIVE_LOW>' in dts,
            'Wi-Fi PA11 reset missing')
    require('gpio = <&pio 4 9 GPIO_ACTIVE_HIGH>' in dts,
            'Wi-Fi PE9 supply enable missing')
    require('i2c0 = &gpio_i2c0;' in dts and 'i2c3 = &i2c3;' in dts,
            'Stock GPIO-I2C and hardware TWI3 must remain distinct')
    require('sda-gpios = <&pio 7 14' in dts and 'scl-gpios = <&pio 7 13' in dts,
            'GPIO-I2C PH13/PH14 pins changed: confirm against stock pinctrl')
    require('pins = "PA8", "PA9"' in dts and 'allwinner,pinmux = <4>' in dts,
            'Hardware TWI3 PA8/PA9 mux changed')
    require(re.search(r'&dcxo\s*\{\s*clock-frequency\s*=\s*<24000000>;\s*\};', dts),
            'V851SE must provide the required 24 MHz osc24M fixed-clock rate')
    require('max-speed = <115200>' in dts and 'uart-has-rtscts;' in dts,
            'Stock-derived UART2/BT transport settings lost')
    require('compatible = "allwinner,sun8i-a33-musb"' in dtsi,
            'DTSI USB controller incompatible with assumed MUSB driver')
    require('status = "okay"' in node_header(dts, 'usbphy'),
            'V851SE USB PHY node must be enabled for MUSB UDC')
    require('usb-role-switch;' in node_header(dts, 'usb_otg'),
            'V851SE MUSB role-switch DT binding missing')
    require('status = "okay"' in node_header(dts, 'usb_otg'),
            'Peripheral USB controller disabled')
    require('dr_mode = "peripheral"' in node_header(dts, 'usb_otg'),
            'CarPlay USB gadget currently expects peripheral mode')
    require('device_property_read_bool(glue->dev, "usb-role-switch")' in role_patch and
            'usb_role_switch_register(glue->dev, &desc)' in role_patch and
            '.allow_userspace_control = true' in role_patch,
            'MUSB role-switch patch no longer matches board DTS software role contract')
    require('uart-has-rtscts' in aic_patch and 'max-speed' in aic_patch,
            'AIC Bluetooth serdev patch no longer reads DTS baud/RTS-CTS')
    require('LINUX_VERSION = "7.2.13"' in recipe,
            'Kernel version changed: re-review feature/driver matrix')
    print('V851SE Linux/board source invariants: PASS (static only; no kernel/DT build or hardware validation)')


if __name__ == '__main__':
    check()
