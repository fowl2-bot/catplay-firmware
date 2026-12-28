#!/bin/bash
# r23 supervised offline glib-2.0-native populate_sysroot pass (#991, COO cmt 4084)
# Reuses the r17/r18 private scratch (991-r17-scratch.82e10039); fresh Orch
# workspace ws-2304-wz1ty7 / chk-2282-0wetvx at pinned HEAD b50fcb5e.
# Retains r21's pristine uninative extraction (no removal / re-extraction / override).
# Gate U (in-place recheck), Gate A (expanded hosttools audit) and Gate B
# (jobs mechanism hash) are re-verified here before any task.
# Requires the unchanged r22 compile stamp; STOPS if a rebuild is required.
set -u
S=/data/workspace/991-r17-scratch.82e10039
WS=/data/workspace/meta-orchestrator-state/worktrees/ws-2304-wz1ty7/catplay-firmware
B=$S/r23-build
T=$S/r18-tmp
LOGDIR=$S/r23-logs
mkdir -p "$LOGDIR"
STAMP=$(date -u +%Y%m%d-%H%M%S)
LOG=$LOGDIR/populate-sysroot-r23-glib-$STAMP.log
SUMMARY=$LOGDIR/run-r23-summary-$STAMP.txt
DECLARED_PEAK=31457280       # 30 GiB in KiB (cmt 3825/4084)
WALL=14400
MEM_GATE_KB=4194304         # 4 GiB
MEM_FLOOR_KB=2621440        # r7 guard: MemAvailable < 2.5 GiB
SWAP_FLOOR_KB=262144        # r7 guard: SwapFree < 256 MiB
FREE_GATE_KB=39845888       # 38 GiB
DISK_HALT_KB=31457280       # 30 GiB HALT floor
HEAD_EXPECT=b50fcb5e60f7cb69534ec30e0bcebc86ec91902d
U=$T/sysroots-uninative/x86_64-linux
MECH_HASH=5134926399f750af5bfc8a3b8d3a6407e4ffceb80191b520004e8374bdd7e0d7
CS_EXPECT=x86_64-linux/glib-2.0-native/2.88.0.do_compile.81ee1f19a2fbf7973a2ef33bf118fd7c53c4dd2816272584a10123193708c285

source "$S/r18-env.sh"

log() { echo "$@" | tee -a "$SUMMARY"; }

mem_avail() { awk '/^MemAvailable:/{print $2}' /proc/meminfo; }
swap_free() { awk '/^SwapFree:/{print $2}' /proc/meminfo; }
psi_full() { awk '/^full/{sub("avg10=","",$2); print $2}' /proc/pressure/memory; }
free_kb() { df -k /data | awk 'NR==2{print $4}'; }
scratch_kb() { du -sk "$S" 2>/dev/null | awk '{print $1}'; }
stamps() { find "$T/stamps" -type f 2>/dev/null | wc -l; }

# ---------- preflight ----------
HEAD=$(git -C "$WS" rev-parse HEAD)
log "PROVENANCE workspace=ws-2304-wz1ty7 checkout=chk-2282-0wetvx scratch=$S head=$HEAD tmpdir=$T builddir=$B"
[ "$HEAD" = "$HEAD_EXPECT" ] || { log "FATAL HEAD mismatch $HEAD"; exit 2; }
sha256sum "$WS/meta-catplay/recipes-support/glib-2.0/glib-2.0_%.bbappend" \
         "$WS/meta-catplay/recipes-support/glib-2.0/files/0001-meson-require-strlcpy-declaration.patch" \
         "$WS/meta-catplay/recipes-apps/files/catplay.tar.gz" \
         "$WS/meta-catplay/recipes-apps/files/catplay-g-iphone.tar.gz" | tee -a "$SUMMARY"
[ "$(sha256sum "$WS/meta-catplay/recipes-support/glib-2.0/glib-2.0_%.bbappend" | cut -d' ' -f1)" = "4902363c4875e90a0cec47670b8978337171500b8f492559ac732aa82b0c63c2" ] || { log "FATAL bbappend hash"; exit 2; }
[ "$(sha256sum "$WS/meta-catplay/recipes-support/glib-2.0/files/0001-meson-require-strlcpy-declaration.patch" | cut -d' ' -f1)" = "4d6264b8a2f6e9f40dac49990ad878e0c2421ac1f65b4a3019cfd52e004ed4cc" ] || { log "FATAL patch hash"; exit 2; }
[ "$(sha256sum "$WS/meta-catplay/recipes-apps/files/catplay.tar.gz" | cut -d' ' -f1)" = "a4dfba6fac62875af85ef41274aaa951c88876ffb81727ea784c5d2c001135e9" ] || { log "FATAL catplay bundle hash"; exit 2; }
[ "$(sha256sum "$WS/meta-catplay/recipes-apps/files/catplay-g-iphone.tar.gz" | cut -d' ' -f1)" = "1879c0cdd7eef206dae76fd2c91a65d5e433f68265c709077a79b7a09e7568d4" ] || { log "FATAL catplay-g-iphone bundle hash"; exit 2; }
[ "$(sha256sum "$U/usr/lib/libstdc++.so.6.0.34" | cut -d' ' -f1)" = "6e764bb02380605da25436e371408945a9b383e747d1f1ae35d98a5cc092eb4b" ] || { log "FATAL shim hash"; exit 2; }
log "FIX-OK patch=4d6264b8a2f6e9f40dac49990ad878e0c2421ac1f65b4a3019cfd52e004ed4cc bbappend=4902363c4875e90a0cec47670b8978337171500b8f492559ac732aa82b0c63c2"
log "BUNDLE-OK catplay.tar.gz a4dfba6f... 6732762; catplay-g-iphone.tar.gz 1879c0cd... 67503"
log "STDCXX-OK shim=6e764bb02380605da25436e371408945a9b383e747d1f1ae35d98a5cc092eb4b"

# ---------- unchanged r22 compile stamp (stop on rebuild requirement) ----------
CS="$T/stamps/$CS_EXPECT"
[ -f "$CS" ] || { log "GATE-DEFER r22 compile stamp missing: $CS_EXPECT"; exit 3; }
NCOMPILE=$(find "$T/stamps" -path '*glib-2.0-native*' -name '*.do_compile.*' ! -name '*.sigdata.*' | wc -l)
[ "$NCOMPILE" -eq 1 ] || { log "GATE-DEFER expected exactly 1 glib-2.0-native do_compile stamp, found $NCOMPILE"; exit 3; }
log "COMPILE-STAMP-OK $CS_EXPECT present (single non-sigdata do_compile stamp)"
for t in patch configure compile; do
  f=$(ls "$T"/work/x86_64-linux/glib-2.0-native/2.88.0/temp/log.do_$t.* 2>/dev/null | head -1)
  [ -n "$f" ] && log "R22-TASKLOG do_$t $(basename "$f") sha256=$(sha256sum "$f" | cut -d' ' -f1)" || log "R22-TASKLOG do_$t MISSING"
done

# Gate U at start: r21's pristine extraction is retained untouched (cmt 4084).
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
log "GATE-B-START mechanism=$MECH_HASH (3 identical) global_CARGO_BUILD_JOBS=unset not_engaged"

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

# ---------- start gates ----------
MEM0=$(mem_avail); SWAP0=$(swap_free); PSI0=$(psi_full); FREE0=$(free_kb); SCR0=$(scratch_kb); ST0=$(stamps)
CAP=$(( DECLARED_PEAK < SCR0 + FREE0 - 33554432 ? DECLARED_PEAK : SCR0 + FREE0 - 33554432 ))
log "START-SNAPSHOT time=$(date -u +%FT%TZ) MemAvailable_kB=$MEM0 SwapFree_kB=$SWAP0 PSI_full_avg10=$PSI0 free_kB=$FREE0 scratch_kB=$SCR0 stamps=$ST0 HEAD=$HEAD effective_cap_kB=$CAP declared_peak_kB=$DECLARED_PEAK"
if [ "$MEM0" -lt "$MEM_GATE_KB" ] || [ "$FREE0" -lt "$FREE_GATE_KB" ] || awk "BEGIN{exit !($PSI0 >= 1.0)}"; then
  log "GATE-DEFER at start: mem=$MEM0 free=$FREE0 psi=$PSI0"; exit 3
fi

# ---------- launch ----------
cd "$B" || exit 2
setsid bitbake glib-2.0-native -c populate_sysroot >"$LOG" 2>&1 &
BPID=$!
START=$(date +%s)
PEAK=$SCR0
REASON=complete
trap 'kill -TERM -- -$BPID 2>/dev/null' EXIT
log "BEGIN r23 glib populate_sysroot $(date -u +%FT%TZ); bitbake_pgid=$BPID; log=$LOG; wall=${WALL}s; cap=${CAP}KiB"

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
log "END $(date -u +%FT%TZ) reason=$REASON bitbake_rc=$RC peak_scratch_kb=$PEAK end_scratch_kb=$SCR_END scratch0_kb=$SCR0 free_end_kb=$FREE_END stamps_start=$ST0 stamps_end=$ST_END elapsed_s=$((END-START)) cap_kb=$CAP"

# ---------- evidence ----------
log "LAST_TASK: $(grep -E '^NOTE: Running task|^Currently [0-9]+ running task' "$LOG" | tail -1)"
log "ERRORS: $(grep -cE '^ERROR:' "$LOG")"
grep -E '^ERROR:' "$LOG" | head -10 | tee -a "$SUMMARY"
GT=$T/work/x86_64-linux/glib-2.0-native/2.88.0
for task in install populate_sysroot; do
  f=$GT/temp/log.do_$task.*
  if ls $f >/dev/null 2>&1; then
    for lf in $f; do log "TASKLOG do_$task $(basename "$lf") sha256=$(sha256sum "$lf" | cut -d' ' -f1)"; done
  else
    log "TASKLOG do_$task MISSING"
  fi
done
for s in do_install do_populate_sysroot; do
  log "STAMP glib-2.0-native $s: $(find "$T/stamps" -path "*glib-2.0-native*" -name "*.$s.*" ! -name '*.sigdata.*' 2>/dev/null | head -1 | sed "s|$T/stamps/||")"
done
log "STAMP glib-2.0-native do_compile (must be unchanged): $(find "$T/stamps" -path "*glib-2.0-native*" -name '*.do_compile.*' ! -name '*.sigdata.*' 2>/dev/null | head -1 | sed "s|$T/stamps/||")"
SD=$GT/sysroot-destdir
if [ -d "$SD" ]; then
  MAN=$LOGDIR/sysroot-manifest-$STAMP.sha256
  find "$SD" -type f | sort | xargs -r sha256sum > "$MAN"
  log "SYSROOT-MANIFEST dir=$SD files=$(wc -l < "$MAN") sha256=$(sha256sum "$MAN" | cut -d' ' -f1) path=$MAN"
  log "SYSROOT-MANIFEST-HEAD:"; head -40 "$MAN" | tee -a "$SUMMARY"
  log "SYSROOT-GLIB-LIBS (sysroot-destdir):"
  find "$SD" \( -name 'libglib-2.0.so*' -o -name 'libgobject-2.0.so*' -o -name 'libgio-2.0.so*' -o -name 'libgmodule-2.0.so*' -o -name 'libgthread-2.0.so*' \) -type f -print0 | sort -z | xargs -0 -r sha256sum | tee -a "$SUMMARY"
else
  log "SYSROOT-DESTDIR MISSING $SD"
fi
NAT=$T/sysroots/x86_64-linux
log "NATIVE-SYSROOT-GLIB pkgconfig=$(ls $NAT/usr/lib/pkgconfig/glib-2.0.pc 2>/dev/null || echo MISSING) libs:"
find "$NAT" \( -name 'libglib-2.0.so*' -o -name 'libgobject-2.0.so*' -o -name 'libgio-2.0.so*' -o -name 'libgmodule-2.0.so*' -o -name 'libgthread-2.0.so*' \) -type f -print0 2>/dev/null | sort -z | xargs -0 -r sha256sum | tee -a "$SUMMARY"
log "BITBAKE_LOG $LOG sha256=$(sha256sum "$LOG" | cut -d' ' -f1)"
log "SUMMARY $SUMMARY sha256=$(sha256sum "$SUMMARY" 2>/dev/null | cut -d' ' -f1)"
exit 0
