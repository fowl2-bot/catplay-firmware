# V851SE recovery-grade backup gate (NOT yet completed)

Target: the user's Allwinner V851SE Yunlian Carlinkit dongle. The stock 4.9.191 kernel supplies temporary root ADB over an isolated Wi-Fi network. **No erase, flash, boot-flag change, or FEL transition is authorised by this plan.**

## Verified storage evidence (live stock unit)

| MTD | Name | Size | Physical start by contiguous MTD numbering only |
|---|---|---:|---:|
| mtd0 | boot0 | 1 MiB | 0x00000000 |
| mtd1 | uboot | 3 MiB | 0x00100000 |
| mtd2 | secure_storage | 1 MiB | 0x00400000 |
| mtd3 | sys | 123 MiB | 0x00500000 |

- Total logical MTD capacity: 128 MiB; SPI-NAND on `spi0.0`.
- Per-page data: 4096 B; OOB: 128 B; erase block: 256 KiB (64 pages/block).
- `/dev/mtd0ro`–`/dev/mtd3ro` exist (read-only character interfaces); `/dev/mtdblock0`–`mtdblock3` also exist.
- Stock OS uses UBI in `sys`, including `rootfs`, `rootfs_data`, `recovery`, `boot`, U-Boot environment volumes. UBI logical offsets from the FDT are **not physical NAND byte offsets**.
- No standalone `nanddump` under `/usr/sbin`, `/sbin` or `/bin`. BusyBox applet availability is **not established**.
- The kernel did not expose a useful NAND manufacturer ID in the read-only `dmesg` probe. Upstream [issue #22](https://github.com/catplay-labs/catplay-firmware/issues/22) reports the same SoC/RAM/MTD partition sizes with FORESEE F35SQA001G. However [XFEL's chip database](https://github.com/xboot/xfel/blob/main/spinand.c) specifies 2048-byte pages, 64-byte OOB and 128 KiB blocks for that chip, **not** our 4096/128/256 KiB geometry. It must not be assumed compatible.

## Safe preparation sequence

1. Inspect BusyBox capabilities and any bundled MTD tools **without** invoking erase/write operations. If necessary, cross-compile **existing mtd-utils/nanddump** (not a novel low-level flash reader) for the vendor ARMv7 Linux ABI. Keep tools in RAM under `/tmp`, not persistent overlay or NAND. Prefer read-only MTD devices.
2. **Small read-only pilot:** read a single physical erase block of `boot0` through a binary-safe ADB stream, capturing output to a private host file. Confirm reported geometry and bytes/hashes. The host's PowerShell `StandardOutput.ReadToEnd()` is **not binary-safe**; use an actual byte stream such as `StandardOutput.BaseStream`, not a UTF-8 string intermediary.
3. Build a full **bad-block-aware** per-MTD backup with OOB and a bad-block map, not merely an `adb pull /dev/mtdblock*` copy. Record the exact tool/flags, flash IDs (if available), boot logs, device-tree hash, and UBI metadata. Ensure the data stream does not get truncated by the current 210-second independent Wi-Fi restoration watchdog: use bounded chunks with resume/retry, or an explicitly redesigned bounded capture mode.
4. Verify every file's byte count, per-partition hash and completeness; compare a second independent read when practical, including `secure_storage`. Do not claim a NAND backup is recovery-grade merely because an ECC-corrected read-only character-device dump completed.
5. Keep all raw dumps, pairing material, MFi secrets and factory identity **only in private host storage** outside public GitHub, CI caches and workflow artifacts. Encrypt backups at rest and avoid logging raw sensitive bytes.
6. Only after a verified backup **and** a separately reviewed restore/FEL procedure, attempt a non-destructive FEL identification or RAM-only recovery boot. A compiled CatPlay image and a vendor firmware update archive are **not** themselves a working restore mechanism.

## Explicit stop conditions

- Unknown NAND JEDEC ID or unsupported ECC/OOB handling.
- Any unresolved uncorrectable read error, unaccounted bad blocks, short transfer, wrong hash or missing factory partition.
- Cannot reliably restore laptop Wi-Fi after ADB capture.
- No demonstrated compatible FEL/bootloader recovery process.

**Current gate:** stock FDT, MTD geometry and root ADB are verified; a complete NAND backup, chip ID and restore route are **not verified**. The experimental U-Boot artifacts in this fork must not be flashed.
