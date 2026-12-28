#!/usr/bin/env python3
"""Extract the real C A/B boot helper from patch 0065 and run host tests."""
from __future__ import annotations

from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PATCH = ROOT / "meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/0065-sunxi-ab-fit-slot-fallback.patch"
TEST_C = Path(__file__).resolve().parent / "test_ab_boot.c"


def extract_helper(patch_text: str) -> str:
    added = [line[1:] for line in patch_text.splitlines() if line.startswith("+") and not line.startswith("+++")]
    joined = "\n".join(added)
    match = re.search(
        r"(struct sunxi_ab_boot_ops\s*\{.*?\};\s*static int sunxi_ab_boot_run\(.*?\n\})",
        joined,
        re.S,
    )
    if match is None:
        raise RuntimeError("could not extract sunxi_ab_boot_ops / sunxi_ab_boot_run from patch 0065")
    return match.group(1) + "\n"


def main() -> int:
    helper = extract_helper(PATCH.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="ab-boot-test-") as tmp:
        inc = Path(tmp) / "ab_helper.inc"
        exe = Path(tmp) / "test_ab_boot"
        inc.write_text(helper, encoding="utf-8")
        subprocess.run(
            ["gcc", "-Wall", "-Wextra", "-Werror", f'-DSUNXI_AB_BOOT_INC="{inc}"', str(TEST_C), "-o", str(exe)],
            check=True,
        )
        subprocess.run([str(exe)], check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
