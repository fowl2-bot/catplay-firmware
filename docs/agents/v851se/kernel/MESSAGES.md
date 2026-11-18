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
