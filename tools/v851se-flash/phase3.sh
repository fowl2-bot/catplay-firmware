#!/bin/bash
# Preflight, dry-run, write and verify fit_a, fit_b, persist, uboot. A failure after
# the first write runs rollback.sh. Never writes or erases mtd0 or mtd2.
source "$(dirname "$0")/common.sh"
BK=$(cat "$EVID/backup-dir.txt") || die "run phase2 first"
writing=0
die() {
  log "FAIL: $*"
  if [ "$writing" = 1 ]; then
    writing=0; trap '' INT TERM HUP
    log "invoking rollback"
    bash "$SCRIPT_DIR/rollback.sh"; log "ROLLBACK_RC=$?"
    exit 90
  fi
  exit 1
}
trap 'die "signal"' INT TERM HUP
verify_artifact
(cd "$BK" && sha256sum -c SHA256SUMS) > "$EVID/06-backup-verify.txt" 2>&1 || die "backup verify failed"
plan_steps > "$EVID/06-plan-steps.txt" || die "plan check failed"
[ "$(wc -l < "$EVID/06-plan-steps.txt")" = 4 ] || die "expected four plan steps"
require_flasher || die "flasher not ready"
set_host_ncm || die "host NCM setup failed"
check_bad_blocks "$EVID/06-list-mtd" || die "STOP: live bad blocks differ from plan"
serial_sh_retry 120 'sha256sum /dev/mtd0ro /dev/mtd1ro /dev/mtd2ro /dev/mtd3ro /dev/mtd4ro' "$EVID/06-live-mtd-hashes-pre.txt" || die "pre hash read failed"
diff <(grep '/dev/mtd' "$BK/metadata/pre-hashes.txt" | grep -E '^[0-9a-f]{64}') <(grep -E '^[0-9a-f]{64}' "$EVID/06-live-mtd-hashes-pre.txt") || die "device changed since backup"
preflight='v851se_mtd_ubi_tool --preflight'
while read -r label mtd size input bytes ssha rsha blocks planned bad trailing; do
  preflight+=" --target /dev/mtd$mtd $label $size stream $input"
  serial_sh_retry 20 "sha256sum $input" "$EVID/06-input-$label.txt" && grep -q "$ssha  $input" "$EVID/06-input-$label.txt" || die "staged input mismatch $label"
done < "$EVID/06-plan-steps.txt"
[ "$preflight" = "$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["preflight_command"])' "$PLAN")" ] || die "preflight command differs from plan"
serial_sh_retry 60 "PATH=/tmp:\$PATH $preflight" "$EVID/06-preflight.txt" || die "preflight failed"
extract_json "$EVID/06-preflight.txt" "$EVID/06-preflight.json" && python3 -c 'import json,sys;d=json.load(open(sys.argv[1]));assert d["status"]=="ok" and d["mode"]=="preflight" and len(d["targets"])==4,d' "$EVID/06-preflight.json" || die "preflight invalid"
write_cmd() { echo "v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd$2 --expect-name $1 --expect-size $3 --input $4 --mode stream"; }
while read -r label mtd size input bytes ssha rsha blocks planned bad trailing <&3; do
  serial_sh_retry 60 "PATH=/tmp:\$PATH $(write_cmd "$label" "$mtd" "$size" "$input") --dry-run" "$EVID/06-dryrun-$label.txt" || die "dry-run $label failed"
  extract_json "$EVID/06-dryrun-$label.txt" "$EVID/06-dryrun-$label.json" || die "dry-run $label no JSON"
  python3 -c 'import json,sys
j=json.load(open(sys.argv[1])); want=tuple(map(int,sys.argv[2:]))
got=(j["bytes_planned"],j["blocks_planned"],j["bad_skipped"],j["trailing_erase_blocks"])
assert j["status"]=="ok" and j["dry_run"] is True and got==want,(got,want,j)' "$EVID/06-dryrun-$label.json" "$planned" "$blocks" "$bad" "$trailing" || die "dry-run $label unexpected"
done 3< "$EVID/06-plan-steps.txt"
log "preflight and four dry-runs PASS; writing"
while read -r label mtd size input bytes ssha rsha blocks planned bad trailing <&3; do
  case "$mtd" in 1|3|4|5) : ;; *) die "refusing mtd$mtd" ;; esac
  cmd=$(write_cmd "$label" "$mtd" "$size" "$input")
  writing=1
  log "WRITE $cmd"
  out=$(serial sh "$TTY" --timeout 300 "PATH=/tmp:\$PATH $cmd" 2>&1); rc=$?
  printf '%s\n' "$out" > "$EVID/07-write-$label.raw.txt"
  [ $rc -eq 0 ] || die "write $label harness rc=$rc"
  extract_json "$EVID/07-write-$label.raw.txt" "$EVID/07-write-$label.json" || die "write $label no JSON"
  python3 -c 'import json,sys
w=json.load(open(sys.argv[1])); mtd,planned,blocks,bad,trailing,bytes_=map(int,sys.argv[2:])
assert w["status"]=="ok" and w["dry_run"] is False and w["verify"]=="ok" and w["mtd"]==mtd,w
assert (w["bytes_written"],w["blocks_written"],w["bad_skipped"],w["trailing_erased"],w["input_size"])==(planned,blocks,bad,trailing,bytes_),w' "$EVID/07-write-$label.json" "$mtd" "$planned" "$blocks" "$bad" "$trailing" "$bytes" || die "write $label verification failed"
  log "write $label PASS"
done 3< "$EVID/06-plan-steps.txt"
# Readback over the planned blocks against expected_readback_sha256.
while read -r label mtd size input bytes ssha rsha blocks planned bad trailing <&3; do
  serial_sh_retry 180 "busybox dd if=/dev/mtd${mtd}ro bs=131072 count=$blocks 2>/dev/null | busybox sha256sum" "$EVID/08-readback-$label.txt" || die "readback $label failed"
  grep -q "^$rsha " "$EVID/08-readback-$label.txt" || die "readback $label mismatch"
  log "readback $label mtd$mtd blocks=$blocks sha256=$rsha OK"
done 3< "$EVID/06-plan-steps.txt"
check_bad_blocks "$EVID/08-list-mtd" || die "post-write inventory differs"
# Whole partitions: source padded with 0xff; mtd0/mtd2 unchanged.
python3 - "$ART/write-set" "$EVID/06-live-mtd-hashes-pre.txt" > "$EVID/08-expected-full.txt" <<'PY' || die "expected hash generation failed"
import hashlib,sys
ws=sys.argv[1]
pre={l.split()[1]:l.split()[0] for l in open(sys.argv[2]) if l.split()[1:] and l.split()[-1].startswith('/dev/mtd')}
def full(n,size):
    d=open(f'{ws}/{n}','rb').read(); return hashlib.sha256(d+b'\xff'*(size-len(d))).hexdigest()
fit=full('fitImage',16777216)
for dev,h in [('mtd0ro',pre['/dev/mtd0ro']),('mtd1ro',full('uboot-proper-fit.itb',3145728)),('mtd2ro',pre['/dev/mtd2ro']),('mtd3ro',fit),('mtd4ro',fit)]:
    print(f'{h}  /dev/{dev}')
PY
serial_sh_retry 180 'sha256sum /dev/mtd0ro /dev/mtd1ro /dev/mtd2ro /dev/mtd3ro /dev/mtd4ro' "$EVID/08-post-mtd0-4-hashes.txt" || die "post hash read failed"
diff "$EVID/08-expected-full.txt" <(grep -E '^[0-9a-f]{64}' "$EVID/08-post-mtd0-4-hashes.txt") || die "post full partition hashes differ"
# mtd5 good blocks after the data must be erased (bad blocks 676,677 excluded).
for spec in "16 660" "678 50"; do
  set -- $spec
  want=$(python3 -c 'import hashlib,sys;print(hashlib.sha256(b"\xff"*(int(sys.argv[1])*131072)).hexdigest())' "$2")
  serial_sh_retry 180 "busybox dd if=/dev/mtd5ro bs=131072 skip=$1 count=$2 2>/dev/null | busybox sha256sum" "$EVID/08-mtd5-tail-$1.txt" || die "mtd5 tail read failed"
  grep -q "^$want " "$EVID/08-mtd5-tail-$1.txt" || die "mtd5 tail not erased at $1"
done
writing=0
log "PHASE3_WRITE_DONE mtd0/mtd2 unchanged"
