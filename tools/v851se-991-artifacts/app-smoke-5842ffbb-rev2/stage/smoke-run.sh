#!/bin/sh
# App-only tmpfs smoke for packaged catplay_c2a 5842ffbb on the USB-observable
# zero-NAND diag kernel (candidate #7). Runs under the diag busybox (no awk,
# od, date, pidof, killall, cmp, mkfifo, rtcwake). No NAND, no module loads,
# no gadget/UDC/radio changes. Subcommands: gate | run A|B | clean
# Everything lives in tmpfs mounted at /mnt/c2a (cap set by the caller).
R=${C2A_ROOT:-/mnt/c2a}
MINSTART_KB=32768   # MemAvailable required to start the app
KILL_KB=12288       # watchdog kills the app below this
LOGCAP=3145728      # watchdog kills the app if app.log exceeds this (bytes)
WINDOW=${WINDOW:-15}      # the diag SH command is killed after 30 s
NFILES=8            # entries expected in SHA256SUMS
MAXSAMPLES=25       # hard bound on the watchdog loop

mem_kb() { set -- $(grep '^MemAvailable:' /proc/meminfo); echo "$2"; }
gadgets() { ls /sys/kernel/config/usb_gadget 2>/dev/null | tr '\n' ' '; }
nets() { ls /sys/class/net 2>/dev/null | tr '\n' ' '; }
fail() { echo "SMOKE_FAIL $*"; exit 1; }
# PID of the app (argv0 is the musl loader path), found without ps/pidof; prints one match
find_app() {
  for d in /proc/[0-9]*; do
    [ -r $d/cmdline ] || continue
    c=$(tr '\0' ' ' < $d/cmdline 2>/dev/null)
    case "$c" in *timeout*) continue;; esac
    case "$c" in *"$R/lib/libc.so $R/bin/catplay_c2a"*) echo "${d#/proc/}"; return;; esac
  done
}

up_s() { cut -d. -f1 /proc/uptime; }

# diag busybox has neither `sha256sum -c` nor `find -type`
verify_stage() {
  n=; listed=" SHA256SUMS "   # diag ash has no arithmetic: count with dots
  while read -r exp rel; do
    [ -f "$R/$rel" ] && [ ! -L "$R/$rel" ] || return 1
    set -- $(sha256sum "$R/$rel")
    [ "$1" = "$exp" ] || return 1
    listed="$listed$rel "; n="$n."
  done < "$R/SHA256SUMS"
  [ ${#n} -eq $NFILES ] || return 1
  for p in $(cd "$R" && find .); do
    rel=${p#./}
    [ -L "$R/$rel" ] && return 1
    [ -d "$R/$rel" ] && continue
    case "$rel" in obs/*|state/*) continue;; esac
    case "$listed" in *" $rel "*) ;; *) return 1;; esac
  done
}

cmd_gate() {
  echo "GATE uname=$(uname -r) $(uname -v)"
  echo "GATE mem_available_kb=$(mem_kb)"
  grep -q 'catplay,v851se-yunlian' /proc/device-tree/compatible 2>/dev/null \
    && echo "GATE dt_compat=ok" || fail dt_compat
  [ ! -e /dev/mtd0 ] && [ ! -e /dev/mtd0ro ] && echo "GATE mtd=absent" || fail mtd_present
  [ -c /dev/urandom ] && echo "GATE urandom=ok" || fail urandom
  [ -c /dev/i2c-0 ] && echo "GATE i2c0=ok" || echo "GATE i2c0=ABSENT (phase B cannot run)"
  echo "GATE gadgets=$(gadgets)"
  echo "GATE udc_state=$(cat /sys/class/udc/*/state 2>/dev/null)"
  echo "GATE nets=$(nets)"
  echo "GATE bt=$(ls /sys/class/bluetooth 2>/dev/null | tr '\n' ' ')"
  gunzip -c /proc/config.gz 2>/dev/null | grep -E '^CONFIG_(EROFS_FS|TMPFS|MODULES|MODVERSIONS|AEABI|VFPv3|NEON|ARM_THUMB|I2C_CHARDEV|I2C_GPIO|IPV6|UNIX)=' | tr '\n' ' '
  echo
  grep -E 'tmpfs|/mnt' /proc/mounts | grep -v devtmpfs | sed 's/^/GATE mount: /'
  echo "GATE_DONE"
}

cmd_run() {
  PH=$1
  case "$PH" in A|B) ;; *) fail bad_phase ;; esac
  [ -d $R/bin ] || fail not_staged
  verify_stage || fail stage_hash
  echo "RUN stage_hash=ok phase=$PH"
  M0=$(mem_kb); echo "RUN mem_start_kb=$M0"
  [ "$M0" -ge "$MINSTART_KB" ] || fail mem_gate_start
  G0=$(gadgets); N0=$(nets)
  mkdir -p $R/obs $R/state; : > $R/obs/app.log; : > $R/obs/samples.txt
  cp $R/run/c2a-$PH.toml $R/obs/c2a.toml
  cd $R/obs || fail cd_obs
  # loader invocation avoids needing /lib/ld-musl-armhf.so.1 in the diag rootfs
  LD_LIBRARY_PATH=$R/lib RUST_LOG=info \
    busybox timeout -s TERM -k 5 $WINDOW $R/lib/libc.so $R/bin/catplay_c2a \
    </dev/null >$R/obs/app.log 2>&1 &
  T=$!
  # busybox timeout execs the app in place (a detached watcher signals it): $T is the app
  trap 'kill -KILL $T 2>/dev/null' EXIT
  trap 'exit 1' HUP INT TERM
  echo "RUN uptime_start_s=$(up_s)"
  sleep 1
  APP=$T
  echo "RUN app_pid=$APP"
  I=; KILLED=none
  while kill -0 $T 2>/dev/null; do
    MA=$(mem_kb); SZ=$(wc -c < $R/obs/app.log)
    [ -n "$MA" ] || MA=0   # unreadable memory state kills the app
    [ -n "$SZ" ] || SZ=0
    ST=$(grep -E '^(State|VmRSS|VmHWM|Threads):' /proc/$APP/status 2>/dev/null | tr '\n\t' '  ')
    echo "t=${#I} mem_kb=$MA log_bytes=$SZ $ST" >> $R/obs/samples.txt
    if [ "$MA" -lt "$KILL_KB" ]; then KILLED=mem; kill -KILL $T 2>/dev/null; fi
    if [ "$SZ" -gt "$LOGCAP" ]; then KILLED=log; kill -KILL $T 2>/dev/null; fi
    if [ ${#I} -eq 5 ] && [ -r /proc/$APP/maps ]; then
      { echo "--- maps(5s)"; grep -E 'catplay_c2a|libc.so|libdbus|libopus|libunwind' /proc/$APP/maps | cut -c1-140 | head -n 40
        echo "--- fds"; ls /proc/$APP/fd | wc -l; ls -l /proc/$APP/fd 2>/dev/null | grep -E 'socket|/dev/' | head -n 20
        echo "i2c_fds=$(ls -l /proc/$APP/fd 2>/dev/null | grep -c /dev/i2c)"; } > $R/obs/proof-5s.txt 2>&1
    fi
    I="$I."
    [ ${#I} -gt $MAXSAMPLES ] && { KILLED=overrun; kill -KILL $T 2>/dev/null; break; }
    sleep 1
  done
  wait $T; RC=$?
  echo "RUN uptime_end_s=$(up_s)"
  trap - EXIT HUP INT TERM
  ALIVE=no
  # only the timeout watcher sends TERM, so 143/124 without a watchdog kill means a full window
  if [ $KILLED = none ]; then
    case $RC in 124|143) ALIVE=yes;; esac
  fi
  echo "SMOKE_RC=$RC killed=$KILLED samples=${#I} alive_full_window=$ALIVE"
  sleep 1
  [ -z "$(find_app)" ] && echo "RUN app_gone=ok" || echo "RUN app_STILL_RUNNING pid=$(find_app)"
  echo "RUN mem_end_kb=$(mem_kb) mem_start_kb=$M0"
  [ "$(gadgets)" = "$G0" ] && echo "RUN gadgets_unchanged=ok [$G0]" || echo "RUN gadgets_CHANGED [$G0] -> [$(gadgets)]"
  [ "$(nets)" = "$N0" ] && echo "RUN nets_unchanged=ok" || echo "RUN nets_CHANGED [$N0] -> [$(nets)]"
  echo "RUN bt_after=$(ls /sys/class/bluetooth 2>/dev/null | tr '\n' ' ')"
  echo "--- samples"; cat $R/obs/samples.txt
  echo "--- proof-5s"; cat $R/obs/proof-5s.txt 2>/dev/null
  echo "--- app.log head"; dd if=$R/obs/app.log bs=1 count=3000 2>/dev/null
  echo "--- app.log tail"; tail -c 1500 $R/obs/app.log
  echo "--- state"; ls -l $R/state
  echo "--- dmesg tail"; dmesg | tail -n 15
  echo "RUN_DONE"
}

cmd_clean() {
  # must run from a copy outside $R: the shell holds its script file open
  case "$0" in "$R"/*) fail clean_from_stage;; esac
  I=
  while p=$(find_app); [ -n "$p" ]; do
    [ ${#I} -lt 8 ] || fail app_will_not_exit
    kill -KILL $p 2>/dev/null; I="$I."; sleep 1
  done
  cd /
  umount $R 2>/dev/null
  grep -q " $R " /proc/mounts && fail umount || echo "CLEAN mount_gone=ok"
  echo "CLEAN mem_available_kb=$(mem_kb)"
  echo "CLEAN gadgets=$(gadgets)"
  echo "CLEAN_DONE"
}

case "$1" in
  gate) cmd_gate ;;
  run) cmd_run "$2" ;;
  clean) cmd_clean ;;
  *) echo "usage: smoke-run.sh gate|run A|B|clean"; exit 2 ;;
esac
