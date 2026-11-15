"""Pure-stdlib tests; no network or real device needed."""
import hashlib
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import carlinkit_diag as d  # noqa: E402


class FakeResponse:
    status = 200
    def __init__(self, raw=b"platform:AX1800\ncustom:yunlian\nserial:SECRET\n"):
        self.raw = raw
    def read(self, limit):
        return self.raw[:limit]


class FakeConnection:
    made = []
    def __init__(self, address, timeout):
        self.address = address
        self.requests = []
        self.closed = False
        self.made.append(self)
    def request(self, method, path, headers=None):
        self.requests.append((method, path, headers))
    def getresponse(self):
        return FakeResponse()
    def close(self):
        self.closed = True


class ProbeTests(unittest.TestCase):
    def test_only_one_safe_get_and_redacted_output(self):
        FakeConnection.made.clear()
        with patch.object(d.http.client, "HTTPConnection", FakeConnection):
            report = d.probe("192.168.50.100")
        conn = FakeConnection.made[0]
        self.assertEqual([(r[0], r[1]) for r in conn.requests], [("GET", "/cgi-bin/getversion.cgi")])
        self.assertTrue(conn.closed)
        self.assertEqual(report["fields"], {"platform": "AX1800", "custom": "yunlian"})
        self.assertNotIn("SECRET", str(report))

    def test_rejects_non_private_ipv4_and_ipv6(self):
        for addr in ["example.com", "::1", "8.8.8.8", "127.0.0.1", "0.0.0.0"]:
            with self.subTest(addr=addr), self.assertRaises(d.DiagnosticError):
                d.probe(addr)

    def test_parse_json_and_lines(self):
        raw = b'{"platform":"v851se","serial":"SECRET","get_showui":0}'
        self.assertEqual(d.parse_version(raw), {"platform": "v851se", "get_showui": "0"})
        self.assertEqual(d.parse_version(b"system_version=123\nplatform:AX1800"),
                         {"system_version": "123", "platform": "AX1800"})


def newc_entry(name: str, contents: bytes) -> bytes:
    fields = [1, 0o100644, 0, 0, 1, 0, len(contents), 0, 0, 0, 0, len(name) + 1, sum(contents) & 0xffffffff]
    header = b"070702" + b"".join(f"{n:08x}".encode() for n in fields)
    out = header + name.encode() + b"\0"
    out += bytes(-len(out) % 4)
    out += contents
    return out + bytes(-len(out) % 4)


class OfflineTests(unittest.TestCase):
    def test_cpio_crc(self):
        archive = newc_entry("kernel", b"hello") + newc_entry("TRAILER!!!", b"")
        entries = d.cpio_entries(archive)
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["cpio_crc_valid"])
        self.assertEqual(entries[0]["name"], "kernel")

    def test_ax_ota_parser_and_hashes(self):
        payload = b"HELLO123"
        img_md5 = hashlib.md5(payload).hexdigest()
        header = ("ota_version=0\n\nimg_type=kernel\nimg_name=xImage\nimg_size=8\n"
                  f"img_md5={img_md5}\n\nbs_size=512\n"
                  f"ota_img_packet_md5={img_md5}\n\n").encode()
        file = header + bytes(512 - len(header)) + payload
        meta, entries = d.ota_header(file)
        self.assertTrue(meta["payload_md5_matches"])
        self.assertTrue(meta["consumed_entire_file"])
        self.assertEqual(entries[0]["offset"], 512)
        self.assertTrue(entries[0]["embedded_md5_matches"])

    def test_squashfs_header(self):
        import struct
        sb = bytearray(96)
        sb[:4] = b"hsqs"
        struct.pack_into("<4I", sb, 4, 710, 0, 131072, 40)
        struct.pack_into("<6H", sb, 20, 3, 17, 0, 1, 4, 0)
        struct.pack_into("<Q", sb, 40, 12345)
        self.assertEqual(d.squashfs_info(sb)["compression"], "lzo")
        self.assertEqual(d.squashfs_info(sb)["bytes_used"], 12345)

    def test_invalid_input(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "not-firmware.swu"
            p.write_bytes(b"???????")
            with self.assertRaisesRegex(d.DiagnosticError, "failed firmware lookup"):
                d.inspect(p)


if __name__ == "__main__":
    unittest.main()
