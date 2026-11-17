#!/usr/bin/env python3
"""Verify and assemble private, read-only V851SE sys captures.

The two completed passes are preserved separately. Never combine changing
live-UBI erase blocks into a single synthetic backup.

This only handles ECC-corrected data from /dev/mtd3ro; OOB, original bad-block
mapping, boot-ROM NAND formatting and a tested restore procedure are absent.
Outputs must remain outside repositories, CI caches and public artifacts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile

CHUNKS = 492
CHUNK_SIZE = 262144
TOTAL_BYTES = CHUNKS * CHUNK_SIZE
UBI_MAGIC = b"UBI#"


def validated_chunk(directory: Path, index: int, require_ubi: bool = True) -> tuple[bytes, str]:
    path = directory / f"{index:04d}.bin"
    sidecar = Path(str(path) + ".sha256")
    if not path.is_file() or not sidecar.is_file():
        raise ValueError(f"Missing data or hash for pass {directory.name} chunk {index}")
    raw = path.read_bytes()
    if len(raw) != CHUNK_SIZE:
        raise ValueError(f"Incorrect size in pass {directory.name} chunk {index}")
    actual = hashlib.sha256(raw).hexdigest()
    if actual != sidecar.read_text(encoding="ascii").strip().lower():
        raise ValueError(f"SHA-256 mismatch in pass {directory.name} chunk {index}")
    if require_ubi and raw[:4] != UBI_MAGIC:
        raise ValueError(f"Missing UBI erase counter header at pass {directory.name} chunk {index}")
    return raw, actual


def verify_and_assemble(root: Path) -> dict:
    root = root.resolve()
    if not root.is_dir() or not (root / "pass-1").is_dir() or not (root / "pass-2").is_dir():
        raise ValueError("Need the private sys-readonly directory with both pass directories")
    originals = [root / "pass-1", root / "pass-2"]
    outputs = [root.parent / "v851se-sys-pass1-ecc-corrected.bin", root.parent / "v851se-sys-pass2-ecc-corrected.bin"]
    for out in outputs:
        if out.exists():
            raise FileExistsError(f"Refusing to overwrite existing private image: {out}")
    summaries = []
    per_chunk_hashes = [[], []]
    committed: list[Path] = []
    try:
        for pass_no, (directory, output) in enumerate(zip(originals, outputs), 1):
            # Temporary file is kept on the same private filesystem; a partial
            # output is never mistaken for a validated image.
            fd, temp_name = tempfile.mkstemp(prefix=f".sys-pass{pass_no}-", suffix=".partial", dir=root.parent)
            temp = Path(temp_name)
            total = 0
            digest = hashlib.sha256()
            try:
                with os.fdopen(fd, "wb") as dest:
                    for i in range(CHUNKS):
                        raw, sha = validated_chunk(directory, i)
                        dest.write(raw)
                        digest.update(raw)
                        total += len(raw)
                        per_chunk_hashes[pass_no-1].append(sha)
                    dest.flush()
                    os.fsync(dest.fileno())
                if total != TOTAL_BYTES:
                    raise ValueError(f"Pass {pass_no} has incorrect total size")
                os.replace(temp, output)
                committed.append(output)
                summaries.append({"pass": pass_no, "bytes": total, "sha256": digest.hexdigest(), "file": output.name})
            finally:
                temp.unlink(missing_ok=True)
        different = [i for i, (a, b) in enumerate(zip(*per_chunk_hashes)) if a != b]
        manifest = {
            "source": "/dev/mtd3ro",
            "original_physical_erase_block_bytes": CHUNK_SIZE,
            "blocks_per_pass": CHUNKS,
            "read_passes": summaries,
            "changed_erase_blocks": len(different),
            "changed_indices": different,
            "source_was_mounted_live_ubi": True,
            "warning": "Not an atomic UBI snapshot or a recovery-grade NAND image. ECC-corrected MTD payload only; no OOB/bad-block map.",
        }
        manifest_path = root.parent / "v851se-sys-two-pass-manifest.json"
        if manifest_path.exists():
            raise FileExistsError(f"Refusing to overwrite {manifest_path}")
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return manifest
    except Exception:
        # Preserve complete previously verified images if a later manifest
        # operation fails; never silently overwrite or remove an older backup.
        raise


def self_test() -> None:
    with tempfile.TemporaryDirectory(prefix="v851se-verify-") as td:
        d = Path(td)
        sample = d / "0000.bin"
        data = UBI_MAGIC + bytes(CHUNK_SIZE - 4)
        sample.write_bytes(data)
        Path(str(sample) + ".sha256").write_text(hashlib.sha256(data).hexdigest() + "\n", encoding="ascii")
        assert validated_chunk(d, 0)[1] == hashlib.sha256(data).hexdigest()
        sample.write_bytes(data[:-1])
        try:
            validated_chunk(d, 0)
        except ValueError:
            pass
        else:
            raise AssertionError("Truncated chunk was accepted")
        sample.write_bytes(data)
        sample.write_bytes(data[:50] + b"\x01" + data[51:])
        try:
            validated_chunk(d, 0)
        except ValueError:
            pass
        else:
            raise AssertionError("Corrupt chunk was accepted")
    print("Private MTD image assembly validation tests: PASS")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="Private host sys-readonly directory (outside Git)")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    else:
        if not args.root:
            parser.error("--root is required")
        summary = verify_and_assemble(args.root)
        print("Two complete independent images verified and assembled.")
        print("Bytes per image:", TOTAL_BYTES)
        print("Changing live-UBI erase blocks:", summary["changed_erase_blocks"])
        print("Private output:", args.root.parent)
        print("Images are not atomic or recovery-grade NAND backups.")


if __name__ == "__main__":
    main()
