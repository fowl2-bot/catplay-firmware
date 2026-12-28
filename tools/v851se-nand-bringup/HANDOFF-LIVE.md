# CatPlay V851SE live NAND handoff

2026-11-26 UTC (updated twice: BT fix flash; then pairing-enablement investigation + agent handover). The active workspace is `/data/workspace/catplay-nand-bringup`. See [Gemini's handoff](HANDOFF-CODEX.md) for the platform, original approvals, handling of private backups and pinned artifact paths. This file supersedes its live state and its recommendation to choose the timed SPL solely from Phase 2B.

## AGENT HANDOVER — read this first (2026-11-26 late AEDT)

### Dongle state right now (SAFE, all channels work)

- Booting standalone from NAND on the FLASHED BT-fix chain: gp2only Boot0
  (untouched) -> NEW mtd1 U-Boot (bootargs `rdinit=/init console=ttyGS0,115200`)
  -> NEW mtd3 fit_a (DTB has `c2a,uart_baud = <0x1c200>`).
- Kernel-level Bluetooth is FIXED and live-verified: clean hci0 at 115200 both
  sides, console on ttyGS0 (COM4 also shows kernel printk now — nice side effect).
- COM4 + USB-NCM (10.42.0.1/24 <-> 10.42.0.2) work; Wi-Fi AP `CatPlay-RAM`
  192.168.50.1/24 up via the script stack; persist key intact
  (/mnt/persist/catplay/wifi-key).
- `catplay_c2a` running with an EXPERIMENTAL c2a.toml (persist overlay):
  [bluetooth] enabled=true name="CatPlay", [wifi] enabled=true,
  [mfi.server] enabled=true (127.0.0.1:9000, live), [gadget] STILL false.
  Revert = sed those lines in /mnt/runtime/opt/catplay/c2a.toml + restart daemon.
- Daemon restart recipe (COM4 SH, replicates /etc/l3b-start.sh exactly):
  kill $(ps | awk '/catplay_c2a/ && !/awk/ {print $1}' | head -1); then run
  the loader with cwd=/mnt/runtime/opt/catplay and env
  CATPLAY_STAGE=/mnt/runtime/opt/catplay CATPLAY_PERSIST=/mnt/persist
  CATPLAY_ROOTFS=/mnt/runtime PATH=/mnt/runtime/opt/catplay/bin:$PATH
  (see phase3-flasher/out/btnand notes or HANDOFF-LIVE history in git if lost).
- NOT yet re-proven after the mtd1 reflash: REBOOT_FEL round trip on the new
  chain (structural fallback logic identical; do one when convenient).

### Why iPhone sees no Bluetooth yet (traced into Rust source, fully understood)

Daemon source tree exists locally: /data/workspace/v851se-runtime-engine
(c2a/catplay_c2a). Three stacked gates:
1. main_init.rs wires only MFi + HomeKit + CarPlayOutputManager; the BT flow
   lives exclusively in the prod-gadget path: cp_output_manager.rs returns early
   at "Gadget manager is disabled" when [gadget] is false.
2. With [gadget] true, cp_output_manager builds ProdGadgetConfig (bt_name from
   [bluetooth].name -> "CatPlay", hci, iface, ssid/channel/passphrase from
   [wifi_network]) and runs catplay_carplay_rx_gadget/src/server_wireless.rs
   (states WaitingForBluetooth -> StartingBluetoothPower -> StartingBluetooth
   -> ... -> Receiving). Enabling it REBINDS USB to the car-facing gadget
   (udc_car=musb-hdrc.2.auto): COM4/NCM DIES. A Wi-Fi shell fallback (busybox
   telnetd on the AP, added to the overlay start script so it survives boot)
   must be set up and REBOOT-TESTED BEFORE flipping [gadget].
3. catplay_iap2_bt drives the adapter purely through BlueZ D-Bus
   (BluezManager: set_alias/set_powered/get_address via org.bluez). The pinned
   diagnostic rootfs ships NO dbus-daemon and NO bluetoothd (only hostapd +
   dnsmasq). Without them the wireless engine would stall at
   StartingBluetoothPower forever (slow-poll retry, by design).

### BlueZ provisioning — current leading options (user prefers compiling our own)

A. COMPILE (preferred): full working Yocto env exists at
   /data/workspace/v851se-kernel-target-trial-20261120:
   build/conf: MACHINE=v851se-yunlian, C2A_LAYER_DIR=.../overlay (layers:
   openembedded-core incl. recipes-connectivity/bluez5 (5.86),
   meta-carplay, meta-catplay, meta-carlinkit(-mini), meta-sunxi, meta-clang,
   meta-openembedded). src/ holds pristine sources; overlay/ the active ones.
   bitbake + native host tools already built (we used its bin/ all day).
   NEXT: confirm the musl distro include in build/conf/local.conf — the layers
   have meta-carplay/conf/distro/c2a.conf (TCLIBC=glibc) AND
   meta-carplay/conf/distro/include/c2a/musl.conf (TCLIBC=musl; the target
   rootfs is musl, so the product image used the musl include). Bitbake with the
   musl config or the binaries won't run against the target's ld-musl, then
   `bitbake bluez5 dbus` and stage bluetoothd + dbus-daemon + configs/libs.
   The C2A-tuned recipes (bluetoothd-logged, atomic storage writes, no-glib,
   dbus message-bus + traditional-activation) live in
   /data/workspace/v851se-integration-20261121-reviewed/meta-carplay
   (recipes-connectivity/bluez5_%.bbappend, recipes-core/dbus_%.bbappend) —
   not present in the trial tree's overlay; optionally copy those layers in
   for vendor-matched builds.
B. EXTRACT from stock backup (fallback, scripts ALREADY WRITTEN + STAGED on
   jLap, hash-verified, NOT yet run): C:\ProgramData\CatPlay\phase2-ro\bluez\
   {extract_stock_ubifs.py, bluez-extract-wsl.sh, bluez-extract-run.ps1,
   bluez-extract-task.ps1}. Runs entirely inside jLap WSL against
   C:\ProgramData\CatPlay\private-backups\v851se-f35sqa001g-raw-20261126\
   pass1.raw.bin; extracts UBI regions (OOB strip + magic scan) then
   ubireader_extract_files; keeps everything under the private dir.
   Trigger: run bluez-extract-task.ps1 from elevated jLap PS.
"Other catplay ports" partial answer: meta-carlinkit-mini (Ingenic port)
ships the same AIC8800 HCI patch; meta-carplay's bluez5/dbus bbappends are the
C2A platform's own approach; nothing prebuilt exists anywhere in the
workspaces — every port builds bluez via its image.

### After BlueZ lands on the dongle (bench pairing sequence)

1. Stage into the persist overlay (UBI wear-leveled — NO partition writes;
   user asked to conserve NAND) + a start script; boot-test dbus + bluetoothd.
2. Verify hci0 powered + alias "CatPlay" (bluetoothctl/btmgmt from the build,
   or via BlueZ D-Bus directly).
3. Set up + reboot-test the telnetd Wi-Fi fallback (busybox telnetd -p 23
   -l /bin/sh bound on the AP interface; add to the overlay start script so
   every boot has it while bench-testing; remove before any car deployment).
4. Flip [gadget] enabled=true, restart daemon, watch the wireless engine in
   /var/log/catplay-runtime.log; iPhone should then find "CatPlay"
   (address <REDACTED-BT-MAC>). AP for the iPhone = existing script AP
   `CatPlay-RAM` (persist key) unless the engine reconfigures wlan0 itself
   (watch for conflict with script hostapd; the engine takes iface+ssid from
   [wifi_network] = "CatPlay-RAM-smoke" today).
5. Car test prep after bench pairing works.

### Operational tooling created today (phase3-flasher/out/)

- jlap-admin.py — arbitrary elevated PowerShell on jLap (base64 UTF-16LE,
  keep EncodedCommand < 7500 chars).
- push-to-jlap.py LOCAL [REMOTE_DIR] [NAME] — chunked base64 file push with
  remote SHA-256 gate.
- REBOOT_FEL snippet — SerialPort COM4 exchange (ack 'OK rebooting to fel')
  + usbipd list poll for 1f3a:efe8 at 2-4 (see btnand/btfix-chain-task.ps1).
- Runner pattern for WSL tasks: diag-*/start-clean-runner.ps1 style
  (Register-ScheduledTask under JLAP\fowlt interactive, poll, log tails).
- FIT remote-assembly recipe: parse FDT structure (data-offset is RELATIVE to
  totalsize; blobs 4-aligned; assembly verified byte-exact for both FITs).
- U-Boot build env (host tools): PATH=<boot-local>/bin:<boot-local>/extract/
  usr/bin:<kernel-target>/bin, LD_LIBRARY_PATH=<boot-local>/extract/usr/lib/
  x86_64-linux-gnu, PYTHONPATH=<boot-local>/python, SWIG_LIB=.../swig4.0,
  BISON_PKGDATADIR=.../bison, M4=<boot-local>/extract/usr/bin/m4 (bison needs
  the ABSOLUTE override), CROSS_COMPILE=arm-linux-gnueabihf-, SOURCE_DATE_EPOCH=0.
- uboot-ram-console/ — rebuilt RAM-flow U-Boot (console bootargs),
  sha fc34d08699a2d6edf20ede57aed50555c4187427ec96b714a0927386cb84dade.
- jLap stage dirs created today: diag-bt1500-368fbe11, diag-bt1152-e01dab5a,
  diag-btcon-5bd8aa52, diag-btcon2-fc34d086 (FEL diag-boot runners) and
  phase2-ro\{u-boot-f35sqa001g-btfix.bin, uboot-proper-fit-btfix.itb,
  fit-a-btfix-9m.bin, btfix-chain-*.ps1/.sh, bluez/}.
- jLap WiFi: profile `CatPlay-RAM` (manual connect mode) added; the control
  channel (Tailcat) rides the wired Ethernet (was flaky once — replug fixed).


## 2026-11-26 Bluetooth fix (flashed to NAND, live-verified)

Root cause of the broken BT ( HCI Reset -110 ): TWO stacked issues.
1. The vendor 7.2.13-c2a kernel auto-attaches its printk console to the first
   registered 8250 port when bootargs carries no `console=` argument - that
   port is UART2 (`serial@2500800`), the same port as the `aic,aic-bt` HCI
   serdev. Kernel printk bytes were transmitted into the chip's HCI RX line,
   bypassing flow control (see evidence/bt-uart-variantB-115200-live.txt).
2. Host `max-speed = <0x1c200>` (115200) vs chip default 1.5M (no
   `c2a,uart_baud` on `mmc@4021000`). The vendor's own tree comments
   "1.5M baudrate unstable - random command timeouts", so the correct fix is
   both sides at 115200, NOT raising the host to 1.5M.

Fixes flashed (single flasher session, each partition once, readback-verified;
boot0/secure_storage/fit_b/ubi untouched):
- mtd1 uboot: rebuilt f35sqa001g U-Boot, bootargs fragment
  `setenv bootargs rdinit=/init console=ttyGS0,115200`.
  New uboot-proper-fit.itb sha256 0a20eacf88bea68be0bdadb717fa90fba6c59c7f616c6561867eb02cb083112d.
- mtd3 fit_a: rebuilt stage-n1-nand-mtd.fit with `c2a,uart_baud = <0x1c200>`
  in mmc@4021000. New sha256 e1364b40116909018c6687fdf86505ba05c614eb690864cabd2fb4738067aebb
  (FF-padded to the 0x900000 read window, readback d0e7c056...).
- RAM-flow U-Boot with the same bootargs (for diag boots):
  /data/workspace/catplay-nand-bringup/uboot-ram-console/u-boot.bin
  sha256 fc34d08699a2d6edf20ede57aed50555c4187427ec96b714a0927386cb84dade.

First fixed NAND boot: clean hci0 at 115200, /proc/consoles shows ttyGS0 only,
catplay_c2a + MFi self-test + AP up, persist intact.
Evidence: phase3-flasher/out/evidence/btfix-nand-flash-and-boot.txt (plus
bt-uart-variantA/B/D live records and wifi-ap-verification-live.txt).

Remaining: end-to-end iPhone CarPlay pairing; optional REBOOT_FEL round-trip
re-proof on the new chain; U-Boot environment pin updates live in
f35sqa001g-boot (41/41 tests) and nand-image (18/18 tests).


## Verified on the physical dongle

- Phase 2B passed after taking the optional 64 KiB BootROM read out of the watchdog test and its helper. FORESEE identity matched, watchdog transitions occurred at 6.24 and 6.76 seconds, GP3 survived both, and disarm held. These trials were executed from an existing FEL session. [Verdict](phase3-flasher/out/evidence/phase2b-verdict.json)
- Phase 2C passed for the pinned RAM FIT with COM4, USB-NCM and no MTD. The two 138,412,032-byte stock raw captures and 65,536-byte ECC sidecars passed verification. The manifest is on jLap beside the private backups. Do not copy the dumps or credentials. The actual ECC sidecar digest is in the verifier output. [RAM verdict](phase3-flasher/out/evidence/phase2c-verdict.json) · [Backup verdict](phase3-flasher/out/evidence/backup-verification.json)
- Built a dedicated RAM flasher with `python3 nand-image/build_nand_stage1_fit.py --ram-flasher`. Its PID 1 does not auto-attach UBI, and its DT keeps `secure_storage` read-only. Live MTD inventory agreed with the six expected partition offsets and geometry, and found no bad blocks. Fixed malformed list JSON in the target MTD tool and rebuilt it. All 180 host checks passed.
- Wrote `fit_a` with FF padding to U-Boot's exact 0x900000-byte read length. Readback SHA-256 `ed168d1f6e256848aee17b28fa49058eb9b9ccc2ce4ea6bb617b851bafbe64b5`. UBI has a 32 MiB rootfs and 16 MiB persist volume. Loaded production U-Boot via FEL with invalid FIT magic in RAM, and it loaded `fit_a` from NAND. Linux mounted rootfs read-only, persist read-write and the overlay. [Chain proof](phase3-flasher/out/evidence/phase3-nand-chain-host.log)
- Wrote U-Boot (padded readback `be77331af42e2559e9bf8981280c43bb7cc5bd0f3ee66ae8b47a06c1a784a23b`) and then timed Boot0 in all eight slots. Observed one unattended warm boot into NAND Linux with COM4 and USB-NCM at `10.42.0.2`. The second warm reboot entered FEL and did not resume. Installed FEL responded to `xfel version`, GP3 was `0x43504635`, GP2 was the normal reboot value `1`, WDT MODE was `0` and the eGON header had boot-media 4. A manual `xfel reset` was accepted. Do not infer a reliable production window from the probe result.
- `secure_storage` checksum from the stock backup and live readbacks is `f5fb04aa5b882706b9309e885f19477261336ef76a150c3b4d3489dfac3953ec`. The production image marks Boot0, U-Boot and secure storage read-only. [Readback](phase3-flasher/out/evidence/standalone-readback.txt)
- The NAND runtime uses the pinned diagnostic CatPlay payload. The persistent overlay contains the corrected Wi-Fi hook (explicitly copies firmware into the existing RAM `/lib/firmware`, preserves six-module order), musl loader wrapper, and a persistent HomeKit state directory. AP came up on `192.168.50.1/24`, CatPlay process ran, MFi self-test passed and HomeKit state persisted. Bluetooth registered `hci0` but Reset opcode 0x0c03 timed out with -110. The [proposed DT baud fix](audit/bt-uart2-fix.patch.proposed) is an offline candidate. Full CarPlay pairing remains unverified. [Runtime proof](phase3-flasher/out/evidence/runtime-live.txt)

## Latest device state and remaining checks

- Replaced timed Boot0 with `gp2only` from the RAM flasher. All eight fixed slots passed verification. Independent Boot0 readback SHA-256 is `2042dd93ae5e0be37d05902d010cf2f0cb51b50ea5632e914cbe27bdb2381819`. The protected checksum still matches stock. The tested U-Boot, FIT and UBI stayed in place. [Fallback write and readback](phase3-flasher/out/evidence/gp2-boot0-live.txt)
- The user unplugged and replugged the dongle. jLap observed USB disappear and return as the CatPlay ACM/NCM gadget. COM4 reported Linux 7.2.13-c2a, 11.56 s uptime, `ncm=1 zero_nand=0`. No host upload occurred. [Cold boot proof](phase3-flasher/out/evidence/gp2-cold-boot.log)
- Verified explicit COM4 recovery on the cold-booted production image. `REBOOT_FEL` acknowledged, jLap exported FEL VID:PID `1f3a:efe8` at bus `2-4`, and WSL `xfel version` identified V851/V853. GP2 was already zero. FEL remained responsive after an eight-second hold. `xfel reset` returned to the installed image and COM4 answered again. The dongle was left running from NAND. [Recovery proof](phase3-flasher/out/evidence/gp2-explicit-recovery.txt)
- After the FEL round trip, the NAND runtime again mounted both UBI volumes, brought up USB-NCM and the Wi-Fi AP, passed MFi self-test, and kept the CatPlay process running. The protected checksum still matched stock. [Final runtime evidence](phase3-flasher/out/evidence/gp2-final-runtime.txt)
- Bluetooth baud alignment and end-to-end CarPlay are follow-ups. Keep the diagnostic USB gadget available during the tests. The timed window remains a separate experiment. Any later timed SPL should prove automatic expiry and a complete NAND boot from actual installed Boot0.

## Operational entry points

- `/data/workspace/git-remotes/bin/jlap admin`. Windows stage `C:\ProgramData\CatPlay\phase2-ro`.
- `phase3-flasher/out/jlap-live.py {read,send,status} VALUE` wraps the staged COM4/NCM helper. The send verb verifies the streamed RAM file SHA-256. The target's minimal BusyBox lacks `sha256sum -c` and `head -c`, so parse plain hash output and use `dd` for read windows.
- `phase3-ram-flasher.ps1` launches the RAM flasher from an existing FEL session or the CatPlay COM4 shell, and must finish before any write. The host log is `phase3-ram-flasher-host.log` in the Windows stage.
- Evidence saved under `phase3-flasher/out/evidence`. The verified coordinator is role `meta-orchestrator.queue-coordinator`, [Orch coordinator — ChatGPT handoff (25 Nov 2026)](t3-thread://v2/d1d6300a-6b4c-4426-b7bf-89eea62dd7a4/mcp:launch:eebe62b0ede968cc459eb2bab1f2fd1b9b5887c182d419ce17ae96e031e5e0f0). Milestones were queued as FYIs.
