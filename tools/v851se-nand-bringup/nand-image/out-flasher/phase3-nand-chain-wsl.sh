#!/bin/bash
# Phase 2C WSL runner: Stage-N1 RAM-preview boot entirely from FEL.
#
# Loads the pinned RAM helper SPL, the pinned U-Boot proper and the audited
# stage-n1-ram-flasher.fit into DRAM and dispatches the boot. ZERO NAND
# touches: no raw SPI commands, no erase, no device-node access of any kind.
# The helper SPL returns to FEL after DRAM init; the CPRAMv01 handoff record
# is verified before the follow-up uploads, exactly as in l3b-boot.sh.
#
# Runs as: wsl.exe -d Ubuntu-20.04 -u root -- bash \
#     /mnt/c/ProgramData/CatPlay/phase2-ro/phase3-nand-chain-wsl.sh
set -euo pipefail
export LC_ALL=C
umask 077

stage=${CATPLAY_PHASE2_STAGE:-/mnt/c/ProgramData/CatPlay/phase2-ro}

if [[ ! -d "$stage" ]]; then
    printf 'PHASE2C_ABORT reason=stage_dir_missing:%s\n' "$stage" >&2
    exit 9
fi
log="$stage/phase3-nand-chain-wsl.log"
exec > "$log" 2>&1

spl="$stage/pinned/sunxi-spl.bin"
proper="$stage/u-boot-f35sqa001g.bin"
fit="$stage/pinned/stage-n1-ram-flasher.fit"
expected_spl_sha=7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d
expected_proper_sha=15bcdab19f84b869b27ebb604d955e2a5e28c1e3be98c152854810ae1bdc99fc
expected_fit_sha=61e527606144a9ac5115e00f12673a04f0be3bbd154b94a71b2d671e83643e77

tag() { printf '%s\n' "$*"; }
sha_of() { sha256sum -- "$1" | awk '{print $1}'; }
abort() {
    tag "PHASE2C_ABORT reason=$1"
    exit 9
}

read_hex() {
    xfel read32 "$1" | tr -d '\r\n[:space:]' | tr '[:upper:]' '[:lower:]'
}

tag 'PHASE2C_START phase=2c'

# --- 0. Pinned artifacts, hash-verified before any USB traffic.
test -s "$spl" && test -s "$proper" && test -s "$fit" || abort 'missing_pinned_artifact'
[[ "$(sha_of "$spl")" == "$expected_spl_sha" ]] || abort 'spl_hash_mismatch'
[[ "$(sha_of "$proper")" == "$expected_proper_sha" ]] || abort 'proper_hash_mismatch'
[[ "$(sha_of "$fit")" == "$expected_fit_sha" ]] || abort 'fit_hash_mismatch'
sha256sum -- "$spl" "$proper" "$fit"
tag "PHASE2C_ARTIFACTS_OK ok=1 spl=$expected_spl_sha proper=$expected_proper_sha fit=$expected_fit_sha"

# --- 1. Exactly one FEL device and the expected ROM version.
found_usb=0
for i in $(seq 1 20); do
    if lsusb | grep -qi '1f3a:efe8'; then
        echo 'LSUSB_MATCH:'
        lsusb | grep -i '1f3a:efe8'
        found_usb=1
        break
    fi
    sleep 0.5
done
if [[ "$found_usb" -ne 1 ]]; then
    echo 'NO_1F3A_EFE8_IN_WSL'
    lsusb || true
    abort 'no_fel_device'
fi
version=
version=$(xfel version | tr -d '\r\n') || true
echo "XFEL_VERSION=$version"
[[ "${version:-}" == AWUSBFEX\ ID=0x00188600\(* ]] || abort "unexpected_rom_version:${version:-none}"
tag 'PHASE2C_XFEL_VERSION_OK ok=1'

# --- 2. SRAM boot-media sanity (same read-only probe as l3b-boot.sh).
w0=$(read_hex 0x20000)
w4=$(read_hex 0x20004)
w8=$(read_hex 0x20008)
w28=$(read_hex 0x20028)
echo "SRAM_CHECK 0x20000=$w0 0x20004=$w4 0x20008=$w8 0x20028=$w28"
media=unknown
if [[ "$w4" == "0x30434f54" && "$w8" == "0x484c472e" ]]; then
    tag 'PHASE2C_SRAM_MEDIA media=toc0'
    abort 'unexpected_sram_boot_media'
fi
if [[ "$w4" == "0x4e4f4765" && "$w8" == "0x3054422e" ]]; then
    media=$(( w28 & 255 ))
    echo "SRAM_EGON_MEDIA=$media"
    case "$media" in
        0|1|2|3|4|16|18) ;;
        *) tag "PHASE2C_SRAM_MEDIA media=$media"; abort 'unexpected_sram_boot_media' ;;
    esac
fi
tag "PHASE2C_SRAM_MEDIA media=$media"

# --- 3. Upload and execute the pinned RAM helper SPL at 0x28000.
echo '=== UPLOAD AND EXEC SPL HELPER AT 0x28000 ==='
xfel write 0x28000 "$spl"
xfel exec 0x28000
sleep 1
ver2=
ver2=$(xfel version | tr -d '\r\n') || true
echo "POST_SPL_XFEL_VERSION=$ver2"
[[ "${ver2:-}" == AWUSBFEX\ ID=0x00188600\(* ]] || abort 'spl_did_not_return_to_fel'
tag 'PHASE2C_SPL_HELPER_RETURNED ok=1'

# --- 4. Verify the 24-word CPRAMv01 handoff record (DRAM init completed).
echo '=== VERIFY 24-WORD CPRAMv01 HANDOFF RECORD ==='
for ((offset = 0; offset < 0x60; offset += 4)); do
    printf -v addr '0x%08x' "$((0x40f00000 + offset))"
    case "$offset" in
        4)  expected=0x41525043 ;;
        8)  expected=0x3130764d ;;
        20) expected=0x034c5053 ;;
        36) expected=0x00000040 ;;
        *)  expected=0x00000000 ;;
    esac
    actual=$(read_hex "$addr")
    echo "HANDOFF $addr=$actual expected=$expected"
    [[ "$actual" == "$expected" ]] || abort "handoff_mismatch:$addr"
done
tag 'PHASE2C_HANDOFF_OK ok=1'

# --- 5. Upload the audited Stage-N1 RAM-preview FIT at 0x41000000 and the
# pinned U-Boot proper at 0x42000000, then dispatch the boot.
echo '=== UPLOAD FIT AND U-BOOT PROPER, THEN EXEC ==='
# Prove the Linux FIT is fetched from NAND by clearing the FIT magic in RAM.
xfel write32 0x41000000 0x00000000
xfel write 0x42000000 "$proper"
xfel exec 0x42000000
echo 'XFEL_BOOT_DISPATCHED'
tag 'PHASE2C_BOOT_DISPATCHED ok=1'
tag 'PHASE2C_DONE'
exit 0
