# Exact stock V851SE command and shell audit — 2026-11-20

**Scope:** Offline rootfs inspection, private host-only ARM emulation, Windows parser tests. NO live V851SE commands, CGI, Wi-Fi switch, adbd activation, USB rebind or persistent writes were made as part of this audit. This is not an authorisation for another USB experiment.

## Provenance and the two avoidable failures

Private original Yunlian firmware `202507291728CA` rootfs SquashFS: exactly **12,976,128 bytes**, SHA-256 `fd551910bee12595ac5fd9d85f7cc38c200fdafb4b970e807af1fb592a4733bd`. Never committed or transferred into Git. The two actual trials, now recovered, both ended during read-only on-target preflight **before any gadget/UDC/daemon restart**:

1. ~00:55 AEDT: preflight `V851SE_G1_PREFLIGHT_FAIL_11`: stock has no `id`; driver returned to Kronos and 165s Windows guard confirmed.
2. ~10:12 AEDT: preflight `V851SE_G1_PREFLIGHT_FAIL_23`: `command -v setsid` failed under the live ADB-shell environment. Stock gadget remained 385/385 bytes identical after the run; Windows Wi-Fi guard confirmed restoration at ~10:15.

Both failures were avoidable with an exact-rootfs command inventory. They are NOT evidence that USB ADB failed or that a timed USB rollback actually ran.

## Verified external commands and actual paths

Enumerated directories `bin`, `sbin`, `usr/bin`, `usr/sbin` **directly from the exact SquashFS** using `unsquashfs -ll`. Each path below is a link to the compiled `/bin/busybox` image, not an assumed host utility:

| Stock location | Required applets |
| --- | --- |
| `/bin` | `sh`, `cat`, `date`, `grep`, `ln`, `mkdir`, `mount`, `pidof`, `rm`, `rmdir`, `sleep`, `umount`, `uname` |
| `/usr/bin` | `killall`, `setsid` |
| Not present anywhere under standard executable directories | `id`, `nohup` |

Stock `/bin/adbd` and `/bin/busybox` are separate regular ELF files; `bin/busybox` is **300,320 bytes**, dynamically linked ARM hard-float using `/lib/ld-musl-armhf.so.1 -> libc.so`, `libgcc_s.so.1`. Original `/etc/profile` declares `PATH="/usr/sbin:/usr/bin:/sbin:/bin"`, but the **non-login ADB shell did not resolve `setsid`**. A profile's setting is not a valid assumption about an unrelated daemon/PTY's environment. Target script now explicitly exports `PATH=/bin:/usr/bin:/sbin:/usr/sbin` and uses absolute `/usr/bin/setsid`, `/usr/bin/killall`, `/bin/pidof`, `/bin/sh` for critical service/recovery actions.

**Independent compiled-applet check:** Unpacked user-local `qemu-user` (10.2.1) on WSL, used `qemu-arm -L <private-rootfs-extract> <exact-bin-busybox> <applet> --help` with private musl/libgcc from the verified SquashFS. All **15 required external applets** returned exit 0 and **no 'applet not found'**; `id` and `nohup` returned exit 127 with 'applet not found'. The exact target `/bin/busybox sh -n` parsed `ondevice-g1-volatile-once.sh` with status 0. Harmless BusyBox shell `printf` and `trap ... EXIT` smoke tests succeeded. **This proves the compiled applets and shell syntax under host ARM emulation, not their runtime permissions or full USB rollback when running on the dongle.** No target executable was installed in WSL or published.

**Reusable automated inventory:** `tools/carlinkit-diag/stock_g1_command_inventory.py --rootfs <private-exact-rootfs.squashfs>` validates size and SHA first, then parses **only executable directory metadata**, requires every necessary BusyBox symlink and `/bin/adbd`, and fails if a required command path/target is missing. Prints no private firmware bytes or input paths. Its `compiled_applets_verified:false` field is deliberate: that tool inspects *symlinks*, while the separate QEMU run above verified actual applet dispatch. Synthetic failure tests cover missing `setsid`, wrong symlink target, mismatched image, duplicate directory record and sensitive output filtering.

## Exact stock CGI version response is not JSON

Recovered private, read-only `getversion.cgi` response captured 2026-11-17. It is a **496-character, multi-line plain text `key:value`** response, not JSON. The prior future-only Windows `ConvertFrom-Json` check would reject the real dongle. `TestExactStockVersionText` now parses precisely four **unique** `system_version`, `product_Model`, `platform`, `custom` keys with exact expected values; it rejects duplicate, missing or mismatched keys. No raw response, device UUID or private identifiers are logged. The pure function was extracted using PowerShell's native AST and tested offline on **the actual saved response** (PASS), plus duplicate and wrong-version variants (both correctly rejected), while the complete driver parsed with zero PowerShell 7 AST errors. No actual CGI request was issued in this audit.

## Safety status / next steps

The original Windows/USB descriptor baseline was confirmed in the prior forensic follow-up: `1-2 05ac:12a8 Attached`, 385-byte four-config descriptors SHA-256 `fa93fc7eae44a864341b60927565204844a9489fab1d59e205cf29b1ed1319db`, Kronos restored. No new live USB test was attempted in this audit. The full host Python regression suite **108/108 PASS** after adding image-inventory/command-path tests. One no-change dry-run invoked using an invalid WSL `/mnt/c` path for native Windows `pwsh.exe -File` was inconclusive and its tmux pane disappeared. In a **new isolated laptop tmux session**, reran the **correct Windows `%TEMP%` path via `pwsh.exe -Command`**, receiving `mode=dry-run`, `Dry-run completed: no Wi-Fi, target or USB writes`, exit **0** at 12:54 AEDT. A subsequent passive check again confirmed Kronos Wi-Fi, physical USBIPD bus 1-2 `05ac:12a8 Attached`, and all **385 descriptor bytes byte-identical** to the original stock baseline. The Windows dry-run is now verified; this is not a live target preflight or a gadget restore test.

**Not yet proven:** detached target watchdog actually survives stock adbd teardown and can restore the sole UDC; startup/race behavior of the verified compiled `setsid`; configfs/FFS writes succeeding on the live kernel; actual USB ADB enumeration; functional post-rebind CarPlay. No UDC manipulation is warranted until these risks are reviewed. Physical power removal remains a manual recovery fallback, not a guarantee.
