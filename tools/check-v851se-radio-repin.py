#!/usr/bin/env python3
"""ISSUE-347: byte-exact provenance of reviewed V851SE AIC/NVRAM sources.

Offline source check, NOT an AIC ARM build, pkgdata verification or hardware test.
Update the pinned hashes only with a separately reviewed source revision.
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

PIN = {
    'meta-carplay/recipes-radio/drivers/aic8800_git.bb':
        '906b3d7634c48e93617ba787c4aa16ef262e2f30cbfe4e04307ef57a39810eef',
    'meta-carplay/recipes-radio/firmware/aic8800-nvram_git.bb':
        'fa365d9156e3f007507a140ba18893744e9c85604e32eaf6c705596b0eaeb62b',
    'meta-carplay/recipes-radio/drivers/aic8800/bsp-prealloc-txq-off.patch':
        'dd3f869b6f98fabc7c0b5c81992d98d6505918e6ef4661b893e28e1d7a03cb2e',
    'meta-carplay/recipes-radio/drivers/aic8800/he-radiotap-zero-init.patch':
        '82731f158c938333069955069758f1ada53c4b380edb13a8ab694ee547312d08',
    'meta-carplay/recipes-radio/drivers/aic8800/logger-ring-name-safety.patch':
        '430da388efac168748258d0f9c25590a95c51d9146f0b3222eba1af229768b45',
}
KERNEL_RECIPE = 'meta-sunxi/recipes-kernel/linux-sunxi/linux-sunxi_git.bb'


def inspect(root: Path) -> list[str]:
    problems = []
    for rel, digest in PIN.items():
        path = root / rel
        if not path.is_file() or path.is_symlink():
            problems.append(f'missing/redirected reviewed source: {rel}')
            continue
        with path.open('rb') as f:
            actual = hashlib.file_digest(f, 'sha256').hexdigest()
        if actual != digest:
            problems.append(f'reviewed source changed: {rel} sha256={actual}')
    kernel = root / KERNEL_RECIPE
    if not kernel.is_file() or kernel.is_symlink():
        problems.append('missing/redirected kernel recipe')
    elif '''C2A_KERNEL_EXTRA_CONFIG[CONFIG_LOCALVERSION] = '\"-c2a\"' '''.strip() not in kernel.read_text():
        problems.append('kernel exact -c2a localversion contract is missing')
    return problems


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent)
    args = p.parse_args()
    problems = inspect(args.root)
    if problems:
        for error in problems:
            print('FAIL', error)
        return 1
    print(f'PASS: {len(PIN)} exact reviewed source blobs, retained Linux 7.2.13-c2a version override; source only')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
