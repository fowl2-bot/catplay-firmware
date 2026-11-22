"""No listener/device: negative HTTP, status IPC and write-authorization fixtures."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from v851se_webui_contract import (  # noqa: E402
    MAX_SNAPSHOT, OfflineServerContract, Rejected, normalize_property,
    parse_request, read_private_snapshot, read_socket_request, validate_snapshot,
)

NOW = datetime(2026, 11, 23, 0, 0, 0, tzinfo=timezone.utc)
HOST = "192.168.50.2:8080"
ORIGIN = "https://192.168.50.2:8080"
SECRET = bytes(range(32))
DEFS = {"volume": {"type": "int", "min": 0, "max": 100},
        "projection": {"type": "bool"},
        "mode": {"type": "enum", "values": ["carplay", "android-auto"]},
        "label": {"type": "string", "min_len": 0, "max_len": 32}}


def status() -> dict:
    return {"schema_version": 1, "captured_at": NOW.isoformat().replace("+00:00", "Z"),
            "source": {"availability": "available", "last_transition_at": None},
            "revisions": {"engine": "v851se", "firmware": None},
            "links": {"car_usb": "connected", "phone_session": "unknown", "bluetooth": "unknown", "wifi": "unknown"},
            "displays": {"main": "unknown", "alternate": "unsupported",
                         "negotiated": {"width_px": None, "height_px": None, "max_fps": None, "dpi": None}},
            "platform": {"board_id": "v851se", "soc": "Allwinner-V851S", "radio": None, "ram_bytes": 67108864},
            "acceptance": {"target_artifacts_verified": True, "root_medium_verified": False, "recovery_verified": None},
            "last_error": {"code": None, "origin": None}}


def encode(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def request(method: str, path: str, body: bytes = b"", headers: dict | None = None) -> bytes:
    h = {"Host": HOST}
    if body or method == "PUT":
        h["Content-Length"] = str(len(body))
    if headers:
        h.update(headers)
    return ((f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items()) + "\r\n").encode() + body)


class ContractFixtures(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="v851se-webui-", dir="/tmp")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.directory = self.root / "catplay"
        self.directory.mkdir(mode=0o700)
        self.owner = os.getuid()
        self.snapshot = self.directory / "status-v1.json"
        self.write_snapshot()
        self.server = OfflineServerContract(self.directory, self.owner, HOST, ORIGIN, DEFS)

    def write_snapshot(self, document=None, raw=None, at=NOW):
        if raw is None:
            raw = encode(status() if document is None else document)
        self.snapshot.write_bytes(raw)
        self.snapshot.chmod(0o600)
        os.utime(self.snapshot, (at.timestamp(), at.timestamp()))

    def test_valid_document_and_fixed_endpoint(self):
        raw = read_private_snapshot(self.directory, self.owner, NOW)
        self.assertEqual(validate_snapshot(raw, NOW)["links"]["car_usb"], "connected")
        response = self.server.handle(request("GET", "/api/v1/status"), NOW)
        self.assertEqual(response.status, 200)
        self.assertEqual(response.body, raw)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("default-src 'none'", response.headers["Content-Security-Policy"])
        self.assertEqual(int(response.headers["Content-Length"]), len(raw))
        self.assertNotIn("Access-Control-Allow-Origin", response.headers)

    def test_missing_snapshots_are_503_not_internal_errors(self):
        self.snapshot.unlink()
        response = self.server.handle(request("GET", "/api/v1/status"), NOW)
        self.assertEqual(response.status, 503)
        self.assertEqual(response.body, b'{"error":"unavailable"}')
        self.assertNotIn(str(self.directory).encode(), response.body)

    def test_invalid_json(self):
        for raw in (b"", b"{", b"null", b"[]", b"\xef\xbb\xbf{}", b"\xff", b'{"x":NaN}'):
            with self.subTest(raw=raw):
                self.write_snapshot(raw=raw)
                self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW).status, 503)

    def test_no_unknown_or_duplicate_root_keys(self):
        s = status()
        s["wifi_psk"] = "SECRET"
        self.write_snapshot(s)
        self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW).status, 503)
        self.write_snapshot(raw=encode(status())[:-1] + b',"schema_version":1}')
        self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW).status, 503)

    def test_no_unknown_nested_or_sensitive_fields(self):
        for group in ("source", "revisions", "links", "displays", "platform", "acceptance", "last_error"):
            with self.subTest(group=group):
                s = status()
                s[group]["secret"] = "not-allowlisted"
                self.write_snapshot(s)
                self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW).status, 503)

    def test_bounded_snapshot_size(self):
        self.write_snapshot(raw=b" " * (MAX_SNAPSHOT + 1))
        self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW).status, 503)

    def test_schema_enums_and_type_checks(self):
        cases = [("links", "car_usb", "encrypted"), ("links", "wifi", True),
                 ("platform", "ram_bytes", True), ("platform", "board_id", "bad key!"),
                 ("acceptance", "recovery_verified", 0), ("last_error", "origin", "filesystem"),
                 ("last_error", "code", "secret:password"), ("displays", "main", "playing")]
        for group, key, value in cases:
            with self.subTest(group=group, key=key):
                s = status()
                s[group][key] = value
                self.write_snapshot(s)
                self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW).status, 503)

    def test_optional_dimensions_and_bounds(self):
        for value in (0, -1, True, 16385, "100"):
            with self.subTest(value=value):
                s = status()
                s["displays"]["negotiated"]["width_px"] = value
                self.write_snapshot(s)
                self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW).status, 503)

    def test_stale_and_future_producer_clock(self):
        self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW + timedelta(seconds=61)).status, 503)
        self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW - timedelta(seconds=6)).status, 503)
        self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW + timedelta(seconds=60)).status, 200)

    def test_future_or_stale_filesystem_mtime(self):
        for offset in (-61, 6):
            with self.subTest(offset=offset):
                self.write_snapshot(at=NOW + timedelta(seconds=offset))
                self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW).status, 503)

    def test_symlink_snapshot_denied(self):
        target = self.root / "external.json"
        target.write_bytes(encode(status()))
        self.snapshot.unlink()
        self.snapshot.symlink_to(target)
        self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW).status, 503)

    def test_symlink_directory_denied(self):
        true_dir = self.root / "real"
        true_dir.mkdir(mode=0o700)
        self.directory.rename(true_dir)
        self.directory.symlink_to(true_dir, target_is_directory=True)
        self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW).status, 503)

    def test_insecure_directory_and_file_modes(self):
        self.directory.chmod(0o755)
        self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW).status, 503)
        self.directory.chmod(0o700)
        self.snapshot.chmod(0o644)
        self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW).status, 503)

    def test_wrong_file_owner_fail_closed(self):
        self.server.owner_uid = self.owner + 1
        self.assertEqual(self.server.handle(request("GET", "/api/v1/status"), NOW).status, 503)

    def test_partial_atomic_writer_not_observable(self):
        original = read_private_snapshot(self.directory, self.owner, NOW)
        temp = self.directory / "status-v1.json.tmp"
        temp.write_bytes(b"{")
        temp.chmod(0o600)
        self.assertEqual(read_private_snapshot(self.directory, self.owner, NOW), original)
        s = status()
        s["links"]["car_usb"] = "disconnected"
        temp.write_bytes(encode(s))
        os.utime(temp, (NOW.timestamp(), NOW.timestamp()))
        temp.replace(self.snapshot)
        self.assertEqual(validate_snapshot(read_private_snapshot(self.directory, self.owner, NOW), NOW)["links"]["car_usb"], "disconnected")

    def test_status_wrong_method_is_405(self):
        r = self.server.handle(request("POST", "/api/v1/status"), NOW)
        self.assertEqual((r.status, r.headers["Allow"]), (405, "GET"))

    def test_unknown_endpoint_is_404(self):
        self.assertEqual(self.server.handle(request("GET", "/cgi-bin/reboot.cgi"), NOW).status, 404)

    def test_host_check_prevents_rebinding(self):
        self.assertEqual(self.server.handle(request("GET", "/api/v1/status", headers={"Host": "evil.example"}), NOW).status, 403)

    def test_header_smuggling_and_overflow_rejected(self):
        bad = [b"GET /api/v1/status HTTP/1.1\r\nHost: ok\r\nHost: nope\r\n\r\n",
               b"GET /api/v1/status HTTP/1.0\r\nHost: ok\r\n\r\n",
               b"GET /api/v1/status HTTP/1.1\r\nHost: ok\r\nTransfer-Encoding: chunked\r\n\r\n",
               b"PUT /prop/volume HTTP/1.1\r\nHost: ok\r\nContent-Length: 257\r\n\r\n",
               b"PUT /prop/volume HTTP/1.1\r\nHost: ok\r\n\r\n",
               b"GET /api/v1/status HTTP/1.1\r\nHost: ok\r\nContent-Length: 4\r\n\r\n",
               b"GET /api/v1/status HTTP/1.1\r\nHost: ok\r\nContent-Length: 0\r\nContent-Length: 0\r\n\r\n",
               b"GET /api%2fv1/status HTTP/1.1\r\nHost: ok\r\n\r\n",
               b"GET /api/v1/status HTTP/1.1\r\nHost:\xff\r\n\r\n",
               b"GET /api/v1/status HTTP/1.1\r\n Host: ok\r\n\r\n",
               b"GET /api/v1/status HTTP/1.1\r\nHost: ok\r\nX-Long: " + b"A" * 5000 + b"\r\n\r\n"]
        for raw in bad:
            with self.subTest(raw=raw[:65]):
                with self.assertRaises(Rejected):
                    parse_request(raw)

    def test_unicode_header_boundary_never_panics(self):
        raw = b"GET /x HTTP/1.1\r\nHost: ok\r\ncontent-length\xe9: 2\r\n\r\n"
        with self.assertRaises(Rejected):
            parse_request(raw)

    def test_slow_client_socketpair_timeout(self):
        a, b = socket.socketpair()
        try:
            b.sendall(b"GET /api/v1/status HTTP/1.1\r\nHost:")
            with self.assertRaises(Rejected):
                read_socket_request(a, timeout=0.04)
        finally:
            a.close()
            b.close()

    def test_trickle_client_cannot_extend_absolute_deadline(self):
        a, b = socket.socketpair()
        stop = threading.Event()
        def trickle():
            for byte in b"GET /api/v1/status HTTP/1.1\r\nHost: ":
                if stop.is_set():
                    break
                try:
                    b.sendall(bytes([byte]))
                except OSError:
                    break
                time.sleep(0.015)
        t = threading.Thread(target=trickle, daemon=True)
        t.start()
        try:
            start = time.monotonic()
            with self.assertRaises(Rejected):
                read_socket_request(a, timeout=0.09)
            self.assertLess(time.monotonic() - start, 0.25)
        finally:
            stop.set()
            a.close()
            b.close()
            t.join(timeout=0.5)

    def test_socketpair_complete_request(self):
        a, b = socket.socketpair()
        try:
            b.sendall(request("GET", "/api/v1/status"))
            self.assertEqual(read_socket_request(a, timeout=0.05).path, "/api/v1/status")
        finally:
            a.close()
            b.close()

    def test_properties_anonymous_get_and_put_denied(self):
        for req in (request("GET", "/props"), request("PUT", "/prop/volume", b"23", {"Content-Type": "text/plain"})):
            self.assertEqual(self.server.handle(req, NOW).status, 403)

    def authorized(self, method: str, path: str, body: bytes = b"", extra=None):
        csrf = hmac.new(SECRET, b"catplay-admin-csrf-v1:" + ORIGIN.encode(), hashlib.sha256).hexdigest()
        headers = {"Origin": ORIGIN, "X-Admin-Token": SECRET.hex(), "X-Csrf-Token": csrf}
        if extra:
            headers.update(extra)
        return request(method, path, body, headers)

    def test_no_transport_security_always_denies_writes(self):
        self.server.admin_secret = SECRET
        r = self.server.handle(self.authorized("PUT", "/prop/volume", b"35", {"Content-Type": "text/plain"}), NOW)
        self.assertEqual(r.status, 403)

    def test_missing_secret_denied(self):
        self.server.transport_proven_secure = True
        self.assertEqual(self.server.handle(self.authorized("GET", "/props"), NOW).status, 403)

    def test_short_secret_denied(self):
        self.server.transport_proven_secure = True
        self.server.admin_secret = b"12345678"
        self.assertEqual(self.server.handle(self.authorized("PUT", "/prop/volume", b"20", {"Content-Type": "text/plain"}), NOW).status, 403)

    def test_origin_and_csrf_must_both_match(self):
        self.server.transport_proven_secure = True
        self.server.admin_secret = SECRET
        self.assertEqual(self.server.handle(self.authorized("PUT", "/prop/volume", b"1", {"Origin": "https://evil.example", "Content-Type": "text/plain"}), NOW).status, 403)
        self.assertEqual(self.server.handle(self.authorized("PUT", "/prop/volume", b"1", {"X-Csrf-Token": "1234", "Content-Type": "text/plain"}), NOW).status, 403)
        self.assertEqual(self.server.handle(self.authorized("PUT", "/prop/volume", b"1", {"X-Admin-Token": "1234", "Content-Type": "text/plain"}), NOW).status, 403)

    def test_authorized_typed_write_is_pure_no_persistence(self):
        self.server.transport_proven_secure = True
        self.server.admin_secret = SECRET
        r = self.server.handle(self.authorized("PUT", "/prop/volume", b"42", {"Content-Type": "text/plain"}), NOW)
        self.assertEqual(r.status, 200)
        self.assertEqual(json.loads(r.body), {"normalized": "42"})
        self.assertFalse((self.root / "carlinkit-props.tsv").exists())

    def test_authorized_props_read_only_protected(self):
        self.server.transport_proven_secure = True
        self.server.admin_secret = SECRET
        r = self.server.handle(self.authorized("GET", "/props"), NOW)
        self.assertEqual(r.status, 200)
        self.assertEqual(json.loads(r.body)["volume"]["max"], 100)

    def test_typed_limits_and_name_allowlist(self):
        self.server.transport_proven_secure = True
        self.server.admin_secret = SECRET
        invalid = [("volume", b"101"), ("volume", b"-1"), ("volume", b"+1"),
                   ("volume", b"3.5"), ("mode", b"invalid"), ("projection", b"True"),
                   ("label", b"\x00"), ("label", b"a" * 33), ("unknown", b"2")]
        for name, value in invalid:
            with self.subTest(name=name, value=value[:16]):
                self.assertEqual(self.server.handle(self.authorized("PUT", "/prop/" + name, value, {"Content-Type": "text/plain"}), NOW).status, 400)

    def test_correct_values_are_normalized(self):
        self.assertEqual(normalize_property("projection", b"1", DEFS), "true")
        self.assertEqual(normalize_property("projection", b"0", DEFS), "false")
        self.assertEqual(normalize_property("mode", b"carplay", DEFS), "carplay")
        self.assertEqual(normalize_property("volume", b"42", DEFS), "42")

    def test_write_content_type_required(self):
        self.server.transport_proven_secure = True
        self.server.admin_secret = SECRET
        self.assertEqual(self.server.handle(self.authorized("PUT", "/prop/volume", b"1"), NOW).status, 415)

    def test_no_unredacted_error_from_unavailable_status(self):
        self.snapshot.unlink()
        body = self.server.handle(request("GET", "/api/v1/status"), NOW).body
        self.assertNotIn(b"/run", body)
        self.assertNotIn(b"tmp", body)
        self.assertNotIn(b"password", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
