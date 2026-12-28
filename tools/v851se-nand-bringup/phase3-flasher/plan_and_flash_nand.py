#!/usr/bin/env python3
"""Plan (and offline-rehearse) a bad-block-aware F35SQA001G NAND flash write.

Fixed partition layout (128 KiB erase blocks):

    mtd0 boot0           0x00000000..0x00100000   blocks   0..7
    mtd1 uboot           0x00100000..0x00400000   blocks   8..31
    mtd2 secure_storage  0x00400000..0x00500000   blocks 32..39   SACRED, NEVER TOUCHED
    mtd3 fit_a           0x00500000..0x01500000   blocks  40..167
    mtd4 fit_b           0x01500000..0x02500000   blocks 168..295
    mtd5 ubi|persist     0x02500000..0x08000000   blocks 296..1023
                         (--layout stage-n1 -> 'ubi' [default], --layout yocto -> 'persist')

IRONCLAD secure_storage guard: nothing built or executed by this tool may
write, erase or overlap 0x00400000..0x00500000 (blocks 32..39), the
``secure_storage``/``mtd2`` partition -- no matter which labels, custom
addresses or raw-write ranges are passed.  The guard is enforced at plan
build time, again per step, again per block inside the executor, and once
more inside the device backends.

The tool is DRY-RUN BY DEFAULT: it validates files, boot0 layout (via the
live-dump checker from ../spinand-reader), guards, capacities and block
assignments, prints the plan as JSON and (optionally) emits a target
shell / PowerShell execution script.

Real writes require ALL of:

    --apply
    --backup-sha256 <64 hex chars of the verified full raw NAND backup>
    --boot0-stride full_page|brom_1024_per_page   (explicit, no default)
    --spl-mode 5sfel|gp2only
    --i-acknowledge-nand-write

plus a matching pre-check of the MTD partition sizes/labels before any
erase happens.  There is deliberately NO live USB/xfel/jLap backend in
this offline tool: execution needs ``--simulate-device FILE`` (a 128 MiB
file-backed rehearsal device) or the emitted target script.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
import nand_lib as nl  # noqa: E402

SPL_MODES = ("5sfel", "gp2only")


# ---------------------------------------------------------------------------
# Boot0 file validation (uses the live-dump checker)
# ---------------------------------------------------------------------------
def validate_boot0_content(path: Path, stride: str, bad_blocks: Iterable[int],
                           nblocks: int) -> dict:
    """Validate a packed Boot0 window image against the raw-dump checker.

    Requirements per block in the written window:
      * bad-listed blocks must present their factory bad marker,
      * every other block must either match the declared stride exactly
        or be fully erased (blank), and at least one valid copy must exist.
    """
    vm = nl.verify_module()
    main = path.read_bytes()
    bad_in_window = sorted(set(bad_blocks) & set(range(nblocks)))
    wrapped = nl.wrap_boot0_main_with_spare(main, bad_in_window, blocks=nblocks)
    report = vm.verify_boot0_raw_layout(wrapped, nl.PAGE_SIZE, nl.SPARE_SIZE, nl.PAGES_PER_BLOCK)
    problems = []
    copies = 0
    for index, block_report in enumerate(report["blocks"]):
        if index >= nblocks:
            break
        if index in bad_in_window:
            if not block_report["factory_bad_block"]:
                problems.append(f"block {index} is listed bad but the image is not marked accordingly")
            continue
        if block_report["matched_strides"] == [stride]:
            copies += 1
        elif not block_report["matched_strides"]:
            blank = main[index * nl.BLOCK_MAIN:(index + 1) * nl.BLOCK_MAIN] == b"\xff" * nl.BLOCK_MAIN
            if not blank:
                problems.append(
                    f"block {index} contains neither a valid {stride} Boot0 copy "
                    f"nor blank erase state")
        else:
            problems.append(
                f"block {index} matches {block_report['matched_strides']} but the "
                f"declared stride is {stride}")
    if copies < 1:
        problems.append(f"no valid Boot0 copy at the declared stride {stride!r}")
    if problems:
        raise nl.PlanError(
            f"{path}: boot0 image validation failed: " + "; ".join(problems))
    return report


def build_boot0_step(path: Path, partition: nl.Partition, bad_blocks: frozenset,
                      stride: str) -> nl.WriteStep:
    size = path.stat().st_size
    if size % nl.BLOCK_MAIN:
        raise nl.PlanError(
            f"boot0 image {path} is {size} bytes: must be a multiple of {nl.BLOCK_MAIN} "
            f"(pack the SPL with pack_boot0_nand.py first)")
    if size > partition.size:
        raise nl.PlanError(f"boot0 image {path} ({size} B) exceeds the 1 MiB Boot0 window")
    validate_boot0_content(path, stride, bad_blocks, size // nl.BLOCK_MAIN)
    return nl.build_step("boot0", partition.start, size, path, "fixed", bad_blocks,
                         partition=partition,
                         note=f"stride={stride}; packed Boot0 window, copies at fixed blocks")


# ---------------------------------------------------------------------------
# Plan builder
# ---------------------------------------------------------------------------
def build_flash_plan(writes: Sequence[Tuple[str, Path]],
                     custom_partitions: Sequence[Tuple[str, int, int]] = (),
                     raw_writes: Sequence[Tuple[int, Path]] = (),
                     bad_blocks: Iterable[int] = (),
                     boot0_stride: str = "full_page",
                     spl_mode: Optional[str] = None,
                     metadata: Optional[Dict[str, object]] = None,
                     layout: str = nl.DEFAULT_LAYOUT) -> nl.NandPlan:
    """Build a fully guarded, bad-block-aware write plan.

    ``writes`` are (partition-label, file) pairs for the fixed (or custom)
    partitions.  ``custom_partitions`` are (label, start, size) -- creating
    one with a sacred name or a sacred overlap fails loudly.  ``raw_writes``
    are (block-aligned start, file) writes outside any named partition.
    """
    fixed_parts = nl.partitions_for_layout(layout)
    fixed_by_label = {p.label: p for p in fixed_parts}
    bad = frozenset(bad_blocks)
    customs: Dict[str, nl.Partition] = {}
    for label, start, size in custom_partitions:
        # Fails loudly on the secure_storage/mtd2 name and on any overlap
        # with 0x00400000..0x00500000, before anything else happens.
        nl.assert_region_writable(label, start, size)
        if label in customs:
            raise nl.PlanError(f"duplicate custom partition {label!r}")
        customs[label] = nl.Partition(label, None, start, size)

    steps: List[nl.WriteStep] = []
    for label, path in writes:
        path = Path(path)
        partition = customs.get(label) or fixed_by_label.get(label)
        if partition is None:
            raise nl.PlanError(
                f"unknown partition {label!r} for layout {layout!r}; use one of "
                f"{sorted(fixed_by_label)} or define it with --custom-partition")
        if partition.sacred or not partition.writable:
            raise nl.SecureStorageViolation(
                f"REFUSED: write target {label!r} is the sacred read-only "
                f"secure_storage region 0x{nl.SACRED_START:08x}..0x{nl.SACRED_END:08x} "
                f"(blocks {nl.SACRED_FIRST_BLOCK}..{nl.SACRED_LAST_BLOCK})")
        if label == "boot0" and partition is fixed_by_label["boot0"]:
            steps.append(build_boot0_step(path, partition, bad, boot0_stride))
        else:
            size = path.stat().st_size
            needed = (size + nl.BLOCK_MAIN - 1) // nl.BLOCK_MAIN
            if needed > partition.block_count:
                raise nl.PlanError(
                    f"{label}: image {path} ({size} B) needs {needed} blocks but the "
                    f"partition only has {partition.block_count}")
            steps.append(nl.build_step(label, partition.start, size, path, "stream", bad,
                                       partition=partition, pool=partition.blocks))

    for start, path in raw_writes:
        path = Path(path)
        size = path.stat().st_size
        if size % nl.BLOCK_MAIN:
            raise nl.PlanError(
                f"raw write at 0x{start:x}: size must be a multiple of {nl.BLOCK_MAIN}")
        label = f"raw@0x{start:08x}"
        containing = None
        for fixed in fixed_parts:
            if fixed.start <= start and start + size <= fixed.end:
                containing = fixed
                break
        if containing is not None and (containing.sacred or not containing.writable):
            raise nl.SecureStorageViolation(
                f"REFUSED: raw write at 0x{start:x} falls inside the sacred "
                f"secure_storage region")
        steps.append(nl.build_step(label, start, size, path, "stream", bad,
                                    partition=containing))

    if not steps:
        raise nl.PlanError(
            "nothing to write: pass at least one of --boot0-file/--uboot-file/"
            "--fit-a-file/--fit-b-file/--ubi-file/--custom-write/--raw-write")
    nl.assert_steps_disjoint(steps)

    meta = {
        "tool": "plan_and_flash_nand.py",
        "device": "FORESEE F35SQA001G (2048+64 B pages, 64 pages/block, 1024 blocks)",
        "layout": layout,
        "boot0_stride": boot0_stride,
        "spl_mode": spl_mode,
        "partitions": [p.to_dict() for p in fixed_parts],
    }
    if metadata:
        meta.update(metadata)
    return nl.NandPlan(steps=steps, bad_blocks=bad, metadata=meta)


# ---------------------------------------------------------------------------
# Apply gating
# ---------------------------------------------------------------------------
def check_apply_gating(args: argparse.Namespace) -> List[str]:
    """Real writes are impossible without the explicit safety flag set."""
    missing: List[str] = []
    if not getattr(args, "i_acknowledge_nand_write", False):
        missing.append("--i-acknowledge-nand-write")
    sha = getattr(args, "backup_sha256", None)
    if not sha or not re.fullmatch(r"[0-9a-fA-F]{64}", str(sha)):
        missing.append("--backup-sha256 <64 hex chars of the verified full raw NAND backup>")
    if not getattr(args, "boot0_stride", None):
        missing.append("--boot0-stride full_page|brom_1024_per_page (explicit, no default)")
    if getattr(args, "spl_mode", None) not in SPL_MODES:
        missing.append("--spl-mode 5sfel|gp2only")
    return missing


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _parse_custom_partition(spec: str) -> Tuple[str, int, int]:
    parts = [p.strip() for p in spec.split(",")]
    if len(parts) != 3:
        raise nl.PlanError(f"--custom-partition expects LABEL,START,SIZE (hex ok), got {spec!r}")
    label, start, size = parts
    return label, nl.parse_int(start), nl.parse_int(size)


def _parse_raw_write(spec: str) -> Tuple[int, Path]:
    start_str, _, path = spec.partition("=")
    if not path:
        raise nl.PlanError(f"--raw-write expects START=PATH, got {spec!r}")
    return nl.parse_int(start_str), Path(path)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--boot0-file", type=Path, help="packed Boot0 window (pack_boot0_nand.py output)")
    parser.add_argument("--uboot-file", type=Path)
    parser.add_argument("--fit-a-file", type=Path)
    parser.add_argument("--fit-b-file", type=Path)
    parser.add_argument("--layout", choices=tuple(sorted(nl.LAYOUT_PARTITIONS)),
                        default=nl.DEFAULT_LAYOUT,
                        help="MTD5 partition layout: stage-n1 ('ubi', default, matches live dongle) "
                             "or yocto ('persist', matches v851se-yunlian.dts)")
    parser.add_argument("--ubi-file", type=Path,
                        help="UBI image written to mtd5 ('ubi' for stage-n1, 'persist' for yocto)")
    parser.add_argument("--custom-partition", action="append", default=[],
                        metavar="LABEL,START,SIZE",
                        help="define an extra (or relocated) partition; sacred names/ranges are refused")
    parser.add_argument("--custom-write", action="append", default=[], metavar="LABEL=PATH",
                        help="write PATH to a fixed or custom partition LABEL")
    parser.add_argument("--raw-write", action="append", default=[], metavar="START=PATH",
                        help="block-aligned raw write at a byte offset (sacred ranges refused)")
    parser.add_argument("--bad-blocks", default="",
                        help="factory bad blocks, e.g. '12' or '3,7-9,0x40'")
    parser.add_argument("--boot0-stride", choices=nl.BOOT0_STRIDES, default=None,
                        help="explicit Boot0 stride; required (not defaulted) for --apply")
    parser.add_argument("--spl-mode", choices=SPL_MODES, default=None,
                        help="SPL provenance: 5sfel (5s FEL-window build) or gp2only; required for --apply")
    parser.add_argument("--backup-sha256", default=None,
                        help="SHA-256 of your verified full raw NAND backup; required for --apply")
    parser.add_argument("--i-acknowledge-nand-write", action="store_true",
                        help="explicit acknowledgement that --apply really writes NAND")
    parser.add_argument("--apply", action="store_true",
                        help="execute the plan (offline rehearsal via --simulate-device)")
    parser.add_argument("--simulate-device", type=Path,
                        help="128 MiB file-backed rehearsal device for --apply (no live backend exists)")
    parser.add_argument("--out-script-dir", type=Path,
                        help="emit a target shell/PowerShell execution script (valid plans only)")
    parser.add_argument("--script", choices=("sh", "ps1", "both"), default="both")
    args = parser.parse_args(argv)

    writes: List[Tuple[str, Path]] = []
    if args.boot0_file:
        writes.append(("boot0", args.boot0_file))
    if args.uboot_file:
        writes.append(("uboot", args.uboot_file))
    if args.fit_a_file:
        writes.append(("fit_a", args.fit_a_file))
    if args.fit_b_file:
        writes.append(("fit_b", args.fit_b_file))
    if args.ubi_file:
        writes.append((nl.mtd5_label_for_layout(args.layout), args.ubi_file))
    for custom in args.custom_write:
        label, _, path = custom.partition("=")
        if not path:
            print(f"plan_and_flash_nand: REFUSED: --custom-write expects LABEL=PATH, got {custom!r}",
                  file=sys.stderr)
            return 2
        writes.append((label.strip(), Path(path)))

    try:
        bad_blocks = nl.parse_block_spec(args.bad_blocks)
        custom_partitions = [_parse_custom_partition(spec) for spec in args.custom_partition]
        raw_writes = [_parse_raw_write(spec) for spec in args.raw_write]
        plan = build_flash_plan(
            writes, custom_partitions, raw_writes, bad_blocks,
            boot0_stride=args.boot0_stride or "full_page",
            spl_mode=args.spl_mode,
            metadata={"apply_requested": args.apply,
                      "backup_sha256": (args.backup_sha256 or "").lower() or None},
            layout=args.layout)
    except (nl.SecureStorageViolation, nl.PlanError, nl.Boot0Error, OSError) as exc:
        print(f"plan_and_flash_nand: REFUSED: {exc}", file=sys.stderr)
        return 2

    if args.out_script_dir:
        kinds = ("sh", "ps1") if args.script == "both" else (args.script,)
        try:
            emitted = nl.emit_target_scripts(plan, args.out_script_dir, kinds=kinds)
        except (nl.PlanError, nl.SecureStorageViolation) as exc:
            print(f"plan_and_flash_nand: REFUSED to emit scripts: {exc}", file=sys.stderr)
            return 2
        for name, path in emitted.items():
            print(f"emitted target script: {path}", file=sys.stderr)

    if not args.apply:
        print(json.dumps(plan.to_dict(), indent=2))
        return 0

    # --apply path: hard gating, then offline execution only.
    missing = check_apply_gating(args)
    if missing:
        print("plan_and_flash_nand: REFUSED: real writes require ALL of the following:",
              file=sys.stderr)
        for flag in missing:
            print(f"  {flag}", file=sys.stderr)
        return 2
    if not args.simulate_device:
        print(
            "plan_and_flash_nand: REFUSED: no live USB/xfel/jLap backend exists in this "
            "offline tool. Re-run with --simulate-device FILE for a file-backed rehearsal, "
            "or use the emitted target script on the device itself.",
            file=sys.stderr)
        return 2

    device = nl.FileBackedNandDevice(args.simulate_device, layout=args.layout)
    try:
        executor = nl.NandExecutor(device, layout=args.layout)
        report = executor.execute(plan)
    except (nl.PreflightError, nl.ReadBackMismatch, nl.SecureStorageViolation,
            RuntimeError) as exc:
        print(f"plan_and_flash_nand: EXECUTION FAILED: {exc}", file=sys.stderr)
        return 1
    finally:
        device.close()
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
