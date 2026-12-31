#!/bin/bash
# From FEL: boot the RAM flasher, upload the MTD tool, require the planned bad blocks. No NAND writes.
source "$(dirname "$0")/common.sh"
verify_artifact
lsusb | grep -q '1f3a:efe8' || die "FEL 1f3a:efe8 not present"
sudo -n "$TOOL" flasher-boot "$XFEL" "$ART/flasher/helper-spl.bin" "$RAM_UBOOT" "$ART/flasher/stage-n1-ram-flasher.fit" "$EVID/launch" > "$EVID/02-flasher-boot.log" 2>&1; rc=$?
sudo -n chown -R "$(id -u):$(id -g)" "$EVID"
[ $rc = 0 ] || die "flasher-boot failed (see 02-flasher-boot.log)"
grep -q 'FLASHER_BOOT_DISPATCHED' "$EVID/02-flasher-boot.log" && grep -q 'READBACK_OK' "$EVID/02-flasher-boot.log" || die "flasher dispatch/readback missing"
require_flasher || die "flasher not ready"
set_host_ncm || die "host NCM setup failed"
upload "$MTDTOOL" /tmp/v851se_mtd_ubi_tool 9101 || die "upload mtd tool failed"
serial_sh_retry 20 'chmod 755 /tmp/v851se_mtd_ubi_tool' "$EVID/chmod-tool.txt" || die "chmod failed"
check_bad_blocks "$EVID/04-list-mtd" || die "STOP: live bad blocks differ from plan"
log "PHASE0_DONE"
