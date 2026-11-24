#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -ne 1 ] && [ "$#" -ne 5 ]; then
    echo "Usage: $0 <git-repository-root> [--commit <full SHA-1> --output-dir <dir>]" >&2
    exit 2
fi

repo_root="$1"
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
layer_dir="$(cd "${script_dir}/.." && pwd)"
bundle_dir="${layer_dir}/recipes-apps/files"
module_path="usb/catplay_iap2_usb_host/g_iphone"
commit=""
if [ "$#" -eq 5 ]; then
    if [ "$2" != --commit ] || [ "$4" != --output-dir ] || ! [[ "$3" =~ ^[0-9a-f]{40}$ ]] || [ -z "$5" ]; then
        echo "Expected exact commit SHA-1 and explicit output directory" >&2
        exit 2
    fi
    commit="$3"
    bundle_dir="$5"
    # A local replace ref must not reinterpret the pinned object.
    export GIT_NO_REPLACE_OBJECTS=1
fi

if [ ! -e "${repo_root}/.git" ]; then
    echo "Not a git repository root: ${repo_root}" >&2
    exit 2
fi
if [ -n "$commit" ]; then
    if [ "$(git -C "$repo_root" rev-parse --verify "$commit^{commit}")" != "$commit" ] ||
        ! git -C "$repo_root" cat-file -e "$commit:$module_path/Makefile"; then
        echo "Commit or committed g_iphone sources missing" >&2
        exit 2
    fi
elif [ ! -f "${repo_root}/${module_path}/Makefile" ]; then
    echo "Missing g_iphone sources: ${repo_root}/${module_path}" >&2
    exit 2
fi

mkdir -p "${bundle_dir}"
staging_dir=$(mktemp -d "${bundle_dir}/.src-bundle.XXXXXX")
trap 'rm -rf "${staging_dir}"' EXIT
export LC_ALL=C

tar_options=(
    --sort=name --mtime='@0' --owner=0 --group=0 --numeric-owner
    --pax-option=exthdr.name=%d/PaxHeaders/%f,delete=atime,delete=ctime
)

if [ -n "$commit" ]; then
    # Git archive reads the requested immutable tree, not the worktree/index.
    # Verify every archived leaf against the actual tree (including mode).
    # In particular, export-ignore/export-subst and gitlinks must not silently
    # produce a different or incomplete package. No network or checkout writes.
    git -C "$repo_root" -c tar.umask=0022 archive --format=tar "$commit" | gzip -n > "${staging_dir}/catplay.tar.gz"
    git -C "$repo_root" -c tar.umask=0022 archive --format=tar "$commit" -- "$module_path" | gzip -n > "${staging_dir}/catplay-g-iphone.tar.gz"
    python3 - "$repo_root" "$commit" "$staging_dir" "$module_path" <<'VERIFY'
import hashlib, pathlib, subprocess, sys, tarfile
repo, commit, staging, module = sys.argv[1:]
raw = subprocess.check_output(["git", "-C", repo, "ls-tree", "-rz", commit])
expected = {}
for entry in raw.split(b"\0"):
    if not entry:
        continue
    meta, path = entry.split(b"\t", 1)
    mode, kind, oid = meta.split()
    if kind != b"blob" or mode not in (b"100644", b"100755", b"120000"):
        raise SystemExit("Unsupported committed tree entry (including gitlinks)")
    expected[path.decode("utf-8", "surrogateescape")] = (mode, oid)
for filename, prefix in (("catplay.tar.gz", ""), ("catplay-g-iphone.tar.gz", module + "/")):
    wanted = {p: v for p, v in expected.items() if p.startswith(prefix)}
    seen = set()
    with tarfile.open(pathlib.Path(staging) / filename, "r:gz") as archive:
        for member in archive:
            if member.isdir():
                continue
            name = member.name
            if name not in wanted or name in seen:
                raise SystemExit("Unexpected or duplicate archived path: " + name)
            mode, oid = wanted[name]
            if member.issym() and mode == b"120000":
                payload = member.linkname.encode("utf-8", "surrogateescape")
            elif member.isfile() and mode in (b"100644", b"100755") and bool(member.mode & 0o111) == (mode == b"100755"):
                payload = archive.extractfile(member).read()
            else:
                raise SystemExit("Archived mode differs from commit: " + name)
            actual = hashlib.sha1(b"blob " + str(len(payload)).encode() + b"\0" + payload).hexdigest().encode()
            if actual != oid:
                raise SystemExit("Archived bytes differ from commit: " + name)
            seen.add(name)
    if seen != set(wanted):
        raise SystemExit("Archived tree is incomplete: " + filename)
    print(f"Verified {filename}: {len(seen)} committed blob entries at {commit}")
VERIFY
else
    # Use Git's source manifest rather than recursively tarring the checkout:
    # nested target/, generated outputs, ignored firmware and tool caches are not
    # application sources. Include tracked edits and non-ignored new source files,
    # so the output can still be used during development.
    git -C "${repo_root}" ls-files --cached --others --exclude-standard -z |
        while IFS= read -r -d '' file; do
            if [ -e "${repo_root}/${file}" ] || [ -L "${repo_root}/${file}" ]; then
                printf '%s\0' "${file}"
            fi
        done | sort -zu > "${staging_dir}/source-files"

    tar "${tar_options[@]}" --null --no-recursion \
        -C "${repo_root}" -cf - -T "${staging_dir}/source-files" |
        gzip -n > "${staging_dir}/catplay.tar.gz"

    # Keep local edits and new sources, but exclude ignored build products (dist/,
    # *.o, *.ko, etc.). A Git archive of HEAD would discard development changes.
    git -C "${repo_root}" ls-files --cached --others --exclude-standard -z -- "${module_path}" |
        while IFS= read -r -d '' file; do
            if [ -e "${repo_root}/${file}" ] || [ -L "${repo_root}/${file}" ]; then
                printf '%s\0' "${file}"
            fi
        done | sort -zu > "${staging_dir}/module-files"

    tar "${tar_options[@]}" --null --no-recursion \
        -C "${repo_root}" -cf - -T "${staging_dir}/module-files" |
        gzip -n > "${staging_dir}/catplay-g-iphone.tar.gz"

fi

# Publish only complete archives; preserve mtime when the content is unchanged.
for name in catplay.tar.gz catplay-g-iphone.tar.gz; do
    if ! cmp -s "${staging_dir}/${name}" "${bundle_dir}/${name}"; then
        mv "${staging_dir}/${name}" "${bundle_dir}/${name}"
    fi
done
