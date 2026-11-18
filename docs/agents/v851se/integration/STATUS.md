# V851SE integration status

2026-11-19 | Branch: work/v851se-integration

- Created distinct worktree at /data/workspace/v851se-stream-integration.
- Added full-image CI workflow: c2a-system-bundle, virtual/bootloader, virtual/dtb; pinned Yocto submodules and CatPlay engine.
- Added V851SE-only CatPlay application and gadget driver inclusion to immutable initrd image without copying the reference board's NAND/OTA layout.
- Added failure-preserving build report and fail-closed artifact validator (board DTB/FIT/EROFS/UBI signatures, deployed package manifest, U-Boot, SHA-256, source provenance, warnings, cache mode).
- Local offline checks: python3 .ci/check-v851se-config.py PASS; 6 Python integration/publication tests PASS; Python syntax PASS.
- Initial CI run #44338172844: pre-BitBake Docker builder FAILED on deadsnakes python3.13-venv HTTP 503 (Nov 19); report artifact and exact logs available. No BitBake recipe executed.
- CI rerun #44339709129: deliberately cancelled before image publication after public-artifact licensing gate review.
- Dockerfile now adds bounded APT retries; report distinguishes Docker preflight from BitBake recipe failure.
- Public artifact staging now excludes full CatPlay initrd, UBI and opaque wireless blobs (AIC8800 redistribution rights unverified); image still built/validated/hashed within runner.
- Next: push hardened publishing gate, observe first actual complete BitBake attempt, triage precise recipe failures. No full-image success yet.
- Hardware: not accessed. Flash/release gate remains CLOSED.

## 2026-11-19 full-image CI checkpoint
- Run #44340448472 reached actual BitBake, parsed 1,772 recipes, but failed **at parsing** before compilation: "No recipes in default available for /workdir/meta-sunxi/recipes-system/c2a-initrd-image_%.bbappend".
- Integration fix: rename to exact c2a-initrd-image.bbappend matching the unversioned base recipe; add explicit static preflight guard.
- Failure bookkeeping fix: persist BitBake return code and elapsed time to runner files because GitHub step outputs can be unavailable for failed steps.
- No component recipe has compiled successfully yet; next CI run will test real dependency resolution.

## 2026-11-19 cross-stream offline compatibility
- In disposable local branch test/v851se-integration-wireless, merged origin/work/v851se-wireless into integration base with no conflicts.
- Wireless test suite: all 9 passed using pinned public vendor source 6e076049, plus 6 integration tests passed and V851SE static config check passed. No wireless changes merged into the integration stream; awaiting coordinator.
- Run #44343129040 is the next full BitBake test with corrected unversioned .bbappend; observed active in full build phase at 2026-11-19 03:13 AEDT. Outcome not yet known.
- Follow-up improvement: build manifest now strips ANSI color codes when counting and listing BitBake warnings/errors, covered by seventh host test.

## 2026-11-19 06:33 AEDT — completed full-image CI failure
- Run #44343129040 completed **failure** at 2026-11-19 06:16 AEDT after ~3h BitBake; 2,713 tasks attempted, one failed: `libcxx_22.1.3:do_prepare_recipe_sysroot`.
- Exact diagnostic: `/sysroot-providers/libgcc` installed by **both `libgcc` and `compiler-rt`**. This is a toolchain/sysroot dependency conflict, not a kernel/boot/wireless/runtime compile failure.
- The report step failed as expected; diagnostic report artifact `v851se-build-report-1` was uploaded. Its printed summary incorrectly shows exit 125, elapsed 0, zero log errors and missing artifacts: failure exit bookkeeping is not surviving this step, so report diagnostics are incomplete.
- No later integration-branch run exists at this checkpoint. Need determine why both providers enter libcxx's sysroot despite `PREFERRED_PROVIDER_libgcc:armv7ve = "compiler-rt"` in shared distro configuration; do not blindly change shared toolchain policy. Build success and image artifact validation remain unproven.

## 2026-11-19 07:18 AEDT — warm-cache confirmation and report repair
- Later run #44381857932 completed failure after 12m45s. Warm cache reused 1,482 tasks; BitBake again failed solely at `libcxx_22.1.3:do_prepare_recipe_sysroot` with `/sysroot-providers/libgcc` owned by both `libgcc` and `compiler-rt` (1,644 tasks attempted). This is reproducible, not a transient cache or network failure.
- CI's failed-step report still showed exit 125 and elapsed 0 because GitHub's `bash -e` terminates immediately when the piped build command fails. Fixed by disabling errexit around the captured pipeline; retain `PIPESTATUS[0]` and explicitly exit with that status after persisting diagnostics.
- Offline V851SE static validation, seven host tests and `git diff --check` passed. The provider conflict remains unresolved: do not change shared clang policy without resolved dependency/provider evidence. No successful bundle or artifact validation.

## 2026-11-19 07:54 AEDT — provider selection follow-up
- Run #44389765476 completed failure (13m02s), again `libcxx:do_prepare_recipe_sysroot` with `libgcc`/`compiler-rt` collision. Downloaded report `v851se-build-report-1`: phase `bitbake`, exit 1, elapsed 344s, correct error diagnostics; failure reporting repair is verified.
- Root-cause candidate: V851SE inherits `tune-cortexa7` from `armv7a`, whereas the existing Clang distro `PREFERRED_PROVIDER_libgcc:armv7ve = "compiler-rt"` applies only to armv7ve. Added V851SE machine override selecting `compiler-rt`, without changing shared distro or other boards.
- Static config PASS, seven host tests PASS, syntax and whitespace PASS. Effective BitBake dependency/provider graph cannot be inspected offline because pinned Yocto submodules are not populated in this worktree; CI must confirm whether an explicit `libgcc` recipe dependency still forces both providers. No image success or artifact validation yet.

## 2026-11-19 08:55 AEDT — coordinator outbox and latest full build
- Fetched latest `origin/port/v851se-i2c` and read `docs/agents/v851se/COORDINATOR-OUTBOX.md`. It reiterates offline-only authorization and Git mailbox coordination; no new integration-specific instructions.
- Full-image run #44396037924 completed **failure** after 1,269s, 2,835 tasks attempted, 2,282 reused. Previous `libgcc`/`compiler-rt` sysroot collision did **not** recur; machine-scoped provider selection is effective at least past that failure point.
- New sole failed task: `libstd-rs_1.94.1:do_compile` on `cortexa7t2hf-neon-oe-linux-musleabi`. Actual Rust/LLVM stderr: `rustc-LLVM ERROR: Do not know how to soften this operator's operand!` compiling `core`, and `<inline asm>:5:1: target does not support Thumb mode` compiling `compiler_builtins` (`.thumb`). Exit 101. These are target code-generation errors, not an artifact gate failure.
- CI failure report now correctly records phase `bitbake`, exit 1, elapsed 1269s, 29 warnings and three BitBake errors. No successful full-image artifacts yet.
- Need resolve Rust target/LLVM target feature and CPU/Thumb mode mismatch in pinned OE-Core Rust 1.94.1 with Cortex-A7 tune, rather than disabling Rust globally or relaxing validation. Precise evidence sent to coordinator mailbox. No flashable release, device access or public opaque firmware artifact.

## 2026-11-19 ~09:15 AEDT — substantial continuation backlog
- Refreshed coordinator outbox and `CONTINUATION-BACKLOG.md` at `origin/port/v851se-i2c`; peer branches kernel `e4578a7`, wireless `9128d7a`, boot `76c0058`, runtime `91de271`.
- Full-image #44406509817 still compiling when checked; no claimed success. Prior #44396037924 remains the latest completed full-image failure (`libstd-rs` LLVM ARM/Thumb codegen).
- Implemented `.github/workflows/v851se-components.yml` independent, build-only Yocto CI for `kernel-dtb`, `bootloader`, `wireless`, and `apps` recipe groups. On push it runs `virtual/kernel v851s3-dtb` without Rust image; selectable groups on workflow_dispatch. Separate alias, text-only failure logs, elapsed/exit diagnostics, no opaque module/firmware/full image upload. Initial dispatch was unavailable (GitHub 404 because new workflow not registered on default branch); branch push triggered #44410314325, running when checked. Do not claim a real kernel build until its result is inspected.
- Added two host regression checks for targeted recipe coverage and binary-artifact publication exclusion. 9/9 integration host tests pass, static V851SE config PASS, whitespace clean.
- In disposable `/data/workspace/v851se-integration-combined-smoke`, merged all four latest peer branches. Kernel machine file required a **real content conflict resolution**: chose kernel's version, verified `PREFERRED_PROVIDER_libgcc:v851se = "compiler-rt"` survived alongside MMC/CMA changes. Wireless, boot, runtime merged without conflicts. Combined static V851SE and kernel checks PASS; boot 15/15, wireless 10/10 with pinned vendor source, integration 7/7. This is a local smoke-only branch; **not** merged or pushed to integration/coordinator.
- Pending: actual component CI compile and ABI/artifact reports; Rust LLVM target flags/root-cause investigation; full image and package manifest; compiled merged kernel/DTB/U-Boot; native engine host CI and recovery/licensing gates. No device, FEL, flashing or public opaque firmware.

## 2026-11-19 ~09:30 AEDT — Rust failure confirmed, diagnostics hardened
- Full-image #44406509817 completed **failure**, same sole Rust std target-codegen failure as #44396037924: `libstd-rs_1.94.1:do_compile` exit 101; `core` LLVM `Do not know how to soften this operator's operand!` and `compiler_builtins` inline `.thumb` unsupported. `rustc --crate-name ... --target arm-oe-linux-musleabihf`; BitBake work tune `cortexa7t2hf-neon-oe-linux-musleabi`. This is not a fixed build; avoid blindly re-running the identical full-image job.
- Targeted kernel/DTB component run #44410314325 still compiling at last check, past Docker and cache steps; no claimed ABI or Image/DTB validation.
- Added `.ci/v851se-rust-diagnostics.py` to extract bounded/deduplicated target rustc command details and exact backend errors into text-only report artifacts, without multi-KiB cfg dump. Integrated into always-run full-image diagnostic step. Two new fixture tests; 11/11 integration tests pass. This makes the next targeted Rust experiment's actual flags inspectable; no speculative machine-wide Rust override applied.
- Remaining independent work: inspect completed kernel/DTB targeted run and request owner fix if necessary; target `libstd-rs` compile with effective `RUSTFLAGS`/target JSON before full image; validate real peer combined kernel/U-Boot/wireless ABI; actual signed artifact/package manifest checks. Recovery, licensing and device gates remain closed.

## 2026-11-19 — pinned OE-Core Rust target regression isolated and fixed (await CI compile)
- Run #44406509817 completed failed at `libstd-rs_1.94.1:do_compile` (Rust `core` LLVM float softening crash and `compiler_builtins` `.thumb` rejection), reproducing #44396037924. The separate component-only `kernel-dtb` CI #44410314325 was still compiling when checked; no premature ABI/DTB claim.
- **Verified root cause in pinned OE-Core `5d1aa5c806c0`:** `tune-cortexa7.inc` adds the `armv7ve` *machine override* (despite `TUNE_FEATURES` naming `cortexa7` instead of `armv7ve`). Our V851SE machine explicitly replaced `MACHINEOVERRIDES`, accidentally dropping `armv7ve` to exclude the unrelated `v851s3-aic8800d80` board. `rust-common.bbclass:target_is_armv7()` accepts only armv7a/r/m/ve tune features or machine overrides; with `cortexa7` features and the overridden list it returns False. This produced observed **`arm-oe-linux-musleabihf`** instead of `armv7-oe-linux-musleabihf`, losing required LLVM `+v7,+thumb2` feature selection in `rust-target-config.bbclass`.
- Restored `armv7ve` **only for V851SE** in `MACHINEOVERRIDES` while still excluding `v851s3-aic8800d80`; kept previously effective `PREFERRED_PROVIDER_libgcc:v851se = "compiler-rt"` unchanged. Shared Clang/Rust classes and other boards untouched.
- New preflight `.ci/check-v851se-rust-tune.py` runs actual **pinned** `target_is_armv7`, `rust_base_triple`, and `llvm_features_from_tune` Python functions from OE-Core, rejecting metadata drift, absent source in CI or wrong triple/features. Verified with files fetched from exact pinned source SHA `5d1aa5c806c0`: `armv7-oe-linux-musleabihf` and `+vfp2,+neon,+v7,+thumb2,+thumb-mode,+a7` (mocked datastore reflecting static machine/tune config; **not BitBake -e**). Added negative tests for missing override/forbidden PCB, and both image/component CI preflights require checked-out pinned class source.
- Upstream prior art: Alex Kiernan, 2026-07-01, OE-Core ARM AArch32 Rust target fix https://www.mail-archive.com/openembedded-core@lists.openembedded.org/msg220297.html (demonstrates `.thumb` requiring proper LLVM arch and Thumb features). Source-based fix here is earlier in `target_is_armv7` via the overridden `MACHINEOVERRIDES`; no global upstream patch necessary.
- Local `check-v851se-config.py` and 14 host tests PASS (1 source-dependent test skipped locally because submodule not populated; same test and strict pinned-source preflight run in CI), `git diff --check` PASS. Build outcome not yet known; kernel+wireless+boot merged source/ABI checks still pending. No device access, recovery/flash or opaque image publication.

## 2026-11-19 — FIT publication gate strengthened while builds compile
- Audit: a `fitImage` may contain a bundled initramfs/EROFS rather than kernel+DTB alone (`meta-carplay/conf/system/include/c2a/machine-boot/fit-erofs.conf` explicitly packs kernel, EROFS and DTB; `fit-erofs-light.conf` disables the ramdisk only when specifically selected). Filenames/magic alone cannot prove it contains no opaque AIC firmware.
- Hardened `.ci/v851se-public-artifacts.py` to **never publish FIT images** until actual contents and redistribution rights are established. Continue validating their build signatures internally, and retain public DTB/U-Boot and text manifest/report staging. Host test asserts FIT rejection even if filename looks familiar. No full EROFS/UBI or radio blobs publicly staged. 15 integration tests PASS (1 expected local pinned-submodule skip), static config and pinned Rust class metadata PASS.
