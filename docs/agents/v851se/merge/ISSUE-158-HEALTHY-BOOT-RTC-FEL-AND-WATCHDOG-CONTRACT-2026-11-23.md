# ISSUE-158 — Healthy-boot RTC FEL and watchdog health policy (offline-only)

**2026-11-23 AEDT. Source model + negative tests ONLY. No live recovery implementation or runtime changes.** Depends on approved ISSUE-157 boot-stage failure evidence and ISSUE-87 genuine Yocto gadget build. It does not change SPL, Linux, userspace runtime, an RTC register, or a watchdog file descriptor. All device/release actions remain CLOSED.

## Actual contradictory source behavior

- **Boot/SPL:** Patches 0035-sunxi-arm-fel-api-poc.patch and 0036-v851s-fel-recovery-flow.patch arm one-shot Boot0/SPL RTC GPR2 at 0x07090108 = 0x5aa5a55a before Linux. Boot0/SPL interprets this; immutable BootROM is not known to read it. No proven Linux healthy-boot clear exists. Warm reboot with the flag still armed may enter FEL instead of normal boot; neither Boot0-independent ROM recovery nor USB VID:PID 1f3a:efe8 has ever been observed on the sealed Mini SE.
- **Kernel:** Linux v851s_defconfig has CONFIG_WATCHDOG_OPEN_TIMEOUT=0 with CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y, so the kernel may feed the SPL watchdog indefinitely before userspace takes over. Changing to a positive timeout requires measured real cold-boot and handoff latency; any unmeasured number is unsafe.
- **Runtime:** carlinkit-otalib/src/watchdog.rs forks a detached child writing NUL to /dev/watchdog0 once a second independent of parent/app health. BootUltra::boot_early starts the feeder before detecting platform and mounting persist. A dead application can coexist with a fed watchdog; CONFIG_WATCHDOG_NOWAYOUT=y complicates shutdown.
- **USB/hardware:** BootPlatform V851SeYunlian has no verified UDC, role switch or MFi address; recovery_io and carplay_io both return None in its tests. The stock sunxi_dump MMIO debug bridge is not a safe dedicated RTC writer/readback API.

## Tested offline decision machine

The tracked, pure-Python .ci/v851se_boot_health_contract.py is an explicit **simulation-only**, no-device state model. It opens no sysfs/dev, issues no MMIO, timers, reboot, fork, networking or filesystem writes, and never authorizes a real hardware action. Its tracked source audit checks six production files and returns OFFLINE_BLOCKED_NOT_LIVE_READY with concrete blockers. Unexpected safety-relevant source drift fails closed.

State phases: BOOT_PENDING -> STABILIZING -> HEALTHY. A missing/stale/discontinuous health check during startup returns to BOOT_PENDING; missing the initial deadline latches EXPIRED. Any lost health or heartbeat gap after HEALTHY latches DEGRADED until a fresh boot ID. The model refuses duplicate/nonmonotonic/cross-boot signals, requires continuous periodic healthy samples for the entire dwell interval, and does not accept two isolated valid samples as proof of uninterrupted health. All six health signals are individually mandatory: rootfs mount, supervisor liveness, application readiness, USB gadget, network, and health-coupled watchdog ownership.

Only after continuously HEALTHY can a **hypothetical** feed_candidate be set. A hypothetical rtc_disarm_candidate additionally requires three independent simulated proofs: physically verified immutable-ROM external FEL, vetted safe RTC clear/readback, and measured kernel/userland boot timing. All model decisions, even when synthetic flags are true, return hardware_action_authorized=false. Python booleans are never hardware evidence or user permission. Test-time 30s deadline, 4s dwell and 1s freshness are synthetic, NOT production watchdog values.

**Important post-health gap:** A successful RTC clear means subsequent watchdog failure may reboot the same bad image normally rather than re-enter FEL. A one-time health latch is not an A/B rollback policy. The model therefore latches failure and explicitly flags that after a disarm candidate the actual RTC state and rearm path are UNKNOWN. A process that crashed cannot be assumed to rearm RTC before reset. The RTC warm/cold retention semantics are also unproven.

## Implementation handoff and hard gates

1. **SPL owner:** Decide whether to arm the FEL trap only for explicit new-image trials rather than unconditionally on every normal boot. Define a genuine bounded attempt latch and power-loss behavior; no U-Boot env bootcount exists. Do not write SPL or flash in this issue.
2. **Kernel owner:** Establish real source-matched watchdog userspace-handoff behavior and a privilege-constrained, board-specific RTC clear/readback/arm mechanism, rather than generic sunxi_dump MMIO. Measure cold-boot latency before a positive OPEN_TIMEOUT is proposed. Consider the true no-way-out watchdog implications.
3. **Runtime owner:** Replace the blind detached feeder with a single supervised owner, monotonic boot-scoped periodic heartbeats for root/app/gadget/network, and a deliberate recovery/reset policy. A PID or a self-reported Boolean is not enough to prove readiness. Failure must not keep feeding forever.
4. **Hardware/USB owner:** Observe actual sealed-device 1f3a:efe8 and prove RAM-only, zero-NAND-write recovery under separate authorised USB/host leases before ISSUE-157 L2. Prove raw physical SPI-NAND OOB/BBT and restorable copies before L3/L4.
5. **Integration:** ISSUE-5 remains BLOCKED until genuine FIT/root medium, 64 MiB DRAM+CMA and safe unbrick prerequisites are established. Host policy simulations must never unblock device operations.

Verification: .ci/tests/test_v851se_boot_health_contract.py covers synthetic success, each individual missing health/proof, stale/gapped/lost signals, latched failover, deadline, boot-ID/time enforcement, no live actuator and actual source drift. Existing full Python suite remains part of acceptance. This does NOT prove a live kernel driver, USB enumeration, cold-boot timing, or reliable physical reset-to-FEL.

**Only offline L0 design is presently actionable; L1 real FIT/timing gate and all L2+ live trials remain separately CLOSED.**
