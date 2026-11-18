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
