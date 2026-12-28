#!/usr/bin/env python3
"""Check the first eight raw SPI-NAND blocks for Allwinner Boot0 images."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import struct

MAGIC = b"eGON.BT0"
STAMP_VALUE = 0x5F0A6C39
HEADER_SIZE = 0x14
BOOT_BLOCKS = 8
BROM_PAGE_BYTES = 1024


def checksum(image: bytes) -> int:
    words = struct.iter_unpack("<I", image)
    return (sum(word for (word,) in words) - struct.unpack_from("<I", image, 0x0C)[0]
            + STAMP_VALUE) & 0xFFFFFFFF


def examine_image(data: bytes) -> dict:
    result = {
        "arm_branch": False, "magic_match": False, "length": None,
        "checksum_pass": None, "sha256": None,
    }
    if len(data) < HEADER_SIZE:
        return result
    insn, magic, stored, length = struct.unpack_from("<I8sII", data)
    result.update(arm_branch=insn & 0xFF000000 == 0xEA000000,
                  magic_match=magic == MAGIC, length=length)
    if not (result["arm_branch"] and result["magic_match"] and
            HEADER_SIZE <= length <= len(data) and length % 4 == 0):
        return result
    image = data[:length]
    result["checksum_pass"] = stored == checksum(image)
    if result["checksum_pass"]:
        result["sha256"] = hashlib.sha256(image).hexdigest()
    return result


def validate_geometry(page_size: int, spare_size: int, pages_per_block: int) -> None:
    if not BROM_PAGE_BYTES <= page_size <= 16384 or not 1 <= spare_size <= 1024:
        raise ValueError("invalid page size or missing spare area")
    if not 2 <= pages_per_block <= 1024:
        raise ValueError("pages per block must be from 2 through 1024")


def read_manifest(path: Path, max_page: int) -> dict[int, dict]:
    records = {}
    with path.open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            entry = json.loads(line)
            if (not isinstance(entry, dict) or type(entry.get("page")) is not int
                    or entry["page"] < 0):
                raise ValueError(f"manifest line {line_no}: invalid page index")
            page = entry["page"]
            if page >= max_page:
                continue
            if page in records:
                raise ValueError(f"manifest line {line_no}: duplicate page {page}")
            status = entry.get("ecc_status")
            ecc_class = entry.get("ecc_class")
            if type(status) is not int or not 0 <= status <= 255:
                raise ValueError(f"manifest line {line_no}: invalid ECC status")
            if ecc_class is not None and ecc_class not in ("clean", "corrected", "uncorrectable", "unknown"):
                raise ValueError(f"manifest line {line_no}: invalid ECC class")
            records[page] = entry
    return records


def verify_boot0_raw_layout(
    raw: bytes,
    page_size: int,
    spare_size: int,
    pages_per_block: int = 64,
    manifest: Path | None = None,
) -> dict:
    validate_geometry(page_size, spare_size, pages_per_block)
    stride = page_size + spare_size
    raw = memoryview(raw)[:BOOT_BLOCKS * pages_per_block * stride]
    if len(raw) % stride:
        raise ValueError("dump ends within a raw page")
    records = read_manifest(Path(manifest), BOOT_BLOCKS * pages_per_block) if manifest is not None else None

    blocks = []
    for index in range(BOOT_BLOCKS):
        first_page = index * pages_per_block
        block = raw[first_page * stride:(first_page + pages_per_block) * stride]
        count = len(block) // stride
        markers = [block[p * stride + page_size] if p < count else None for p in (0, 1)]
        bad_block = any(marker is not None and marker != 0xFF for marker in markers)
        all_markers_present = all(marker is not None for marker in markers)
        images = {}
        matched = []
        for name, width in (("brom_1024_per_page", BROM_PAGE_BYTES), ("full_page", page_size)):
            data = b"".join(block[i:i + width] for i in range(0, len(block), stride))
            result = examine_image(data)
            result["valid"] = bool(result["checksum_pass"] and all_markers_present and not bad_block)
            if result["valid"]:
                matched.append(name)
            images[name] = result

        report = {
            "block": index, "pages_available": count, "complete_block": count == pages_per_block,
            "factory_bad_block": bad_block if bad_block or all_markers_present else None,
            "factory_bad_block_markers": markers, "matched_strides": matched, "strides": images,
        }
        if records is not None:
            classes, statuses = Counter(), Counter()
            missing = 0
            for page in range(first_page, first_page + count):
                entry = records.get(page)
                if entry is None:
                    missing += 1
                    continue
                raw_page = block[(page - first_page) * stride:(page - first_page + 1) * stride]
                if "page_sha256" in entry and entry["page_sha256"] != hashlib.sha256(raw_page).hexdigest():
                    raise ValueError(f"manifest hash does not match raw page {page}")
                if "transfer_bytes" in entry and entry["transfer_bytes"] != stride:
                    raise ValueError(f"manifest size does not match raw page {page}")
                statuses[f'0x{entry["ecc_status"]:02x}'] += 1
                if entry.get("ecc_class") is not None:
                    classes[entry["ecc_class"]] += 1
            report["ecc_summary"] = {"classes": dict(classes), "statuses": dict(statuses), "missing": missing}
        blocks.append(report)

    return {
        "page_size": page_size, "spare_size": spare_size, "pages_per_block": pages_per_block,
        "valid_copies": sum(bool(block["matched_strides"]) for block in blocks), "blocks": blocks,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dump", type=Path)
    parser.add_argument("--page-size", type=int, required=True)
    parser.add_argument("--spare-size", type=int, required=True)
    parser.add_argument("--pages-per-block", type=int, default=64)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    try:
        validate_geometry(args.page_size, args.spare_size, args.pages_per_block)
        with args.dump.open("rb") as stream:
            data = stream.read(BOOT_BLOCKS * args.pages_per_block * (args.page_size + args.spare_size))
        report = verify_boot0_raw_layout(data, args.page_size, args.spare_size,
                                         args.pages_per_block, args.manifest)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(report, indent=2))
    return int(report["valid_copies"] == 0)


if __name__ == "__main__":
    raise SystemExit(main())
