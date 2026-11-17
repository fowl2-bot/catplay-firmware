#!/usr/bin/env bash
# Transfer Yocto's Docker named volumes to/from GitHub Actions cache paths.
# Keep the upstream build-fw.py volume layout unchanged.
set -euo pipefail

usage() {
    echo "Usage: $0 restore|save CACHE_ROOT ALIAS [IMAGE]" >&2
    exit 2
}

[[ $# -ge 3 && $# -le 4 ]] || usage
mode="$1"
cache_root="$2"
alias="$3"
image="${4:-catplay-bitbake:ci}"

case "$mode" in
    restore|save) ;;
    *) usage ;;
esac
[[ "$alias" =~ ^[A-Za-z0-9_.-]+$ ]] || usage

mkdir -p "$cache_root"
cache_root="$(realpath "$cache_root")"

for kind in downloads sstate-cache; do
    host="$cache_root/$kind"
    volume="catplay-bitbake-$alias-$kind"
    mkdir -p "$host"
    docker volume create "$volume" > /dev/null

    if [[ "$mode" == restore ]]; then
        if [[ -z "$(find "$host" -mindepth 1 -print -quit)" ]]; then
            echo "$kind: Actions cache empty"
            continue
        fi
        echo "$kind: importing Actions cache into $volume"
        docker run --rm \
            --mount "type=volume,src=$volume,dst=/volume" \
            --mount "type=bind,src=$host,dst=/host,readonly" \
            "$image" sh -ec 'cp -a /host/. /volume/'
    else
        echo "$kind: exporting $volume for Actions cache"
        docker run --rm \
            --mount "type=volume,src=$volume,dst=/volume,readonly" \
            --mount "type=bind,src=$host,dst=/host" \
            "$image" sh -ec 'cp -a /volume/. /host/'
    fi
    du -sh "$host" || true
done
