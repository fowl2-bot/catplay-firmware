# V851SE offline port research — 2026-11-19

**Scope:** source and public-prior-art research, with **no dongle access, no private backup inspection, no flash/FEL/reboot or OOB probes**. Findings relate to the user's 64 MiB DDR2, 128 MiB SPI-NAND `v851se-yunlian-cp` target; analogous hardware is evidence, not proof of identity. All cited code was read at the named revision.

## 1. Strong physical NAND candidate — now compatible with observed geometry

Two independent software ID tables list **FORESEE F35SQA001G**, ID **`CD 71 71`**, as a **128 MiB** chip with **2,048-byte physical pages, 64-byte physical OOB and 128 KiB physical eraseblocks**:

- [TinyVision Linux 4.9.191 `physic/id.c`, lines 423–435](https://github.com/YuzukiHD/TinyVision/blob/356b94946a4887b721423f41711c7bc94fe74a18/kernel/linux-4.9/drivers/mtd/awnand/spinand/physic/id.c#L423-L435) — `SectCntPerPage = 4` (512-byte sectors), `PageCntPerBlk = 64`, `BlkCntPerDie = 1024`, `OobSizePerPage = 64`, on-die ECC type and bad-block flag policy.
- [XFEL `spinand.c` at `445e8aefe6914c85817cc9bd1d201629364b0ec6`](https://github.com/xboot/xfel/blob/445e8aefe6914c85817cc9bd1d201629364b0ec6/spinand.c#L160-L163) — same ID and geometry.

TinyVision's [simulated-multiplane config](https://github.com/YuzukiHD/TinyVision/blob/356b94946a4887b721423f41711c7bc94fe74a18/kernel/linux-4.9/drivers/mtd/awnand/spinand/Kconfig#L35-L54) doubles MTD-exposed page/OOB/block dimensions, matching the device's **4,096 / 128 / 256 KiB** read-only `MEMGETINFO` values. The earlier conclusion that the FORESEE candidate **conflicts with** our geometry is therefore incorrect. [CatPlay firmware issue #22](https://github.com/catplay-labs/catplay-firmware/issues/22) independently reports **this exact chip model** in a different V851SE/64 MiB/128 MiB dongle.

**Confidence:** high that this model and the simulated mapping *could* match, **not** that our actual NAND chip is FORESEE or that its stock kernel has the same compiled config. Do not change U-Boot's NAND ID, ECC or raw geometry on that basis alone.

## 2. Physical-block accounting explains all partition and boot copies

Conditional on physical **128 KiB blocks** and a 2:1 physical-to-MTD superblock mapping for `sys`:

| Stock MTD range | MTD size | Physical 128 KiB block indices | Physical blocks | Evidence |
|---|---:|---|---:|---|
| `boot0` `[0, 1 MiB)` | 1 MiB | 0–7 | 8 | Eight byte-identical 128 KiB slots, each checksum-valid `eGON.BT0` |
| `uboot` `[1, 4 MiB)` | 3 MiB | 8–31 | 24 | Three identical 1 MiB `sunxi-package` slots; each spans eight candidate blocks |
| `secure_storage` `[4, 5 MiB)` | 1 MiB | 32–39 | 8 | Existing ECC-corrected backup, not parsed or published |
| `sys` `[5, 128 MiB)` | 123 MiB | 40–1023 | 984 | 492 × 256 KiB MTD/UBI erase units = 984 candidate physical blocks |
| **Total** | **128 MiB** | **0–1023** | **1,024** | Exactly the F35SQA001G device capacity |

The prior on-device bad-block scan counted **512 MTD-visible erase units**, not a separately validated scan of all 1,024 physical blocks. Addresses in the UBI volume table are not raw NAND restore offsets.

This model matches TinyVision's [`sunxi-core.c` bootloader block selection](https://github.com/YuzukiHD/TinyVision/blob/356b94946a4887b721423f41711c7bc94fe74a18/kernel/linux-4.9/drivers/mtd/awnand/spinand/sunxi-core.c#L500-L544), which uses **physical** block sizes and allows its `ubootblks` parameter to override the default count. [Another V851SE/AIC8800 adapter](https://github.com/iglooom/aa-wireless-fw#bootloader-log) actually logs `UBOOT_START_BLK_NUM 8 UBOOT_LAST_BLK_NUM 32` and `aw-ubi-spinand.ubootblks=24`. This is a close corroboration, **not a verified boot ROM map for our board**.

**Immediate port consequence:** the experimental [`v851se_yunlian_defconfig`](../meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig) uses `MFR=0xd8`, `DEVID=0x81`, 4 KiB raw pages/128 B spare/256 KiB blocks, `FIRST_BLOCK=4` and `BLOCK_COUNT=12`. These were chosen from the **MTD logical** view. Its SPI-NAND SPL loader issues **direct physical SPI commands** ([CatPlay's SPL loader patch](../meta-sunxi/recipes-bsp/u-boot/files/v851s3/spl/0039-sunxi-spinand-spl-loader.patch)). Therefore the raw geometry, chip ID and physical block numbers are **unverified placeholders**; CI passing only means those placeholders are mutually consistent. Do not reinterpret them as safe or working without chip identity and a separate boot flow review.

## 3. BootROM, FEL and potential RAM-only route

The [Allwinner V851S/V851SE datasheet Rev 0.1 (2022), §3.5](https://bbs.aw-ol.com/assets/uploads/files/1664112156052-c55b9458-9847-4731-873e-c98d352589ea-v851s-amp-v851se_datasheet_v0.1.pdf) documents BootROM's FEL mode, boot-medium priority and a **FEL-select pin**; pin-low at normal ROM start selects mandatory upgrade. Boot-medium order can vary with GPIO/eFuse settings; GPIO selection `00` tries SPI0 NAND before USB. The datasheet describes capabilities of the **silicon**, not any demonstrated user-accessible entry method on the dongle. Do not erase the valid boot medium in order to force ROM fallback.

Our existing [CatPlay FEL recovery patch](../meta-sunxi/recipes-bsp/u-boot/files/v851s3/fel/0036-v851s-fel-recovery-flow.patch) is **not a substitute** for ROM-level access: the RTC flag/recovery mechanism relies on the experimental SPL or U-Boot executing and cannot recover a failure that prevents loading SPL. It remains compile-only. Its own source notes that the RTC request must be disarmed by successful startup.

Prior art for *eventual* RAM-only work: [SyterKit at pinned revision](https://github.com/YuzukiHD/SyterKit/tree/61ac087b0ffd) has `boards/tinyvision/configs/sram_defconfig` (`CONFIG_SPL_FEL_TEXT_BASE=0x28000`) and an SRAM hello-world, USB test and SoC support. A 64 MiB TinyVision V851SE board is listed, but **its pinmux, DRAM settings and USB wiring are not proven to match Yunlian**. [AWBoot](https://github.com/szemzoa/awboot) also supports V851S FEL variants. Reuse these instead of inventing a NAND or ROM protocol; study source and licenses before any testing.

**Recovery gate remains closed:** A credible path requires a verified way into ROM FEL, safe *RAM-only* execution and communication over the dongle's actual USB wiring, known chip and ECC/boot format, and a separately reviewed restore procedure. Compiled FEL examples are *not* demonstrated recovery.

### XFEL is not automatically a read-only tool

In [XFEL's pinned `spinand.c`](https://github.com/xboot/xfel/blob/445e8aefe6914c85817cc9bd1d201629364b0ec6/spinand.c), `spinand_helper_init()` resets the chip and, if protection register `0xA0` is nonzero, **writes `0x00` with `SET_FEATURE`**. This is a hardware configuration change even without an erase/program command. The utility's SPI-NAND identification support is useful prior art, but do not classify every XFEL command as a non-mutating ID probe without reviewing its exact command path and effects. Never initiate an XFEL action in this research stream.

## 4. Current AIC8800D80 SDIO Wi-Fi prior art — AP support is the blocker

The [2026-11-16 **v5** patchset](https://kernelthread.org/t/179481380235.4.7388336477392853157%40bedmex.com) for `wireless-next` supports AIC8800D80 U02 and D80N in **station mode**, with reported real-hardware scan/connect, throughput and extended traffic validation. **AP/P2P/monitor/mesh are explicitly disabled in the selectable configuration**. Wireless CarPlay dongle operation typically needs SoftAP; the v5 series therefore **does not replace** the existing out-of-tree AIC8800 support in our CatPlay build as-is. The submission is under review, not a known merged stable driver, and it does not bundle firmware. The existing CatPlay recipe is [`meta-carlinkit-mini/recipes-bsp/aic8800/aic8800_git.bb`](../meta-carlinkit-mini/recipes-bsp/aic8800/aic8800_git.bb).

Follow upstream development; compare the existing driver's actual AP functionality and firmware licensing against this modern base before selecting a port. Do not switch the Yocto recipe solely because v5 is newer.

## 5. Safe next offline work (in order)

1. **Boot-chain proof-of-format**: compare the public vendor boot0/U-Boot source with the byte-verified *private* copy layout without uploading private data; model ROM block scan and how `sunxi-package` is passed to the next stage. Existing `sunxi-fw` is the first offline inspection tool to assess, not a new parser by default.
2. **Reproducible build**: assemble candidate full-image and manifest artifacts in CI with provenance, memory bounds and an explicit **NOT FLASHABLE** marker, separately from the existing DT smoke. Do not create a public stock-image artifact.
3. **Driver and runtime dependency matrix**: identify required USB device-mode, SDIO Wi-Fi AP/BT, I²C authentication, audio and graphics kernel features from public CatPlay recipes; distinguish what compiles from what can be validated only on hardware.
4. **Later, explicitly authorised hardware work only**: check the existing read-only sysfs NAND `/arch` and `/version` diagnostic to confirm or refute `CD 71 71`; no OOB ioctls or new probe code. Then review a RAM-only FEL proof that cannot touch NAND. No timing or need for the device is assumed by this document.

No further device diagnostics were performed to produce this report.
