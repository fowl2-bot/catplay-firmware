#!/usr/bin/env python3
"""Offline HTTP/status/security acceptance oracle for the existing firmware WebServer.

NOT firmware, a listener, authentication middleware or production acceptance.
This host reference models the explicit open-access local WebUI decision (#991):
GET /props and PUT /prop/* are available without login (Host header still must
match the local socket), while higher-level action routes remain fail-closed.
Never import this to turn on a device service.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import socket
import stat
import time
from typing import Mapping

MAX_SNAPSHOT = 16 * 1024
MAX_NOW_PLAYING = 2 * 1024
MAX_NOW_PLAYING_TEXT = 256
MAX_BT_METRICS = 4 * 1024
MAX_UNKNOWN_PROTOCOL = 16 * 1024
MAX_UNKNOWN_ENTRIES = 64
MAX_UNKNOWN_KEY = 48
MAX_UNKNOWN_CAPTURE_ENTRIES = 64
MAX_UNKNOWN_CAPTURE_BYTES = 1024
MAX_UNKNOWN_CAPTURE_HEX = 2048
NOW_PLAYING_FIELDS = ("schema_version", "title", "artist", "album", "playback_state", "duration_ms", "elapsed_ms", "sampled_at")
PLAYBACK_STATES = {"playing", "paused", "stopped", "unknown"}
BT_BACKEND_FIELDS = (
    "backend", "connect_attempts", "connect_successes", "connect_failures",
    "reconnect_attempts", "reconnect_successes", "reconnect_failures",
    "pairing_attempts", "pairing_successes", "pairing_failures", "unexpected_drops",
    "connect_latency_ms", "time_to_carplay_ms", "pairing_latency_ms",
)
BT_LATENCY_FIELDS = ("count", "min_ms", "max_ms", "sum_ms", "average_ms", "last_ms")
MAX_HEADER = 4096
MAX_REQUEST = 8192
MAX_WRITE = 256
MAX_AGE = 60
FUTURE_SLOP = 5
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
ERROR_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,31}\Z")
RFC3339 = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})\Z")
PROTOCOL_LABEL = re.compile(r"[A-Za-z0-9_-]{1,48}\Z")
PROTOCOL_KEY = re.compile(r"[A-Za-z0-9_.-]{1,48}\Z")
LOWER_HEX = re.compile(r"[0-9a-f]+\Z")
HEADER_NAME = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+\Z")
LINK = {"unknown", "unavailable", "disconnected", "connecting", "paired", "connected"}
DISPLAY = {"unknown", "unsupported", "inactive", "offered", "negotiated", "active"}
ORIGIN = {None, "engine", "firmware", "usb", "phone", "bluetooth", "wifi", "display", "platform"}
FIELDS = ("schema_version", "captured_at", "source", "revisions", "links", "displays", "platform", "acceptance", "last_error")
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
           "Content-Security-Policy": "default-src 'none'; base-uri 'none'; frame-ancestors 'none'",
           "Connection": "close", "Content-Type": "application/json; charset=utf-8"}


class Rejected(ValueError):
    """Fail closed; never return internal information to the HTTP client."""


def ensure(ok: bool) -> None:
    if not ok:
        raise Rejected("invalid")


def exact(obj: object, fields: tuple[str, ...]) -> dict:
    ensure(type(obj) is dict and set(obj) == set(fields))
    return obj


def unique_pairs(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for name, val in pairs:
        ensure(name not in result)
        result[name] = val
    return result


def parse_time(value: object) -> datetime:
    ensure(type(value) is str and len(value) <= 35 and RFC3339.fullmatch(value) is not None)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        ensure(parsed.tzinfo is not None)
        return parsed.astimezone(timezone.utc)
    except ValueError as exc:
        raise Rejected("invalid") from exc


def optional_id(value: object) -> None:
    ensure(value is None or (type(value) is str and NAME.fullmatch(value) is not None))


def optional_int(value: object, maximum: int) -> None:
    ensure(value is None or (type(value) is int and 1 <= value <= maximum))


def validate_snapshot(raw: bytes, now: datetime) -> dict:
    ensure(type(raw) is bytes and 0 < len(raw) <= MAX_SNAPSHOT and now.tzinfo is not None)
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs,
                         parse_constant=lambda _: (_ for _ in ()).throw(Rejected("invalid")))
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        raise Rejected("invalid") from exc
    obj = exact(doc, FIELDS)
    ensure(type(obj["schema_version"]) is int and obj["schema_version"] == 1)
    captured = parse_time(obj["captured_at"])
    ensure(-FUTURE_SLOP <= (now - captured).total_seconds() <= MAX_AGE)
    source = exact(obj["source"], ("availability", "last_transition_at"))
    ensure(type(source["availability"]) is str and source["availability"] in ("available", "unavailable", "unknown"))
    if source["last_transition_at"] is not None:
        ensure((parse_time(source["last_transition_at"]) - now).total_seconds() <= FUTURE_SLOP)
    revisions = exact(obj["revisions"], ("engine", "firmware"))
    for v in revisions.values():
        optional_id(v)
    links = exact(obj["links"], ("car_usb", "phone_session", "bluetooth", "wifi"))
    for v in links.values():
        ensure(type(v) is str and v in LINK)
    displays = exact(obj["displays"], ("main", "alternate", "negotiated"))
    for key in ("main", "alternate"):
        ensure(type(displays[key]) is str and displays[key] in DISPLAY)
    negotiated = exact(displays["negotiated"], ("width_px", "height_px", "max_fps", "dpi"))
    for key in ("width_px", "height_px"):
        optional_int(negotiated[key], 16384)
    optional_int(negotiated["max_fps"], 240)
    optional_int(negotiated["dpi"], 2000)
    platform = exact(obj["platform"], ("board_id", "soc", "radio", "ram_bytes"))
    for key in ("board_id", "soc", "radio"):
        optional_id(platform[key])
    optional_int(platform["ram_bytes"], 1099511627776)
    acceptance = exact(obj["acceptance"], ("target_artifacts_verified", "root_medium_verified", "recovery_verified"))
    for v in acceptance.values():
        ensure(v is None or type(v) is bool)
    err = exact(obj["last_error"], ("code", "origin"))
    ensure(err["code"] is None or (type(err["code"]) is str and ERROR_CODE.fullmatch(err["code"]) is not None))
    ensure(err["origin"] in ORIGIN)
    return obj


def valid_now_playing_text(value: object) -> bool:
    if type(value) is not str or not value:
        return False
    try:
        raw = value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    if len(raw) > MAX_NOW_PLAYING_TEXT or value != value.strip():
        return False
    for char in value:
        code = ord(char)
        if (char.isspace() and char != " ") or code < 0x20 or 0x7F <= code <= 0x9F:
            return False
        if code == 0x00AD or code == 0x061C or code == 0x180E or 0x200B <= code <= 0x200F:
            if code != 0x200C and code != 0x200D:
                return False
        if 0x202A <= code <= 0x202E or 0x2060 <= code <= 0x206F or code == 0xFEFF:
            return False
        if 0xFFF9 <= code <= 0xFFFB or 0xE0000 <= code <= 0xE007F:
            return False
    if all(char in ("\u200c", "\u200d") for char in value):
        return False
    return True


def validate_now_playing(raw: bytes, now: datetime) -> dict:
    ensure(type(raw) is bytes and 0 < len(raw) <= MAX_NOW_PLAYING and now.tzinfo is not None)
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs,
                         parse_constant=lambda _: (_ for _ in ()).throw(Rejected("invalid")))
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        raise Rejected("invalid") from exc
    obj = exact(doc, NOW_PLAYING_FIELDS)
    ensure(type(obj["schema_version"]) is int and obj["schema_version"] == 1)
    for key in ("title", "artist", "album"):
        ensure(obj[key] is None or valid_now_playing_text(obj[key]))
    ensure(type(obj["playback_state"]) is str and obj["playback_state"] in PLAYBACK_STATES)
    for key in ("duration_ms", "elapsed_ms"):
        value = obj[key]
        ensure(value is None or (type(value) is int and 0 <= value <= 0xFFFFFFFF))
    if obj["elapsed_ms"] is not None and obj["duration_ms"] is not None:
        ensure(obj["elapsed_ms"] <= obj["duration_ms"])
    sampled = obj["sampled_at"]
    ensure(sampled is None or (type(sampled) is int and 0 <= sampled <= 0xFFFFFFFFFFFFFFFF))
    ensure((obj["elapsed_ms"] is not None) == (sampled is not None))
    if sampled is not None:
        now_ms = int(now.timestamp() * 1000)
        ensure(sampled <= now_ms + FUTURE_SLOP * 1000)
    return obj


def now_playing_response(doc: dict) -> bytes:
    available = (
        any(doc[key] is not None for key in ("title", "artist", "album", "duration_ms", "elapsed_ms"))
        or doc["playback_state"] != "unknown"
    )
    if not available:
        return b'{"available":false}'
    body = json.dumps({
        "available": True,
        "title": doc["title"],
        "artist": doc["artist"],
        "album": doc["album"],
        "duration_ms": doc["duration_ms"],
        "elapsed_ms": doc["elapsed_ms"],
        "playback_status": doc["playback_state"],
        "source": "iap2",
    }, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ensure(len(body) <= MAX_NOW_PLAYING)
    return body


def read_private_now_playing(directory: Path, owner_uid: int, now: datetime) -> dict:
    ensure(directory.is_absolute() and directory.name == "catplay")
    try:
        before = os.lstat(directory)
        ensure(stat.S_ISDIR(before.st_mode) and before.st_uid == owner_uid and (before.st_mode & 0o7777) == 0o700)
        parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            actual = os.fstat(parent)
            ensure((actual.st_dev, actual.st_ino) == (before.st_dev, before.st_ino))
            fd = os.open("now-playing-v1.json", os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            try:
                info = os.fstat(fd)
                ensure(stat.S_ISREG(info.st_mode) and info.st_uid == owner_uid and (info.st_mode & 0o7777) == 0o600 and info.st_nlink == 1)
                ensure(0 < info.st_size <= MAX_NOW_PLAYING)
                ensure(-FUTURE_SLOP <= now.timestamp() - info.st_mtime <= MAX_AGE)
                raw = os.read(fd, MAX_NOW_PLAYING + 1)
                ensure(len(raw) == info.st_size)
                after = os.fstat(fd)
                ensure((after.st_dev, after.st_ino, after.st_size, after.st_mtime) == (info.st_dev, info.st_ino, info.st_size, info.st_mtime))
            finally:
                os.close(fd)
        finally:
            os.close(parent)
    except (OSError, OverflowError) as exc:
        raise Rejected("unavailable") from exc
    return validate_now_playing(raw, now)


def load_strict_json(raw: bytes) -> object:
    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique_pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(Rejected("invalid")),
        )
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        raise Rejected("invalid") from exc


def is_u64(value: object) -> bool:
    return type(value) is int and 0 <= value <= 0xFFFFFFFFFFFFFFFF


def validate_active_time(value: object, now: datetime) -> None:
    captured = parse_time(value)
    ensure(1970 <= captured.year <= 2200)
    ensure(-FUTURE_SLOP <= (now - captured).total_seconds() <= MAX_AGE)


def validate_bt_latency(obj: object) -> dict:
    latency = exact(obj, BT_LATENCY_FIELDS)
    ensure(is_u64(latency["count"]) and is_u64(latency["sum_ms"]))
    for key in ("min_ms", "max_ms", "last_ms"):
        ensure(latency[key] is None or is_u64(latency[key]))
    average = latency["average_ms"]
    ensure(
        average is None
        or (type(average) in (int, float) and math.isfinite(average) and average >= 0)
    )
    if latency["count"] == 0:
        ensure(
            latency["sum_ms"] == 0
            and latency["min_ms"] is None
            and latency["max_ms"] is None
            and average is None
            and latency["last_ms"] is None
        )
    else:
        ensure(
            latency["min_ms"] is not None
            and latency["max_ms"] is not None
            and average is not None
            and latency["last_ms"] is not None
        )
        ensure(latency["min_ms"] <= latency["max_ms"])
        ensure(latency["min_ms"] <= latency["last_ms"] <= latency["max_ms"])
    return latency


def validate_bt_metrics(raw: bytes, now: datetime) -> dict:
    ensure(type(raw) is bytes and 0 < len(raw) <= MAX_BT_METRICS and now.tzinfo is not None)
    obj = exact(load_strict_json(raw), ("schema_version", "sampled_at", "backends"))
    ensure(type(obj["schema_version"]) is int and obj["schema_version"] == 1)
    validate_active_time(obj["sampled_at"], now)
    backends = obj["backends"]
    ensure(type(backends) is list and len(backends) == 2)
    ensure(type(backends[0]) is dict and backends[0].get("backend") == "bluez")
    ensure(type(backends[1]) is dict and backends[1].get("backend") == "kernel")
    for backend in backends:
        exact(backend, BT_BACKEND_FIELDS)
        ensure(backend["backend"] in ("bluez", "kernel"))
        for counter in (
            "connect_attempts", "connect_successes", "connect_failures",
            "reconnect_attempts", "reconnect_successes", "reconnect_failures",
            "pairing_attempts", "pairing_successes", "pairing_failures",
            "unexpected_drops",
        ):
            ensure(is_u64(backend[counter]))
        for latency in ("connect_latency_ms", "time_to_carplay_ms", "pairing_latency_ms"):
            validate_bt_latency(backend[latency])
    return obj


def bt_metrics_response(doc: dict) -> bytes:
    body = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ensure(len(body) <= MAX_BT_METRICS)
    return body


def validate_unknown_entry(obj: object) -> dict:
    entry = exact(obj, ("channel", "kind", "key", "count"))
    ensure(type(entry["channel"]) is str and PROTOCOL_LABEL.fullmatch(entry["channel"]) is not None)
    ensure(type(entry["kind"]) is str and PROTOCOL_LABEL.fullmatch(entry["kind"]) is not None)
    ensure(type(entry["key"]) is str and PROTOCOL_KEY.fullmatch(entry["key"]) is not None)
    ensure(is_u64(entry["count"]))
    return entry


def validate_unknown_capture_entry(obj: object) -> dict:
    entry = exact(
        obj,
        ("channel", "kind", "key", "count", "redacted", "byte_len", "hex", "truncated"),
    )
    ensure(type(entry["channel"]) is str and PROTOCOL_LABEL.fullmatch(entry["channel"]) is not None)
    ensure(type(entry["kind"]) is str and PROTOCOL_LABEL.fullmatch(entry["kind"]) is not None)
    ensure(type(entry["key"]) is str and PROTOCOL_KEY.fullmatch(entry["key"]) is not None)
    ensure(is_u64(entry["count"]))
    ensure(type(entry["redacted"]) is bool and type(entry["truncated"]) is bool)
    ensure(is_u64(entry["byte_len"]))
    hex_value = entry["hex"]
    ensure(hex_value is None or type(hex_value) is str)
    if entry["redacted"]:
        ensure(hex_value is None)
    if hex_value is not None:
        ensure(
            bool(hex_value)
            and len(hex_value) <= MAX_UNKNOWN_CAPTURE_HEX
            and len(hex_value) % 2 == 0
            and LOWER_HEX.fullmatch(hex_value) is not None
        )
        ensure(len(hex_value) // 2 <= entry["byte_len"])
    return entry


def validate_unknown_protocol(raw: bytes, now: datetime) -> dict:
    ensure(type(raw) is bytes and 0 < len(raw) <= MAX_UNKNOWN_PROTOCOL and now.tzinfo is not None)
    obj = load_strict_json(raw)
    ensure(type(obj) is dict)
    required = {"schema_version", "sampled_at", "entries", "dropped_distinct", "total_observations"}
    ensure(required <= set(obj) <= required | {"capture"})
    ensure(type(obj["schema_version"]) is int and obj["schema_version"] == 1)
    validate_active_time(obj["sampled_at"], now)
    entries = obj["entries"]
    ensure(type(entries) is list and len(entries) <= MAX_UNKNOWN_ENTRIES)
    for entry in entries:
        validate_unknown_entry(entry)
    ensure(is_u64(obj["dropped_distinct"]) and is_u64(obj["total_observations"]))
    if "capture" in obj:
        capture = exact(
            obj["capture"],
            ("schema_version", "enabled", "entries", "dropped_bytes", "dropped_entries", "truncated"),
        )
        ensure(type(capture["schema_version"]) is int and capture["schema_version"] == 1)
        ensure(type(capture["enabled"]) is bool and type(capture["truncated"]) is bool)
        ensure(is_u64(capture["dropped_bytes"]) and is_u64(capture["dropped_entries"]))
        captured_entries = capture["entries"]
        ensure(type(captured_entries) is list and len(captured_entries) <= MAX_UNKNOWN_CAPTURE_ENTRIES)
        for entry in captured_entries:
            validate_unknown_capture_entry(entry)
        if not capture["enabled"]:
            ensure(
                not captured_entries
                and capture["dropped_bytes"] == 0
                and capture["dropped_entries"] == 0
                and not capture["truncated"]
            )
    return obj


def unknown_protocol_response(doc: dict) -> bytes:
    body = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ensure(len(body) <= MAX_UNKNOWN_PROTOCOL)
    return body


def read_private_named_snapshot(
    directory: Path,
    owner_uid: int,
    now: datetime,
    filename: str,
    max_bytes: int,
) -> bytes:
    ensure(directory.is_absolute() and directory.name == "catplay")
    try:
        before = os.lstat(directory)
        ensure(
            stat.S_ISDIR(before.st_mode)
            and before.st_uid == owner_uid
            and (before.st_mode & 0o7777) == 0o700
        )
        parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            actual = os.fstat(parent)
            ensure((actual.st_dev, actual.st_ino) == (before.st_dev, before.st_ino))
            fd = os.open(filename, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            try:
                info = os.fstat(fd)
                ensure(stat.S_ISREG(info.st_mode) and info.st_uid == owner_uid and (info.st_mode & 0o7777) == 0o600 and info.st_nlink == 1)
                ensure(0 < info.st_size <= max_bytes)
                ensure(-FUTURE_SLOP <= now.timestamp() - info.st_mtime <= MAX_AGE)
                raw = os.read(fd, max_bytes + 1)
                ensure(len(raw) == info.st_size)
                after = os.fstat(fd)
                ensure((after.st_dev, after.st_ino, after.st_size, after.st_mtime) == (info.st_dev, info.st_ino, info.st_size, info.st_mtime))
            finally:
                os.close(fd)
        finally:
            os.close(parent)
    except (OSError, OverflowError) as exc:
        raise Rejected("unavailable") from exc
    return raw


def read_private_bt_metrics(directory: Path, owner_uid: int, now: datetime) -> dict:
    raw = read_private_named_snapshot(directory, owner_uid, now, "bt-metrics-v1.json", MAX_BT_METRICS)
    return validate_bt_metrics(raw, now)


def read_private_unknown_protocol(directory: Path, owner_uid: int, now: datetime) -> dict:
    raw = read_private_named_snapshot(directory, owner_uid, now, "unknown-protocol-v1.json", MAX_UNKNOWN_PROTOCOL)
    return validate_unknown_protocol(raw, now)


def read_private_snapshot(directory: Path, owner_uid: int, now: datetime) -> bytes:
    """Prevent traversal/symlinks, special files, stale/partial/oversized snapshots.

    Deployment MUST separately establish that this directory lives on target
    volatile tmpfs, the engine and HTTP reader have correct UID permissions,
    and clocks behave as expected after boot. None is assumed here.
    """
    ensure(directory.is_absolute() and directory.name == "catplay")
    try:
        before = os.lstat(directory)
        ensure(stat.S_ISDIR(before.st_mode) and before.st_uid == owner_uid and (before.st_mode & 0o077) == 0)
        parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            actual = os.fstat(parent)
            ensure((actual.st_dev, actual.st_ino) == (before.st_dev, before.st_ino))
            fd = os.open("status-v1.json", os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            try:
                info = os.fstat(fd)
                ensure(stat.S_ISREG(info.st_mode) and info.st_uid == owner_uid and (info.st_mode & 0o177) == 0)
                ensure(0 < info.st_size <= MAX_SNAPSHOT)
                ensure(-FUTURE_SLOP <= now.timestamp() - info.st_mtime <= MAX_AGE)
                raw = os.read(fd, MAX_SNAPSHOT + 1)
                ensure(len(raw) == info.st_size)
            finally:
                os.close(fd)
        finally:
            os.close(parent)
    except (OSError, OverflowError) as exc:
        raise Rejected("unavailable") from exc
    validate_snapshot(raw, now)
    return raw


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    headers: dict[str, str]
    body: bytes


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict[str, str]
    body: bytes


def response(code: int, body: bytes) -> Response:
    return Response(code, {**HEADERS, "Content-Length": str(len(body))}, body)


def parse_request(raw: bytes) -> Request:
    ensure(type(raw) is bytes and 0 < len(raw) <= MAX_REQUEST)
    end = raw.find(b"\r\n\r\n")
    ensure(0 <= end <= MAX_HEADER and raw.count(b"\r\n\r\n") == 1)
    try:
        text = raw[:end].decode("ascii")
    except UnicodeDecodeError as exc:
        raise Rejected("invalid") from exc
    lines = text.split("\r\n")
    ensure(bool(lines) and len(lines[0]) <= 512)
    words = lines[0].split(" ")
    ensure(len(words) == 3 and all(words) and words[2] == "HTTP/1.1")
    method, path, _ = words
    ensure(bool(re.fullmatch(r"[A-Z]{1,12}", method)))
    ensure(path.startswith("/") and len(path) <= 256 and not any(c in path for c in "?#%\\\x00"))
    headers = {}
    for line in lines[1:]:
        ensure(bool(line) and not line.startswith((" ", "\t")) and ":" in line)
        key, val = line.split(":", 1)
        ensure(HEADER_NAME.fullmatch(key) is not None)
        key = key.lower()
        ensure(key not in headers)
        val = val.strip(" ")
        ensure(len(val) <= 512 and not any(ord(c) < 32 or ord(c) == 127 for c in val))
        headers[key] = val
    ensure("transfer-encoding" not in headers and "host" in headers and bool(headers["host"]))
    length = headers.get("content-length")
    if length is None:
        ensure(method != "PUT")
        length = 0
    else:
        ensure(re.fullmatch(r"(?:0|[1-9][0-9]{0,3})", length) is not None)
        length = int(length)
    ensure(length <= MAX_WRITE and len(raw) == end + 4 + length)
    ensure(method == "PUT" or length == 0)
    return Request(method, path, headers, raw[end + 4:])


def read_socket_request(conn: socket.socket, timeout: float = 0.2) -> Request:
    """Host-only socketpair fixture; never creates/binds/listens on a port."""
    ensure(0 < timeout <= 1)
    deadline = time.monotonic() + timeout
    data = bytearray()
    try:
        while len(data) <= MAX_REQUEST:
            remaining = deadline - time.monotonic()
            ensure(remaining > 0)  # absolute connection budget; trickle cannot extend it
            conn.settimeout(remaining)
            piece = conn.recv(min(2048, MAX_REQUEST + 1 - len(data)))
            ensure(bool(piece))
            data.extend(piece)
            end = data.find(b"\r\n\r\n")
            if end >= 0:
                ensure(end <= MAX_HEADER)
                # Parse header once before deciding whether to await body.
                header = bytes(data[:end+4])
                lines = header.split(b"\r\n")
                sizes = [l.split(b":", 1)[1].strip() for l in lines if l.lower().startswith(b"content-length:")]
                ensure(len(sizes) <= 1)
                if sizes:
                    ensure(re.fullmatch(rb"(?:0|[1-9][0-9]{0,3})", sizes[0]) is not None)
                    required = end + 4 + int(sizes[0])
                else:
                    required = end + 4
                ensure(required <= MAX_REQUEST and required - end - 4 <= MAX_WRITE)
                if len(data) >= required:
                    return parse_request(bytes(data))
    except (OSError, TimeoutError) as exc:
        raise Rejected("invalid") from exc
    raise Rejected("invalid")


def normalize_property(name: str, value: bytes, definitions: Mapping[str, dict]) -> str:
    ensure(type(name) is str and NAME.fullmatch(name) is not None and name in definitions)
    ensure(type(value) is bytes and len(value) <= MAX_WRITE)
    try:
        text = value.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Rejected("invalid") from exc
    definition = definitions[name]
    kind = definition.get("type")
    if kind == "bool":
        ensure(text in ("true", "false", "1", "0"))
        return "true" if text in ("true", "1") else "false"
    if kind == "enum":
        ensure(text in definition.get("values", ()))
        return text
    if kind == "int":
        ensure(re.fullmatch(r"-?(?:0|[1-9][0-9]*)", text) is not None)
        n = int(text)
        ensure(-2147483648 <= n <= 2147483647 and definition["min"] <= n <= definition["max"])
        return str(n)
    if kind == "string":
        ensure(not any(ord(c) < 32 or ord(c) == 127 for c in text))
        ensure(definition["min_len"] <= len(value) <= definition["max_len"] <= MAX_WRITE)
        return text
    raise Rejected("invalid")


@dataclass
class OfflineServerContract:
    """Pure routing oracle. PUT returns a normalized value; never persists data."""
    snapshot_directory: Path
    owner_uid: int
    approved_host: str
    approved_origin: str
    properties: Mapping[str, dict]

    def handle(self, raw_request: bytes, now: datetime) -> Response:
        try:
            req = parse_request(raw_request)
        except Rejected:
            return response(400, b'{"error":"bad_request"}')
        if req.headers.get("host") != self.approved_host:
            return response(403, b'{"error":"forbidden"}')
        if req.method != "GET" and "origin" in req.headers and req.headers["origin"] != "http://" + self.approved_host:
            return response(403, b'{"error":"forbidden"}')
        if req.path == "/api/v1/status":
            if req.method != "GET":
                answer = response(405, b'{"error":"method_not_allowed"}')
                return Response(answer.status, {**answer.headers, "Allow": "GET"}, answer.body)
            try:
                return response(200, read_private_snapshot(self.snapshot_directory, self.owner_uid, now))
            except Rejected:
                return response(503, b'{"error":"unavailable"}')
        if req.path == "/api/v1/media/now-playing":
            if "origin" in req.headers and req.headers["origin"] != "http://" + self.approved_host:
                return response(403, b'{"error":"forbidden"}')
            if req.method != "GET":
                answer = response(405, b'{"error":"method_not_allowed"}')
                return Response(answer.status, {**answer.headers, "Allow": "GET"}, answer.body)
            try:
                doc = read_private_now_playing(self.snapshot_directory, self.owner_uid, now)
                return response(200, now_playing_response(doc))
            except Rejected:
                return response(503, b'{"error":"unavailable"}')
        if req.path in ("/api/v1/diagnostics/bt-metrics", "/api/v1/diagnostics/unknown-protocol"):
            if "origin" in req.headers and req.headers["origin"] != "http://" + self.approved_host:
                return response(403, b'{"error":"forbidden"}')
            if req.method != "GET":
                answer = response(405, b'{"error":"method_not_allowed"}')
                return Response(answer.status, {**answer.headers, "Allow": "GET"}, answer.body)
            try:
                if req.path == "/api/v1/diagnostics/bt-metrics":
                    doc = read_private_bt_metrics(self.snapshot_directory, self.owner_uid, now)
                    return response(200, bt_metrics_response(doc))
                doc = read_private_unknown_protocol(self.snapshot_directory, self.owner_uid, now)
                return response(200, unknown_protocol_response(doc))
            except Rejected:
                return response(503, b'{"error":"unavailable"}')
        if req.path == "/props" or req.path.startswith("/prop/"):
            # Explicit open-access decision (#991): no login/token/Origin
            # authority on the local WebUI; Host check above still applies.
            if req.path == "/props" and req.method == "GET":
                return response(200, json.dumps(self.properties, separators=(",", ":"), sort_keys=True).encode())
            if req.path.startswith("/prop/") and req.method == "PUT":
                content_type = req.headers.get("content-type", "")
                base, *params = [part.strip() for part in content_type.split(";")]
                if base.lower() != "text/plain" or any(
                    param and param.lower() != "charset=utf-8" for param in params
                ):
                    return response(415, b'{"error":"unsupported_media_type"}')
                try:
                    normalized = normalize_property(req.path[6:], req.body, self.properties)
                except Rejected:
                    return response(400, b'{"error":"invalid_value"}')
                return response(200, normalized.encode())
            return response(405, b'{"error":"method_not_allowed"}')
        return response(404, b'{"error":"not_found"}')
