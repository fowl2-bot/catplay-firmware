#!/bin/bash
# Stage the write-set in the flasher's tmpfs. No NAND writes.
source "$(dirname "$0")/common.sh"
verify_artifact
require_flasher || die "flasher not ready"
set_host_ncm || die "host NCM setup failed"
upload "$ART/write-set/fitImage" /tmp/fitImage 9102 || die "upload fitImage failed"
upload "$ART/write-set/persist.ubi" /tmp/persist.ubi 9103 || die "upload persist failed"
upload "$ART/write-set/uboot-proper-fit.itb" /tmp/uboot-proper-fit.itb 9104 || die "upload uboot failed"
log "UPLOAD_WRITE_SET_OK"
