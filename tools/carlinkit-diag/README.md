# CarlinKit diagnostics — read-only toolkit (v0.4-dev)

A **non-destructive** Windows/WSL/firmware-analysis toolkit for two physically different CarlinKit devices marketed under similar names. Includes sample JSON metadata derived from the three previously uploaded vendor firmware images, but **no proprietary firmware binaries**.

## Start here on your Windows laptop

Open PowerShell in `tools/carlinkit-diag` in this repository, **before plugging in a dongle**:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\windows-usb-session.ps1 -Tag v851se-usba
```

Then follow its prompt. It records USB before/after snapshots at 0, 3 and 10 seconds, with hardware IDs, serial candidates, class, driver metadata and device instance IDs. **Serial numbers are included by request**; Windows sometimes generates instance IDs that are not true serials. No extra tools, drivers or admin access are required for this first step.

Full instructions: **[USB-FIRST-SESSION.md](docs/USB-FIRST-SESSION.md)**.

## What the files do

| File | Purpose | Live target effects |
|---|---|---|
| `windows-usb-session.ps1` | Guided baseline + three Windows USB snapshots | Windows reads PnP records only |
| `windows-usb-snapshot.ps1` | Standalone Windows PnP snapshot/diff, serial included | Windows reads PnP records only |
| `usb_probe.py` | WSL/Linux USB sysfs inventory (serial, bound drivers, class) | Sysfs reads only |
| `windows-usb-etw.ps1` | Windows USB enumeration ETW trace | Host-side trace only; requires Administrator |
| `windows-wifi-readonly.ps1` | Offline Wi-Fi service and firmware inventory | Local TCP connects and one known GET |
| `windows-wifi-adb-test.ps1` | **Explicit opt-in** one-shot CGI ADB test + Linux inventory | Starts and attempts to stop `adbd`; no flash or reboot |
| `windows-wifi-cycle.ps1` | Autonomous Windows Wi-Fi change, ADB capture, restore + watchdog | Temporarily changes connected Wi-Fi; no firmware writes |
| `windows-wifi-launch.ps1` | Start the Wi-Fi cycle detached from WSL/tmux | Launches cycle so the remote connection may drop safely |
| `ondevice-readonly.sh` | Optional authenticated device-shell inventory: RAM, MTD, graphics, USB, device tree | Reads `/proc`, `/sys` and device-node filenames; **no writes** |
| `stock_usb_offline.py` | Exact-stock 4.9.191 boot/IKCONFIG and SquashFS USB capability audit | **Offline**, private images remain local |
| `stock_usb_capture_summary.py` | Redacted USB/FunctionFS/module summary of previously captured private Wi-Fi ADB reports | **Offline**, reads private JSON only; no devices or network |
| `usb_gadget_readiness.py` | Fail-closed offline review against future sanitized USB state snapshot | **Offline**, emits blockers only, never executes USB commands |
| `usb_readonly_snapshot.py` | Sanitize a future, separately approved USB gadget ownership probe log | **Offline**, unverified facts cannot authorize live operations |
| `usb_descriptor_baseline.py` | Check stored four-configuration iPhone descriptor order and numeric fields against a future restore | **Offline**, rejects incomplete/non-stock captures; private text stays local |
| `usb_gadget_rollback_model.py` | Pure-memory fault-model of USB ADB switching, timing and rollback failures | **Offline**, simulation only, not an executable on-device watchdog |
| `ondevice-usb-readonly.sh` | Optional *separately authorised* gadget/UDC read-only inventory | Reads `/proc`, `/sys`, names only; **no writes** |
| `windows-wifi-usb-watch.ps1` | Optional future host TCP/ADB/USB health observer; `-SelfTest` touches no devices | Host read-only; default run connects to existing dongle TCP service |
| `carlinkit_diag.py` | Offline `.swu` checks, component comparisons, one HTTP GET to `getversion.cgi` | Offline or *one* read-only GET |
| `firmware_evidence.py` | Offline U-Boot CRC verification, boot container metadata, vendor update stages | Offline only |
| `board-evidence.json` | Provenance metadata from the three real uploaded images | None |
| `docs/BOARD-BUILD-HYPOTHESES.md` | Image/board support plan and no-flash gates | None |
| `docs/FINDINGS.md` | Confirmed static findings and remaining unknowns | None |

All normal USB and Wi-Fi inventory scripts are read-only. **Exception:** `windows-wifi-adb-test.ps1 -StartAdb` deliberately sends a documented `submition.cgi` command to launch `adbd` on the user's own dongle. It attempts to stop that temporary service afterwards; power-cycle the dongle if ADB remains open. No script flashes firmware, modifies persistent settings, or intentionally enters a boot-ROM mode.

## Local WSL workspace and current ADB test

Windows **PowerShell 7.7** is installed and its execution of the diagnostic test was verified in preflight mode (including correct ADB host startup); the active dongle test has now succeeded with an authenticated ADB transport and read-only Linux shell. Prefer `pwsh` for new Windows scripts. The original Windows PowerShell versions remain usable where necessary.

The laptop has a **sparse checkout** at `~/src/catplay-firmware`, on branch `research/carlinkit-diagnostics`, containing only `tools/carlinkit-diag` (plus Git metadata). To receive scripts committed upstream, run `git pull --ff-only` from that directory. GitHub authentication is still needed for direct local `git push`; we currently publish via the connected GitHub integration and pull into WSL.

Raw results are local and Git-ignored under `tools/carlinkit-diag/reports/`; several previous Windows USB ETW and Wi-Fi inventory captures have been copied there. Do **not** push serials, device identifiers or raw ETL/binary firmware to the public fork. Commit sanitised analyses to the docs instead.

A copy of the current opt-in ADB test and Google's portable `adb.exe` have been staged in Windows Temp. In **Windows PowerShell**, while connected to normal Wi-Fi, start:

```powershell
pwsh -NoProfile -File "$env:TEMP\carlinkit-wifi-adb-test.ps1" -StartAdb
```

When prompted, join the dongle Wi-Fi, then press Enter. It targets only `192.168.50.100`. It starts temporary ADB over the stock web interface, verifies a real ADB handshake, collects read-only CPU, RAM, MTD, G2D, Cedar, drivers and FEL-sysfs inventory, then tries to stop ADB. Its report is written locally under `%TEMP%\carlinkit-diag-reports`; reconnect to normal Wi-Fi when done so we can inspect it from WSL. **Confirmed live result (2026-11-17):** the CGI request timed out (expected while the spawned service runs), TCP 5555 opened, the probe received ADB `CNXN`, `adb connect` and shell commands succeeded, and cleanup closed TCP 5555. See [live shell and hardware findings](docs/V851SE-NO-DISASSEMBLY-ACCESS.md#2026-11-17-adb-shell-confirmed-on-the-actual-v851se). Raw device results are private. The latest script also waits for Wi-Fi HTTP readiness to avoid repeating an initially timed-out run.

## Unattended Wi-Fi diagnostics

**Proven on the user's V851SE:** Windows switched from the home network to the dongle Wi-Fi, ran the full root-ADB inventory, stopped ADB and restored the home network in **39 seconds**, without manual intervention. The Windows-side process continues even while the WSL tunnel disconnects.

When asked to run another capture, trigger from the existing `carplay` tmux session using the already-staged Windows launcher:

```powershell
pwsh.exe -NoProfile -Command '& (Join-Path $env:TEMP "carlinkit-wifi-launch.ps1")'
```

For a no-network-change test, append `-DryRun`. The launcher returns the run ID immediately, with private Windows logs under `%TEMP%\carlinkit-diag-reports\wifi-cycle-<run-id>*`. The cycle joins the **saved** dongle WLAN profile, executes `windows-wifi-adb-test.ps1 -StartAdb -NoPrompt`, restores the original WLAN in a `finally` block, and starts an independent **210-second restoration watchdog** in case the main process crashes. A successful capture is also copied through the verified `\\wsl.localhost\Ubuntu\...` share into the Git-ignored local `reports/v851se/adb/` folder; script arguments can override the destination.

This is deliberately a **manually triggered on-demand task**, not a persistent Wi-Fi service or recurring job. The scripts do not reveal WLAN credentials, upload raw captures, persist a root service, flash vendor firmware or enter FEL. The user's initial approval to start temporary ADB applies to this diagnostic workflow. The logs and raw reports may contain private device information and are not committed.

## Offline firmware checks

Python 3.10+ is sufficient; standard library only.

```bash
python3 carlinkit_diag.py inspect firmware.swu ax_carplay_only.swu ax_combined.swu --output inventory.json
python3 firmware_evidence.py firmware.swu ax_carplay_only.swu ax_combined.swu --output board-evidence.json
python3 carlinkit_diag.py compare ax_carplay_only.swu ax_combined.swu
```

`firmware_evidence.py` validates U-Boot header/body CRC32 values and reports the V851SE Android boot container board name, without dumping embedded commands, keys or files. It does not unpack or execute vendor payloads.

One already-known read-only HTTP endpoint remains available (not a major investigation advance):

```bash
python3 carlinkit_diag.py probe
```

This connects to `192.168.50.100` and performs exactly one `GET /cgi-bin/getversion.cgi` with a timeout, no redirects and allowlisted metadata. The earlier iOS `curl -4` observation remains valid.

## GitHub Actions

CI tests this toolkit on GitHub-hosted **Windows and Linux** with Python 3.10/3.13, parses PowerShell without running the USB probe on the runner, and produces a downloadable ZIP artifact. See [CI and publishing](docs/CI-AND-PUBLISHING.md). No hardware, serial logs, or proprietary firmware are uploaded automatically.

## Verification and limitations

```bash
python3 -m unittest discover -s tests -v
```

CI runs offline tests and PowerShell syntax checks; the original firmware evidence was regenerated from three real images. **Live USB enumeration, HID descriptor reads, Windows ETW captures and Wi-Fi inventory have now been tested on the laptop.** The opt-in CGI/ADB test **succeeded on the actual V851SE**; the expanded hardware inventory in the latest version is not yet run. See `docs/V851SE-USB-FIRST-SESSION.md` and `docs/V851SE-NO-DISASSEMBLY-ACCESS.md` for results and limitations.

The tool has now obtained live **DRAM size (64 MiB), total MTD flash (128 MiB), CPU/SoC family, a working ADB shell and presence of G2D/Cedar kernel nodes**. It has not yet identified the NAND make/model, proved graphics/codec ioctls work, tested Bluetooth coexistence, or established serial console/recovery reliability. Do not equate the presence of `/dev/g2d` with tested compositing acceleration.

- V851SE first dongle: ARM32, firmware `202507291728CA`, `v851se-yunlian-cp`, combined CarPlay/Android Auto.
- AX1800 second dongle: Ingenic X1600 MIPS32, firmware `202504171406CA`, firmware variants CP-only and CP+AA, serial has `SD` suffix.
- The `get_showui` setting means **Background Mode**, not hardware-local UI existence.
- **AX1800 (NAND) is not AX1800M (NOR).** Do not use CatPlay's Mini Ultra NOR images on this dongle.

Open source references:

- [CatPlay core](https://github.com/catplay-labs/catplay)
- [CatPlay firmware](https://github.com/catplay-labs/catplay-firmware)
- [V851S port notes](https://github.com/catplay-labs/catplay-firmware/blob/master/docs/V851S.md)
- [AX1800M NOR port notes](https://github.com/catplay-labs/catplay-firmware/blob/master/docs/Carlinkit%20Mini%20Ultra.md)
- [Microsoft: USB devices with WSL](https://learn.microsoft.com/en-us/windows/wsl/connect-usb)

**Safety:** use only one male plug at a time, with the dongle disconnected from the car; preserve identity and flash backups; do not try unverified recovery modes or any flash operations yet.

## Stock USB debugging study (2026-11-19)

Read the [2026-11-19 bounded volatile USB ADB runbook](docs/V851SE-VOLATILE-USB-ADB-RUNBOOK.md) **first** (coordinator decision `48af646`; manual power-cycle fallback accepted, no mandatory recovery watchdog). See [the exact-stock offline report](docs/V851SE-STOCK-USB-OFFLINE.md). Existing private Windows `v851se-stock-kernel.img` and `v851se-stock-rootfs.squashfs` were SHA-256 matched and read offline. No stock IKCONFIG was embedded; the rootfs and kernel binary confirm built-in configfs/FunctionFS-style USB ADB support, but a Wi-Fi-controlled gadget switch requires a separate explicit approval and safe rollback. **No dongle was accessed.**
