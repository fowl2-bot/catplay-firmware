# V851SE stock USB-debug stream — CURRENT status (2026-11-19 AEDT)

**Owner:** `work/v851se-stock-usb-debug` on firmware `dawnha` remote. **Coordination:** latest coordinator `dawnha/port/v851se-i2c@48af646`, specifically `docs/agents/v851se/USB-VOLATILE-DEBUG-DECISION.md`. GitHub Actions unavailable. Worker worktree isolated; staging, port, hardware, NAND, USB, firmware unchanged.

## Decision and present go/no-go

**Coordinator accepts a short, strictly volatile stock configfs USB ADB test with manual power-cycle fallback**, no separately proven recovery-grade watchdog prerequisite. This **does not** relax NAND/OOB/FEL/Boot0 recovery. The dongle is **not attached** and there is **no current approval for live access**. A second, distinct user approval must precede USB state changes.

**Conditional GO:** physical connection; separately approved read-only preflight; existing Wi-Fi TCP ADB stable alongside Ethernet Internet; verified single `4100000.udc-controller` owned by stock `sunxi`, `g1` complete and unbound; one stock `adbd` already has `/dev/usb-ffs/adb/ep0` FD open and `ffs.adb/ready=1`; complete stock USB host descriptor baseline; user can manually power-cycle. Only then seek second approval for bounded configfs switch. **NO-GO** for the simple switch if FunctionFS/`g1` absent, USB daemon uninitialised, owner/UDC unknown or TCP at risk. No automatic daemon restart/second process or speculative fallback.

**Practical runbook:** `tools/carlinkit-diag/docs/V851SE-VOLATILE-USB-ADB-RUNBOOK.md`. Proposed exact 30-second **foreground** UDC unbind/rebind shell sequence is *documentation only*, `sh -n` verified but **never executed**. Trap is best effort, manual power cycle is fallback; no claim of guaranteed rollback. Host checks both USB ADB and independent TCP ADB, then compares complete numeric four-config descriptors and iPhone function behavior. The existing `destory_apple.sh` mistakenly targets `rockchip` and must not be used.

## Verified offline evidence and new engineering

- **Exact saved stock images**, verified earlier against private Windows `%LOCALAPPDATA%\Carlinkit\private-backups\v851se`: kernel 2,779,136 B SHA-256 `d25a9b16ce32c67cb0d94488bbd5739a8d548baa1f09806d6f9a14f9e81239c7`; rootfs 12,976,128 B SHA-256 `fd551910bee12595ac5fd9d85f7cc38c200fdafb4b970e807af1fb592a4733bd`. No embedded IKCONFIG. Static binary shows configfs, FunctionFS, five `*_sd` iPhone gadget functions, sunxi UDC. Rootfs ships no USB gadget `.ko`; `g1/ffs.adb` setup recipe present but flawed parent guard. No stock source-level USB-ADB concurrency proof.
- **Previously captured** 40 private Wi-Fi ADB reports: 38 module snapshots show only AIC modules, 37/38 mounts show configfs and **0/38 show FunctionFS**. This is historical state, *not current device state*.
- **AOSP 7.1 prior art:** `adbd_main` checks for `/dev/usb-ffs/adb/ep0` at daemon startup and can bring up both USB and TCP. This is **not proof of Yunlian daemon behaviour**, but indicates late FunctionFS setup may need adbd restart (not authorised in simple experiment). Stock `/bin/adbd` string evidence has USB FFS ep0/ep1/ep2, `/sys/class/udc`, `g1/UDC` and `ADB_TRANSPORT_PORT` paths.
- Updated `usb_gadget_readiness.py` into explicit **read-only vs usb-switch** approvals and practical fallback gates; removed obsolete mandatory watchdog/non-reboot recovery. `ondevice-usb-readonly.sh` adds a privacy-preserving count of FunctionFS `ep0` FDs held by existing `adbd`, reporting `unknown` when unobservable. `usb_readonly_snapshot.py` handles this field. Original host-only descriptor comparator, private-image scanner, archived capture parser and fault model remain available; no unnecessary active USB controller tool added.

## Exact local validation

- `python3 -m unittest discover -s tools/carlinkit-diag/tests -q`: **71 tests PASS** on DawnHA, including revised approval/readiness and existing-daemon FunctionFS FD detection; no dongle.
- `sh -n tools/carlinkit-diag/ondevice-usb-readonly.sh`: PASS. Proposed future shell snippet extracted from runbook and checked with `sh -n` only: PASS, **not executed**.
- `python3 -m compileall -q ...`: PASS; `assemble-sys.py --self-test`, `verify-ubi-headers.py --self-test`, `verify-sunxi-boot-copies.py --selftest`, tracked binary/secret guard and `git diff --check`: run at final commit checkpoint. No GitHub CI.

## Remaining substantive uncertainties

1. **Current live single-UDC / `g1` / FunctionFS / existing `adbd` state**: requires future *separately approved read-only* stage. Saved reports cannot answer it.
2. Whether the **same stock `adbd` can concurrently maintain TCP and FunctionFS USB transport** after configfs switch: plausible from generic AOSP, unproven on the stock binary. If not already initialised, avoid restarting it in this simple test.
3. Real host USB ADB handshake, Windows driver/WSL USB forwarding, actual stock descriptor restore, and whether a user-controlled power cycle reconstitutes correct iPhone operation: need future separately approved state change and observation; no hardware guarantee.

Further detail and external sources: `tools/carlinkit-diag/docs/V851SE-STOCK-USB-OFFLINE.md`. No private image or raw ADB captures may enter Git; no change to staging/port or other workers.
