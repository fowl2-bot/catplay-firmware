# V851SE Yunlian Bluetooth UART baud and console parity with NAND evidence

Offline verification notes for issue **#999** (part of #991). This document and
`.ci/check-v851se-bt-nand-parity.py` compare the **packaged** Yunlian source
configuration against the **recorded successful NAND image** evidence. They do
not change DT, radio, #435, or held PRs, and they never flash, boot, or claim
runtime behavior.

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
| Controller UART programming (separate knob) | `meta-carplay/recipes-radio/drivers/aic8800/ax1800.patch:145-149` reads `c2a,uart_baud` / `c2a,uart_flowctrl` from the SDIO host parent | **reader present**, but packaged `&mmc1` (`v851se-yunlian.dts:190-204`) **omits both properties**; absent baud falls back to the pinned vendor default (1,500,000 per #802/#999 cmt 4750) |
| Console / bootargs | `meta-sunxi/conf/machine/v851se-yunlian.conf`; DTS chosen node | `C2A_APPEND = "console=ttyS0,115200 root=/dev/mtdblock_bbt_ro2 rootfstype=erofs ro"`, `C2A_BOOTARGS = "${C2A_APPEND}"`; `&uart0` (serial0, PH9/PH10) is enabled, so the 8250 console is UART0 `ttyS0` and BT `&uart2` is the next 8250 index (`ttyS1` in the source model; serdev binds it, so no tty is registered) - no console collision |

## Offline check

```sh
PYTHONDONTWRITEBYTECODE=1 python3 .ci/check-v851se-bt-nand-parity.py
PYTHONDONTWRITEBYTECODE=1 python3 .ci/check-v851se-bt-nand-parity.py --json
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s .ci/tests \
  -p 'test_v851se_bt_nand_parity.py' -v
```

The script wraps `.ci/check-v851se-bt-uart.py` (the packaged source checker) and
compares the exported values against the NAND evidence above. At current
`port/v851se-i2c` HEAD it exits `1` with
`FAIL_SOURCE_NAND_PARITY_MISMATCH`:

- **Host**: MATCH (115200 vs 115200; RTS/CTS true vs true).
- **Controller explicit baud**: MISMATCH (packaged missing/null vs NAND 115200).
  Host `max-speed` is not controller programming.
- **Console arguments**: MISMATCH (packaged none vs NAND `ttyGS0,115200`).
- **Controller flow control**: note only — NAND DTS also omits
  `c2a,uart_flowctrl`, so NAND evidence cannot prove controller flow-control
  parity; the packaged source checker still fails closed on its absence.
- **Console gadget target**: note only — `ttyGS0` requires a userspace
  ACM/gserial function bound to a UDC; the NAND image's diagnostic init created
  `acm.usb0`, but no packaged normal-boot creator is proved here.

A matched synthetic fixture verifies the pass path (`ok: true`,
`MATCH_SOURCE_PARITY_NOT_RUNTIME_PROVED`) while retaining the two notes and
`runtime_proved: false`. Missing or malformed evidence fails closed with exit
`2` (`ERROR_NAND_EVIDENCE_UNAVAILABLE` / `NAND_EVIDENCE_INCOMPLETE`).

## Existing coverage (do not duplicate)

- Draft PR **#692** proposes the smallest DT/bootargs delta:
  `c2a,uart_baud = <115200>` on `&mmc1` and `console=ttyGS0,115200` in
  `C2A_APPEND`. It does not add `c2a,uart_flowctrl` or a normal-boot ttyGS0
  creator.
- Merged PR **#802** fixed checker resolution of enum-indirected vendor default
  baud (`1500000` at pinned SRCREV `6e076049...`).
- Draft PR **#826** adds a non-blocking checker note for `console=ttyGS*`
  (`CONSOLE_USB_GADGET_SERIAL_UNPROVED`).

This parity script/doc is verification-only and intentionally does not edit
those PRs or the DT/machine config.

## Checklist and remaining proof

- [x] Host `max-speed` vs NAND DT `max-speed` and live `AIC UART speed` (offline: 115200 match).
- [x] Controller `c2a,uart_baud` vs NAND DT and live `bt uart_baud` (offline: missing on packaged `&mmc1`; fix held in #692).
- [x] Console bootargs vs NAND `/proc/cmdline` (offline: missing on packaged; fix held in #692).
- [x] NAND evidence internal consistency (DT 115200 == live 115200; `ttyGS0` in cmdline and `/proc/consoles`; clean HCI evidence; diagnostic `acm.usb0` creator).
- [ ] Controller `c2a,uart_flowctrl`: NAND board DTS omits it, so parity is **unproved**; source checker policy still fails closed.
- [ ] Packaged normal-boot ttyGS0/ACM creator: not proved; NAND used diagnostic init (`nand_init.c:716,727-728`).
- [ ] **First missing proof (operator/hardware gate):** boot a packaged Yunlian image containing the reviewed delta and capture `/proc/cmdline`, `/proc/consoles`, `/dev/ttyGS*`, configfs USB gadget state, the AIC BT patch-table `bt uart_baud` line, `AIC UART speed`, and `hci0` attach/reset with no Frame reassembly / `0x0c03` timeout. Source/fixture checks cannot substitute for this on-target evidence.
