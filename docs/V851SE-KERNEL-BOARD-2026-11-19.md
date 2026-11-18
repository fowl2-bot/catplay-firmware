# V851SE Yunlian Linux / board configuration (offline checkpoint)

**Safety:** Experimental CatPlay V851SE board only; **not flashable, bootable, or hardware-validated**. No dongle was accessed. The stock FDT is private and is neither embedded nor required by this work.

## Source and evidence

- Linux: `meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb` pins **Linux 7.2.13**, `SRCREV=3c172eede0d6b889ead876f45cc843070209208f` plus CatPlay patches. SoC DTSI: `.../files/arch/arm/boot/dts/allwinner/sun8i-v853.dtsi`.
- Machine: `meta-sunxi/conf/machine/v851se-yunlian.conf`; standalone device tree: `meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts`. Reference config (`v851s_defconfig`) is shared with the **different** Wooboobox PCB.
- Observed hardware evidence: `docs/V851SE-YUNLIAN-PORT.md` (stock FDT summaries, 2026-11-17) and `docs/V851SE-OFFLINE-RESEARCH-2026-11-19.md`. The observed stock 4.9.191 platform is **not** proof that the CatPlay 7.2 drivers work.
- Reference driver and FIT behavior: `meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/spi/0002-*.patch` and `0003-*.patch`; `meta-sunxi/conf/machine/include/v851s3/kernel.conf`.

## Board/driver matrix

| Subsystem | Stock observation / board wiring | CatPlay 7.2 source configuration | Evidence and validation gap |
|---|---|---|---|
| RAM / DMA / CMA | 64 MiB physical DDR2, `[0x40000000,0x44000000)` | DTS 64 MiB; `CONFIG_DMA_SUN6I=y`; board override reduces inherited CMA **32 → 16 MiB** | Source and standalone DTB only. 16 MiB is provisional; no runtime allocator or VE workload data. Verify resolved `.config` and RAM/FDT overlap at boot. |
| SPI-NAND | SPI0 `0x04025000`, PC0–PC5, stock sample mode **1**, delay tap **27**; SPIF disabled | `CONFIG_SPI_SUN6I=y`, `CONFIG_MTD_SPI_NAND=y`, `CONFIG_MTD_UBI=y`; board DTS adds mode/delay; SPIF off | Standalone DTB verified. No confirmed NAND JEDEC ID, physical ECC/OOB/geometry, bad-block restore, or known-working 7.2 chip driver. **Never use the reference flash layout.** |
| SDIO Wi-Fi | SDIO1 at `0x04021000`; documented PE0–PE4; PA11 `wlan_regon`, PE9 `chip_en` | `CONFIG_MMC_SUNXI=y` (previously a module), `CONFIG_CFG80211=y`, `CONFIG_PWRSEQ_SIMPLE=y`, Wi-Fi reset/regulator and 4-bit pinctrl | Shared DTSI assigns **PE0–PE5** (six signals). Difference from the five documented stock pins needs a raw pinctrl-group check **later**; neither SDIO enumeration nor AIC8800 firmware/AP works proven. |
| I²C: hardware TWI3 | PA8/PA9 mux 4, stock `i2c-3`, FM11 at 0x57 | `CONFIG_I2C_MV64XXX=y`; board pinctrl+alias to `i2c3` | DTB compiled and pinctrl resolved. FM11 function/driver remains unknown; intentionally no guessed client node. |
| I²C: GPIO bus | Separate PH13/PH14 stock GPIO-I²C adapter exposed as `i2c-0` | Machine `CONFIG_I2C_GPIO=y`; `i2c0` alias and open-drain GPIOs | Source/DTB checked; GPIO polarity and live adapter enumeration **not** tested. Do not assume an MFi device or address on either bus. |
| USB gadget / CarPlay link | Physical USB controller, stock device function details not established | `CONFIG_USB_MUSB_HDRC=y`, `USB_MUSB_SUNXI=y`, gadget/configfs/ACM/NCM built in; `usb_otg` peripheral; PHY enabled | This is **MUSB, not DWC2** (DWC2 patches in recipe are other-platform code). No endpoint enumeration, role-switch, throughput or host compatibility validation. |
| Bluetooth UART | Stock UART2 PE10–PE13 | `CONFIG_BT_HCIUART=m`, `CONFIG_BT_HCIUART_AIC=y`, H4/serdev; UART2 DTS `max-speed=<115200>`, RTS/CTS | The checked-in AIC serdev patch explicitly reads `max-speed` and `uart-has-rtscts`, overriding its 1,500,000 bps default; source/DTB match but driver/module load and baud/RTS/CTS need hardware tests; UART2 operation not established. |
| Video engine / graphics | No known screen/display requirement for the headless relay | Cedrus/video driver configured; `&ve` enabled, but `CONFIG_DRM` and `CONFIG_FB` **off** | Kernel video-engine support does **not** imply graphics compositing or display overlay capability. VE DMA consumption may require revising CMA. |
| ALSA / audio | CarPlay audio transported through protocol/USB rather than a confirmed board codec | `CONFIG_SOUND` **off** | No ALSA board codec; runtime must confirm it does not need one. Do not infer audio playback support. |
| Kernel image / FIT | Bootloader path not verified; 64 MiB RAM | Entry point `0x40008000`, provisional FDT placement `0x43000000` | FDT is within RAM and 48 MiB above base, but kernel Image size/BSS, reservations, initramfs, FIT/SPL and firmware layout need real build+safe boot validation. |

## Validation on this branch

- `python3 .ci/check-v851se-config.py` — **PASS** (existing hardware consistency checks).
- Existing [V851SE static Actions run #44338534817](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44338534817), targeting `08e1d9e`, **PASS** (existing hardware checks; it does not yet invoke the new kernel validators).
- `python3 .ci/check-v851se-kernel-config.py` — **PASS** (source/feature/board override checks; does not resolve Kconfig dependencies).
- `python3 -m py_compile .ci/check-v851se-kernel-{config,dtb}.py` — **PASS**.
- **Standalone DT source compile:** GCC 12.2 preprocessor + DTC 1.6.1 on the DawnHA host. Used checked-in public `sun8i-v853.dtsi`, extracted the four V853 CCU/reset headers from the checked-in `0006-clk-sunxi-ng-add-V853-V851S-CCU-support.patch`, and used other public binding headers from `torvalds/linux` master at `20eef29b7c8465ac98d7dd6d6f2ac07a8d8056ca`. Preprocess with `cpp -nostdinc -I <headers> -I <board-dtsi-dir> -undef -D__DTS__ -x assembler-with-cpp`, then `dtc -I dts -O dtb`. Produced **15,347-byte** DTB, SHA-256 `afc43399a79f2247e86281e9e9ce0c08cc8643cfb6dc78360cb006488db51c13`. Two nonfatal **inherited DTSI** warnings about missing `#address-cells` on pinctrl/interrupt-controller providers; no fatal errors. This is *not* a bit-for-bit Yocto-kernel-DTB proof: source baseline headers were mixed for the standalone test.
- `python3 .ci/check-v851se-kernel-dtb.py <compiled-public-v851se-yunlian.dtb>` — **PASS**. Reuses `tools/carlinkit-diag/dtb-summary.py`'s FDT parser; asserts compiled RAM, SPI sample settings and no partitions, GPIO/SDIO pinctrl, two I²C aliases, Wi-Fi GPIOs and USB gadget mode.
- **Full patched kernel build `virtual/kernel` plus `v851s3-dtb`: NOT YET RUN** on this branch. DawnHA shell lacks Docker/BitBake/compiler and existing Yocto Actions target the bootloader or standalone DT recipe, not the *work/v851se-kernel* kernel. A build request is in `docs/agents/v851se/kernel/MESSAGES.md`.

## Required Yocto proof (integration-owned CI)

After the integration stream wires a **build-only** branch dispatch, use existing `.ci/build-fw.py` and pinned CatPlay engine bundle with `--machine v851se-yunlian --targets virtual/kernel v851s3-dtb` in the pinned Docker BitBake image. Preserve logs and capture the **resolved** `linux-sunxi` `.config`, `Image`, `System.map`, and resulting `v851se-yunlian.dtb`; run both new checks against that output and review any kernel `olddefconfig` changes. Do not package or publish as flashable. A green source/DT smoke test does not prove a valid kernel build, module ABI, AIC firmware support, boot, NAND restore or CarPlay.

## 08:50 AEDT coordinator checkpoint — integration of machine/toolchain policy

The integration branch at `22d12c5` added **only** `PREFERRED_PROVIDER_libgcc:v851se = "compiler-rt"` to this kernel-owned machine file. It is required because the Cortex-A7 board's `armv7a` tune does not match the existing `:armv7ve` provider override. [Full-image run #44396037924](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44396037924) no longer reproduced the `libgcc` / `compiler-rt` sysroot collision. The **new** first failing task was `libstd-rs_1.94.1:do_compile`: LLVM could not soften an operand and inline `.thumb` failed under `arm-oe-linux-musleabihf`. Kernel branch now preserves the exact **V851SE-specific** provider preference independently; it does not modify the shared distro and does not fix Rust itself. The coordinator retains integration ownership of subsequent toolchain work. Do not overwrite this preference during conflict resolution or merge whole stream branches automatically.

### Post-build proof contract

The repository now includes `.ci/check-v851se-kernel-artifacts.py` in addition to the existing static source and compiled-DTB checks. Once integration has a completed `virtual/kernel` and `v851s3-dtb` run using **the combined reviewed V851SE machine changes**, pass the **actual** kernel outputs, not base defconfig or synthetic placeholders:

```sh
python3 .ci/check-v851se-kernel-artifacts.py \
  --config /actual/linux-sunxi/build/.config \
  --image /actual/arch/arm/boot/Image \
  --system-map /actual/linux-sunxi/build/System.map \
  --dtb /actual/v851se-yunlian.dtb
```

The paths above are placeholders; discover exact BitBake paths from `bitbake -e linux-sunxi` (`B`, `D`, `DEPLOY_DIR_IMAGE`) and the task logs. The script fails on missing/duplicate required resolved symbols, unexpected MUSB/SDIO/configfs/NAND flags, CMA other than 16 MiB, missing/mismatched compiled board DT, malformed `System.map`, and kernel `Image` or linked BSS/`_end` extending into the **provisional** FDT address `0x43000000`. It checks that FDT bytes fit below the end of physical RAM `0x44000000`, hashes outputs and prints exact bounds. This is only an **offline artifact contract**; it cannot prove that FIT/U-Boot/SPL/initrd allocations or Linux runtime memblock/CMA reservations are safe.

Run host fixture checks with `python3 .ci/check-v851se-kernel-artifacts-test.py -v` (9 positive/negative tests). An end-to-end *host-only synthetic* invocation, using a standalone-compiled public DTB plus a deliberately fabricated Image, `.config` and `System.map`, exercised the actual DTB parser. This synthetic test **must not** be reported as a real Linux kernel build or boot success.

### Linux ARM mode versus Rust userspace ISA

The shared V851S defconfig describes `CONFIG_CPU_V7=y`, `CONFIG_ARM_THUMB=y`, `CONFIG_AEABI=y`, `CONFIG_VFP=y`, `CONFIG_VFPv3=y`, `CONFIG_NEON=y`, with `# CONFIG_THUMB2_KERNEL is not set`. The latter is **not** evidence that Cortex-A7 userspace cannot execute Thumb-2: it only determines the *kernel image* instruction mode. Integration's `cortexa7t2hf-neon` / `arm-oe-linux-musleabihf` Rust compiler failure must be examined in the Rust target specification and compiler flags, not by changing `CONFIG_THUMB2_KERNEL` in Linux. See the integration mailbox for exact Rust stderr. No kernel ISA configuration was changed by this stream.

## Continued source/DT audit — oscillator, interrupt providers and peripheral phandles

The first checkpoint's standalone DTS compiled but did **not** prove Linux would bind its fixed-clock provider. The shared `sun8i-v853.dtsi` declares `/dcxo-clk` (`compatible = "fixed-clock"`) **without** the mandatory `clock-frequency` property. Both `v851s3-aic8800d80.dts` and `v553-aic8800d80.dts` explicitly supply 24,000,000 Hz. The initial Yunlian DTB omitted it. Added the **same 24 MHz board oscillator rate** via `&dcxo` and a compiled-DTB assertion. This is public sibling-board/SoC prior art, *not* a reading of the private stock DTB or proof of oscillator accuracy on this unit. Without it, a Linux fixed-clock provider cannot reliably register, jeopardizing clocks used by the CCU, UART, SPI, MMC and USB.

The shared V853 DTSI also omits `#address-cells` on the GIC and PIO interrupt providers. Scoped `&gic` and `&pio` additions of `<0>` to this **board** removed both dtc `interrupt_provider` warnings without changing shared reference-board DTSI. The compiled-DTB checker now rejects missing/mismatched provider metadata.

Independent compiled-FDT checks now cover: linked SDIO1 `vmmc-supply` and `mmc-pwrseq` phandles (not just the existence of the regulator nodes), 3.3 V regulator bounds and GPIO polarity, Wi-Fi `cap-sdio-irq` and 50 MHz host ceiling, PH13/PH14 GPIO-I²C cells with open-drain flag 6, MUSB `usb-role-switch` and link to the enabled V853 USB PHY plus expected clock/reset references. Kernel-source and resolved-config checks require ConfigFS ACM/NCM, MUSB USB role switch/PHY, sunxi CE crypto/AES-CTR and user crypto APIs as well as earlier SDIO/I²C/UART/DMA options. No generic HID or physical audio/display interfaces were enabled without source evidence.

**Offline result:** GCC 12.2 preprocessing against the repository's checked-in V853 DTSI, extracted in-tree V853 binding patch headers and public reference bindings followed by DTC 1.6.1 produced a **15,395-byte** public `v851se-yunlian.dtb` (SHA-256 `2e5b3ca8e74dc86d5cbfc58ca6dd4e13424a42443d7f892df34e995d96881250`) with **zero** DTC diagnostics. `.ci/check-v851se-kernel-dtb.py` passed; the previous branch-head DTS (lacking osc24M rate) was separately compiled and deliberately rejected by the new validator. These are genuine standalone DT syntax/compiled-tree checks and negative proof, **not** a Yocto Linux kernel or hardware test.
