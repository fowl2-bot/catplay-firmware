#!/bin/bash
# Phase 2B WSL runner: read-only SPI-NAND identity cross-check, WDT-in-FEL
# proof, RTC GP3 retention across reset, and FEL WDT disarm hold.
#
# Runs as: wsl.exe -d Ubuntu-20.04 -u root -- bash \
#     /mnt/c/ProgramData/CatPlay/phase2-ro/phase2b-wsl.sh
#
# Safety rules baked in:
# - No xfel spinand command and no raw 0xff / 0x1f SPI opcodes; the FEL-mode
#   SPI-NAND cross-check uses only the bundled spinand-reader probe payload.
# - The only WDT register write is the MODE stop word 0x16aa0000 issued by
#   the audited fel-catch-disarm.sh after probe dispatch.
set -euo pipefail
export LC_ALL=C
umask 077

stage=${CATPLAY_PHASE2_STAGE:-/mnt/c/ProgramData/CatPlay/phase2-ro}
splfel_dir=${CATPLAY_PHASE2_SPLFEL_DIR:-$stage/spl-fel-window}
spinand_dir=${CATPLAY_PHASE2_SPINAND_DIR:-$stage/spinand-reader}

if [[ ! -d "$stage" ]]; then
    printf 'PHASE2B_ABORT reason=stage_dir_missing:%s\n' "$stage" >&2
    exit 9
fi
log="$stage/phase2b-wsl.log"
exec > "$log" 2>&1

expected_probe_bin_sha=bec7abd722c6bef701857ad56f93839670ff506288b6d1cb39f3fb5c48ef697a
expected_probe_entry_sha=8d903b906c665dd23628ad7980005bafd722b94bece02c6ea9242578aae2822d
expected_spinand_sha=7d485acceeed69c918ec508a890f2542eb97383b5acda35c5f48f703d6e6d313
expected_rdid_dummy0=cd7171cd
expected_rdid_no_dummy=ffcd7171
expected_feat_a0=0x00
expected_feat_b0=0x10
gp2_addr=0x07090108
gp2_fel_magic=0x5aa5a55a
gp3_addr=0x0709010c
gp3_marker=0x43504635
probe_bin="$splfel_dir/out/sunxi-spl-wdt-fel-probe.bin"

tag() { printf '%s\n' "$*"; }
sha_of() { sha256sum -- "$1" | awk '{print $1}'; }

emit_verdict() {
    python3 "$stage/parse_phase2_results.py" phase2b --log "$log" \
        --out "$stage/phase2b-verdict.json" || true
}
abort() {
    tag "PHASE2B_ABORT reason=$1"
    emit_verdict
    exit 9
}

norm_hex() {
    local v=${1:-}
    if [[ "$v" =~ ^0x[0-9a-fA-F]{1,8}$ ]]; then
        printf '0x%08x\n' "$(( v ))"
    else
        printf 'bad\n'
        return 1
    fi
}

read_hex_retry() {
    local addr=$1 i out
    for ((i = 0; i < 6; i++)); do
        out=
        out=$(timeout 5s xfel read32 "$addr" 2>/dev/null |
              tr -d '\r\n[:space:]' | tr '[:upper:]' '[:lower:]') || true
        if [[ -n "${out:-}" && "${out:-}" =~ ^0x[0-9a-f]{1,8}$ ]]; then
            printf '%s\n' "$out"
            return 0
        fi
        sleep 1
    done
    return 1
}

wait_fel() {
    local tries=$1 i devices
    for ((i = 0; i < tries * 2; i++)); do
        devices=
        devices=$(timeout 0.5s lsusb -d 1f3a:efe8) || devices=
        if [[ -n "$devices" && "$devices" != *$'\n'* ]]; then
            return 0
        fi
        sleep 0.5
    done
    return 1
}

clear_gp3() {
    # Clear the window marker before each trial so a post-trial marker proves
    # the probe of THIS trial ran and the marker survived the actual reset.
    local trial=$1 v norm i
    timeout 5s xfel write32 "$gp3_addr" 0x00000000 || true
    for ((i = 0; i < 10; i++)); do
        v=
        if v=$(read_hex_retry "$gp3_addr"); then
            norm=$(norm_hex "$v") || norm=bad
            if [[ "$norm" == "0x00000000" ]]; then
                tag "PHASE2B_GP3_CLEARED ok=1 trial=$trial"
                return 0
            fi
        fi
        sleep 0.5
    done
    tag "PHASE2B_GP3_CLEARED ok=0 trial=$trial"
    return 1
}

arm_gp2_reentry() {
    # Arm RTC GP2 with FEL magic so warm WDT reset returns to FEL
    # instead of booting stock Boot0 from NAND.
    local trial=$1 v norm i
    timeout 5s xfel write32 "$gp2_addr" "$gp2_fel_magic" || true
    for ((i = 0; i < 10; i++)); do
        v=
        if v=$(read_hex_retry "$gp2_addr"); then
            norm=$(norm_hex "$v") || norm=bad
            if [[ "$norm" == "$gp2_fel_magic" ]]; then
                tag "PHASE2B_GP2_ARMED ok=1 trial=$trial"
                return 0
            fi
        fi
        sleep 0.5
    done
    tag "PHASE2B_GP2_ARMED ok=0 trial=$trial"
    return 1
}

run_probe() {
    # $1 extra arg, $2 label, $3 detail log name
    local extra=$1 label=$2 detail=$3 rc=0 exec_rc transitions times
    bash "$splfel_dir/probe-brom-and-wdt.sh" --skip-brom-dump ${extra:+"$extra"} > "$stage/$detail" 2>&1 || rc=$?
    cat "$stage/$detail"
    exec_rc=$(sed -n 's/^Probe .*xfel exec status \([0-9]\{1,\}\), initial USB.*/\1/p' \
        "$stage/$detail" | head -n 1)
    [[ -n "${exec_rc:-}" ]] || exec_rc=-1
    transitions=$(grep -cE '^[0-9]+\.[0-9][0-9] s ' "$stage/$detail") || transitions=0
    times=$(awk '/^[0-9]+\.[0-9][0-9] s / { printf "%s%s", sep, $1; sep = "," }' "$stage/$detail")
    tag "PHASE2B_PROBE_$label rc=$rc exec_rc=$exec_rc transitions=$transitions transition_times=${times:-none}"
}

gp3_after_probe() {
    # Wait for FEL to reappear, then check that the freshly written marker
    # survived the reset (fel_wait=1 means WSL regained FEL passthrough).
    local label=$1 v= gp2_v= fw=0 norm=bad gp2_norm=none
    if wait_fel 60; then
        if gp2_v=$(read_hex_retry "$gp2_addr"); then
            gp2_norm=$(norm_hex "$gp2_v") || gp2_norm=bad
        fi
        if v=$(read_hex_retry "$gp3_addr"); then
            fw=1
            norm=$(norm_hex "$v") || norm=bad
        fi
    fi
    tag "PHASE2B_GP2_AFTER_$label value=$gp2_norm fel_wait=$fw"
    local ret=0
    if [[ "$fw" == 1 && "$norm" == "$gp3_marker" ]]; then ret=1; fi
    tag "PHASE2B_GP3_AFTER_$label value=${v:-none} retained=$ret fel_wait=$fw"
}

# --- 0. Stage sanity and pinned hashes.
tag 'PHASE2B_START phase=2b'
for f in "$splfel_dir/probe-brom-and-wdt.sh" "$splfel_dir/fel-catch-disarm.sh" \
         "$probe_bin" \
         "$splfel_dir/out/sunxi-spl-wdt-fel-probe-entry-0x20.bin" \
         "$splfel_dir/out/SHA256SUMS" \
         "$spinand_dir/fel_spinand_probe_xfel.py" \
         "$spinand_dir/out/fel_spinand_probe_sram.bin" \
         "$stage/parse_phase2_results.py"; do
    test -s "$f" || abort "missing_staged_file:$f"
done
[[ "$(sha_of "$probe_bin")" == "$expected_probe_bin_sha" ]] ||
    abort 'probe_bin_hash_mismatch'
[[ "$(sha_of "$splfel_dir/out/sunxi-spl-wdt-fel-probe-entry-0x20.bin")" == "$expected_probe_entry_sha" ]] ||
    abort 'probe_entry_hash_mismatch'
[[ "$(sha_of "$spinand_dir/out/fel_spinand_probe_sram.bin")" == "$expected_spinand_sha" ]] ||
    abort 'spinand_payload_hash_mismatch'
tag 'PHASE2B_STAGE_OK ok=1'

# --- 1. FEL presence and ROM version.
wait_fel 30 || abort 'no_fel_device'
version=
version=$(timeout 5s xfel version | tr -d '\r\n') || true
[[ "${version:-}" == AWUSBFEX\ ID=0x00188600\(* ]] || abort "unexpected_rom_version:${version:-none}"
tag 'PHASE2B_XFEL_VERSION_OK ok=1'

# Bulk ROM reads can stall FEL. Keep them out of the live recovery proof.
tag 'PHASE2B_BROM_DUMP_SKIPPED reason=independent_diagnostic'

# --- 2. RTC GP3 baseline, then the read-only FEL SPI-NAND identity probe.
gp3_initial=$(read_hex_retry "$gp3_addr") || abort 'gp3_initial_read_failed'
tag "PHASE2B_GP3_INITIAL value=$gp3_initial"

spinand_json=
if ! spinand_json=$(timeout 180s python3 "$spinand_dir/fel_spinand_probe_xfel.py"); then
    abort 'spinand_probe_failed'
fi
printf '%s\n' "$spinand_json"
spinand_check=
spinand_check=$(printf '%s\n' "$spinand_json" | python3 -c '
import json, sys
r = json.load(sys.stdin)
if int(r.get("status", 1)) != 0:
    print("status=%d" % int(r["status"]))
else:
    print("status=0 rdid_no_dummy=%s rdid_dummy0=%s feat_a0=0x%02x feat_b0=0x%02x feat_c0=0x%02x feat_d0=0x%02x" % (
        r["rdid_no_dummy"], r.get("rdid_dummy0", "none"),
        r["feat_a0"], r["feat_b0"], r["feat_c0"], r["feat_d0"]))
') || spinand_check='status=-1'
tag "PHASE2B_SPINAND_PROBE $spinand_check"
if [[ "$spinand_check" != *"status=0"* ||
      "$spinand_check" != *"rdid_dummy0=$expected_rdid_dummy0"* ||
      "$spinand_check" != *"rdid_no_dummy=$expected_rdid_no_dummy"* ||
      "$spinand_check" != *"feat_a0=$expected_feat_a0"* ||
      "$spinand_check" != *"feat_b0=$expected_feat_b0"* ]]; then
    tag 'PHASE2B_SPINAND_PROBE_MISMATCH ok=0'
    abort 'spinand_probe_mismatch'
fi
tag 'PHASE2B_SPINAND_PROBE_OK ok=1'

# --- 3. Default WDT probe (no disarm): expect a USB transition near the
# six-second timeout and a fresh GP3 marker across the reset.
wait_fel 30 || abort 'no_fel_before_default_probe'
clear_gp3 default || abort 'gp3_clear_default_failed'
arm_gp2_reentry default || abort 'gp2_arm_default_failed'
run_probe '' DEFAULT phase2b-probe-default.detail.log
gp3_after_probe DEFAULT

# --- 4. Entry-0x20 probe: fresh ROM entry, the path the timed FEL window
# would actually take from the SPL.
wait_fel 30 || abort 'no_fel_before_entry_probe'
clear_gp3 entry_0x20 || abort 'gp3_clear_entry_failed'
arm_gp2_reentry entry_0x20 || abort 'gp2_arm_entry_failed'
run_probe --entry-0x20 ENTRY_0X20 phase2b-probe-entry-0x20.detail.log
gp3_after_probe ENTRY_0X20

# --- 5. Disarm trial: re-run the default probe and issue the MODE stop word
# through FEL after dispatch, then hold past the maximum WDT window.
wait_fel 60 || abort 'no_fel_for_disarm'
clear_gp3 disarm || abort 'gp3_clear_disarm_failed'
arm_gp2_reentry disarm || abort 'gp2_arm_disarm_failed'
usb_before=
usb_before=$(timeout 0.5s lsusb -d 1f3a:efe8) || usb_before=
if [[ -z "$usb_before" || "$usb_before" == *$'\n'* ]]; then
    abort 'disarm_no_unique_fel'
fi
timeout 15s xfel write 0x28000 "$probe_bin" || abort 'disarm_write_failed'
disarm_exec_rc=0
timeout 10s xfel exec 0x28000 || disarm_exec_rc=$?
disarm_log="$stage/phase2b-disarm.detail.log"
disarm_rc=0
bash "$splfel_dir/fel-catch-disarm.sh" > "$disarm_log" 2>&1 || disarm_rc=$?
cat "$disarm_log"
usb_after=
usb_after=$(timeout 0.5s lsusb -d 1f3a:efe8) || usb_after=
disarm_identity=0
if [[ -n "$usb_before" && "$usb_before" == "$usb_after" ]]; then disarm_identity=1; fi
disarm_mode=$(sed -n 's/^WDT_MODE=\(0x[0-9a-f][0-9a-f]*\).*/\1/p' "$disarm_log" | head -n 1)
tag "PHASE2B_DISARM_TRIAL rc=$disarm_rc exec_rc=$disarm_exec_rc mode=${disarm_mode:-none} usb_identity_match=$disarm_identity"

# --- 6. Final state.
gp2_final=none
if v=$(read_hex_retry "$gp2_addr"); then
    gp2_final=$(norm_hex "$v") || gp2_final=none
fi
tag "PHASE2B_GP2_FINAL value=$gp2_final"
timeout 5s xfel write32 "$gp2_addr" 0x00000000 || true
gp3_final=none
if v=$(read_hex_retry "$gp3_addr"); then
    gp3_final=$(norm_hex "$v") || gp3_final=none
fi
tag "PHASE2B_GP3_FINAL value=$gp3_final"
if wait_fel 30; then
    final_version=
    final_version=$(timeout 5s xfel version | tr -d '\r\n') || true
    if [[ "${final_version:-}" == AWUSBFEX\ ID=0x00188600\(* ]]; then
        tag 'PHASE2B_FEL_ALIVE_FINAL ok=1'
    else
        tag 'PHASE2B_FEL_ALIVE_FINAL ok=0'
    fi
else
    tag 'PHASE2B_FEL_ALIVE_FINAL ok=0'
fi

tag 'PHASE2B_DONE'
emit_verdict
exit 0
