#!/bin/bash
# Kernel 3: real Yocto kernel module staging from verified 7.2.13-c2a using guarded -j2.
# Prerequisite: genuine 59/59 kernel config and Image/DTB contract PASS; no external gadget modules.
# User authorized j2; DTC + U-Boot native tools already built successfully.
# Restore baseline local.conf on exit. No host/device/flash modification.
# Monitor PSI over 60s to avoid false short-spike aborts with abundant RAM.
# Host swap occupancy alone is NOT a memory-pressure signal. We observe SwapFree
# but gate on MemAvailable, memory PSI and *combined* low RAM + exhausted swap.
# Retains cached native tools; temporary global -j2 override is rolled back on exit.
set -uo pipefail
s=/data/workspace/v851se-kernel-target-trial-20261120
boot=/data/workspace/v851se-boot-local-toolchain/extract
conf="$s/build/conf/local.conf"
mkdir -p "$s/locks" "$s/logs"
exec 9>"$s/locks/kernel-bitbake.lock"
if ! /usr/bin/flock -n 9; then echo 'SKIP: private kernel build flock held'; exit 0; fi
# Another worker's temporary override must never silently leak into this run.
if grep -qE 'PARALLEL_MAKE:pn-(clang|llvm)-native' "$conf" ||
   ! grep -qx 'PARALLEL_MAKE = "-j1"' "$conf" ||
   ! grep -qx 'BB_NUMBER_THREADS = "1"' "$conf"; then
  echo 'SKIP: unexpected local.conf concurrency or native compiler override'; exit 4
fi
backup="$s/locks/kernel-modules-j2-local.conf-backup.$$"
cp -p "$conf" "$backup" || exit 4
# A single temporary global PARALLEL_MAKE override covers remaining host-native
# dependencies and later target kernel; BB_NUMBER_THREADS remains one.
if ! sed -i 's/^PARALLEL_MAKE = "-j1"$/PARALLEL_MAKE = "-j2"/' "$conf"; then
  cp -p "$backup" "$conf";rm -f "$backup";exit 4
fi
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
  stop_child
  if [[ -f "$backup" ]]; then
    cp -p "$backup" "$conf" || echo 'ERROR: unable to restore baseline local.conf' >&2
    rm -f "$backup"
  fi
}
trap cleanup EXIT
trap 'stop_requested=1' INT TERM
umask 022
export LD_LIBRARY_PATH="$boot/usr/lib/x86_64-linux-gnu:$s/tools/host/usr/lib/x86_64-linux-gnu"
export PATH="$s/bin:$s/src/bitbake/bin:$s/src/openembedded-core/scripts:$PATH"
export PYTHONPATH="$s/tools/python:$s/src/bitbake/lib" PYTHONDONTWRITEBYTECODE=1
export LOCPATH="$s/tools/locale" LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8
export BB_ENV_PASSTHROUGH_ADDITIONS='LOCPATH PYTHONPATH LD_LIBRARY_PATH PYTHONDONTWRITEBYTECODE'
export BBPATH="$s/build" BUILDDIR="$s/build"
cd "$s/build" || exit 4
mem=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
swap=$(awk '/^SwapFree:/ {print $2}' /proc/meminfo)
free=$(df -Pk /data | awk 'NR==2 {print $4}')
psi=$(awk '$1=="some" {split($2,a,"=");print a[2]}' /proc/pressure/memory)
if ! [[ "$mem" =~ ^[0-9]+$ && "$swap" =~ ^[0-9]+$ && "$free" =~ ^[0-9]+$ ]] ||
   (( mem < 4194304 || free < 62914560 )); then
  echo "SKIP: low preflight memKB=$mem swapKB=$swap diskKB=$free"; exit 4
fi
if ! awk -v v="$psi" 'BEGIN{exit !(v>=0 && v<=10.0)}'; then
  echo "SKIP: memory PSI some avg10 $psi exceeds 10%"; exit 4
fi
rhroot=/data/workspace/meta-orchestrator
# J2 temporary settings must be verified by BitBake's actual metadata.
eff="$s/logs/kernel-modules-j2-effective-$(date +%Y%m%d-%H%M%S).log"
if ! timeout -k 5 125 bitbake -e gnutls-native > "$eff" 2>&1; then
  echo "SKIP: cannot inspect effective j2 metadata (see $eff)";exit 4
fi
if ! grep -qx 'PARALLEL_MAKE="-j2"' "$eff" || ! grep -qx 'BB_NUMBER_THREADS="1"' "$eff"; then
  echo 'SKIP: j2 or serial BitBake mismatch';grep -E '^(PARALLEL_MAKE|BB_NUMBER_THREADS)=' "$eff";exit 4
fi
printf 'VERIFIED: native compile -j2, BitBake one task\n'
rhhandle=52e6f1ab1f6f4c6f81f20e2ff1497770
rhturn=daf73277-af2c-4189-b64b-847ca359c7d1
renewlog="$s/logs/kernel-modules-j2-2h-psi60-lease-$(date +%Y%m%d-%H%M%S).log"
renew_lease() {
  timeout -k 5 25 python3 "$rhroot/tools/workq.py" renew "$rhhandle" --lease-seconds 3600 --turn "$rhturn" >> "$renewlog" 2>&1
}
if ! timeout -k 5 25 python3 "$rhroot/tools/workq.py" guard "$rhhandle" --path "$s" --lease-seconds 3600 --turn "$rhturn" >> "$renewlog" 2>&1; then
  echo "SKIP: Rhizome ownership check failed (see $renewlog)";exit 5
fi
last_renew=$SECONDS
last_swap_warning=-120
ulimit -v 6500000
ulimit -c 0
log="$s/logs/kernel-modules-j2-2h-psi60-$(date +%Y%m%d-%H%M%S).log"
printf 'BEGIN guarded real kernel module staging (j2/serial BitBake) %s, log=%s\n' "$(date -Iseconds)" "$log"
setsid nice -n 15 ionice -c 3 bitbake -c compile_kernelmodules linux-sunxi > "$log" 2>&1 &
pid=$!
start=$SECONDS
reason=complete
printf 'BitBake owned PID/PGID %s; wall cutoff 7200s\n' "$pid"
while kill -0 "$pid" 2>/dev/null; do
  mem=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)
  swap=$(awk '/^SwapFree:/ {print $2}' /proc/meminfo)
  free=$(df -Pk /data | awk 'NR==2 {print $4}')
  scratch=$(du -sk "$s" 2>/dev/null | awk 'NR==1 {print $1}')
  psi=$(awk '$1=="some" {split($2,a,"=");print a[2]}' /proc/pressure/memory)
  full=$(awk '$1=="full" {split($2,a,"=");print a[2]}' /proc/pressure/memory)
  if ! [[ "$mem" =~ ^[0-9]+$ && "$swap" =~ ^[0-9]+$ && "$free" =~ ^[0-9]+$ && "$scratch" =~ ^[0-9]+$ ]] ||
     (( mem < 1572864 || (mem < 3145728 && swap < 131072) || free < 52428800 || scratch > 73400320 )); then
    echo "CUT resource memKB=$mem swapKB=$swap diskKB=$free scratchKB=$scratch";reason=resources;break
  fi
  if (( swap < 307200 && SECONDS-last_swap_warning >= 120 )); then
    printf 'NOTE: SwapFree=%sMiB below 300MiB; RAM=%sMiB available, PSI=%s/%s; observing, not stopping solely for occupancy\n' "$((swap/1024))" "$((mem/1024))" "$psi" "$full"
    last_swap_warning=$SECONDS
  fi
  # An isolated PSI avg10 spike with >4GiB available RAM is not an OOM
  # signal: large linux-firmware disk copies produced 8% full/8% some for a
  # few seconds and aborted Kconfig despite ~5.5GiB available. Protect host
  # instead on sustained 60s stalls; tighten 10s limits if RAM <4GiB.
  psi_s60=$(awk '$1=="some" {split($3,a,"=");print a[2]}' /proc/pressure/memory)
  psi_f60=$(awk '$1=="full" {split($3,a,"=");print a[2]}' /proc/pressure/memory)
  if ! awk -v s10="$psi" -v f10="$full" -v s60="$psi_s60" -v f60="$psi_f60" -v mem="$mem"     'BEGIN {ok=(s10>=0 && f10>=0 && s60>=0 && f60>=0 && s60<=10.0 && f60<=6.0 && (mem>=4194304 || (s10<=5.0 && f10<=3.0)));exit !ok}'; then
    echo "CUT sustained memory PSI some avg10=$psi avg60=$psi_s60 full avg10=$full avg60=$psi_f60 RAM=$((mem/1024))MiB";reason=pressure;break
  fi
  if (( SECONDS-last_renew >= 900 )); then
    if ! renew_lease; then
      echo 'CUT: lost Rhizome lease';reason=lease;break
    fi
    last_renew=$SECONDS
  fi
  if (( SECONDS-start >= 7200 || stop_requested )); then
    echo "CUT duration/signal elapsed=$((SECONDS-start)) requested=$stop_requested";reason=duration;break
  fi
  progress=$(grep 'NOTE: Running task' "$log" 2>/dev/null | tail -1 || :)
  printf '%s elapsed=%ss mem=%sMiB swap=%sMiB disk=%sGiB scratch=%sGiB psi=%s/%s %s\n' "$(date +%T)" "$((SECONDS-start))" "$((mem/1024))" "$((swap/1024))" "$((free/1048576))" "$((scratch/1048576))" "$psi" "$full" "${progress:0:110}"
  sleep 8
done
if [[ "$reason" != complete ]]; then stop_child; fi
wait "$pid";result=$?
pid=''
printf 'RESULT code=%s reason=%s elapsed=%ss\n' "$result" "$reason" "$((SECONDS-start))"
grep -E 'NOTE: Running task|NOTE: recipe.*: (Succeeded|Failed)|ERROR: |Tasks Summary:' "$log" | tail -18 || :
printf 'Stopping private cooker...\n'
timeout -k 5 20 bitbake -m >/dev/null 2>&1 || :
printf 'guard final %s\n' "$(date -Iseconds)"
exit 0
