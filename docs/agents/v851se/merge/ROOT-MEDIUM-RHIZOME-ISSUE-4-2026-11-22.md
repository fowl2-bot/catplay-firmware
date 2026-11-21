# Rhizome ISSUE-4 — V851SE external root medium and 64 MiB FIT readiness

**2026-11-22 09:04 AEDT | Status: DONE as an offline evidence/no-go contract, NOT a bootable image.**

**Rhizome:** `ISSUE-4` (ULID `01M7XSQT3WJ4PBBA9V3Y93687P`), claimed by `carplay.v851se.integration`, attempt `01M801Z683S86XEB0D8TQTMFZV`. **Git write scope:** ONLY existing disposable `test/v851se-20261121-reviewed`; base before this issue `b2289e4bf80044a9986d137ce9c6774afe789517`. Ordinary no-conflict full-history merges of reviewed `work/v851se-kernel@a935126960ad5fc2ba54c2be1202eb5eb1001e12` and **offline-only** stock USB source/diagnostics `work/v851se-stock-usb-debug@61b4873c3da990eae2969a40adc3f89690371c9f` yielded tested source snapshot `283ddd9a5dec23c195f78e285cb6ae53aaff1e48`. Boot handoff `6143dea87dfb`, runtime `5592da62d79d`, wireless `1c264fffe8e2` and original integration `dc29b07` histories remain included. Coordinator outbox byte-identical; staging `staging/v851se-cycle-20261119@963ee54a52d7f6636fabac5ed1531c575ad20d7c` was not modified. New work committed on top of `283ddd9`, not promoted.

## Source/BitBake facts established — not a physical mount

| Provenance | Concrete observation | Status |
|---|---|---|
| `meta-sunxi/conf/machine/v851se-yunlian.conf` plus `fit-erofs-light.conf` | `INITRAMFS_IMAGE=""`, board-only `C2A_APPEND="quiet"`, `C2A_BOOTARGS="${C2A_APPEND}"`; FIT does **not** contain an EROFS ramdisk | Verified source + effective BitBake |
| `meta-carplay/conf/system/include/c2a/machine-boot/erofs-base.conf` | `C2A_INITRAMFS_FSTYPES="erofs-lz4hc"` and `C2A_INITRAMFS_IMAGE="c2a-initrd-image"`; despite the recipe name, a separate read-only EROFS file is produced | Verified recipe metadata; no produced production image |
| `meta-carplay/conf/system/include/c2a/persist/ubifs.conf` | Separate `C2A_ROOTFS_FSTYPE="ubi"`, `UBI_VOLNAME="persist"`; mkubifs **assumes** minimum IO 2,048 B, logical erase 126,976 B, 128 blocks; ubinize **assumes** PEB 131,072 B/subpage 2,048 B | Verified recipe; geometry **NOT** verified against dongle |
| `meta-carplay/classes/c2a-artifact-names.bbclass` and `c2a-artifact-bundler.bbclass` | FIT plus external EROFS marked required; `.c2aflash`, `.c2aota`, `.wic` marked disabled without approved partition values; bundler copies artifacts but does not define a kernel root device | Verified in source and effective metadata |
| Both Yunlian Linux and U-Boot DTS | `/memory` `reg=<0x40000000 0x04000000>` (64 MiB) and **no** MTD partition nodes; board does not import V851S3 `flash-nand.conf` | Verified source, not actual dynamic boot map |
| `meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig` | Baseline has `CONFIG_MTD_BLOCK=y`, `CONFIG_MTD_UBI=y`, `CONFIG_UBIFS_FS=y`, `CONFIG_EROFS_FS=y`, but **`CONFIG_MTD_UBI_BLOCK` disabled** | Source baseline only; effective Clang target `.config` still missing |
| Current machine override and boot `.ci/boot/check-v851se-fit.py` | `UBOOT_DTB_LOADADDRESS=0x43000000` = 48 MiB above physical DRAM base; requested `CONFIG_CMA_SIZE_MBYTES=16`, old referenced base 32. `0x43000000–0x44000000` is only a **top-16 MiB CMA overlap hypothesis**, **NOT** measured allocation. FIT staging `0x41000000–0x42000000`, SPL stack/heap/BSS constraints exist separately in checker | Source assumptions only; no actual FIT load/decompression/CMA proof |

**Fresh actual pinned BitBake metadata:** At merged source `283ddd9`, independent private parse-only env `/data/workspace/v851se-integration-metadata-20261121` (`source/meta-carplay` symbolic link to this existing Git worktree) executed `bitbake -p` successfully, loading **3,011 cached recipe entries** and reporting one nonfatal meta-python BBFILE_PATTERN warning, no errors. Independently executed `bitbake -e` for **all six** `v851s3-dtb`, `linux-sunxi`, `c2a-system-image`, `c2a-initrd-image`, `c2a-system-bundle`, `linux-yocto-fitimage`. `.ci/v851se-bitbake-metadata-contract.py` PASS on those *fresh* private env dumps: `quiet`, `INITRAMFS_IMAGE=""`, kernel Linux 7.2.13, actual EROFS/UBI persist/FIT bundle flags, and explicitly `rootfs_bootability_verified=false`, `flashable=false`. It **does not** build a rootfs, FIT or kernel. Private envs/reports are excluded from Git.

## Memory and root medium proof obligations (all still OPEN)

- **64 MiB physical** is `0x40000000..0x43ffffff`, exclusive end `0x44000000`. If and only if the requested 16 MiB CMA is actually reserved, the remaining nominal memory outside CMA is **48 MiB**—**not** a guarantee of free runtime RAM. Without current linked Linux Image/System.map and effective config, no kernel text/data/BSS, decompression scratch, frame buffers, Linux allocator or module footprint can be subtracted reliably. The FDT load *candidate* starts at `0x43000000`; it would conflict with a **hypothetical** top-16 MiB CMA region, but CMA may be placed elsewhere or fail, so neither collision nor safety is established. Existing FIT checker tests explicit ranges against FIT staging, SPL stack/heap/BSS and 64 MiB; actual production load/entry and dynamic allocations are not supplied.
- **External raw MTD EROFS option:** require physical stock NAND chip ID/erase/page/OOB geometry, ECC/bad-block mapping and independently recoverable partition boundaries, a kernel-visible MTD block device and verified EROFS mount/rootargs matched to exact FIT DTB. Source `CONFIG_MTD_BLOCK=y` does not establish a legitimate or safely mountable partition.
- **EROFS-in-UBI option:** require real UBI volume layout, verified ubiblock support and exact target Kconfig; source baseline **disables `CONFIG_MTD_UBI_BLOCK`**, so do not assume `root=/dev/ubiblock...` can work. A UBI volume called `persist` is not an EROFS root by its name and currently has hard-coded unverified geometry.
- **FIT-bundled EROFS/recovery option:** requires changing light FIT ramdisk contract, actual signed/hashed policy decision, source-matched compressed and decompressed EROFS/kernel sizes, complete SPL/U-Boot FIT load maps and runtime CMA/64 MiB budget. The existing FIT uses CRC32 hashes for corruption checks, **not authenticated secure boot**. A bundled recovery choice cannot be inferred safe from a synthetic FIT or 16 MiB budget.
- **No route currently accepted.** Rootless `quiet` prevents claiming absent `/dev/initrd` but does not tell the kernel how to mount `/`. Never guess `root=/dev/mtdblockN`, import unrelated reference PCB partitions, assert a fixed CMA top allocation, adopt AP country values or treat stock USB ENOMEM as firmware ABI validation.

## Reproducible offline acceptance introduced

New `.ci/v851se-root-medium-proof.py` reads **only six tracked source files**, refuses modified source contracts on machine/dt/memory/FIT/initramfs/CMA/UBI config geometry, and writes private JSON with all physical evidence flags explicitly **false**. Its **four test methods** in `.ci/tests/test_v851se_root_medium_proof.py` check the normal source contract and reject an invented root device/flash import, fake 128 MiB RAM, FDT outside DRAM, CMA drift, an enabled FIT ramdisk without review, unapproved UBI geometry and baseline ubiblock change. It is **source preflight**, not proof of physical NAND, true Linux target config or runtime success.

At this issue's combined source snapshot, **572 methods = 570 PASS, 2 expected skips**: integration 55 (54/1), boot 161 (160/1, with pinned native C SPI-NAND source harness and private synthetic FIT), kernel artifacts 51, machine config 6, gadget ABI fixtures 23, wireless real GNU ARM object tests 141, runtime source 1, stock USB **offline only** 126, actual DTC board fixtures 8. No live USB/ADB, kernel target compile, rootfs build, flash, staging or release action. Tests and exact source SHA make this a **completed offline evidence/no-go contract**, but all genuine root-medium/production ARM image/physical boot gates remain blocking. Detailed existing reports: `EXACT-HEAD-REVIEW-2026-11-21.md` and `PINNED-YOCTO-METADATA-2026-11-20.md`.

**Next dependency:** Kernel owner provides real source-matched Clang/LTO `.config`, Image/System.map, Module.symvers and module packages under its resource guards; stock USB owner supplies safe, separate *verified* NAND/partition evidence if available and permitted; coordinator selects a concrete root-medium design only after physical/provenance evidence. Integration must rerun the checker and effective BitBake/FIT after **any** authorised root/memory changes and must not turn this issue completion into a staging/release go-ahead.

## 09:20 AEDT integration-owned post-closure hardening (no new root proof)

The source-only checker previously accepted its expected direct assignments even if
later local BitBake `:append`/duplicate operations changed `C2A_APPEND`,
`C2A_BOOTARGS`, FDT load, FIT ramdisk, CMA or UBI image parameters. This is a
preflight bypass, **not** proof that any current image actually had those overrides.
The checker now requires one active unmodified local assignment for each
root-sensitive variable, exactly one valid DRAM memory node in each reviewed DTS,
unique Linux DTS bootargs sourced from `C2A_BOOTARGS`, no U-Boot DTS bootargs,
no unnoticed `fixed-partitions`, and unique baseline EROFS/UBI-block Kconfig
flags. Explicit tests reject duplicate DRAM nodes, extra DTS rootargs, absent
or commented-out machine includes, local override/append and duplicate flags.

Executed on unchanged machine/FIT/kernel source: integration 59 methods (58 PASS,
1 expected skip); boot 81 (75 PASS, 6 external-tool skips), runtime 1 PASS,
V851SE configuration checker PASS, Python compile PASS, `git diff --check`
PASS, new JSON preflight PASS. These are **141 source/host methods (134 PASS,
7 skips)**, not a rerun or replacement of the historical 572-method exact-head
matrix or private pinned six `bitbake -e` dumps. Inherited BitBake metadata
may still change independently; real target proof requires fresh source-matched
BitBake expansion and linked ARM artifacts. Physical and release gates unchanged.

Read-only review of newer USB-owned `work/v851se-stock-usb-debug@34ae1316f4a66056b38386c1630bf216d0bdc185`
(docs-only, not merged): two independent CRC-valid stock backups establish a
recovery UBI volume and legacy ARM recovery image, while the saved recovery
boot command refers to `extend` rather than that volume. Its 0x44800000 staging
value is not justified by the saved 0x40000000..0x44000000 Linux DRAM range;
bootloader translation and runtime RAM map remain unknown. Neither this stock
recovery evidence nor its ~8.8 MB reserved volume establishes a CatPlay
external EROFS root, verified NAND/ECC partition scheme, safe RAM recovery
load, or physical BootROM/USB entry. USB owner alone handles hardware.

Rhizome ISSUE-4 remains **done as a no-go source proof**, no new lease;
ISSUE-5 remains blocked by missing exact ARM target Image/.config/System.map,
modules, actual FIT/DTB/rootfs and 64 MiB placement. No hardware, compiler,
staging, peer branch or scheduling changes.
