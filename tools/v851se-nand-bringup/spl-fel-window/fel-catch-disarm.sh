#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C

# Run on WSL with USB passthrough ready and only the target in FEL.
deadline=$((SECONDS + 60))
caught=0
while (( SECONDS < deadline )); do
    devices=$(timeout 0.5s lsusb -d 1f3a:efe8) || devices=
    if [[ "$devices" == *$'\n'* ]]; then
        echo 'Multiple FEL devices are visible. Disconnect the other devices.' >&2
        exit 2
    fi
    if [[ -n "$devices" ]] && timeout 1s xfel write32 0x020500b8 0x16aa0000; then
        caught=1
        break
    fi
    sleep 0.05
done
if (( !caught )); then
    echo 'No watchdog stop confirmed within the capture deadline.' >&2
    exit 3
fi

read_hex() {
    local value
    value=$(timeout 2s xfel read32 "$1") || return 1
    value=${value,,}
    value=${value//[[:space:]]/}
    [[ "$value" =~ ^0x[0-9a-f]{1,8}$ ]] || return 1
    printf '%s\n' "$value"
}

mode=$(read_hex 0x020500b8)
gp3=$(read_hex 0x0709010c)
printf 'WDT_MODE=%s RTC_GP3=%s\n' "$mode" "$gp3"
if (( (mode & 1) != 0 )); then
    echo 'The watchdog is still enabled.' >&2
    exit 4
fi

# Check again beyond the Kconfig maximum window and on the same USB address.
sleep 8
held_device=$(timeout 1s lsusb -d 1f3a:efe8)
[[ "$held_device" == "$devices" ]] || {
    echo 'FEL USB device changed after disarm.' >&2
    exit 5
}
version=$(timeout 2s xfel version)
[[ "$version" == AWUSBFEX\ ID=0x00188600\(* ]] || {
    printf 'Unexpected ROM version %s\n' "$version" >&2
    exit 6
}
printf 'FEL still responding after the watchdog window. %s\n' "$version"
