#!/usr/bin/env python3
"""Offline HTTP/status/security acceptance oracle for the existing firmware WebServer.

NOT firmware, a listener, authentication middleware or production acceptance.
This host reference models REQUIRED behaviour for a future no_std Rust port.
Never import this to turn on a device service; legacy firmware PUT remains unsafe.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import socket
import stat
import time
from typing import Mapping

MAX_SNAPSHOT = 16 * 1024
MAX_HEADER = 4096
MAX_REQUEST = 8192
MAX_WRITE = 256
MAX_AGE = 60
FUTURE_SLOP = 5
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
ERROR_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,31}\Z")
RFC3339 = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})\Z")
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
    admin_secret: bytes | None = None
    transport_proven_secure: bool = False

    def admin_authorized(self, req: Request) -> bool:
        if not (self.transport_proven_secure and self.admin_secret is not None and
                len(self.admin_secret) >= 32 and req.headers.get("origin") == self.approved_origin):
            return False
        token = req.headers.get("x-admin-token", "")
        csrf = req.headers.get("x-csrf-token", "")
        expected_csrf = hmac.new(self.admin_secret, b"catplay-admin-csrf-v1:" + self.approved_origin.encode(), hashlib.sha256).hexdigest()
        return (hmac.compare_digest(token, self.admin_secret.hex()) and
                hmac.compare_digest(csrf, expected_csrf))

    def handle(self, raw_request: bytes, now: datetime) -> Response:
        try:
            req = parse_request(raw_request)
        except Rejected:
            return response(400, b'{"error":"bad_request"}')
        if req.headers.get("host") != self.approved_host:
            return response(403, b'{"error":"forbidden"}')
        if req.path == "/api/v1/status":
            if req.method != "GET":
                answer = response(405, b'{"error":"method_not_allowed"}')
                return Response(answer.status, {**answer.headers, "Allow": "GET"}, answer.body)
            try:
                return response(200, read_private_snapshot(self.snapshot_directory, self.owner_uid, now))
            except Rejected:
                return response(503, b'{"error":"unavailable"}')
        if req.path == "/props" or req.path.startswith("/prop/"):
            if not self.admin_authorized(req):
                return response(403, b'{"error":"forbidden"}')
            if req.path == "/props" and req.method == "GET":
                return response(200, json.dumps(self.properties, separators=(",", ":"), sort_keys=True).encode())
            if req.path.startswith("/prop/") and req.method == "PUT":
                if req.headers.get("content-type") != "text/plain":
                    return response(415, b'{"error":"unsupported_media_type"}')
                try:
                    normalized = normalize_property(req.path[6:], req.body, self.properties)
                except Rejected:
                    return response(400, b'{"error":"invalid_value"}')
                return response(200, json.dumps({"normalized": normalized}).encode())
            return response(405, b'{"error":"method_not_allowed"}')
        return response(404, b'{"error":"not_found"}')
