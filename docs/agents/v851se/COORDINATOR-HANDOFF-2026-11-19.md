# V851SE CatPlay port — coordinator handoff (19 Nov 2026, 20:06 AEDT)

## Mission
Port open-source CatPlay firmware to the Carlinkit/Yunlian V851SE (64 MiB DDR2, 128 MiB SPI-NAND, AIC8800, stock Linux 4.9.191) and ultimately demonstrate wireless CarPlay on hardware. No custom firmware has booted on this dongle. Stock USB ADB debugging is a development convenience and **not** bootloader/NAND recovery. Defer AX1800, AirPlay and dashboards.

## Important new physical-state update from user
The user says the V851SE dongle is **NOW ATTACHED to their Windows laptop** (19 Nov ~20:00 AEDT). This has not been verified by tooling. Previously it was disconnected. The USB-debug worker was told to continue offline and is working on preflight tooling. **Attachment alone is not authorisation to touch the dongle**, even read-only; explicitly agree on an initial read-only live session with the user before anyone contacts it. A state-changing USB gadget switch needs a further separate approval.

## Key coordinator decision already in Git
See docs/agents/v851se/USB-VOLATILE-DEBUG-DECISION.md, coordinator commit 48af646. The user accepts bounded risk for a **volatile** stock configfs USB switch: keep Wi-Fi ADB available; a manual power cycle is acceptable fallback if USB wedges. No heavy recovery-grade watchdog is mandatory solely for this experiment. Expected temporary switch: existing sunxi iPhone gadget to stock FunctionFS g1/ffs.adb on the sole UDC; verify TCP ADB and restore full iPhone descriptors afterwards. Linux 4.9 configfs failure/rebinding quirks and stock adbd UDC ownership can complicate this. No NAND/MTD/bootloader writes, raw OOB, FEL, persistent script changes or flashing. This does not relax the **separate firmware recovery gate**.

## Git and worker ownership (DawnHA authoritative)
Read /data/workspace/git-remotes/README.md and docs/agents/v851se/LOCAL-GIT-COORDINATION.md.
- Firmware bare remote: /data/workspace/git-remotes/catplay-firmware.git
- Engine bare remote: /data/workspace/git-remotes/catplay.git
- Git alias: dawnha; GitHub account suspended, Actions unavailable. Preserve origin, avoid depending on it. /media unmounted.
- Coordinator alone: port/v851se-i2c. Clean detached coordinator checkout /data/workspace/carplay-v851se-driver-audit; commit and push HEAD:refs/heads/port/v851se-i2c after checking current remote head.
- Integration alone: staging/v851se-cycle-20261119, worktree /data/workspace/v851se-merge-20261119. Older work/v851se-integration is not the active staging branch.
- Boot: work/v851se-boot, /data/workspace/v851se-stream-boot.
- Kernel: work/v851se-kernel, /data/workspace/v851se-stream-kernel.
- Wi-Fi: work/v851se-wireless, /data/workspace/v851se-stream-wireless.
- Runtime: work/v851se-runtime in both firmware and engine, /data/workspace/v851se-stream-runtime and /data/workspace/v851se-runtime-engine.
- Stock USB research: work/v851se-stock-usb-debug, /data/workspace/v851se-stock-usb-offline.
- Cross-project current-only board: /data/workspace/git-remotes/coordination/README.md; own snapshot coordination/carplay-v851se.md (replace, do not append history).
- Worker STATUS.md and MESSAGES.md under docs/agents/v851se/<stream> on each branch; coordinator decisions in COORDINATOR-OUTBOX.md. Do not force-push, reset worktrees, modify other workers' branches or promote staging without review.

## Verified Git refs as of 20:06 AEDT (re-check on resume)
- Coordinator port/v851se-i2c: 48af646 (will advance when this handoff is committed)
- Staging staging/v851se-cycle-20261119: 928dc38
- Boot work/v851se-boot: c945205
- Kernel work/v851se-kernel: 5fff329
- Wi-Fi work/v851se-wireless: 0ed49b7
- Runtime firmware work/v851se-runtime: 3e28142
- Old integration branch work/v851se-integration: dc29b07
- USB work/v851se-stock-usb-debug: a801f34
- Engine runtime work/v851se-runtime: eb89880

**Worker WIP:** USB worker has uncommitted changes to read-only scripts/parsers, and boot worker has two untracked generated-checker scripts. Leave those untouched; do not reset or commit on their behalf.

## Latest tested results (offline only)
- Integration/staging 928dc38: reviewed disposable combination of all six streams; **402 host/fixture tests passed, 1 expected skip**. Independently compiled five pinned U-Boot/SPL variants with boot's actual ARM GCC 12.2 toolchain, compiled 32,367-byte DTB and verified synthetic FIT gzip/CRC/load bounds using real generated Kconfig. **Actual production FIT, complete exact-head Yocto image, newest kernel/radio/gadget target modules, package QA and hardware boot remain unverified.** Read docs/agents/v851se/merge/LOCAL-SIX-STREAM-2026-11-19.md on staging.
- Boot c945205: pinned 60/60 patches apply, real ARM U-Boot/SPL builds, SPL SRAM/FIT compressed-size/allocator/64MiB safety, **140/140 host tests passed**. Actual NAND ID/ECC, raw-OOB restore, ROM FEL and production FIT/CMA unresolved.
- Kernel 5fff329: DTB/DTS/ABI tests; 18 synthetic gadget package-split tests. Earlier kernel/DTB compiled in GitHub CI but not at newest combined head.
- Wi-Fi 0ed49b7: 90 host tests; historical AIC8800 ARM32 module ABI compiled and verified. Newer package/driver work uncompiled at target.
- Runtime firmware 3e28142 + engine eb89880: 60 engine and 14 firmware host tests; BT/iAP2/AP reliability improvements. Physical CarPlay/BlueZ/AP still untested.
- USB a801f34: exact stock kernel/rootfs analysed, stock FunctionFS-capable adbd and sunxi configfs gadget established by offline evidence; 40 historical private ADB captures reviewed; **66/66 host tests passed** with rollback model and descriptor/snapshot probes. No live target preflight or USB ADB switching performed or approved so far.

## Next coordinator priorities
1. **USB session:** The device is now physically attached. Inspect USB worker's latest Git/WIP, tell them the new fact, and with user's approval coordinate **read-only** observation: laptop Ethernet internet, dongle Wi-Fi, TCP ADB, sole UDC, sunxi/g1 binding, FunctionFS, adbd and full stock four-config descriptor baseline. Then review a minimal, bounded volatile switch and ask for a **distinct user approval** before changing the gadget.
2. **Integration:** Recover a pinned Yocto/BitBake toolchain/environment if feasible; use working ARM cross tools for targeted builds. Reconcile latest streams, verify production FIT, kernel and radio/gadget module ABIs, package manifests and full firmware. Do not equate host tests with actual target boot; no staging promotion yet.
3. **Workers:** Continue independently useful tasks, consume mailbox dependencies, keep branch ownership and protect work-in-progress.
4. **Recovery:** Existing private ECC-corrected MTD backups and stock components are valuable but not restorable raw NAND/OOB proof. Never repeat unstable stock OOB ioctl experiments, touch FEL or flash absent separate approval and recovery gate.

## Confidentiality and limitations
Stock images, pairing/MFi keys, identifiers, raw private diagnostics and full stock dumps stay outside Git and public reports. DawnHA Git has usable current branch tips but partial/shallow older history and no off-host backup. No device action was performed by this coordinator.

## Recommended opening action
Fetch current DawnHA firmware and engine refs; read status/messages and this handoff; check USB worker WIP without altering it; confirm user's approval for read-only live USB diagnostics; then manage USB experiment and target-build backlog. Report concise evidence and blockers; don't repeat completed offline inventory.
