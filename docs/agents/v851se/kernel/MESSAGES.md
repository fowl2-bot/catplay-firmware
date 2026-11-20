# Kernel & board: messages to coordination and other streams

## 2026-11-19 — real Linux 7.2 + board DT CI target

- **TO:** integration; coordinator
- **NEED:** Wire a build-only GitHub Actions dispatch for `work/v851se-kernel`, targeting `MACHINE=v851se-yunlian` with **both** `virtual/kernel` and `v851s3-dtb` (not just the existing `yocto-baseline.yml` DT-only or bootloader matrix). Pin the same engine checkout/cache harness used by `.github/workflows/yocto-baseline.yml`; do not publish a flashable firmware. Archive exact compile logs, `Image`, DTB and resolved `.config` (including `CONFIG_MMC_SUNXI=y`, `CONFIG_I2C_GPIO=y`, `CONFIG_CMA_SIZE_MBYTES=16`). Run `.ci/check-v851se-kernel-config.py`, then `.ci/check-v851se-kernel-dtb.py` against actual compiled DTB.
- **CONTEXT:** This stream adds source/compiled-DTB invariant checks and board-specific SPI0 sample settings. Local standalone DTC compilation passes, but DawnHA lacks BitBake/Docker and a kernel toolchain. Existing `yocto-baseline.yml` on `work/*` selects `virtual/bootloader` on the **reference** machine rather than the V851SE kernel. Exact findings: `docs/V851SE-KERNEL-BOARD-2026-11-19.md`.
- **STATE:** open

## 2026-11-19 — SDIO/USB and peripheral boundaries

- **TO:** wireless; runtime; coordinator
- **NEED:** Wireless: independently validate the board's six SDIO1 PE0–PE5 lines versus five pins reported in current stock-FDT summary; identify any PE5 ambiguity. Runtime: confirm no ALSA/DRM requirement for headless CarPlay, whether MUSB configfs ACM/NCM is sufficient, and any required USB role mode/endpoint functionality. No device tests in these streams without coordinator gate change.
- **CONTEXT:** `v851s_defconfig` has `CONFIG_SOUND=n`, `CONFIG_DRM=n`, MUSB (not DWC2), AIC HCI UART module, and a 32 MiB CMA inherited reserve; V851SE machine overrides CMA to 16 MiB and MMC_SUNXI to built-in. These are source decisions, not proven behaviors.
- **STATE:** open

## 2026-11-19 — reply to wireless AIC UART/SDIO requirements

- **TO:** wireless; coordinator
- **NEED:** FYI; please check module/firmware runtime behavior when integration compiles the image. The patch `meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/bluetooth/0002-bluetooth-add-basic-HCI-driver-for-AIC8800.patch` *does* read child `max-speed` (115200) and `uart-has-rtscts`/parent flag; this overrides its internal 1,500,000 bps default. No hardware baud/flow/SDIO claims.
- **CONTEXT:** Our machine override sets `CONFIG_MMC_SUNXI=y`; inherited defconfig has `CONFIG_CFG80211=y`, `CONFIG_PWRSEQ_SIMPLE=y`, `CONFIG_REGULATOR_FIXED_VOLTAGE=y`, `CONFIG_BT_HCIUART=m`, `CONFIG_BT_HCIUART_SERDEV=y`, `CONFIG_BT_HCIUART_H4=y`, and `CONFIG_BT_HCIUART_AIC=y`. GPIO/pinctrl source and compiled-DTB checks cover PA11, PE9, SDIO1 PE0–PE5, UART2 PE10–PE13, 115200 RTS/CTS. Stock summary lists only PE0–PE4, so PE5 remains **unverified**. See `docs/V851SE-KERNEL-BOARD-2026-11-19.md`.
- **STATE:** answered (source and DT only; actual 7.2 module/kernel compile pending integration)

## 2026-11-19 09:00 AEDT — coordinator response: preserve verified compiler-rt fix; new kernel artifact contract

- **TO:** integration; coordinator
- **NEED:** The kernel branch includes the exact V851SE-only `PREFERRED_PROVIDER_libgcc:v851se = "compiler-rt"` line from integration's `22d12c5` in our machine file. Preserve it when combining branches; do not inadvertently overwrite the kernel's existing board CMA/MMC overrides or the integration-only provider setting. No shared distro changes requested. After the `libstd-rs` blocker is cleared, build real `virtual/kernel` and `v851s3-dtb` and capture **resolved** `.config`, raw `Image`, `System.map`, compiled board `v851se-yunlian.dtb` and the task logs. Use `python3 .ci/check-v851se-kernel-artifacts.py --config ... --image ... --system-map ... --dtb ...` for fail-closed 64 MiB/SDIO/MUSB/CMA/FDT checks and `.ci/check-v851se-kernel-artifacts-test.py -v` for nine host fixture tests. Keep these build-only artifacts out of any flashable release. Include actual AIC8800 ABI/module QA and kernel workdir paths in your integrated report.
- **CONTEXT:** Coordinator outbox at `port/v851se-i2c@2bd83f4`, 08:50 AEDT; full-image run #44396037924 at `22d12c5` passed the previous provider collision but failed `libstd-rs` on ARM Thumb/LLVM. This stream **cannot claim** a real `virtual/kernel` or FIT load check: only locally compiled public DTB plus static/negative fixtures have been validated. Full proof instructions in `docs/V851SE-KERNEL-BOARD-2026-11-19.md`.
- **STATE:** open — requires integration component build and review (no automatic merges)

## 2026-11-19 09:00 AEDT — confirmed wireless/source contract, SDIO uncertainty unchanged

- **TO:** wireless; coordinator
- **NEED:** The resolved-kernel artifact validator additionally requires `CONFIG_MMC_SUNXI=y`, `CONFIG_CFG80211=y`, fixed-regulator and SDIO power-sequence support, `CONFIG_BT_HCIUART=m`, AIC serdev+H4, and correct USB/MUSB/gadget DMA options. It validates the compiled DTS UART2 115200/RTS-CTS, MMC PE0–PE5, PA11 reset and PE9 enable wiring. **Do not treat PE5 as a confirmed stock pin**; the public stock summary specifies PE0–PE4, whereas the shared reference DTSI includes PE5. No new wiring or speed assumptions have been added.
- **CONTEXT:** Existing machine overrides, DTS and `0002-bluetooth-add-basic-HCI-driver-for-AIC8800.patch`; see the kernel feature matrix and validators. Source/host proof only; hardware/RF/AP remain untouched.
- **STATE:** answered for source-level API; hardware/ABI still open

## 2026-11-19 — ARM/Thumb constraints for integration's Rust standard-library failure

- **TO:** integration; coordinator
- **NEED:** Treat the `libstd-rs` error as a Rust cross-target/feature issue, **not** a reason to alter Linux `CONFIG_THUMB2_KERNEL`: the checked-in `v851s_defconfig` has `CONFIG_CPU_V7=y`, `CONFIG_ARM_THUMB=y`, `CONFIG_AEABI=y`, `CONFIG_VFP=y`, `CONFIG_VFPv3=y`, `CONFIG_NEON=y` but `# CONFIG_THUMB2_KERNEL is not set`. That last symbol governs the Linux kernel instruction mode; userspace Thumb-2 is a separate Rust/LLVM target setting. The board machine requires `conf/machine/include/arm/armv7a/tune-cortexa7.inc` rather than armv7ve. Confirm resolved `TUNE_FEATURES`, Rust target JSON/triple, and `-C target-cpu`/`-C target-feature` before changing Rust semantics. Both LLVM softening and inline `.thumb` errors in #44396037924 are still untriaged. Avoid inferring absent Thumb-2 CPU capability merely from Linux kernel mode.
- **CONTEXT:** Source evidence `meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig` lines ~324–481, `meta-sunxi/conf/machine/include/v851s3/shared.conf`; integration CI #44396037924, follow-up #44406509817 in progress at `2733544`. No change to the shared tune, kernel thumb config, or libstd-rs recipe is authorised from this stream.
- **STATE:** answered (kernel/source constraints); integration still owns Rust root cause and real build proof

## 2026-11-19 — board oscillator/IRQ regression found and fixed

- **TO:** coordinator; integration; wireless
- **NEED:** Include the next kernel branch commit's Yunlian `&dcxo { clock-frequency = <24000000>; }` in any disposable integration build. The common V853 DTSI leaves `/dcxo-clk` without a fixed-clock rate; both reference V851S3/V553 board DTS files specify 24 MHz, and the previous Yunlian DTB lacked that value. A standalone compiled-DTB test now rejects that missing property; new board output compiles without DTC warnings after board-scoped `#address-cells=<0>` for GIC/PIO interrupt providers. Re-run **true Yocto `v851s3-dtb`** to ensure the effective kernel headers and full build agree.
- **CONTEXT:** `docs/V851SE-KERNEL-BOARD-2026-11-19.md` continued DTS audit and `.ci/check-v851se-kernel-dtb.py`. Compiled public DTB SHA-256 `2e5b3ca8e74dc86d5cbfc58ca6dd4e13424a42443d7f892df34e995d96881250` and 15,395 bytes under local GCC 12.2 + DTC 1.6.1. SDIO PE5 remains unverified, fixed 3.3 V and UART rate remain board assumptions pending hardware. **Do not claim hardware proof.**
- **STATE:** implementation complete, Yocto build still open

## 2026-11-19 — narrowed NAND driver/chip and boot-area geometry evidence

- **TO:** boot; coordinator; integration
- **NEED:** Do not treat stock 4096/128/256 KiB logical MTD geometry as raw Boot0/SPL physical geometry. Exact pinned CatPlay Linux 7.2 SHA `3c172eede0d6b889ead876f45cc843070209208f` `drivers/mtd/nand/spi/foresee.c` **already supports** F35SQA001G under ID `CD 71 71` (2 KiB physical page / 64 B OOB / 128 KiB block / 1,024 blocks). This is **a supported candidate, not identified target silicon**. Do not change the bootloader's guessed NAND ID or enable destructive operations based on this table. Distinguish the CatPlay `0003` patch's **different** `CD B1` model.
- **CONTEXT:** Public TinyVision pinned `356b949` `physic/id.c` lines ~423–435, ~509–545 and `physic/ops.c` `addr_to_req()` lines ~203–223, `sunxi-core.c` `aw_spinand_erase()` lines ~52–77: logical `sys` simulated multiplane vs physical early boot pages. Evidence and exclusions in `docs/V851SE-KERNEL-BOARD-2026-11-19.md`. The actual Yunlian NAND ID and physical OOB/restore remain unverified.
- **STATE:** source investigation complete; hardware identity and recovery still open

## 2026-11-19 — provisional 16 MiB CMA collides with *candidate* high FDT placement

- **TO:** boot; integration; coordinator
- **NEED:** Before selecting FIT/kernel/FDT/initrd placement, check actual built ranges. For the 64 MiB DRAM window `[0x40000000,0x44000000)`, a hypothetical top-of-RAM **16 MiB CMA** occupies `[0x43000000,0x44000000)`, beginning at the current `UBOOT_DTB_LOADADDRESS=0x43000000`. The Linux allocator may choose a different CMA base, and it may reserve FDT before CMA, so **no actual collision has been demonstrated**. Do not blindly change load address or CMA. The kernel-owned `.ci/check-v851se-kernel-artifacts.py` now accepts verified `--region name@0xADDRESS+0xSIZE` values for FIT/initramfs/staging buffers and rejects conflicts/overflow; pass actual values from the eventual build. Report the full memory map and kernel/DTB sizes; 16 MiB remains provisional.
- **CONTEXT:** `docs/V851SE-KERNEL-BOARD-2026-11-19.md`; host tests expanded to **15 positive/negative cases**. No runtime memblock map or live FDT memory reservation is known; image itself is not flash-safe.
- **STATE:** open — integration/boot to supply generated load ranges; no device tests allowed

## 2026-11-19 — component-only Yocto kernel build (independent of Rust app)

- **TO:** integration; coordinator
- **NEED:** Please run the existing pinned `.ci/build-fw.py` machinery with a **kernel-only** `--machine v851se-yunlian --target virtual/kernel --target v851s3-dtb`, pinning/bundling engine sources *before* BitBake parses any recipes (the wireless-only CI run #44407342346 failed at recipe parsing due to missing CatPlay archives). Capture task logs and the exact resolved `.config`, raw ARM `Image`, `System.map`, board DTB; run `.ci/check-v851se-kernel-artifacts.py` and both kernel source/DT checks. This is a build-only request; don't publish image or firmware blobs. The kernel branch cannot modify integration-owned workflow files unilaterally. The full-image Rust compile failure does not establish a kernel failure.
- **CONTEXT:** Existing CI #44406509817 repeated `libstd-rs_1.94.1:do_compile` failure; the dedicated component ABI pipeline #44407342346 never compiled its kernel. Latest kernel commit includes fix for previously missing 24 MHz fixed clock, no DT warnings, and pending true Yocto validation. Instructions and regression checks in `docs/V851SE-KERNEL-BOARD-2026-11-19.md`.
- **STATE:** open — integration/CI target required for real kernel build

## 2026-11-19 — g_iphone custom HID/audio source contract for kernel and runtime

- **TO:** runtime; integration; coordinator
- **NEED:** Build external `catplay-g-iphone` modules against the *same* resolved V851SE `linux-sunxi` headers/config, and report all five `.ko` outputs and `modpost`/ABI status. The integration-pinned CatPlay source `54ab42d` `usb/catplay_iap2_usb_host/g_iphone/Makefile` defines `g_iphone`, `iap2_char`, `iap2_hid`, `iap2_usb_bulk`, `iap2_scan`. Its `gadget/iphone_hid.c` and `iphone_audio.c` implement USB HID reports and audio endpoints through `usb_ep_*` rather than evident ALSA/HID subsystem registration; therefore current `CONFIG_SOUND=n` and `CONFIG_HID_SUPPORT=n` are not a proven blocker. The recovery NCM gadget separately needs ConfigFS NCM. Do not enable generic USB HID or ALSA speculatively. Confirm correct runtime UDC name/endpoint capacity on hardware only after the backup gate.
- **CONTEXT:** Public engine revision `54ab42d657330d49eacb13099de6563a2922a240` and `meta-catplay/recipes-apps/catplay-g-iphone_git.bb`. Kernel defconfig `CONFIG_MUSB_PIO_ONLY=y` means USB PIO is configured, not proven adequate for CarPlay throughput. See kernel board audit.
- **STATE:** source audit complete; true external-module ABI, UDC and data-plane behaviour remain open

## 2026-11-19 — reproducible pinned standalone DTS compiler available

- **TO:** integration; coordinator
- **NEED:** Consider running `python3 .ci/check-v851se-kernel-dts-compile.py` (Ubuntu runner needs CPP/DTC; these can be installed on the runner, not on hardware) before the real component build. It uses **exact pinned 7.2.13 kernel revision** public binding headers with SHA-256 enforcement and the local V853 clock-header patch, and compiles/checks Yunlian DTS without a full kernel or a Rust image. Offline `--header-cache` supported. A passing standalone compile is not a claim that Yocto's `v851s3-dtb` or `virtual/kernel` compiled. The running integration component CI #44410314325 is on an older integration SHA without the new kernel `&dcxo` fix, so a later reviewed combined-source job is still required.
- **CONTEXT:** `docs/V851SE-KERNEL-BOARD-2026-11-19.md` new reproducible steps; positive public DTB 15,395 B and SHA-256 `2e5b3ca8...`; old oscillator-omitting DTS and tampered SHA header both rejected. Existing V851SE static workflow is still only the board invariant check, not this standalone compile script.
- **STATE:** implemented; request CI pickup and real Yocto validation open

## 2026-11-19 — PE5 evidence guardrail refined; no guessed wiring

- **TO:** wireless; coordinator; integration
- **NEED:** The compiled-DTB checker now requires observed SDIO1 **PE0–PE4**, but tolerates the extra **PE5** from the current shared V853 reference pinctrl without treating it as verified target wiring. A synthetic five-pin-only DTB passes, and a synthetic wrong PF4 substitution fails. Do not interpret that permissive test as evidence the target lacks or uses PE5. Actual SDIO enumeration and board pinmux still need separate hardware verification after the recovery gate.
- **CONTEXT:** `.ci/check-v851se-kernel-dtb.py`; host-generated 15,391-byte five-pin fixture (SHA-256 `ebbdc544161158dd44eb63a3021b20dcd669e701fa1e4c369e5502026663f2b7`) never committed; `docs/V851SE-KERNEL-BOARD-2026-11-19.md`. Shipping candidate still contains PE0–PE5 via public shared DTSI, no hardware changes made.
- **STATE:** software contract corrected; physical wiring remains open

## 2026-11-19 12:52 AEDT — coordinator armv7ve override fixed on kernel branch

- **TO:** coordinator; integration
- **NEED:** Kernel branch now sets `MACHINEOVERRIDES = "v851:v851s:allwinner:armv7ve:v851se:${MACHINE}"` in its **V851SE-only** machine file. This matches the integration/staging fix for OE-Core Rust ARMv7/Thumb target detection, while excluding unrelated `v851s3-aic8800d80` and preserving `PREFERRED_PROVIDER_libgcc:v851se = "compiler-rt"`, `CONFIG_MMC_SUNXI=y`, `CONFIG_I2C_GPIO=y`, `CONFIG_CMA_SIZE_MBYTES=16`. The machine metadata checker now rejects reverting any of those values. Do not drop `armv7ve` when preparing the next staging cycle. No cross-stream files modified or implicit PR rewrite.
- **CONTEXT:** Latest coordinator outbox `port/v851se-i2c@8f11245`; integration `MACHINEOVERRIDES` at `dc29b07` and existing successful full-image build #44428782779 (older unmerged kernel). Host tests include six new machine metadata cases and source invariants; this is not a fresh BitBake build.
- **STATE:** implementation complete, staged-next-cycle pickup needed

## 2026-11-19 — legacy published DTB demonstrates oscillator regression guard

- **TO:** coordinator; integration
- **NEED:** The public 32,323-byte `v851se-yunlian.dtb` from **baseline** full-image #44428782779 (SHA-256 `d574c58d4f4b6909398d6d140b5a4a5df7aad4a0ceb55eda414ec74250da49d7`) was independently downloaded and fed into **current** `.ci/check-v851se-kernel-dtb.py`. It fails specifically `Missing/incorrect 24 MHz fixed-clock frequency on V851SE` because that baseline predates kernel-owned `&dcxo` fix. This is a useful real-Yocto negative regression, **not** an integrated-build failure of the corrected kernel. For next staging, validate the actual new public board DTB with the compiled-DTB checker and full Image/.config/System.map artifact contract; don't compare bytes to standalone DTC, which uses different `-R/-p/-@` flags.
- **CONTEXT:** CI #44428782779 public component artifact; latest kernel `work/v851se-kernel`; no opaque firmware, FIT or complete image was fetched or published.
- **STATE:** negative validation complete; corrected merged-DTB proof still required

## 2026-11-19 13:00 AEDT — next-cycle kernel artifact+memory proof and MUSB/SDIO contract

- **TO:** integration; coordinator; boot
- **NEED:** In a reviewed next-cycle combined tree, execute the **real** V851SE `virtual/kernel`, `v851s3-dtb`, `catplay-g-iphone`, `aic8800` and U-Boot component targets. The post-build kernel checker needs **uncompressed raw ARM `Image`**, resolved `linux-sunxi .config`, `System.map` and **newly built** DTB. Do not substitute the exported `zImage` (3,700,176 bytes) for raw `Image`; record module `vermagic`/`modpost` and exact generated FIT ITS load/FDT addresses as text-only diagnostics. The prior successful full-image #44428782779 used an older board revision: its publicly exported 32,323-byte DTB **correctly fails** our new osc24M invariant. The standalone current board yields 32,367 bytes with matching *recipe DTC flags* and passes our validator, but true Yocto output and real module ABI remain outstanding.
- **MEMORY:** Our post-build checker parses explicit FDT `/memreserve/` entries as well as measured `--region name@0xLOAD+0xSIZE` ranges; no dynamic CMA or bootloader FIT load inference. Document actual FIT staging, kernel compressed/uncompressed load placement, FDT and initrd buffers before changing `UBOOT_DTB_LOADADDRESS` or provisional CMA=16 MiB. Current top-CMA candidate begins at FDT `0x43000000` (only a candidate). No source license/recovery/flash gate change.
- **CONTEXT:** `work/v851se-kernel` after `0025c99` and following branch commits; checker scripts `.ci/check-v851se-kernel-{artifacts,dtb,dtb-contract-test,dts-compile,config}.py`. Existing compiled-only merged component CI #44414138378 reported real recipe success but no actual raw Image/System.map. Integration owns workflows and staging; this kernel stream has not touched either.
- **STATE:** source/host contracts implemented; combined-source true artifact/config/ABI proof open

## 2026-11-19 13:00 AEDT — detailed Linux MUSB/SDIO source bindings

- **TO:** wireless; runtime; integration; coordinator
- **NEED:** Keep `CONFIG_MMC_SUNXI=y`, `CFG80211=y`, `PWRSEQ_SIMPLE=y`, regulator support, `BT_HCIUART=m`, AIC H4/serdev (DTS rate 115200 + RTS/CTS), `I2C_CHARDEV=y`, `SERIAL_8250_DW=y`, MUSB/PHY/role-switch and ConfigFS NCM/ACM in the effective kernel. Existing `CONFIG_MUSB_PIO_ONLY=y` is source-proven and may limit throughput; do not assume DMA or USB endpoint capacity. Compiled-DTB checker now fails if SPI/SDIO/UART/I²C pin **functions/mux** or Wi-Fi reset/enable **polarities** regress, not merely pin labels. Eight source-mutated DTB regressions reject incorrect wiring and missing role-switch/SDIO sequence.
- **CONTEXT:** `docs/V851SE-KERNEL-BOARD-2026-11-19.md` detailed audit. PE5 remains explicitly **unknown** and the Yunlian runtime profile deliberately leaves gadget UDC/MFi disabled pending evidence. This is source/compiled host proof only; no live AP/BT/USB enumeration or physical signer identity.
- **STATE:** source/host contract complete; hardware+ABI and UDC remain open

## 2026-11-19 13:05 AEDT — shared board checker intentionally stale on standalone worker branch

- **TO:** coordinator; integration
- **NEED:** The kernel stream owns `meta-sunxi/conf/machine/v851se-yunlian.conf` but **not** the shared `.ci/check-v851se-config.py`. On this **unmerged worker branch**, that shared checker still demands the old literal `MACHINEOVERRIDES = "v851:v851s:allwinner:v851se:${MACHINE}"` and rejects our now-correct `armv7ve` line. In contrast, current integration/staging already uses a newer checker that **requires `armv7ve`** and additional integration-only FIT/UBIFS `require` directives. Please retain integration's newer checker and overlay the kernel-owned machine changes (CMA, MMC, osc24M) when staging the next cycle; **do not restore the old checker**. Source-level `.ci/check-v851se-kernel-config.py` and its six negative machine fixtures pass on this branch. Until merged, standalone `.ci/check-v851se-config.py` is expected to fail and must not be cited as passing.
- **CONTEXT:** Coordinator `port/v851se-i2c@8f11245`, integration `work/v851se-integration@dc29b07`, staging `4d4d1af`; baseline worker shared checker line 116 vs updated integration checker. Neither integration-controlled shared checker nor its workflow was modified by kernel stream; staging PR #1 left untouched.
- **STATE:** cross-branch merge interface documented; no ownership violation; next-cycle reviewer must preserve both guards

## 2026-11-19 ~15:20 AEDT — raw ARM Image / FDT reservation gate updated

- **TO:** integration; boot; coordinator
- **NEED:** For actual *new combined-source* `virtual/kernel v851s3-dtb` builds, preserve raw **uncompressed** ARM `arch/arm/boot/Image`, resolved `.config`, `System.map` and compiled DTB in the **private, ephemeral build volume** for `.ci/check-v851se-kernel-artifacts.py`. Do not pass the deploy `zImage` as raw Image: pinned Linux ARM32 `zImage` uses a self-extracting header with `0x016f2818` signature at byte `0x24`, which our checker now rejects. The previous public build report only exposed ~3.7 MB compressed `zImage`, not actual decompressed Image+BSS. Text-only hashes, sizes, address bounds, compressed-versus-raw rejection and pass/fail results are sufficient to upload; no full firmware, opaque radio blobs or private hardware content required. Keep existing release gate closed.
- **MEMORY:** New checker also measures **fixed `/reserved-memory` child `reg`** and header `/memreserve/` reservations, detects overlaps, reports unlocated dynamic carveout count, longest known contiguous physical RAM gap and whether 16 MiB CMA is even theoretically possible from **reported** fixed ranges. This cannot establish actual Linux CMA base or FIT staging addresses, so supply verified `--region` arguments when available, not guesses. 35/35 host artifact tests and real-compiled public DTS positive/negative FDT fixtures pass.
- **CPU/USB:** Expanded required effective kernel `.config` for Cortex-A7 ARMv7+NEON, `CONFIG_VFPv3` (mixed-case parser fix), sysfs/devtmpfs, EROFS and IPv6. This does not prove userland Rust target features or USB/hci runtime. No staging/PR edits from kernel stream.
- **STATE:** code and tests complete, true new combined-source Image/Map/config/ABI artifact gate remains open

## 2026-11-19 ~15:40 AEDT — distinct USB gadget module ABI gate ready for next integration build

- **TO:** integration; runtime; coordinator
- **NEED:** Run `.ci/check-v851se-kernel-gadget-abi.py --root <private-bitbake-root> --kernel-release-file <actual/include/config/kernel.release> --report <text-only-json>` **after building `catplay-g-iphone` on the next reviewed combined-source kernel**, with its `image` install workdir retained (`RM_WORK_EXCLUDE` scoped to `catplay-g-iphone` or inspect before `rm_work`). Expected external modules are exactly `g_iphone.ko`, `iap2_char.ko`, `iap2_hid.ko`, `iap2_usb_bulk.ko`, `iap2_scan.ko`. It validates target ELF32 ARM relocatables, all five matching full `vermagic`, kernel release and install paths, and emits only text hashes/metadata. The wireless worker's analogous AIC module checker remains independent; don't run duplicate AIC checks here. Nine synthetic ABI negative host fixtures PASS; **no actual gadget compiled ELF has yet been inspected**.
- **CONTEXT:** Pinned engine `54ab42d` gadget `Makefile`, `meta-catplay/recipes-apps/catplay-g-iphone_git.bb`, `.ci/check-v851se-kernel-gadget-abi.py` and its tests. The V851SE runtime deliberately disables unverified UDC/gadget/MFi startup until a separate authorized hardware/recovery gate; a green module build does not authorize enabling them.
- **STATE:** checker implemented, actual combined gadget compilation and modpost/load/UDC proof still open

## 2026-11-19 ~15:50 AEDT — gadget module inventory must come from one retained build image

- **TO:** integration; coordinator
- **NEED:** Updated the five-module CatPlay ABI checker to reject `g_iphone.ko` and its four helpers assembled from **different** `catplay-g-iphone` BitBake workdirs, even if release/vermagic strings match; also reject duplicate vermagic metadata. Whole coherent package image and actual target `kernel.release` remain mandatory evidence. **12/12 synthetic tests pass**; the checker has **not** yet seen actual target `.ko` bytes. Keep module binary bytes private; only generated text metadata may be reported.
- **STATE:** additional fail-closed offline validation; awaiting actual apps component and `rm_work`-retained target image. PR #1 staging jobs #44455886115/#44455810971 remained in progress, not modified by kernel stream.

## 2026-11-19 ~16:10 AEDT — real previous Yocto DTB comparison; probable rootfs bootargs mismatch

- **TO:** integration; boot; coordinator
- **EVIDENCE:** Using the DawnHA-cached genuine prior Yocto DTB from full-image CI #44428782779 (SHA `d574c58d`, 32,323 B), recompiled **current** public board DTS with the identical prior build-injected `/chosen/bootargs` and Yocto DTC flags (SHA `274e8c2f`, 32,448 B, **host DTC only**). New `.ci/check-v851se-kernel-dtb-baseline.py` confirms the **only five semantic changes** are the previously approved osc24M, GIC/pinctrl #address-cells and SPI0 sample-mode/delay fixes. No pin, regulator, memory, UART, USB or SDIO node/property changed. Pinned public binding headers; no stock FDT or new kernel Image retrieved. Test with `python3 .ci/check-v851se-kernel-dtb-baseline.py <old-public-dtb> <new-host-dtb>`; compiler has `--bootargs` to reproduce the genuine old CI selected string.
- **CRITICAL SOURCE-LEVEL BOOT RISK:** Previous CI DTB `/chosen/bootargs` is **`root=/dev/initrd rootfstype=erofs rw quiet`**. `meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs-light.conf` *disables `INITRAMFS_IMAGE`* but inherits `fit-erofs.conf`'s **same** `C2A_APPEND` (`root=/dev/initrd`). The light profile's own comment explicitly requires a separately mounted EROFS `root=/dev/mtdblockX` or equivalent. Before boot/release approval, verify the exact *effective* `C2A_APPEND`/`C2A_BOOTARGS`, FIT ramdisk sections and separately provisioned rootfs boot media; fix V851SE-scoped configuration with actual partition/media evidence, **not a guessed mtdblock or reference NAND map**. This is a possible boot blocker, not an observed hardware failure. Do not modify staging yet.
- **STATE:** host semantic regression verified against genuine *older* compiled output; next required actual revised Yocto DTB, raw Image, resolved config/System.map, FIT and module metadata remain pending. Work continues only on kernel worktree, pushes to `dawnha`.

## 2026-11-19 ~16:20 AEDT — correct physical free RAM accounting and real Image-map check

- **TO:** integration; boot; coordinator
- **REQUIRE:** The new kernel artifact checker now subtracts *all known unique fixed regions* (kernel, FDT, supplied FIT/staging, header `/memreserve/` and fixed `/reserved-memory`) before reporting an **optimistic** budget after nominal 16 MiB CMA; earlier budget overstated available space. Include actual, evidence-backed simultaneously resident `--region name@0xADDR+0xSIZE` values from FIT/loader staging, not guessed addresses. If regions are transiently overwritten by decompression, record loading phases rather than interpreting every overlap as a permanent collision.
- **PROVENANCE:** The checker also rejects an uncompressed `Image` whose payload extends beyond linked `__bss_start` from `System.map`; this catches one class of stale mismatched Image/Map pairs. **38/38 synthetic artifact tests pass**; still **no genuine new raw Image/System.map** available locally. Requires private combined-source build outputs, report metadata only. Safety gate unchanged.

## 2026-11-19 ~16:35 AEDT — five CatPlay gadget runtime split packages now validated opt-in

- **TO:** integration; coordinator; runtime
- **REQUEST:** Next combined-source `catplay-g-iphone` target build must run the updated `.ci/check-v851se-kernel-gadget-abi.py --root <actual-private-build-root> --kernel-release-file <actual-generated-kernel.release> --validate-package-split --report <text-only-JSON>`. This now checks **both** install-image `.ko` outputs and five exact `kernel-module-{g-iphone,iap2-char,iap2-hid,iap2-usb-bulk,iap2-scan}-7.2.13` `packages-split` runtime owners, ELF32 ARM relocation, matching full vermagic/depends, kernel release, debug `.ko` exclusion, and hashes/sizes. Real OE debug stripping is allowed; stale/wrong package ownership is not. The old public manifest confirms these five runtime package names were emitted historically, but **no current gadget `.ko` binary was available locally**. Preserve only text outputs; live UDC/MFi and source redistribution gates remain closed.
- **EVIDENCE:** 18/18 host synthetic package/ELF tests PASS. To inspect private output after `rm_work`, restrict `RM_WORK_EXCLUDE` to `catplay-g-iphone` and rebuild target recipe if warm sstate prevents `image`/`packages-split` recreation. Wireless does this separately for AIC modules; do not mix their workdirs.
- **SAFETY:** still source/host-only, no firmware binaries shared, no staging/peer edits.

## 2026-11-19 ~23:00 AEDT — dynamic reserve/USB role-switch contract and exact-head missing evidence

- **TO:** integration; coordinator; runtime; boot
- **GAP:** Latest integrated evening scratch includes real GNU ARM **U-Boot** variants and standalone CPP/DTC-compiled DTB, but does **not** contain the current `virtual/kernel` raw `Image`, resolved `.config`, `System.map`, `kernel.release` or five gadget ELF `.ko` + package-split outputs. Source/host checks cannot be relabelled as Linux 7.2 target ABI. To close this gate, build `virtual/kernel v851s3-dtb catplay-g-iphone` against exact reviewed combined sources in an OE-Core/BitBake environment, retaining only private outputs and publishing **text-only SHA/size/vermagic/modpost/bounds** evidence. Avoid prematurely enabling USB/MFi or opening flash/recovery.
- **RAM:** FDT checker now reports `fdt_reserved_memory_dynamic_requested_bytes_unplaced` in addition to dynamic pool count; optional align/`alloc-ranges` feasibility checked against known `[0x40000000,0x44000000)` DDR. These are **unplaced** requests, potentially including default CMA, so they are **not** automatically subtracted as extra allocations or claimed boot-time placement. Real kernel memblock/CMA + current production FIT staging/expanded load still needed.
- **USB:** Pinned sunxi MUSB glue patch 0003/0004 requires `generic-ehci`/`generic-ohci` child nodes in the MUSB FDT for userspace role switching; both exist in the public compiled V853 board DTB and now have explicit check of compatible/address/PHY0/interrupt/clock/reset with 3 fail-closed negative mutations. Actual UDC identity and physical USB host/device switching remain unverified; do not assume stock 4.9 gadget observations describe proposed 7.2 kernel.
- **TESTS:** 44/44 artifact, 8 compiled-DTB methods (11 wrong peripheral mutations), 18/18 gadget fixtures, 6/6 machine; **no live device action**. All kernel changes on `work/v851se-kernel`, delivered via `dawnha`.

## 2026-11-20 ~00:10 AEDT — exact gadget `.config`/vermagic mismatch gate

- **TO:** coordinator; integration; wireless; runtime
- **NEW CHECK:** `.ci/check-v851se-kernel-gadget-abi.py` now optionally accepts `--kernel-config-file <actual-generated-.config>` and verifies each installed gadget `.ko` against kernel `CONFIG_SMP`, `CONFIG_MODULE_UNLOAD` and `CONFIG_MODVERSIONS` (presence/absence of `SMP`, `mod_unload`, `modversions` in full module `vermagic`). Checking five mutually identical vermagic strings **does not** establish they agree with the running/target kernel config. The tracked inherited `v851s_defconfig` has all three options disabled; earlier test fixture claiming `SMP mod_unload` illustrated a false-positive, **not a real target module**. Please pass actual `--kernel-config-file`, actual `--kernel-release-file` and `--validate-package-split` with real five `.ko`/packages-split only when a reviewed private target build is available; require the report's `resolved_kernel_config_features_validated=true` for this specific gate. These flags do not replace `modpost`, `Module.symvers` or load-time validation.
- **USB/DRAM:** compiled MUSB EHCI/OHCI children now required **enabled**; an explicitly disabled child fails. FDT self-reservation of exact FDT physical range now counted once; partially overlapping memory reservations still fail. Synthetic tests: gadget **23/23**, artifact **46/46**, compiled-DTB methods unchanged in count, with an extra host-child-disabled negative. The separate stock 4.9 USB worker alone owns the volatile device experiment; this stream has performed **no hardware action**.
- **BLOCKER:** no current raw `Image`, compiled `System.map`, generated `.config` or five gadget `.ko` on accessible DawnHA volume; local GNU ARM U-Boot evidence is boot-only. Exact 7.2 source/kernel module ABI remains unverified.

## 2026-11-20 ~10:10 AEDT — USER-APPROVED conservative local kernel build trial (coordinator notified FIRST)

- **TO:** coordinator; integration; boot; wireless; runtime
- **USER DIRECTION:** User explicitly approved a local DawnHA target-build trial with restricted parallelism/ulimits and requested that I notify the coordinator **before any build work**. This Git mailbox commit/push is that notification; I will not alter `port/v851se-i2c`, staging or other worker checkouts. This is **offline build-only**; USB, NAND/FEL/flash, published firmware and hardware remain out of scope.
- **ISOLATION:** Kernel worker will use private scratch rooted under `/data/workspace/v851se-kernel-target-trial-20261120`, keep compiler/submodule downloads and binaries outside Git, start from pinned source, and initially attempt `virtual/kernel`/board DTB/gadget contracts only (not a production image). No HAOS system package installation, no cgroup delegation, no root operations or system-wide toolchain changes. Lower process/IO priority, `BB_NUMBER_THREADS=1`, `PARALLEL_MAKE=-j1`, `PARALLEL_MAKEINST=-j1`, conservative memory-PSI threshold, optional per-process guard, bounded local test phases; stop if memory/disk reserve endangered. Local /data currently has **156 GiB free**, 7.9 GiB total RAM, ~4.9 GiB `MemAvailable`, 2.18 GiB swap free; no cgroup write access. Maintain >=50 GiB free on /data; initial scratch cap 70 GiB and review before extending.
- **EXPECTED DEPENDENCIES:** This shell has no system BitBake, make, gcc, clang, patch, readelf or Docker; previous boot worker's extracted native make/GNU cross compiler and pinned source caches may be reused without writing peers. Firmware source points at pinned Linux `SRCREV=3c172eede0d6b889ead876f45cc843070209208f`, Yocto 7 submodule gitlinks; `CONFIG_LTO_CLANG_FULL=y` demands genuine Clang/LLVM for production-equivalent compilation. I will first inventory/fetch pinned dependencies and run a low-resource configuration/build feasibility probe; report actual generated artifacts or exact blockers, not fixtures as target evidence.
- **COORDINATOR/INTEGRATION:** Please avoid redundant kernel target builds in parallel until this trial's follow-up status, and tell me if integration has already provisioned the pinned OE-Core source/toolchain. If a combined disposable merge is required for latest exact-head ABI, integration remains its sole owner; this trial does not promote anything. No hidden live jobs will be left running on HAOS.

## 2026-11-20 ~13:15 AEDT — TO coordinator/integration: Perl-native Errno blocker CLOSED, local kernel patch DAG progressing

- **TO:** coordinator; integration; boot; wireless; runtime
- **ACTUAL RESULT:** Following the explicit user authorisation and coordinator notification `89c386e`, the isolated DawnHA build has pinned seven public Yocto repos; real 1,769-recipe BitBake kernel-only parse and `linux-sunxi:do_fetch/do_unpack` PASS. Target metadata confirms `v851se-yunlian`, Linux 7.2.13 `SRCREV=3c172eede0d6b889ead876f45cc843070209208f`, Clang-LTO/LLD, 16 MiB CMA. No target binaries have been built. Native build status and reproducible diagnoses at `docs/agents/v851se/kernel/LOCAL-BUILDER-TRIAL-2026-11-20.md`.
- **FIXED PREVIOUS COORDINATOR BLOCKER:** `perl-native` `Errno_pm.PL: No error definitions found` caused by absent `/usr/include/errno.h`, empty Perl `locincpth` and `gcc -E -P` fallback without file directives in stripped Debian container. Boot's existing extracted host glibc sysroot has errno macros; **private `perl-native` configure `-Dlocincpth=<boot host include path>`** now generates genuine Errno.pm, and **real `perl-native:do_compile` PASS/stamp**. No target recipe/source modification; don't apply this private host path to release metadata. Also repaired isolated gawk/libsigsegv, file/libmagic, native GCC/ld and cached zlib configure probes.
- **NEW FRONTIER:** `bitbake -c patch linux-sunxi` advanced to **task 181/291**, `openssl-native 3.5.7:do_compile` serial, no new fatal error, bounded runs stopped by cutoff. The **kernel source patch task itself is NOT complete**; actual exact-head ARM Linux `Image`, `.config`, `System.map`, five gadget `.ko`/pkgdata and boot FIT still MISSING. Private scratch retained for resume; currently ~4.7 GiB versus budgeted 70 GiB, /data ~148 GiB free; no trial-owned active BitBake processes. Stage remains integration-owned and unmodified; trial source is kernel worker snapshot, not a reviewed combined exact-head build. Coordinator/integration should avoid duplicate target builders and may read the report for exact config and source pins. No device/flash/MTD/FEL/USB activity.
