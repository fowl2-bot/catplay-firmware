# CatPlay candidate-image planning — non-flashable hypotheses

This is a **research plan, not a firmware image**. We deliberately have NOT generated an installable `.swu`, `c2aota`, bootloader, or recovery payload. We cannot establish safe boot without board-specific DRAM, flash and boot-ROM/recovery validation.

## First dongle: V851SE (ARM32 / Tina Linux)

**Observed directly from uploaded stock firmware:**

- `firmware.swu` is CRC-CPIO / SWUpdate, containing `sw-description`, `recovery`, `kernel`, `rootfs`.
- Recovery is a legacy U-Boot ARM/Linux 4.9.191 image. Header and body CRCs verify.
- `kernel` is an Android **boot-image container** with `board_name=v851se-perf1` and `page_size=2048`. This does not imply Android OS; manufacturer runs Tina Linux.
- The `sw-description` stages are `upgrade_recovery` → `upgrade_kernel` → `upgrade_usr`. **Recovery is replaced first**. This is NOT a safe shortcut for experimental flashing.
- Combined stock image has a gzip-compressed SquashFS rootfs; all CPIO item checksums pass.

**Relevant existing upstream work:** [CatPlay V851S](https://github.com/catplay-labs/catplay-firmware/blob/master/docs/V851S.md) targets commonly 128 MB **V851S3** hardware, with experimental SPI-NAND U-Boot and a known specific NAND whitelist. The docs warn that vendor backup/restore is not automatic and flashing may be one-way. The manufacturer's V851SE board is **not identified as the supported Wooboobox T2**.

**Candidate non-flashable tasks:**

1. Compare the vendor `v851se-perf1` kernel / device-tree configuration against CatPlay's V851S3 DTS: clocks, DRAM, USB OTG, NAND, AIC8800 and G2D.
2. Determine physical RAM / NAND identity from authenticated read-only shell or trustworthy chip documentation; do not silently assume 64 MB.
3. Identify boot-ROM FEL semantics and a RAM-only recovery path **specific to this board**, without overwriting NAND.
4. Prepare a *board-specific defconfig / DTS patch* and build offline. Keep the result labelled `NOT FOR FLASHING` until hardware recovery testing passes.
5. Benchmark decoder → G2D → encoder and retained CarPlay passthrough *after* a safe temporary boot can be demonstrated.

## Second dongle: AX1800, not AX1800M (MIPS32 / Ingenic X1600)

**Observed directly from both AX images:**

- 128 KiB vendor OTA header, MIPS `xImage` (`Linux-4.4.94`) + LZO SquashFS rootfs.
- Embedded image MD5s and all U-Boot header/body CRCs verify.
- File packaging and earlier factory-scripts inspection indicate NAND OTA with separate kernel/rootfs sections; exact live flash layout is still unverified.

**Critical upstream distinction:** [CatPlay Mini Ultra docs](https://github.com/catplay-labs/catplay-firmware/blob/master/docs/Carlinkit%20Mini%20Ultra.md) document **AX1800M with 16 MiB NOR**, explicitly saying older **AX1800 NAND is unsupported** by that flashing package. Sharing the X1600 processor does **not** make images interchangeable.

**Candidate non-flashable tasks:**

1. Compare stock AX1800 NAND partition map with the AX1800M NOR DTS to identify required changes.
2. Identify boot mode, NAND ECC/UBI support and USB recovery first; do not repurpose the NOR bootloader or flash tool.
3. Prepare a separate AX1800 NAND board definition and no-flash build only after deriving a trustworthy map.

## Earlier findings worth exploiting later

- CatPlay's Rust `OverlayManager` can switch between the iPhone's encoded video and locally generated H.264 UI; a **clock-region long-press dashboard switch** is lower risk than full compositing.
- V851 family G2D 2D acceleration is promising for split-screen after live device nodes / driver/codec pipeline are verified. We have not measured 800×480 at 30 fps on this exact board.
- CatPlay already uses BlueZ via D-Bus and has RFCOMM helper code; BLE OBD2 integration still needs driver coexistence tests.
- Both images have vendor USB/ADB components, but **ADB is not known to be running or accessible** on either stock device.

## Gating evidence required before producing a flashable image

- [ ] Confirm exact SoC/package, RAM and NAND/NOR identities.
- [ ] Obtain a trusted backup of the full flash layout, including bootloader and factory partitions.
- [ ] Demonstrate a working restore route with no dependency on the current OS still booting.
- [ ] Confirm board-specific kernel, device tree, power sequencing and MFi interface.
- [ ] Validate recovery without a write and prove target/partition layout matches.
- [ ] Make a deliberate, user-approved decision to flash.

No steps in this package satisfy those gates by themselves.
