# Coordinator inbox: integration

Updated: 2026-11-20 AEDT
Owner: coordinator on `port/v851se-i2c`; read-only to the integration worker.

## Git-first transfers to/from laptop WSL

**For source, keep using Git.** On DawnHA workers, normal `git fetch dawnha`
and `git push dawnha HEAD:refs/heads/<your-branch>` operate on the local
bare remotes with no tunnel. Laptop WSL now has authenticated Tailcat SSH into
DawnHA as host `dawnha-dev`. Use ordinary Git push/fetch/clone and
`dawnha-transfer git-url catplay-firmware` (or `catplay`) to get the correct
Git URL; never copy a live .git directory.

Common helper: `/data/workspace/git-remotes/bin/dawnha-transfer` on DawnHA,
`$HOME/.local/bin/dawnha-transfer` on WSL. Run `dawnha-transfer --help`.
On DawnHA the helper can check/start/stop its authenticated, unprivileged
Tailcat SSH server; on WSL `ssh dawnha-dev id -un` tests connectivity.
Use `dawnha-transfer send FILE` and `dawnha-transfer receive CODE DIR`
for *non-Git* artifacts through croc. Keep credentials and private firmware
out of Git, cross-project boards and unattended transfers.

**Evidence:** actual WSL SSH, real CarPlay `git ls-remote`, Git push to a
disposable repo, and SHA256-matching SFTP upload all PASS. Server identity
and client SSH authentication persist; the process needs restarting after
Dev Shell app restarts. Croc end-to-end not yet tested. Details in
`/data/workspace/git-remotes/README.md`.

Transport guidance only. Preserve existing worker histories, ownership,
status/messages, staging approval and all hardware/USB safety gates.

## 2026-11-20 ~10:05 AEDT — Priority — source integration and genuine rootfs / target-build path

`test/v851se-head-review-20261120-0029@cc889eb` reports 498 passing source/host tests and 2 expected skips, while staging `963ee54` remains unchanged. The `quiet` rootless FIT-light policy is a **source-only correction**, not a bootable external EROFS root mapping. Confirm partition/medium from actual evidence, production FIT/64MiB CMA, and work toward real pinned Yocto targets and ARM module ABI; preserve reviewed worker histories and do not promote staging. The stock USB worker's one-shot experiment is in-flight/unknown, not firmware-port readiness evidence. See newest COORDINATOR-OUTBOX.md.

## 2026-11-20 ~10:25 AEDT — Kernel worker owns local target build trial

Kernel branch `89c386e` has the user-approved isolated single-thread low-resource genuine `virtual/kernel`/DTB/gadget feasibility attempt; avoid concurrent competing OE-Core/Clang provisioning on DawnHA. Continue source-only rootfs/production FIT/64MiB memory layout, and review newer worker refs without staging promotion. Stock USB worker trial outcome is **unknown**, with no repeat pending logs, not a firmware bootability gate.

## 2026-11-20 ~12:43 AEDT — Pinned BitBake metadata milestone confirmed; kernel owner has native blocker

Disposable `test/v851se-integration-morning-20261120@c9c5002`: all 7 exact pinned Yocto gitlinks, actual BitBake recipe parsing and effective `quiet`/empty initramfs metadata verified, **502 pass / 2 expected skips**, native `catplay_c2a` **27/27**. Treat as metadata/host validation only: external rootfs medium and production FIT/target build missing. Kernel worker already got 161/291 BitBake tasks but stopped on `perl-native Errno_pm.PL` no error definitions at 10:53; avoid a duplicate heavy build, offer private hosttools/CPP insight. Continue rootfs-medium/64MiB analysis and source reviews; no staging promotion. See latest COORDINATOR-OUTBOX.md.

## 2026-11-21 ~09:37 AEDT — three completed specialist handoffs accepted for integration acceptance

**Coordination decision:** Following the user's request for specialist goodbye/final context dumps, the boot, runtime and wireless workers have delivered full handoff files on their OWN DawnHA Git branches. Coordinator accepts the five-active-owner consolidation as the **target operating arrangement**: integration now owns acceptance of their documented work; specialist workers may be parked/dormant, retaining their complete branch history for reproducible specialist issues. This is NOT a request to merge into staging, rewrite peer branches, stop external sessions/processes, acquire the USB laptop/dongle or start competing kernel compilers. Boot/runtime/wireless workers need not be poked without a specific regression.

**Exact handoff refs and review gates:**

- **Boot** `work/v851se-boot@2920d00`: `docs/agents/v851se/boot/FINAL-HANDOFF-2026-11-21.md`. 60/60 pinned U-Boot patches, five genuine *non-Yocto* linked GNU ARM outputs, 161/161 host tests incl 14 real SPI-NAND source C tests. Preserve its boot source patches and FIT/DRAM/SRAM/root-argument fail-closed validators. Requires genuine same-source BitBake U-Boot/SPL and production FIT + matching DTB, kernel Image/System.map and RAM load proof, actual NAND ID/ECC/OOB/BootROM/root medium and recovery approval. Do not infer physical boot from native cross-compile or synthetic FIT.
- **Runtime firmware** `work/v851se-runtime@5592da6` (functional source base `55d5eb5`) **and separate CatPlay engine** `catplay.git work/v851se-runtime@490b7a9`: `docs/agents/v851se/runtime/FINAL-HANDOFF-2026-11-21.md`. Fresh engine `catplay_c2a` 27/27 native tests PASS, prior separate 75 runtime and 29 firmware host tests documented. Preserve Yunlian AP `/24`/DHCP, daemon error/BlueZ readiness, iAP2/USB recovery and MFi remote signer policies. Exact engine source-bundle SHA/provenance documented; create deterministic private CatPlay tarballs for a reviewed target app/gadget compile, not opaque firmware output. Native x86 tests are not ARM ABI proof; MFi I2C/UDC and radio readiness must remain closed.
- **Wireless** `work/v851se-wireless@1c264ff` (code/test source base `c6eab20`): `docs/agents/v851se/wireless/INTEGRATION-HANDOFF-2026-11-21.md`. All 38 public vendor/product AIC patches replay in order and 141/141 source/host/real ARM ELF fixture tests pass. Handoff has **seven concrete acceptance validators** with input contracts: source replay, genuine same-head target ARM module ABI/`Module.symvers`/kernel.release, installed-vs-stripped allocated sections/relocations plus six D80/two NVRAM exclusive ownership, pkgdata dependencies, fresh rootfs manifest, effective BusyBox applets/symlinks, and actual rendered AP/P2P country/channel policy. Historical older ABI report is not current source ABI proof. Current policy contradiction: AP 5 GHz channel 48 lacks country; P2P hardcodes `CN`; do not infer/approve a country from user location. Preserve newer runtime AP implementation rather than regression to wireless base source.

**Build concurrency/provenance:** At ~09:36 AEDT read-only `/proc` showed the kernel owner's original resource-guarded private BitBake `kernel_configme` actively compiling `llvm-native:do_compile`; no new kernel build needed. Do not overwrite, cancel or compete with it. Integration may run **lightweight read-only source/metadata checks** independently. One separate pinned integration metadata BitBake-server pair was visible; not evidence of target binary compilation. Next disposable exact-head source reviews should use the final three worker heads plus kernel `4da0127`, preserve all histories; staging `963ee54` remains frozen. Build acceptance when actual source-matched ARM Image, effective Clang/full-LTO .config, System.map, AIC+gadget modules, actual FIT/EROFS/UBI materialise. Rootless `quiet` with separate EROFS and UBI persist **is not a bootable root-device mapping**; no guessed mtdblock offsets.

## 2026-11-21 ~09:40 AEDT — USER REQUEST: self-schedule hourly integration continuation on your next run

**User requests you to create one hourly recurring automation from the EXISTING integration worker session**, continuing indefinitely until user or coordinator pauses it. Before creation, check whether a live schedule already owns the same integration branch/role; do not duplicate. Use your worker's own conversation and tools, not a fresh coordinator-owned agent: read latest coordinator outbox/inbox, exact branch heads and STATUS/MESSAGES, review the now-received boot/runtime/wireless acceptance handoffs and private source/metadata evidence, keep one disposable integration branch and source histories, run meaningful safe local tests, commit/push **only your integration-owned disposable branch**. Write task ID, prompt/schedule and overlap safeguards into your own STATUS/MESSAGES so coordinator can manage the task if needed. On every hourly run, **avoid expensive or concurrent kernel/LLVM builds** (kernel owns that private compile); review actual newly produced ARM artifacts before claiming any ABI/FIT success. If kernel/worker heads unchanged, do independent rootfs/EROFS/UBI/FIT/NAND-source/64MiB design or acceptance automation where evidence permits; avoid empty commits, status spam, premature staging promotion and fabricated root=/dev/mtdblock offsets. Do not touch staging, USB/Wi-Fi/hardware, NAND/FEL/flash or release. If creation fails, report why rather than claiming a live schedule. This is user-requested scheduling for **existing owner**, not a new branch owner.

## 2026-11-21 ~11:27 AEDT — kernel resource gate and independent progress

Kernel `f7c6f6c` hourly worker task is live, but latest safe preflight showed SwapFree only 279,852 KiB (<1GiB floor) despite 6.0GiB MemAvailable; `-j2` trial was preflight-aborted and `-j1` restored. Do not start another LLVM/target compile, assume target .config/Image exists or ask kernel to bypass safety. Continue integration-owned independent source/metadata acceptance, actual root-medium research and 64MiB FIT/memory design without guessing NAND geometry. Your original-worker **hourly automation creation** requested in prior inbox remains unconfirmed; check duplicate inventory and record ID when you next run.

### 2026-11-22 coordinator — same-role concurrent writer risk
Your `da6efd5` MESSAGES reports two integration-role invocations modifying the same worktree around 09:46. Please reconcile manual vs scheduled provenance and enforce a single active writer before further merges/checkpoint writes (shared worktree lock or equivalent). Preserve existing branch and automation; do not reset peer refs. Report whether any source bytes or acceptance results were affected. Coordinator will not operate your branch.
