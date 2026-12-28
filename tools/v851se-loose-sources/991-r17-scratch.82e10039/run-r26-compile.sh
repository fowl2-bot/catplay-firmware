#!/bin/bash
# r26 supervised offline compile pass (#991, COO cmt 4133, supersedes r25-only 4117/4120)
# `bitbake catplay carlinkit-otalib -c compile` at pinned HEAD b50fcb5e.
# Reuses the r17-r25 private scratch (991-r17-scratch.82e10039) with the
# retained r23 build conf/layerroot; fresh Orch workspace ws-2319-8trscz /
# chk-2297-gbyrej. Retains r21's pristine uninative extraction (no removal /
# re-extraction / override). Gate U (in-place recheck), Gate A (hosttools
# audit) and Gate B (jobs mechanism hash + engaged --jobs 1) are re-verified
# here before any task. Single bitbake invocation, no retry.
# r26 shutdown plan: on cut/exit, stop the bitbake server, then sweep and
# verify every process bound to this build tree ($B) or tmpdir ($T) is gone
# before the caller may release the heavy-build lease.
set -u
S=/data/workspace/991-r17-scratch.82e10039
WS=/data/workspace/meta-orchestrator-state/worktrees/ws-2319-8trscz/catplay-firmware
B=$S/r23-build
T=$S/r18-tmp
LOGDIR=$S/r26-logs
mkdir -p "$LOGDIR"
STAMP=$(date -u +%Y%m%d-%H%M%S)
LOG=$LOGDIR/compile-r26-$STAMP.log
SUMMARY=$LOGDIR/run-r26-summary-$STAMP.txt
SHUTDOWN=$LOGDIR/run-r26-shutdown-$STAMP.txt
DECLARED_PEAK=31457280       # 30 GiB in KiB (cmt 3825/4090/4117)
WALL=14400
MEM_GATE_KB=4194304         # 4 GiB start gate (COO 4133)
SWAP_GATE_KB=1048576        # 1 GiB start gate (COO 4133)
SUM_GATE_KB=6291456         # 6 GiB combined start gate (COO 4133)
MEM_FLOOR_KB=2621440        # r7 guard: MemAvailable < 2.5 GiB
SWAP_FLOOR_KB=262144        # r7 guard: SwapFree < 256 MiB
FREE_GATE_KB=39845888       # 38 GiB
DISK_HALT_KB=31457280       # 30 GiB HALT floor
HEAD_EXPECT=b50fcb5e60f7cb69534ec30e0bcebc86ec91902d
U=$T/sysroots-uninative/x86_64-linux
MECH_HASH=5134926399f750af5bfc8a3b8d3a6407e4ffceb80191b520004e8374bdd7e0d7
GLIB_POPULATE_STAMP=x86_64-linux/glib-2.0-native/2.88.0.do_populate_sysroot.0aaec4893f9eb59947104aa650e01649eb2dc695690842989ac03313ea764681
GLIB_COMPILE_STAMP=x86_64-linux/glib-2.0-native/2.88.0.do_compile.81ee1f19a2fbf7973a2ef33bf118fd7c53c4dd2816272584a10123193708c285
NINJA_LOG_HASH=0ddf645bae155bb0753f39eaf4236f2542a5f365b45ed16c63a3e894df96551b
BUILD_NINJA_HASH=81bf9c1aae74ef1dbdc2c590348f783530f5ac1601fddc464ebd22c5834fa243
STAMPS_EXPECT=1316

source "$S/r18-env.sh" 2>/dev/null

log() { echo "$@" | tee -a "$SUMMARY"; }

mem_avail() { awk '/^MemAvailable:/{print $2}' /proc/meminfo; }
swap_free() { awk '/^SwapFree:/{print $2}' /proc/meminfo; }
psi_full() { awk '/^full/{sub("avg10=","",$2); print $2}' /proc/pressure/memory; }
free_kb() { df -k /data | awk 'NR==2{print $4}'; }
scratch_kb() { du -sk "$S" 2>/dev/null | awk '{print $1}'; }
stamps() { find "$T/stamps" -type f 2>/dev/null | wc -l; }

# ---------- preflight ----------
HEAD=$(git -C "$WS" rev-parse HEAD)
log "PROVENANCE workspace=ws-2319-8trscz checkout=chk-2297-gbyrej scratch=$S head=$HEAD tmpdir=$T builddir=$B"
[ "$HEAD" = "$HEAD_EXPECT" ] || { log "FATAL HEAD mismatch $HEAD"; exit 2; }
sha256sum "$WS/meta-catplay/recipes-support/glib-2.0/glib-2.0_%.bbappend" \
         "$WS/meta-catplay/recipes-support/glib-2.0/files/0001-meson-require-strlcpy-declaration.patch" \
         "$WS/meta-catplay/recipes-apps/files/catplay.tar.gz" \
         "$WS/meta-catplay/recipes-apps/files/catplay-g-iphone.tar.gz" \
         "$WS/meta-catplay/recipes-apps/catplay_git.bbappend" \
         "$WS/meta-catplay/recipes-apps/catplay-bench_git.bbappend" \
         "$WS/meta-carlinkit/recipes-bsp/carlinkit-otalib/carlinkit-otalib_git.bbappend" | tee -a "$SUMMARY"
[ "$(sha256sum "$WS/meta-catplay/recipes-support/glib-2.0/glib-2.0_%.bbappend" | cut -d' ' -f1)" = "4902363c4875e90a0cec47670b8978337171500b8f492559ac732aa82b0c63c2" ] || { log "FATAL bbappend hash"; exit 2; }
[ "$(sha256sum "$WS/meta-catplay/recipes-support/glib-2.0/files/0001-meson-require-strlcpy-declaration.patch" | cut -d' ' -f1)" = "4d6264b8a2f6e9f40dac49990ad878e0c2421ac1f65b4a3019cfd52e004ed4cc" ] || { log "FATAL patch hash"; exit 2; }
[ "$(sha256sum "$WS/meta-catplay/recipes-apps/files/catplay.tar.gz" | cut -d' ' -f1)" = "a4dfba6fac62875af85ef41274aaa951c88876ffb81727ea784c5d2c001135e9" ] || { log "FATAL catplay bundle hash"; exit 2; }
[ "$(sha256sum "$WS/meta-catplay/recipes-apps/files/catplay-g-iphone.tar.gz" | cut -d' ' -f1)" = "1879c0cdd7eef206dae76fd2c91a65d5e433f68265c709077a79b7a09e7568d4" ] || { log "FATAL catplay-g-iphone bundle hash"; exit 2; }
[ "$(sha256sum "$U/usr/lib/libstdc++.so.6.0.34" | cut -d' ' -f1)" = "6e764bb02380605da25436e371408945a9b383e747d1f1ae35d98a5cc092eb4b" ] || { log "FATAL shim hash"; exit 2; }
log "FIX-OK patch=4d6264b8a2f6e9f40dac49990ad878e0c2421ac1f65b4a3019cfd52e004ed4cc bbappend=4902363c4875e90a0cec47670b8978337171500b8f492559ac732aa82b0c63c2"
log "BUNDLE-OK catplay.tar.gz a4dfba6f... 6732762; catplay-g-iphone.tar.gz 1879c0cd... 67503"
log "STDCXX-OK shim=6e764bb02380605da25436e371408945a9b383e747d1f1ae35d98a5cc092eb4b"

# ---------- retained Ninja state (COO 4119/4120: verify before reuse) ----------
NL=$T/work/x86_64-linux/clang-native/22.1.3/build/.ninja_log
BN=$T/work/x86_64-linux/clang-native/22.1.3/build/build.ninja
[ "$(sha256sum "$NL" | cut -d' ' -f1)" = "$NINJA_LOG_HASH" ] || { log "GATE-DEFER ninja_log drift $(sha256sum "$NL" | cut -d' ' -f1)"; exit 3; }
[ "$(sha256sum "$BN" | cut -d' ' -f1)" = "$BUILD_NINJA_HASH" ] || { log "GATE-DEFER build.ninja drift $(sha256sum "$BN" | cut -d' ' -f1)"; exit 3; }
log "NINJA-STATE-OK clang-native .ninja_log=$NINJA_LOG_HASH build.ninja=$BUILD_NINJA_HASH (no clean rebuild)"

# COO 4133: preserve the two objects finished by Ninja -j1 at the r25 shutdown.
OBJDIR=$T/work/x86_64-linux/clang-native/22.1.3/build/lib/Sema/CMakeFiles/obj.clangSema.dir
OBJ_CL=$OBJDIR/SemaOpenCL.cpp.o
OBJ_MP=$OBJDIR/SemaOpenMP.cpp.o
for o in "$OBJ_CL" "$OBJ_MP"; do [ -s "$o" ] || { log "GATE-DEFER preserved object missing: $o"; exit 3; }; done
log "PRESERVED-OBJECTS-OK SemaOpenCL.cpp.o=$(sha256sum "$OBJ_CL" | cut -d' ' -f1) SemaOpenMP.cpp.o=$(sha256sum "$OBJ_MP" | cut -d' ' -f1)"

# ---------- dependency stamps (glib native chain retained) ----------
[ -f "$T/stamps/$GLIB_POPULATE_STAMP" ] || { log "GATE-DEFER glib populate_sysroot stamp missing: $GLIB_POPULATE_STAMP"; exit 3; }
[ -f "$T/stamps/$GLIB_COMPILE_STAMP" ] || { log "GATE-DEFER glib compile stamp missing: $GLIB_COMPILE_STAMP"; exit 3; }
ST0=$(stamps)
[ "$ST0" -eq "$STAMPS_EXPECT" ] || { log "GATE-DEFER retained stamps $ST0 != $STAMPS_EXPECT"; exit 3; }
log "GLIB-STAMPS-OK populate_sysroot=0aaec489... compile=81ee1f19... present; RETAINED-STAMPS-OK=$ST0"

# Gate U at start: r21's pristine extraction is retained untouched (cmt 4084/4090/4117).
# Recheck hashes/.chksum/loader test/extracted binary test IN PLACE; no removal,
# no re-extraction, no override.
[ "$(cat "$U/lib/ld-linux-x86-64.so.2.chksum" 2>/dev/null)" = "2b63a078c26535e0786e87f81ae69509df30f4dce40693004c527bd5e4ab2b85" ] || { log "GATE-DEFER uninative chksum"; exit 3; }
[ "$(sha256sum "$U/lib/ld-linux-x86-64.so.2" | cut -d' ' -f1)" = "5423eec275dc3fe9ef3bc3ea1a095001da4777bb0ed032aafd4ebad80f5a7cad" ] || { log "GATE-DEFER uninative loader hash"; exit 3; }
[ "$(sha256sum "$U/lib/libc.so.6" | cut -d' ' -f1)" = "11a6b7aaeec36edbc24995297447b3aee7a79afad61c01d25652c204bef0efd6" ] || { log "GATE-DEFER uninative libc hash"; exit 3; }
env -i "$U/lib/ld-linux-x86-64.so.2" --library-path "$U/lib" /bin/true || { log "GATE-DEFER uninative loader"; exit 3; }
env -i "$U/lib/ld-linux-x86-64.so.2" /bin/true || { log "GATE-DEFER uninative loader no-libpath"; exit 3; }
"$U/usr/bin/patchelf-uninative" --version >/dev/null 2>&1 || { log "GATE-DEFER uninative binaries"; exit 3; }
log "GATE-U-START IN-PLACE chksum=2b63a078... loader=5423eec2... libc=11a6b7aa... stdcxx=6e764bb0... loader_rc=0 no_libpath_rc=0 patchelf_rc=0 maxglibc=2.43 host_glibc=$(ldd --version | awk 'NR==1{print $NF}')"

# Gate B: jobs mechanism hash (three bbappends identical); no global CARGO_BUILD_JOBS.
GB=$(sha256sum "$S"/gate2/mechanism/*.bbappend | awk '{print $1}' | sort -u | tr '\n' ' ')
[ "$GB" = "$MECH_HASH " ] || { log "GATE-DEFER mechanism hash [$GB]"; exit 3; }
[ -z "${CARGO_BUILD_JOBS:-}" ] || { log "GATE-DEFER global CARGO_BUILD_JOBS=$CARGO_BUILD_JOBS"; exit 3; }
# Mechanism engaged in the recipes actually compiled: fresh bitbake -e evidence for r26.
for R in catplay carlinkit-otalib; do
  ( cd "$B" && bitbake -e "$R" > "$LOGDIR/bitbake-e-$R-r26.log" 2> "$LOGDIR/bitbake-e-$R-r26.err" ) || { log "GATE-DEFER bitbake -e $R failed"; exit 3; }
done
# let the short-lived bitbake server release its lock before the pre-launch cleanliness check
for i in $(seq 1 30); do [ -e "$B/bitbake.lock" ] || break; sleep 1; done
for e in "$LOGDIR"/bitbake-e-catplay-r26.log "$LOGDIR"/bitbake-e-carlinkit-otalib-r26.log; do
  grep -q '^CARGO_BUILD_FLAGS=.*--jobs 1"' "$e" || { log "GATE-DEFER mechanism not engaged in $e"; exit 3; }
  grep -q '^CARGO_BUILD_JOBS=' "$e" && { log "GATE-DEFER global CARGO_BUILD_JOBS in datastore $e"; exit 3; }
done
log "GATE-B-START mechanism=$MECH_HASH (3 identical) global_CARGO_BUILD_JOBS=unset engaged: catplay+carlinkit-otalib CARGO_BUILD_FLAGS ...--jobs 1"

# Gate A sanity in the same task-like PATH: every privately-fixed hosttool runs.
TP="$T/hosttools:$PATH"
GA=$S/gateA
log "GATE-A-START wrapper_hashes: $(sha256sum $GA/bin/* $GA/lib/* | awk '{print $1}' | sort | tr '\n' ' ')"
for t in gawk as ld ld.bfd ar nm objcopy objdump ranlib readelf size strings strip; do
  case $t in
    gawk) env -i PATH="$TP" gawk 'BEGIN{x="ab"; sub("b","c",x); exit(x=="ac"?0:1)}';;
    *)    env -i PATH="$TP" "$t" --version >/dev/null 2>&1;;
  esac
  rc=$?
  [ $rc -eq 0 ] || { log "GATE-DEFER hosttools $t rc=$rc"; exit 3; }
done
PERL_OK=$(env -i PATH="$TP" sh -c 'perl -e "print qq(ok)"' 2>&1)
log "GATE-A-START hosttools 13 fixed tools rc=0 perl=$PERL_OK gawk_wrapper_sha256=$(sha256sum "$T/hosttools/gawk" | cut -d' ' -f1)"
[ "$PERL_OK" = "ok" ] || { log "GATE-DEFER perl"; exit 3; }

# No other bitbake/ninja process may run while the exclusive heavy lease is held.
if pgrep -x bitbake >/dev/null 2>&1; then log "GATE-DEFER another bitbake process is running: $(pgrep -ax bitbake | head -3)"; exit 3; fi
if pgrep -x ninja >/dev/null 2>&1; then log "GATE-DEFER another ninja process is running: $(pgrep -ax ninja | head -3)"; exit 3; fi
[ -e "$B/bitbake.lock" ] && { log "GATE-DEFER stale bitbake.lock present (no bitbake process)"; exit 3; }

# ---------- start gates (immediate in-script recheck, COO 4133: mem/swap/sum) ----------
MEM0=$(mem_avail); SWAP0=$(swap_free); PSI0=$(psi_full); FREE0=$(free_kb); SCR0=$(scratch_kb); ST0=$(stamps)
SUM0=$((MEM0+SWAP0))
CAP=$(( DECLARED_PEAK < SCR0 + FREE0 - 33554432 ? DECLARED_PEAK : SCR0 + FREE0 - 33554432 ))
log "START-SNAPSHOT time=$(date -u +%FT%TZ) MemAvailable_kB=$MEM0 SwapFree_kB=$SWAP0 sum_kB=$SUM0 PSI_full_avg10=$PSI0 free_kB=$FREE0 scratch_kB=$SCR0 stamps=$ST0 HEAD=$HEAD effective_cap_kB=$CAP declared_peak_kB=$DECLARED_PEAK"
if [ "$MEM0" -lt "$MEM_GATE_KB" ] || [ "$SWAP0" -lt "$SWAP_GATE_KB" ] || [ "$SUM0" -lt "$SUM_GATE_KB" ] || [ "$FREE0" -lt "$FREE_GATE_KB" ] || awk "BEGIN{exit !($PSI0 >= 1.0)}"; then
  log "GATE-DEFER at start: mem=$MEM0 swap=$SWAP0 sum=$SUM0 free=$FREE0 psi=$PSI0"; exit 3
fi

# ---------- launch ----------
if [ "${DRYRUN:-0}" = "1" ]; then log "DRYRUN complete - all gates passed; not launching"; exit 0; fi
cd "$B" || exit 2
setsid bitbake catplay carlinkit-otalib -c compile >"$LOG" 2>&1 &
BPID=$!
START=$(date +%s)
PEAK=$SCR0
REASON=complete
trap 'kill -TERM -- -$BPID 2>/dev/null' EXIT
log "BEGIN r26 compile catplay+carlinkit-otalib $(date -u +%FT%TZ); bitbake_pgid=$BPID; log=$LOG; wall=${WALL}s; cap=${CAP}KiB"

while kill -0 "$BPID" 2>/dev/null; do
  NOW=$(date +%s); EL=$((NOW-START))
  MEM=$(mem_avail); SWAP=$(swap_free)
  if [ $((EL % 60)) -lt 10 ]; then
    SCR=$(scratch_kb); [ "$SCR" -gt "$PEAK" ] && PEAK=$SCR
  fi
  FREED=$(free_kb)
  if [ "$MEM" -lt "$MEM_FLOOR_KB" ] && [ "$SWAP" -lt "$SWAP_FLOOR_KB" ]; then
    log "CUT resource memKB=$MEM swapKB=$SWAP freeKB=$FREED scratchKB=${SCR:-?} capKB=$CAP"; REASON=resources; kill -TERM -- -"$BPID" 2>/dev/null; break
  fi
  if [ "${SCR:-0}" -gt "$CAP" ]; then
    log "CUT effective-cap scratchKB=$SCR capKB=$CAP"; REASON=cap; kill -TERM -- -"$BPID" 2>/dev/null; break
  fi
  if [ "$FREED" -lt "$DISK_HALT_KB" ]; then
    log "CUT disk-halt freeKB=$FREED floorKB=$DISK_HALT_KB"; REASON=disk; kill -TERM -- -"$BPID" 2>/dev/null; break
  fi
  if [ "$EL" -ge "$WALL" ]; then
    log "CUT wall ${WALL}s"; REASON=wall; kill -TERM -- -"$BPID" 2>/dev/null; break
  fi
  sleep 10
done
wait "$BPID"; RC=$?
trap - EXIT
kill -TERM -- -"$BPID" 2>/dev/null || true
sleep 2
kill -KILL -- -"$BPID" 2>/dev/null || true
END=$(date +%s)
SCR_END=$(scratch_kb); ST_END=$(stamps); FREE_END=$(free_kb)
[ "$SCR_END" -gt "$PEAK" ] && PEAK=$SCR_END
log "END $(date -u +%FT%TZ) reason=$REASON bitbake_rc=$RC peak_scratch_kb=$PEAK end_scratch_kb=$SCR_END scratch0_kb=$SCR0 free_end_kb=$FREE_END stamps_start=$ST0 stamps_end=$ST_END stamp_delta=$((ST_END-ST0)) elapsed_s=$((END-START)) cap_kb=$CAP"

# ---------- r26 shutdown plan: server, workers and compiler groups ----------
{
  echo "SHUTDOWN-PLAN $(date -u +%FT%TZ)"
  echo "step1 wrapper-pgid TERM/KILL done bitbake_rc=$RC"
  # stop the memory-resident bitbake server cleanly if it survived
  timeout 60 bitbake -m >/dev/null 2>&1; echo "step2 bitbake -m rc=$?"
  # sweep anything still bound to this build dir or tmpdir (exclude this script and self)
  SELF=$$; PARENT=$PPID
  for i in $(seq 1 60); do
    PIDS=$(ps -eo pid=,args= | awk -v b="$B" -v t="$T" -v s="$SELF" -v p="$PARENT" '
      { pid=$1 }
      pid==s || pid==p { next }
      $0 ~ /run-r26-compile/ || $0 ~ /awk -v b=/ { next }
      ($0 ~ b || $0 ~ t) { print pid }')
    [ -z "$PIDS" ] && { echo "step3 sweep clear at iteration $i"; break; }
    echo "step3 iter=$i TERM pids=$PIDS"
    kill -TERM $PIDS 2>/dev/null
    sleep 2
  done
  PIDS=$(ps -eo pid=,args= | awk -v b="$B" -v t="$T" -v s="$SELF" -v p="$PARENT" '
    { pid=$1 }
    pid==s || pid==p { next }
    $0 ~ /run-r26-compile/ || $0 ~ /awk -v b=/ { next }
    ($0 ~ b || $0 ~ t) { print pid }')
  if [ -n "$PIDS" ]; then echo "step4 KILL pids=$PIDS"; kill -KILL $PIDS 2>/dev/null; sleep 2; fi
  LEFT=$(ps -eo pid=,args= | awk -v b="$B" -v t="$T" -v s="$SELF" -v p="$PARENT" '
    { pid=$1 }
    pid==s || pid==p { next }
    $0 ~ /run-r26-compile/ || $0 ~ /awk -v b=/ { next }
    ($0 ~ b || $0 ~ t) { print pid }')
  echo "step5 remaining=[$LEFT]"
  echo "step6 pgrep bitbake=[$(pgrep -ax bitbake 2>/dev/null)] ninja=[$(pgrep -ax ninja 2>/dev/null)]"
  echo "VERIFIED-STOP $([ -z "$LEFT" ] && echo YES || echo NO)"
} 2>&1 | tee "$SHUTDOWN"

# ---------- evidence ----------
log "LAST_TASK: $(grep -E '^NOTE: Running task|^Currently [0-9]+ running task' "$LOG" | tail -1)"
log "ERRORS: $(grep -cE '^ERROR:' "$LOG")"
grep -E '^ERROR:' "$LOG" | head -20 | tee -a "$SUMMARY"
TASKS=$(grep -E '^NOTE: Tasks Summary' "$LOG" | tail -1)
log "TASKS-SUMMARY: ${TASKS:-MISSING}"
for R in catplay carlinkit-otalib; do
  GT=$T/work/cortexa7t2hf-neon-oe-linux-musleabi/$R/git
  for task in compile; do
    f=$(ls $GT/temp/log.do_$task.* 2>/dev/null | tail -1)
    if [ -n "$f" ]; then log "TASKLOG $R do_$task $(basename "$f") sha256=$(sha256sum "$f" | cut -d' ' -f1)"; else log "TASKLOG $R do_$task MISSING"; fi
  done
  log "STAMP $R do_compile: $(find "$T/stamps" -path "*$R*" -name '*.do_compile.*' ! -name '*.sigdata.*' 2>/dev/null | head -1 | sed "s|$T/stamps/||")"
  log "OUTPUTS $R (executable ELF under $GT):"
  find "$GT" -type f -perm -u+x ! -path '*/temp/*' ! -path '*/recipe-sysroot*' ! -path '*/sources/*' 2>/dev/null | while read -r x; do
    file "$x" | grep -q ELF && sha256sum "$x"
  done | tee -a "$SUMMARY"
done
log "BITBAKE_LOG $LOG sha256=$(sha256sum "$LOG" | cut -d' ' -f1)"
log "OBJECTS-END SemaOpenCL.cpp.o=$(sha256sum "$OBJ_CL" 2>/dev/null | cut -d' ' -f1) SemaOpenMP.cpp.o=$(sha256sum "$OBJ_MP" 2>/dev/null | cut -d' ' -f1)"
log "NINJA-STATE-END .ninja_log=$(sha256sum "$NL" 2>/dev/null | cut -d' ' -f1) build.ninja=$(sha256sum "$BN" 2>/dev/null | cut -d' ' -f1)"
log "SHUTDOWN $SHUTDOWN sha256=$(sha256sum "$SHUTDOWN" | cut -d' ' -f1)"
log "SUMMARY $SUMMARY sha256=$(sha256sum "$SUMMARY" 2>/dev/null | cut -d' ' -f1)"
exit 0
