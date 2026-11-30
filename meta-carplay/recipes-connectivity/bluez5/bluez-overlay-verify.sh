#!/bin/sh

set -eu

OVERLAY_DIR="${BLUEZ_OVERLAY_DIR:-$(dirname "$0")}"
RECEIPT_DIR="${BLUEZ_OVERLAY_RECEIPT_DIR:-/var/lib/bluez-overlay}"
RECEIPT_FILE="${BLUEZ_OVERLAY_RECEIPT_FILE:-${RECEIPT_DIR}/verify-receipt.json}"
SHA256SUMS_FILE="${BLUEZ_OVERLAY_SHA256SUMS:-${OVERLAY_DIR}/SHA256SUMS}"
EXPECTED_USER="${BLUEZ_EXPECTED_USER:-bluetooth}"
EXPECTED_GROUP="${BLUEZ_EXPECTED_GROUP:-bluetooth}"
EXPECTED_UID="${BLUEZ_EXPECTED_UID:-}"
EXPECTED_GID="${BLUEZ_EXPECTED_GID:-}"
PASSWD_FILE="${BLUEZ_PASSWD_FILE:-/etc/passwd}"
GROUP_FILE="${BLUEZ_GROUP_FILE:-/etc/group}"

log() {
    printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || date)" "$*" >&2
}

json_escape() {
    printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'
}

sha256_file() {
    file="$1"
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum -- "$file" | awk '{print $1}'
        return 0
    fi
    if command -v openssl >/dev/null 2>&1; then
        openssl dgst -sha256 -- "$file" | awk '{print $NF}'
        return 0
    fi
    if command -v python3 >/dev/null 2>&1; then
        python3 - "$file" <<'PY'
import hashlib, sys
p = sys.argv[1]
h = hashlib.sha256()
with open(p, 'rb') as f:
    for chunk in iter(lambda: f.read(65536), b''):
        h.update(chunk)
print(h.hexdigest())
PY
        return 0
    fi
    return 1
}

uid_collision=0
gid_collision=0
checksum_failure=0
artifact_entries=""
collision_entries=""

add_collision() {
    kind="$1"
    name="$2"
    id="$3"
    owner="$4"
    message="$5"
    entry="{\"kind\":\"$(json_escape "$kind")\",\"name\":\"$(json_escape "$name")\",\"id\":\"$(json_escape "$id")\",\"owner\":\"$(json_escape "$owner")\",\"message\":\"$(json_escape "$message")\"}"
    if [ -n "$collision_entries" ]; then
        collision_entries="${collision_entries},${entry}"
    else
        collision_entries="$entry"
    fi
}

check_uid_gid_collisions() {
    # Detect UID/GID collisions for the expected BlueZ identity.
    if [ -f "$PASSWD_FILE" ]; then
        # Name collision: expected user exists with unexpected UID.
        existing_uid="$(awk -F: -v n="$EXPECTED_USER" '$1==n{print $3; exit}' "$PASSWD_FILE" 2>/dev/null || true)"
        if [ -n "$existing_uid" ] && [ -n "$EXPECTED_UID" ] && [ "$existing_uid" != "$EXPECTED_UID" ]; then
            uid_collision=1
            add_collision "uid" "$EXPECTED_USER" "$existing_uid" "$EXPECTED_USER" "expected UID ${EXPECTED_UID} but found ${existing_uid}"
        fi
        # ID collision: expected UID owned by different user.
        if [ -n "$EXPECTED_UID" ]; then
            owner="$(awk -F: -v id="$EXPECTED_UID" '$3==id{print $1; exit}' "$PASSWD_FILE" 2>/dev/null || true)"
            if [ -n "$owner" ] && [ "$owner" != "$EXPECTED_USER" ]; then
                uid_collision=1
                add_collision "uid" "$EXPECTED_USER" "$EXPECTED_UID" "$owner" "UID ${EXPECTED_UID} already owned by ${owner}"
            fi
        fi
    else
        log "passwd-file-missing path=$PASSWD_FILE"
    fi

    if [ -f "$GROUP_FILE" ]; then
        existing_gid="$(awk -F: -v n="$EXPECTED_GROUP" '$1==n{print $3; exit}' "$GROUP_FILE" 2>/dev/null || true)"
        if [ -n "$existing_gid" ] && [ -n "$EXPECTED_GID" ] && [ "$existing_gid" != "$EXPECTED_GID" ]; then
            gid_collision=1
            add_collision "gid" "$EXPECTED_GROUP" "$existing_gid" "$EXPECTED_GROUP" "expected GID ${EXPECTED_GID} but found ${existing_gid}"
        fi
        if [ -n "$EXPECTED_GID" ]; then
            owner="$(awk -F: -v id="$EXPECTED_GID" '$3==id{print $1; exit}' "$GROUP_FILE" 2>/dev/null || true)"
            if [ -n "$owner" ] && [ "$owner" != "$EXPECTED_GROUP" ]; then
                gid_collision=1
                add_collision "gid" "$EXPECTED_GROUP" "$EXPECTED_GID" "$owner" "GID ${EXPECTED_GID} already owned by ${owner}"
            fi
        fi
    else
        log "group-file-missing path=$GROUP_FILE"
    fi
}

verify_sha256sums() {
    if [ ! -f "$SHA256SUMS_FILE" ]; then
        log "sha256sums-missing path=$SHA256SUMS_FILE"
        checksum_failure=1
        return 0
    fi

    while IFS= read -r line || [ -n "$line" ]; do
        # Skip comments/blank lines
        case "$line" in
            ''|'#'*) continue ;;
        esac
        expected="$(printf '%s\n' "$line" | awk '{print $1}')"
        file="$(printf '%s\n' "$line" | sed 's/^[0-9a-fA-F]\{64\}[[:space:]][[:space:]]*\**//')"
        [ -n "$expected" ] || continue
        [ -n "$file" ] || continue
        case "$file" in
            /*) target="$file" ;;
            *) target="${OVERLAY_DIR}/${file}" ;;
        esac

        status="ok"
        actual=""
        if [ ! -f "$target" ]; then
            status="missing"
            checksum_failure=1
        else
            actual="$(sha256_file "$target" || true)"
            if [ -z "$actual" ]; then
                status="no-hash-tool"
                checksum_failure=1
            elif [ "$actual" != "$expected" ]; then
                status="mismatch"
                checksum_failure=1
            fi
        fi

        entry="{\"file\":\"$(json_escape "$file")\",\"path\":\"$(json_escape "$target")\",\"expected\":\"$(json_escape "$expected")\",\"actual\":\"$(json_escape "$actual")\",\"status\":\"$(json_escape "$status")\"}"
        if [ -n "$artifact_entries" ]; then
            artifact_entries="${artifact_entries},${entry}"
        else
            artifact_entries="$entry"
        fi
        log "sha256 status=$status file=$file"
    done < "$SHA256SUMS_FILE"
}

write_receipt() {
    status="$1"
    mkdir -p "$RECEIPT_DIR"
    ts="$(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || date)"
    tmp="${RECEIPT_FILE}.tmp.$$"
    cat > "$tmp" <<JSON
{
  "schema": "bluez-overlay-verify-receipt/v1",
  "timestamp": "$(json_escape "$ts")",
  "status": "$(json_escape "$status")",
  "overlay_dir": "$(json_escape "$OVERLAY_DIR")",
  "sha256sums_file": "$(json_escape "$SHA256SUMS_FILE")",
  "uid_collision": ${uid_collision},
  "gid_collision": ${gid_collision},
  "checksum_failure": ${checksum_failure},
  "collisions": [${collision_entries}],
  "artifacts": [${artifact_entries}]
}
JSON
    mv -f -- "$tmp" "$RECEIPT_FILE"
    log "receipt-written path=$RECEIPT_FILE status=$status"
}

main() {
    check_uid_gid_collisions
    verify_sha256sums

    status="pass"
    if [ "$uid_collision" -ne 0 ] || [ "$gid_collision" -ne 0 ] || [ "$checksum_failure" -ne 0 ]; then
        status="fail"
    fi

    write_receipt "$status"

    if [ "$status" != "pass" ]; then
        log "verification-failed uid_collision=$uid_collision gid_collision=$gid_collision checksum_failure=$checksum_failure"
        return 1
    fi
    log "verification-passed"
    return 0
}

main "$@"
