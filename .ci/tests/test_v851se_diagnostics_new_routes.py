"""Offline contract tests for the BT metrics and unknown-protocol diagnostics routes.

The Rust unit tests in carlinkit-otalib are authoritative for the native HTTP
server; this pure-Python suite pins the strict v1 schemas, fail-closed file
handling, HTTP gates and source wiring without a compiler, device or network.
"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from v851se_webui_contract import (  # noqa: E402
    MAX_BT_METRICS,
    MAX_UNKNOWN_PROTOCOL,
    OfflineServerContract,
)

NOW = datetime(2026, 12, 29, 0, 0, 0, tzinfo=timezone.utc)
NOW_STR = "2026-12-29T00:00:00.000Z"
HOST = "192.168.50.2:8080"
ORIGIN = "http://" + HOST
BT_PATH = "/api/v1/diagnostics/bt-metrics"
UNKNOWN_PATH = "/api/v1/diagnostics/unknown-protocol"
TOOLS = ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/web/tools.rs"
WEB_MOD = ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/web/mod.rs"


def encode(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def request(method: str, path: str, headers: dict | None = None) -> bytes:
    h = {"Host": HOST}
    if headers:
        h.update(headers)
    if method == "PUT":
        h.setdefault("Content-Length", "0")
    return ((f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items()) + "\r\n").encode())


def empty_latency() -> dict:
    return {"count": 0, "min_ms": None, "max_ms": None, "sum_ms": 0, "average_ms": None, "last_ms": None}


def bt_backend(name: str) -> dict:
    connect = {"count": 3, "min_ms": 80, "max_ms": 160, "sum_ms": 360, "average_ms": 120.0, "last_ms": 160}
    pairing = {"count": 1, "min_ms": 40, "max_ms": 40, "sum_ms": 40, "average_ms": 40.0, "last_ms": 40}
    return {
        "backend": name,
        "connect_attempts": 3,
        "connect_successes": 2,
        "connect_failures": 1,
        "reconnect_attempts": 1,
        "reconnect_successes": 1,
        "reconnect_failures": 0,
        "pairing_attempts": 2,
        "pairing_successes": 2,
        "pairing_failures": 0,
        "unexpected_drops": 0,
        "connect_latency_ms": connect,
        "time_to_carplay_ms": empty_latency(),
        "pairing_latency_ms": pairing,
    }


def bt_snapshot(**overrides: object) -> dict:
    doc = {
        "schema_version": 1,
        "sampled_at": NOW_STR,
        "backends": [bt_backend("bluez"), bt_backend("kernel")],
    }
    doc.update(overrides)
    return doc


def unknown_entry(**overrides: object) -> dict:
    entry = {"channel": "iap2", "kind": "message_id", "key": "0x1234", "count": 3}
    entry.update(overrides)
    return entry


def capture_entry(**overrides: object) -> dict:
    entry = {
        "channel": "iap2",
        "kind": "message_id",
        "key": "0x5678",
        "count": 1,
        "redacted": False,
        "byte_len": 4,
        "hex": "deadbeef",
        "truncated": False,
    }
    entry.update(overrides)
    return entry


def capture_snapshot(**overrides: object) -> dict:
    doc = {
        "schema_version": 1,
        "enabled": True,
        "entries": [capture_entry()],
        "dropped_bytes": 0,
        "dropped_entries": 0,
        "truncated": False,
    }
    doc.update(overrides)
    return doc


def unknown_snapshot(capture: object = None, **overrides: object) -> dict:
    doc = {
        "schema_version": 1,
        "sampled_at": NOW_STR,
        "entries": [unknown_entry()],
        "dropped_distinct": 2,
        "total_observations": 7,
    }
    if capture is not None:
        doc["capture"] = capture
    doc.update(overrides)
    return doc


class DiagnosticsNewRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="v851se-new-diag-", dir="/tmp")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "catplay"
        self.directory.mkdir(mode=0o700)
        self.directory.chmod(0o700)
        self.files = {
            BT_PATH: self.directory / "bt-metrics-v1.json",
            UNKNOWN_PATH: self.directory / "unknown-protocol-v1.json",
        }
        self.server = OfflineServerContract(self.directory, os.getuid(), HOST, ORIGIN, {})

    def clean_file(self, path: str):
        target = self.files[path]
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.exists():
            shutil.rmtree(target)

    def write_raw(self, path: str, raw: bytes, mtime: datetime = NOW, mode: int = 0o600):
        self.clean_file(path)
        target = self.files[path]
        target.write_bytes(raw)
        target.chmod(mode)
        os.utime(target, (mtime.timestamp(), mtime.timestamp()))

    def write_doc(self, path: str, doc: dict, **kwargs: object):
        self.write_raw(path, encode(doc), **kwargs)

    def assert_unavailable(self, path: str, out, *secrets: str):
        self.assertEqual(out.status, 503)
        self.assertEqual(out.body, b'{"error":"unavailable"}')
        self.assertEqual(out.headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(out.headers["Cache-Control"], "no-store")
        self.assertEqual(out.headers["X-Content-Type-Options"], "nosniff")
        for value in (str(self.directory), str(self.files[path]), *secrets):
            self.assertNotIn(value.encode(), out.body)

    def test_valid_bt_metrics_returns_bounded_200_json_and_headers(self):
        doc = bt_snapshot()
        self.write_doc(BT_PATH, doc)
        out = self.server.handle(request("GET", BT_PATH), NOW)
        self.assertEqual(out.status, 200)
        self.assertEqual(out.headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(out.headers["Cache-Control"], "no-store")
        self.assertEqual(out.headers["X-Content-Type-Options"], "nosniff")
        self.assertNotIn("Access-Control-Allow-Origin", out.headers)
        self.assertEqual(int(out.headers["Content-Length"]), len(out.body))
        self.assertLessEqual(len(out.body), MAX_BT_METRICS)
        body = json.loads(out.body)
        self.assertEqual(body, doc)
        self.assertEqual(body["schema_version"], 1)
        self.assertEqual(body["backends"][0]["backend"], "bluez")
        self.assertEqual(body["backends"][1]["backend"], "kernel")
        self.assertNotIn("mac", out.body.decode())

        # Fits the 4 KiB cap with populated latency summaries.
        self.write_doc(BT_PATH, bt_snapshot(sampled_at=NOW_STR))
        out = self.server.handle(request("GET", BT_PATH), NOW)
        self.assertEqual(out.status, 200)
        self.assertLessEqual(len(out.body), MAX_BT_METRICS)

    def test_unknown_protocol_capture_omitted_when_disabled_and_accepted_when_present(self):
        disabled = unknown_snapshot()
        self.write_doc(UNKNOWN_PATH, disabled)
        out = self.server.handle(request("GET", UNKNOWN_PATH), NOW)
        self.assertEqual(out.status, 200)
        self.assertEqual(out.headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(out.headers["Cache-Control"], "no-store")
        self.assertEqual(out.headers["X-Content-Type-Options"], "nosniff")
        self.assertNotIn("Access-Control-Allow-Origin", out.headers)
        self.assertEqual(int(out.headers["Content-Length"]), len(out.body))
        self.assertLessEqual(len(out.body), MAX_UNKNOWN_PROTOCOL)
        body = json.loads(out.body)
        self.assertEqual(body, disabled)
        self.assertNotIn("capture", body)
        self.assertNotIn(b"capture", out.body)

        redacted = capture_entry(
            channel="airplay",
            kind="command",
            key="passphrase",
            count=2,
            redacted=True,
            byte_len=12,
            hex=None,
        )
        enabled = unknown_snapshot(capture_snapshot(entries=[capture_entry(), redacted]))
        self.write_doc(UNKNOWN_PATH, enabled)
        out = self.server.handle(request("GET", UNKNOWN_PATH), NOW)
        self.assertEqual(out.status, 200)
        self.assertLessEqual(len(out.body), MAX_UNKNOWN_PROTOCOL)
        body = json.loads(out.body)
        self.assertEqual(body, enabled)
        self.assertEqual(body["capture"]["entries"][0]["hex"], "deadbeef")
        self.assertIsNone(body["capture"]["entries"][1]["hex"])

        empty_capture = unknown_snapshot(capture_snapshot(enabled=False, entries=[]))
        self.write_doc(UNKNOWN_PATH, empty_capture)
        out = self.server.handle(request("GET", UNKNOWN_PATH), NOW)
        self.assertEqual(out.status, 200)
        self.assertEqual(json.loads(out.body), empty_capture)

    def test_missing_corrupt_oversized_and_nonregular_fail_closed(self):
        for path, limit in ((BT_PATH, MAX_BT_METRICS), (UNKNOWN_PATH, MAX_UNKNOWN_PROTOCOL)):
            with self.subTest(path=path):
                self.assert_unavailable(path, self.server.handle(request("GET", path), NOW))
                self.write_raw(path, b"")
                self.assert_unavailable(path, self.server.handle(request("GET", path), NOW))
                self.write_raw(path, b'{"payload":"SECRET-CORRUPT-8f2d"')
                self.assert_unavailable(
                    path,
                    self.server.handle(request("GET", path), NOW),
                    "SECRET-CORRUPT-8f2d",
                )
                self.write_raw(path, b" " * (limit + 1))
                self.assert_unavailable(path, self.server.handle(request("GET", path), NOW))
                self.clean_file(path)
                self.files[path].mkdir()
                self.assert_unavailable(path, self.server.handle(request("GET", path), NOW))
                self.clean_file(path)

    def test_symlink_wrong_mode_and_stale_or_future_fail_closed(self):
        for path, doc in ((BT_PATH, bt_snapshot()), (UNKNOWN_PATH, unknown_snapshot())):
            with self.subTest(path=path):
                self.write_doc(path, doc)
                out = self.server.handle(request("GET", path), NOW)
                self.assertEqual(out.status, 200)

                self.files[path].chmod(0o644)
                self.assert_unavailable(path, self.server.handle(request("GET", path), NOW))
                self.files[path].chmod(0o600)

                for mtime in (NOW - timedelta(seconds=61), NOW + timedelta(seconds=6)):
                    self.write_doc(path, doc)
                    os.utime(self.files[path], (mtime.timestamp(), mtime.timestamp()))
                    self.assert_unavailable(path, self.server.handle(request("GET", path), NOW))

                self.directory.chmod(0o755)
                self.write_doc(path, doc)
                self.assert_unavailable(path, self.server.handle(request("GET", path), NOW))
                self.directory.chmod(0o700)

                target = Path(self.temp.name) / "external.json"
                target.write_bytes(encode(doc))
                self.clean_file(path)
                self.files[path].symlink_to(target)
                self.assert_unavailable(path, self.server.handle(request("GET", path), NOW))
                self.clean_file(path)

    def test_invalid_bt_metrics_schema_and_timestamps_fail_closed_without_leak(self):
        base = bt_snapshot()
        secret = "SECRET-BT-8f2d"
        bad_latency = {"count": 1, "min_ms": 9, "max_ms": 8, "sum_ms": 17, "average_ms": 8.5, "last_ms": 8}
        zero_with_min = {"count": 0, "min_ms": 0, "max_ms": None, "sum_ms": 0, "average_ms": None, "last_ms": None}

        def without(doc: dict, key: str) -> dict:
            return {k: v for k, v in doc.items() if k != key}

        def without_latency_key(doc: dict, key: str) -> dict:
            out = json.loads(json.dumps(doc))
            del out["backends"][0]["time_to_carplay_ms"][key]
            return out

        def with_backend(index: int, name: str) -> dict:
            out = json.loads(json.dumps(doc))
            out["backends"][index]["backend"] = name
            return out

        def with_latency(value: dict) -> dict:
            out = json.loads(json.dumps(doc))
            out["backends"][0]["connect_latency_ms"] = value
            return out

        doc = base
        cases = [
            {**base, "schema_version": 2},
            {**base, "mac": secret},
            without(base, "backends"),
            without(base, "sampled_at"),
            {**base, "backends": [bt_backend("bluez")]},
            {**base, "backends": [bt_backend("bluez"), bt_backend("bluez")]},
            {**base, "backends": [bt_backend("kernel"), bt_backend("bluez")]},
            with_backend(0, "hci0"),
            with_latency(bad_latency),
            with_latency(zero_with_min),
            {**base, "backends": [{**bt_backend("bluez"), "connect_attempts": -1}, bt_backend("kernel")]},
            {**base, "backends": [{**bt_backend("bluez"), "connect_attempts": True}, bt_backend("kernel")]},
            {**base, "backends": [{**bt_backend("bluez"), "extra": secret}, bt_backend("kernel")]},
            without_latency_key(base, "min_ms"),
            {**base, "sampled_at": "2026-12-28T23:58:59.000Z"},
            {**base, "sampled_at": "2026-12-29T00:00:06.000Z"},
        ]
        for invalid in cases:
            with self.subTest(doc=invalid):
                self.write_doc(BT_PATH, invalid)
                self.assert_unavailable(
                    BT_PATH,
                    self.server.handle(request("GET", BT_PATH), NOW),
                    secret,
                )

    def test_invalid_unknown_protocol_schema_and_capture_fail_closed_without_leak(self):
        base = unknown_snapshot()
        secret = "SECRET-UNKNOWN-8f2d"
        capture = capture_snapshot()
        cases = [
            {**base, "schema_version": 2},
            {**base, "payload": secret},
            {k: v for k, v in base.items() if k != "dropped_distinct"},
            {**base, "entries": [unknown_entry(channel="ia p2")]},
            {**base, "entries": [unknown_entry(kind="message.id")]},
            {**base, "entries": [unknown_entry(key="has space")]},
            {**base, "entries": [unknown_entry(key="A" * 49)]},
            {**base, "entries": [unknown_entry(key="k" * 49)]},
            {**base, "entries": [unknown_entry(count=-1)]},
            {**base, "entries": [unknown_entry(count=True)]},
            {**base, "entries": [{"channel": "iap2", "kind": "message_id", "key": "0x1234"}]},
            {**base, "capture": None},
            unknown_snapshot(capture_snapshot(schema_version=2)),
            unknown_snapshot(capture_snapshot(enabled="true")),
            unknown_snapshot(capture_snapshot(entries=[capture_entry(hex="DEADBEEF")])),
            unknown_snapshot(capture_snapshot(entries=[capture_entry(hex="abc")])),
            unknown_snapshot(capture_snapshot(entries=[capture_entry(hex="ab" * 1025)])),
            unknown_snapshot(capture_snapshot(entries=[capture_entry(hex="abcd", byte_len=1)])),
            unknown_snapshot(capture_snapshot(entries=[capture_entry(redacted=True, hex="abcd")])),
            unknown_snapshot(capture_snapshot(entries=[{k: v for k, v in capture_entry().items() if k != "hex"}])),
            unknown_snapshot(capture_snapshot(enabled=False, entries=[capture_entry()])),
            unknown_snapshot(capture_snapshot(entries=[capture_entry()], truncated="false")),
            {**base, "sampled_at": "2026-12-28T23:58:59.000Z"},
            {**base, "sampled_at": "2026-12-29T00:00:06.000Z"},
        ]
        cases.append(unknown_snapshot(capture_snapshot(entries=[capture_entry() for _ in range(65)])))
        for invalid in cases:
            with self.subTest(doc=invalid):
                self.write_doc(UNKNOWN_PATH, invalid)
                self.assert_unavailable(
                    UNKNOWN_PATH,
                    self.server.handle(request("GET", UNKNOWN_PATH), NOW),
                    secret,
                )

    def test_unauthorized_returns_403_without_payload_leakage(self):
        cases = (
            (BT_PATH, bt_snapshot()),
            (UNKNOWN_PATH, unknown_snapshot(entries=[unknown_entry(key="SECRETKEY8f2d")])),
        )
        for path, doc in cases:
            with self.subTest(path=path):
                self.write_doc(path, doc)
                for method, headers in (
                    ("GET", {"Host": "evil.example"}),
                    ("GET", {"Origin": "http://evil.example"}),
                    ("POST", {"Origin": "http://evil.example"}),
                ):
                    with self.subTest(method=method, headers=headers):
                        out = self.server.handle(request(method, path, headers), NOW)
                        self.assertEqual(out.status, 403)
                        self.assertEqual(out.body, b'{"error":"forbidden"}')
                        self.assertNotIn(b"SECRETKEY8f2d", out.body)
                        self.assertNotIn(str(self.directory).encode(), out.body)

    def test_non_get_returns_405_allow_get_without_payload_leakage(self):
        cases = (
            (BT_PATH, bt_snapshot()),
            (UNKNOWN_PATH, unknown_snapshot(entries=[unknown_entry(key="SECRETKEY8f2d")])),
        )
        for path, doc in cases:
            with self.subTest(path=path):
                self.write_doc(path, doc)
                for method in ("POST", "PUT", "DELETE"):
                    with self.subTest(method=method):
                        out = self.server.handle(request(method, path, {"Origin": ORIGIN}), NOW)
                        self.assertEqual(out.status, 405)
                        self.assertEqual(out.headers["Allow"], "GET")
                        self.assertEqual(out.body, b'{"error":"method_not_allowed"}')
                        self.assertNotIn(b"SECRETKEY8f2d", out.body)

    def test_rust_route_source_matches_contract_and_never_logs_hex(self):
        tools = TOOLS.read_text()
        web = WEB_MOD.read_text()
        for token in (
            '"/api/v1/diagnostics/bt-metrics"',
            '"/api/v1/diagnostics/unknown-protocol"',
            'c"bt-metrics-v1.json"',
            'c"unknown-protocol-v1.json"',
            "pub const MAX_BT_METRICS_BYTES: usize = 4 * 1024;",
            "pub const MAX_UNKNOWN_PROTOCOL_BYTES: usize = 16 * 1024;",
            "validate_bt_metrics_json(",
            "validate_unknown_protocol_json(",
            "bt_metrics_json(&b, ctx.now_unix, ctx.now_monotonic_ms)",
            "unknown_protocol_json(&b, ctx.now_unix, ctx.now_monotonic_ms)",
            '#[serde(deny_unknown_fields)]',
            'deserialize_with = "required_nullable"',
            'deserialize_with = "present_required"',
            'skip_serializing_if = "Option::is_none"',
            "MAX_UNKNOWN_PROTOCOL_ENTRIES: usize = 64",
            "MAX_UNKNOWN_PROTOCOL_CAPTURE_ENTRIES: usize = 64",
            "MAX_UNKNOWN_PROTOCOL_CAPTURE_HEX_BYTES",
            "hex.len() / 2 > entry.byte_len",
        ):
            with self.subTest(token=token):
                self.assertIn(token, tools)
        for token in (
            '"/api/v1/diagnostics/bt-metrics"',
            '"/api/v1/diagnostics/unknown-protocol"',
            "bt_metrics_json: None",
            "unknown_protocol_json: None",
        ):
            with self.subTest(token=token):
                self.assertIn(token, web)
        self.assertIn("bt_metrics_json: Option<&'a [u8]>", tools)
        self.assertIn("unknown_protocol_json: Option<&'a [u8]>", tools)

        bt_start = tools.index('if req.path == "/api/v1/diagnostics/bt-metrics" {')
        bt_end = tools.index('    if req.path == "/api/v1/', bt_start + 1)
        unknown_start = tools.index('if req.path == "/api/v1/diagnostics/unknown-protocol" {')
        unknown_end = tools.index('    if req.path == "/api/v1/', unknown_start + 1)
        for route_block in (tools[bt_start:bt_end], tools[unknown_start:unknown_end]):
            self.assertIn('method_not_allowed("GET")', route_block)
            self.assertIn('RouteResponse::json("503 Service Unavailable", b"{\\"error\\":\\"unavailable\\"}")', route_block)
            self.assertIn("load_active_snapshot(", route_block)
            for forbidden in ("dmesg!", "println!", "eprintln!", "log::"):
                self.assertNotIn(forbidden, route_block)

        impl_start = tools.index("// Diagnostics: BT metrics (/api/v1/diagnostics/bt-metrics)")
        impl_end = tools.index("// Feature 7: Wi-Fi diagnostics", impl_start)
        impl = tools[impl_start:impl_end]
        for forbidden in ("dmesg!", "println!", "eprintln!", "log::"):
            self.assertNotIn(forbidden, impl)
        self.assertIn("capture: Option<UnknownProtocolCaptureWire>", impl)
        self.assertIn("Option::<T>::deserialize(deserializer)", impl)


if __name__ == "__main__":
    unittest.main()
