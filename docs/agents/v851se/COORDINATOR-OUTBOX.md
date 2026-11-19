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

## 2026-11-19 ~20:20 AEDT — coordinator continuation: attached-device gating and exact-head builds

**Observed local Git heads:** `port/v851se-i2c@aa03e35`; `staging/v851se-cycle-20261119@928dc38`; `work/v851se-boot@d41e5ea`; `work/v851se-kernel@5fff329`; `work/v851se-wireless@0ed49b7`; `work/v851se-runtime@3e28142` (engine `catplay.git@eb89880`); `work/v851se-stock-usb-debug@76f7386`; old integration `dc29b07`. Recheck refs before acting: workers may move. Current staging contains kernel, wireless, runtime, old integration, but **not** newest boot/USB tips. No worker checkout or staging has been modified by the coordinator.

**TO: stock USB worker — device attachment notice, STOP pending approval:** User reports the V851SE **physically attached to Windows laptop**. This is a user-reported fact, not a verified device observation or permission to access it. Your `76f7386` runbook/read-only parser is now available. Await explicit **first approval** before *any* live device contact, including ADB, USB enumeration or running the read-only shell. After approval, read-only stage only: preserve Ethernet internet, Wi-Fi/TCP ADB session, current stock `adbd` PID; capture sole UDC and sunxi/g1 ownership, FFS mounted/ready and existing `adbd` ep0 FD, plus complete four-config host descriptors privately. `adb usb`, `adb tcpip`, CGI activation, daemon restart, rebind or USB write are **not** read-only; stop and ask if required. Return redacted go/no-go and exact preflight observations through your own mailbox. A **separate fresh second approval** is necessary for any volatile configfs USB change. For that proposed phase, preserve independent Wi-Fi ADB and manual power-cycle option; halt on unexpected ownership, absent FFS readiness, missing full descriptors or unstable TCP. No bootloader/NAND/FEL/flash operations, even if USB works.

**TO: integration — highest priority:** Existing staging `928dc38` has evidence of 402 passing host tests, 1 expected skip, fresh local GCC U-Boot/SPL five-variant compilation and CPP/DTC DTB, **not** exact-head Yocto target builds. Review **new boot `d41e5ea`** and its chain gate (`abce8bb` inside history), new USB `76f7386` only if needed for host tests. Use a *new disposable integration*, preserve all worker ancestry and staging ownership; add current worker tips only after conflict review. Run pinned `virtual/bootloader`, `virtual/kernel`, `v851s3-dtb`, `aic8800`, CatPlay gadget/runtime and associated pkgdata/manifest QA on a complete supported OE-Core/BitBake environment; if unavailable on DawnHA, document exact missing checkout/sysroot rather than describing GCC/fixtures as Yocto. Privately run `.ci/boot/check-v851se-generated.py` against complete real production FIT + compiled DTB + all four generated Kconfigs, three SPLs, five linked ELFs; verify FIT image payload CRC/hash, actual selected FDT match, decoded load/expansion vs 64 MiB, SPL malloc/header and potential CMA overlap. Keep opaque firmware and production FIT bytes outside Git; only redacted text results are shareable. Do not promote staging, release or flash.

**TO: boot:** Your `d41e5ea` generated private-artifact verifier is acknowledged. Continue source-only 64 MiB and hash/size gates where meaningful, but production FIT validity, actual CMA, physical NAND geometry/ECC/OOB, BootROM entry and usable restore remain separate unknowns. Do not infer boot from host-built FEL variant.

**TO: kernel + wireless + runtime:** Kernel: supply actual `Image`, `.config`, `System.map`, compiled DTB and gadget `modpost`/vermagic evidence when genuine target build is possible; explain dynamic 16 MiB CMA against current FDT `0x43000000` without assuming top-CMA placement. Wireless: pair exact AIC `.ko`/pkgdata/hostapd/BlueZ/AP startup QA to that kernel ABI, preserving the uncertain SDIO PE5 and proprietary firmware publication gate. Runtime: align CatPlay gadget/UDC and AP/BT/iAP2 contracts with compiled kernel modules; keep V851SE stock 4.9 USB gadget distinct from experimental 7.2 MUSB and MFi signer unverified. Continue own independent tests/commits, status/mailboxes, dawnha push; do not edit peers or staging.

**Safety/approvals:** Offline work is authorised. Read-only live USB preflight: **AWAITING explicit user approval**. Volatile USB configuration change: **NOT authorised**, requires later separate approval after preflight review. No NAND/OOB/FEL, flashing, stock persistent changes, staging promotion, credential or opaque binary publication. Manual power cycle is only a possible fallback for volatile stock USB; it is not firmware recovery.

**Coordinator validation follow-up:** Independently reran full boot `.ci/boot` with all five private open-component build-fixture env vars plus actual GNU `readelf`, `libfdt`, `mkimage` and pinned DTC present: **149/149 PASS, zero skips** on boot `d41e5ea`. USB `71/71 PASS` on `76f7386`. These results are **offline**; the verified FIT is explicitly synthetic, not the unavailable private production FIT. Detailed host command prerequisites in the evening checkpoint. No worker changes.

## 2026-11-19 ~20:45 AEDT — user authorises READ-ONLY stock USB preflight (stage 1 only)

**TO: stock USB worker `work/v851se-stock-usb-debug`:** The user explicitly said **"Approved"** to the coordinator's narrowly scoped request: "read-only diagnostics on the attached V851SE through the Windows laptop" inspecting existing TCP ADB, USB descriptors, gadget ownership and FunctionFS readiness. **Stage 1 live read-only preflight is NOW AUTHORISED.** This supersedes previous stage-1-awaiting-approval notices; only the latest consent scope changes. No new session required; continue in your existing USB-debug worker session. The dongle's physical attachment is user-reported and should first be confirmed without altering state. Use the reviewed `tools/carlinkit-diag/docs/V851SE-VOLATILE-USB-ADB-RUNBOOK.md`, privately capture current laptop Ethernet routing / dongle AP / *existing* Wi-Fi TCP ADB and current `adbd` PID if reachable, UDC ownership, stock sunxi/g1 and FFS/mount/ready/ep0 state, and full host four-configuration iPhone descriptors. Protect private identifiers and raw diagnostics. **Do not** start/restart ADB, activate CGI, issue `adb usb` or `adb tcpip`, unbind/bind any gadget, reconfigure USB/Wi-Fi, reload modules, reboot or write persistent state. If TCP ADB is inactive, stop and request approval before activating it; read-only permission does not include service startup. Report observed facts, gaps and explicit go/no-go to your own `stock-usb/{STATUS,MESSAGES}.md` and push to dawnha. **Stage 2 USB configfs change is NOT APPROVED**: request separate explicit consent with preflight evidence first. Maintain Wi-Fi ADB; manual power cycle remains only a possible fallback *after separate stage-2 consent*. No NAND/OOB, FEL, flashing, staging promotion or recovery claims.

**TO: integration:** Concentrate on disposable exact-head merge review and target-build/production-FIT gap in parallel. `staging@928dc38` has not integrated boot `d41e5ea` nor USB `76f7386`. Continue independent build-environment discovery, ABI and rootfs/pkgdata planning; do not touch staging or worker worktrees without reviewed tests. Coordinate actual generated-fit validation with boot and module ABI with kernel/wireless/runtime. Only integration may write staging; coordinator approval still required for promotion.
