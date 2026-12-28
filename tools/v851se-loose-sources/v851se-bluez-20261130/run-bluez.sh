#!/bin/bash
# ISSUE-408 offline musl bluez5 + dbus build wrapper.
# Modes: dry  -> bitbake -n bluez5 dbus (guard, no tasks executed)
#        build-> bounded real build (BB_NUMBER_THREADS=2 PARALLEL_MAKE=-j2)
# Host policy: nice 15 / ionice idle, 35 GiB stop / 30 GiB hard halt,
# exclusive flock on the kernel owner's bitbake lock so no kernel build can
# overlap ours and vice versa.
set -uo pipefail

umask 022
MODE="${1:-dry}"
K=/data/workspace/v851se-kernel-target-trial-20261120
B=/data/workspace/v851se-bluez-20261130
BOOT=/data/workspace/v851se-boot-local-toolchain/extract
LOG="$B/logs/${MODE}-$(date +%Y%m%d-%H%M%S).log"
FLOOR_KIB=$((35*1024*1024))
HALT_KIB=$((30*1024*1024))

free_kib() { df -Pk /data | awk 'NR==2{print $4}'; }

mkdir -p "$B/logs"
say() { echo "[guard $(date +%H:%M:%S)] $*" | tee -a "$LOG"; }

f=$(free_kib)
say "free_before_kib=$f"
if [ "$f" -lt "$FLOOR_KIB" ]; then
  say "REFUSE: /data free ${f} KiB below 35 GiB floor"
  exit 4
fi

# Serialize against any kernel-owner bitbake run (shared lock file, read-only open).
exec 9<"$K/locks/kernel-bitbake.lock"
if ! flock -n 9; then
  say "REFUSE: kernel bitbake lock busy"
  exit 3
fi
say "kernel-bitbake lock acquired"

export PATH="$K/bin:$K/src/bitbake/bin:$K/src/openembedded-core/scripts:$PATH"
export LD_LIBRARY_PATH="$BOOT/usr/lib/x86_64-linux-gnu:$K/tools/host/usr/lib/x86_64-linux-gnu"
export PYTHONPATH="$K/tools/python:$K/src/bitbake/lib"
export PYTHONDONTWRITEBYTECODE=1
export LOCPATH="$K/tools/locale"
export LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8
export BBPATH="$B/build" BUILDDIR="$B/build"
export BB_SERVER_TIMEOUT=0
export BB_ENV_PASSTHROUGH_ADDITIONS="LOCPATH PYTHONPATH LD_LIBRARY_PATH PYTHONDONTWRITEBYTECODE"
unset BBSERVER BBTOKEN 2>/dev/null || true

cd "$B/build" || exit 5

if [ "$MODE" = "dry" ]; then
  ARGS=(-n bluez5 dbus)
else
  ARGS=(bluez5 dbus)
fi

say "START bitbake ${ARGS[*]}"
setsid nice -n 15 ionice -c 3 bitbake "${ARGS[@]}" >>"$LOG" 2>&1 &
BPID=$!
say "bitbake pgid=$BPID"

rc=0
while kill -0 "$BPID" 2>/dev/null; do
  sleep 15
  f=$(free_kib)
  if [ "$f" -lt "$HALT_KIB" ]; then
    say "HARD HALT: free ${f} KiB < 30 GiB; killing build"
    kill -TERM -- "-$BPID" 2>/dev/null
    sleep 5
    kill -KILL -- "-$BPID" 2>/dev/null
    rc=42
    break
  fi
done
wait "$BPID"; brc=$?
[ "$rc" -eq 0 ] && rc=$brc

f=$(free_kib)
say "END rc=$rc free_after_kib=$f log=$LOG"
exit "$rc"
