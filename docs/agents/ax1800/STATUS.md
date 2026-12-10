# AX1800 offline status and feasibility

Status: research summary for Orch #737; evidence reviewed 2026-12-11. V851SE remains the higher-priority firmware effort. This document records source and package evidence only; it is not a device report or flash authorization.

## Findings and confidence

| Claim | Evidence class | What the evidence supports | What it does not establish |
|---|---|---|---|
| Older AX1800 is the X1600 NAND variant; AX1800M is a separate 16 MiB NOR port. | Committed project documentation | `STATUS.md` and `docs/Carlinkit Mini Ultra.md` explicitly distinguish AX1800 NAND from AX1800M NOR and warn that the NOR flashing package does not support the older NAND board. Snapshot at repository base `69b926b5d96cc613c6a19aa3011e6c85527e9ef1`; status last edited by `72107107d78afaea4765da48345b9cb7a98d470c` (2026-12-09). | Shared X1600 naming does not establish image, bootloader, or partition compatibility. Do not select a target from the model string alone. |
| A vendor OTA package was previously inspected as having a 128 KiB header, MIPS `xImage` reporting Linux 4.4.94, LZO SquashFS rootfs, and verifiable embedded MD5/U-Boot CRCs. | Existing offline investigation in `STATUS.md` at the commit above | Those are reported results of package inspection. Notes also describe NAND OTA kernel/rootfs sections. | This does not prove current device contents, exact live partition layout, successful boot, or recoverability. No raw full-flash backup or stock bootloader provenance is established here. |
| The source tree contains X1600/AX1800 device-tree, U-Boot, and AIC8800 changes. | Committed source, present at base `69b926b5d96cc613c6a19aa3011e6c85527e9ef1` | `meta-carlinkit-mini/recipes-bsp/carlinkit-mini-defconfig/files/clk-mini-ultra-add-x1600-ax1800m-dtb.patch` (commit `4da2eb3a83ba6e2073810dc4b8a68684884b78f7`); `meta-carlinkit-mini/recipes-bsp/u-boot-letux/files/ax1800m.patch` (commit `7e1443afddc756e549d12e96e6b3084765bc2ba2`); and `meta-carplay/recipes-radio/drivers/aic8800/ax1800.patch` (AIC8800 board patch originated in `8dc4f5aa3dbb8c3abec7d1e1bde2b4ea0c099d5a`; recipe moved to current path in `96981cb78e1c935b70ebc1f4923d32c9e17fdc29`). | Source presence is not a successful target build, integration, boot, connectivity, or AX1800 runtime verification. The `ax1800m` U-Boot/DTS names must not be read as evidence of compatibility with the older NAND variant. |
| Two AX1800-named `.swu` files are documented in private vendor-reference inventory. | Private provenance metadata recorded in Orch #737 comment 1666 (2026-12-07), corroborated in #738/#739 comments | `ax_202510270944.swu`: 15,274,048 bytes, SHA-256 `300a6b2048270c0bd8ffd9ff58d7f125407f117188ef4125151433ceff4fb89f`, filename mapped as CP-only. `ax_202603120932.swu`: 15,593,536 bytes, SHA-256 `ecf63d9e6d878a020fb7e204d9407c213d379eebee661816ae09de2ae9eac22e`, filename mapped as combined. Provenance points to private `/data/workspace/catplay-reference` files `vendor/firmware/README.md`, `vendor/metadata/firmware-inventory.json`, and `SHA256SUMS`; packages are recorded as unchanged user-supplied files recovered on jDev 2026-12-02. | These are private-reference hashes and filename mappings, not proof of package contents beyond that metadata, a CatPlay release, a raw device backup, flash compatibility, or current device state. Do not copy or redistribute package binaries. |

## Device state and feasibility

No hardware was accessed for this review. The currently running image, bootloader, partition map, NAND contents, and recovery capability are **unknown**. The latest evidence cited above is offline package/source analysis; it cannot be treated as a current device observation.

Offline documentation and source analysis are feasible. A flashable AX1800 NAND image or safe recovery procedure is **not established**: primary evidence for stock bootloader provenance, complete NAND backup, exact partition mapping, independent restore path, and rollback safety is missing. Image names and checksums do not close those gaps.

## Related work and scope

- Closed Orch #71, “Research Pi 5 generated Android Auto via existing AX1800 SD wireless dongle,” contains prior Android Auto topology/software-stack research. Link it as background; do not duplicate its investigation or treat its referenced unflashed package as device proof.
- Open #738 owns boot-chain, NAND A/B, and offline recovery prerequisites.
- Open #739 owns X1600 kernel/device-tree, connectivity, and cross-build gaps.
- This summary consolidates provenance and confidence boundaries for #737. It authorizes no hardware access, flashing, production promotion, or live network changes.

## Evidence gaps

1. No dated device session proves current model/revision, running firmware, bootloader, or live NAND layout.
2. No source or primary capture establishes stock bootloader provenance, full NAND backup/restore, recovery entry points, or rollback safety.
3. No AX1800 NAND target build, boot, USB/MFi, Wi-Fi/Bluetooth, or Android Auto behavior is device-verified by the evidence listed here.
4. Private package metadata is available by reference only; binary contents and target suitability must not be inferred from names or hashes.
