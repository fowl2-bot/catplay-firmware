# V851SE Yunlian bring-up (experimental, **do not flash**)

This is the user's **Allwinner V851SE / sun8iw21p1** unit, *not* the upstream Wooboobox V851S3 reference board. All evidence below comes from the existing read-only root-ADB capture (2026-11-17) and upstream CatPlay recipe/config files. This document contains no device identity, serial, pairing or MFi secrets.

## Stock unit: verified

| Item | Observation |
|---|---|
| SoC | Allwinner sun8iw21 / sun8iw21p1, Cortex-A7 |
| RAM | 64 MiB physical; stock kernel reports 60,020 KiB usable |
| NAND total | 128 MiB |
| NAND erase size | 0x40000 = 256 KiB (from stock `/proc/mtd`) |
| MTD0 | `boot0`, 0x00100000 (1 MiB) |
| MTD1 | `uboot`, 0x00300000 (3 MiB) |
| MTD2 | `secure_storage`, 0x00100000 (1 MiB) |
| MTD3 | `sys`, 0x07b00000 (123 MiB), UBI |
| Root filesystem | `/dev/ubiblock0_5`, SquashFS over UBI |
| Stock kernel | Linux 4.9.191 |
| Wi-Fi | `aic8800_fdrv` / `aic8800_bsp` loaded |
| Access | Temporary root ADB via saved-Wi-Fi worker, no persistent change |

The original flash contains persistent and device-specific data. **Do not publish raw NAND, MFi data or stock device-tree snapshots without inspection.**

## Incompatibilities in upstream `v851s3-aic8800d80`

| Upstream value | Why unsafe or unsuitable on this board |
|---|---|
| U-Boot `CONFIG_SUNXI_MINIMUM_DRAM_MB=128` | The target has 64 MiB. |
| U-Boot `CONFIG_TEXT_BASE=0x46000000`, relocated SPL stack/BSS at `0x47c00000` / `0x47e00000` | These addresses are outside 64 MiB RAM, whose physical region is `[0x40000000, 0x44000000)`. |
| FIT DTB load address `0x47000000` | Outside physical RAM. |
| Main Linux DTS `memory@40000000` size `0x08000000` | Describes 128 MiB instead of the observed 64 MiB (`0x04000000`). |
| U-Boot NAND page size 2048 and 64 pages per erase block | Implies a 128 KiB erase block, contradicting the *stock kernel's* 256 KiB erase size. Need real page/OOB/JEDEC parameters before configuring a boot loader. |
| U-Boot SPL `FIRST_BLOCK=16` and fixed kernel/FIT partition layout | Does not match the four stock MTD partitions + UBI. |
| DTS: SDIO, UART/Bluetooth, MFi I2C, antenna/gpio wiring | Board-specific assumptions are unverified on the Yunlian device. |

Even a bootloader that **compiles** is not safe to run until memory, flash, pinmux and recovery assumptions are validated. Upstream produces a valid reference firmware for its *different* V851S3 board; it is not a vendor-compatible update for ours.

## Bring-up order

1. **CI baseline:** Build upstream V851S3 bootloader unchanged in the fork; capture logs, source SHA and Actions cache hit/miss timings. Then warm-cache re-run.
2. **Read-only hardware capture:** Get `/proc/device-tree/model` and compatible strings; `/sys/class/mtd/mtd0/{type,writesize,oobsize,erasesize}`; check whether `/sys/firmware/fdt` exists. Keep raw reports private.
3. **Board-specific sources:** Add a distinct machine, device tree, DRAM relocation and bootloader configuration. Do not claim a bootable firmware merely from a successful parse/compile. The stock UBI partitioning requires its own design.
4. **Recovery first:** Verified private NAND+identity backup and a tested non-destructive RAM/FEL or recovery path. No guessed erase/write offsets or unreviewed sysfs reboot.
5. **Boot and USB gates:** Prove kernel boot, gadget enumeration, MFi auth, Bluetooth/Wi-Fi, iAP2 and then an actual wireless CarPlay session individually.

The local private report is under the Git-ignored `tools/carlinkit-diag/reports/v851se/adb/` directory. The automated Wi-Fi worker restores the original connection even if the remote tunnel drops.
