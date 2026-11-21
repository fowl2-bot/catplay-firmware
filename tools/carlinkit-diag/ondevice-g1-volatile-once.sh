#!/bin/sh
# Single, approved V851SE stock 4.9 volatile USB ADB test. NO MTD/NAND/FEL.
# Only run on stock dongle after independent Windows host preflight.
set -u
# Stock firmware ADB shell is not a login shell and may not source /etc/profile.
# Exact paths and applets are checked against the SHA-pinned SquashFS inventory.
PATH=/bin:/usr/bin:/sbin:/usr/sbin
export PATH
U=4100000.udc-controller
S=/sys/kernel/config/usb_gadget/sunxi
G=/sys/kernel/config/usb_gadget/g1
F=/dev/usb-ffs/adb
T=/tmp/catplay-volatile-g1-once
LOG=$T/log
mode=${1:-invalid}
log() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*" >> "$LOG"; }
readattr() { cat "$1" 2>/dev/null; }
# Diagnostic-only snapshot in the same volatile private RAM log. A configfs
# -ENOMEM may be either true RAM pressure or an allocation failure/limit;
# use actual kernel counters rather than assuming the errno means low free RAM.
mem_snapshot() {
 log "MEMORY_SNAPSHOT_$1"
 grep -E '^(MemTotal|MemFree|MemAvailable|Buffers|Cached|Slab|SReclaimable|SUnreclaim|CmaTotal|CmaFree):' /proc/meminfo >> "$LOG" 2>/dev/null || :
 if [ -r /proc/buddyinfo ]; then
  cat /proc/buddyinfo >> "$LOG" 2>/dev/null || :
 fi
}
preflight() {
 # Exact stock rootfs does not provide an `id` applet. Use procfs,
 # required for Linux, without executing a nonexistent utility.
 grep -q '^Uid:[[:space:]]*0[[:space:]]' /proc/self/status || return 11
 [ "$(uname -r)" = 4.9.191 ] || return 12
 [ -d "$S" ] && [ -r "$S/UDC" ] || return 13
 [ "$(readattr "$S/UDC")" = "$U" ] || return 14
 [ ! -e "$G" ] || return 15
 [ ! -e "$F" ] || return 16
 [ -d /sys/class/udc ] || return 17
 count=0
 for dir in /sys/class/udc/*; do
  [ -e "$dir" ] || continue
  [ "${dir##*/}" = "$U" ] || return 18
  count=$((count+1))
 done
 [ "$count" -eq 1 ] || return 19
 grep -q ' /sys/kernel/config configfs ' /proc/mounts || return 20
 grep -q ' /tmp tmpfs ' /proc/mounts || return 21
 set -- $(/bin/pidof adbd 2>/dev/null)
 [ "$#" -eq 1 ] || return 22
 [ -x /usr/bin/setsid ] || return 23
 [ -x /usr/bin/killall ] || return 24
 [ -x /bin/adbd ] || return 25
 [ ! -e "$T" ] || return 26
 # Exact stock 4.9.191 gadgets_make registers a fixed android0 name for
 # every gadget and maps registration failure to ENOMEM. Do not retry a
 # second root creation when that singleton device is already registered.
 [ ! -e /sys/class/android_usb/android0 ] && [ ! -L /sys/class/android_usb/android0 ] || return 27
 [ ! -e /sys/devices/virtual/android_usb/android0 ] || return 27
 return 0
}
# Can be invoked even after main process terminates. Never unbind unknown owner.
restore() {
 log RESTORE_BEGIN
 if [ -e "$G/UDC" ]; then
  owner=$(readattr "$G/UDC")
  case "$owner" in
   "$U") printf '\n' > "$G/UDC" 2>> "$LOG" || log G1_UNBIND_FAILED ;;
   '') : ;;
   *) log UNKNOWN_G1_OWNER; return 41 ;;
  esac
 fi
 stock=$(readattr "$S/UDC")
 case "$stock" in
  "$U") log STOCK_ALREADY_BOUND ;;
  '') printf '%s\n' "$U" > "$S/UDC" 2>> "$LOG" || { log STOCK_REBIND_FAILED; return 42; } ;;
  *) log UNKNOWN_STOCK_OWNER; return 43 ;;
 esac
 [ "$(readattr "$S/UDC")" = "$U" ] || { log STOCK_NOT_RESTORED; return 44; }
 log STOCK_BOUND_OK
 : > "$T/restored"
 return 0
}
cleanup() {
 [ -e "$T/restored" ] || return 1
 # Only the resources from this one run; do not run vendor destroy script.
 if grep -q " $F functionfs " /proc/mounts; then umount "$F" 2>> "$LOG" || { log FFS_UMOUNT_FAILED; return 2; }; fi
 [ -L "$G/configs/c.1/ffs.adb" ] && rm "$G/configs/c.1/ffs.adb"
 [ -d "$G/functions/ffs.adb" ] && rmdir "$G/functions/ffs.adb" 2>> "$LOG"
 [ -d "$G/configs/c.1/strings/0x409" ] && rmdir "$G/configs/c.1/strings/0x409" 2>> "$LOG"
 [ -d "$G/configs/c.1" ] && rmdir "$G/configs/c.1" 2>> "$LOG"
 [ -d "$G/strings/0x409" ] && rmdir "$G/strings/0x409" 2>> "$LOG"
 [ -d "$G" ] && rmdir "$G" 2>> "$LOG"
 [ -d "$F" ] && rmdir "$F" 2>> "$LOG"
 [ -d /dev/usb-ffs ] && rmdir /dev/usb-ffs 2>> "$LOG"
 log CLEANUP_ATTEMPTED
}
case "$mode" in
 preflight)
  preflight; code=$?
  [ "$code" -eq 0 ] && echo V851SE_G1_PREFLIGHT_OK || echo "V851SE_G1_PREFLIGHT_FAIL_$code"
  exit "$code" ;;
 restore)
  [ -d "$T" ] || exit 50
  sleep 38
  if [ ! -e "$T/restored" ]; then
   log INDEPENDENT_TARGET_WATCHDOG_FIRED
   /usr/bin/killall adbd 2>> "$LOG" || :
   restore || log WATCHDOG_RESTORE_FAILED
  else
   log INDEPENDENT_WATCHDOG_OBSERVED_RESTORE
  fi
  exit 0 ;;
 start)
  preflight; code=$?
  if [ "$code" -ne 0 ]; then
   printf 'V851SE_G1_START_PREFLIGHT_FAIL_%s\n' "$code"
   exit 51
  fi
  (umask 077; mkdir "$T") || { echo V851SE_G1_START_TMP_MKDIR_FAIL; exit 52; }
  log START
  # Abort or prepare failure: best effort restore and selective cleanup.
  trap 'code=$?; if [ "$code" -ne 0 ]; then log "ABORT_CODE_$code"; restore && cleanup || log MANUAL_REPLUG_MAY_BE_NEEDED; fi' EXIT
  # All changes below are in configfs, devtmpfs, or verified tmpfs /tmp.
  mem_snapshot BEFORE_G1_MKDIR
  mkdir "$G" || {
   log G1_MKDIR_FAILED
   mem_snapshot AFTER_G1_MKDIR_FAILURE
   # Exact stock SquashFS contains BusyBox dmesg, grep and tail. Keep
   # failure-relevant kernel diagnostics bounded, otherwise the 8 KiB private
   # Windows ADB stdout capture may truncate before its final status markers.
   /bin/dmesg -s 8192 2>&1 \
     | /bin/grep -Ei '(page allocation failure|out of memory|kzalloc|kmalloc|configfs|gadget|slab)' \
     | /usr/bin/tail -n 18 >> "$LOG" 2>&1 || log DMESG_FILTER_EMPTY_OR_UNAVAILABLE
   # Native Windows ADB captures stdout privately; this survives a later
   # TCP adbd disconnect even if the target RAM log becomes unreachable.
   /bin/cat "$LOG"
   exit 53
  }
  printf '%s\n' 0x18d1 > "$G/idVendor" || exit 54
  printf '%s\n' 0xD002 > "$G/idProduct" || exit 55
  mkdir "$G/strings/0x409" || exit 56
  printf '%s\n' Allwinner > "$G/strings/0x409/manufacturer"
  printf '%s\n' Tina > "$G/strings/0x409/product"
  printf '%s\n' V851SEVOLATILE > "$G/strings/0x409/serialnumber"
  mkdir "$G/configs/c.1" || exit 57
  printf '%s\n' 0xc0 > "$G/configs/c.1/bmAttributes"
  printf '%s\n' 500 > "$G/configs/c.1/MaxPower"
  mkdir "$G/configs/c.1/strings/0x409" || exit 58
  mkdir "$G/functions/ffs.adb" || exit 59
  ln -s "$G/functions/ffs.adb" "$G/configs/c.1/ffs.adb" || exit 60
  mkdir -p "$F" || exit 61
  mount -o uid=2000,gid=2000 -t functionfs adb "$F" || exit 62
  [ "$(readattr "$S/UDC")" = "$U" ] || exit 63
  [ "$(readattr "$G/UDC")" = '' ] || exit 64
  log PREPARED_UNBOUND
  # Two-phase host/target agreement: no UDC unbind or daemon restart until
  # Windows has observed the target process's armed marker and sent GO.
  printf '%s\n' ARMED > "$T/armed" || exit 68
  log TARGET_ARMED_WAIT_GO
  go=0
  n=0
  while [ "$n" -lt 75 ]; do
   if [ -r "$T/go" ] && [ "$(/bin/cat "$T/go")" = GO ]; then
    go=1
    break
   fi
   sleep 1
   n=$((n+1))
  done
  if [ "$go" -ne 1 ]; then log GO_NOT_RECEIVED; exit 69; fi
  log GO_ACCEPTED
  # Arm separate target-process recovery before changing sole UDC ownership.
  /usr/bin/setsid /bin/sh "$0" restore > "$T/watchdog.log" 2>&1 < /dev/null &
  wpid=$!
  kill -0 "$wpid" 2>/dev/null || { log WATCHDOG_NOT_RUNNING; exit 65; }
  log WATCHDOG_ARMED
  sleep 2
  kill -0 "$wpid" 2>/dev/null || { log WATCHDOG_DIED_BEFORE_HANDOFF; exit 65; }
  # If we exit after this point, best effort target-local restore still runs.
  printf '\n' > "$S/UDC" || { log SUNXI_UNBIND_FAILED; exit 66; }
  log SUNXI_UNBOUND
  /usr/bin/killall adbd >> "$LOG" 2>&1 || :
  log ADBD_STOPPED_ATTEMPTED
  ADB_TRANSPORT_PORT=5555 /usr/bin/setsid /bin/adbd -D > "$T/new-adbd.log" 2>&1 < /dev/null &
  log ADBD_STARTED_ATTEMPTED
  sleep 25
  log TRIAL_WINDOW_ENDED
  /usr/bin/killall adbd >> "$LOG" 2>&1 || :
  restore || { log MANUAL_REPLUG_NEEDED; exit 67; }
  cleanup || log OPTIONAL_CLEANUP_INCOMPLETE
  log FINISHED
  exit 0 ;;
 *) exit 99 ;;
esac
