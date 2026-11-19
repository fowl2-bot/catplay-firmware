# Stock V851SE: proposal for a bounded, volatile g1/FunctionFS test

**Status:** Coordinator review requested, **not approved for execution**.
Stock Yunlian `4.9.191` only. This is separate from CatPlay kernel `7.2`.
No writes, shell commands or dongle contact were performed to prepare this note.

## Reason to test, and what Stage 1 actually proved

The private Stage 1 report (SHA-256 `ee8f47d3b44410dbf696d5a6d0fd35690aba62ab820a92ed1e1db01de284a012`) shows:

- Sole `4100000.udc-controller` belongs to stock `sunxi`; configfs is mounted.
- No `g1` gadget, `g1/UDC`, `ffs.adb/ready`, `g1/.../ffs.adb` link, FunctionFS mount or `/dev/usb-ffs/adb` mountpoint at capture time.
- Temporary stock TCP ADB was proven by an ADB `CNXN` reply and `device` transport; one `adbd` PID observed while connected. Starting CGI timed out at HTTP level; this is *not* successful CGI status, although the ADB proof is independent.
- `adbStop` and `disconnect` returned host status 0; a subsequent 5555 timeout is consistent with shutdown but does **not** establish process termination. Empty `grep` of ADB FDs is not an exact ep0 FD census.
- After the cycle a fresh raw descriptor read matches all original 385 bytes. No real-world CarPlay functionality check was conducted.

This disproves the **ready-made `g1`** assumption, **not** USB FunctionFS kernel support. Exact saved stock scripts show `/etc/init.d/adbd` has an inconsistent configfs parent-directory guard; it may skip creating `g1` when configfs is already mounted. The `adbd` binary references `g1/UDC` and may bind a gadget itself; initiating it during preparation could contend for the sole UDC. The kernel's 4.9.191 gadget function order on failed rebind is not trusted.

## Proposed experiment: two explicitly gated operations

**Gate A — unbound preparation only, with fresh user approval before even this first write.**

1. Complete a new read-only preflight under an *already approved* live session: exact stock identity, one UDC, unchanged bound `sunxi`, no pre-existing `g1`, stable TCP ADB, original host USB descriptors saved, user can power-cycle. Use the same saved four-config binary baseline; do not mistake sysfs `st_size` for bytes read.
2. With the user's **separate explicit approval for volatile configfs/mount writes**, create only the *unbound* `g1` configuration and FunctionFS ADB instance/mountpoint as specified by the **verified exact stock** `/etc/init.d/adbd` recipe, correcting the parent/g1 existence guard. Keep `sunxi/UDC` bound, never write to its attributes, and do not start, kill or restart `adbd` yet. Refuse any unexpected `g1` owner, changed UDC or mismatch; no `adb usb`/`adb tcpip`, modules, persistent files, flash, FEL or NAND.
3. Inspect read-only whether g1/config links now exist, FFS mount is present, any FFS readiness value, stock UDC owner unchanged, and TCP ADB stays alive. These checks establish *preparation* only. Do **not** presume `ffs.adb/ready=1` without an `adbd` instance opening ep0, or that creating `g1` automatically produces USB ADB.
4. If incomplete or surprising, remove only newly created unbound g1/FFS objects in reverse order where safe; verify owner/USB baseline. If cleanup is uncertain, stop and request manual power-cycle; do not attempt generic vendor `destory_apple.sh` (targets `rockchip`). Never delete anything that pre-existed in the snapshot.

**Gate B — temporary ADB transport enablement/USB change, requires a *new, distinct* user approval after Gate A evidence.**

5. First review what stock `adbd` actually does when ep0 becomes available: it may need a controlled restart and may independently bind `g1/UDC` while `sunxi` owns the only UDC. This risk is **unresolved**. Do **not** launch another `adbd`, reload/restart it or unbind `sunxi` as an automatic continuation of Gate A. If same-daemon USB readiness cannot be established, redesign Gate B and request approval for its exact service lifecycle; no speculative second daemon.
6. Only with one existing TCP adbd demonstrably serving a ready `ffs.adb`, a verified `g1` unbound, and a separately approved short trial, release stock `sunxi/UDC`, temporarily bind `g1` for at most ~30 seconds and independently test USB-only ADB plus ongoing TCP ADB. Observe the laptop USB configuration change locally; temporary loss of the remote WSL tunnel while switching Wi-Fi must not be confused with ADB failure.
7. Restore in the tested order: unbind only verified `g1`, rebind untouched stock `sunxi`, compare freshly **read** full descriptors byte-for-byte against the private baseline, and confirm user-visible iPhone/CarPlay function after returning to normal USB mode. If unbind/rebind traps or the TCP path fail, a user power-cycle is the fallback, **not a guarantee of restoration**. Stop on unknown UDC owner or changed stock descriptor function ordering.

## Practical constraints and decision requested

- Laptop has a single active Wi-Fi route; previous self-restoring Windows cycle switched to `VehiConn_5CCD`, then back to `Kronos`. Detached local Windows execution with original-Wi-Fi restoration and private logs is needed; tunnel reconnect is not guaranteed during the switch. Avoid any unattended automatic Step B after Wi-Fi restoration.
- Hardware USB is attached through WSL usbipd. Actual USB re-enumeration during a deliberate switch may disrupt usbipd and diagnostic control; host enumeration after restoration cannot substitute for live USB ADB confirmation.
- All g1 preparation objects would reside in volatile configfs/FunctionFS. No setting or service file should survive boot; the procedure cannot rely on manual reset if power-cycle access is unavailable.
- The exact stock `adbd` service script, its potentially autonomous UDC binding and detailed configfs teardown ordering must be reviewed from the private stock image **before** implementing an executable Gate A script. Do not publish private rootfs/firmware or device identifiers.

**Recommendation to coordinator:** Accept **Gate A as the next small experiment to prepare offline and request approval for**, while keeping Gate B explicitly closed. This is worth testing to distinguish defective stock setup from a missing kernel feature, but Gate A may show FFS `ready=0` until daemon restart. No repeat of the earlier direct `sunxi` → nonexistent `g1` switch.

**Permission status:** User expressed that a new gadget configuration was *worth testing* and asked to check in with coordinator. That is not recorded as a distinct, detailed authorization to write configfs or change USB. Coordinator's latest outbox (`port/v851se-i2c@0d5e197`) explicitly requires **separate fresh user approval**. Neither gate is currently authorised.
