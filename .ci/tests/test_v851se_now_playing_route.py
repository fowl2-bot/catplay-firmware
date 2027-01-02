"""Offline contract tests for GET /api/v1/media/now-playing.

The Rust unit tests in carlinkit-otalib are authoritative for the native HTTP
server; this pure-Python suite pins the fail-closed behavior and source wiring
without a compiler, device, or network listener.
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
from v851se_webui_contract import MAX_NOW_PLAYING, OfflineServerContract  # noqa: E402

NOW = datetime(2026, 12, 29, 0, 0, 0, tzinfo=timezone.utc)
NOW_MS = int(NOW.timestamp() * 1000)
HOST = "192.168.50.2:8080"
ORIGIN = "http://" + HOST
PATH = "/api/v1/media/now-playing"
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


def snapshot(**overrides: object) -> dict:
    doc = {
        "schema_version": 1,
        "title": "Night Drive",
        "artist": "Band Name",
        "album": "Album",
        "playback_state": "playing",
        "duration_ms": 180000,
        "elapsed_ms": 42000,
        "sampled_at": NOW_MS - 2000,
    }
    doc.update(overrides)
    return doc


class NowPlayingRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="v851se-now-playing-", dir="/tmp")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "catplay"
        self.directory.mkdir(mode=0o700)
        self.directory.chmod(0o700)
        self.file = self.directory / "now-playing-v1.json"
        self.server = OfflineServerContract(self.directory, os.getuid(), HOST, ORIGIN, {})

    def clean_file(self):
        if self.file.is_symlink() or self.file.is_file():
            self.file.unlink()
        elif self.file.exists():
            shutil.rmtree(self.file)

    def write_raw(self, raw: bytes, mtime: datetime = NOW, mode: int = 0o600):
        self.clean_file()
        self.file.write_bytes(raw)
        self.file.chmod(mode)
        os.utime(self.file, (mtime.timestamp(), mtime.timestamp()))

    def write_doc(self, doc: dict | None = None, **overrides: object):
        self.write_raw(encode(snapshot(**overrides) if doc is None else doc))

    def assert_unavailable(self, out, *secrets: str):
        self.assertEqual(out.status, 503)
        self.assertEqual(out.body, b'{"error":"unavailable"}')
        self.assertEqual(out.headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(out.headers["Cache-Control"], "no-store")
        self.assertEqual(out.headers["X-Content-Type-Options"], "nosniff")
        for value in (str(self.directory), str(self.file), *secrets):
            self.assertNotIn(value.encode(), out.body)

    def test_valid_snapshot_returns_bounded_200_json_and_headers(self):
        self.write_doc()
        out = self.server.handle(request("GET", PATH), NOW)
        self.assertEqual(out.status, 200)
        self.assertEqual(out.headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(out.headers["Cache-Control"], "no-store")
        self.assertEqual(out.headers["X-Content-Type-Options"], "nosniff")
        self.assertNotIn("Access-Control-Allow-Origin", out.headers)
        self.assertEqual(int(out.headers["Content-Length"]), len(out.body))
        self.assertLessEqual(len(out.body), MAX_NOW_PLAYING)
        body = json.loads(out.body)
        self.assertEqual(body, {
            "available": True,
            "title": "Night Drive",
            "artist": "Band Name",
            "album": "Album",
            "duration_ms": 180000,
            "elapsed_ms": 42000,
            "playback_status": "playing",
            "source": "iap2",
        })
        for hidden in ("schema_version", "sampled_at", "artwork", "playback_state"):
            self.assertNotIn(hidden, out.body.decode())

        # Three bounded 256-byte text fields still fit the 2 KiB response.
        longest = "A" * 256
        self.write_doc(title=longest, artist=longest, album=longest)
        out = self.server.handle(request("GET", PATH), NOW)
        self.assertEqual(out.status, 200)
        self.assertLessEqual(len(out.body), MAX_NOW_PLAYING)
        self.assertEqual(json.loads(out.body)["title"], longest)

    def test_empty_valid_snapshot_reports_available_false(self):
        self.write_doc({
            "schema_version": 1,
            "title": None,
            "artist": None,
            "album": None,
            "playback_state": "unknown",
            "duration_ms": None,
            "elapsed_ms": None,
            "sampled_at": None,
        })
        out = self.server.handle(request("GET", PATH), NOW)
        self.assertEqual(out.status, 200)
        self.assertEqual(out.body, b'{"available":false}')

    def test_missing_corrupt_oversized_and_nonregular_fail_closed(self):
        self.assert_unavailable(self.server.handle(request("GET", PATH), NOW))

        self.write_raw(b"")
        self.assert_unavailable(self.server.handle(request("GET", PATH), NOW))

        self.write_raw(b'{"title":"SECRET-TITLE-8f2d"')
        self.assert_unavailable(self.server.handle(request("GET", PATH), NOW), "SECRET-TITLE-8f2d")

        self.write_raw(b" " * (MAX_NOW_PLAYING + 1))
        self.assert_unavailable(self.server.handle(request("GET", PATH), NOW))

        self.clean_file()
        self.file.mkdir()
        self.assert_unavailable(self.server.handle(request("GET", PATH), NOW))

    def test_symlink_mode_and_freshness_fail_closed(self):
        self.write_doc()
        out = self.server.handle(request("GET", PATH), NOW)
        self.assertEqual(out.status, 200)

        self.file.chmod(0o644)
        self.assert_unavailable(self.server.handle(request("GET", PATH), NOW), "Night Drive")
        self.file.chmod(0o600)

        for mtime in (NOW - timedelta(seconds=61), NOW + timedelta(seconds=6)):
            self.write_doc()
            os.utime(self.file, (mtime.timestamp(), mtime.timestamp()))
            self.assert_unavailable(self.server.handle(request("GET", PATH), NOW), "Night Drive")

        self.directory.chmod(0o755)
        self.write_doc()
        self.assert_unavailable(self.server.handle(request("GET", PATH), NOW), "Night Drive")
        self.directory.chmod(0o700)

        target = Path(self.temp.name) / "external.json"
        target.write_bytes(encode(snapshot(title="SECRET-TITLE-8f2d")))
        self.clean_file()
        self.file.symlink_to(target)
        self.assert_unavailable(self.server.handle(request("GET", PATH), NOW), "SECRET-TITLE-8f2d")

    def test_invalid_schema_and_future_timestamp_fail_closed_without_leak(self):
        secret = "SECRET-TITLE-8f2d"
        base = snapshot(title=secret, artist="SECRET-ARTIST-8f2d", album="SECRET-ALBUM-8f2d")
        cases = []
        cases.append({**base, "artwork": "SECRET-ARTWORK"})
        cases.append({k: v for k, v in base.items() if k != "album"})
        cases.append({k: v for k, v in base.items() if k != "sampled_at"})
        cases.append({**base, "schema_version": 2})
        cases.append({**base, "playback_state": "buffering"})
        cases.append({**base, "title": "A" * 257})
        cases.append({**base, "title": "Night\nDrive"})
        cases.append({**base, "title": "Night\u202eDrive"})
        cases.append({**base, "title": " Night Drive"})
        cases.append({**base, "elapsed_ms": 180001})
        cases.append({**base, "elapsed_ms": None})
        cases.append({**base, "duration_ms": -1})
        cases.append({**base, "elapsed_ms": True})
        cases.append({**base, "sampled_at": NOW_MS + 6000})
        for doc in cases:
            with self.subTest(doc=doc):
                self.write_doc(doc)
                self.assert_unavailable(
                    self.server.handle(request("GET", PATH), NOW),
                    secret, "SECRET-ARTIST-8f2d", "SECRET-ALBUM-8f2d", "SECRET-ARTWORK",
                )

    def test_unauthorized_returns_403_without_metadata(self):
        secret = "SECRET-TITLE-8f2d"
        self.write_doc(title=secret)
        for method, headers in (
            ("GET", {"Host": "evil.example"}),
            ("GET", {"Origin": "http://evil.example"}),
            ("POST", {"Origin": "http://evil.example"}),
        ):
            with self.subTest(method=method, headers=headers):
                out = self.server.handle(request(method, PATH, headers), NOW)
                self.assertEqual(out.status, 403)
                self.assertEqual(out.body, b'{"error":"forbidden"}')
                self.assertNotIn(secret.encode(), out.body)
                self.assertNotIn(str(self.directory).encode(), out.body)

    def test_non_get_returns_405_allow_get_without_metadata(self):
        secret = "SECRET-TITLE-8f2d"
        self.write_doc(title=secret)
        for method in ("POST", "PUT", "DELETE"):
            with self.subTest(method=method):
                out = self.server.handle(request(method, PATH, {"Origin": ORIGIN}), NOW)
                self.assertEqual(out.status, 405)
                self.assertEqual(out.headers["Allow"], "GET")
                self.assertEqual(out.body, b'{"error":"method_not_allowed"}')
                self.assertNotIn(secret.encode(), out.body)

    def test_rust_route_source_matches_contract(self):
        tools = TOOLS.read_text()
        web = WEB_MOD.read_text()
        for token in (
            '"/api/v1/media/now-playing"',
            'c"now-playing-v1.json"',
            "pub const MAX_NOW_PLAYING_BYTES: usize = 2 * 1024;",
            "load_active_snapshot(",
            "validate_now_playing_json(",
            "now_playing_json(&b, ctx.now_unix, ctx.now_monotonic_ms)",
            '#[serde(deny_unknown_fields)]',
            "const MAX_NOW_PLAYING_TEXT_BYTES: usize = 256;",
            '"available":false',
            'source: "iap2"',
            'playback_status: doc.playback_state',
        ):
            with self.subTest(token=token):
                self.assertIn(token, tools)
        route_start = tools.index('if req.path == "/api/v1/media/now-playing" {')
        route_end = tools.index('if req.path == "/api/v1/diagnostics/wifi" {', route_start)
        route_block = tools[route_start:route_end]
        self.assertIn('method_not_allowed("GET")', route_block)
        self.assertIn('RouteResponse::json("503 Service Unavailable", b"{\\"error\\":\\"unavailable\\"}")', route_block)
        self.assertNotIn("req.path", route_block.replace('req.path == "/api/v1/media/now-playing"', ""))
        for forbidden in ("dmesg!", "println!", "eprintln!", "log::"):
            self.assertNotIn(forbidden, route_block)
        impl_start = tools.index("// Media: Now Playing (/api/v1/media/now-playing)")
        impl_end = tools.index("// Feature 7: Wi-Fi diagnostics", impl_start)
        impl = tools[impl_start:impl_end]
        for forbidden in ("dmesg!", "println!", "eprintln!", "log::"):
            self.assertNotIn(forbidden, impl)
        self.assertIn('"/api/v1/media/now-playing"', web)
        self.assertIn("now_playing_json: None", web)
        self.assertIn('now_playing_json: Option<&\'a [u8]>', tools)


if __name__ == "__main__":
    unittest.main()
