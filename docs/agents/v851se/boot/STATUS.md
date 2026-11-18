# Boot & recovery status

- State: **Checkpoint 1 delivered (offline/static); compile and physical proof pending**
- Branch: `work/v851se-boot`, isolated `/data/workspace/v851se-stream-boot`
- Implementation commit: `18b56a9354842640fdb3e9726e5aee4d787b7ecd` — `fix(v851se): reject unknown NAND IDs and boot formats in SPL`
- Scope: `meta-sunxi/recipes-bsp/u-boot/files/v851s3/spl/0039-sunxi-spinand-spl-loader.patch`, `.ci/boot/`, `docs/V851SE-BOOT-CONTRACT.md`.

## Completed, 2026-11-19

- Restored the existing chip-ID mismatch failure (`-ENODEV` + `goto out`) that was commented out in the patch. No payload read with an unexpected 2-byte chip ID.
- Restricted SPL's payload path to FIT (`FDT_MAGIC`) and uncompressed legacy (`IH_MAGIC`); anything else, including stock `sunxi-package`, returns `-EINVAL` instead of risking U-Boot's raw-image fallback.
- Documented stock BootROM/Boot0/`sunxi-package`/UBI chain alongside our eGON SPL/FIT chain, identified current virtual MTD vs candidate physical geometry (4/12 versus 8/24 blocks), and explicit FEL limitations. No new on-device image parsers or stock bytes.
- Extended the source trace with public `sun8iw21p1` Brandy code at `lindenis-org/lindenis-v853-lichee-brandy-2.0-spl-pub@d36b228` and `CrealityTech/sonic_pad_os@7f37a7f`: block-8 second-stage start, `load_package()`/`load_image()`/`FEL_BASE` handoff, TOC1 structures; independently corroborated by another V851SE Boot0 log with block range 8..32. The public NAND-loader library is a **binary archive**, so ROM scan/ECC remain unknown. See `docs/V851SE-BOOT-CONTRACT.md`.
- Added offline source-contract checker and 6 regression tests, including intentional ID-bypass, raw-fallback and geometry corruptions. Uses only standard-library Python and public files.

## Exact validation

- `python3 .ci/boot/check-v851se-boot.py --json` — **PASS**, emits `flashable=false`, all physical/recovery gates false.
- `python3 -m unittest discover -s .ci/boot -p 'test_*.py' -v` — **6/6 PASS**.
- `python3 tools/carlinkit-diag/verify-sunxi-boot-copies.py --selftest` — **PASS** (synthetic fixtures; no private stock data).
- `python3 .ci/check-v851se-config.py` — **PASS**, warns NAND values unverified.
- `python3 -m py_compile .ci/boot/check-v851se-boot.py .ci/boot/test_boot_contract.py` — **PASS**.
- `git diff --check` — **PASS**.
- `git apply --numstat meta-sunxi/recipes-bsp/u-boot/files/v851s3/spl/0039-sunxi-spinand-spl-loader.patch` — **PASS** (unified-diff structure only; not application to pinned U-Boot source).
- GitHub Actions [`V851SE bring-up static checks` run 44337769150](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44337769150), head `a9eae9fc72fd7fc98dc06b1e9d3a9f32b7091ff4` — **success, 7/7 steps completed**. It ran the preexisting board invariants, parser syntax and private-blob checks, **not the new `.ci/boot/` tests and not a U-Boot compile**.
- Integration image CI [44338172844](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44338172844) (**different branch/commit**) **FAILED BEFORE BITBAKE**: Python 3.13 venv from deadsnakes Launchpad PPA returned HTTP 503 during container setup (`apt` exit 100). This is not a bootloader compiler failure; its later manifest validator also failed because artifacts were never built. Sent exact blocker to integration Git mailbox.
- **Not run:** compilation of modified U-Boot, Linux boot, FEL, SPI-NAND or device tests. DawnHA shell container does not provide `make`, `gcc` or `patch`; request integration's actual toolchain build.

## Blocking questions / cross-stream requests

1. **Integration:** execute pinned `virtual/bootloader` build with this patch and include host-only `.ci/boot` regressions in CI; record full actual step outcomes (not a green skipped smoke test). Message in `boot/MESSAGES.md`.
2. **Coordinator:** physical chip ID/3-byte variant, real BootROM physical SPI-NAND page/ECC scan and usable ROM FEL entry remain unknown. Need a choice of whether the first full-image compilation assumes replacing stock Boot0 with CatPlay eGON SPL (no flash) versus stock Boot0 compatibility as a separate design path.
3. Do not change MTD-derived guessed config values to FORESEE merely because source tables and other devices match it. The loader's two-byte ID contract is not enough to validate a specific three-byte part, even with the fail-closed check.

Next: integrate a real compile check, audit the BootROM scanning rules using pinned sources, and test any follow-on changes offline. **Restore/flash gate remains CLOSED.**
