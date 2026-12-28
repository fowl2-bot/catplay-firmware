import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

from verify_boot0_raw_layout import MAGIC, STAMP_VALUE, verify_boot0_raw_layout

PAGE, SPARE, PPB = 2048, 64, 64
STRIDE = PAGE + SPARE
SPL = Path(__file__).resolve().parent.parent / "spl-fel-window/out/sunxi-spl-nand-5sfel.bin"


def boot0(length=40 * 1024):
    data = bytearray((i * 253 ^ i >> 8) & 255 for i in range(length))
    struct.pack_into("<I8sII", data, 0, 0xEA000016, MAGIC, STAMP_VALUE, length)
    total = sum(struct.unpack(f"<{length // 4}I", data)) & 0xFFFFFFFF
    struct.pack_into("<I", data, 0x0C, total)
    return bytes(data)


def raw_with_copy(image, width, block=0, bad_markers=()):
    raw = bytearray(b"\xff" * (8 * PPB * STRIDE))
    start = block * PPB * STRIDE
    for page, off in enumerate(range(0, len(image), width)):
        base = start + page * STRIDE
        chunk = image[off:off + width]
        raw[base:base + len(chunk)] = chunk
    for page, marker in bad_markers:
        raw[start + page * STRIDE + PAGE] = marker
    return raw


class TestBoot0RawLayout(unittest.TestCase):
    def check_copy(self, image, width, expected, block=0):
        report = verify_boot0_raw_layout(raw_with_copy(image, width, block), PAGE, SPARE, PPB)
        self.assertEqual(len(report["blocks"]), 8)
        self.assertEqual(report["valid_copies"], 1)
        match = report["blocks"][block]
        self.assertEqual(match["matched_strides"], [expected])
        self.assertEqual(match["factory_bad_block_markers"], [0xFF, 0xFF])
        self.assertTrue(match["strides"][expected]["checksum_pass"])
        self.assertEqual(match["strides"][expected]["length"], len(image))
        self.assertEqual(match["strides"][expected]["sha256"], hashlib.sha256(image).hexdigest())

    def test_brom_stride_multi_page_spl_larger_than_32k(self):
        self.check_copy(boot0(), 1024, "brom_1024_per_page", block=7)

    def test_full_page_stride(self):
        self.check_copy(boot0(), PAGE, "full_page", block=3)

    def test_corrupt_checksum_is_rejected(self):
        image = bytearray(boot0())
        image[-10] ^= 1
        report = verify_boot0_raw_layout(raw_with_copy(image, 1024), PAGE, SPARE, PPB)
        self.assertEqual(report["valid_copies"], 0)
        self.assertIs(report["blocks"][0]["strides"]["brom_1024_per_page"]["checksum_pass"], False)

    def test_corrupt_magic_is_rejected(self):
        image = bytearray(boot0())
        image[5] ^= 1
        report = verify_boot0_raw_layout(raw_with_copy(image, 1024), PAGE, SPARE, PPB)
        self.assertEqual(report["valid_copies"], 0)
        self.assertIs(report["blocks"][0]["strides"]["brom_1024_per_page"]["magic_match"], False)

    def test_factory_bad_block_markers_on_either_page(self):
        for marker_page in (0, 1):
            with self.subTest(page=marker_page):
                raw = raw_with_copy(boot0(), 1024, bad_markers=[(marker_page, 0x7F)])
                report = verify_boot0_raw_layout(raw, PAGE, SPARE, PPB)
                self.assertEqual(report["valid_copies"], 0)
                block = report["blocks"][0]
                self.assertTrue(block["factory_bad_block"])
                self.assertEqual(block["factory_bad_block_markers"][marker_page], 0x7F)
                self.assertTrue(block["strides"]["brom_1024_per_page"]["checksum_pass"])

    def test_real_spl_wrapped_in_raw_nand(self):
        image = SPL.read_bytes()
        self.assertGreater(len(image), 32 * 1024)
        self.check_copy(image, 1024, "brom_1024_per_page", block=2)

    def test_invalid_branch_and_length(self):
        for offset, value in ((0, 0), (0x10, 0), (0x10, 35), (0x10, 128 * 1024 + 4)):
            with self.subTest(offset=offset, value=value):
                data = bytearray(boot0())
                struct.pack_into("<I", data, offset, value)
                result = verify_boot0_raw_layout(raw_with_copy(data, 1024), PAGE, SPARE, PPB)
                self.assertEqual(result["valid_copies"], 0)

    def test_ecc_summary_and_manifest_hash_mismatch(self):
        dump = raw_with_copy(boot0(), 1024)
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "manifest.jsonl"
            entry = {
                "page": 0, "ecc_status": 0x10, "ecc_class": "corrected",
                "transfer_bytes": STRIDE, "page_sha256": hashlib.sha256(dump[:STRIDE]).hexdigest(),
            }
            manifest.write_text(json.dumps(entry) + "\n")
            report = verify_boot0_raw_layout(dump, PAGE, SPARE, PPB, manifest)
            self.assertEqual(report["blocks"][0]["ecc_summary"], {
                "statuses": {"0x10": 1}, "classes": {"corrected": 1}, "missing": 63,
            })
            dump[200] ^= 1
            with self.assertRaisesRegex(ValueError, "hash does not match raw page 0"):
                verify_boot0_raw_layout(dump, PAGE, SPARE, PPB, manifest)

    def test_cli_exits_nonzero_when_no_copy_is_valid(self):
        with tempfile.TemporaryDirectory() as tmp:
            dump = Path(tmp) / "empty.bin"
            dump.write_bytes(bytes())
            process = subprocess.run([
                sys.executable, str(Path(__file__).with_name("verify_boot0_raw_layout.py")),
                str(dump), "--page-size", str(PAGE), "--spare-size", str(SPARE),
            ], capture_output=True, text=True)
            self.assertEqual(process.returncode, 1)
            self.assertEqual(json.loads(process.stdout)["valid_copies"], 0)
