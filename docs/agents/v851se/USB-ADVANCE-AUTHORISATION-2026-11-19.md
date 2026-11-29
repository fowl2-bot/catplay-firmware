# Stock V851SE USB experiment: advance authorisation — 19 Nov 2026 ~23:55 AEDT

User said: "Whenever the laptop gets back online you’re approved to run the usb experiment." Exact bounded scope, fail-closed preflight, conditional Gate A and Gate B, and absolute exclusions are in `COORDINATOR-OUTBOX.md`, latest authorisation section.

At authorisation time, `Laptop-WSL` MCP `list_sessions` returned `McpServerError: Session terminated`; physical device and Wi-Fi ADB current state unobserved. No live action. Last actual stock snapshot shows only `sunxi` bound to one UDC, `g1` and FFS absent. `work/v851se-stock-usb-debug` owns scripts and experiment; worker has uncommitted reverse-engineering work, preserve it. When online, verify fresh runbook, private stock script/daemon analysis, independent local host timeout and descriptor/ADB checks; only short fully reversible *volatile* operations, abort rather than improvise if missing same-daemon FFS readiness. A daemon restart or substantially altered transport setup is outside this approved plan.

Do not interpret approval as permission for NAND/OOB/FEL/flash/recovery testing or promotion of experimental firmware.
