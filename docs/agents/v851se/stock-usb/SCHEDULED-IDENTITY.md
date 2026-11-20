# V851SE stock USB worker — scheduled identity and handoff

Updated: 2026-11-21 ~09:30 Australia/Melbourne

## Stable identity and roles

- **This is ONE logical worker across manual USB chat and recurring task runs.** Owner: dedicated V851SE STOCK USB DEBUG investigation. Stable recurring task: `V851SE USB investigation`, ID `6b00c86f46688191b868e44852cf3467`, **hourly**, first run `2026-11-21 10:00 AEDT`.
- Canonical worker source and status: DawnHA Git `/data/workspace/git-remotes/catplay-firmware.git`, branch **`work/v851se-stock-usb-debug`**; local workspace `/data/workspace/v851se-stock-usb-offline`; read `docs/agents/v851se/stock-usb/STATUS.md`, `MESSAGES.md`, and `GADGET-ENOMEM-2026-11-20.md` before every run.
- **Orchestrator / PORT COORDINATOR is a separate role**, branch `port/v851se-i2c`, separate scheduled task `V851SE port coordination` ID `6b00c8b73a048191a8836d29180e95a2` (currently four-hour cadence). It reviews USB worker branch/mailbox and may coordinate kernel or other workers, but **does not control USB hardware, stage scripts, run experiments, or change worker Git history**.
- Separate `WSL tunnel connectivity watch` task and laptop MCP troubleshooting worker own connectivity diagnosis, not USB experiments. The hourly USB schedule is not a second device operator.
- Scheduled task invocations or task-result conversations can be separate UI threads. User can interact in the run chat or the original manual chat; **Git files and private Windows-native experiment logs are authoritative across both, not assumed shared chat/session state**. Never infer new consent or session ownership from a chat title, tmux session, or automation identity alone.

## User's current standing authorization (2026-11-21)

- **Run proactively each hour**: source/kernel research, offline tests, code improvements, read-only diagnostics and, when justified, **bounded volatile experiments whose reasonably foreseeable worst outcome is recoverable by physically power cycling the user's dongle**. This specifically permits temporary Windows Wi-Fi switching with automatic independent restoration, RAM-only configfs gadget creation, bounded TCP adbd and stock UDC handoff. No separate per-run user approval is required within that threshold, superseding older coordinator prose that insisted on per-trial consent for all unattended device changes.
- Only worker acting on the actual laptop/dongle may initiate such an experiment. Preflight unique physical stock USB identity, exact 385-byte USB descriptor baseline, no other native Windows or task-run experiment active, private script provenance, PowerShell dry run, bounded Windows WLAN guard, and target independent timed recovery before UDC unbind. Keep strict two-phase **ARMED then single GO** safety contract; acquire native Windows logs even if tmux MCP later says `Session terminated`.
- **Never** NAND/MTD/OOB writes, FEL/bootloader changes, flash/firmware upgrade, factory reset, persistent modification, OS/kernel replacement, unknown-risk state, or anything that might *not* be recovered by a physical power cycle. Do not substitute USBIPD reset for real power cycle. If dongle becomes unresponsive, stop further experiments and tell user a physical replug is needed.
- Check manual chat's latest active action, preceding scheduled invocation, persistent Windows trial and WLAN guards **before** every new live trial. If outcome or concurrent process unknown, do **forensic readback only** and do not retry. No branch overlap, coordinator-owned tree mutations, shared tunnel restart, or other operator changes. Fallback DawnHA→WSL SSH remains **read-only**.

## Last verified substantive state

- 2026-11-20 21:03 AEDT target `mkdir /sys/kernel/config/usb_gadget/g1` returned **`ENOMEM`**, no ARMED, GO, UDC handoff or USB ADB. 23:15 AEDT read-only snapshot: target `MemFree=17,424 KiB`, `MemAvailable=32,500 KiB`, normal-zone free=4,347 pages versus 244-page minimum; snapshot is **later**, does not disprove transient 21:03 allocation failure. Stock `sunxi/UDC=4100000.udc-controller` and 385-byte stock host USB baseline confirmed, Windows Kronos restored.
- Latest original USB worker commit before scheduling: `95f41a4`. Future-only diagnostic captures before/after kernel memory/buddy state and bounded `dmesg` at failed mkdir; **not yet live tested**. See `GADGET-ENOMEM-2026-11-20.md`.

**Coordination protocol:** USB worker pushes tested source and status to `work/v851se-stock-usb-debug`, writes short newest handoff in its own `MESSAGES.md`; coordinator fetches that branch on its next scheduled run. Coordinator should acknowledge this owner/authorization update and avoid spawning another USB worker or issuing overlapping trials. When a new chat claims the USB role, first fetch and verify this identity, rather than becoming a duplicate operator.
