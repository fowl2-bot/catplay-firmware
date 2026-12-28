#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C
umask 077

project=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
name=sunxi-spl-wdt-fel-probe.bin
skip_brom_dump=0
for arg in "$@"; do
    case "$arg" in
        --entry-0x20) name=sunxi-spl-wdt-fel-probe-entry-0x20.bin ;;
        --skip-brom-dump) skip_brom_dump=1 ;;
        *) printf 'Usage: %s [--entry-0x20] [--skip-brom-dump]\n' "$0" >&2; exit 2 ;;
    esac
done

(
    cd "$project/out"
    awk -v name="$name" '$2 == name { print }' SHA256SUMS | sha256sum -c -
)

usb_fel() {
    timeout 0.5s lsusb -d 1f3a:efe8
}
before=$(usb_fel) || before=
[[ -n "$before" && "$before" != *$'\n'* ]] || {
    echo 'Exactly one FEL USB device must be visible.' >&2
    exit 3
}
version=$(timeout 2s xfel version)
[[ "$version" == AWUSBFEX\ ID=0x00188600\(* ]] || {
    printf 'Unexpected ROM version %s\n' "$version" >&2
    exit 4
}

if (( ! skip_brom_dump )); then
    private_root=$(cd -- "${HOME:?Set HOME to a private WSL directory}" && pwd -P)
    if [[ "$private_root" != /* || "$private_root" == / ||
          "$private_root" == /mnt/* ||
          "$private_root/" == "$project/"* ]] ||
       git -C "$private_root" rev-parse --git-dir >/dev/null 2>&1; then
        echo 'HOME must resolve to a private Linux directory outside Git and project directories.' >&2
        exit 5
    fi
    dump_dir=$(mktemp -d -- "$private_root/.catplay-brom.XXXXXXXX")
    printf 'Private BootROM dump directory %s\n' "$dump_dir"
    timeout 20s xfel read 0x0 0x10000 "$dump_dir/brom.bin"
    if [[ $(wc -c < "$dump_dir/brom.bin") -ne 65536 ]]; then
        printf 'BootROM dump has unexpected size. Inspect %s/brom.bin\n' "$dump_dir" >&2
        exit 6
    fi
fi

# xfel write targets SRAM at 0x28000. After exec, observe USB from the host
# without issuing any further FEL commands.
timeout 5s xfel write 0x28000 "$project/out/$name"
uptime_cs() {
    local uptime rest
    read -r uptime rest < /proc/uptime
    printf '%d\n' "$((10#${uptime%.*} * 100 + 10#${uptime#*.}))"
}
start=$(uptime_cs)
exec_rc=0
timeout 2s xfel exec 0x28000 || exec_rc=$?
printf 'Probe %s, xfel exec status %d, initial USB %s\n' "$name" "$exec_rc" "$before"

previous=$before
transitions=0
while (( $(uptime_cs) - start < 1200 )); do
    current=$(usb_fel) || current=
    if [[ "$current" != "$previous" ]]; then
        elapsed=$(( $(uptime_cs) - start ))
        printf '%d.%02d s  %s\n' "$((elapsed / 100))" "$((elapsed % 100))" "${current:-FEL absent}"
        previous=$current
        transitions=$((transitions + 1))
    fi
    sleep 0.10
done

if (( transitions == 0 )); then
    echo 'Same USB identity observed for 12 seconds. Watchdog expiry was not observed.'
else
    echo 'Compare the USB transitions with the six-second timeout and reset evidence.'
fi
echo 'USB timing alone cannot distinguish a watchdog reset from a USB transport event.'
if (( exec_rc != 0 )); then
    echo 'The exec command did not report success. Treat transport timing as inconclusive.' >&2
    exit 7
fi
