# AX1800 boot chain, NAND layout, and offline recovery prerequisites

Scope: Orch #738. Evidence reviewed against `catplay-firmware` commit `c13a9f67ceb1a75be88d1f5c8f8209f6c3e6ff13` (2026-12-11). The source files cited below have no AX1800 boot or NAND changes between `364894c9b9779b41531c5ab6510156b09bd89422` and that commit. The intervening #739 commits only added or edited `docs/AX1800-X1600-BSP-CONNECTIVITY-GAPS.md`. This is an offline source review. It does not describe a device session or authorize hardware access, flashing, recovery attempts, production promotion, or live network changes.

## Conclusion

The available committed sources do **not** establish the older AX1800 NAND model's complete boot chain, active NAND partition map, A/B slot policy, or a safe recovery route. They establish that the product family includes distinct older NAND AX1800 and AX1800M NOR hardware, and that a CatPlay U-Boot patch carries some NAND-oriented definitions. The active CatPlay machine configuration and U-Boot board selection are NOR-only. Treating those NOR artifacts or the patch's inactive NAND snippets as the older device's implemented layout would be unsafe.

The reported offline OTA package inspection summarized in [AX1800 status](STATUS.md) describes a header and kernel/rootfs payload sections. That is package structure evidence, not an A/B definition: no slot names, active-slot selector, boot-success state, retry counter, fallback transition, or rollback contract is established by the reviewed sources. The private package identifiers and general provenance remain in #737; this document does not reproduce that inventory.

## Source findings

All repository paths below are pinned to commit `364894c9b9779b41531c5ab6510156b09bd89422` unless a separate historical commit is stated.

| Evidence | What it supports | Limits |
|---|---|---|
| [`docs/Carlinkit Mini Ultra.md`](../../Carlinkit%20Mini%20Ultra.md), lines 1–7; last changed in `7f7fd8f7bebb171bfac94f19cb6a5a4be245bd5e` | Project documentation distinguishes older AX1800 NAND from AX1800M with 16 MiB NOR, and says the NOR flashing package does not support the older NAND board. | Does not identify a particular device revision or its boot ROM, bootloader, flash geometry, or partitions. |
| [`meta-carlinkit-mini/recipes-bsp/u-boot-letux/u-boot-letux_git.bbappend`](../../../meta-carlinkit-mini/recipes-bsp/u-boot-letux/u-boot-letux_git.bbappend); `LETUX_UBOOT_BOARDS` selects `ax1800_spi_nor`, `ax1800_spi_nor_burner`, and `ax1800_spi_nor_stg`. Its patch source is [`ax1800m.patch`](../../../meta-carlinkit-mini/recipes-bsp/u-boot-letux/files/ax1800m.patch), last changed in `7e1443afddc756e549d12e96e6b3084765bc2ba2`. | The integrated CatPlay U-Boot board targets in this checkout are NOR variants. | This is the AX1800M/NOR port, not proof of the older AX1800/NAND boot chain. |
| [`meta-carlinkit-mini/recipes-bsp/u-boot-letux/files/ax1800m.patch`](../../../meta-carlinkit-mini/recipes-bsp/u-boot-letux/files/ax1800m.patch), NAND config and boot-argument sections (`CONFIG_SPL_SFC_NAND`, `MTDPARTS_DEFAULT`, `CONFIG_SPL_BOOTARGS`; current snapshot above) | The patch contains a *conditional* NAND-oriented example: nominal `boot` 1 MiB, `kernel` 8 MiB, `rootfs` 40 MiB, remainder `data`; it also includes UBI/UBIFS boot-argument variants. | The patch's `ax1800_spi_nand` board line is commented out. These definitions are not evidence that they are enabled, match stock firmware, use A/B slots, or match an older AX1800 NAND unit. The separate NOR partition/config sections are not transferable to NAND. |
| [`meta-carlinkit-mini/conf/machine/include/clk-mini-ultra/flash-nor.conf`](../../../meta-carlinkit-mini/conf/machine/include/clk-mini-ultra/flash-nor.conf) and [`meta-carlinkit-mini/conf/machine/clk-mini-ultra-nor.conf`](../../../meta-carlinkit-mini/conf/machine/clk-mini-ultra-nor.conf); `flash-nor.conf` last changed in `7e1443afddc756e549d12e96e6b3084765bc2ba2` | CatPlay's NOR image map assigns offsets/sizes to SPL/U-Boot, kernel, initrd, and persist in a 16 MiB flash configuration. | This is explicitly NOR-only and is not an older AX1800 NAND partition map or a recovery recipe. |
| [`meta-carlinkit-mini/conf/machine/include/clk-mini-ultra/kernel.conf`](../../../meta-carlinkit-mini/conf/machine/include/clk-mini-ultra/kernel.conf), current snapshot above | Existing comments record an offline `binwalk` result for a package: a 128 KiB header, MIPS Linux 4.4.94 xImage, and SquashFS payload. | The comment is not a source-matched boot chain, device capture, partition map, or proof of current contents. Details and provenance boundaries are consolidated in #737's status document. |
| [`meta-carlinkit/recipes-bsp/carlinkit-otalib/src/mini/ota.rs`](../../../meta-carlinkit/recipes-bsp/carlinkit-otalib/src/mini/ota.rs) and [`meta-carlinkit/recipes-bsp/carlinkit-otalib/src/mini/ota_nand_flasher.rs`](../../../meta-carlinkit/recipes-bsp/carlinkit-otalib/src/mini/ota_nand_flasher.rs), current snapshot above; NAND flasher introduced in `6fa4c4664b041fc23b0cea2f6e23df8f8de48da4` | The parser has a 128 KiB header and section types; the NAND flasher resolves section types to runtime `/proc/mtd` names and includes a platform-specific V851S Boot0 layout. | This implementation is not an AX1800 recovery implementation. Its Boot0 detector recognizes `catplay,v851s3-aic8800d80`; it supplies no AX1800 slot or bootloader mapping. Do not infer AX1800 behavior from this code. |
| [`docs/agents/ax1800/STATUS.md`](STATUS.md), owned by #737 and present at the repository snapshot above | Consolidated status, provenance and source/image evidence; it records that current device state and bootloader provenance are unknown. | #738 owns the focused boot-chain/NAND/recovery analysis here. Do not copy the #737 provenance summary or alter its document as part of this issue. |

### Boot-chain interpretation

The source-level outline stops before the older NAND AX1800's actual chain:

1. Boot ROM behavior and the boot medium/selection rules are **unknown** for the target revision.
2. The stock first-stage loader, its provenance, placement, redundancy, integrity checks, and handoff behavior are **unknown**. The CatPlay AX1800M patch is not evidence of the stock NAND loader.
3. A stock second-stage U-Boot or equivalent, environment storage, boot command, kernel/rootfs selection, and failure handling are **unknown**.
4. Linux kernel/rootfs package sections have been described in existing offline notes; their exact mapping to physical NAND, MTD names, UBI volumes, or boot selection is **unknown**.
5. A/B updates and rollback are **not established**. The terms “CP-only” and “combined” in private package metadata describe package labels only; they do not establish two boot slots or an automatic fallback policy.

The inactive U-Boot NAND snippet is useful as a lead for future archival source comparison. Its nominal partition sizes must not be presented as the stock AX1800 layout.

## Recovery prerequisites and current gaps

A future *assessment* of reversible recovery would first need offline evidence for every item below. This list is a gate, not an instruction to access a device.

| Required evidence | Current state |
|---|---|
| Exact board/revision and NAND part identification tied to a dated, authorized evidence record | Unknown; no device was accessed for this work. |
| Stock boot ROM, first-stage loader, and second-stage loader provenance; exact versions/hashes and primary source or trustworthy capture | Unknown; no stock bootloader capture or provenance is established. |
| NAND geometry and error-correction model: page/OOB, eraseblock, ECC, bad-block markers/table, and controller translation | Unknown for the target; no physical geometry or stock MTD capture is established. Do not borrow V851 or inactive patch geometry. |
| Complete partition/volume map tied to the exact kernel and bootloader: offsets/sizes or UBI layout, MTD indices/names, reserved regions, and all boot-critical data | Unknown; the inactive patch table is not accepted as a map. |
| A/B semantics, if present: both slot definitions, selector/metadata location, update write order, health confirmation, retry policy, and proven fallback path | Unknown; no source evidence of an AX1800 A/B state machine was located in the reviewed project sources. |
| Complete restorable backup feasibility, including bootloader, environment, all NAND data and required OOB/ECC/BBT metadata; completeness and integrity criteria | Unknown; package files are not raw backups. No backup/restore proof exists. |
| Independent recovery entry point and its dependencies (power, host interface, boot ROM/loader prerequisites), with evidence it remains available if boot-critical NAND is damaged | Unknown; no AX1800 recovery entry point is established. |
| Rollback safety, including what remains untouched, how restore is verified, and what failure modes can make the unit unrecoverable | Unknown; no reversible recovery contract exists. |

Until those gaps are closed by independently reviewed offline evidence, no AX1800 NAND image or recovery procedure is supportable. This issue itself authorizes no hardware access, device or recovery mode entry, flashing, NAND reads/writes, recovery attempts, production promotion, or live network changes.

## Related work and ownership

- Closed Orch #71, “Research Pi 5 generated Android Auto via existing AX1800 SD wireless dongle,” owns prior Android Auto research. Cross-reference it for context; it does not establish bootloader or recovery facts and this document does not repeat its scope.
- Open Orch #737 owns consolidated AX1800 status, provenance, and stock-image evidence at [`docs/agents/ax1800/STATUS.md`](STATUS.md). This document links to that record rather than duplicating its general provenance summary.
- Closed Orch #739 (merged as PR #618, merge commit `5d76775e7e101b5e2430472877ecc7e45a81c535`) owns the X1600 kernel/device-tree, connectivity, and CatPlay cross-build assessment in [`docs/AX1800-X1600-BSP-CONNECTIVITY-GAPS.md`](../../AX1800-X1600-BSP-CONNECTIVITY-GAPS.md). Its section 4 (Gap 4.1) hands the NOR-versus-NAND storage conflict to #738. Gap 4.1 is addressed in the next section.
- Existing AX1800 patches reviewed for this issue: [`clk-mini-ultra-add-x1600-ax1800m-dtb.patch`](../../../meta-carlinkit-mini/recipes-bsp/carlinkit-mini-defconfig/files/clk-mini-ultra-add-x1600-ax1800m-dtb.patch) (last changed in `4da2eb3a83ba6e2073810dc4b8a68684884b78f7`) adds only the NOR device tree `carlinkit-mini-ultra-nor.dtb` for `CONFIG_X1600_AX1800M`. [`meta-carplay/recipes-radio/drivers/aic8800/ax1800.patch`](../../../meta-carplay/recipes-radio/drivers/aic8800/ax1800.patch) (last changed in `96981cb78e1c935b70ebc1f4923d32c9e17fdc29`) is a radio board patch with no boot or storage content. Neither patch establishes the older NAND boot chain or layout.
- #738 remains open pending independent review. No issue status transition is made by this document.

## Gap 4.1: NOR versus NAND reconciliation

The committed build target is NOR only. [`flash-nor.conf`](../../../meta-carlinkit-mini/conf/machine/include/clk-mini-ultra/flash-nor.conf) sets a 16 MiB flash map. [`kernel.conf`](../../../meta-carlinkit-mini/conf/machine/include/clk-mini-ultra/kernel.conf) selects `carlinkit-mini-ultra-nor.dtb`. The U-Boot board list selects only the `ax1800_spi_nor*` targets. The NAND entries exist only in the inactive `ax1800_spi_nand` line (`+#`-commented) and the `CONFIG_SPL_SFC_NAND` block of `ax1800m.patch`.

The issue text for #737 and #738 describes "NAND A/B layouts." No committed source supports an A/B layout for the older NAND AX1800. The A/B framing is therefore unestablished, not a finding. **Owner decision needed in #738:** either keep the older NAND AX1800 as an open unknown, with the prerequisites in the table above, or reframe the issue around the NOR target and its documented exclusion of the NAND board. This document keeps the first option, because it matches the evidence, but the choice belongs to the issue owner.
