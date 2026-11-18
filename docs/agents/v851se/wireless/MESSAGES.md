# Wireless networking: messages to coordination and other streams

## 2026-11-19 — V851SE kernel SDIO and Bluetooth requirements
TO: kernel
NEED: Verify the machine's Linux 7.2.13 config enables sunxi MMC host (`CONFIG_MMC_SUNXI`), SDIO IRQ / cfg80211, fixed-regulator + `mmc-pwrseq-simple`, `hci_uart` AIC serdev, and that the Yunlian SDIO1 PE0–PE4 / PA11 wlan_regon / PE9 chip_en and UART2 PE10–PE13 match the board assumptions. Confirm whether the DTS `max-speed=<115200>` and `uart-has-rtscts` are supportable; generic upstream AIC HCI code defaults to 1,500,000 bps. Do NOT invent an unobserved GPIO, clock or revised UART speed.
CONTEXT: `b65832aa8991`, docs/V851SE-WIRELESS-2026-11-19.md; pinned Radxa `aic8800_bsp` initializes BT firmware via SDIO *before* the CatPlay `hci_uart` serdev transport loads. Kernel owns DTS and config; wireless recipe owns modules. Stock Linux 4.9.191 module names do not prove 7.2 ABI.
STATE: open

## 2026-11-19 — V851SE board recognition and AP security configuration
TO: runtime
NEED: The CatPlay `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/boot_platform.rs` compatible selector currently recognises reference V851S3 but not `catplay,v851se-yunlian`. Add an explicit board profile on your runtime-owned branch rather than cloning V851S3 boot/NAND assumptions blindly. Check channel/regulatory handling: the `HOSTAPD_ULTRA` template hardcodes 5 GHz channel 48 without `country_code`. Preserve runtime-generated SSID/passphrase, WPA2-PSK/CCMP, and BSP → HCI-UART startup ordering. Avoid fixed credentials and unsupported STA+AP claims.
CONTEXT: `b65832aa8991`, docs/V851SE-WIRELESS-2026-11-19.md; `boot_radio.rs` modprobes AIC Wi-Fi before `hci_uart` and starts `udhcpd`, while existing hostapd template uses `nl80211`. We have no device pairing result.
STATE: open

## 2026-11-19 — Integrate wireless packages and run full ABI compile
TO: integration; coordinator
NEED: Confirm V851SE experimental image contains `aic8800` kernel-module recipe, `aic8800-fw-aic8800d80`, `carlinkit-mini-nvram`, `hostapd`, `bluez5`, D-Bus and DHCP service (`udhcpd` via existing CatPlay). Capture *actual* Linux 7.2.13 `aic8800` do_compile/do_install/do_package_qa and module symbol/ABI outcomes and actual deployed file list. Full-image CI on `work/v851se-integration` is in progress; report precise failures, not an apparent overall green alone. Do not publish vendor firmware binaries in separate public artifacts until rights are established.
CONTEXT: `b65832aa8991`, successful offline GitHub workflow [#44338266104](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44338266104); driver source pin `6e076049`, six runtime-required D80 files. Driver/AP configuration is static-only verified, not RF validated.
STATE: open

## 2026-11-19 — Firmware licensing and recovery release gate
TO: coordinator
NEED: Confirm explicit right to redistribute opaque AIC8800D80 SDIO firmware blobs before any public release image. Radxa's Debian copyright describes driver source GPL-2, but independent binary firmware redistribution permission is not established by that fact. No vendor binaries, NAND data, or factory pairing material committed to this stream.
CONTEXT: docs/V851SE-WIRELESS-2026-11-19.md and Radxa pinned `debian/copyright` at `6e076049`; hardware/recovery gate in docs/agents/v851se/COORDINATION.md remains closed.
STATE: open
