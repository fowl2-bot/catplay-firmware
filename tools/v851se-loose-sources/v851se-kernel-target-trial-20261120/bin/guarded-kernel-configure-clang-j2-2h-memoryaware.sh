#!/bin/bash
# Private V851SE-only trial. One BitBake task, at most two native Clang jobs.
set -uo pipefail
s=/data/workspace/v851se-kernel-target-trial-20261120
boot=/data/workspace/v851se-boot-local-toolchain/extract
conf="$s/build/conf/local.conf"
mkdir -p "$s/locks" "$s/logs"
exec 9>"$s/locks/kernel-bitbake.lock"
if ! /usr/bin/flock -n 9; then echo 'SKIP: private kernel build lock held'; exit 0; fi
if grep -qE 'PARALLEL_MAKE:pn-(clang|llvm)-native' "$conf"; then
  echo 'SKIP: existing native compiler-specific override'; exit 4
fi
backup="$s/locks/clang-j2-local.conf-backup.$$"
cp -p "$conf" "$backup" || exit 4
pid=''
stop_requested=0
stop_child() {
  if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
    printf 'stopping owned BitBake group %s\n' "$pid"
    kill -TERM -- "-$pid" 2>/dev/null || :
    sleep 4
    kill -KILL -- "-$pid" 2>/dev/null || :
  fi
}
cleanup() {
  code=$?
  stop_child
  cp -p "$backup" "$conf" || echo 'ERROR: could not restore backed up local.conf' >&2
  rm -f "$backup"
  exit "$code"
}
trap cleanup EXIT
trap 'stop_requested=1' INT TERM
printf '\n# TEMPORARY Kernel 3 user-authorised -j2 native Clang-only trial\nPARALLEL_MAKE:pn-clang-native = "-j2"\n' >> "$conf"
umask 022
export LD_LIBRARY_PATH="$boot/usr/lib/x86_64-linux-gnu:$s/tools/host/usr/lib/x86_64-linux-gnu"
export PATH="$s/bin:$s/src/bitbake/bin:$s/src/openembedded-core/scripts:$PATH"
export PYTHONPATH="$s/tools/python:$s/src/bitbake/lib" PYTHONDONTWRITEBYTECODE=1
export LOCPATH="$s/tools/locale" LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8
export BB_ENV_PASSTHROUGH_ADDITIONS='LOCPATH PYTHONPATH LD_LIBRARY_PATH PYTHONDONTWRITEBYTECODE'
export BBPATH="$s/build" BUILDDIR="$s/build"
cd "$s/build" || exit 4
# Verify effective recipe-scoped parallelism before compiling; abort if
# metadata or scheduler disagrees. Both reports stay in private scratch.
eff="$s/logs/clang-j2-effective-$(date +%Y%m%d-%H%M%S).log"
if ! timeout -k 5 125 bitbake -e clang-native > "$eff" 2>&1; then
  printf 'SKIP: BitBake effective-env check failed (see %s)\n' "$eff"; exit 4
fi
if ! grep -qx 'PARALLEL_MAKE="-j2"' "$eff" || ! grep -qx 'BB_NUMBER_THREADS="1"' "$eff"; then
  printf 'SKIP: effective toolchain concurrency mismatch\n'; grep -E '^(PARALLEL_MAKE|BB_NUMBER_THREADS)=' "$eff"; exit 4
fi
printf 'VERIFIED: clang-native -j2; BB_NUMBER_THREADS=1\n'
mem=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
swap=$(awk '/^SwapFree:/ {print $2}' /proc/meminfo)
free=$(df -Pk /data | awk 'NR==2 {print $4}')
psi=$(awk '$1=="some" {split($2,a,"=");print a[2]}' /proc/pressure/memory)
if ! [[ "$mem" =~ ^[0-9]+$ && "$swap" =~ ^[0-9]+$ && "$free" =~ ^[0-9]+$ ]] ||
   (( mem < 3670016 || swap < 471040 || free < 62914560 )); then
  echo "SKIP: insufficient -j2 headroom memKB=$mem swapKB=$swap diskKB=$free"; exit 0
fi
if ! awk -v v="$psi" 'BEGIN{exit !(v>=0 && v<=1.0)}'; then
  echo "SKIP: memory PSI some avg10 $psi exceeds 1%"; exit 0
fi
# The long window must keep its exclusive Rhizome reservation alive.
rhroot=/data/workspace/meta-orchestrator
rhhandle=e4c48fc3eccf40b5ba9ff1e2ff5f1c2b
rhturn=a90c22df-937d-465f-a3a4-bb31384a563c
renewlog="$s/logs/clang-j2-rhizome-lease-$(date +%Y%m%d-%H%M%S).log"
renew_lease() {
  timeout -k 5 25 python3 "$rhroot/tools/workq.py" renew "$rhhandle" --lease-seconds 3600 --turn "$rhturn" >> "$renewlog" 2>&1
}
if ! timeout -k 5 25 python3 "$rhroot/tools/workq.py" guard "$rhhandle" --path "$s" --lease-seconds 3600 --turn "$rhturn" >> "$renewlog" 2>&1; then
  echo "SKIP: verified Rhizome ownership/lease check failed (see $renewlog)"; exit 5
fi
last_renew=$SECONDS
ulimit -v 6500000
ulimit -c 0
log="$s/logs/kernel-configure-clang-j2-2h-memoryaware-$(date +%Y%m%d-%H%M%S).log"
printf 'BEGIN guarded clang-native -j2 %s log=%s\n' "$(date -Iseconds)" "$log"
setsid nice -n 15 ionice -c 3 bitbake -c configure linux-sunxi > "$log" 2>&1 &
pid=$!
start=$SECONDS
reason=complete
printf 'BitBake owned PID/PGID %s; guard cutoff 7200s\n' "$pid"
while kill -0 "$pid" 2>/dev/null; do
  mem=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
  swap=$(awk '/^SwapFree:/ {print $2}' /proc/meminfo)
  free=$(df -Pk /data | awk 'NR==2 {print $4}')
  size=$(du -sk "$s" 2>/dev/null | awk 'NR==1 {print $1}')
  psi=$(awk '$1=="some" {split($2,a,"=");print a[2]}' /proc/pressure/memory)
  if ! [[ "$mem" =~ ^[0-9]+$ && "$swap" =~ ^[0-9]+$ && "$free" =~ ^[0-9]+$ && "$size" =~ ^[0-9]+$ ]] ||
     (( mem < 2097152 || swap < 307200 || free < 52428800 || size > 73400320 )); then
    echo "CUT resource memKB=$mem swapKB=$swap diskKB=$free scratchKB=$size"; reason=resources; break
  fi
  if ! awk -v v="$psi" 'BEGIN{exit !(v>=0 && v<=2.0)}'; then
    echo "CUT memory PSI some avg10=$psi"; reason=pressure; break
  fi
  psi_full=$(awk '$1=="full" {split($2,a,"=");print a[2]}' /proc/pressure/memory)
  if ! awk -v v="$psi_full" 'BEGIN{exit !(v>=0 && v<=0.50)}'; then
    echo "CUT memory PSI full avg10=$psi_full"; reason=pressure; break
  fi
  # Rhizome maximum lease TTL is one hour. Renew every 15 minutes;
  # a lost lease is a hard stop rather than running unsupervised.
  if (( SECONDS-last_renew >= 900 )); then
    if ! renew_lease; then
      echo 'CUT: owner failed to renew Rhizome ISSUE-3 lease'; reason=lease; break
    fi
    last_renew=$SECONDS
  fi
  if (( SECONDS-start >= 7200 || stop_requested )); then
    echo "CUT time/signal elapsed=$((SECONDS-start)) requested=$stop_requested";reason=duration;break
  fi
  progress=$(grep 'NOTE: Running task' "$log" 2>/dev/null | tail -1 || :)
  printf '%s elapsed=%ss mem=%sMiB swap=%sMiB disk=%sGiB scratch=%sGiB psi=%s %s\n' "$(date +%T)" "$((SECONDS-start))" "$((mem/1024))" "$((swap/1024))" "$((free/1048576))" "$((size/1048576))" "$psi" "${progress:0:110}"
  sleep 6
done
if [[ "$reason" != complete ]]; then stop_child; fi
wait "$pid"; code=$?
pid=''
printf 'RESULT bitbake_exit=%s reason=%s elapsed=%ss\n' "$code" "$reason" "$((SECONDS-start))"
grep -E 'NOTE: Running task|NOTE: recipe.*: (Succeeded|Failed)|ERROR: |Tasks Summary:' "$log" | tail -12 || :
printf 'Stopping owned private cooker...\n'
timeout -k 5 20 bitbake -m >/dev/null 2>&1 || :
printf 'guard final %s\n' "$(date -Iseconds)"
exit 0
