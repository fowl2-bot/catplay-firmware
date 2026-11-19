#!/usr/bin/env python3
"""Stage ONLY reviewable open-source build evidence for a public CI artifact.

The full CatPlay EROFS and bundle contain opaque wireless firmware. Do not
upload either until redistribution rights have been separately established.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys

MACHINE = "v851se-yunlian"


def permitted(name: str) -> bool:
    """Deliberately narrow allowlist: never infer safety from file extensions.

    A FIT may include a bundled initramfs/EROFS with unlicensed AIC8800
    firmware, not just a kernel/DTB. Do not publish a FIT based on its name.
    """
    return (
        name == MACHINE + ".dtb" or
        ("u-boot" in name and name.endswith(".bin")) or
        (name.startswith("c2a-initrd-image-" + MACHINE) and name.endswith(".manifest"))
    )


def stage(root: Path, destination: Path) -> list[str]:
    root = root.resolve(strict=True)
    destination = destination.resolve()
    if destination.is_relative_to(root):
        raise ValueError("destination must not be inside source export")
    board_dirs = list(root.glob("tmp*/deploy/images/" + MACHINE))
    if len(board_dirs) != 1:
        raise ValueError("expected exactly one compiled V851SE board image directory")
    board = board_dirs[0]
    copied = []
    # devicetree_c2a deploys under the image directory's devicetree folder.
    # Traverse only that known subdirectory, not arbitrary build directories.
    paths = list(board.iterdir())
    tree_dir = board / "devicetree"
    if tree_dir.is_dir():
        paths.extend(tree_dir.glob(MACHINE + ".dtb"))
    for path in sorted(paths):
        if not path.is_file() or not permitted(path.name):
            continue
        if path.name in copied:
            raise ValueError("ambiguous duplicate compiled board component: " + path.name)
        if not path.resolve().is_relative_to(root):
            raise ValueError("refusing symlink escaping source: " + path.name)
        if path.stat().st_size > 128 * 1024 * 1024:
            raise ValueError("unexpectedly large selected component: " + path.name)
        destination.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination / path.name)
        copied.append(path.name)
    if not any(name == MACHINE + ".dtb" for name in copied):
        raise ValueError("board DTB not staged")
    if not any("u-boot" in name for name in copied):
        raise ValueError("bootloader component not staged")
    return copied


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        for name in stage(args.source, args.output):
            print("public build-only component: " + name)
    except (OSError, ValueError) as error:
        print("public-artifacts: " + str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
