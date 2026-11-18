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
