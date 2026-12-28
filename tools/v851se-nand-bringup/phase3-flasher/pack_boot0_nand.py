#!/usr/bin/env python3
"""Pack a valid eGON.BT0 SPL image into the F35SQA001G Boot0 window.

The Boot0 window is blocks 0..7 (1 MiB).  The output is the *main-area*
payload (8 x 64 x 2048 bytes, no OOB) ready for ``nandwrite``/MTD writes;
the spare area stays under ECC/bad-marker management.

Stride semantics (per raw page of 2048 main bytes):

* ``full_page`` (DEFAULT): each page carries the next 2048 bytes of the
  SPL image.  EMPIRICAL FINDING: the stock Boot0 on our unit (45,056 bytes
  across all 8 copies) uses this stride -- ``brom_1024_per_page`` failed
  its checksum on a live read-only check of blocks 0..7.
* ``brom_1024_per_page``: each page carries the next 1024 bytes of the
  image at the page start; the rest of the page stays erased.  Supported
  explicitly for experiments, not the default.

Before packing, the input is validated as a real eGON.BT0 image (ARM
branch, magic, length field, additive checksum).  After packing, the
result is round-trip validated by wrapping it into synthetic 2048+64 raw
blocks and running ``verify_boot0_raw_layout()`` from
../spinand-reader -- the exact checker that was used on the live dump.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Iterable, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
import nand_lib as nl  # noqa: E402

BOOT0_BLOCKS = 8


def load_and_validate_spl(path: Path) -> bytes:
    """Read an SPL image and validate its eGON.BT0 header + checksum."""
    data = path.read_bytes()
    vm = nl.verify_module()
    result = vm.examine_image(data)
    if not result["arm_branch"]:
        raise nl.Boot0Error(f"{path}: missing ARM branch instruction at offset 0")
    if not result["magic_match"]:
        raise nl.Boot0Error(f"{path}: missing eGON.BT0 magic")
    if result["length"] is None or result["length"] % 4:
        raise nl.Boot0Error(f"{path}: invalid image length field")
    if not (vm.HEADER_SIZE <= result["length"] <= len(data)):
        raise nl.Boot0Error(f"{path}: length field 0x{result['length']:x} exceeds file ({len(data)} B)")
    if result["checksum_pass"] is not True:
        raise nl.Boot0Error(f"{path}: additive eGON.BT0 checksum mismatch")
    return data[:result["length"]]


def pack_boot0(image: bytes, stride: str = "full_page", copies: int = 8,
               bad_blocks: Iterable[int] = ()) -> Tuple[bytes, dict]:
    """Pack ``image`` into the 1 MiB Boot0 main-area window.

    Copies land on the first ``copies`` good blocks among 0..7; blocks
    listed as factory bad are skipped and left erased.
    """
    if stride not in nl.STRIDE_WIDTHS:
        raise nl.Boot0Error(f"unknown stride {stride!r} (use one of {nl.BOOT0_STRIDES})")
    width = nl.STRIDE_WIDTHS[stride]
    if len(image) % 4:
        raise nl.Boot0Error(f"image length {len(image)} is not a multiple of 4")
    capacity = width * nl.PAGES_PER_BLOCK
    if len(image) > capacity:
        raise nl.Boot0Error(
            f"image ({len(image)} B) exceeds the {stride} stride capacity "
            f"({capacity} B per copy); use --stride full_page")
    bad_in_window = sorted(set(bad_blocks) & set(range(BOOT0_BLOCKS)))
    good = [b for b in range(BOOT0_BLOCKS) if b not in bad_in_window]
    if copies < 1 or copies > len(good):
        raise nl.Boot0Error(
            f"cannot place {copies} copies: only {len(good)} good blocks in 0..7 "
            f"(bad: {bad_in_window}); lower --copies or fix --bad-blocks")
    targets = good[:copies]

    out = bytearray(b"\xff" * (BOOT0_BLOCKS * nl.BLOCK_MAIN))
    for block in targets:
        for page in range(nl.PAGES_PER_BLOCK):
            off = page * width
            if off >= len(image):
                break
            chunk = image[off:off + width]
            base = block * nl.BLOCK_MAIN + page * nl.PAGE_SIZE
            out[base:base + len(chunk)] = chunk

    info = {
        "stride": stride,
        "stride_width": width,
        "image_bytes": len(image),
        "image_sha256": hashlib.sha256(image).hexdigest(),
        "copies_requested": copies,
        "copies_placed": len(targets),
        "target_blocks": targets,
        "bad_blocks_in_window": bad_in_window,
        "output_bytes": len(out),
        "output_sha256": hashlib.sha256(bytes(out)).hexdigest(),
        "empirical_note": "stock Boot0 on our unit measured as full_page stride "
                          "(brom_1024_per_page failed checksum)",
    }
    return bytes(out), info


def roundtrip_verify(packed: bytes, info: dict) -> dict:
    """Wrap the packed main-area window into synthetic raw pages and run the
    live-dump checker ``verify_boot0_raw_layout()`` over it."""
    vm = nl.verify_module()
    wrapped = nl.wrap_boot0_main_with_spare(packed, info["bad_blocks_in_window"])
    report = vm.verify_boot0_raw_layout(wrapped, nl.PAGE_SIZE, nl.SPARE_SIZE, nl.PAGES_PER_BLOCK)
    problems = []
    for block_report in report["blocks"]:
        block = block_report["block"]
        if block in info["target_blocks"]:
            if block_report["matched_strides"] != [info["stride"]]:
                problems.append(
                    f"block {block}: expected a {info['stride']} match, got "
                    f"{block_report['matched_strides']}")
        elif block in info["bad_blocks_in_window"]:
            if not block_report["factory_bad_block"]:
                problems.append(f"block {block}: expected a factory bad marker")
        elif block_report["matched_strides"]:
            problems.append(f"block {block}: unexpected copy outside requested targets")
    if problems:
        raise nl.Boot0Error("round-trip verification failed: " + "; ".join(problems))
    report["roundtrip_ok"] = True
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--spl", type=Path, required=True,
                        help="raw eGON.BT0 SPL image (e.g. "
                             "../spl-fel-window/out/sunxi-spl-nand-5sfel.bin)")
    parser.add_argument("--output", type=Path, required=True,
                        help="destination for the 1 MiB main-area Boot0 window image")
    parser.add_argument("--stride", choices=nl.BOOT0_STRIDES, default="full_page",
                        help="per-page Boot0 stride; DEFAULT full_page "
                             "(empirically the stock layout on our unit)")
    parser.add_argument("--copies", type=int, default=8,
                        help="number of Boot0 copies to place on good blocks 0..7 (default 8)")
    parser.add_argument("--bad-blocks", default="",
                        help="factory bad blocks in 0..7 to skip, e.g. '3' or '0,5-6'")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable report only")
    args = parser.parse_args(argv)

    try:
        image = load_and_validate_spl(args.spl)
        bad = nl.parse_block_spec(args.bad_blocks)
        packed, info = pack_boot0(image, args.stride, args.copies, bad)
        report = roundtrip_verify(packed, info)
        args.output.write_bytes(packed)
    except (nl.Boot0Error, nl.PlanError, ValueError, OSError) as exc:
        print(f"pack_boot0_nand: REFUSED: {exc}", file=sys.stderr)
        return 2

    payload = dict(info)
    payload["output"] = str(args.output)
    payload["roundtrip"] = {
        "checker": "spinand-reader/verify_boot0_raw_layout.py",
        "page_size": nl.PAGE_SIZE, "spare_size": nl.SPARE_SIZE,
        "pages_per_block": nl.PAGES_PER_BLOCK,
        "valid_copies": report["valid_copies"],
    }
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
