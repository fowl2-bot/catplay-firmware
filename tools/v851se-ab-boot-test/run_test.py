#!/usr/bin/env python3
"""Extract the real C A/B boot helpers from patches 0065 and 0067 and test them."""
from __future__ import annotations

from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PATCH_0065 = ROOT / "meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/0065-sunxi-ab-fit-slot-fallback.patch"
PATCH_0067 = ROOT / "meta-sunxi/recipes-bsp/u-boot/files/v851s3/board/0067-sunxi-ab-boot-fel-guard.patch"
HERE = Path(__file__).resolve().parent


def added_text(patch_text: str) -> str:
    return "\n".join(
        line[1:]
        for line in patch_text.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )


def extract_helper(patch_text: str) -> str:
    joined = added_text(patch_text)
    match = re.search(
        r"(#define SUNXI_AB_FDT_MAGIC.*?static int sunxi_ab_boot_run\(.*?\n\})",
        joined,
        re.S,
    )
    if match is None:
        raise RuntimeError("could not extract sunxi_ab_boot_ops / sunxi_ab_boot_run from patch 0065")
    return match.group(1) + "\n"


def extract_marker_block(patch_text: str) -> str:
    joined = added_text(patch_text)
    marker = re.search(
        r"/\* BEGIN SUNXI_AB_BOOT_SLOT_MARKER \*/.*?/\* END SUNXI_AB_BOOT_SLOT_MARKER \*/",
        joined,
        re.S,
    )
    if marker is None:
        raise RuntimeError("could not extract marker block from patch 0065")
    return marker.group(0) + "\n"


def extract_bootargs_blocks(patch_text: str) -> str:
    joined = added_text(patch_text)
    bootargs = re.search(
        r"/\* BEGIN SUNXI_AB_BOOTARGS_FORMAT \*/.*?/\* END SUNXI_AB_BOOTARGS_FORMAT \*/",
        joined,
        re.S,
    )
    if bootargs is None:
        raise RuntimeError("could not extract bootargs block from patch 0065")
    return extract_marker_block(patch_text) + "\n" + bootargs.group(0) + "\n"


def extract_read_slot(patch_text: str, marker_text: str) -> str:
    joined = added_text(patch_text)
    macro = re.search(r"^#define SUNXI_AB_READ_CHUNK_SIZE\s+.*$", joined, re.M)
    func = re.search(
        r"(static int sunxi_ab_read_slot\(.*?return ret \? -1 : 0;\n)", joined, re.S
    )
    if macro is None or func is None:
        raise RuntimeError("could not extract sunxi_ab_read_slot from patch 0067")
    # The opening and final closing braces are unchanged context lines in the
    # unified diff, so added_text() omits them.
    body = func.group(1)
    close_sig = body.index(")\n") + 2
    body = body[:close_sig] + "{\n" + body[close_sig:]
    return marker_text + "\n" + macro.group(0) + "\n\n" + body + "}\n"


def build_and_run(compile_args: list[str], exe: Path) -> None:
    subprocess.run(compile_args, check=True)
    subprocess.run([str(exe)], check=True)


def main() -> int:
    patch_0065_text = PATCH_0065.read_text(encoding="utf-8")
    helper = extract_helper(patch_0065_text)
    marker = extract_marker_block(patch_0065_text)
    bootargs = extract_bootargs_blocks(patch_0065_text)
    read_slot = extract_read_slot(PATCH_0067.read_text(encoding="utf-8"), marker)
    with tempfile.TemporaryDirectory(prefix="ab-boot-test-") as tmp:
        tmp_path = Path(tmp)
        inc = tmp_path / "ab_helper.inc"
        inc.write_text(helper, encoding="utf-8")
        bootargs_inc = tmp_path / "ab_bootargs_helper.inc"
        bootargs_inc.write_text(bootargs, encoding="utf-8")
        exe = tmp_path / "test_ab_boot"
        build_and_run(
            [
                "gcc", "-Wall", "-Wextra", "-Werror",
                f'-DSUNXI_AB_BOOT_INC="{inc}"',
                f'-DSUNXI_AB_BOOTARGS_INC="{bootargs_inc}"',
                str(HERE / "test_ab_boot.c"),
                "-o", str(exe),
            ],
            exe,
        )
        read_inc = tmp_path / "ab_read_helper.inc"
        read_inc.write_text(read_slot, encoding="utf-8")
        read_exe = tmp_path / "test_ab_read_slot"
        build_and_run(
            [
                "gcc", "-Wall", "-Wextra", "-Werror",
                f'-DSUNXI_AB_READ_INC="{read_inc}"', str(HERE / "test_ab_read_slot.c"),
                "-o", str(read_exe),
            ],
            read_exe,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
