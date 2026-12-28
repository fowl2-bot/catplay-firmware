#!/bin/bash
set -u
s=/data/workspace/v851se-kernel-target-trial-20261120
boot=/data/workspace/v851se-boot-local-toolchain/extract
conf="$s/build/conf/local.conf"
mkdir -p "$s/locks" "$s/logs"
exec 9>"$s/locks/kernel-bitbake.lock"
if ! /usr/bin/flock -n 9; then echo 'SKIP: another kernel BitBake build holds the lock'; exit 0; fi
backup="$s/locks/j2-trial-local.conf-backup.$$"
if grep -q 'PARALLEL_MAKE:pn-llvm-native' "$conf"; then echo 'FAIL: existing llvm-specific override, not safe to modify'; exit 2; fi
cp -p "$conf" "$backup" || exit 2
restore() { cp -p "$backup" "$conf"; rm -f "$backup"; }
trap restore EXIT
printf '\n# TEMPORARY user-authorised guarded llvm-native -j2 evaluation\nPARALLEL_MAKE:pn-llvm-native = "-j2"\n' >> "$conf"
umask 022
export LD_LIBRARY_PATH="$boot/usr/lib/x86_64-linux-gnu:$s/tools/host/usr/lib/x86_64-linux-gnu"
export PATH="$s/bin:$s/src/bitbake/bin:$s/src/openembedded-core/scripts:$PATH"
export PYTHONPATH="$s/tools/python:$s/src/bitbake/lib" PYTHONDONTWRITEBYTECODE=1
export LOCPATH="$s/tools/locale" LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8
export BB_ENV_PASSTHROUGH_ADDITIONS='LOCPATH PYTHONPATH LD_LIBRARY_PATH PYTHONDONTWRITEBYTECODE'
export BBPATH="$s/build" BUILDDIR="$s/build"
cd "$s/build" || exit 2
ulimit -v 6500000
ulimit -c 0
log="$s/logs/kernel-configme-j2-$(date +%Y%m%d-%H%M%S).log"
eff="$s/logs/kernel-configme-j2-env-$(date +%Y%m%d-%H%M%S).log"
printf 'GUARDED LLVM -j2 trial %s, log %s\n' "$(date -Iseconds)" "$log"
# Require actual recipe override, not just a local.conf assertion.
timeout -k 5 85 bitbake -e llvm-native > "$eff" 2>&1
code=$?
if [[ $code -ne 0 ]]; then printf 'FAIL: bitbake -e did not complete (%s)\n' "$code"; tail -5 "$eff"; exit 3; fi
if ! grep -qx 'PARALLEL_MAKE="-j2"' "$eff" || ! grep -qx 'BB_NUMBER_THREADS="1"' "$eff"; then echo 'FAIL: effective Yocto concurrency differs from -j2 one-task policy'; grep -E '^(PARALLEL_MAKE|BB_NUMBER_THREADS)=' "$eff"; exit 4; fi
printf 'PASS effective PARALLEL_MAKE=-j2 and BB_NUMBER_THREADS=1\n'
# Fail closed if host contention is already high.
read -r firstmem < <(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
read -r firstswap < <(awk '/^SwapFree:/ {print $2}' /proc/meminfo)
if (( firstmem < 4194304 || firstswap < 1048576 )); then echo "SKIP: insufficient initial headroom memKB=$firstmem swapKB=$firstswap"; exit 5; fi
setsid nice -n 15 ionice -c 3 bitbake -c kernel_configme linux-sunxi > "$log" 2>&1 &
pid=$!
start=$SECONDS
reason=complete
printf 'BitBake process group %s; strict cutoff 660s\n' "$pid"
while kill -0 "$pid" 2>/dev/null; do
  memKB=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
  swapKB=$(awk '/^SwapFree:/ {print $2}' /proc/meminfo)
  freeKB=$(df -Pk /data | awk 'NR==2 {print $4}')
  scratchKB=$(du -sk "$s" 2>/dev/null | awk 'NR==1 {print $1}')
  psi100=$(awk '$1=="some" {split($2,a,"=");printf "%.0f",100*a[2]}' /proc/pressure/memory)
  if [[ ! $memKB =~ ^[0-9]+$ || ! $swapKB =~ ^[0-9]+$ || ! $freeKB =~ ^[0-9]+$ || ! $scratchKB =~ ^[0-9]+$ || ! $psi100 =~ ^[0-9]+$ ]]; then echo 'resource measurement missing; abort'; reason=resources; break; fi
  if (( memKB < 2883584 || swapKB < 921600 || freeKB < 62914560 || scratchKB > 73400320 || psi100 > 400 )); then
    printf 'CUT resource mem=%sMiB swap=%sMiB disk=%sGiB scratch=%sGiB PSI=%s/100\n' "$((memKB/1024))" "$((swapKB/1024))" "$((freeKB/1048576))" "$((scratchKB/1048576))" "$psi100"
    reason=resources; break
  fi
  if (( SECONDS-start >= 660 )); then echo 'CUT duration 660s'; reason=duration; break; fi
  printf '%s t=%ss mem=%sMiB swap=%sMiB disk=%sGiB psi=%s/100\n' "$(date +%T)" "$((SECONDS-start))" "$((memKB/1024))" "$((swapKB/1024))" "$((freeKB/1048576))" "$psi100"
  sleep 10
done
if [[ $reason != complete ]]; then
  kill -TERM -- "-$pid" 2>/dev/null || :
  sleep 4
  kill -KILL -- "-$pid" 2>/dev/null || :
fi
wait "$pid"; result=$?
printf 'RESULT code=%s reason=%s elapsed=%ss\n' "$result" "$reason" "$((SECONDS-start))"
last=$(grep -E 'NOTE: Running task|NOTE: recipe.*(Succeeded|Failed)|ERROR: |Tasks Summary:' "$log" | tail -8 || :)
printf '%s\n' "$last"
timeout 12 bitbake -m >/dev/null 2>&1 || :
printf 'guard stopped %s\n' "$(date -Iseconds)"
exit 0
