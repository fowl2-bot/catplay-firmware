# V851SE: BSP and prior-art research

Research date: 2026-11-18. Purpose: identify existing code and documentation before any more custom NAND tooling. All device contents remain private; no flashing.

## Sources

1. DongshanPI V851S TinaSDK board overlay: https://github.com/DongshanPI/Yuzukilizard-v851s-TinaSDK
   - Actual files: brandy/brandy-2.0/u-boot-2018/configs/sun8iw21p1_defconfig; device/config/chips/v851s/configs/lizard/{board.dts,uboot-board.dts,env.cfg,sys_config.fex}; kernel/linux-4.9/drivers/mtd/awnand/spinand/physic/id.c.
   - This is not the complete SDK. Its README documents a separate approximately 11 GB Tina archive.
   - Its ID-table entries have 2 KiB physical page / 64 B OOB definitions. This is **not necessarily a mismatch** with the target's *MTD-exposed* 4 KiB/128 B geometry: the vendor driver can double physical dimensions by simulating multi-plane NAND. Exact chip ID remains unknown.
2. **Full V851SE-era Allwinner kernel + board SDK sources:** https://github.com/YuzukiHD/TinyVision
   - Full [Linux **4.9.191** source](https://github.com/YuzukiHD/TinyVision/tree/main/kernel/linux-4.9), matching the stock kernel's version number but **not proven to be the exact vendor revision/config**. Driver sources: `drivers/mtd/awnand/spinand/{sunxi-core.c,sunxi-debug.c,physic/{id.c,ops.c,cache.c}}`; corresponding `drivers/mtd/{mtdchar.c,mtdcore.c,mtdpart.c}`.
   - **Explains the apparent geometry contradiction.** `CONFIG_AW_SPINAND_SIMULATE_MULTIPLANE` defaults to `y`; the driver explicitly doubles 2 KiB physical pages, 64 B OOB and 128 KiB physical eraseblocks to the 4 KiB/128 B/256 KiB values exposed to MTD. The driver uses *physical* layout for the early boot partitions and merged *logical* layout for `sys`. This hypothesis also fits the eight 128 KiB-spaced Boot0 copies. Stock config/chip remains unconfirmed.
   - **OOB failure source lead:** `mtdchar_readoob()` declares `struct mtd_oob_ops ops;` without zeroing `ops.len`; `mtdcore.c` resets only returned lengths, and `aw_spinand_read_oob()` subsequently reads `ops->len`. This is a plausible `EINVAL`/crash cause. Also present in mainline Linux v4.9, whereas modern mainline initialises the structure. Do not retry OOB calls just to validate.
   - Read-only sysfs **`/sys/nand_driver0/arch`** (if compiled into the stock kernel) gives `Model`, `NandID`, physical sector/page/block geometry and manufacturer; `/sys/nand_driver0/version` exposes driver revision. This is much safer than a custom SPI READ-ID implementation.
   - ECC-protected user OOB is 16 B **per physical page** in this driver by default, not all raw spare bytes. A 128-byte OOB ioctl return does not prove a whole raw logical page's spare was recovered.
   - See the expanded source analysis in [V851SE-BACKUP-RECOVERY.md](V851SE-BACKUP-RECOVERY.md). Vendor/kernel source files are GPL-2.0; check per-file licensing rather than relying on top-level repository metadata.
3. Allwinner official V853 Tina Linux documentation: https://docs.aw-ol.com/v853/en/study/study_1tina/
   - Explains brandy Boot0/U-Boot, kernel, device configurations, firmware tools, and source layout. Look up the corresponding V851SE/sun8iw21 version before assuming an API or a chip setting.
4. Public V851SE + AIC8800 wireless adapter firmware/boot log: https://github.com/iglooom/aa-wireless-fw
   - Highly significant match: 1 MiB boot0, 3 MiB uboot, 1 MiB secure_storage, 123 MiB sys; 492 PEBs; 256 KiB PEB / 252 KiB LEB; 4096 minimum I/O, VID at 2048, data at 4096.
   - Nine matching UBI volume IDs/names: mbr, boot-res, env, env-redund, boot, rootfs, rootfs_data, recovery, UDISK.
   - Boot log says U-Boot 2018.07, 64 MiB DDR2 and NAND bootloader scan blocks 8–32. Similar lineage, NOT proven identical hardware or safe recovery instructions.
5. V851SE SPI-NAND boot support threads: https://bbs.aw-ol.com/topic/2991/v851se-%E4%BF%AE%E6%94%B9%E4%B8%BA-spi-nand-flash-%E6%97%A0%E6%B3%95%E6%AD%A3%E5%B8%B8%E5%90%AF%E5%8A%A8 and https://bbs.aw-ol.com/topic/6416/%E6%B1%82%E9%97%AE-v851se-tinyvision-%E4%BF%AE%E6%94%B9%E4%B8%BAspi-nand-flash-%E6%B2%A1%E6%9C%89root%E7%99%BB%E5%BD%95
   - Allwinner boot logs and environment examples; check setargs_nand / setargs_mmc, UBI root and board config before inventing new boot flow.
6. sunxi-fw (https://github.com/apritzel/sunxi-fw): existing offline image inspection for vendor Boot0/eGON, PhoenixSuite and U-Boot image forms. Test against PRIVATE backup copies; do not assume support for the specific sunxi-package container.
7. SyterKit (https://github.com/YuzukiHD/SyterKit): bare-metal sun8iw21, DRAM and USB/FEL-related examples; useful for eventual SRAM/DRAM execution, not an already verified restore route.
8. Existing CatPlay firmware and engine: https://github.com/catplay-labs/catplay-firmware and https://github.com/catplay-labs/catplay . Reuse upstream work for V851S and only bridge proven V851SE board differences.

## Required next steps

1. **Full vendor 4.9.191 driver source located and inspected.** Next compare it against our running device's version/config and historical logs. Treat uninitialised `ops.len` as a leading hypothesis rather than an established stock binary diagnosis. No more OOB calls.
2. Check the vendor-provided **read-only** `/sys/nand_driver0/arch` and `version` metadata if available; identify the **physical**, not MTD-virtualised, NAND model and geometry. Avoid guessing from adjacent models.
3. Compare Boot0/U-Boot redundancy against the public V851SE boot scan, vendor documentation and existing sunxi-fw utilities. Do not equate ECC-corrected data with restorable physical NAND.
4. Continue build-only V851SE CatPlay port on the existing Yocto layer. Keep flashing and FEL gates closed until a separately verified recovery process exists.
5. Review licensing before importing source or redistributing proprietary binaries.

**Process rule:** prior-art and source review, then hardware evidence comparison, then minimal-gap implementation. Avoid custom replacements until those steps are documented.
