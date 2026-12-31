# V851SE Yunlian bring-up (working on device, audio still missing)

This is the user's **Allwinner V851SE / sun8iw21p1** unit, *not* the upstream Wooboobox V851S3 reference board. All evidence below comes from the existing read-only root-ADB capture (2026-11-17) and upstream CatPlay recipe/config files.

## Current status (2026-12-29)

- The port boots from NAND on the test Yunlian V851SE dongle. The flashed production image includes the V851SE board, bootloader, USB role-switch, Bluetooth/identity and display changes.
- CarPlay connects, and the on-device WebUI loads at `http://192.168.50.2:8080` (live test pin: PR #949 rev/4 `1d6af573`, runtime `8fba0bf4` + patches, dashboard `3d576436`).
- **Audio is the current blocker:** there is no audio output through CatPlay, and during a voice call the dongle/CarPlay did not appear as an audio destination in the output selector. Call/duplex microphone audio is also unavailable/unverified. Current investigation is covering output format negotiation, the AirPlay/TX path and the `g_iphone` UAC1 silence stub.
- The WebUI currently lacks live telemetry/diagnostics wiring (`/api/v1/status` 503); fixes are in progress.
- Still pending: audio fix and full single-iPhone in-car acceptance.
- This is specific to the Yunlian V851SE board; keep private backups and get review/approval before flashing another unit.

## Stock unit: verified

| Item | Observation |
|---|---|
| SoC | Allwinner sun8iw21 / sun8iw21p1, Cortex-A7 |
| RAM | 64 MiB physical; stock kernel reports 60,020 KiB usable |
| NAND total | 128 MiB |
| MTD-exposed erase size | 0x40000 = 256 KiB (`/proc/mtd` and MTD sysfs); potentially simulated from **128 KiB physical blocks** |
| MTD-exposed write/page size | 4096 bytes (`/sys/class/mtd/mtd0/writesize`); potentially two **2 KiB physical pages** |
| MTD-exposed OOB size | 128 bytes (`/sys/class/mtd/mtd0/oobsize`); not proof of 128 **raw** spare bytes |
| Stock device tree | FDT v17, 131,072 bytes, compatible `allwinner,v851se` (private copy retained) |
| MTD0 | `boot0`, 0x00100000 (1 MiB) |
| MTD1 | `uboot`, 0x00300000 (3 MiB) |
| MTD2 | `secure_storage`, 0x00100000 (1 MiB) |
| MTD3 | `sys`, 0x07b00000 (123 MiB), UBI |
| Root filesystem | `/dev/ubiblock0_5`, SquashFS over UBI |
| Stock kernel | Linux 4.9.191 |
| Wi-Fi | `aic8800_fdrv` / `aic8800_bsp` loaded |
| Access | Temporary root ADB via saved-Wi-Fi worker, no persistent change |

Read-only extraction of the stock FDT additionally establishes:

- `memory@40000000`: 0x04000000 bytes (64 MiB).
- NAND on **SPI0** at `0x04025000` (child `spi-nand@0` enabled); the SPIF node is disabled. Stock SPI0's two active pinctrl groups resolve to **PC0/PC2/PC3** and **PC1/PC5/PC4** (all six PC0–PC5 lines); sampling mode 1, delay 27.
- SDIO1 at `0x04021000`: pins **PE0-PE4**; `wlan_regon=PA11`, `chip_en=PE9`.
- UART2 pinctrl: **PE12, PE13, PE10, PE11**.
- Hardware TWI3 pinctrl: **PA8/PA9**, with a vendor `allwinner,fm11` node at I²C address 0x57. Its purpose/driver has **not** been established.
- A separate GPIO-I²C controller `i2c3@0` uses **PH13/PH14**; do not confuse it with the hardware TWI3 bus.
- The private FDT was inspected with `tools/carlinkit-diag/dtb-summary.py` (allowlisted property names/values). The full DTB must remain out of Git and public Actions artifacts.
- The stock DTB also describes subvolumes `boot-res`, `env`, `env-redund`, `boot`, `rootfs`, `rootfs_data`, `recovery`, and `UDISK` under its `partitions` node. Its numeric `offset`/`size` fields have **not been validated as physical NAND byte offsets** and must not be used for a CatPlay flashing layout.

The original flash contains persistent and device-specific data. **Do not publish raw NAND, MFi data or stock device-tree snapshots without inspection.**

## Incompatibilities in upstream `v851s3-aic8800d80`

| Upstream value | Why unsafe or unsuitable on this board |
|---|---|
| U-Boot `CONFIG_SUNXI_MINIMUM_DRAM_MB=128` | The target has 64 MiB. |
| U-Boot `CONFIG_TEXT_BASE=0x46000000`, relocated SPL stack/BSS at `0x47c00000` / `0x47e00000` | These addresses are outside 64 MiB RAM, whose physical region is `[0x40000000, 0x44000000)`. |
| FIT DTB load address `0x47000000` | Outside physical RAM. |
| Main Linux DTS `memory@40000000` size `0x08000000` | Describes 128 MiB instead of the observed 64 MiB (`0x04000000`). |
| U-Boot NAND page size 2048 and 64 pages per erase block | This **could actually match the physical NAND** even though the stock *MTD-exposed* geometry is 4096 B/128 B/256 KiB. The current V851SE candidate also uses unverified raw geometry and block offsets. Neither target chip identity nor SPL layout is established; see [the 2026-11-19 offline audit](V851SE-OFFLINE-RESEARCH-2026-11-19.md). |
| U-Boot SPL `FIRST_BLOCK=16` and fixed kernel/FIT partition layout | Does not match the four stock MTD partitions + UBI. |
| DTS: SDIO, UART/Bluetooth, MFi I2C, antenna/gpio wiring | Board-specific assumptions are unverified on the Yunlian device. |

Even a bootloader that **compiles** is not safe to run until memory, flash, pinmux and recovery assumptions are validated. Upstream produces a valid reference firmware for its *different* V851S3 board; it is not a vendor-compatible update for ours.

## Same-platform prior art and I²C mapping

- [CatPlay upstream issue #22](https://github.com/catplay-labs/catplay-firmware/issues/22) reports a Lemorele P90 with **identical** sun8iw21p1/V851SE compatible strings, 64 MiB RAM, 128 MiB SPI-NAND, Linux 4.9.191, and the same four MTD partition sizes. The reporter identified its NAND as **FORESEE F35SQA001G** using XFEL. **Possible chip match, not confirmed:** XFEL and TinyVision describe the FORESEE chip as physical 2048 B page / 64 B OOB / 128 KiB block, which the vendor kernel can expose as virtualised 4096 B / 128 B / 256 KiB. Our actual JEDEC ID must still be established separately; see [the 2026-11-19 audit](V851SE-OFFLINE-RESEARCH-2026-11-19.md). Maintainer marked the reference V851S port incompatible with its PCB and closed the issue 2026-10-30.
- Our live stock firmware exposes **`i2c-0`** as a GPIO-based I²C adapter on **PH13/PH14** and **`i2c-3`** as the hardware PA8/PA9 TWI3 bus. Only **`3-0057`** (`allwinner,fm11`) appears as a kernel-bound I²C device. Absence of a kernel-bound MFi device does not establish its location.
- Upstream `boot_params_v851()` configures MFi `bus_offset = 3`, address `0x10`. **Do not assume this applies to our PCB**; the new experimental DT exposes both buses without selecting an MFi address.
- Upstream `v851s_defconfig` has `# CONFIG_I2C_GPIO is not set`. The V851SE machine enables `CONFIG_I2C_GPIO=y` through the existing `C2A_KERNEL_EXTRA_CONFIG` mechanism rather than changing the reference machine.
- The stock NAND is bound at `spi0.0`. [The 2026-11-19 offline source audit](V851SE-OFFLINE-RESEARCH-2026-11-19.md) provides a 1,024-physical-block layout hypothesis and explains why the candidate SPL's MTD-derived geometry is not a verified raw SPI-NAND configuration. No `nanddump` binary is present at the standard standalone locations; BusyBox applet availability still needs checking before designing the full verified backup.

## Initial U-Boot candidate analysis (historical)

The initial candidate was developed in:

- `meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig`
- `meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/sun8i-v851s-yunlian.dts`
- `meta-sunxi/conf/machine/v851se-yunlian.conf`

The default Yocto recipe remains unchanged for the upstream reference board; a machine-scoped `C2A_V851_UBOOT_DEFCONFIG` selects the new configuration. The candidate changes the U-Boot relocation/stack/BSS from addresses above 64 MiB to addresses within the known 0x40000000–0x44000000 DRAM window.

DRAM values copied from the **private stock DTB**, not assumed from upstream: DDR2, 533 MHz, ZQ `0x7b7bf9`, PARA1 `0xd2`, PARA2 0, MR0 `0xe73`, MR1 2, MR2 0, TPR0 `0x471992`, TPR1 `0x131a10c`, TPR2 `0x57041`, TPR3 `0xb4787896`, TPR7 `0x1621121e`, TPR11 `0x22`, TPR12 `0x77`, TPR13 `0x34000100`.

**Bring-up items from the initial analysis (subsequently validated on the test unit where noted):**

- NAND manufacturer and ID: the prototype still inherits `0xd8:0x81` from the *reference* V851S3 config. The **actual target's JEDEC ID is not confirmed**. A follow-up temporary root-ADB probe found the MTD device bound to `spi0.0`; `dmesg | grep -i nand` returned no lines, so it did **not** identify the chip. The probe automatically restored the laptop's Wi-Fi and stopped temporary ADB.
- SPL loader expects a FIT boot image in the vendor `uboot` MTD address range, but the existing factory image's header/boot stages and bad-block treatment have not been matched. The current `FIRST_BLOCK=4, BLOCK_COUNT=32` bounds the candidate 8 MiB MTD1 FIT window; the partition map and budgets are in [V851SE-BOOT-LAYOUT.md](V851SE-BOOT-LAYOUT.md).
- DDR calibration values from a Linux device tree do not prove that U-Boot can initialize this particular RAM controller; the reference's U-Boot DRAM driver and SoC selection still need a non-destructive boot test.
- Kernel FIT load, overlapping memory reservations, and MFi/SDIO/USB runtime support remain untested.
- Private NAND backups and a tested RAM-only recovery/flashing path were established during bring-up; see the current status above.

`.ci/check-v851se-config.py` enforces the known geometry and physical address bounds before compiling; it is a **configuration consistency test, not an assurance of boot safety**.

## Bring-up order

1. **CI baseline:** Build upstream V851S3 bootloader unchanged in the fork; capture logs, source SHA and Actions cache hit/miss timings. Then warm-cache re-run.
2. **Read-only hardware capture:** Get `/proc/device-tree/model` and compatible strings; `/sys/class/mtd/mtd0/{type,writesize,oobsize,erasesize}`; check whether `/sys/firmware/fdt` exists. Keep raw reports private.
3. **Board-specific sources:** Add a distinct machine, device tree, DRAM relocation and bootloader configuration. Do not claim a bootable firmware merely from a successful parse/compile. The stock UBI partitioning requires its own design.
4. **Recovery first:** Verified private NAND+identity backup and a tested non-destructive RAM/FEL or recovery path. No guessed erase/write offsets or unreviewed sysfs reboot. (This recovery-first path was used for the live bring-up.)
5. **Boot and USB gates:** Prove kernel boot, gadget enumeration, MFi auth, Bluetooth/Wi-Fi, iAP2 and then an actual wireless CarPlay session individually.

The local private report is under the Git-ignored `tools/carlinkit-diag/reports/v851se/adb/` directory. The automated Wi-Fi worker restores the original connection even if the remote tunnel drops.
