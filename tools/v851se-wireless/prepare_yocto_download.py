#!/usr/bin/env python3
"""Verify/seed the pinned zlib 1.3.2 source before importing Yocto caches.

The upstream zlib.net root now serves 404 after zlib 1.4. The original
1.3.2 tarball remains available from its official fossils archive or the
upstream tagged GitHub release. We do NOT change or bypass the OE-Core
checksum; all downloaded bytes must match its exact pinned SHA-256.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re
import sys
import tempfile
from typing import Callable
from urllib.request import urlopen

VERSION = "1.3.2"
FILENAME = f"zlib-{VERSION}.tar.gz"
# Independent reference: the OE-Core recipe at pinned submodule revision
# 5d1aa5c..., and the original upstream zlib 1.3.2 release announcement.
EXPECTED_SHA256 = "bb329a0a2cd0274d05519d61c667c062e06990d72e125ee2dfa8de64f0119d16"
SOURCES = (
    f"https://zlib.net/fossils/{FILENAME}",
    f"https://github.com/madler/zlib/releases/download/v{VERSION}/{FILENAME}",
)
RECIPE_PATH = Path("openembedded-core/meta/recipes-core/zlib/zlib_1.3.2.bb")


class SourceVerificationError(ValueError):
    pass


def validate_recipe(recipe_path: Path) -> None:
    """Fail closed if the pinned recipe's version/source/hash is changed."""
    recipe = recipe_path.read_text()
    m = re.search(r'^SRC_URI\[sha256sum\]\s*=\s*"([0-9a-f]{64})"', recipe, re.M)
    if m is None or m.group(1) != EXPECTED_SHA256:
        raise SourceVerificationError("pinned OE-Core zlib_1.3.2.bb SHA-256 differs; review recipe instead of seeding")
    if 'https://zlib.net/${BP}.tar.gz' not in recipe:
        raise SourceVerificationError("pinned OE-Core zlib source URL changed; review before prefetch")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url: str, dest: Path) -> None:
    with urlopen(url, timeout=45) as source, dest.open("wb") as target:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            target.write(chunk)


def seed_downloads(
    downloads: Path, *, expected_sha256: str = EXPECTED_SHA256,
    sources: tuple[str, ...] = SOURCES,
    fetch: Callable[[str, Path], None] = download,
) -> tuple[str, str]:
    """Return (result, SHA); never retain/replace a download without a match."""
    downloads.mkdir(parents=True, exist_ok=True)
    # BitBake quarantines bad downloads as *_bad-checksum_<sha>. They came
    # from the redirected/retired primary URL and must not be saved back to
    # Actions cache on each retry. Limit cleanup to this one pinned basename.
    for rejected in downloads.glob(f"{FILENAME}_bad-checksum_*"):
        if rejected.is_file() and not rejected.is_symlink():
            rejected.unlink()
    target = downloads / FILENAME
    if target.exists():
        digest = sha256_file(target)
        if digest == expected_sha256:
            return "verified-cache", digest
        # This is an isolated runner-local Actions cache restoration, not a
        # remote/shared download server. Never save a cached 404 body back.
        print(f"Discarding wrong-hash cached {FILENAME}: {digest}", file=sys.stderr)
        target.unlink()

    failed = []
    for url in sources:
        # A unique sibling ensures no truncated HTTP response becomes the
        # well-known filename visible to the BitBake fetcher.
        with tempfile.NamedTemporaryFile(dir=downloads, prefix=".zlib-verified-", delete=False) as tmp:
            staging = Path(tmp.name)
        try:
            fetch(url, staging)
            digest = sha256_file(staging)
            if digest != expected_sha256:
                failed.append(f"{url}: SHA-256 {digest} != expected {expected_sha256}")
                continue
            staging.replace(target)
            return url, digest
        except Exception as exc:
            failed.append(f"{url}: {type(exc).__name__}: {exc}")
        finally:
            staging.unlink(missing_ok=True)
    raise SourceVerificationError("No upstream archive matched the pinned zlib SHA-256: " + "; ".join(failed))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--downloads", type=Path, required=True, help="restored Actions cache downloads directory")
    parser.add_argument("--recipe", type=Path, default=RECIPE_PATH)
    args = parser.parse_args(argv)
    try:
        validate_recipe(args.recipe)
        source, digest = seed_downloads(args.downloads)
    except (OSError, SourceVerificationError) as exc:
        print(f"zlib source verification FAILED: {exc}", file=sys.stderr)
        return 1
    print(f"Pinned zlib {VERSION} verified: SHA-256 {digest}, source={source}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
