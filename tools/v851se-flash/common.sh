# Shared settings and serial helpers. Source after exporting ART, ART_SUMS_SHA, EVID.
set -uo pipefail
: "${ART:?artifact directory}" "${ART_SUMS_SHA:?approved sha256 of ART/SHA256SUMS}" "${EVID:?evidence directory}"
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TOOL=$ART/tools/v851se-usb-ram-test
MTDTOOL=$ART/tools/v851se_mtd_ubi_tool
PLAN=$ART/flash-plan.json
XFEL=${XFEL:-/home/fowl/cedrus-835-compile/xfel-pinned/xfel}
XFEL_SHA=bfd0b9ba29dff879695223dd38a19afec0cb5ad0c051d67efc5f9db23669bd12
# flasher-boot only accepts this RAM-only U-Boot (hash pinned inside the tool). An artifact's
# own proof/u-boot-proper.bin may differ, so it is not used to start the RAM flasher.
RAM_UBOOT=${RAM_UBOOT:-/home/fowl/v851se-991-build/artifacts/991-961942f3dc2554c68a6da0203effb3d05d3e61a5/proof/u-boot-proper.bin}
RAM_UBOOT_SHA=7cde14ea4d130cc5d16669bd3d9feae473710665121c8a6c188f064cdc7263f1
TTY=${TTY:-/dev/ttyACM0}
NCM=${NCM:-enx0256851e0001}
DONGLE=${DONGLE:-192.168.50.2}
HTTP_PORT=${HTTP_PORT:-8080}
BACKUP_ROOT=${BACKUP_ROOT:-/archive/991-jlap}
# The dongle regenerates its SSH host key on boot, so never pin it in known_hosts.
DSSH=(ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=3 -o ServerAliveCountMax=3 -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no -o LogLevel=ERROR "root@$DONGLE")
log() { echo "[$(date -u +%FT%TZ)] $*" | tee -a "$EVID/run.log"; }
die() { log "FAIL: $*"; exit 1; }
sha() { sha256sum "$1" | cut -d' ' -f1; }
serial() { sudo -n "$TOOL" "$@"; }
verify_artifact() {
  [ "$(sha "$ART/SHA256SUMS")" = "$ART_SUMS_SHA" ] || die "artifact SHA256SUMS is not the approved one"
  (cd "$ART" && sha256sum -c SHA256SUMS >/dev/null) || die "artifact verify failed"
  [ "$(sha "$XFEL")" = "$XFEL_SHA" ] || die "xfel hash mismatch"
  [ "$(sha "$RAM_UBOOT")" = "$RAM_UBOOT_SHA" ] || die "RAM U-Boot hash mismatch"
}
serial_cmd_retry() {
  local cmd="$1" outfile="$2" tries="${3:-8}" i out rc
  for i in $(seq 1 "$tries"); do
    out=$(serial cmd "$TTY" --timeout 5 "$cmd" 2>&1); rc=$?
    printf '%s\n' "$out" > "$outfile"
    if [ $rc -eq 0 ] && ! printf '%s\n' "$out" | grep -q 'ERR '; then return 0; fi
    sleep 1
  done
  return 1
}
serial_sh_retry() {
  local timeout="$1" cmd="$2" outfile="$3" tries="${4:-6}" i out rc
  for i in $(seq 1 "$tries"); do
    out=$(serial sh "$TTY" --timeout "$timeout" "$cmd" 2>&1); rc=$?
    printf '%s\n' "$out" > "$outfile"
    if [ $rc -eq 0 ] && ! printf '%s\n' "$out" | grep -q '^\[harness\] target error: ERR ' && ! printf '%s\n' "$out" | grep -q '^ERR '; then return 0; fi
    sleep 1
  done
  return 1
}
extract_json() {
  python3 - "$1" "$2" <<'PY'
import sys
raw=open(sys.argv[1]).read(); s=raw.find('{"')
e=raw.rfind('}')
if s<0 or e<s: sys.exit(2)
open(sys.argv[2],'w').write(raw[s:e+1]+'\n')
PY
}
flasher_ping() { serial cmd "$TTY" --timeout 5 PING 2>&1 | grep -q 'PONG catplay-v851se-ram-diag ncm=1'; }
# RAM flasher alive, NCM up, not zero_nand, and no UBI mounted.
require_flasher() {
  local i ok=0
  for i in $(seq 1 90); do if [ -e "$TTY" ] && flasher_ping; then ok=1; break; fi; sleep 1; done
  [ "$ok" = 1 ] || return 1
  sleep 3
  serial_cmd_retry STATUS "$EVID/flasher-status.txt" || return 1
  grep -q 'zero_nand=0' "$EVID/flasher-status.txt" && grep -q 'ncm=1' "$EVID/flasher-status.txt" || return 1
  serial_sh_retry 30 'cat /proc/mounts; echo ====MTD; cat /proc/mtd' "$EVID/flasher-env.txt" || return 1
  ! sed '/====MTD/,$d' "$EVID/flasher-env.txt" | grep -Eqi 'ubi|/mnt/persist' || return 1
  grep -q 'mtd5: 05b00000 00020000 "persist"' "$EVID/flasher-env.txt"
}
set_host_ncm() {
  sudo -n ip addr flush dev "$NCM" && sudo -n ip addr add 10.42.0.1/24 dev "$NCM" && sudo -n ip link set "$NCM" up || return 1
  sleep 2
  ping -c1 -W2 10.42.0.2 >/dev/null
}
upload() { # src dst port
  local src="$1" dst="$2" port="$3" want logf attempt nrc srcrc spid
  want=$(sha "$src"); logf="$EVID/upload-$(basename "$dst").log"
  for attempt in 1 2 3 4 5 6; do
    serial sh "$TTY" --timeout 180 "busybox nc -l -s 10.42.0.2 -p $port > $dst; echo UPLOAD_DONE rc=\$?" > "$logf" 2>&1 &
    spid=$!
    sleep 2
    if ! kill -0 "$spid" 2>/dev/null; then wait "$spid"; sleep 3; continue; fi
    timeout 180 nc -N 10.42.0.2 "$port" < "$src"; nrc=$?
    wait "$spid"; srcrc=$?
    log "upload $dst attempt=$attempt nc=$nrc serial=$srcrc"
    if [ "$nrc" -eq 0 ] && [ "$srcrc" -eq 0 ] && grep -q 'UPLOAD_DONE rc=0' "$logf"; then
      serial_sh_retry 20 "sha256sum $dst" "$logf.verify" && grep -q "$want  $dst" "$logf.verify" && return 0
    fi
    sleep 1
  done
  return 1
}
wait_usb() { # usb-id seconds
  local i
  for i in $(seq 1 "$2"); do lsusb | grep -q "$1" && return 0; sleep 1; done
  return 1
}
# Plan steps as: label mtd size input source_bytes source_sha readback_sha blocks planned_bytes bad_skipped trailing
plan_steps() {
  python3 - "$PLAN" <<'PY'
import json,sys
p=json.load(open(sys.argv[1]))
assert p['ok'] is True and p['bad_blocks']==[972,973], p.get('bad_blocks')
assert [(s['label'],s['mtd']) for s in p['steps']]==[('fit_a',3),('fit_b',4),('persist',5),('uboot',1)]
for s in p['steps']:
    assert s['mode']=='stream' and s['expect_name']==s['label']
    bad=2 if s['label']=='persist' else 0
    n=s['source_bytes']
    print(s['label'],s['mtd'],s['size'],s['input'],n,s['source_sha256'],s['expected_readback_sha256'],
          s['blocks_needed'],(n+2047)//2048*2048,bad,s['size']//131072-bad-s['blocks_needed'])
PY
}
PERSIST_BAD="676 677" # mtd5-local; check_bad_blocks pins the same
# Persist restore slice k (0-11): offset length first_block blocks, then what the tool
# must report. blocks_written excludes the bad blocks inside the slice; bad_skipped
# is every bad block in the partition, whichever slice is being written.
persist_slice() { # k [bad blocks...]
  local k=$1 off len=8388608 start blocks written total=0 b
  shift
  off=$((k*8388608)); [ "$k" = 11 ] && len=3145728
  start=$((off/131072)); blocks=$((len/131072)); written=$blocks
  for b in "$@"; do
    total=$((total+1))
    if [ "$b" -ge "$start" ] && [ "$b" -lt $((start+blocks)) ]; then written=$((written-1)); fi
  done
  echo "$off $len $start $blocks $written $total"
}
# Only mtd5 may have bad blocks: local 676,677 = global 972,973.
check_bad_blocks() {
  serial_sh_retry 30 '/tmp/v851se_mtd_ubi_tool --list-mtd' "$1.txt" || return 1
  extract_json "$1.txt" "$1.json" || return 1
  python3 - "$1.json" <<'PY'
import json,sys
d=json.load(open(sys.argv[1]))['mtds']
exp=[(0,'boot0',1048576,0,[]),(1,'uboot',3145728,1048576,[]),(2,'secure_storage',1048576,4194304,[]),
     (3,'fit_a',16777216,5242880,[]),(4,'fit_b',16777216,22020096,[]),(5,'persist',95420416,38797312,[676,677])]
got=[(m['index'],m['name'],m['size'],m['offset'],m['bad_blocks']) for m in d]
assert got==exp, got
print('INVENTORY_OK')
PY
}
