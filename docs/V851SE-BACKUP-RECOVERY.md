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

## Read-only backup progress (2026-11-17)

The following backups were captured **privately on Windows**, outside the source checkout, using `/dev/mtdNro`. The established transfer mechanism is 256 KiB at a time: read NAND into stock kernel RAM-backed `/tmp`, binary-safe ADB sync pull, then delete the remote RAM file. Each complete partition was read **twice independently**, and both resulting SHA-256 hashes matched. Host-side recomputation also matched each private manifest.

| MTD | Expected bytes | Status |
|---|---:|---|
| `boot0` (`mtd0ro`) | 1,048,576 | **Verified two-pass backup** |
| `uboot` (`mtd1ro`) | 3,145,728 | **Verified two-pass backup** |
| `secure_storage` (`mtd2ro`) | 1,048,576 | **Verified two-pass backup**; an earlier interrupted ADB pull was retried |
| `sys` (`mtd3ro`) | 128,974,848 | **Partial resumable capture**: last confirmed 145/492 SHA-256-checked chunks (36.25 MiB), first pass only, 19:38 AEDT |

The three verified backups total **5 MiB**. Private binaries and adjacent `.manifest.json` files live beneath `%LOCALAPPDATA%\\Carlinkit\\private-backups\\v851se`; **never upload these backups to GitHub or CI**. These files have **not been separately encrypted**; keep them on the private host and use a portable encrypted archive before transferring them elsewhere. Partial files were removed after failed attempts, and Windows Wi-Fi was restored by the independent watchdog on all recorded cycles.

The `sys` capture uses `read-mtd-sys.ps1` and `run-sys-backup-cycles.ps1` to checkpoint each 256 KiB chunk separately in `%LOCALAPPDATA%\\Carlinkit\\private-backups\\v851se\\sys-readonly\\pass-1` and `pass-2`. A sidecar SHA-256 validates each completed chunk before reuse. The driver stops at a bounded time/cycle limit, aborts on persistent ADB errors, and insists that Windows Wi-Fi be restored between cycles. Live stock MTD3 sysfs initially reported `bad_blocks=0`, `bbt_blocks=0`, `ecc_failures=0`, `corrected_bits=0`; these are **not** proof of a complete bad-block/OOB map.

The independent Windows supervisor was launched after the 145-chunk checkpoint, but the WSL remote shell connection was lost during its subsequent Wi-Fi switching, so **later progress has not been verified in this record**. Consult `sys-readonly\\status.json` and `%TEMP%\\carlinkit-diag-reports\\sys-backup-supervisor.log` on the Windows host for the authoritative current state. Do not promote a partial capture into a full backup.

These are **ECC-corrected data-stream copies, not restoration-grade NAND images**. They exclude OOB, native bad-block maps, boot-ROM formatting information and verification of a compatible restore mechanism. Also, the live `sys` UBI partition may change while mounted, so a two-pass raw read is not necessarily an atomic snapshot. Preserve the current working dongle firmware.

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

**Current gate:** the three small MTD partitions have verified backups. The `sys` partition is only partially captured at the last confirmed checkpoint; complete status, physical OOB/bad-block preservation, the NAND chip ID and a tested restore route remain **unverified**. The experimental U-Boot artifacts in this fork must not be flashed.
