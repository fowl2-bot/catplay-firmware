# V851SE: BSP and prior-art research

Research date: 2026-11-18. Purpose: identify existing code and documentation before any more custom NAND tooling. All device contents remain private; no flashing.

## Sources

1. DongshanPI V851S TinaSDK board overlay: https://github.com/DongshanPI/Yuzukilizard-v851s-TinaSDK
   - Actual files: brandy/brandy-2.0/u-boot-2018/configs/sun8iw21p1_defconfig; device/config/chips/v851s/configs/lizard/{board.dts,uboot-board.dts,env.cfg,sys_config.fex}; kernel/linux-4.9/drivers/mtd/awnand/spinand/physic/id.c.
   - This is not the complete SDK. Its README documents a separate approximately 11 GB Tina archive.
   - Critical mismatch: all 21 models in the publicly included ID table have 2 KiB page/64 B OOB definitions, whereas the target reports 4 KiB page/128 B OOB. No exact chip identified. This file alone is insufficient to debug the target vendor driver's OOB handling.
2. Allwinner official V853 Tina Linux documentation: https://docs.aw-ol.com/v853/en/study/study_1tina/
   - Explains brandy Boot0/U-Boot, kernel, device configurations, firmware tools, and source layout. Look up the corresponding V851SE/sun8iw21 version before assuming an API or a chip setting.
3. Public V851SE + AIC8800 wireless adapter firmware/boot log: https://github.com/iglooom/aa-wireless-fw
   - Highly significant match: 1 MiB boot0, 3 MiB uboot, 1 MiB secure_storage, 123 MiB sys; 492 PEBs; 256 KiB PEB / 252 KiB LEB; 4096 minimum I/O, VID at 2048, data at 4096.
   - Nine matching UBI volume IDs/names: mbr, boot-res, env, env-redund, boot, rootfs, rootfs_data, recovery, UDISK.
   - Boot log says U-Boot 2018.07, 64 MiB DDR2 and NAND bootloader scan blocks 8–32. Similar lineage, NOT proven identical hardware or safe recovery instructions.
4. V851SE SPI-NAND boot support threads: https://bbs.aw-ol.com/topic/2991/v851se-%E4%BF%AE%E6%94%B9%E4%B8%BA-spi-nand-flash-%E6%97%A0%E6%B3%95%E6%AD%A3%E5%B8%B8%E5%90%AF%E5%8A%A8 and https://bbs.aw-ol.com/topic/6416/%E6%B1%82%E9%97%AE-v851se-tinyvision-%E4%BF%AE%E6%94%B9%E4%B8%BAspi-nand-flash-%E6%B2%A1%E6%9C%89root%E7%99%BB%E5%BD%95
   - Allwinner boot logs and environment examples; check setargs_nand / setargs_mmc, UBI root and board config before inventing new boot flow.
5. sunxi-fw (https://github.com/apritzel/sunxi-fw): existing offline image inspection for vendor Boot0/eGON, PhoenixSuite and U-Boot image forms. Test against PRIVATE backup copies; do not assume support for the specific sunxi-package container.
6. SyterKit (https://github.com/YuzukiHD/SyterKit): bare-metal sun8iw21, DRAM and USB/FEL-related examples; useful for eventual SRAM/DRAM execution, not an already verified restore route.
7. Existing CatPlay firmware and engine: https://github.com/catplay-labs/catplay-firmware and https://github.com/catplay-labs/catplay . Reuse upstream work for V851S and only bridge proven V851SE board differences.

## Required next steps

1. Get the full relevant vendor Linux 4.9 awnand SPI-NAND driver implementation, not just its ID table. Inspect MTD read_oob and mtdchar ABI against the EINVAL / segfault history. No more OOB calls until reviewed.
2. Identify the exact 4 KiB/128 B NAND chip from read-only stock logs and identifiers; avoid guessing from adjacent models.
3. Compare Boot0/U-Boot redundancy against the public V851SE boot scan, vendor documentation and existing sunxi-fw utilities. Do not equate ECC-corrected data with restorable physical NAND.
4. Continue build-only V851SE CatPlay port on the existing Yocto layer. Keep flashing and FEL gates closed until a separately verified recovery process exists.
5. Review licensing before importing source or redistributing proprietary binaries.

**Process rule:** prior-art and source review, then hardware evidence comparison, then minimal-gap implementation. Avoid custom replacements until those steps are documented.
