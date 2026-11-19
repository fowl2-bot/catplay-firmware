#!/usr/bin/env bash
# Populate only the pinned zlib 1.3.2 archive before Docker cache import.
# Some GitHub Actions download caches hold an HTML error page under this name;
# BitBake correctly rejects it, but repeated downloads through that path fail.
# Never replace the recipe checksum or accept unchecked source bytes.
set -euo pipefail
[[ $# == 1 ]] || { echo 'Usage: v851se-seed-zlib.sh DOWNLOADS_DIRECTORY' >&2; exit 2; }
cache="$1"
mkdir -p "$cache"
archive="$cache/zlib-1.3.2.tar.gz"
expected='bb329a0a2cd0274d05519d61c667c062e06990d72e125ee2dfa8de64f0119d16'
verify() { printf '%s  %s\n' "$expected" "$1" | sha256sum -c --status; }
if [[ -f "$archive" ]] && verify "$archive"; then
    echo 'zlib 1.3.2: verified existing pinned archive'
else
    echo 'zlib 1.3.2: cache absent/invalid; fetching official upstream release'
    staging="$(mktemp "$cache/.zlib-1.3.2.XXXXXXXX")"
    trap 'rm -f "$staging"' EXIT
    curl --fail --location --silent --show-error --retry 4 --retry-all-errors \
        --connect-timeout 15 --max-time 150 \
        'https://github.com/madler/zlib/releases/download/v1.3.2/zlib-1.3.2.tar.gz' \
        --output "$staging"
    if ! verify "$staging"; then
        echo 'zlib 1.3.2: official release SHA-256 did not match pinned OE-Core; refusing build' >&2
        exit 1
    fi
    mv -f "$staging" "$archive"
    trap - EXIT
    echo 'zlib 1.3.2: fetched and verified pinned official release'
fi
# Do not propagate known-invalid download-cache entries back into GHA cache.
find "$cache" -maxdepth 1 -type f -name 'zlib-1.3.2.tar.gz_bad-checksum_*' -delete
verify "$archive" || { echo 'zlib 1.3.2: archive disappeared or changed' >&2; exit 1; }
