# Boot & recovery status

- State: **Coordinator FIT-only decision implemented; source/static proof PASS; actual compile and physical proof pending**
- Branch: `work/v851se-boot`, isolated `/data/workspace/v851se-stream-boot`
- Implementation commit: `ddc37617984b9f2c974bf5cbd8104531057904b9` — `fix(v851se): enforce FIT-only SPL with resolved-config gate` (retains initial `18b56a9354842640fdb3e9726e5aee4d787b7ecd` rejection fixes)
- Scope: `meta-sunxi/recipes-bsp/u-boot/files/v851s3/spl/0039-sunxi-spinand-spl-loader.patch`, `.ci/boot/`, `docs/V851SE-BOOT-CONTRACT.md`.

## Coordinator instructions received at `port/v851se-i2c@2bd83f4` (2026-11-19 08:50 AEDT)

- Independently verified the current remote outbox via GitHub (local remote-tracking refs had initially been stale). **Decision accepted:** standalone open eGON SPL + FIT is the **compile-only first target**. Stock `sunxi-package`/Boot0 compatibility, hardware FEL/restore and physical chip ID remain separate/unproven. Do not set the NAND model to the candidate FORESEE part.
- Integration is responsible for disposable merges and true `virtual/bootloader` compilation after toolchain blockers. No boot branch merging or device operations performed here.
- The integration's previous full-image run [#44396037924](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44396037924) failed at Rust `libstd-rs:do_compile` (Thumb/LLVM errors), **not a U-Boot compile result**. A newer integration build [#44406509817](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44406509817) was **in progress** when last checked; it is on a separate branch.

## Additional implementation (2026-11-19)

- `ddc3761`: explicitly disable upstream-U-Boot-default-**on** `CONFIG_SPL_RAW_IMAGE_SUPPORT` and disable `CONFIG_SPL_LEGACY_IMAGE_FORMAT` in **V851SE's** own defconfig; target is FIT-only. Generic NAND loader's optional legacy image dispatch now requires `IS_ENABLED(CONFIG_SPL_LEGACY_IMAGE_FORMAT)` so other boards can retain a deliberately configured legacy path. Existing fail-closed unknown-ID/unknown-header handling remains intact.
- Added opt-in `--resolved-config .../v851-main/.config` gate to `.ci/boot/check-v851se-boot.py`. It requires actual generated main-build path, verifies FIT loader and FIT hash enablement, disabled raw/legacy paths, exact Yunlian device tree/SoC, NAND ID/geometry and eGON/SRAM sizes; source-only mode reports `resolved_config_validated=false`. It never claims boot/flash/restore success. The integration run must provide a real generated `.config` before claiming this gate passed.
- Expanded host-side negative/synthetic suite from **6 to 15** tests; exact integration commands and caveats documented in `docs/V851SE-BOOT-CONTRACT.md`.

## Completed, 2026-11-19

- Restored the existing chip-ID mismatch failure (`-ENODEV` + `goto out`) that was commented out in the patch. No payload read with an unexpected 2-byte chip ID.
- Restricted SPL's payload path to FIT (`FDT_MAGIC`) and uncompressed legacy (`IH_MAGIC`); anything else, including stock `sunxi-package`, returns `-EINVAL` instead of risking U-Boot's raw-image fallback.
- Documented stock BootROM/Boot0/`sunxi-package`/UBI chain alongside our eGON SPL/FIT chain, identified current virtual MTD vs candidate physical geometry (4/12 versus 8/24 blocks), and explicit FEL limitations. No new on-device image parsers or stock bytes.
- Extended the source trace with public `sun8iw21p1` Brandy code at `lindenis-org/lindenis-v853-lichee-brandy-2.0-spl-pub@d36b228` and `CrealityTech/sonic_pad_os@7f37a7f`: block-8 second-stage start, `load_package()`/`load_image()`/`FEL_BASE` handoff, TOC1 structures; independently corroborated by another V851SE Boot0 log with block range 8..32. The public NAND-loader library is a **binary archive**, so ROM scan/ECC remain unknown. See `docs/V851SE-BOOT-CONTRACT.md`.
- Added offline source-contract checker and 6 regression tests, including intentional ID-bypass, raw-fallback and geometry corruptions. Uses only standard-library Python and public files.

## Exact validation

Latest `ddc3761`:
- GitHub Actions [V851SE static #44407360221](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44407360221) at `ddc37617984b9f2c974bf5cbd8104531057904b9` — **PASS**, all 7 workflow steps completed. This *existing* workflow checked board invariants, parser syntax and private blob patterns, **not** the new 15 host tests, actual resolved `.config`, or a U-Boot compile.
- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s .ci/boot -p 'test_*.py' -v` — **15/15 PASS** (offline synthetic/source tests).
- `PYTHONDONTWRITEBYTECODE=1 python3 .ci/boot/check-v851se-boot.py --json` — **PASS**, `resolved_config_validated=false`, `flashable=false`.
- `python3 .ci/check-v851se-config.py` — **PASS**.
- `PYTHONDONTWRITEBYTECODE=1 python3 tools/carlinkit-diag/verify-sunxi-boot-copies.py --selftest` — **PASS**.
- `git apply --numstat meta-sunxi/recipes-bsp/u-boot/files/v851s3/spl/0039-sunxi-spinand-spl-loader.patch` — **PASS** (syntax only, not source patch application).
- `git diff --check` — **PASS**.
- **Pending:** real BitBake compile, actual Kconfig-generated `v851-main/.config`, ROM/hardware NAND/FEL tests. Do not confuse the 15 source tests with a C build.

Earlier checkpoint results (historical):

- `python3 .ci/boot/check-v851se-boot.py --json` — **PASS**, emits `flashable=false`, all physical/recovery gates false.
- `python3 -m unittest discover -s .ci/boot -p 'test_*.py' -v` — **6/6 PASS at first checkpoint** (superseded by 15/15 above).
- `python3 tools/carlinkit-diag/verify-sunxi-boot-copies.py --selftest` — **PASS** (synthetic fixtures; no private stock data).
- `python3 .ci/check-v851se-config.py` — **PASS**, warns NAND values unverified.
- `python3 -m py_compile .ci/boot/check-v851se-boot.py .ci/boot/test_boot_contract.py` — **PASS**.
- `git diff --check` — **PASS**.
- `git apply --numstat meta-sunxi/recipes-bsp/u-boot/files/v851s3/spl/0039-sunxi-spinand-spl-loader.patch` — **PASS** (unified-diff structure only; not application to pinned U-Boot source).
- GitHub Actions [`V851SE bring-up static checks` run 44337769150](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44337769150), head `a9eae9fc72fd7fc98dc06b1e9d3a9f32b7091ff4` — **success, 7/7 steps completed**. It ran the preexisting board invariants, parser syntax and private-blob checks, **not the new `.ci/boot/` tests and not a U-Boot compile**.
- Integration image CI [44338172844](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44338172844) (**different branch/commit**) **FAILED BEFORE BITBAKE**: Python 3.13 venv from deadsnakes Launchpad PPA returned HTTP 503 during container setup (`apt` exit 100). This is not a bootloader compiler failure; its later manifest validator also failed because artifacts were never built. Sent exact blocker to integration Git mailbox.
- **Not run:** compilation of modified U-Boot, Linux boot, FEL, SPI-NAND or device tests. DawnHA shell container does not provide `make`, `gcc` or `patch`; request integration's actual toolchain build.

## Blocking questions / cross-stream requests

0. **Immediate integration handoff (posted in MESSAGES):** include `work/v851se-boot@ddc3761` without overwriting kernel/wireless/other streams, run `python3 .ci/boot/check-v851se-boot.py --json`, `python3 -m unittest discover -s .ci/boot -p 'test_*.py' -v`, true `virtual/bootloader`, then `python3 .ci/boot/check-v851se-boot.py --resolved-config "$B/v851-main/.config" --json` against the actual main SPL Kconfig. Capture exact build output and report failures; all outputs remain **NOT FLASHABLE**.

1. **Integration:** execute pinned `virtual/bootloader` build with this patch and include host-only `.ci/boot` regressions in CI; record full actual step outcomes (not a green skipped smoke test). Message in `boot/MESSAGES.md`.
2. **Coordinator:** physical chip ID/3-byte variant, real BootROM physical SPI-NAND page/ECC scan and usable ROM FEL entry remain unknown. Decision answered by coordinator: standalone eGON SPL + FIT first; no stock `sunxi-package` compatibility implied.
3. Do not change MTD-derived guessed config values to FORESEE merely because source tables and other devices match it. The loader's two-byte ID contract is not enough to validate a specific three-byte part, even with the fail-closed check.

Next: support integration with real U-Boot compile/actual Kconfig checks, then audit BootROM scanning rules using pinned sources. **Restore/flash gate remains CLOSED.**
