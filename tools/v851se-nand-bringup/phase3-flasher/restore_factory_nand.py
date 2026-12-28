#!/usr/bin/env python3
"""Restore a factory F35SQA001G NAND image from a verified raw backup.

Input: the verified dual-pass raw main+OOB backup (138,412,032 bytes =
1024 blocks x 64 pages x (2048+64)) produced by the read-only
spinand-reader tooling, plus an optional SHA-256 assertion and a factory
bad-block list.

The restore pipeline:

1. verify the backup size (and the optional SHA-256 assertion),
2. extract clean ECC-stripped main-area images for
   * boot0  (0x00000000..0x00100000, blocks   0..7),
   * uboot  (0x00100000..0x00400000, blocks   8..31),
   * the post-secure_storage region (0x00500000..0x08000000, blocks 40..1023),
   -- the secure_storage region (0x00400000..0x00500000, blocks 32..39) is
   NEVER extracted and NEVER written. There is no code path that emits it.
3. validate the extracted Boot0 window with the live-dump checker
   (verify_boot0_raw_layout from ../spinand-reader),
4. build a guarded restore plan (same IRONCLAD secure_storage guards as
   plan_and_flash_nand.py) and execute it dry-run by default, with
   per-partition read-back SHA-256 verification when --apply is given.

Real writes additionally require --i-acknowledge-nand-write, a matching
--backup-sha256 and --simulate-device FILE (offline file-backed
rehearsal; there is no live backend in this tool). A before/after
snapshot comparison re-asserts that secure_storage stayed untouched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import mmap
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
import nand_lib as nl  # noqa: E402

# Extraction regions: (device byte offset, length). secure_storage is
# deliberately absent -- it is skipped ALWAYS and never emitted.
# post_secure spans fit_a + fit_b + mtd5 ('ubi' in stage-n1, 'persist' in yocto):
# 0x00500000..0x08000000 (123 MiB).
EXTRACT_REGIONS: Tuple[Tuple[str, int, int], ...] = (
    ("boot0", 0x00000000, 0x00100000),
    ("uboot", 0x00100000, 0x00300000),
    # 0x00400000..0x00500000 (secure_storage) is SKIPPED, always.
    ("post_secure", 0x00500000, 0x07B00000),
)
_SECURE_SKIPPED_NOTE = (
    "secure_storage 0x00400000..0x00500000 (blocks 32..39, mtd2) is skipped "
    "always: never extracted, never written")


def verify_backup_size(path: Path) -> None:
    size = path.stat().st_size
    if size != nl.RAW_TOTAL:
        raise nl.BackupError(
            f"{path}: raw backup must be exactly {nl.RAW_TOTAL} bytes "
            f"(1024 x 64 x {nl.RAW_STRIDE}), got {size}")


def verify_backup_sha256(path: Path, expected: str) -> None:
    if not re.fullmatch(r"[0-9a-fA-F]{64}", str(expected or "")):
        raise nl.BackupError("--backup-sha256 must be 64 hex characters")
    actual = nl.sha256_file(path)
    if actual != expected.lower():
        raise nl.BackupError(
            f"{path}: backup SHA-256 mismatch: expected {expected.lower()}, got {actual}")
    return None


def extract_main_regions(raw_path: Path, out_dir: Path) -> Dict[str, Path]:
    """Strip the spare/ECC area and extract clean main images.

    Returns {region: path}. The secure_storage region has no entry: there
    is no code path in this function that ever reads it into an output.
    """
    verify_backup_size(raw_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    results: Dict[str, Path] = {}
    with open(raw_path, "rb") as stream:
        mm = mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            for label, start, length in EXTRACT_REGIONS:
                out = bytearray(length)
                pages = length // nl.PAGE_SIZE
                first_page = start // nl.PAGE_SIZE
                for index in range(pages):
                    roff = (first_page + index) * nl.RAW_STRIDE
                    out[index * nl.PAGE_SIZE:(index + 1) * nl.PAGE_SIZE] = \
                        mm[roff:roff + nl.PAGE_SIZE]
                target = out_dir / f"{label}_main.bin"
                target.write_bytes(bytes(out))
                results[label] = target
        finally:
            mm.close()
    return results


def validate_extracted_boot0(boot0_main: Path, bad_blocks: Iterable[int]) -> dict:
    """Run the live-dump Boot0 checker over the extracted window."""
    vm = nl.verify_module()
    main = boot0_main.read_bytes()
    bad_in_window = sorted(set(bad_blocks) & set(range(8)))
    wrapped = nl.wrap_boot0_main_with_spare(main, bad_in_window)
    report = vm.verify_boot0_raw_layout(wrapped, nl.PAGE_SIZE, nl.SPARE_SIZE, nl.PAGES_PER_BLOCK)
    if report["valid_copies"] < 1:
        raise nl.BackupError(
            f"{boot0_main}: the backup's Boot0 window contains no valid eGON.BT0 "
            f"copy at any known stride; refusing to restore a dead Boot0")
    return report


def build_restore_plan(paths: Dict[str, Path], bad_blocks: Iterable[int],
                       boot0_report: Optional[dict] = None,
                       metadata: Optional[Dict[str, object]] = None,
                       layout: str = nl.DEFAULT_LAYOUT) -> nl.NandPlan:
    """Build the guarded restore plan (dry-run executable, read-back verified)."""
    fixed_parts = nl.partitions_for_layout(layout)
    fixed_by_label = {p.label: p for p in fixed_parts}
    mtd5_label = nl.mtd5_label_for_layout(layout)
    bad = frozenset(bad_blocks)
    boot0_part = fixed_by_label["boot0"]
    uboot_part = fixed_by_label["uboot"]
    fit_a_part = fixed_by_label["fit_a"]
    fit_b_part = fixed_by_label["fit_b"]
    mtd5_part = fixed_by_label[mtd5_label]

    # All step builds re-assert the IRONCLAD sacred guards internally
    # (label check + assigned-block span check inside nand_lib.build_step).
    steps: List[nl.WriteStep] = [
        nl.build_step("boot0", boot0_part.start, boot0_part.size, paths["boot0"],
                      "fixed", bad, partition=boot0_part,
                      note="factory Boot0 window restored verbatim from the raw backup"),
        nl.build_step("uboot", uboot_part.start, uboot_part.size, paths["uboot"],
                      "preserve", bad, partition=uboot_part,
                      note="factory U-Boot window restored verbatim at physical block positions"),
        nl.build_step("fit_a", fit_a_part.start, fit_a_part.size, paths["post_secure"],
                      "preserve", bad, partition=fit_a_part, source_offset=0x0000000,
                      note="post-secure_storage region slice 1/3 (preserve block positions)"),
        nl.build_step("fit_b", fit_b_part.start, fit_b_part.size, paths["post_secure"],
                      "preserve", bad, partition=fit_b_part, source_offset=0x1000000,
                      note="post-secure_storage region slice 2/3 (preserve block positions)"),
        nl.build_step(mtd5_label, mtd5_part.start, mtd5_part.size, paths["post_secure"],
                      "preserve", bad, partition=mtd5_part, source_offset=0x2000000,
                      note="post-secure_storage region slice 3/3 (skip factory bad block at same index)"),
    ]
    nl.assert_steps_disjoint(steps)

    meta = {
        "tool": "restore_factory_nand.py",
        "device": "FORESEE F35SQA001G (2048+64 B pages, 64 pages/block, 1024 blocks)",
        "layout": layout,
        "secure_storage_policy": _SECURE_SKIPPED_NOTE,
        "partitions": [p.to_dict() for p in fixed_parts],
        "boot0_valid_copies": (boot0_report or {}).get("valid_copies"),
    }
    if metadata:
        meta.update(metadata)
    return nl.NandPlan(steps=steps, bad_blocks=bad, metadata=meta)


def sacred_main_snapshot(device) -> bytes:
    """Main-area snapshot of the sacred region, for before/after comparison."""
    first_page = nl.SACRED_START // nl.PAGE_SIZE
    count = (nl.SACRED_END - nl.SACRED_START) // nl.PAGE_SIZE
    return b"".join(device.read_page(first_page + i) for i in range(count))


def check_apply_gating(args: argparse.Namespace, backup_path: Path) -> List[str]:
    missing: List[str] = []
    if not getattr(args, "i_acknowledge_nand_write", False):
        missing.append("--i-acknowledge-nand-write")
    sha = getattr(args, "backup_sha256", None)
    if not sha or not re.fullmatch(r"[0-9a-fA-F]{64}", str(sha)):
        missing.append("--backup-sha256 <64 hex chars of the verified raw backup>")
    else:
        verify_backup_sha256(backup_path, sha)
    return missing


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--backup", type=Path, required=True,
                        help="verified dual-pass raw main+OOB backup (138,412,032 B)")
    parser.add_argument("--backup-sha256", default=None,
                        help="assert the backup SHA-256 (required for --apply)")
    parser.add_argument("--bad-blocks", default="",
                        help="factory bad blocks seen in the backup, e.g. '12' or '3,7-9'")
    parser.add_argument("--out-dir", type=Path, default=None,
                        help="directory for the extracted main images (default: next to the backup)")
    parser.add_argument("--apply", action="store_true",
                        help="execute the restore plan (offline rehearsal via --simulate-device)")
    parser.add_argument("--i-acknowledge-nand-write", action="store_true",
                        help="explicit acknowledgement that --apply really writes NAND")
    parser.add_argument("--simulate-device", type=Path,
                        help="128 MiB file-backed rehearsal device for --apply")
    parser.add_argument("--out-script-dir", type=Path,
                        help="emit a target shell/PowerShell restore script (valid plans only)")
    parser.add_argument("--layout", choices=tuple(sorted(nl.LAYOUT_PARTITIONS)),
                        default=nl.DEFAULT_LAYOUT,
                        help="MTD5 partition layout: stage-n1 ('ubi', default, matches live dongle) "
                             "or yocto ('persist', matches v851se-yunlian.dts)")
    parser.add_argument("--script", choices=("sh", "ps1", "both"), default="both")
    args = parser.parse_args(argv)

    out_dir = args.out_dir or args.backup.parent / "restore-extract"
    try:
        if args.backup_sha256:
            verify_backup_sha256(args.backup, args.backup_sha256)
        bad_blocks = nl.parse_block_spec(args.bad_blocks)
        paths = extract_main_regions(args.backup, out_dir)
        boot0_report = validate_extracted_boot0(paths["boot0"], bad_blocks)
        plan = build_restore_plan(paths, bad_blocks, boot0_report,
                                 metadata={"apply_requested": args.apply,
                                           "out_dir": str(out_dir)},
                                 layout=args.layout)
    except (nl.BackupError, nl.SecureStorageViolation, nl.PlanError,
            nl.Boot0Error, OSError) as exc:
        print(f"restore_factory_nand: REFUSED: {exc}", file=sys.stderr)
        return 2

    print(f"extracted clean main images to {out_dir} "
          f"(secure_storage skipped, always)", file=sys.stderr)

    if args.out_script_dir:
        kinds = ("sh", "ps1") if args.script == "both" else (args.script,)
        try:
            emitted = nl.emit_target_scripts(plan, args.out_script_dir, kinds=kinds,
                                             title="Phase-3 factory NAND restore plan")
        except (nl.PlanError, nl.SecureStorageViolation) as exc:
            print(f"restore_factory_nand: REFUSED to emit scripts: {exc}", file=sys.stderr)
            return 2
        for name, path in emitted.items():
            print(f"emitted target script: {path}", file=sys.stderr)

    if not args.apply:
        print(json.dumps(plan.to_dict(), indent=2))
        return 0

    try:
        missing = check_apply_gating(args, args.backup)
    except nl.BackupError as exc:
        print(f"restore_factory_nand: REFUSED: {exc}", file=sys.stderr)
        return 2
    if missing:
        print("restore_factory_nand: REFUSED: real writes require ALL of the following:",
              file=sys.stderr)
        for flag in missing:
            print(f"  {flag}", file=sys.stderr)
        print("  plus --simulate-device FILE (no live backend exists in this offline tool)",
              file=sys.stderr)
        return 2
    if not args.simulate_device:
        print(
            "restore_factory_nand: REFUSED: no live USB/xfel/jLap backend exists in this "
            "offline tool. Re-run with --simulate-device FILE for a file-backed rehearsal, "
            "or use the emitted target script on the device itself.",
            file=sys.stderr)
        return 2

    device = nl.FileBackedNandDevice(args.simulate_device, layout=args.layout)
    try:
        before = sacred_main_snapshot(device)
        executor = nl.NandExecutor(device, layout=args.layout)
        report = executor.execute(plan)
        after = sacred_main_snapshot(device)
        if before != after:
            raise nl.SecureStorageViolation(
                "secure_storage changed during restore; this should be impossible -- "
                "aborting with the device left in its post-write state")
        report["secure_storage_untouched"] = True
    except (nl.PreflightError, nl.ReadBackMismatch, nl.SecureStorageViolation,
            RuntimeError) as exc:
        print(f"restore_factory_nand: EXECUTION FAILED: {exc}", file=sys.stderr)
        return 1
    finally:
        device.close()
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
