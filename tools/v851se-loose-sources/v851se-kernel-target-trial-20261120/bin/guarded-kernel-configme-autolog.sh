#!/bin/bash
set -u
s=/data/workspace/v851se-kernel-target-trial-20261120
boot=/data/workspace/v851se-boot-local-toolchain/extract
# Durable same-logical-worker lock shared with the optional short j2 trial.
mkdir -p "$s/locks"
exec 9>"$s/locks/kernel-bitbake.lock"
if ! /usr/bin/flock -n 9; then
  printf 'SKIP: another kernel trial holds the build lock\n'
  exit 0
fi
umask 022
export LD_LIBRARY_PATH="$boot/usr/lib/x86_64-linux-gnu:$s/tools/host/usr/lib/x86_64-linux-gnu"
export PATH="$s/bin:$s/src/bitbake/bin:$s/src/openembedded-core/scripts:$PATH"
export PYTHONPATH="$s/tools/python:$s/src/bitbake/lib" PYTHONDONTWRITEBYTECODE=1
export LOCPATH="$s/tools/locale" LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8
export BB_ENV_PASSTHROUGH_ADDITIONS='LOCPATH PYTHONPATH LD_LIBRARY_PATH PYTHONDONTWRITEBYTECODE'
export BBPATH="$s/build" BUILDDIR="$s/build"
cd "$s/build" || exit 1
# Do not launch expensive BitBake metadata parsing if the shared HAOS host
# is already under swap/memory contention. Read-only offline work is safer.
initial_memKB=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
initial_swapKB=$(awk '/^SwapFree:/ {print $2}' /proc/meminfo)
initial_freeKB=$(df -Pk /data | awk 'NR==2 {print $4}')
if [[ ! $initial_memKB =~ ^[0-9]+$ || ! $initial_swapKB =~ ^[0-9]+$ || ! $initial_freeKB =~ ^[0-9]+$ ]]; then
  echo 'SKIP: cannot measure host headroom'
  exit 4
fi
if (( initial_memKB < 3670016 || initial_swapKB < 307200 || initial_freeKB < 62914560 )); then
  printf 'SKIP: low host headroom mem=%sMiB swap=%sMiB disk=%sGiB\n' "$((initial_memKB/1024))" "$((initial_swapKB/1024))" "$((initial_freeKB/1048576))"
  exit 0
fi
# The previous one-off j2 override must never leak into scheduled -j1 work.
if grep -q 'PARALLEL_MAKE:pn-llvm-native' "$s/build/conf/local.conf"; then
  echo 'SKIP: unexpected active recipe-level compiler override'
  exit 4
fi

ulimit -v 6500000
ulimit -c 0
log="$s/logs/kernel-configme-guarded-$(date +%Y%m%d-%H%M%S).log"
printf 'guard start at %s, log %s\n' "$(date -Iseconds)" "$log"
setsid nice -n 15 ionice -c 3 bitbake -c kernel_configme linux-sunxi > "$log" 2>&1 &
pid=$!
printf 'BitBake root PID and PGID %s\n' "$pid"
start=$SECONDS
reason=complete
while kill -0 "$pid" 2>/dev/null; do
  read -r memKB < <(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
  read -r swapKB < <(awk '/^SwapFree:/ {print $2}' /proc/meminfo)
  read -r freeKB < <(df -Pk /data | awk 'NR==2 {print $4}')
  # Concurrent build tools create/delete temporary files, so silence
  # harmless du traversal races; fail closed if size cannot be measured.
  scratchKB=$(du -sk "$s" 2>/dev/null | awk 'NR==1 {print $1}')
  if [[ ! $scratchKB =~ ^[0-9]+$ ]]; then
    printf 'scratch size measurement unavailable: stopping safely\n'
    reason=resources
    break
  fi
  if (( memKB < 1572864 || swapKB < 307200 || freeKB < 52428800 || scratchKB > 73400320 )); then
    printf 'resource cutoff: mem=%sKB swap=%sKB diskfree=%sKB scratch=%sKB\n' "$memKB" "$swapKB" "$freeKB" "$scratchKB"
    reason=resources
    break
  fi
  if (( SECONDS-start >= 1780 )); then
    printf 'wall time cutoff after %ss\n' "$((SECONDS-start))"
    reason=duration
    break
  fi
  last=$(grep 'NOTE: Running task' "$log" 2>/dev/null | tail -1 || :)
  printf '%s elapsed=%s mem=%sMiB swapfree=%sMiB diskfree=%sGiB scratch=%sGiB %s\n' "$(date +%T)" "$((SECONDS-start))" "$((memKB/1024))" "$((swapKB/1024))" "$((freeKB/1048576))" "$((scratchKB/1048576))" "${last:0:155}"
  sleep 12
done
if [[ $reason != complete ]]; then
  printf 'terminating dedicated BitBake process group %s\n' "$pid"
  kill -TERM -- "-$pid" 2>/dev/null || :
  sleep 4
  kill -KILL -- "-$pid" 2>/dev/null || :
fi
wait "$pid"; code=$?
printf 'BitBake exit=%s reason=%s elapsed=%ss\n' "$code" "$reason" "$((SECONDS-start))"
printf 'last tasks:\n'; grep -E 'NOTE: Running task|NOTE: recipe.*: (Succeeded|Failed)|ERROR: |Tasks Summary:' "$log" | tail -24 || :
printf 'stop owned cooker if still running...\n'
timeout 10 bitbake -m >/dev/null 2>&1 || :
printf 'guard final %s\n' "$(date -Iseconds)"
