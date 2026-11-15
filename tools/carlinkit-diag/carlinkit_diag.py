#!/usr/bin/env python3
"""Read-only CarlinKit local version probe and offline firmware inventory.

Standard library only. No firmware upload, reboot, settings change, feedback,
cloud traffic, port scanning or CGI calls except getversion.cgi.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import ipaddress
import json
import re
import struct
import sys
from pathlib import Path
from typing import Any

VERSION_PATH = "/cgi-bin/getversion.cgi"
# Do not print arbitrary version-response fields: these could include identifiers.
VERSION_KEYS = (
    "system_version", "protocol_version", "product_Model", "platform", "custom", "get_showui"
)
MAX_VERSION_BYTES = 16_384
CPIO_HEADER_SIZE = 110
SQUASHFS_COMPRESSION = {1: "gzip", 2: "lzma", 3: "lzo", 4: "xz", 5: "lz4", 6: "zstd"}


class DiagnosticError(Exception):
    pass


def digest(raw: bytes, algo: str = "sha256") -> str:
    h = hashlib.new(algo)
    h.update(raw)
    return h.hexdigest()


def parse_version(raw: bytes) -> dict[str, str]:
    # Decode only metadata and discard all non-allowlisted keys.
    s = raw.decode("utf-8", errors="replace").strip(" \t\r\n\x00")
    try:
        parsed = json.loads(s)
    except json.JSONDecodeError:
        parsed = None
    pairs: dict[str, Any] = {}
    if isinstance(parsed, dict):
        pairs = parsed
    else:
        for line in re.split(r"[\r\n&]+", s):
            match = re.match(r'^\s*([A-Za-z][A-Za-z0-9_]*)\s*[:=]\s*(.*?)\s*$', line)
            if match:
                pairs[match.group(1)] = match.group(2)
    return {k: str(pairs[k])[:120] for k in VERSION_KEYS if k in pairs and isinstance(pairs[k], (str, int, bool))}


def probe(address: str, timeout: float = 4.0) -> dict[str, Any]:
    try:
        ip = ipaddress.IPv4Address(address)
    except ipaddress.AddressValueError as e:
        raise DiagnosticError("--address must be a literal IPv4 address; hostname/IPv6 are deliberately disabled") from e
    if ip.is_multicast or ip.is_unspecified or ip.is_reserved or ip.is_loopback or not ip.is_private:
        raise DiagnosticError("Refusing a non-device IPv4 address")
    conn = http.client.HTTPConnection(str(ip), timeout=timeout)
    try:
        # Exactly one GET. No redirects followed. No cookies/credentials; no remote cloud.
        conn.request("GET", VERSION_PATH, headers={"Accept": "text/plain, application/json", "Connection": "close"})
        resp = conn.getresponse()
        if resp.status != 200:
            raise DiagnosticError(f"Version endpoint returned HTTP {resp.status}")
        raw = resp.read(MAX_VERSION_BYTES + 1)
        if len(raw) > MAX_VERSION_BYTES:
            raise DiagnosticError("Version response exceeds 16 KiB safety limit")
        values = parse_version(raw)
        if not values:
            raise DiagnosticError("No recognised version fields in HTTP response; raw content withheld")
        return {"address": str(ip), "endpoint": VERSION_PATH, "fields": values,
                "response_length": len(raw), "raw_sha256": digest(raw),
                "note": "Unknown fields omitted to avoid leaking identifiers; no state-changing requests sent."}
    except (OSError, TimeoutError, http.client.HTTPException) as e:
        raise DiagnosticError(f"Could not read version endpoint: {e}") from e
    finally:
        conn.close()


def squashfs_info(raw: bytes) -> dict[str, Any] | None:
    if len(raw) < 96 or raw[:4] != b"hsqs":
        return None
    # SquashFS 4.0 little-endian superblock; never follow tables/pointers.
    inode_count, mkfs_time, block_size, fragment_count = struct.unpack_from("<4I", raw, 4)
    compression, block_log, flags, no_ids, major, minor = struct.unpack_from("<6H", raw, 20)
    bytes_used = struct.unpack_from("<Q", raw, 40)[0]
    return {"format": "SquashFS", "version": f"{major}.{minor}", "compression": SQUASHFS_COMPRESSION.get(compression, f"unknown-{compression}"),
            "inode_count": inode_count, "block_size": block_size, "fragments": fragment_count,
            "bytes_used": bytes_used, "flags_hex": hex(flags)}


def image_magic(raw: bytes) -> dict[str, Any]:
    result: dict[str, Any] = {"first_16_bytes_hex": raw[:16].hex()}
    sq = squashfs_info(raw)
    if sq:
        result.update(sq)
    elif raw.startswith(b"\x27\x05\x19\x56"):
        result["format"] = "U-Boot legacy image (uImage magic)"
    elif raw.startswith(b"ANDROID!"):
        result["format"] = "Android boot image (boot.img magic)"
    elif raw.startswith(b"070701") or raw.startswith(b"070702"):
        result["format"] = "cpio newc/crc"
    elif raw.startswith(b"\x7fELF"):
        result["format"] = "ELF"
    return result


def cpio_entries(data: bytes) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    pos = 0
    while pos + CPIO_HEADER_SIZE <= len(data):
        hdr = data[pos:pos + CPIO_HEADER_SIZE]
        if hdr[:6] not in (b"070701", b"070702"):
            if data[pos:].strip(b"\x00") == b"":
                return entries
            raise DiagnosticError(f"Invalid cpio header at offset {pos}")
        try:
            fields = [int(hdr[6 + j * 8: 6 + (j + 1) * 8], 16) for j in range(13)]
        except ValueError as e:
            raise DiagnosticError(f"Invalid cpio numeric field at {pos}") from e
        size, namesize, check = fields[6], fields[11], fields[12]
        if not 1 <= namesize <= 4096:
            raise DiagnosticError(f"Unreasonable cpio name length at offset {pos}")
        name_pos = pos + CPIO_HEADER_SIZE
        name_end = name_pos + namesize
        if name_end > len(data) or data[name_end - 1] != 0:
            raise DiagnosticError(f"Truncated cpio name at offset {pos}")
        name = data[name_pos:name_end - 1].decode("utf-8", errors="replace")
        body_pos = (name_end + 3) & ~3
        body_end = body_pos + size
        if body_end > len(data):
            raise DiagnosticError(f"Truncated cpio entry {name}")
        if name == "TRAILER!!!":
            return entries
        raw = data[body_pos:body_end]
        obj: dict[str, Any] = {"name": name, "offset": body_pos, "size": size, "md5": digest(raw, "md5"), "sha256": digest(raw), "magic": image_magic(raw)}
        if hdr[:6] == b"070702":
            obj["cpio_crc_valid"] = (sum(raw) & 0xffffffff) == check
        if name == "sw-description":
            # Only bounded metadata, never expose full arbitrary script content.
            text = raw[:4096].decode("utf-8", errors="replace")
            obj["declared_version"] = re.findall(r'\bversion\s*=\s*"([^"\r\n]{1,80})"', text)[:3]
        entries.append(obj)
        pos = (body_end + 3) & ~3
    raise DiagnosticError("Missing cpio trailer")


def ota_header(data: bytes) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    # Observed vendor header: key=value lines, NUL padded to bs_size=131072.
    header_text = data[:min(4096, len(data))].split(b"\x00", 1)[0].decode("ascii", "replace")
    chunks = re.split(r"\n\s*\n", header_text)
    header: dict[str, Any] = {}
    image_specs: list[dict[str, str]] = []
    for chunk in chunks:
        props: dict[str, str] = {}
        for line in chunk.splitlines():
            if "=" in line:
                k, val = line.split("=", 1)
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
                    props[k] = val.strip()
        if "img_name" in props:
            image_specs.append(props)
        else:
            for k in ("ota_version", "bs_size", "check_img", "ota_img_packet_md5"):
                if k in props:
                    header[k] = props[k]
    try:
        base = int(header["bs_size"])
    except (KeyError, ValueError) as e:
        raise DiagnosticError("Unrecognised AX OTA header/bs_size") from e
    if base < 512 or base > 1024 * 1024 or base > len(data) or data[len(header_text.encode('ascii', 'replace')):base].strip(b"\x00"):
        raise DiagnosticError("Bad AX OTA header alignment/padding")
    if not image_specs:
        raise DiagnosticError("AX OTA header contains no images")
    entries: list[dict[str, Any]] = []
    pos = base
    for props in image_specs:
        try:
            size = int(props["img_size"])
        except (ValueError, KeyError) as e:
            raise DiagnosticError("Bad image size in AX OTA header") from e
        if size <= 0 or pos + size > len(data):
            raise DiagnosticError("Truncated AX OTA payload")
        raw = data[pos:pos + size]
        expected = props.get("img_md5", "").lower()
        obj: dict[str, Any] = {"name": props["img_name"], "type": props.get("img_type"), "offset": pos, "size": size,
                              "md5": digest(raw, "md5"), "sha256": digest(raw), "embedded_md5": expected,
                              "embedded_md5_matches": digest(raw, "md5") == expected, "magic": image_magic(raw)}
        entries.append(obj)
        pos += size
    header["payload_md5_matches"] = digest(data[base:], "md5") == header.get("ota_img_packet_md5", "")
    header["consumed_entire_file"] = (pos == len(data))
    return header, entries


def inspect(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise DiagnosticError(f"Not a file: {path}")
    data = path.read_bytes()
    if data == b"???????":
        raise DiagnosticError(f"{path.name} is a seven-byte failed firmware lookup, not an image")
    result = {"filename": path.name, "size": len(data), "sha256": digest(data), "md5": digest(data, "md5")}
    if data.startswith((b"070701", b"070702")):
        result.update({"container": "SVR4 cpio newc/crc", "entries": cpio_entries(data)})
    elif data.startswith(b"ota_version="):
        header, entries = ota_header(data)
        result.update({"container": "AX vendor OTA", "header": header, "entries": entries})
    else:
        result.update({"container": "unrecognised", "first_16_bytes_hex": data[:16].hex()})
    return result


def compare(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    ma, mb = {e["name"]: e for e in a.get("entries", [])}, {e["name"]: e for e in b.get("entries", [])}
    rows = []
    for name in sorted(ma.keys() | mb.keys()):
        x, y = ma.get(name), mb.get(name)
        rows.append({"component": name, "a_size": x["size"] if x else None, "b_size": y["size"] if y else None,
                     "sha256_equal": x["sha256"] == y["sha256"] if x and y else None})
    return {"a": a["filename"], "b": b["filename"], "same_container": a.get("container") == b.get("container"), "components": rows}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Read-only CarlinKit diagnostics and offline firmware metadata")
    sub = p.add_subparsers(dest="command", required=True)
    s = probe_parser = sub.add_parser("probe", help="Single read-only getversion.cgi request; IPv4 only")
    s.add_argument("--address", default="192.168.50.100", help="IPv4 address (default 192.168.50.100)")
    s.add_argument("--timeout", type=float, default=4.0)
    s = inspect_parser = sub.add_parser("inspect", help="Offline metadata inventory; no extraction or network")
    s.add_argument("images", nargs="+", type=Path)
    s = compare_parser = sub.add_parser("compare", help="Compare two firmware component inventories without extraction")
    s.add_argument("image_a", type=Path)
    s.add_argument("image_b", type=Path)
    for cmd_parser in (probe_parser, inspect_parser, compare_parser):
        cmd_parser.add_argument("--output", type=Path, help="Write sanitised JSON to file")
    args = p.parse_args(argv)
    try:
        if args.command == "probe":
            if not 0 < args.timeout <= 30:
                raise DiagnosticError("Timeout must be >0 and <=30 seconds")
            obj = probe(args.address, args.timeout)
        elif args.command == "inspect":
            obj = {"safety": "Offline metadata only; no images extracted, flashed, uploaded or network requests", "images": [inspect(f) for f in args.images]}
        else:
            obj = compare(inspect(args.image_a), inspect(args.image_b))
        output = json.dumps(obj, indent=2, sort_keys=False) + "\n"
        if args.output:
            args.output.write_text(output, encoding="utf-8")
            print(f"Wrote {args.output}", file=sys.stderr)
        else:
            print(output, end="")
        return 0
    except (DiagnosticError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
