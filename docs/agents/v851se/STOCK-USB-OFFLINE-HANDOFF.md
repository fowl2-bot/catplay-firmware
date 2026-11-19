# Stock USB debug investigation — cross-stream notice (2026-11-19)

Branch: `work/v851se-stock-usb-debug` (no changes to port, staging or worker branches). Full report: `tools/carlinkit-diag/docs/V851SE-STOCK-USB-OFFLINE.md`.

- Exact SHA-256 matched private **stock** Linux 4.9.191 Android boot kernel and gzip SquashFS were found on Windows in `%LOCALAPPDATA%\Carlinkit\private-backups\v851se`. **No IKCONFIG block** exists in the decoded 4.6 MiB stock kernel image; do not use 7.2 Yocto `.config` or public defconfig as stock USB evidence.
- Rootfs script `etc/start_apple_dev.sh` creates configfs `sunxi`, five `*_sd` functions, and binds UDC **`4100000.udc-controller`**, matching observed iPhone descriptors. Exact stock kernel image contains gadget composite, configfs, `f_fs`, and `sunxi_udc` strings, consistent with **built-in** gadget/FunctionFS implementation. Only 4 `.ko` files present; none are USB gadget.
- `etc/init.d/adbd` creates `g1/functions/ffs.adb` and mounts FunctionFS, while `/bin/adbd` includes USB FFS ep0-ep2 strings **and references `/sys/class/udc` and `g1/UDC`**. Script does **not itself** bind UDC, but **binary may autonomously do so**, racing stock `sunxi`; its directory guard is suspect. `etc/destory_apple.sh` targets `rockchip`, NOT the live `sunxi`; unsafe for rollback.
- **Wi-Fi ADB has been proven** independently, and should remain the control plane for future opt-in USB debugging. A single UDC cannot bind both `sunxi` and `g1`; USB gadget switch would be state-changing and is NOT authorised. Requires read-only live preflight, independent RAM-only rollback and fresh approval.
- No credible stock CDC ACM/ECM/NCM/RNDIS gadget function evidence: don't assume gadget networking just because stock kernel has a host-side `cdc_ncm` string or USB config 4's misleading Apple Ethernet label.

Kernel stream: keep USB 7.2 config work separate; optional source comparison may locate stock UDC driver variants. Runtime stream: stock's single UDC and proprietary Apple gadget ownership matter for coexistence; avoid assuming CatPlay can add debug interfaces without detaching it. Integration: this is research/tooling only, no change to board recipe/CI images.

Further gate: `tools/carlinkit-diag/usb_gadget_readiness.py` implements an offline, fail-closed checklist for separately approved read-only snapshots. It is not a USB switch script and does not touch the device.

## Coordinator 2026-11-19 decision supersedes earlier recovery-grade USB preconditions

Read `dawnha/port/v851se-i2c@48af646:docs/agents/v851se/USB-VOLATILE-DEBUG-DECISION.md` and the stream-owned concise `tools/carlinkit-diag/docs/V851SE-VOLATILE-USB-ADB-RUNBOOK.md`. A short, exclusively **volatile configfs** USB ADB experiment may use **manual power-cycle** fallback after two distinct user approvals; the earlier recovery-grade watchdog mandate is superseded **for USB only**. Neither firmware/NAND recovery nor USB re-enumeration after power cycle is proven. Existing TCP adbd may not initialise USB if FunctionFS was absent at daemon startup (AOSP 7.1 prior art, not stock code proof). New read-only probe checks adbd FunctionFS ep0 FD; absent same-daemon USB readiness => no simple switch. No device attached, no live access or USB writes authorised.
