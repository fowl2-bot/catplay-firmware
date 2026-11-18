# V851SE Yunlian stock firmware component inventory

Verified offline against the **private** read-only MTD backups taken on 2026-11-17. No NAND writes, reboots, or FEL transitions. Raw images and factory identifiers are never committed.

## MTD-visible partitions (128 MiB NAND, 4 KiB exposed page / 128 B exposed OOB / 256 KiB exposed eraseblock)

| MTD | Size | Identification | Recovery caveat |
|---|---:|---|---|
| `boot0` | 1 MiB | Allwinner `eGON.BT0` early bootloader image | SPL/boot ROM layout must be understood before any flash |
| `uboot` | 3 MiB | Vendor `sunxi-package` image/container | U-Boot metadata/layout are vendor-specific |
| `secure_storage` | 1 MiB | Factory data; private, do not inspect/publish contents | Retain unmodified and encrypted |
| `sys` | 123 MiB | UBI with 492 MTD/UBI erase units and redundant CRC-valid volume tables | Active flash wear-levelling, no atomic read snapshot |

All four have complete ECC-corrected data backups. Small partitions were read twice identically. `sys` was captured twice separately with valid chunk hashes, but 78 MTD/UBI erase units changed between passes. Native OOB, physical bad-block map, and restore path remain missing.

**Physical NAND caveat:** the 4 KiB / 128 B / 256 KiB values are MTD-visible and may be virtualised. See [the offline physical-block account](V851SE-OFFLINE-RESEARCH-2026-11-19.md).

## UBI volumes within sys

Parsed from the redundant UBI volume tables; volume-table records pass CRC verification. Allocations refer to logical eraseblocks and can change as UBI moves data.

| ID | Name | Reserved LEBs | First-pass allocated LEBs | Identification |
|---:|---|---:|---:|---|
| 0 | `mbr` | 17 | 17 | Vendor boot/partition metadata (not necessarily a DOS MBR) |
| 1 | `boot-res` | 3 | 1 | Vendor boot resources |
| 2 | `env` | 2 | 1 | Bootloader environment (may be relocated) |
| 3 | `env-redund` | 2 | 1 | Redundant bootloader environment |
| 4 | `boot` | 25 | 11 | Android `ANDROID!` boot image, corresponding to OTA `kernel` |
| 5 | `rootfs` | 70 | 51 | Immutable SquashFS 4.0, gzip compression |
| 6 | `rootfs_data` | 102 | 26 | Writable UBIFS |
| 7 | `recovery` | 34 | 28 | U-Boot legacy uImage |
| 8 | `UDISK` | 213 | 204 | Writable UBIFS |

## Exact firmware.swu match

The previously inventoried `firmware.swu` package contains `kernel`, `rootfs`, and `recovery`. The stored package inventory records sizes and SHA-256 checksums. Reconstructing corresponding UBI logical data in order and trimming to the package entry size produces an **exact SHA-256 match** for each component, in **both** independent sys passes:

| Installed volume | SWU item | Exact bytes compared | Result |
|---|---|---:|---|
| `boot` | `kernel` | 2,779,136 | SHA-256 match |
| `rootfs` | `rootfs` | 12,976,128 | SHA-256 match |
| `recovery` | `recovery` | 7,122,148 | SHA-256 match |

The original `firmware.swu` binary was **not** required for this comparison; cryptographic hashes came from the earlier on-host package inventory. `recovery` additionally passes its embedded U-Boot legacy image payload CRC. Hash-verified immutable components have been extracted separately **only into private host storage**.

The SquashFS was verified with `unsquashfs -s`: 616 inodes, gzip, 256 KiB block size, creation timestamp 2025-08-05. Its file listing identifies:

- Main vendor dongle executable `usr/bin/sdDongle` and libraries `libSdCarplay.so`, `libSdAuto.so`, `libSdAutoExt.so`, `libSdAutoWrapper.so`, `libsdDongle.so`
- Media/graphics libraries `libAudioStream.so`, `libAudioConverter.so`, `libScreenStream.so`, `libCaptureScreen.so`
- Hardware/network modules `aic8800_bsp.ko`, `aic8800_fdrv.ko`, `fm11_drv.ko` for kernel 4.9.191, plus associated AIC firmware config files
- Startup scripts `S11carplay_init`, `start_apple_dev.sh`, `start_auto_dev.sh`, `start_accessory.sh`
- Wireless services, `adbd`, BusyBox, `swupdate`, and the HTTP/CGI configuration and update interface

These are **stock references**, not candidates for wholesale copying into an open-source distribution without a separate licensing/redistribution review.

## What changed between sys reads?

Of 492 physical eraseblocks, 78 changed:

- **50** changed only in the UBI header area; payload bytes were identical.
- **28** changed payload bytes. Their changes involve `UDISK`, bootloader environment, or UBI layout/free-block activity. No `boot`, `rootfs`, or `recovery` payloads changed.
- The two complete read passes should **never be merged**: their UBI snapshots are taken while the flash is actively managed and are not atomic.

Source code: `tools/carlinkit-diag/inspect-ubi-volumes.py`, `verify-ubi-headers.py`, `assemble-sys.py`. Private snapshots and extracted firmware components stay under `%LOCALAPPDATA%\\Carlinkit\\private-backups\\v851se`.

## Recommended next stream

1. **Preserve and encrypt** the current private backup set. Hashes, readable MTD data and exact SWU-matching immutable images are already available; further repeated reads of changing `UDISK` blocks have little recovery value.
2. **Investigate OOB and bad-block map** using existing `mtd-utils` tooling on a read-only `/dev/mtdNro` handle, ideally a temporary binary staged in RAM. Verify device-specific ioctl support first; inspect chip geometry and bad-block mapping without writing, erasing or mounting any additional volume. The kernel's zero `bad_blocks`/ECC error counters are useful, not a substitute for physical NAND information.
3. **Recovery route before boot tests:** independently establish a compatible FEL or vendor restore mechanism for this exact V851SE board and SPI-NAND controller. Do not assume upstream V851S images or the backed-up data stream are directly flashable.
4. **Port build stream in parallel:** use the precise board DT, kernel modules, USB/network stack and startup evidence to correct compile-only CatPlay Yocto recipes. Keep hardware flashing gated on the previous steps.

