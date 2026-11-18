# Stream 1: Boot chain & recovery (offline)

Branch: work/v851se-boot. Coordinator: port/v851se-i2c and docs/agents/v851se/COORDINATION.md.
**Never touch a dongle. No hardware FEL attempts, OOB ioctl probes, NAND writes, bootloader installation, or speculative restore instructions.**

## First reading
- docs/V851SE-BACKUP-RECOVERY.md, docs/V851SE-OFFLINE-RESEARCH-2026-11-19.md, docs/V851SE-OOB-SOURCE-TRACE.md, docs/V851SE-REFERENCE-LOCK.md.
- references/tinyvision-356b949, references/syterkit-61ac087, references/xfel-445e8ae, references/sunxi-fw-2e2aaf4, references/aa-wireless-10926ea. These branches carry whole original upstream history; do not merge.
- Current experimental U-Boot is **compile-only** and contains unverified raw NAND model/geometry: meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig. Stock virtual MTD geometry may be a 2x transformation of 2 KiB/64 B/128 KiB physical geometry.

## Own
- meta-sunxi/recipes-bsp/u-boot/** and build-only boot-chain scripts/tests in a new boot-specific .ci/ path.
- docs/V851SE-BOOT-* documentation (new files). Own boot/STATUS.md and boot/MESSAGES.md.

## Do
1. Compare upstream source (Allwinner Boot0 / sunxi-package, CatPlay SPL FIT loader, vendor boot scan) and known exact offline device facts. Distinguish each hypothesis, source pin and physical-vs-virtual address. Avoid new parsers if sunxi-fw can do it.
2. Map physical SPI-NAND and boot image formats and what the existing SPL actually expects. Identify real incompatibilities in NAND raw geometry, ECC, candidate ID and sequence without silently substituting FORESEE as the proven target chip.
3. Produce meaningful **build-only** improvements, static tests and synthetic fixtures. Investigate FEL entry/USB/RAM-only path from source, explicitly identifying why a kernel/bootloader recovery hook cannot replace ROM access.
4. Report a concrete independently testable restore/boot gate; do not assert a recovery procedure is proved.

## First deliverable
A documented BootROM -> Boot0 -> U-Boot -> kernel model, a tested offline/check-only improvement, and prioritized blockers. Commit, push, update STATUS and send cross-stream requests via MESSAGES.

## Excluded
Linux/DTS (kernel), AIC8800 (wireless), CatPlay engine (runtime), full Yocto image/CI orchestration (integration). Any device contact or private stock image upload.
