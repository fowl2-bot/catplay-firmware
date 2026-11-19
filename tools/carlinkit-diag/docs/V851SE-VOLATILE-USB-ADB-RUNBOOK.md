# Stock V851SE: bounded, volatile USB ADB experiment — proposed runbook

**Live authorisation/result update (coordinator `ded093e`, 2026-11-19):** Stage 1 read-only access approved; Stage 2 still forbidden. The Laptop-WSL tunnel initially failed but then recovered. Read-only host PnP inventory shows two healthy `05ac:12a8` nodes, but laptop WiFi is not on the dongle subnet (`192.168.50.*`) and there is no active TCP ADB connection (`192.168.50.100:5555` times out). No physical wired Internet uplink is active; Internet and dongle route choices both use WiFi. The host USB is not forwarded into WSL, and no full four-config baseline could be acquired. The on-device `adbd`/UDC/FunctionFS preflight was therefore **not run**. **Stage 2 NO-GO** until host networking, TCP ADB and complete USB descriptors can be independently verified, followed by distinct approval. No host network or target state was altered.

**Read-only host follow-up (user USBIP reattachment, 2026-11-19):** Windows `usbipd` lists `05ac:12a8` at bus `1-2` `Attached`; WSL enumerates it. The private binary sysfs descriptor baseline (385 B) and full `lsusb -v` text have been saved in Laptop WSL `~/.cache/v851se-usb/stage1-raw-20261119/` (0600, never Git). The new offline `usb_raw_descriptors.py` parses all four raw configurations, and fixed `usb_descriptor_baseline.py` parses the full numeric text structure. Wi-Fi cycling recovered the host's original WLAN and confirmed HTTP port 80 reachable, **not active TCP ADB**. Target `adbd`/UDC/FFS remain unmeasured; **Stage 2 is still NO-GO**.

**Coordinator approval basis:** `dawnha/port/v851se-i2c@48af646`, `docs/agents/v851se/USB-VOLATILE-DEBUG-DECISION.md` (2026-11-19 AEDT). **Status:** Stage 1 approved and partly observed at Windows-host level; target ADB/UDC/FFS still inaccessible. Stage 2 prohibited and NO-GO. Target stock Yunlian Linux **4.9.191 only**, not new CatPlay Linux 7.2. No firmware/flash/NAND/bootloader/FEL work. The goal is **USB ADB with Wi-Fi ADB preserved**. A manual power cycle is an acceptable *operational* fallback; it is not guaranteed to restore USB, and is not bootloader recovery. **Do not introduce a recovery-grade watchdog as a mandatory prerequisite.**

## 2026-11-19 Stage 1 interpretation, independently audited

Temporary TCP ADB was **successfully started and connected** (the target answered
`CNXN` and the host reported `device`) during the 22:35–22:36 AEDT cycle. The
HTTP CGI start request itself timed out; that is **not** an HTTP success, but
the subsequent ADB handshake is separate evidence that a daemon was serving
TCP/5555. An `adbd` PID was reported at that time. ADB stop and disconnect
commands later returned status zero; TCP/5555 subsequently timed out, which is
consistent with shutdown but **does not prove** the process terminated. No USB
ADB enumeration or handshake occurred.

The exact saved private Windows report
`v851se-adb-20261119T113600Z.json` (SHA-256
`ee8f47d3b44410dbf696d5a6d0fd35690aba62ab820a92ed1e1db01de284a012`)
was processed **offline** using
`python3 tools/carlinkit-diag/usb_stage1_report.py <private-report.json>`.
The parser reports only allowlisted facts, never private raw data. **Vendor
`adb shell` can give an exit code of zero despite a failed `cat` or `ls`:**
those missing-path messages appear in its `stdout`, not `stderr`.
Interpret **the actual text**, not the exit code or the wrapper's "0" log.
ANSI colouring on `ls /sys/class/udc` and double blank lines in
`/proc/mounts` require normalisation; preserve malformed nonblank records as
unknown rather than inferring absence.

Verified **at that point in time**: Linux `4.9.191`; `4100000.udc-controller`
as the only listed UDC; `sunxi/UDC` bound to it; configfs mounted; only
`sunxi` listed under `/sys/kernel/config/usb_gadget`; `g1/UDC`,
`g1/functions/ffs.adb/ready`, `g1/configs/c.1/ffs.adb` and
`/dev/usb-ffs/adb` all responded "No such file or directory"; no FunctionFS
mount appeared in the complete `/proc/mounts` snapshot. The empty output
from `ls /proc/$(pidof adbd)/fd | grep usb-ffs` is **not** a definitive
FD-count measurement, particularly with this vendor's shell status behaviour.
Therefore the *simple* pre-created-`g1` switch cannot proceed. These
observations **do not disprove FunctionFS support compiled into the kernel**:
our separate offline stock image analysis suggests it exists, and the stock
`/etc/init.d/adbd` has a defective `g1` creation guard when the parent
configfs mount already exists. Verify the exact running daemon's UDC-binding
behaviour before considering an alternative.

After the cycle, the device remained attached to WSL and a fresh read of
`/sys/bus/usb/devices/1-1/descriptors` compared **byte-for-byte equal** to
the private 385-byte stock baseline (SHA-256
`fa93fc7eae44a864341b60927565204844a9489fab1d59e205cf29b1ed1319db`).
For sysfs pseudo-files, compare **actual read bytes**, not `cmp -s` when its
stat-based size shortcut disagrees: the descriptor file reports `st_size=65553`
while only 385 bytes are returned. Descriptor equality is not a functional
CarPlay test or a guarantee that all USB state is restored.

**Next permission gate:** Keep Stage 2 as **NO-GO**. A separate explicit
approval and revised proposal would be required to *create/configure* a
volatile `g1` gadget and FunctionFS mount; those are live writes even if
`sunxi/UDC` remains bound, and starting the stock USB-capable `adbd` may
itself attempt to seize the sole UDC. Do not reuse the simple `UDC` swap
review template or run `S80adbd` verbatim. First review exact stock setup,
which gadget functions are built in, same-daemon TCP+USB feasibility and
rollback to the four-configuration baseline. Never assume the existing
temporary Wi-Fi ADB start also prepared USB ADB.

## 1. Live, read-only stage — approved at `ded093e` only

The dongle is **user-reported attached**, not independently observed. After the laptop has an independent Internet uplink and a separately approved connection to the dongle Wi-Fi AP, under the existing Stage 1 authorisation:

1. Keep laptop **Ethernet** as the Internet route; connect laptop Wi-Fi to dongle AP (previously `192.168.50.100` for device). Check routes to the AP do not displace Ethernet/WSL tunnel. Record which ADB transport is TCP and preserve a working TCP shell and the existing `adbd` PID. Do **not** use `adb usb`, `adb tcpip`, service restarts, `setprop`, `killall`, init scripts, CGI activation or module loads as part of an *unconditionally read-only* step. If temporary ADB is not already active, seek approval for **starting** it via the previously proven one-shot CGI separately; that is a live service change, even if volatile.
2. When an authorised TCP ADB session exists, capture `ondevice-usb-readonly.sh` output privately. It reads the 4.9.191 kernel version, optional `/proc/config.gz` existence, all UDC names, the **current** `sunxi/UDC`, `g1/UDC`, `ffs.adb/ready`, FunctionFS `ep0` entry, running `adbd` process count and whether that **same process** holds an `ep0` FD. It neither opens USB endpoints nor reveals serial strings/process arguments. Parse privately with `usb_readonly_snapshot.py` to avoid copy/pasting secrets into Git.
3. On the host, save the current four-configuration iPhone `05ac:12a8` **full** `lsusb -v` descriptor text privately (WSL USB passthrough or another permitted read-only host method); ensure all four configuration/interface/endpoint descriptors are readable. `usb_descriptor_baseline.py` will reject an incomplete/non-stock capture. Record baseline iPhone function/CarPlay behaviour, not just VID:PID. Use `windows-wifi-usb-watch.ps1` as a host observer within the Stage 1 authorisation, without `adb connect` or changing host routes. Its optional `-CheckExistingAdb` now refuses to invoke the ADB CLI if no default local ADB server is already listening on 127.0.0.1:5037, or a custom server is configured; otherwise `adb get-state` can silently start a host daemon. A Windows PnP VID:PID snapshot is **not** a full descriptor capture. Do not bind/attach/forward USB into WSL merely to obtain `lsusb -v`: that would change the host USB configuration and needs a separate decision.
4. Read-only answers determine whether the **same existing `adbd`** has USB FunctionFS initialised *while serving TCP*: check **one `adbd`**, its `/dev/usb-ffs/adb/ep0` FD, `g1/functions/ffs.adb/ready=1`, unbound `g1`, and a working TCP ADB session. None alone proves USB will enumerate. Do not start a second daemon. AOSP 7.1 `adbd_main` initialises USB only if its endpoint exists when the daemon starts, and then can also listen on TCP; see [AOSP 7.1 source, lines 195–219](https://android.googlesource.com/platform/system/core/+/android-7.1.1_r57/adb/daemon/main.cpp). This is **prior art, not proven control flow for the custom Yunlian binary**. Historical private captures showed FunctionFS **not mounted in 38/38** `mounts` samples, so readiness is a real unknown, not an assumption.

**Go/no-go for the *simple* switch:** Go to the second approval stage only if the actual, current observations show the correct **sole UDC**, stock `sunxi` owning it, valid complete and unbound `g1/ffs.adb`, **ready=1 in the current process**, working TCP ADB independently of USB, a complete host baseline, user physically able to power-cycle, and the user has explicitly approved a short volatile switch. A mere `g1` directory or `adbd` binary strings do not suffice. Any unexpected owner/UDC, absent FunctionFS or multiple conflicting adbd processes => **STOP**; assess a *separate*, still-volatile gadget preparation proposal (which might require daemon startup changes) before another decision. No unapproved restart or USB bind.

## 2. *Proposed*, separately approved state-change stage — NOT RUN

**Only after** stage 1 and **distinct fresh user approval** for a 30-second USB reconfiguration. Keep actual power access available: detach/reconnect its USB power to restart stock software if runtime USB wedges (no bootloader or flash commands). This will disrupt iPhone/CarPlay enumeration. Stop if the host cannot distinguish USB and TCP ADB transports. Do **not** run stock `destory_apple.sh` (it targets `rockchip`, not `sunxi`).

**Proposed BusyBox/POSIX-shell shape** below; it is a *review template*, **not** a tested executable or an authorisation to run it. Use an existing TCP ADB shell, not USB ADB, so the control path remains independently observable. Do **not** create `g1`, remount FunctionFS, alter descriptor strings, or relaunch `adbd` in this minimal scenario. Validate live preflight again immediately before switching.

```sh
# DONGLE ONLY: REVIEW TEMPLATE. NEVER RUN WITHOUT THE TWO APPROVALS.
G=/sys/kernel/config/usb_gadget
D=4100000.udc-controller
[ "$(uname -r)" = 4.9.191 ] || exit 10
[ "$(ls /sys/class/udc)" = "$D" ] || exit 11
[ "$(cat "$G/sunxi/UDC")" = "$D" ] || exit 12
[ -r "$G/g1/UDC" ] && [ -L "$G/g1/configs/c.1/ffs.adb" ] || exit 13
[ -z "$(cat "$G/g1/UDC")" ] || exit 14
[ "$(cat "$G/g1/functions/ffs.adb/ready")" = 1 ] || exit 15
# Before this script: externally verify ONE live TCP adbd with FFS ep0 open.
restore_stock() {
  actual_g1=$(cat "$G/g1/UDC" 2>/dev/null) || return 1
  case "$actual_g1" in
    "$D") printf '\n' > "$G/g1/UDC" || return 1 ;;
    '') : ;;
    *) return 1 ;;  # unknown owner: do not alter blindly
  esac
  [ -z "$(cat "$G/g1/UDC" 2>/dev/null)" ] || return 1
  actual_sunxi=$(cat "$G/sunxi/UDC" 2>/dev/null) || return 1
  case "$actual_sunxi" in
    '') printf '%s\n' "$D" > "$G/sunxi/UDC" || return 1 ;;
    "$D") : ;;
    *) return 1 ;;
  esac
  [ "$(cat "$G/sunxi/UDC" 2>/dev/null)" = "$D" ]
}
trap 'restore_stock || echo "MANUAL POWER CYCLE MAY BE NEEDED" >&2' 0 1 2 15
printf '\n' > "$G/sunxi/UDC" || exit 20  # disconnect iPhone gadget
new_owner=$(cat "$G/g1/UDC" 2>/dev/null) || exit 21
case "$new_owner" in
  '') printf '%s\n' "$D" > "$G/g1/UDC" || exit 22 ;;
  "$D") : ;;  # stock daemon may have raced in and claimed it
  *) exit 23 ;;
esac
sleep 30  # host checks USB ADB AND ongoing TCP ADB during this interval
# EXIT trap unbinds g1, rebinds untouched sunxi; host must verify descriptors.
```

**Bounded trial** is the foreground `sleep 30` plus an EXIT/signal trap, **not a guaranteed detached watchdog**. A killed shell, crashed `adbd`, kernel USB crash or blocked configfs write can prevent the trap. If TCP ADB dies, use manual power-cycle as the coordinator permits; do not escalate to FEL/NAND/Boot0 or attempt speculative configfs cleanups. The `printf '\n'` unbind writes a **newline** to the configfs `UDC` attribute, matching Linux's documented `echo "" > UDC` semantics; `printf '' > UDC` would write *zero bytes* and is **not** an equivalent unbind. The code is intentionally not auto-executable from the repository. Confirm it with a private target-specific review after real stage-1 observations.

During the 30-second window, check USB device enumeration and `adb -d get-state` or an equivalent **unambiguously USB-only** ADB selection; independently poll the **existing TCP** `adb -s 192.168.50.100:5555 get-state` and shell. Do not issue `adb usb` (restarts transport). No USB ADB or TCP access is worth keeping if it requires losing Wi-Fi ADB permanently.

## 3. Verify restoration, then decide

Check `sunxi/UDC` returned to the original UDC, `g1/UDC` is unbound, and TCP ADB stayed/recovered. On the host, save a **second full descriptor capture** and run `usb_descriptor_baseline.py before.txt after.txt`. Re-enumeration as `05ac:12a8` alone is insufficient: the Linux 4.9 configfs binding failure/function-order bug may leave changed interface order. Check normal iPhone/CarPlay behavior as well. If restoration or USB enumeration fails, physically remove/reapply power under the user's already approved fallback and **re-check** descriptors and Wi-Fi. If the stock boot does not reconstruct it, stop; do not claim the device is recovered and do not flash anything.

**Success:** working USB ADB **and** preserved Wi-Fi ADB during trial, then exact stock iPhone descriptors and behavior restored. **Partial/failed:** record observations privately and stop. No persistent configfs setup, `setprop`, writes to `/etc`/rootfs/NAND, no changes to the production port or staging. A real USB handshake is the remaining hardware-dependent question, not another dozen hypothetical watchdog variants.

## Evidence and provenance

- Coordinator directive: `48af646` and same-branch `USB-VOLATILE-DEBUG-DECISION.md`.
- Linux configfs gadget bind/unbind: [kernel documentation](https://www.kernel.org/doc/html/latest/usb/gadget_configfs.html).
- AOSP 7.1 ADB startup: [adbd `main.cpp`](https://android.googlesource.com/platform/system/core/+/android-7.1.1_r57/adb/daemon/main.cpp); illustrates possible concurrent USB+TCP, and why late-mounted `ep0` may be insufficient.
- Exact stock source scripts and kernel/rootfs: `V851SE-STOCK-USB-OFFLINE.md` (SHA-256 verified); private binaries stay outside Git.
