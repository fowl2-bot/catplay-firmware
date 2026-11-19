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

## Follow-up: model memory addresses before choosing a CMA or FIT layout

The image/FDT artifact validator now also models the actual physical ranges of a built ARM kernel (from `Image` and linked `System.map`), the DTB at `UBOOT_DTB_LOADADDRESS=0x43000000`, and **optional caller-supplied** FIT/initramfs/other load ranges. Pass a region only after its address/size has been verified from that particular build and U-Boot configuration:

```sh
python3 .ci/check-v851se-kernel-artifacts.py \
  --config /actual/build/.config \
  --image /actual/build/arch/arm/boot/Image \
  --system-map /actual/build/System.map \
  --dtb /actual/deploy/v851se-yunlian.dtb \
  --region fit@0xVERIFIEDADDRESS+0xVERIFIEDSIZE
```

The last `--region` line illustrates the expected *hexadecimal* argument shape, **not a valid command** until its address and size are filled in. Repeat `--region` for measured initramfs or other staging ranges. The validator rejects region overlaps/out-of-64 MiB ranges and duplicate names. Its synthetic host tests now include both passing and failing placements.

**Specific unresolved CMA/FDT collision candidate:** The 64 MiB physical window ends at `0x44000000`. The board's provisional **16 MiB** `CONFIG_CMA_SIZE_MBYTES` equals the entire interval `[0x43000000,0x44000000)` *if* the Linux allocator chooses a top-of-RAM CMA reservation. The FDT **begins exactly at `0x43000000`**. The validator emits `cma_top_candidate_fdt_overlap_possible=True`; this does **not** mean Linux actually places CMA there, because the kernel's early FDT reservation and allocator may select another interval. Neither the runtime CMA base, FIT load/staging buffer, U-Boot temporary area, nor initramfs placement is confirmed. Do **not** move the load address or resize CMA blindly based on this candidate; integration/boot need to supply actual FIT/kernel/initrd load ranges and later hardware validation after the recovery gate.

The `illustrative_budget_excluding_unmodelled_allocations` value is an **arithmetic illustration only** (physical RAM minus linked-kernel footprint minus FDT bytes minus 16 MiB CMA). It explicitly omits the actual FIT/initramfs/buffer placement and dynamic kernel/userspace allocations and must not be interpreted as free RAM at boot.

## Follow-up: pinned Linux NAND support and stock multi-plane caveat

Checked the public stable kernel source at the **exact pinned** `linux-sunxi_git.bb` revision `3c172eede0d6b889ead876f45cc843070209208f`, file `drivers/mtd/nand/spi/foresee.c` (GitHub `gregkh/linux` mirror). It **already contains** `SPINAND_INFO("F35SQA001G")` with dummy-opcode ID bytes `0x71,0x71` under FORESEE manufacturer `0xCD`, `NAND_MEMORG(1,2048,64,64,1024,20,1,1,1)` and on-die ECC callback `f35sqa002g_ecc_get_status`. Therefore the current kernel candidate does not require inventing a new SPI-NAND ID entry *for that specific candidate*. This exact chip is **not verified** on the Yunlian. The extra CatPlay patch `0003-mtd-spinand-add-Foresee-FS35ND01G-S1F1.patch` targets a *different* `CD:B1` model and must not be taken as proof of either chip.

Independently, pinned public TinyVision `356b949`, `kernel/linux-4.9/drivers/mtd/awnand/spinand/physic/id.c` identifies F35SQA001G as `CD 71 71` with 2 KiB physical page, 64-byte physical spare, 64 pages per physical block and 1,024 blocks. Its Kconfig `AW_SPINAND_SIMULATE_MULTIPLANE` defaults `y`; `physic/id.c` doubles the logical page/OOB/block dimensions. More importantly, `physic/ops.c:addr_to_req()` and `sunxi-core.c:aw_spinand_erase()` select **physical** page/block address translation *below* `get_sys_part_offset()`, but simulated **superpages/superblocks** for `sys` and later. This directly supports why the stock *MTD-exposed* 4096/128/256 KiB geometry must **not** be used as raw SPL bootloader geometry. The installed vendor kernel's exact compiled settings, the physical NAND ID, OOB/ECC/BBM and erase safety still are unknown. No device or private blob was examined by this work.

## Pinned CatPlay `g_iphone` gadget source audit — HID and audio without ALSA

Examined the **same** `fowl2-bot/catplay` engine revision pinned by integration (`54ab42d657330d49eacb13099de6563a2922a240`), under `usb/catplay_iap2_usb_host/g_iphone/` (public GitHub source only):

- `Makefile` builds five external modules `g_iphone.ko`, `iap2_char.ko`, `iap2_hid.ko`, `iap2_usb_bulk.ko`, and `iap2_scan.ko`. The composite gadget links `gadget/iphone_hid.o` and `gadget/iphone_audio.o` **directly**. The kernel module recipe is `meta-catplay/recipes-apps/catplay-g-iphone_git.bb`, `inherit module`; it needs a real `linux-sunxi` kernel build and headers for ABI verification.
- `gadget/iphone_hid.c` references Linux HID descriptor/request constants and its own `iap2_hid` backend, but no kernel HID device registration in this inspected file. It implements USB EP0/HID reports via `usb_ep_*` and a private composite function. `gadget/iphone_audio.c` uses `linux/usb/audio.h`, `usb/composite.h` and USB endpoint requests, with no ALSA `snd_*` calls or `sound/*` includes in the inspected implementation. Thus **generic** `CONFIG_USB_CONFIGFS_F_HID`, `CONFIG_HID_SUPPORT` or local `CONFIG_SOUND` are not established as requirements for these custom gadget functions. They still require compiling and probing the **actual** external modules, not just a defconfig grep.
- The separate **recovery NCM gadget** in `carlinkit-otalib/src/boot/recovery_gadget.rs` *does* require `CONFIG_CONFIGFS_FS`, `CONFIG_USB_CONFIGFS`, and `CONFIG_USB_CONFIGFS_NCM`; these and `USB_F_NCM`, ACM, MUSB, PHY and role switch are checked in the expanded source/resolved config contracts.
- This kernel's MUSB config selects `CONFIG_MUSB_PIO_ONLY=y`. It is a potential CPU/USB throughput cost, especially for sustained iAP2/video/audio, **not** a measured failure. Do not enable an unverified DMA mode without first proving 7.2 MUSB DMA integration.
- The existing V851S3 firmware profile hardcodes a `musb-hdrc.*.auto` UDC string. The Yunlian UDC instance name is unknown before real kernel enumeration; a working MUSB source/DTB does **not** establish that the runtime string is correct. Runtime and integration own that selection and live verification.

**No new device dependencies were enabled** based solely on these source observations. Compile `catplay-g-iphone` against the exact V851SE kernel ABI in an isolated Yocto component job and inspect `modpost`/undefined symbols, module load order and USB function/endpoint resource limits before calling it operational.

## Reproducible standalone DTS compiler (no full kernel build required)

`.ci/check-v851se-kernel-dts-compile.py` makes the source/DTB proof self-contained and reproducible without using an unpinned system kernel tree:

```sh
# On an Ubuntu runner with Python 3, cpp and device-tree-compiler installed:
python3 .ci/check-v851se-kernel-dts-compile.py

# Optional host-local flags when tools were installed outside PATH:
python3 .ci/check-v851se-kernel-dts-compile.py \
  --cpp /path/to/cpp --dtc /path/to/dtc \
  --output /tmp/v851se-yunlian.dtb
```

The script pulls five **public** binding headers exclusively from pinned Linux commit `3c172eede0d6b889ead876f45cc843070209208f` through `raw.githubusercontent.com/gregkh/linux` with exact SHA-256 verification, and extracts four matching clock/reset binding headers from the checked-in V853 patch. It builds against the checked-in `sun8i-v853.dtsi`, invokes CPP and DTC, requires **zero** DTC diagnostics, and runs the repository's compiled-DTB invariant checker. To avoid external HTTP while still checking provenance, pass `--header-cache /path/to/public/include` holding the five previously downloaded files as `dt-bindings/...` (also hash-verified). It does **not** read private stock images, flash data or any dongle.

Positive run with Debian GNU cpp 12.2 and DTC 1.6.1: **PASS**, 15,395 bytes, SHA-256 `2e5b3ca8e74dc86d5cbfc58ca6dd4e13424a42443d7f892df34e995d96881250`, **identical** whether using network-fetched or offline SHA-pinned headers. Two separate negative runs correctly failed: (1) prior Yunlian board with the missing 24 MHz `&dcxo` property (after removing the unrelated old IRQ provider warnings), and (2) an offline cache whose `gpio/gpio.h` had been changed. This is real compilation of a standalone public **DTS**, not a Linux binary, kernel Kconfig, `v851s3-dtb` Yocto task, MUSB/AIC module ABI or boot verification. Integration must still run its separate BitBake component job and the post-build kernel artifact contract on actual results.

### PE5 guardrail is deliberately not a wiring assertion

The compiled-DTB checker now **requires exactly the observed PE0–PE4 sequence** on SDIO1 and permits an additional final **PE5** only while inheriting the public V853 DTSI. PE5 is **not** marked as observed/verified; a later evidence-backed pinctrl override dropping PE5 should pass the guardrail, while silently replacing an observed pin must fail. Verified by two additional locally **recompiled public-DTS fixtures** using the checksum-pinned standalone tool: a five-pin (PE0–PE4) variant **passed**, and a synthetic PE4→PF4 change **failed** as expected. Neither fixture was committed into the board configuration or used on hardware.

## 2026-11-19 12:52 AEDT — coordinator armv7ve repair and next-cycle checks

The latest outbox at `port/v851se-i2c@8f11245` identified an omission in **this kernel branch**: V851SE's explicit `MACHINEOVERRIDES` dropped `armv7ve`, despite its being added by OE-Core Cortex-A7 tune metadata. Pinned `rust-common.bbclass:target_is_armv7()` uses that override for the Rust ARMv7/Thumb-2 target mapping (integration's earlier target regression). Restored **only** `v851:v851s:allwinner:armv7ve:v851se:${MACHINE}` while keeping `v851s3-aic8800d80` excluded; kept `PREFERRED_PROVIDER_libgcc:v851se = "compiler-rt"`, MMC=y, GPIO I²C=y, and 16 MiB CMA. No shared Yocto distro/LLVM/kernel Thumb mode changes. Source contract plus six negative/positive fixtures enforce this combination, but effective BitBake Rust-triple checks are integration-owned.

### Actual compiled Yocto DTB and production-style local DTC

An older **successful build-only** image run [#44428782779](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44428782779) exported a real public `devicetree/v851se-yunlian.dtb` of **32,323 bytes**, SHA-256 `d574c58d4f4b6909398d6d140b5a4a5df7aad4a0ceb55eda414ec74250da49d7`. Our *current* compiled-DTB checker correctly rejects it because that older revision has no `&dcxo clock-frequency=<24000000>` yet. Its age matters; it does **not** establish a failure of the corrected board. A previous combined-source component build [#44414138378](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44414138378) actually completed both `virtual/kernel` and `v851s3-dtb` targets successfully (BitBake exit 0; 1,475 and 1,497 attempted tasks respectively), but uploaded **text logs only**, no raw `Image`, `System.map` or resolved `.config` for our post-build memory/ABI gate.

The actual Yocto DT recipe log shows `dtc -R 8 -b 0 -p 0x3000 -@` (eight reservation slots, 12 KiB padding, symbols). `.ci/check-v851se-kernel-dts-compile.py` now supports `--yocto-dtc-flags`; the corrected **standalone host** DTS then produces **32,367 bytes**, SHA-256 `454801f9ae4bb5eee6e2166cca2aa134d2c9339589b867f488770bf1dd45b544`, with no DTC warnings and passing compiled-DTB checks. The old minimal standalone format without this option remains 15,395 bytes (SHA-256 `2e5b3ca8...`). Differences in compiler version, source revision, preprocess flags and DTC reserved padding must be accounted for before claiming bit-for-bit equivalence to Yocto.

### FDT reservation-map validation

The post-build `.ci/check-v851se-kernel-artifacts.py` now parses the actual flattened DT **`/memreserve/` header map**, checking alignment, bounds, terminator and 64-bit range overflow. In-DRAM reservations are treated as additional physical occupied ranges and rejected if they intersect the assumed uncompressed kernel+linked sections, DTB at `0x43000000`, or caller-supplied verified FIT/initramfs/staging ranges. External-to-RAM reservations are *not* mistaken for DDR consumption; entries that straddle the 64 MiB boundary fail closed. The current locally compiled **recipe-style** public board FDT has zero in-RAM `/memreserve/` entries. Six new host fixtures cover valid/no reservations, non-DRAM addresses, in-RAM ranges, partial RAM crossing, zero-size, missing terminator and kernel conflict. **21/21 artifact unit tests pass.** This is only the FDT header's explicit reservations: `/reserved-memory` child carveouts, bootloader allocation, FIT staging and Linux CMA allocator decisions remain separately unmodelled. A valid 32 KiB DTB does not prove those allocations are safe.

The **actual previous build's manifest** (text-only, no proprietary images copied) reports `zImage` **3,700,176 bytes**, `fitImage` **3,733,855 bytes**, DTB **32,323 bytes**, and separately deployed EROFS **9,379,840 bytes**. These are observed **compressed/deploy** sizes, not the uncompressed `Image`+BSS footprint or actual kernel/FIT placement; the component memory validator must use genuine raw `Image`, `System.map` and `.config`, not substitute `zImage`. For illustration only, placing those 3,700,176 compressed bytes at the *configured* `UBOOT_ENTRYPOINT=0x40008000` would end at `0x4038f5d0`, below FDT `0x43000000`, but neither the FIT's actual load address nor decompression/overlap behaviour has been independently verified. The nominal top-of-RAM 16 MiB CMA candidate still begins at `0x43000000`, exactly the current FDT address. No blind change to CMA or load addresses is warranted.

### Updated USB, SDIO and GPIO contract

The source/config checks now include `CONFIG_I2C_CHARDEV=y` (exposure of userspace I²C adapters, *not* proof of an MFi signer), `CONFIG_SERIAL_8250_DW=y`, and the inherited **PIO-only** `CONFIG_MUSB_PIO_ONLY=y` performance limitation. They additionally guard the checked-in Sunxi MUSB role-switch patch's `usb-role-switch` property and userspace registration, and the AIC HCI UART patch's DT `max-speed`/RTS-CTS handling. No changes to driver or silicon wiring were guessed.

Compiled DTB validation now verifies the actual mux **function and number**, not just pin names: I²C3 PA8/PA9 `i2c3` mux 4, SPI0 `spi0` mux 4, UART2 `uart2` mux 6, SDIO1 `sdc1` mux 6 (PE0–PE4 observed, PE5 still allowed but **unproven**). It verifies full polarity cells: PA11 Wi-Fi reset `GPIO_ACTIVE_LOW`, PE9 chip enable `GPIO_ACTIVE_HIGH`, PH13/PH14 open drain; checks `post-power-on-delay-ms=100`, regulator/SDIO phandles, `keep-power-in-suspend` and `ignore-pm-notify`, I²C3 100 kHz and software-I²C `delay-us=5`. Additional **compile-only negative fixtures** append temporary source overrides and recompile with pinned public headers and production DTC flags. The unmodified board passes; eight independent failures are correctly detected (two GPIO polarities, pinctrl function, pinmux number, missing SDIO reset phandle, removed USB role-switch, non-open-drain I²C and changed TWI3 frequency):

```sh
python3 .ci/check-v851se-kernel-dtb-contract-test.py \
  --cpp cpp --dtc dtc --header-cache /path/to/pinned-public-headers
```

No UART, MUSB controller, AIC8800 firmware, USB gadget, SDIO association or MFi authentication was exercised on hardware. In particular, runtime's new Yunlian boot profile deliberately keeps unverified UDC/MFi disabled until separately approved evidence exists. A compiled USB DT and working `g_iphone` source ABI are **not** proof of USB enumeration or CarPlay functionality.

## 2026-11-19 ~15:20 AEDT — continuing independent kernel evidence checks

**Correctly reject ARM compressed zImage.** The original raw-Image checker rejected ELF, gzip and FIT signatures but would have accepted a Linux ARM32 self-extracting `zImage` (not gzip at byte 0) as if it were an uncompressed `Image`. Verified against *exact pinned* Linux 7.2 source `arch/arm/boot/compressed/head.S` and `compressed/vmlinux.lds.S`: `_magic_sig = ZIMAGE_MAGIC(0x016f2818)` appears at offset `0x24`. The checker now rejects this little-endian signature and truncated ARM headers. Added negative fixtures. This prevents `zImage`'s ~3.7 MB deploy size from being silently substituted for the much larger actual uncompressed `Image` and BSS range. ARM32 little-endian Cortex-A7 is the configured target; the check is not generalized to all ARM architectures.

**Kconfig ABI/feature checks:** Added source and resolved-config checks for `CONFIG_ARM=y`, `CONFIG_CPU_V7=y`, `CONFIG_ARM_THUMB=y`, `CONFIG_AEABI=y`, `CONFIG_VFP=y`, mixed-case `CONFIG_VFPv3=y`, `CONFIG_NEON=y`, and headless recovery/runtime prerequisites `CONFIG_SYSFS=y`, `CONFIG_DEVTMPFS=y`, `CONFIG_DEVTMPFS_MOUNT=y`, `CONFIG_EROFS_FS=y`, `CONFIG_IPV6=y`. These validate Linux kernel architecture and core interfaces; they do not alter its kernel Thumb-2 instruction mode or prove LLVM Rust userspace feature selection. The post-build `.config` parser initially omitted mixed-case Kconfig names, making `CONFIG_VFPv3` an unparseable required symbol; fixed its parser and tested negative mutations.

**Both FDT reservation mechanisms now checked.** The earlier memory validator scanned the header `/memreserve/` map, but omitted `/reserved-memory` nodes in the compiled tree. It now inspects fixed `reg` carveouts with one/two-cell root address/size widths, empty `ranges`, node status, multi-range `reg` and 64 MiB bounds; fixed occupied ranges are included in kernel, FDT and caller-supplied FIT/staging overlap validation. Duplicate exact ranges declared in **both** FDT reservation mechanisms are counted once, while different overlapping ranges still fail. `/reserved-memory` nodes that declare a dynamic `size` without fixed `reg` are **counted as unplaced**, *never assigned an invented physical address*. Neither dynamic CMA nor U-Boot/memblock runtime allocations have been measured. Added compiled-DTS host fixtures with a fixed 1 MiB carveout plus dynamic 4 MiB pool (passes, reports one unplaced) and a fixed carveout deliberately intersecting the synthetic kernel (fails). Both compiled from the checked-in public DTS and SHA-pinned headers; no stock FDT or actual device data.

**CMA fragmentation diagnostic:** The placement checker now reports `longest_unreserved_contiguous_ddr_bytes` from known static ranges and `optimistic_16m_cma_contiguous_gap_exists`. This is a *necessary but not sufficient* capacity indicator: Linux may need alignment, boot-time staging, special DMA zones or other reserved areas invisible in source. The current synthetic kernel/FDT fixture has an optimistic 44 MiB gap; inserting two hypothetical 1 MiB staging regions at `0x41000000` and `0x42000000` fragments memory so there is **no** 16 MiB contiguous gap, and the negative test confirms this detection. These staging addresses are **test fixtures**, not observed U-Boot load locations. The earlier FDT-at-`0x43000000` versus top-CMA hypothetical remains unresolved; no memory/load policy changed.

**Validation boundary:** 35/35 artifact unit tests, 4 compiled-DTS test methods (including 8 wrong-wiring mutations and two reserved-memory scenarios), six machine metadata tests and kernel-only source checker pass on DawnHA. End-to-end compiled-tree FDT reserved-memory tests use synthetic `.config`, `Image` and `System.map`; no real post-BitBake raw `Image` or actual `System.map` was retrieved. Integration-owned current staging kernel/DTB CI #44455886115 and full image #44455810971 were still *in progress* when inspected, so they provide no completed proof at this checkpoint. No change to staged PR, device, public firmware or recovery gates.

## 2026-11-19 ~15:40 AEDT — five-module CatPlay USB gadget ABI contract

The `catplay-g-iphone_git.bb` recipe inherits the pinned OE-Core `module` class, and pinned CatPlay engine `usb/catplay_iap2_usb_host/g_iphone/Makefile` lists **five** required external modules: `g_iphone.ko`, `iap2_char.ko`, `iap2_hid.ko`, `iap2_usb_bulk.ko`, `iap2_scan.ko`. The wireless stream already owns a separate AIC8800 three-module ABI validator; rather than duplicating that driver-specific work, added `.ci/check-v851se-kernel-gadget-abi.py` for the **distinct USB gadget** module set.

Run **after** compiling `catplay-g-iphone` against the same reviewed `virtual/kernel`, *inside* its private, isolated Yocto volume, retaining the install image across `rm_work`. Its input is the mounted BitBake build root containing `tmp*/work/*/catplay-g-iphone/*/image/(usr/)lib/modules/<kernel>/...` and the optional build-generated `include/config/kernel.release`:

```sh
python3 .ci/check-v851se-kernel-gadget-abi.py \
  --root /actual/private/bitbake/build-root \
  --kernel-release-file /actual/target/include/config/kernel.release \
  --report /safe/text-only/gadget-abi.json
```

The checker fails closed if **any** of the five are missing, duplicated or placed outside target module installation directories; rejects an extra unexpected `.ko`; verifies ELF32 little-endian ARM `ET_REL` metadata, target kernel release path and `readelf -p .modinfo` vermagic; requires identical full vermagic across all five and optionally exact agreement with the real kernel-generated release. Only file names, size, SHA-256 and standard `modinfo` metadata are reported in JSON; there is no `.ko` or firmware artifact upload. **Nine host-only synthetic ELF/modinfo regression tests pass**, including sstate/rm_work missing-image diagnostics. Neither the source Makefile, synthetic fixtures nor a successful ELF header check proves an actual build, `modpost` symbol completeness, module load, USB endpoint allocation, MFi signing, UDC availability or CarPlay functionality. This checker **has not yet been run on actual `catplay-g-iphone` target `.ko` files**.

Coordinate with integration to add the checker to its next *reviewed combined-source* `apps` component group rather than editing PR #1 staging. Preserve `RM_WORK_EXCLUDE` or use a precise pre-`rm_work` inspection phase for the gadget recipe; the wireless worker has demonstrated that successful sstate-only tasks do not recreate a removed package `image` tree. Never publish target gadget module bytes or full images while redistribution and recovery gates remain closed.

## 2026-11-19 ~16:10 AEDT — genuine previous Yocto DTB regression and reproduced bootargs

Switching to DawnHA's local bare Git remotes does not change hardware/release safety. The coordinator's latest `port/v851se-i2c` outbox directs all workers to use `dawnha`, to retain their isolated worktrees and never modify staging or other workers' branches. The local workspace holds two authentic public artifacts from previous CI #44428782779: the **32,323-byte** older Yocto-built board DTB (SHA-256 `d574c58d4f4b6909398d6d140b5a4a5df7aad4a0ceb55eda414ec74250da49d7`) and manifest; it does **not** hold a real raw uncompressed Image, resolved `System.map` or completed current-source Linux ABI modules.

Added optional `--bootargs` to `.ci/check-v851se-kernel-dts-compile.py`, mimicking the actual `devicetree_c2a.bbclass` C2A_DTC_STRINGS injection using direct, safe CPP argv arguments. It is not a bootarg *guess* or a release build: the supplied string is the exact **older build's** compiled `/chosen/bootargs` (`root=/dev/initrd rootfstype=erofs rw quiet`). The stand-alone host DTC with production-style options and SHA-pinned Linux headers produces **32,448 bytes**, SHA-256 `274e8c2fbaf67d696cf29777382ded545f0bd86e554de8decf702194ebe3bce6`, and passes board contract. It is stored **outside Git** under `/data/workspace/v851se-kernel-tools/dt-stage/v851se-yocto-bootargs.dtb`.

New `.ci/check-v851se-kernel-dtb-baseline.py` compares DTB node/property maps, not bytes: it detects the exact five intended corrections relative to that genuine older CI artifact, and **no unrelated changes**: (1) 24 MHz osc24M fixed clock, (2–3) GIC/pinctrl interrupt provider zero address-cells, (4–5) SPI0 sample-mode=1/sample-delay=27. With bootargs mirrored from the prior build, both DTBs have **83 nodes**; no nodes were added or removed. The old DTB's missing corrections mean it remains a historical compile baseline, not a validated replacement. Negative DTC-compiled host fixtures reject accidental GPIO changes, missing required corrections, incorrect bootargs and unsafe macro input; no vendor/private FDT is involved. The baseline and current host DTB are build provenance from **different toolchains**; an exact binary equality claim was not made.

**New integration risk discovered during source audit:** the earlier successful full-image DTB's `bootargs` explicitly selects `root=/dev/initrd`, while `fit-erofs-light.conf` disables `INITRAMFS_IMAGE` and its own comment requires a separately provided EROFS block-device root argument. Because `fit-erofs-light.conf` inherits `fit-erofs.conf` with `C2A_APPEND = "root=/dev/initrd rootfstype=erofs rw quiet"`, this value may remain incorrect when the FIT contains no ramdisk. Do not guess `/dev/mtdblockX`, NAND partitions, or swap rootfs options without a validated boot plan. This mismatch is reported as a **source-level potential boot blocker** to the integration and boot owners, not proof of observed boot failure; the previous build was never executed on hardware. Preserve the build-only/nonflashable gate.

## 2026-11-19 ~16:20 AEDT — Image/System.map pairing and honest fixed-reserve RAM budget

The kernel artifact checker previously computed `illustrative_budget_excluding_unmodelled_allocations` as `SIZE - (kernel footprint) - (DTB size) - (nominal CMA)`, ignoring *known* caller-supplied FIT/staging regions and static FDT `/memreserve/` and `/reserved-memory` carveouts. That overstated even the illustrative free-memory budget on a 64 MiB board. It now sums all **non-overlapping known fixed resident regions** (kernel linked sections, DTB and unique fixed extras) into `known_fixed_region_bytes` and subtracts this sum plus the **provisional** 16 MiB CMA. Duplicate declarations of the exact same FDT reserve range via both FDT reservation mechanisms remain counted only once. Two negative/positive unit tests prove 3 MiB of additional known FIT/staging reservations reduces this budget by **exactly 3 MiB**, with identical reservation deduplication.

`check_image()` now fails if the raw *uncompressed* `Image` payload physically reaches into the linked BSS start derived from its companion `System.map`, even if both would separately fit below the FDT load address. A mutated fixture with a `System.map` BSS start 2 KiB after image entry and 4 KiB raw Image now fails with a clear stale/mismatched artifact diagnostic. This is a **necessary provenance consistency check, not proof that all bytes came from the same build**. The original oscillator/SDIO/USB and FDT behavior is unchanged. The new result fields and all 38 artifact unit tests pass on host-only synthetic kernel fixtures.

The checker still cannot infer the real dynamic CMA placement or kernel boot-time memblock allocation. Region inputs must correspond to simultaneously resident physical ranges; if a load region is transiently overwritten by decompression, an integration-owned phase-aware analysis is required rather than incorrectly declaring a persistent collision. No actual `Image` or `System.map` from the new Yocto build is available in the DawnHA shared workspaces.

## 2026-11-19 ~16:35 AEDT — USB gadget package-split ABI verification

The genuine previous build's public **text-only** `c2a-initrd-image-v851se-yunlian.manifest` lists **all five** gadget runtime packages separately: `kernel-module-g-iphone-7.2.13`, `kernel-module-iap2-char-7.2.13`, `kernel-module-iap2-hid-7.2.13`, `kernel-module-iap2-scan-7.2.13`, and `kernel-module-iap2-usb-bulk-7.2.13`. This is evidence of package names, not actual module ELF bytes or successfully loaded modules.

Extended `.ci/check-v851se-kernel-gadget-abi.py` with opt-in `--validate-package-split`, which requires the **same retained BitBake workdir** to contain `image` plus `packages-split` outputs. Each runtime split package must own exactly one correctly named, correctly located ELF32 little-endian ARM ET_REL `.ko` with a matching `kernel.release`, identical complete `vermagic`, and consistent `.modinfo depends` versus its install-image counterpart. It fails on wrong ownership, missing/duplicate runtime modules, stray modules or unexpected packages. It intentionally ignores debug `.ko` copies only when beneath `.debug/` in a `-dbg` package; OE-Core can strip module debug symbols during package creation, so **byte-for-byte equality is not required**. Instead each install and split ELF must validate its architecture, kernel version, modinfo dependencies and full vermagic independently, with both sizes/hashes emitted as text. Opt-in is necessary because previous users may have a retained install tree but not its split tree; explicitly enabling the gate never silently skips a missing package output.

The gadget ABI host synthetic suite grew from **12 to 18 passing tests**: positive five-package manifest, legitimate stripped-byte difference, debug-package exclusion, wrong owner, missing runtime split and packaged `.modinfo` drift, while preserving all original install/ELF/vermagic tests. No real gadget ELF has yet been found on DawnHA, so the result is **not** a real target module, `modpost`, `insmod`, USB or MFi outcome. Integration should run with both `RM_WORK_EXCLUDE:append = " catplay-g-iphone"` and a **fresh actual recipe build** if sstate-only reuse omits retained outputs, then produce text JSON privately for reviewed coordinator approval. Do not alter staging on this stream.
