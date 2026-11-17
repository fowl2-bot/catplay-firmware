#!/usr/bin/env python3
"""Inspect a private flattened device tree without dumping arbitrary properties.

Example:
  python3 dtb-summary.py /path/to/private-stock.dtb --match 'wlan|mmc|i2c'

Only a small explicit allowlist of properties is printed. Do not commit stock
DTBs: a vendor FDT can contain device-specific or proprietary information.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import struct


BEGIN_NODE, END_NODE, PROP, NOP, END = 1, 2, 3, 4, 9
DEFAULT_MATCH = r"wlan|wifi|bluetooth|rfkill|mmc|sdc|uart|serial|spi|nand|flash|i2c|twi|mfi|usb|regulator|g2d|cedar|video|ve"
VISIBLE_PROPS = {
    "compatible", "status", "device_type", "pins", "function",
    "clock-frequency", "bus-width", "spi-max-frequency",
    "spi-rx-bus-width", "spi-tx-bus-width", "dr_mode",
    "reset-gpios", "enable-gpios", "gpio", "interrupts",
}


def padded(offset: int) -> int:
    return (offset + 3) & ~3


def parse_dtb(blob: bytes) -> dict[str, dict[str, bytes]]:
    if len(blob) < 40:
        raise ValueError("file too short to contain an FDT header")
    (magic, total, off_struct, off_strings, _off_reserved,
     version, last_comp, _boot_cpu, size_strings, size_struct) = struct.unpack_from(">10I", blob)
    if magic != 0xD00DFEED:
        raise ValueError("not a flattened device tree")
    if version < 16 or last_comp > version:
        raise ValueError(f"unsupported FDT version {version} (compatible {last_comp})")
    if total > len(blob) or off_struct + size_struct > total or off_strings + size_strings > total:
        raise ValueError("invalid FDT section bounds")

    pos = off_struct
    struct_end = off_struct + size_struct
    strings_end = off_strings + size_strings
    stack: list[str] = []
    nodes: dict[str, dict[str, bytes]] = {}
    ended = False
    while pos + 4 <= struct_end:
        token = struct.unpack_from(">I", blob, pos)[0]
        pos += 4
        if token == BEGIN_NODE:
            end = blob.find(b"\0", pos, struct_end)
            if end < 0:
                raise ValueError("unterminated node name")
            name = blob[pos:end].decode("utf-8", "replace")
            path = (stack[-1].rstrip("/") + "/" + name) if stack else "/"
            nodes[path] = {}
            stack.append(path)
            pos = padded(end + 1)
        elif token == END_NODE:
            if not stack:
                raise ValueError("unmatched END_NODE")
            stack.pop()
        elif token == PROP:
            if not stack or pos + 8 > struct_end:
                raise ValueError("property outside node or truncated header")
            size, name_off = struct.unpack_from(">2I", blob, pos)
            pos += 8
            if name_off >= size_strings or pos + size > struct_end:
                raise ValueError("out-of-range property")
            start = off_strings + name_off
            stop = blob.find(b"\0", start, strings_end)
            if stop < 0:
                raise ValueError("unterminated property name")
            name = blob[start:stop].decode("ascii", "replace")
            nodes[stack[-1]][name] = blob[pos:pos + size]
            pos = padded(pos + size)
        elif token == NOP:
            continue
        elif token == END:
            if stack:
                raise ValueError("FDT ended with unclosed nodes")
            ended = True
            break
        else:
            raise ValueError(f"unknown FDT token {token:#x}")
    if not ended:
        raise ValueError("FDT_END token missing")
    return nodes


def strings(raw: bytes) -> str:
    parts = [s.decode("utf-8", "replace") for s in raw.split(b"\0") if s]
    return ",".join(parts[:5])[:180]


def cells(raw: bytes) -> str:
    if len(raw) % 4:
        return f"<{len(raw)} raw bytes>"
    return " ".join(f"0x{x:x}" for x in struct.unpack(">" + "I" * (len(raw) // 4), raw[:(len(raw) // 4) * 4])[:12])


def small_int(raw: bytes) -> int:
    return int.from_bytes(raw, "big")


def print_summary(nodes: dict[str, dict[str, bytes]], pattern: str) -> None:
    root = nodes.get("/", {})
    print("Root model:", strings(root.get("model", b"")) or "(absent)")
    print("Root compatible:", strings(root.get("compatible", b"")) or "(absent)")
    address_cells = small_int(root.get("#address-cells", b"\0\0\0\1"))
    size_cells = small_int(root.get("#size-cells", b"\0\0\0\1"))
    print(f"Root address/size cells: {address_cells}/{size_cells}")
    stride = 4 * (address_cells + size_cells)
    for path, props in nodes.items():
        if path.startswith("/memory") or props.get("device_type", b"").startswith(b"memory"):
            reg = props.get("reg", b"")
            if 1 <= address_cells <= 2 and 1 <= size_cells <= 2 and stride and len(reg) % stride == 0:
                chunks = [reg[i:i+stride] for i in range(0, len(reg), stride)]
                for chunk in chunks:
                    base = small_int(chunk[:address_cells*4])
                    size = small_int(chunk[address_cells*4:])
                    print(f"RAM {path}: {base:#x} + {size:#x} ({size // 1048576} MiB)")
            else:
                print(f"RAM {path}: opaque {len(reg)}-byte reg; inspect locally")
    selected = re.compile(pattern, re.I)
    # Device trees use integer phandles for pinctrl references. Resolve only
    # pin names, never arbitrary properties of the referenced vendor node.
    by_phandle = {}
    for path, props in nodes.items():
        raw = props.get("phandle") or props.get("linux,phandle")
        if raw is not None and len(raw) == 4:
            by_phandle[small_int(raw)] = props

    for path, props in nodes.items():
        if not selected.search(path):
            continue
        safe = []
        for name in ("compatible", "status", "device_type", "pins", "function", "dr_mode",
                     "clock-frequency", "bus-width", "spi-max-frequency", "spi-rx-bus-width",
                     "spi-tx-bus-width", "reset-gpios", "enable-gpios", "gpio", "interrupts"):
            if name not in props or name not in VISIBLE_PROPS:
                continue
            val = props[name]
            rendered = strings(val) if name in ("compatible", "status", "device_type", "pins", "function", "dr_mode") else cells(val)
            safe.append(f"{name}={rendered}")
        links = props.get("pinctrl-0", b"")
        if links and len(links) % 4 == 0:
            groups = []
            for idx in range(0, min(len(links), 4 * 8), 4):
                target = by_phandle.get(small_int(links[idx:idx + 4]), {})
                pins = target.get("allwinner,pins") or target.get("pins")
                if pins:
                    groups.append(strings(pins))
            if groups:
                safe.append("pinctrl-0=" + " | ".join(groups))
        print(path + (": " + "; ".join(safe) if safe else ""))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dtb", type=Path, help="private device-tree blob")
    parser.add_argument("--match", default=DEFAULT_MATCH, help="regex matching node paths")
    args = parser.parse_args()
    print_summary(parse_dtb(args.dtb.read_bytes()), args.match)


if __name__ == "__main__":
    main()
