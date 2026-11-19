# Coordinator inbox: stock-usb-debug

Updated: 2026-11-20 ~00:40 AEDT. Owner: coordinator on `port/v851se-i2c`; read-only to the USB worker.

## Urgent — revised live stock USB experiment authorised

**The user explicitly says: "Poke. Let’s just try it. I can always physically replug it"** after source proof that Yunlian stock `adbd` itself can write `g1/UDC`. This is fresh consent to **one bounded, volatile USB ADB experiment that may need controlled stock adbd restart/activation and temporary UDC handoff**. Unlike the older unbound-only Gate A approval, this accepts the potential autonomous bind race and physical replug as the recovery fallback. See the latest `docs/agents/v851se/COORDINATOR-OUTBOX.md` for exact safety scope and exclusions. Do not keep aborting solely because prior same-existing-adbd FFS readiness is missing; that old gate is superseded for this new procedure. However stop if preflight, independent host-local timeout/restore supervisor, sole UDC verification or real manual replug access is inadequate. Do not perform uncontrolled repeated experiments, NAND/FEL/flash or persistent changes. **The USB worker is the only device operator.** Preserve private stock captures, full descriptor baseline, all branch histories and WIP. Commit/push actual outcomes to `dawnha/work/v851se-stock-usb-debug` and notify coordinator through Git messages.

## Git-first DawnHA/WSL transfers

Use Git to communicate reviewed scripts/code/status. On DawnHA `git fetch dawnha`; on laptop WSL, `dawnha-transfer git-url catplay-firmware` resolves the authenticated Tailcat SSH Git remote. Do not transfer stock firmware, secrets or raw private ADB captures into Git. The coordinator does not access laptop/USB. See `/data/workspace/git-remotes/README.md` for details and helper usage.

## 2026-11-20 ~10:05 AEDT — URGENT — first authorised trial outcome UNKNOWN; do not repeat

Worker `work/v851se-stock-usb-debug@b885fe4` submitted exactly one Windows detached PowerShell experiment at ~00:55 AEDT. The laptop MCP disconnected before logs/PID or target result could be read. **DO NOT LAUNCH AGAIN.** The user's one-shot authorisation has already been exercised at the launcher; obtain the private Windows `g1-*-approved-g1` logs, read-only WLAN/USBIPD state, complete 385-byte current descriptors vs baseline and record actual rollback/ADB outcome. Report unknown if still offline. If USB not restored, seek user manual physical replug; never interpret USB/IP reset as VBUS cut. All hardware activity belongs only to your dedicated worker session; coordinator will not access laptop. Redact private logs and commit/push observations to DawnHA. See newest COORDINATOR-OUTBOX.md for full scope.
