# V851SE stock USB-debug stream — CURRENT status (2026-11-19 AEDT)

**Owner:** `work/v851se-stock-usb-debug` on firmware `dawnha` remote. **Coordination:** latest coordinator `dawnha/port/v851se-i2c@ded093e`; original risk decision `48af646` in `docs/agents/v851se/USB-VOLATILE-DEBUG-DECISION.md`. GitHub Actions unavailable. Worker worktree isolated; staging, port, hardware, NAND, USB, firmware unchanged.

## Stage 1 live preflight — 2026-11-19 AEDT (`port@ded093e`)

**Stage 1 is approved and PARTIALLY OBSERVED (host only); the on-device part is BLOCKED. Stage 2: NO-GO.** At first, Laptop-WSL's `list_sessions` repeatedly failed with `McpServerError: Session terminated`; on retry it recovered. A new isolated tmux session `v851se-usb-stage1-20261119` was created without touching existing workers. The Windows host was queried by PowerShell through WSL using only local inventory, TCP connect and the *already running* Windows ADB server. No ADB server started, no `adb connect`, `adb tcpip`, `adb usb`, USB bind/pass-through or network changes.

Current live host observations (private identifiers excluded):

- Windows reports **two healthy PnP entries** for stock iPhone-like `05ac:12a8`, classes `WPD` and `USBDevice` (one device may create multiple PnP nodes). This corroborates a physically attached stock-style USB gadget, but does **not** prove dongle identity or full descriptor contents.
- `WiFi` is UP but has **no `192.168.50.*` address**. The selected route both to `192.168.50.100` and to Internet `1.1.1.1` uses WiFi, **not a physical Ethernet Internet uplink**. Only `vEthernet (WSL)`, `Tailscale` and `WiFi` were reported UP; no physical wired Ethernet was reported UP. No host routes or Wi-Fi association changed.
- TCP connect to `192.168.50.100:5555` **timed out**. Windows has an **already running** local `adb` server listening on `127.0.0.1:5037`, but its existing `adb devices` list contained **no connected device** (including no dongle TCP transport). `adb` is not installed in WSL PATH; Windows binary resolved from the *existing* server process. No new transport was initiated.
- `lsusb -d 05ac:12a8` in WSL returned no device: the host USB gadget is **not forwarded into WSL**. Windows `usbview.exe` was not on PATH, so no complete four-configuration `lsusb -v` descriptor capture was available. **PnP VID:PID is not a complete descriptor baseline.**
- As required by fail-closed runbook, **no on-device shell executed**. Current stock `adbd` PID, sole target UDC and stock `sunxi/g1` ownership, FFS mount/ready/ep0 FD, and all four current USB configuration descriptors remain **unobserved**. Historical observations are not current evidence.

**Decision:** Stage 2 simple switch **NO-GO**: absent working independent TCP ADB, preserved wired Internet path and complete USB baseline; also UDC/FFS readiness unknown. Do not activate ADB or associate/switch the laptop Wi-Fi, forward USB into WSL, restart services or touch target state under this approval. Next prerequisite: a network arrangement keeping the ChatGPT/WSL tunnel and an independent Internet uplink while reaching the dongle AP, plus separate approval for any necessary host connection changes. If TCP ADB is absent once routed, ask separately before starting it. Stage 2 always needs its own explicit approval.

**Offline validation:** `python3 -m unittest discover -s tools/carlinkit-diag/tests -q` -> **71 passed** on DawnHA; `sh -n tools/carlinkit-diag/ondevice-usb-readonly.sh` -> PASS. Hardened optional Windows watcher: `-CheckExistingAdb` fails closed if no default host ADB server is already listening, or custom ADB server configuration is detected; prevents inadvertent local server autostart. PowerShell runtime syntax was not validated on DawnHA (no `pwsh`); the read-only Windows host probes above were run successfully. No device commands, CGI, configfs writes, service activation, Wi-Fi/USB changes, reboot, NAND/FEL or flashing performed.

## Follow-up — user-directed self-restoring Windows Wi-Fi cycle

The user separately directed use of the previously proven Wi-Fi cycling technique. Confirmed by **Windows** `usbipd list` that `05ac:12a8` is present at bus ID **`1-1`** in state **Shared**; it is a Windows-owned device, not missing due to an unrecognised physical USB port. WSL still has no attached copy, which is expected without forwarding (not approved). The Windows temporary directory retains the earlier cycling and launcher scripts plus the saved `VehiConn_5CCD` WLAN profile. Reviewed staged `-HttpOnly` branch: it switches to the saved dongle WLAN profile with an independent watchdog, tests TCP 80 only, and restores the original WLAN; it **does not** call `adbd`, CGI, ADB CLI or USB configuration.

Launched `carlinkit-wifi-launch.ps1 -HttpOnly` via Laptop-WSL as requested. The command was accepted but remote MCP connectivity dropped at the expected Wi-Fi switch before its result/logs could be read. Subsequent `list_sessions` calls returned `McpServerError: Session terminated`. **Do not claim that the cycle, AP association, HTTP reachability, watchdog or original-Wi-Fi restoration succeeded** until the Windows log has been inspected. The script is designed to restore the original profile even across MCP disconnection; this is not a verified postcondition. Its HTTP-only mode does not verify ADB 5555 or on-device UDC/FFS. Stage 2 **remains NO-GO** and no dongle state-changing operations have been requested.

## Decision and present go/no-go

**Coordinator accepts a proposed short, strictly volatile stock configfs USB ADB test with manual power-cycle fallback**, no separately proven recovery-grade watchdog prerequisite. This **does not** relax NAND/OOB/FEL/Boot0 recovery. The dongle is user-reported attached; Stage 1 read-only diagnostics are explicitly approved; host preflight completed partially after the laptop connector recovered, but on-device diagnostics are blocked by absent TCP ADB/Wi-Fi AP route. A second, distinct user approval must precede USB state changes.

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
