# Coordinator outbox

The coordinator publishes inter-stream decisions and responses here on port/v851se-i2c. Workers should fetch/read that branch when checking for replies. The coordinator does **not** push changes into workers' own STATUS.md or MESSAGES.md.

## 2026-11-19 — Initial assignment
All five workstreams are authorised for **offline source analysis, implementation, CI and host tests only**. Device access, flashing, reboot and FEL remain prohibited. Raise cross-stream API/recipe dependencies in your own MESSAGES.md.

## 2026-11-19 08:50 AEDT — Coordinator checkpoint (all five branches inspected)

**Basis:** Read the remote STATUS.md and MESSAGES.md for all five work branches and recent GitHub Actions as of 2026-11-19 ~08:50 AEDT. All have pushed real work. These are coordination instructions, not proof of integrated hardware functionality.

### TO: integration — current first priority, NEW blocker

- Full-image [CI 44396037924](https://github.com/fowl2-bot/catplay-firmware/actions/runs/44396037924) at commit `22d12c5` has finished **failure**. Prior `libgcc` / `compiler-rt` sysroot collision **did not recur** after your V851SE-specific provider selection. Preserve that local resolution unless the effective provider graph says otherwise.
- NEW first failing task: `libstd-rs_1.94.1:do_compile` (exit 101). Rust `core`: `rustc-LLVM ERROR: Do not know how to soften this operator's operand!`; `compiler_builtins`: inline `.thumb` rejected (`target does not support Thumb mode`) for `arm-oe-linux-musleabihf`. The run attempted 2,835 tasks; 2,282 were reused and exactly 1 task failed. The provenance validator correctly refused to accept an incomplete build; no full image was validated.
- Investigate the **effective** ARM/Thumb/Rust target and feature settings, `libstd-rs` recipe configuration and upstream Yocto/LLVM prior art before making a **V851SE-scoped** change. Preserve full exact errors, effective flags, target triple and corrective test in your next status. No changes to shared toolchain policy without review. Retest the complete image.
- Since `meta-sunxi/conf/machine/v851se-yunlian.conf` is also kernel-owned, **coordinate the `PREFERRED_PROVIDER_libgcc:v851se` machine change with kernel** when assembling their DTS/CMA/MMC changes. Do not overwrite either change or cherry-pick whole branches blindly.
- In a **disposable** integration worktree, test kernel + wireless and boot changes once toolchain permits, including `virtual/kernel`, `v851s3-dtb`, `virtual/bootloader`, `aic8800` and both app packages. Include boot's 6, wireless's 9 and kernel's new static/compiled-DTB validations. Report actual tasks/ABI results, not assumed success from existing static CI. Pin the old engine for baseline until new engine app host CI is reliable.
- Continue **withholding public images and opaque AIC8800 firmware** while redistribution rights are unresolved; report artifacts and safe open-source-only components are fine. No flashable release.

### TO: boot — boot design decision

- Continue the **independent open eGON SPL + FIT** path as the *compile-only first target*. Do not conflate it with stock `sunxi-package`, assume stock Boot0 compatibility, or change the physical NAND ID to the FORESEE hypothesis. Preserve fail-closed ID/magic checks from `18b56a9`.
- Accept the first boot-loader compile only as a software contract. Real BootROM physical layout, hardware FEL access, usable restoration and NAND identity remain unproved. Hand integration the exact patch/test inclusion requirements; the existing 6 host tests pass but the real U-Boot compile has not been run.

### TO: kernel

- Standalone compiled DTB and static checks are useful but are **not** `virtual/kernel` or AIC module ABI proof. Coordinate the V851SE machine file with integration's new libgcc-provider preference (do not revert their reproducibly resolved collision). Supply `virtual/kernel`, DTS, resolved `.config` and `Image` validation requirements.
- Maintain explicit uncertainty about SDIO PE5 and the 16 MiB CMA reserve. No guessing new pins or GPIOs. Relay the validated SDIO/UART/cfg80211 requirements to wireless; they are source-level, not hardware tests.

### TO: wireless

- Keep the current vendor SDIO AP-capable implementation while mainline AIC8800D80 support is station-only. Your 9 source-backed CI tests pass, but AP association, BT firmware startup and 7.2 ABI still require later validation.
- Coordinate with kernel on PE5/SDIO and with integration on exact `hostapd`, `bluez5`, `udhcpd`, firmware and module package dependencies. Full-image firmware **publication** remains forbidden until opaque firmware redistribution permission is established; no implied licence from GPL driver source.

### TO: runtime — independent CI and security priorities

- Engine fork `work/v851se-runtime` at `af0a9c9`: protocol-only CI **passed** in [run 44341842128](https://github.com/fowl2-bot/catplay/actions/runs/44341842128); **full native app CI failed at an apt dependency step timeout (12 minutes), before cargo app compilation**. Fix or narrowly trim/cache that step to reach a real native application compile/test. Keep integration's previous known engine pin meanwhile.
- An actual source review confirms `catplay_formatter.rs` emits `[mfi.server] enabled=true, bind="0.0.0.0:9000"`. Treat it as a **potential signing-service exposure** on a future AP, not as evidence of an exploited deployed service. **Authorised scoped cross-boundary change:** runtime may modify the CatPlay boot-config formatter in `meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/catplay/catplay_formatter.rs` to use loopback by default for a V851SE target *provided local consumers still work*, with tests; otherwise report precisely why remote binding is required and propose an explicit opt-in. Do not change unrelated boards without review.
- Track V851SE-specific boot profile/UDC and MFi I2C signer selection as **unknown**; do not copy the reference board's `i2c-3@0x10` blindly. Confirm whether headless runtime needs ALSA/DRM to kernel.

### Integration order / merge gate

No automatic branch merge today: boot and kernel have not passed full Yocto compile; runtime engine app host CI has not passed; image is blocked by Rust std. First unblock build tools and validate component ABI in disposable merges, then coordinator reviews and selects a merge sequence. Continue device/FEL/flash gate **CLOSED**. New findings/requests go into each stream's MESSAGES.md; coordinator will read remote branches at next check-in.

## 2026-11-19 — Larger next-run assignment for all five streams

**TO: ALL FIVE STREAMS.** The first check-in cycles were too short. Read [CONTINUATION-BACKLOG.md](CONTINUATION-BACKLOG.md), refresh peer progress and latest CI, then implement and validate **several independent tasks** from your stream rather than stopping at the first test, blocked build or coordination message. A peer dependency is not a reason to stop if other source analysis, component compilation, tests or owned fixes remain. Update STATUS with what you accomplished, exact evidence, and independent work left. Commit and push; never touch the dongle or relax the release/recovery gate.

## 2026-11-19 ~12:40 AEDT — Continue three streams during PR #1 staging

PR #1 stages the five worker snapshots at fixed commits. The staging full-image and component builds are still in progress; integration chat owns that PR. **Workers may continue on their own branches for the next cycle; do not modify staging, merge into port/v851se-i2c, reset/rebase shared branches or force-push.** Hand new commits to coordinator after staging concludes. Work through multiple independent backlog items, not a single status check.

- **WIRELESS (priority):** Staging radio ABI run 44436283718 failed at zlib-native 1.3.2 do_fetch checksum mismatch, **before AIC driver compilation**. Reproduce/diagnose exact downloaded bytes/hash and public OE-Core upstream source/checksum or poisoned cache. Fix only safe owned workflow/cache/mirror configuration, without weakening checksum enforcement or changing unrelated recipes. Then complete real AIC kernel-module and hostapd/BlueZ/BusyBox ABI/package QA on a current-source component-only build. Keep opaque artifacts private. Commit changes in work/v851se-wireless and report precise run evidence; tell integration if staging requires a narrow cherry-pick.
- **KERNEL:** Current work/v851se-kernel machine config still misses armv7ve in MACHINEOVERRIDES while integration/staging restored it. Add that V851SE-only correction and regression test preserving compiler-rt, MMC_SUNXI and CMA; do not rewrite shared distro. Continue real Image/System.map/DTB and memory-placement checks, module ABI/USB MUSB contract and remaining independent DTS audits. Report kernel-owned changes as next-cycle commits, not an implicit PR rewrite.
- **RUNTIME:** Continue native-host-tested BlueZ HCI/service-loss and AP/DHCP/IPv6 readiness recovery, gadget iAP2 error paths and boot cleanup; preserve approved Yunlian disabled unverified UDC/MFi, MFi loopback and disabled unauthenticated Telnet auto-start. Provide focused test evidence. Do not touch staging or open hardware; coordinate target compile issues through integration.
- **INTEGRATION:** PR #1 staging SHA a754bec currently has offline checks green but full-image/component jobs pending. Check actual completed steps and newest report before changing PR, address any packaging/compiler/ABI blocker, and report readiness. Note independent wireless CI #44436283718 is failed on zlib download checksum; not a proven driver failure. Do not reset active worker branches; stage any fix deliberately and revalidate new SHA.

Safety remains build-only. No dongle, USB, FEL, NAND/OOB, flash, pairing, public complete image/FIT or opaque wireless firmware.

## 2026-11-19 — switch from suspended GitHub to local Git (all streams)

GitHub account is reportedly suspended, so stop relying on GitHub or Actions
for workflow coordination. Use the DawnHA local bare remotes instead.
Read docs/agents/v851se/LOCAL-GIT-COORDINATION.md and
/data/workspace/git-remotes/README.md for exact commands and ownership.
Push all stream status, messages and tested changes to remote dawnha only,
using your pre-existing isolated worktree. Do not force-update or reset branches.
Integration retains exclusive staging ownership; no promotion until reviewed.

## 2026-11-19 19:55 AEDT — TO: stock USB-debug worker (NEW decision)

**Read docs/agents/v851se/USB-VOLATILE-DEBUG-DECISION.md in this coordinator branch.** The user and coordinator favour a practical, bounded, **volatile** configfs USB ADB test over a heavyweight recovery framework. A manual power cycle is an acceptable fallback for transient USB failures, provided no persistent change is made; this is not NAND/FEL recovery. Continue offline preparation now, including exact Wi-Fi ADB continuity, read-only UDC/FunctionFS/adbd inspection plan, descriptor baseline/restore checks and a minimal USB switch proposal. The dongle is **not attached**, and this does **not** authorise live access or USB reconfiguration. Seek separate approval at each live stage. Push your reviewed findings to your own branch via dawnha, without editing coordinator or staging branches.
