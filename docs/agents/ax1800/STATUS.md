# AX1800 offline status, provenance and feasibility

Orch #737. Offline research summary, reviewed 2026-12-11 against the catplay-firmware base commit `c13a9f67ceb1a75be88d1f5c8f8209f6c3e6ff13`. Per-file SHAs below are the last commit that changed each file at that base.

This document records source-level findings, private package metadata, and the absence of device evidence. It is not a device report, a flash instruction, or a recovery procedure. V851SE remains the higher-priority firmware effort (see `STATUS.md`).

## Current state

- **Last device observation of any AX1800 unit:** none located. The repository and the private reference inventory contain no dated AX1800 device session.
- **Currently running firmware, bootloader, partition map, and NAND contents on any AX1800 unit:** unknown. No live dongle was accessed for this review, and nothing here implies one is available.
- **Offline analysis:** feasible and mostly done for packages and source.
- **Flashable AX1800 NAND image or safe recovery path:** not established. The gaps are listed at the end.

## Evidence classes

- **Source-level:** what committed text or code says. Does not show the code was built, booted, or run on hardware.
- **Package-level:** header, hash, and container inspection of vendor `.swu` files. Shows file layout. Does not show contents are installed, running, or safe to flash.
- **Device-verified:** observed on a physical unit with dated, primary evidence. None exists for AX1800 in the reviewed material.

## Findings

| Fact | Class | Evidence (path at `c13a9f6`, last-change SHA) | State | Limits |
| --- | --- | --- | --- | --- |
| The AX1800M is a separate product revision: X1600EN, AIC8800 radio, 16 MiB NOR flash. The older AX1800 revision uses NAND, and the NOR flashing package does not support it. | Source-level | `docs/Carlinkit Mini Ultra.md` lines 5 and 7 (last changed `7f7fd8f`, 2026-11-06) | Documented; not device-checked | Names do not prove compatibility. The docs say to check hardware and original firmware, because the product name alone is not enough. |
| The NOR board DTS uses `compatible = "carlinkit,mini-ultra", "ingenic,x1600"` and `model = "Carlinkit Mini Ultra (AX1800M)"`. | Source-level | `meta-carlinkit-mini/recipes-bsp/carlinkit-mini-defconfig/files/arch/mips/boot/dts/ingenic/carlinkit-mini-ultra-nor.dts` (last changed `6b3a9dc`, 2026-10-23) | Committed; NOR board only | Covers the AX1800M. It does not show the NAND AX1800 uses an X1600. |
| The NAND AX1800 uses an X1600 SoC. | **Not established** | The committed docs name X1600EN only for AX1800M. Issue #737 lists X1600 as a current note, but no committed or package source names the SoC for the NAND unit. | Unverified | The MIPS Linux 4.4.94 package header below is consistent with a MIPS SoC and does not name one. |
| U-Boot board targets in the build are NOR-only: `ax1800_spi_nor`, `ax1800_spi_nor_burner`, `ax1800_spi_nor_stg`. | Source-level | `meta-carlinkit-mini/recipes-bsp/u-boot-letux/u-boot-letux_git.bbappend` (`LETUX_UBOOT_BOARDS`); patch `meta-carlinkit-mini/recipes-bsp/u-boot-letux/files/ax1800m.patch` (last changed `7e1443a`, 2026-10-07) | Committed; NOR only | Says nothing about the NAND loader. |
| The U-Boot patch has an inactive NAND example: board line `ax1800_spi_nand` (commented out), SFC NAND init, `MTDPARTS_DEFAULT="mtdparts=nand:1M(boot),8M(kernel),40M(rootfs),-(data)"`, and UBI boot-argument variants. | Source-level, inactive | `ax1800m.patch` (board line near line 555; `MTDPARTS_DEFAULT` near line 1077; boot arguments near lines 1085 and 1098) | Inactive | Nominal sizes only. Not enabled, not matched to a stock unit, and not evidence of A/B slots. |
| NOR flash map: SPL/U-Boot, kernel, initrd, and persist offsets for 16 MiB. | Source-level, NOR only | `meta-carlinkit-mini/conf/machine/include/clk-mini-ultra/flash-nor.conf` (last changed `7e1443a`) | Committed | Not the NAND AX1800 map. |
| Kernel DT patch for the AX1800M DTB. | Source-level | `meta-carlinkit-mini/recipes-bsp/carlinkit-mini-defconfig/files/clk-mini-ultra-add-x1600-ax1800m-dtb.patch` (last changed `4da2eb3`, 2026-08-31) | Committed | Build integration is not verified here. |
| AIC8800 board patch reads `c2a,*` I/O pad, Bluetooth mode, and UART properties from the SDIO host parent (`mmc1` in the NOR DTS). | Source-level | `meta-carplay/recipes-radio/drivers/aic8800/ax1800.patch` (last changed `96981cb`, 2026-11-30; origin `8dc4f5a`, 2026-08-10). Analysis in `docs/AX1800-X1600-BSP-CONNECTIVITY-GAPS.md` (#739). | Committed | Whether the values match stock hardware is unverified. |
| NAND OTA parsing: 128 KiB header, section types, and runtime MTD name resolution. | Source-level | `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/mini/ota.rs`; `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/mini/ota_nand_flasher.rs` (introduced in `6fa4c4664b04`) | Committed | The Boot0 layout in the flasher is for V851S (`catplay,v851s3-aic8800d80`). It supplies no AX1800 slot or bootloader map. |
| The two AX1800 `.swu` packages have a 128 KiB OTA header, a MIPS uImage `xImage` named `Linux-4.4.94` at offset 131072, and an LZO SquashFS 4.0 rootfs at offset 3219520. | Package-level | Private reference `/data/workspace/catplay-reference/vendor/firmware/ax1800/`, with metadata in `vendor/metadata/board-evidence.json` and `vendor/metadata/firmware-inventory.json`. Offline inspection recorded in `tools/carlinkit-diag/docs/FINDINGS.md` (2026-11-15) and `docs/DONGLE-VIDEO-CAPABILITIES-2026-12-08.md`. | Package files only | Header, CRC, and MD5 checks pass. These checks show internal consistency. They do not show device contents, boot success, or flash compatibility. |
| CP-only package (`ax_202510270944.swu`): 15,274,048 bytes, SHA-256 `300a6b2048270c0bd8ffd9ff58d7f125407f117188ef4125151433ceff4fb89f`. Rootfs 12,054,528 bytes, `xImage` SHA-256 `96ddd0a5…8b4e8c`. | Package-level | `vendor/metadata/firmware-inventory.json`; `SHA256SUMS` in the private reference. Hash re-checked locally on 2026-12-11. | Filename mapping "CP-only" comes from the vendor inventory name `ax_carplay_only.swu`. | Label only. Does not prove the contents provide CarPlay alone, and says nothing about the running state. |
| Combined package (`ax_202603120932.swu`): 15,593,536 bytes, SHA-256 `ecf63d9e6d878a020fb7e204d9407c213d379eebee661816ae09de2ae9eac22e`. Rootfs 12,374,016 bytes, `xImage` SHA-256 `29260efd…d1315`. | Package-level | Same as above; vendor name `ax_combined.swu`. | Filename mapping "combined" comes from the vendor inventory name. | Label only. |
| The two packages have the same `xImage` size but different contents. The combined rootfs is 319,488 bytes larger compressed. | Package-level | `tools/carlinkit-diag/docs/FINDINGS.md`, "AX1800 comparison"; `vendor/metadata/ax-firmware-diff.json` | Measured | File-by-file differences are not established. |
| A/B NAND OTA. | **Not established** | The package sections have no slot names, selector, boot-success state, or fallback rule. The conclusion in `docs/agents/ax1800/BOOT-NAND-RECOVERY.md` (#738) is that no A/B state machine was located in the reviewed sources. | Unverified | "A/B" in the issue text is a note to test, not a fact. |
| Stock bootloader provenance, full NAND backup, and an independent recovery entry point. | **Not established** | None in the reviewed sources. The private reference packages are not raw device backups. | Unverified | Blocks any NAND flashing or recovery work. |
| Device-verified AX1800 behavior (boot, USB, Wi-Fi, Bluetooth, Android Auto). | **None** | Top-level `STATUS.md`: "AX1800 — Unknown." | No device evidence | Device observations in `STATUS.md` are for V851SE only. |
| Pi 5 Android Auto research using an AX1800 SD dongle. | Background only | Closed Orch #71 (research issue, resolution `legacy_status:done`). | Closed; not device-verified for AX1800 | Its topology and software-stack research is not repeated here. It does not verify AX1800 firmware or behavior. |

## Related work

- **Orch #71 (closed):** Pi 5 Android Auto research with an AX1800 dongle. Background only. Its unflashed-package references do not establish device state.
- **Orch #738 (open):** boot chain, NAND A/B, and offline recovery prerequisites. Owned in `docs/agents/ax1800/BOOT-NAND-RECOVERY.md`. This document does not repeat that analysis.
- **Orch #739 (open):** X1600 kernel and device tree, connectivity, and CatPlay cross-build gaps. Owned in `docs/AX1800-X1600-BSP-CONNECTIVITY-GAPS.md`.
- **Private reference:** `/data/workspace/catplay-reference`, HEAD `ae51f5c`. Its `vendor/firmware/README.md` says the files are unchanged user-supplied packages, not CatPlay releases or raw backups. Do not copy binaries into this repository or infer flash compatibility from them.

## Evidence gaps

1. No dated device session establishes the model, revision, SoC, NAND part, running firmware, bootloader, or live partition layout of any AX1800 unit.
2. The NAND AX1800's SoC is not named in any committed source.
3. No primary evidence establishes stock bootloader provenance, a full NAND backup, a restore path, or rollback safety.
4. No A/B slot definition or switching logic is established for the NAND AX1800.
5. No AX1800 NAND target build, boot, USB, Wi-Fi, Bluetooth, or Android Auto behavior is device-verified.
6. Package contents beyond headers, sizes, hashes, and container checks are not inspected. The planned file-by-file rootfs diff is not done.
7. The `c2a,*` values in the AIC8800 patch are not compared with stock hardware.

Image names and checksums close none of these gaps. They identify private reference files only.

## Scope

This document authorizes no hardware access, device or recovery-mode entry, flashing, NAND reads or writes, live network changes, production promotion, or default-branch merge.
