#!/usr/bin/env python3
"""Load the bundled read-only SPI-NAND probe into V851SE FEL SRAM."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

LOAD_ADDRESS = 0x00028000
RESULT_ADDRESS = 0x00028800
MAX_PAYLOAD = RESULT_ADDRESS - LOAD_ADDRESS
PAYLOAD = Path(__file__).resolve().parent / "out" / "fel_spinand_probe_sram.bin"
RESULT = struct.Struct("<4sIII4s4s4BI")


def parse_result(data: bytes) -> dict:
    if len(data) != RESULT.size:
        raise ValueError(f"SRAM result length is {len(data)}, expected {RESULT.size}")
    magic, pc, clk, bgr, no_dummy, dummy0, a0, b0, c0, d0, status = RESULT.unpack(data)
    if magic != b"SNP1":
        raise ValueError("SRAM probe completion magic is missing or invalid")
    report = {
        "pc_cfg0_init": pc,
        "spi0_clk_init": clk,
        "spi_bgr_init": bgr,
        "status": status,
    }
    if status == 0:
        report.update(
            rdid_no_dummy=no_dummy.hex(), rdid_dummy0=dummy0.hex(),
            feat_a0=a0, feat_b0=b0, feat_c0=c0, feat_d0=d0,
            opcodes_used=["0x9f", "0x0f"],
        )
    return report


def probe(xfel: str = "xfel", runner=subprocess.run) -> dict:
    payload = PAYLOAD.read_bytes()
    if not 0 < len(payload) <= MAX_PAYLOAD or len(payload) % 4:
        raise ValueError("invalid size for the bundled ARM SRAM payload")
    # Stage the binary and clear the result in the same upload. Read it back
    # before exec to make sure a silent transport failure cannot run stale code.
    image = payload.ljust(MAX_PAYLOAD + RESULT.size, b"\0")
    with tempfile.TemporaryDirectory(prefix="fel-spinand-probe-") as tmpdir:
        upload = Path(tmpdir) / "upload.bin"
        readback = Path(tmpdir) / "readback.bin"
        result = Path(tmpdir) / "result.bin"
        upload.write_bytes(image)
        options = {"check": True, "capture_output": True, "timeout": 30}
        runner([xfel, "write", hex(LOAD_ADDRESS), str(upload)], **options)
        runner([xfel, "read", hex(LOAD_ADDRESS), str(len(image)), str(readback)], **options)
        if readback.read_bytes() != image:
            raise ValueError("SRAM payload readback did not match")
        runner([xfel, "exec", hex(LOAD_ADDRESS)], **options)
        runner([xfel, "read", hex(RESULT_ADDRESS), str(RESULT.size), str(result)], **options)
        return parse_result(result.read_bytes())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xfel", default="xfel")
    args = parser.parse_args()
    try:
        report = probe(args.xfel)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(report, indent=2))
    return int(report["status"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
