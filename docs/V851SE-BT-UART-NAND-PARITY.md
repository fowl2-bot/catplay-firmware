# V851SE Yunlian Bluetooth UART baud and console parity with NAND evidence

Offline verification notes for issue **#999** (part of #991). This document and
`.ci/check-v851se-bt-nand-parity.py` compare the **packaged** Yunlian source
configuration against the **recorded successful NAND image** evidence. The
offline checker does not change DT, radio, #435, or held PRs, and by itself
never flashes, boots, or claims runtime behavior. Rev/3–rev/4 on-target
evidence from the sealed-dongle PHRAM validation is recorded separately below.

## Exact evidence references

Successful NAND reference: commit
`88ef195b8f865d588e0a5801e2191610cba30f63` (`tools/v851se-nand-bringup/...`).

| Evidence | Exact path at `88ef195b` | Recorded value |
| --- | --- | --- |
| Host HCI UART speed | `nand-image/out/board-nand-mtd.dts:321-343` (`serial@2500800`; bluetooth `max-speed` at `:340`) | `max-speed = <0x1c200>` = **115200**; `uart-has-rtscts` at `:335`/`:341` |
| Controller UART programming | same DTS `:577-605` (`mmc@4021000`; `c2a,uart_baud` at `:603`) | `c2a,uart_baud = <0x1c200>` = **115200**; **no** `c2a,uart_flowctrl` on this node |
| Boot console | `phase3-flasher/out/evidence/btfix-nand-flash-and-boot.txt:29-34` | `/proc/cmdline = rdinit=/init console=ttyGS0,115200`; `/proc/consoles` = `ttyGS0` only (`ttyS0 GONE`); `bt uart_baud[3]:115200`; `AIC UART speed: 115200`; `hci0` present; no Frame reassembly / `0x0c03` timeout / hardware error lines |
| Diagnostic console creator | `nand-image/nand_init.c:716,727-728` | diagnostic init creates `functions/acm.usb0` and links it into the config; normal packaged boot has no proved equivalent (see #999 cmt 4657) |
| Root-cause prose | `HANDOFF-LIVE.md:129-157`, `WIFI-BT-FIX-EVIDENCE.md:30-37` | host `max-speed` 115200 vs chip default 1.5M, and missing `console=` causes UART2/ttyS0 printk collision |

The NAND evidence files are not on the packaged branch; the checker reads them
with `git show 88ef195b...:<path>` when the commit is present, or from explicit
`--nand-dts`, `--nand-boot-evidence`, `--nand-init` / `--nand-dir` inputs.

## Packaged source references (current tree)

| Item | Packaged source | Current value |
| --- | --- | --- |
| Host HCI UART speed | `meta-sunxi/recipes-kernel/v851s3-dtb/files/v851se-yunlian.dts:149-160` (`max-speed` `:157`, RTS/CTS `:153`/`:158`) | **115200**, RTS/CTS present → matches NAND host side |
| Driver reads host DT | `meta-sunxi/recipes-kernel/linux-sunxi/files/drivers/bluetooth/0002-bluetooth-add-basic-HCI-driver-for-AIC8800.patch:219-228` | reads `max-speed`/`speed` on the serdev child and calls `hci_uart_set_speeds`; default 1500000 if absent |
| Controller UART programming (separate knob) | `meta-carplay/recipes-radio/drivers/aic8800/ax1800.patch:145-149` reads `c2a,uart_baud` / `c2a,uart_flowctrl` from the SDIO host parent | **reader present**, and packaged `&mmc1` (`v851se-yunlian.dts`) now sets `c2a,uart_baud = <115200>` and `c2a,uart_flowctrl = <1>`, matching the host serdev 115200/RTS-CTS instead of falling back to the pinned vendor 1,500,000 default |
| Console / bootargs | `meta-sunxi/conf/machine/v851se-yunlian.conf`; DTS chosen node | `C2A_APPEND = "console=ttyS0,115200 root=/dev/mtdblock_bbt_ro2 rootfstype=erofs ro"`, `C2A_BOOTARGS = "${C2A_APPEND}"`; `&uart0` (serial0, PH9/PH10) is enabled, so the 8250 console is UART0 `ttyS0` and BT `&uart2` is the next 8250 index (`ttyS1` in the source model; serdev binds it, so no tty is registered) - no console collision |

## Offline check

```sh
PYTHONDONTWRITEBYTECODE=1 python3 .ci/check-v851se-bt-nand-parity.py
PYTHONDONTWRITEBYTECODE=1 python3 .ci/check-v851se-bt-nand-parity.py --json
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s .ci/tests \
  -p 'test_v851se_bt_nand_parity.py' -v
```

The script wraps `.ci/check-v851se-bt-uart.py` (the packaged source checker)
and compares the exported values against the NAND evidence above. With the
PR #949 rev/3/rev/4 DTS fix it exits `0` with
`MATCH_SOURCE_PARITY_NOT_RUNTIME_PROVED` (`runtime_proved: false`):

- **Host**: MATCH (115200 vs 115200; RTS/CTS true vs true).
- **Controller explicit baud**: MATCH (packaged `c2a,uart_baud = <115200>` vs
  NAND 115200). The earlier missing-property mismatch (vendor 1,500,000
  fallback vs host 115200) is closed at source level.
- **Console arguments**: packaged `ttyS0,115200` differs literally from NAND
  `ttyGS0,115200`, but is source-checked as `explicit_non_bt` (UART0/serial0,
  not the BT UART2), so it is reported as a note
  `CONSOLE_NAND_PARITY_SAFE_NON_BT`, not a collision error.
- **Controller flow control**: packaged `c2a,uart_flowctrl = <1>` matches host
  RTS/CTS in the source checker; NAND DTS omits `c2a,uart_flowctrl`, so the
  NAND evidence alone still cannot prove controller-side flow-control parity
  (`CONTROLLER_FLOWCTRL_UNPROVED_BY_NAND_EVIDENCE`, note only).
- **Console gadget target**: note only — `ttyGS0` requires a userspace
  ACM/gserial function bound to a UDC; the NAND image's diagnostic init created
  `acm.usb0`, but no packaged normal-boot creator is proved here.

The standalone `.ci/check-v851se-bt-uart.py` still exits `1` only for
`DRIVER_PROVENANCE_UNRESOLVED` because the pinned vendor driver `SRCREV` is
unresolved offline; host/controller baud, flow control and non-BT console now
agree. A matched synthetic fixture verifies the parity pass path while
retaining the notes and `runtime_proved: false`. Missing or malformed evidence
fails closed with exit `2` (`ERROR_NAND_EVIDENCE_UNAVAILABLE` /
`NAND_EVIDENCE_INCOMPLETE`).

## Existing coverage (do not duplicate)

- Draft PR **#692** proposed the smallest DT/bootargs delta
  (`c2a,uart_baud = <115200>` on `&mmc1` and `console=ttyGS0,115200`). This
  PR instead fixes the packaged board DTS with `c2a,uart_baud = <115200>` and
  `c2a,uart_flowctrl = <1>` on `&mmc1` while keeping the existing non-BT
  UART0 `console=ttyS0,115200`; no normal-boot ttyGS0 creator is added.
- Merged PR **#802** fixed checker resolution of enum-indirected vendor default
  baud (`1500000` at pinned SRCREV `6e076049...`).
- Draft PR **#826** adds a non-blocking checker note for `console=ttyGS*`
  (`CONSOLE_USB_GADGET_SERIAL_UNPROVED`).

This parity script/doc is verification-only and intentionally does not edit
those PRs or the DT/machine config.

## Checklist and remaining proof

- [x] Host `max-speed` vs NAND DT `max-speed` and live `AIC UART speed` (offline: 115200 match).
- [x] Controller `c2a,uart_baud` vs NAND DT and live `bt uart_baud` (offline: packaged source fixed to 115200, matching NAND; live packaged reboot evidence is below).
- [x] Console bootargs vs NAND `/proc/cmdline` (packaged `ttyS0,115200` is source-checked as non-BT UART0, accepted as parity-safe with note; NAND `ttyGS0` is diagnostic).
- [x] NAND evidence internal consistency (DT 115200 == live 115200; `ttyGS0` in cmdline and `/proc/consoles`; clean HCI evidence; diagnostic `acm.usb0` creator).
- [x] Controller `c2a,uart_flowctrl`: packaged source sets `<1>` and rev/3/rev/4 on-target logs show `aicbt_patch_table_load bt uart_flowctrl[3]:1` plus host `AIC UART flow control: on`; the NAND board DTS omission remains only an evidence limitation for NAND parity.
- [x] Packaged normal-boot ttyGS0/ACM creator: not used by the packaged normal boot (console is non-BT UART0); NAND used diagnostic init (`nand_init.c:716,727-728`).
- [x] **On-target packaged BT proof (rev/4, test-only PHRAM kernel with production DTB/ramdisk):** `bt uart_baud=115200`, `uart_flowctrl=1`, host `AIC UART speed: 115200`, `hci0` under `serial0-0`, BlueZ management interface initialized and adapter provisioned discoverable/pairable; no Frame reassembly / `0x0c03` timeout. See below and `docs/V851SE-991-FLASH-READINESS.md` §9.

## Rev/3–rev/4 on-target BT/BlueZ evidence (2026-12-29 UTC)

Sealed-dongle PHRAM RAM-only normal-path run, final rev/4 code/tool head
`f570421ec25fd968bd78e110e10161b15d15b5d6`, artifact directory
`/home/fowl/v851se-991-build/artifacts/991-f570421ec25fd968bd78e110e10161b15d15b5d6/`,
evidence
`/home/fowl/v851se-991-bench/out-phram-test/rev4-final-run-20261229T013717Z`
(RAM-only test kernel `b10fe306…39bf`, production DTB `4cd7c247…704c`,
production ramdisk `22b24b39…b283`, test FIT `86829b6c…2ec69`, U-Boot proper
`7cde14ea…63f1`; no NAND write/erase/flash). This rerun repeated the rev/3
BT/identity/BlueZ results and also exercised the rev/4 BlueZ
`prepare_bluez_adapter` unlink-before-write fix plus folded catplay patch
`0005` in the ramdisk. The rev/3 run was code/tool head
`df2774413b977ee561dfc4f3201cb0136c478b5c`, artifact directory
`/home/fowl/v851se-991-build/artifacts/991-df2774413b977ee561dfc4f3201cb0136c478b5c/`,
evidence
`/home/fowl/v851se-991-bench/out-phram-test/rev3-final-run-20261228T231243Z`
(production ramdisk `a2d38542…280e`).

- Controller/host UART: `aicbt_patch_table_load bt uart_baud[3]:115200`,
  `uart_flowctrl[3]:1`; `hci_uart_aic serial0-0: AIC UART flow control: on`,
  `AIC UART speed: 115200`; `hci0` exists under `serial0-0`; no
  `Bluetooth: hci0: Opcode 0x0c03 failed` / Frame reassembly lines.
- Identity/D-Bus ordering on fresh factory persist: first-boot enrollment
  dmesg line 189 before first `INIT START dbus-1` line 203; `check-ssh` and
  `check-dbus` rc=0; idempotent rerun `already enrolled` rc=0.
- BlueZ: `main.conf` `Name=CatDongle`, `AlwaysPairable=true`,
  `DiscoverableTimeout=0`, `[Policy] AutoEnable=true`; adapter settings
  `Discoverable=true`, `Alias=CatDongle`; primary `bluetoothd` 5.86 on D-Bus
  (mgmt interface 1.23 initialized, adapter storage loaded). Host fresh
  scan after cache removal found `00:02:5B:44:DB:00 CatDongle`; AP+BT coexisted
  (host Wi-Fi connected C2A_AP during scan; target hostapd + bluetoothd live).
- Known benign boot race: the later rcS `bluetooth` init-script invocation
  starts a second wrapper; its `bluetoothd` fails D-Bus `Name already in use`
  while the primary daemon remains active and host discovery succeeds
  (`06-bluez-duplicate-init.txt`). Recorded, not treated as a BT failure.
