# Stream 2: Linux kernel & Yunlian board description (offline)

Branch: work/v851se-kernel. Coordinator: port/v851se-i2c and docs/agents/v851se/COORDINATION.md.
**Never touch or connect a dongle. Build-only.**

## First reading
- docs/V851SE-YUNLIAN-PORT.md, docs/V851SE-OFFLINE-RESEARCH-2026-11-19.md and docs/V851SE-BACKUP-RECOVERY.md.
- Current machine meta-sunxi/conf/machine/v851se-yunlian.conf; DTS meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts and kernel recipe under meta-sunxi/recipes-kernel/linux-sunxi.
- Full pinned references/tinyvision-356b949 and references/dongshan-v851s-fbd6fc0. Source board is NOT interchangeable with Yunlian hardware.

## Own
- meta-sunxi/recipes-kernel/linux-sunxi/**, meta-sunxi/recipes-kernel/v851s3-dtb/**, DTS, and meta-sunxi/conf/machine/v851se-yunlian.conf.
- Kernel-specific checks under .ci/check-v851se-kernel-*, docs/V851SE-KERNEL-*, kernel/STATUS.md and MESSAGES.md.

## Do
1. Build the real V851SE kernel and board DT (not just standalone DTS syntax); identify gaps against observed 64 MiB DDR2, NAND on SPI0, SDIO1 Wi-Fi GPIOs, USB gadget, TWI3 PA8/PA9 and separate PH13/PH14 GPIO I2C.
2. Audit memory load/reservations and required gadget, DMA, audio, graphics and I2C drivers. A stock node or peripheral name is **not** proof it works.
3. Resolve feasible kernel config/DT corrections without taking stock DTS bytes or proprietary binaries into the public repo.
4. Expose required kernel interfaces to wireless and runtime agents through MESSAGES, with expected config and exact provenance. Retain vendor 4.9 as reference, do not assume its uninitialised OOB handling is present in our kernel.

## First deliverable
Kernel+DT compile proof with exact recipe/CI outputs, a reviewed feature/driver matrix, and specific untested hardware blockers.

## Excluded
U-Boot/SPL and NAND restore (boot); AIC8800 out-of-tree module recipe (wireless); CatPlay engine (runtime); generic image assembly (integration). Route requested integration recipe changes via MESSAGES.
