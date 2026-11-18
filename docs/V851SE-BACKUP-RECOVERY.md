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
- **Exposed MTD/UBI geometry:** 4096 B page, 128 B OOB, 256 KiB erase unit. These may be **simulated super-page/super-block dimensions**, not the physical chip geometry; see the BSP audit below.
- `/dev/mtd0ro`–`/dev/mtd3ro` exist (read-only character interfaces); `/dev/mtdblock0`–`mtdblock3` also exist.
- Stock OS uses UBI in `sys`, including `rootfs`, `rootfs_data`, `recovery`, `boot`, U-Boot environment volumes. UBI logical offsets from the FDT are **not physical NAND byte offsets**.
- No standalone `nanddump` under `/usr/sbin`, `/sbin` or `/bin`. BusyBox applet availability is **not established**.
- The kernel did not expose a useful NAND manufacturer ID in the read-only `dmesg` probe. Upstream [issue #22](https://github.com/catplay-labs/catplay-firmware/issues/22) reports the same SoC/RAM/MTD partition sizes with FORESEE F35SQA001G. However [XFEL's chip database](https://github.com/xboot/xfel/blob/main/spinand.c) specifies 2048-byte pages, 64-byte OOB and 128 KiB blocks for that chip, **not** our 4096/128/256 KiB geometry. It must not be assumed compatible.

## Read-only backup progress (2026-11-17, independently verified)

**All four MTD partitions have been read in full into private Windows host files.** The reads do **not** constitute a full physical NAND or tested recovery image.

| MTD | Expected bytes | Status |
|---|---:|---|
| `boot0` (`mtd0ro`) | 1,048,576 | **Complete, two identical reads, host SHA-256 verified** |
| `uboot` (`mtd1ro`) | 3,145,728 | **Complete, two identical reads, host SHA-256 verified** |
| `secure_storage` (`mtd2ro`) | 1,048,576 | **Complete, two identical reads, host SHA-256 verified** |
| `sys` (`mtd3ro`) | 128,974,848 | **Two complete independent reads, each with internally valid chunks and UBI headers; 78 of 492 blocks changed between reads** |

### Acquisition and verification

- Device: stock Linux 4.9.191, temporary root ADB via dongle Wi-Fi. Read-only MTD character devices exclusively; no flash writes, erase, or reboot.
- Per transfer: 256 KiB read from `/dev/mtdNro` to the device's verified RAM-backed `/tmp`, followed by binary-safe `adb pull`, deletion of the RAM file, and host SHA-256 checkpoint. The old ADB daemon intermittently rejects pulls; bounded retries and resumable checkpoints recover without skipping unreadable blocks.
- The `sys` volume was captured as 492 × 256 KiB for **each** pass (123 MiB each). The bounded Windows supervisor finished seven additional cycles on **2026-11-17 at 19:57 AEDT**, restoring the original Wi-Fi profile between cycles.
- Every **984/984** `sys` chunk had the correct length and independently recomputed SHA-256 matching its sidecar.
- `assemble-sys.py` created two **separate** 128,974,848-byte `sys` images from the chunks, with independently verified full-image SHA-256 manifest records. The two copies were **not merged**.
- The `sys` passes differ in **78** eraseblocks. On detailed comparison, the median changed eraseblock differs by only five bytes, and most differences involve UBI erase counter/volume-ID headers; active UBI can migrate blocks and change erase counts. These are genuine differences between complete reads, **not a transfer-integrity error**. They mean neither read can be claimed to be an atomic filesystem snapshot.
- `verify-ubi-headers.py` independently validated **all 492/492 UBI erase-counter headers** in each image by checking the stored CRC. All UBI VID headers present are structurally valid and have matching CRC: pass 1 has **344 active / 148 erased**, pass 2 has **348 active / 144 erased**. All 492 eraseblocks in both images start with the `UBI#` magic.
- During initial read-only diagnosis, MTD3 sysfs reported `bad_blocks=0`, `bbt_blocks=0`, `ecc_failures=0`, `corrected_bits=0`. These counters do **not** amount to a native physical bad-block or OOB image.

### Private storage and remaining limitations

All files stay below `%LOCALAPPDATA%\\Carlinkit\\private-backups\\v851se` on the Windows laptop, **outside Git**. The three small partitions retain their `.bin` files and manifests. The `sys-readonly` directory retains all original checkpointed chunks, and its parent contains `v851se-sys-pass1-ecc-corrected.bin`, `v851se-sys-pass2-ecc-corrected.bin`, and `v851se-sys-two-pass-manifest.json`.

Never upload these images, factory secrets, or log contents to GitHub or CI. The private files have **not** been separately encrypted; protect them at rest and encrypt before transferring elsewhere.

**Critical:** these are ECC-corrected **MTD data-stream** backups, not recovery-grade physical NAND dumps. They omit per-page OOB data, the original physical bad-block mapping, and an independently tested restore/FEL route. The `sys` UBI volume was active throughout capture, so **neither pass is an atomic, consistent volume snapshot**. Preserve the working stock firmware and do not flash the experimental port.

## Later read-only NAND driver probes (2026-11-17, 23:07–23:27 AEDT)

A minimal statically linked ARMv7 Linux diagnostic was built in GitHub Actions from reviewed source **tools/carlinkit-diag/mtd-ro-probe.c**, staged **only in the dongle's verified tmpfs** over ADB, and removed after each run. It opens only the read-only character nodes **/dev/mtd0ro through /dev/mtd3ro** with O_RDONLY, checks exact expected geometry, and uses read-only MEMGETINFO, ECCGETSTATS, MEMGETBADBLOCK and experimental MEMREADOOB64 ioctls. No erase, NAND write, reboot or FEL operation was performed.

Confirmed while stock Linux was running:

- **MEMGETINFO** independently reports NAND type 4, 4,096-byte pages, 128-byte OOB areas, 262,144-byte eraseblocks, and all four expected MTD sizes.
- **ECCGETSTATS** reports zero corrected errors, uncorrectable errors, badblocks and bad-block table blocks.
- **MEMGETBADBLOCK checked all 512 MTD erase units** (4 + 12 + 4 + 492) and reported 0 badblocks with 0 ioctl errors. This strengthens the driver's zero-badblock observation; it does **not** provide a raw physical page/OOB capture or independent recovery test.
- **MEMREADOOB64 returned success for the first requested OOB offset of mtd0ro (boot0).** Its 128-byte result was transferred to the private Windows oob-pilot directory and independently checked for length and SHA-256. The bytes are **not** uploaded or documented here.
- **MEMREADOOB64 on mtd3ro (sys) did not succeed:** the first attempt reported EINVAL (errno 22). A later attempt reported Segmentation fault, then further shell calls timed out. The vendor ADB shell sometimes reports host exit status 0 even when the remote command failed. **Never treat ADB host exit status alone as evidence an OOB read succeeded; require an explicit verified success marker and complete host file.**
- The Windows Wi-Fi recovery supervisor restored the original network after each cycle. After the OOB errors, a separate **HTTP-only connectivity test** reconnected to the dongle, confirmed its management TCP port 80 reachable, executed **no on-device commands**, and restored normal Wi-Fi successfully.
- Because of the EINVAL, segmentation fault, and ADB timeouts, **further OOB operations are disabled in the Windows diagnostic workflow pending vendor driver/ABI review**. Do not re-run the previous OOB pilot or interpret the single successful boot0 page as a complete physical NAND backup.

The initial ARM probe artifact's SHA-256 was independently checked against CI before use. The Windows diagnostic workflow now defaults to geometry/badblock-only probing.

**Recovery gate remains closed:** complete ECC-corrected MTD backups and an MTD-level bad-block scan exist, but full NAND spare/OOB bytes, the chip ID, verified boot-ROM flash formatting and an independently tested restore method still do not.

## Offline bootloader redundancy verification (2026-11-18)

We examined the **existing ECC-corrected** private Boot0 (MTD0) and U-Boot (MTD1) backups without contacting the dongle. `tools/carlinkit-diag/verify-sunxi-boot-copies.py` independently checked the layout with size/magic guards, full-slot byte comparisons, and Boot0 checksums:

- **Boot0:** exactly eight **identical 128 KiB slots** in the 1 MiB MTD0 partition, beginning at offsets 0, 128, 256, 384, 512, 640, 768 and 896 KiB. Each contains a 45,056-byte `eGON.BT0` boot image with a valid eGON word-sum checksum. Given the vendor driver's two-physical-block simulation, these 128 KiB Boot0 slots **may each occupy one physical eraseblock**. Do not assume physical placement or independently writable slots without verifying actual chip geometry and BootROM mapping.
- **U-Boot:** exactly three **byte-identical 1 MiB regions** in the 3 MiB MTD1 partition at offsets 0, 1 MiB and 2 MiB. Each starts with `sunxi-package`. This validates redundancy and headers but does not yet establish an internal package checksum, signature, or verified flash format.
- The verification script also includes corruption-detection self-tests run in CI. It prints only structure and validation results; it never uploads, extracts or discloses private firmware or factory data.

This redundancy is useful for reasoning about the stock boot ROM and backup fidelity, **not** an authorization to flash. ECC spare/OOB, exact NAND chip identity, BROM address/remap semantics and an independently tested restoration path remain unresolved.

## Allwinner Linux 4.9.191 source audit and corrected geometry (2026-11-18)

The public [TinyVision vendor kernel source](https://github.com/YuzukiHD/TinyVision/tree/main/kernel/linux-4.9) is **also version 4.9.191**, matching our stock kernel's version number. This does **not** prove identical Carlinkit patches/configuration, but it provides the full MTD ioctl, Allwinner SPI-NAND physical and logical driver sources previously missing.

**Likely virtualised MTD geometry:** `CONFIG_AW_SPINAND_SIMULATE_MULTIPLANE` defaults to enabled in [the vendor Kconfig](https://github.com/YuzukiHD/TinyVision/blob/main/kernel/linux-4.9/drivers/mtd/awnand/spinand/Kconfig). [`physic/id.c`](https://github.com/YuzukiHD/TinyVision/blob/main/kernel/linux-4.9/drivers/mtd/awnand/spinand/physic/id.c) explicitly doubles the *physical* page size and OOB size when the option is enabled; its logical block size likewise uses doubled page size. [`sunxi-core.c`](https://github.com/YuzukiHD/TinyVision/blob/main/kernel/linux-4.9/drivers/mtd/awnand/spinand/sunxi-core.c) assigns those dimensions to `mtd->writesize`, `oobsize`, and `erasesize`. The driver treats the boot areas below `get_sys_part_offset()` as physical-page I/O, whereas `sys` uses simulated super-page reads. Thus our live 4 KiB/128 B/256 KiB MTD values are **consistent with a physical 2 KiB page, 64 B spare, 128 KiB block, 128 MiB NAND chip**. The exact model/ID and the *stock* config option remain unverified.

In particular, the eight exact Boot0 copies found every **128 KiB** are consistent with distinct physical 128 KiB blocks, rather than proving two copies share one eraseblock. The previous 512-check bad-block count refers to the **MTD namespace**, not necessarily 512 individually checked physical eraseblocks; the driver can combine physical blocks and use different indexing below the `sys` offset. The current read-only backups still have value, but **are not direct physical NAND images**.

See the [locked, line-linked OOB call-path audit](V851SE-OOB-SOURCE-TRACE.md) for the `mtdchar` → `mtdcore` → `mtdpart` → `sunxi-core` trace and its device-evidence limits.

**Strong OOB ioctl bug candidate:** [`mtdchar.c`](https://github.com/YuzukiHD/TinyVision/blob/main/kernel/linux-4.9/drivers/mtd/mtdchar.c) creates an *uninitialised* `struct mtd_oob_ops ops;` in `mtdchar_readoob()`, sets OOB fields, but does **not** initialise `ops.len`. [`mtdcore.c`](https://github.com/YuzukiHD/TinyVision/blob/main/kernel/linux-4.9/drivers/mtd/mtdcore.c) resets only returned lengths, not the requested data length. The vendor's `aw_spinand_read_oob()` checks `ops->len` and uses it to drive the page-reading loop, making garbage `ops.len` a plausible source of unpredictable `EINVAL` and failures in an OOB-only call. This is also present in the upstream Linux v4.9 `mtdchar.c`; modern upstream initialises the structure. **The installed Carlinkit binary has not been proven to contain that exact code.** Further OOB ioctls remain disabled.

The vendor [`sunxi-debug.c`](https://github.com/YuzukiHD/TinyVision/blob/main/kernel/linux-4.9/drivers/mtd/awnand/spinand/sunxi-debug.c) registers a potentially useful **read-only** sysfs path `/sys/nand_driver0/arch`, showing the driver-selected *model*, `NandID`, physical sector count, pages/block and physical block count; `/sys/nand_driver0/version` reports driver version. Reading these files, **if present on stock**, should precede any lower-level probing. No such read was performed as part of this audit.

**OOB qualification:** the vendor driver exposes `AW_OOB_SIZE_PER_PHY_PAGE=16` bytes of ECC-protected user spare per physical page by default and a configurable, default-disabled raw spare mode. Consequently, receiving **128 bytes** from `MEMREADOOB64` does not establish capture of the **128 raw OOB bytes of one logical page**; the request might span several pages of user spare. Do not treat the earlier 128-byte `boot0` result as recovery-grade OOB.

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

**Current gate:** full ECC-corrected read-only data copies of all 128 MiB MTD partitions are now retained privately. Physical OOB/bad-block preservation, the NAND chip ID, an atomic live UBI snapshot, and a tested restore route remain **unverified**. Do not flash the experimental U-Boot or kernel. The experimental U-Boot artifacts in this fork must not be flashed.
