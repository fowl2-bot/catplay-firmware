#!/bin/bash
# Restore mtd3, mtd4, mtd5, mtd1 from the phase2 backup, verify, and cold boot.
# Never writes or erases mtd0 or mtd2.
source "$(dirname "$0")/common.sh"
trap '' INT TERM HUP
die() { log "ROLLBACK_FAIL: $*"; exit 1; }
BK=$(cat "$EVID/backup-dir.txt") || die "no backup recorded"
(cd "$BK" && sha256sum -c SHA256SUMS >/dev/null) || die "backup verify failed"
verify_artifact
if ! require_flasher; then
  lsusb | grep -q '1f3a:efe8' || { serial cmd "$TTY" --timeout 5 REBOOT_FEL >/dev/null 2>&1; wait_usb '1f3a:efe8' 30; } || die "neither flasher nor FEL reachable; get the dongle into FEL and rerun"
  bash "$SCRIPT_DIR/phase0.sh" || die "flasher boot failed"
fi
set_host_ncm || die "host NCM setup failed"
serial sh "$TTY" --timeout 20 'ps' > "$EVID/rollback-ps.txt" 2>&1
! grep -q 'v851se_mtd_ubi_tool --write' "$EVID/rollback-ps.txt" || die "a writer is still active"
serial_sh_retry 20 'rm -f /tmp/fitImage /tmp/persist.ubi /tmp/uboot-proper-fit.itb /tmp/restore.bin' "$EVID/rollback-clear.txt" || die "clear tmp failed"
upload "$MTDTOOL" /tmp/v851se_mtd_ubi_tool 9311 || die "upload tool failed"
serial_sh_retry 20 'chmod 755 /tmp/v851se_mtd_ubi_tool' "$EVID/chmod-tool.txt" || die "chmod failed"
check() { # logfile blocks bad_skipped
  extract_json "$1" "$1.json" && python3 -c 'import json,sys
d=json.load(open(sys.argv[1]))
assert d["status"]=="ok" and d["dry_run"] is False and d["verify"]=="ok",d
assert (d["blocks_written"],d["bad_skipped"])==(int(sys.argv[2]),int(sys.argv[3])),d' "$1.json" "$2" "$3"
}
restore_small() { # mtd name size port
  local out="$EVID/rollback-$2.txt"
  upload "$BK/raw/mtd$1.$2.pass1.bin" /tmp/restore.bin "$4" || die "upload $2 failed"
  serial sh "$TTY" --timeout 300 "/tmp/v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd$1 --expect-name $2 --expect-size $3 --mode preserve --input /tmp/restore.bin" > "$out" 2>&1 || die "restore $2 failed"
  check "$out" $(($3/131072)) 0 || die "restore $2 verify failed"
  serial_sh_retry 20 'rm -f /tmp/restore.bin' "$EVID/rollback-clear.txt" || die "rm failed"
  log "restored mtd$1 $2"
}
restore_small 3 fit_a 16777216 9312
restore_small 4 fit_b 16777216 9313
# mtd5 is larger than tmpfs: stream 8 MiB slices; local blocks 676,677 are bad.
RAW5="$BK/raw/mtd5.persist.pass1.bin"
for k in $(seq 0 11); do
  off=$((k*8388608)); len=8388608; [ "$k" = 11 ] && len=3145728
  start=$((off/131072)); blocks=$((len/131072)); good=$blocks
  for b in 676 677; do if [ $b -ge $start ] && [ $b -lt $((start+blocks)) ]; then good=$((good-1)); fi; done
  out="$EVID/rollback-persist-$k.txt"; port=$((9400+k))
  serial sh "$TTY" --timeout 300 "busybox nc -l -s 10.42.0.2 -p $port | /tmp/v851se_mtd_ubi_tool --write-mtd --dev /dev/mtd5 --expect-name persist --expect-size 95420416 --mode preserve --input - --input-offset $off --input-size $len" > "$out" 2>&1 & spid=$!
  sleep 2
  dd if="$RAW5" bs=131072 skip=$start count=$blocks 2>/dev/null | timeout 300 nc -N 10.42.0.2 $port || die "persist slice $k send failed"
  wait $spid || die "persist slice $k failed"
  check "$out" $good 2 || die "persist slice $k verify failed"
  log "restored mtd5 slice $k"
done
restore_small 1 uboot 3145728 9314
serial_sh_retry 180 'sha256sum /dev/mtd0ro /dev/mtd1ro /dev/mtd2ro /dev/mtd3ro /dev/mtd4ro' "$EVID/rollback-hashes.txt" || die "hash read failed"
diff <(grep -E '^[0-9a-f]{64}' "$BK/metadata/pre-hashes.txt") <(grep -E '^[0-9a-f]{64}' "$EVID/rollback-hashes.txt") || die "restored hashes differ"
bash "$SCRIPT_DIR/coldboot.sh" || die "restored image did not cold boot"
log "ROLLBACK_OK"
