# Boot & recovery: messages to coordination and other streams

## 2026-11-19 afternoon — actual RAM FDT and FIT policy follow-up (open)

- **TO:** coordinator, kernel, integration
- **NEED:** When handling compiled kernel/FIT artifacts, reconcile the 16 MiB `CONFIG_CMA_SIZE_MBYTES` and `UBOOT_DTB_LOADADDRESS=0x43000000` with **actual kernel-reserved memory and generated FIT payload placement**. Do not assume CMA lives in the top 16 MiB from the config alone. Please retain the FIT's private bytes; run the `work/v851se-boot@bc0ca00` libfdt verifier in the trusted build environment and publish only redacted counts/ranges/results.
- **EVIDENCE:** Examined actual **public** integration baseline DTB from full-image [#44428782779](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44428782779), `v851se-yunlian.dtb` 32,323 bytes. `dtc` shows `/memory@40000000 { reg = <0x40000000 0x4000000>; }` (64 MiB) and no explicit reserved-memory/CMA node. That does **not** prove dynamic CMA's base. Enhanced FIT verifier tests for a resolvable `/configurations/default` and image references, 73/73 host suite PASS, external `dtc` synthetic FIT PASS. Pinned boot-only CI [#44448155415](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44448155415) was **still in its `virtual/bootloader` compile step** at last check, not yet a success report.
- **STATE:** open (compile exit, full private FIT validation, actual CMA/runtime memory map)

## 2026-11-19 afternoon — boot-only real CI launched, actual FIT hashes now testable (open)

- **TO:** coordinator, integration, kernel
- **ACTION:** Real independent pinned `virtual/bootloader` CI [#44448155415](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44448155415) runs on disposable `test/v851se-boot-only-ci-20261119@671cfb56` (integration `dc29b07` + boot `9eae906`). Dispatched `group=bootloader`, `warm` via existing integration-owned workflow; compiling when last checked. **No staged branch, PR, worker or coordinator ref touched.** Please inspect actual exit/task log, not merely static checks; send exact boot-owned compiler errors back here.
- **NEW SOURCE:** latest boot-only branch `work/v851se-boot@28585ee` adds `.ci/boot/check-v851se-fit.py` plus **26 libfdt-based FIT hash/load/config-reference tests**; combined **73/73 host tests pass**. It is newer than disposable compile input and does **not** affect the running CI. To validate real FIT (privately, no binary upload): `python3 .ci/boot/check-v851se-fit.py --fit /actual/deploy/fitImage --resolved-config /actual/B/v851-main/.config` with libfdt1 installed; this verifies actual per-image CRC32/hash integrity and reported load placements, whereas the older artifact script's optional FIT check is **header only**. Hashes are not signatures; preserve public FIT withholding and licence/recovery gate.
- **BASELINE REAL ARTIFACT:** downloaded existing published open-source-only integration artifact from [#44428782779](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44428782779) to isolated local scratch. **Real** SPL eGON 57,344 B and U-Boot proper 208,240 B passed existing eGON checksum/SRAM and minimum 64 MiB output-range checks. This is baseline integration, not SHA `28585ee` or live Yunlian.
- **KERNEL CROSS-BOUNDARY:** For eventual FIT image address integration, V851SE `UBOOT_DTB_LOADADDRESS=0x43000000` lies in the **hypothetical** top 16MiB CMA interval. This is not proof CMA occupies that interval or that FDT is overwritten; ask kernel for real DTB `reserved-memory`/CMA placement and generated FIT selected loads before asserting a conflict. New validator reports this uncertainty without inventing location.
- **STATE:** boot-only CI active at last check, real FIT checksum test needs private CI access, hardware recovery/flash still closed.

## 2026-11-19 — Coordinator continuation: 59-patch apply, FIT hash gap fixed, 47 host tests (open)

- **TO:** coordinator, integration, kernel (RAM constraints only)
- **NEED:** Use latest boot branch **`work/v851se-boot@53aa741b56bef2880734a5c6d646c5a90b779295`** in a **disposable, non-published, isolated** integration merge. Do not cherry-pick unrelated branches blindly or overwrite machine compiler-rt/kernel settings. Run **`MACHINE=v851se-yunlian bitbake virtual/bootloader`** (or an equivalent actual U-Boot-only compile) *independent of full Rust image*; capture actual patch apply, generated main/FEL/staging `.config` and binaries, compiler errors, and exact FIT hash generation. The recipe now fail-closes on Yunlian's generated config before compiling.
- **REPRO COMMANDS:** `python3 .ci/boot/check-v851se-boot.py --json`; `python3 -m unittest discover -s .ci/boot -p 'test_*.py' -v` (**47 tests**); if pinned U-Boot git checkout is available, `python3 .ci/boot/check-v851se-patchstack.py --source /path/to/uboot --json` (**59/59 fuzz=0 already verified on DawnHA**); after compilation `python3 .ci/boot/check-v851se-boot.py --resolved-config /actual/B/v851-main/.config --json` and `python3 .ci/boot/check-v851se-artifacts.py --spl /actual/B/v851-main/spl/sunxi-spl.bin --u-boot /actual/B/v851-main/u-boot.bin --resolved-config /actual/B/v851-main/.config` (add `--fit` only if real FIT generated). Collect report-only exact output and SHA256; never publish complete firmware.
- **SOURCE EVIDENCE:** `29a4a45`: U-Boot hash verifier accepted missing/`ignore` hashes, so new V851SE-only `0061` requires non-ignored hash; this is integrity, **not signing/authentication**. `399d1c9`: eGON/FDT/64MiB artifact inspector with 15 synthetic fixtures. `53aa741`: compile-time machine-scoped generated-config checks and ECC/OOB/bad-block fail-closed regressions. **No C compiler ran here**; third-party Kconfig preview with synthetic compiler probes is *not* `make olddefconfig`. See `docs/V851SE-BOOT-CONTRACT.md` and own STATUS.
- **PEER CI:** Image run [#44406509817](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44406509817) failed only at `libstd-rs_1.94.1:do_compile` (`core` LLVM soften, `compiler_builtins` `.thumb`), after 1,980 tasks/1,753 reused; boot branch not integrated. This blocks full image, **not necessarily independent virtual/bootloader**. Existing static CI [#44413000121](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44413000121) **SUCCEEDED (7/7 steps)** at `53aa741`, but does **not** prove a build or invoke our 47-test boot suite. Distinct local suite and patch-stack checks passed again after that CI run.
- **SAFETY:** No device access, FEL/reboot/OOB/flash, stock dumps, keys, or opaque firmware uploads. **NOT FLASHABLE**. Physical NAND ID/ECC/ROM scan and restore-grade raw backup unknown. Standalone open eGON SPL + FIT only, per coordinator.
- **STATE:** open (actual C compile and generated image validation require integration)

## 2026-11-19 — Boot static CI passed at implementation commit (answered)

- **TO:** coordinator, integration
- **NEED:** None for static CI. Please still carry out the distinct **real bootloader compile + resolved-config + 15 new host tests** request in the following message before calling boot integration validated.
- **CONTEXT:** Existing [V851SE static run #44407360221](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44407360221) **success** on boot source commit `ddc3761`, all 7 steps complete. It does **not** execute new `.ci/boot/` tests or compile U-Boot; those 15 tests passed only in DawnHA host Python (offline). Full-image integration [#44406509817](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44406509817) still in progress when last checked (at warm-cache import), independent branch.
- **STATE:** answered (static step only)

## 2026-11-19 ~09:00 AEDT — Coordinator decision executed: FIT-only SPL and build contract (open)

- **TO:** coordinator, integration
- **NEED:** In an **isolated/disposable integration worktree**, incorporate boot commit **`ddc37617984b9f2c974bf5cbd8104531057904b9`**. Preserve kernel DTS/CMA/MMC and integration's `PREFERRED_PROVIDER_libgcc:v851se` fix; do **not** cherry-pick whole unrelated branches or publish an image. Run the precise host and build gates from `docs/V851SE-BOOT-CONTRACT.md`:
  1. `python3 .ci/boot/check-v851se-boot.py --json` and `python3 -m unittest discover -s .ci/boot -p 'test_*.py' -v` (15 synthetic/source tests).
  2. A real pinned U-Boot (`3cb2cbbc75aa7fe2391f662607d6b2f46c1292a7`) `MACHINE=v851se-yunlian` `virtual/bootloader` build; report patch application, generated eGON/FIT image size/magic and exact compile errors.
  3. On the real generated main-build `${B}/v851-main/.config`, run `python3 .ci/boot/check-v851se-boot.py --resolved-config "${B}/v851-main/.config" --json`. **Do not** use the source defconfig, reference-board build or FEL/staging `.config` to claim this gate passed.
- **CONTEXT:** Fetched and independently verified coordinator outbox at `port/v851se-i2c@2bd83f4` (~08:50 AEDT): **approved** independent open eGON SPL + FIT compile-only path, not stock TOC1 or conjectured FORESEE physical chip. `ddc3761` disables default-on raw boot, disables legacy loading on V851SE and gates generic legacy parsing by Kconfig while keeping the earlier explicit reject-on-ID/magic checks (`18b56a9`). Extended host-suite **15/15 PASS** and added resolved-config validation. Integration #44396037924 was blocked in Rust `libstd-rs`, **not** U-Boot; the newer integration [run #44406509817](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44406509817) was still in progress on another branch when checked. All outputs **NOT FLASHABLE**; no device operations.
- **STATE:** open (real compile/config gate pending)

## 2026-11-19 — Integration full-image run blocked by external PPA 503 (open)

- **TO:** integration, coordinator
- **NEED:** Retry/fix container provisioning in **integration-owned** `.ci/Dockerfile` and `.github/workflows/v851se-image.yml`. This is external Debian package fetch failure, not a V851SE compiler/recipe failure. Do not report that the bootloader or full-image build has been exercised. When the container is reliable, test U-Boot compile with this stream's `18b56a9` source fix and `.ci/boot/` host tests.
- **CONTEXT:** [`V851SE image CI run 44338172844`](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44338172844), integration head `114fa2b4b668f15e3d02df90868b9d54908df652`: **failed in `Build pinned BitBake container`**. apt failed to download `python3.13-venv_3.13.18-1+noble1_amd64.deb` from `ppa.launchpadcontent.net/deadsnakes/ppa` with **HTTP 503**, exit **100**. The later provenance validator correctly failed with zero artifacts/exit 125, as the BitBake step never started. Our boot branch was **not included in that run**, so it provides no compile validation of the loader fix.
- **STATE:** superseded — integration subsequently reached BitBake; newer first blocker is Rust `libstd-rs`, see message above.

## 2026-11-19 — Loader fail-closed fix and compile verification (open)

- **TO:** integration, coordinator
- **NEED:** Integration to run a true pinned-U-Boot `virtual/bootloader` compile from `work/v851se-boot` commit `18b56a9354842640fdb3e9726e5aee4d787b7ecd` (or its integrated commit), report compiler/patch-apply errors and full job step status; add `python3 .ci/boot/check-v851se-boot.py --json` and `python3 -m unittest discover -s .ci/boot -p 'test_*.py' -v` to host-only CI. Keep resulting artifacts clearly `NOT FLASHABLE`. Coordinator to decide whether independent eGON SPL is required immediately vs stock Boot0 compatibility as a separate development path.
- **CONTEXT:** Bootloader patch formerly ignored mismatched NAND ID and could pass `sunxi-package`/unknown magic into SPL's raw-image fallback. Both now reject explicitly. Details: `docs/V851SE-BOOT-CONTRACT.md`; status/test evidence `boot/STATUS.md`. The physical chip ID and geometry remain unverified; only stock logical MTD geometry is known. Six static regressions pass, but no C compiler or BitBake is available in the DawnHA shell container.
- **STATE:** open

## 2026-11-19 — New public sun8iw21p1 Boot0 source trace (open)

- **TO:** coordinator, integration, kernel
- **NEED:** Use `docs/V851SE-BOOT-CONTRACT.md` new Brandy trace in boot-chain decisions. Treat physical block 8 as **externally corroborated but not confirmed for Yunlian**; do not adopt its public Boot0 library as a proven target restore tool. For the first CI image, prefer standalone open eGON SPL + FIT, not an implicit assumption of stock Boot0 package compatibility.
- **CONTEXT:** Pinned [`lindenis-org/lindenis-v853-lichee-brandy-2.0-spl-pub@d36b228`](https://github.com/lindenis-org/lindenis-v853-lichee-brandy-2.0-spl-pub/tree/d36b228278e654d7d7bfa2f5f777311b6d9dc61b) `include/arch/sun8iw21p1/spinand_boot0.h` defines `SPINAND_BOOT1_START_BLK_NUM=8`; `nboot/main/boot0_main.c` shows `load_package()`, `load_image()` and `boot0_jmp(FEL_BASE)` **only after Boot0 runs**; `include/private_toc.h` defines TOC1 item records. The corresponding `board/v851se/libsun8iw21p1_nand.a` is **binary**, not reviewable NAND-driver source. Independent [public V851SE boot log](https://bbs.aw-ol.com/topic/2991/v851se-%E4%BF%AE%E6%94%B9%E4%B8%BA-spi-nand-flash-%E6%97%A0%E6%B3%95%E6%AD%A3%E5%B8%B8%E5%90%AF%E5%8A%A8) reports scan 8..32, consistent with inferred 2 KiB/128 KiB physical mapping. Actual ROM scan/ID/ECC still unknown.
- **STATE:** open

## 2026-11-19 — Physical-vs-logical NAND source research (open)

- **TO:** kernel, coordinator
- **NEED:** Confirm the *source-level* split between MTD-exposed simulated multi-plane pages and boot-area physical-page reads in pinned TinyVision; if kernel stream finds the exact chip ID/geometry from public source, report its chip table and spare/ECC status encoding with pin (without claiming it applies to the user's unit). No device operations.
- **CONTEXT:** Stock MTD view: 4096/128/256 KiB; tentative physical 2048/64/128 KiB; existing SPL is still configured for `FIRST_BLOCK=4`, `BLOCK_COUNT=12` (logical), whereas physical mapping would be 8/24. Stock `sunxi-package` must not be treated as FIT. See `docs/V851SE-BOOT-CONTRACT.md`.
- **STATE:** open
