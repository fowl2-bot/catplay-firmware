# AX1800 boot chain, NAND layout, and offline recovery prerequisites

Scope: Orch #738. Evidence reviewed against `catplay-firmware` commit `364894c9b9779b41531c5ab6510156b09bd89422` (2026-12-11). This is an offline source review. It does not describe a device session or authorize hardware access, flashing, recovery attempts, production promotion, or live network changes.

## Conclusion

The available committed sources do **not** establish the older AX1800 NAND model's complete boot chain, active NAND partition map, A/B slot policy, or a safe recovery route. They establish that the product family includes distinct older NAND AX1800 and AX1800M NOR hardware, and that a CatPlay U-Boot patch carries some NAND-oriented definitions. The active CatPlay machine configuration and U-Boot board selection are NOR-only. Treating those NOR artifacts or the patch's inactive NAND snippets as the older device's implemented layout would be unsafe.

The reported offline OTA package inspection summarized in [AX1800 status](STATUS.md) describes a header and kernel/rootfs payload sections. That is package structure evidence, not an A/B definition: no slot names, active-slot selector, boot-success state, retry counter, fallback transition, or rollback contract is established by the reviewed sources. The private package identifiers and general provenance remain in #737; this document does not reproduce that inventory.

## Source findings

All repository paths below are pinned to commit `364894c9b9779b41531c5ab6510156b09bd89422` unless a separate historical commit is stated.

| Evidence | What it supports | Limits |
|---|---|---|
| [`docs/Carlinkit Mini Ultra.md`](../../Carlinkit%20Mini%20Ultra.md), lines 1–7; last changed in `0e242fea75cd55c3ef7620964a6601058b9f0b04` | Project documentation distinguishes older AX1800 NAND from AX1800M with 16 MiB NOR, and says the NOR flashing package does not support the older NAND board. | Does not identify a particular device revision or its boot ROM, bootloader, flash geometry, or partitions. |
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
- Open Orch #739 owns X1600 kernel/device-tree, connectivity, and CatPlay cross-build assessment.
- #738 remains open pending independent review. No issue status transition is made by this document.
