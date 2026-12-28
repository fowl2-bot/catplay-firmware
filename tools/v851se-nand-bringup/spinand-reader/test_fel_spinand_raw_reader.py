#!/usr/bin/env python3
"""Offline tests for the protection-preserving raw SPI-NAND FEL reader."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import fel_spinand_raw_reader as mod
from fel_spinand_raw_reader import (
    EccProfile,
    EccUncorrectableError,
    MockSpiNandTransport,
    ReadOnlyPolicy,
    ReadOnlyViolation,
    SpiNandGeometry,
    TransferError,
    VerificationError,
    classify_page_ecc,
    dump_chip_verified,
    inspect_bad_block_markers,
    probe_readonly,
    read_raw_page,
    verify_dump_passes,
)

GEO_2K = SpiNandGeometry(page_size=2048, spare_size=64, pages_per_block=64, blocks_per_die=1)
GEO_4K = SpiNandGeometry(page_size=4096, spare_size=128, pages_per_block=64, blocks_per_die=1)

CLEAN = 0x00   # ECC field 0
CORRECTED = 0x10  # ECC field 1 (mask 0x30, shift 4)
UNCORR = 0x20     # ECC field 2
UNKNOWN = 0x30    # ECC field 3


class TestReadOnlyPolicy(unittest.TestCase):
    def test_allowed_opcodes_pass(self):
        policy = ReadOnlyPolicy()
        for op in (0x9F, 0x0F, 0x13, 0x03):
            policy.check(op)  # no exception

    def test_forbidden_opcodes_rejected(self):
        policy = ReadOnlyPolicy()
        forbidden = [0xFF, 0x1F, 0x06, 0x04, 0x02, 0x84, 0x10, 0xD8, 0x05, 0xAB, 0x0B, 0x32]
        for op in forbidden:
            with self.assertRaises(ReadOnlyViolation):
                policy.check(op)

    def test_transport_rejects_forbidden_and_records(self):
        transport = MockSpiNandTransport(GEO_2K)
        for op in (0xFF, 0x1F, 0x06, 0x02, 0xD8, 0x04, 0x10, 0x84):
            with self.assertRaises(ReadOnlyViolation):
                transport.spi_xfer(bytes([op]), 0)
            self.assertIn(op, transport.rejected_opcodes)
        # No forbidden opcode leaked into issued list.
        for op in transport.issued_opcodes:
            self.assertNotIn(op, (0xFF, 0x1F, 0x06, 0x02, 0xD8, 0x04, 0x10, 0x84))


class TestProbe(unittest.TestCase):
    def _make(self, ecc_status=0):
        return MockSpiNandTransport(
            GEO_2K,
            jedec_id=b"\xef\xaa\x21",
            feature_values={0xA0: 0x00, 0xB0: 0x10, 0xC0: 0x00},
        )

    def test_probe_non_destructive(self):
        transport = self._make()
        res = probe_readonly(transport)
        self.assertEqual(res.jedec_id, b"\xef\xaa\x21")
        self.assertEqual(res.protect, 0x00)
        self.assertEqual(res.config, 0x10)
        self.assertEqual(res.status, 0x00)
        # Only allowed opcodes issued.
        self.assertTrue(set(transport.issued_opcodes).issubset(mod.READ_ONLY_ALLOWED))
        for op in transport.issued_opcodes:
            self.assertNotEqual(op, 0xFF)
            self.assertNotEqual(op, 0x1F)

    def test_probe_4k(self):
        transport = MockSpiNandTransport(GEO_4K, jedec_id=b"\xc8\xd4\x00")
        self.assertEqual(probe_readonly(transport).jedec_id, b"\xc8\xd4\x00")

    def test_probe_handles_both_jedec_variants(self):
        for dummy in (False, True):
            with self.subTest(dummy=dummy):
                transport = MockSpiNandTransport(GEO_2K, rdid_dummy=dummy)
                report = probe_readonly(transport)
                self.assertEqual(report.jedec_id, b"\xef\xaa\x21")
                self.assertEqual(report.rdid_no_dummy, b"\x00\xef\xaa\x21" if dummy else b"\xef\xaa\x21\x00")
                self.assertEqual(report.rdid_dummy0, b"\xef\xaa\x21\x00" if dummy else b"\xaa\x21\x00\x00")

    def test_unknown_jedec_stops_before_feature_reads(self):
        for dummy in (False, True):
            transport = MockSpiNandTransport(GEO_2K, jedec_id=b"\x12\xef\x45", rdid_dummy=dummy)
            with self.assertRaisesRegex(ValueError, "unknown JEDEC"):
                probe_readonly(transport)
            self.assertEqual(transport.issued_opcodes, [0x9F, 0x9F])


class TestRawPageCapture(unittest.TestCase):
    def test_exact_bytes_2k(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CLEAN)
        for idx in (0, 1, 63, 64):
            if idx >= GEO_2K.total_pages:
                continue
            pr = read_raw_page(transport, GEO_2K, idx)
            self.assertEqual(len(pr.data), GEO_2K.raw_page_size)
            self.assertEqual(pr.data, transport._page_bytes(idx))
            self.assertEqual(pr.ecc_class, "clean")
            self.assertFalse(pr.bad_block)

    def test_exact_bytes_4k(self):
        transport = MockSpiNandTransport(GEO_4K, ecc_status=CLEAN)
        for idx in (0, 1, 5, 63):
            pr = read_raw_page(transport, GEO_4K, idx)
            self.assertEqual(len(pr.data), GEO_4K.raw_page_size)
            self.assertEqual(pr.data, transport._page_bytes(idx))

    def test_main_plus_oob_length(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CLEAN)
        pr = read_raw_page(transport, GEO_2K, 0)
        self.assertEqual(len(pr.data), 2048 + 64)
        self.assertEqual(pr.transfer_bytes, 2048 + 64)

    def test_custom_page_data(self):
        payload = (bytes(range(256)) * ((GEO_2K.raw_page_size // 256) + 1))[: GEO_2K.raw_page_size]
        transport = MockSpiNandTransport(
            GEO_2K, page_data={3: payload}, ecc_status=CLEAN
        )
        pr = read_raw_page(transport, GEO_2K, 3)
        self.assertEqual(pr.data, payload)


class TestEccClassification(unittest.TestCase):
    def test_clean(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CLEAN)
        pr = read_raw_page(transport, GEO_2K, 0)
        self.assertEqual(pr.ecc_class, "clean")
        self.assertEqual(pr.ecc_status, CLEAN)

    def test_corrected(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CORRECTED)
        pr = read_raw_page(transport, GEO_2K, 0)
        self.assertEqual(pr.ecc_class, "corrected")

    def test_uncorrectable_raises(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=UNCORR)
        with self.assertRaises(EccUncorrectableError):
            read_raw_page(transport, GEO_2K, 0)

    def test_unknown_raises(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=UNKNOWN)
        with self.assertRaises(EccUncorrectableError):
            read_raw_page(transport, GEO_2K, 0)

    def test_per_page_ecc_dict(self):
        status_map = {0: CLEAN, 1: CORRECTED, 2: UNCORR}
        transport = MockSpiNandTransport(GEO_2K, ecc_status=status_map)
        self.assertEqual(read_raw_page(transport, GEO_2K, 0).ecc_class, "clean")
        self.assertEqual(read_raw_page(transport, GEO_2K, 1).ecc_class, "corrected")
        with self.assertRaises(EccUncorrectableError):
            read_raw_page(transport, GEO_2K, 2)

    def test_classify_page_ecc_helper(self):
        self.assertEqual(classify_page_ecc(CLEAN), "clean")
        self.assertEqual(classify_page_ecc(CORRECTED), "corrected")
        self.assertEqual(classify_page_ecc(UNCORR), "uncorrectable")


class TestBadBlockMarkers(unittest.TestCase):
    def test_factory_bad_block_detected(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CLEAN, bad_blocks={5})
        pr = read_raw_page(transport, GEO_2K, 5)
        self.assertTrue(pr.bad_block)
        self.assertIn(0x00, pr.bad_block_markers)

    def test_good_block_not_bad(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CLEAN, bad_blocks=set())
        pr = read_raw_page(transport, GEO_2K, 0)
        self.assertFalse(pr.bad_block)
        self.assertTrue(all(m == 0xFF for m in pr.bad_block_markers))

    def test_inspect_bad_block_markers_direct(self):
        oob = bytes([0xFF] * 64)
        bad, markers = inspect_bad_block_markers(oob, GEO_2K)
        self.assertFalse(bad)
        oob2 = bytearray(oob)
        oob2[0] = 0x00
        bad2, markers2 = inspect_bad_block_markers(bytes(oob2), GEO_2K)
        self.assertTrue(bad2)

    def test_bad_block_does_not_fail_read(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CLEAN, bad_blocks={0})
        pr = read_raw_page(transport, GEO_2K, 0)
        self.assertTrue(pr.bad_block)


class TestTransferErrors(unittest.TestCase):
    def test_transport_error_raises(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CLEAN, transfer_errors={7})
        with self.assertRaises(TransferError):
            read_raw_page(transport, GEO_2K, 7)

    def test_short_read_raises(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CLEAN, short_reads={3})
        with self.assertRaises(TransferError):
            read_raw_page(transport, GEO_2K, 3)

    def test_out_of_range_page(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CLEAN)
        with self.assertRaises(ValueError):
            read_raw_page(transport, GEO_2K, GEO_2K.total_pages)

    def test_timeout_raises(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CLEAN, oip_polls=10)
        profile = EccProfile(poll_timeout=2)
        with self.assertRaises(TimeoutError):
            read_raw_page(transport, GEO_2K, 0, profile=profile)


class TestDualPassVerification(unittest.TestCase):
    def test_successful_dump(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CLEAN)
        with tempfile.TemporaryDirectory() as td:
            res = dump_chip_verified(transport, GEO_2K, td)
            self.assertEqual(res.page_count, GEO_2K.total_pages)
            self.assertEqual(res.byte_count, GEO_2K.total_bytes)
            self.assertTrue(Path(res.dump_path).exists())
            self.assertTrue(Path(res.manifest_path).exists())
            # Manifest line count.
            lines = Path(res.manifest_path).read_text().strip().splitlines()
            self.assertEqual(len(lines), GEO_2K.total_pages)
            # SHA matches file.
            self.assertEqual(
                res.sha256, hashlib.sha256(Path(res.dump_path).read_bytes()).hexdigest()
            )
            # Two passes recorded.
            self.assertEqual(len(res.pass_hashes), 2)
            self.assertEqual(res.pass_hashes[0], res.pass_hashes[1])

    def test_dump_4k(self):
        transport = MockSpiNandTransport(GEO_4K, ecc_status=CLEAN)
        with tempfile.TemporaryDirectory() as td:
            res = dump_chip_verified(transport, GEO_4K, td)
            self.assertEqual(res.page_count, GEO_4K.total_pages)
            self.assertEqual(res.byte_count, GEO_4K.total_bytes)

    def test_mismatch_rejected(self):
        class MutatingTransport(MockSpiNandTransport):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)

            def _do_xfer(self, tx, rx_len):
                rx = super()._do_xfer(tx, rx_len)
                if tx[0] == 0x03 and self._page_read_count[self._last_page] > 1:
                    rx = bytes([rx[0] ^ 1]) + rx[1:]
                return rx

        transport = MutatingTransport(GEO_2K, ecc_status=CLEAN)
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(VerificationError):
                dump_chip_verified(transport, GEO_2K, td)

    def test_uncorrectable_aborts_dump(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=UNCORR)
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(EccUncorrectableError):
                dump_chip_verified(transport, GEO_2K, td)

    def test_transfer_error_aborts_dump(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CLEAN, transfer_errors={10})
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(TransferError):
                dump_chip_verified(transport, GEO_2K, td)

    def test_manifest_contains_ecc_and_bb(self):
        transport = MockSpiNandTransport(GEO_2K, ecc_status=CORRECTED, bad_blocks={2})
        with tempfile.TemporaryDirectory() as td:
            res = dump_chip_verified(transport, GEO_2K, td)
            lines = Path(res.manifest_path).read_text().strip().splitlines()
            recs = [json.loads(x) for x in lines]
            self.assertTrue(all(r["ecc_class"] == "corrected" for r in recs))
            self.assertTrue(recs[2]["bad_block"])


class TestBadBlockMarkerConfig(unittest.TestCase):
    def test_custom_offsets(self):
        geom = SpiNandGeometry(
            page_size=2048, spare_size=64, pages_per_block=64, blocks_per_die=1,
            bad_block_marker_offsets=(1, 2),
        )
        oob = bytes([0xFF] * 64)
        ba = bytearray(oob)
        ba[1] = 0x00
        bad, markers = inspect_bad_block_markers(bytes(ba), geom)
        self.assertTrue(bad)
        self.assertEqual(markers, [0x00, 0xFF])


class TestPlaneSelect(unittest.TestCase):
    def test_odd_block_uses_bit_12_for_every_chunk(self):
        geometry = SpiNandGeometry(2048, 128, 64, 2, planes_per_die=2)
        transport = MockSpiNandTransport(geometry)
        self.assertEqual(geometry.total_pages, 128)
        for page in (0, 64, 127):
            result = read_raw_page(transport, geometry, page)
            self.assertEqual(result.data, transport._page_bytes(page))

    def test_plane_bit_cannot_overlap_data_column(self):
        with self.assertRaisesRegex(ValueError, "plane-select"):
            SpiNandGeometry(4096, 128, 64, 2, planes_per_die=2)

    def test_policy_cannot_expand_allowlist(self):
        policy = ReadOnlyPolicy(allowed=(0x9F, 0x0B, 0xFF), forbidden=())
        with self.assertRaises(ReadOnlyViolation):
            policy.check(0x0B)
        with self.assertRaises(ReadOnlyViolation):
            MockSpiNandTransport(GEO_2K, policy=policy).spi_xfer(b"\xff", 0)

    def test_cache_transfer_cannot_exceed_fifo(self):
        with self.assertRaisesRegex(TransferError, "64-byte FIFO"):
            MockSpiNandTransport(GEO_2K).spi_xfer(b"\x03\0\0\0", 61)


class TestVerifyDumperCaptures(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.files = [root / name for name in ("a.raw", "b.raw", "a.c0", "b.c0", "manifest.jsonl")]
        self.raw = b"a" * 2048 + b"\xff" * 64 + b"b" * 2048 + b"\x7f" + b"\xff" * 63
        for path in self.files[:2]:
            path.write_bytes(self.raw)
        for path in self.files[2:4]:
            path.write_bytes(bytes([CLEAN, CORRECTED]))

    def verify(self, **kwargs):
        return verify_dump_passes(*self.files, page_size=2048, spare_size=64, page_count=2, **kwargs)

    def test_success_hashes_markers_and_ecc(self):
        digest = hashlib.sha256(self.raw).hexdigest()
        result = self.verify(expected_sha256=digest, profile=EccProfile())
        self.assertEqual(result["pass_hashes"], [digest, digest])
        meta_hash = hashlib.sha256(bytes([CLEAN, CORRECTED])).hexdigest()
        self.assertEqual(result["status_pass_hashes"], [meta_hash, meta_hash])
        first, second = map(json.loads, self.files[-1].read_text().splitlines())
        self.assertEqual(first["factory_bb_marker_page0"], 0xFF)
        self.assertEqual(second["factory_bb_marker_page1"], 0x7F)
        self.assertTrue(second["factory_bb_bad_page1"])
        self.assertEqual(second["ecc_class"], "corrected")

    def test_failures_leave_existing_manifest_unchanged(self):
        self.files[-1].write_text("previous manifest")
        for index, value, reason in (
            (1, b"z" + self.raw[1:], "raw bytes differ"),
            (1, self.raw[:-1], "truncated"),
            (1, self.raw + b"z", "trailing"),
            (3, b"\x00\x20", "status bytes differ"),
            (3, b"\x00", "truncated"),
            (3, b"\x00\x10\x00", "trailing"),
        ):
            with self.subTest(reason=reason):
                original = self.files[index].read_bytes()
                self.files[index].write_bytes(value)
                with self.assertRaisesRegex(VerificationError, reason):
                    self.verify()
                self.assertEqual(self.files[-1].read_text(), "previous manifest")
                self.files[index].write_bytes(original)
        with self.assertRaisesRegex(VerificationError, "expected digest"):
            self.verify(expected_sha256="0" * 64)
        self.assertEqual(self.files[-1].read_text(), "previous manifest")

    def test_busy_status_rejected(self):
        for path in self.files[2:4]:
            path.write_bytes(b"\0\x11")
        with self.assertRaisesRegex(VerificationError, "OIP"):
            self.verify()
        self.assertFalse(self.files[-1].exists())

    def test_cli_verifies_capture(self):
        command = [sys.executable, mod.__file__, "verify-dump-passes"]
        for name, path in zip(("dump-a", "dump-b", "status-a", "status-b", "manifest"), self.files):
            command.extend((f"--{name}", str(path)))
        command.extend(("--page-size", "2048", "--spare-size", "64", "--page-count", "2", "--jedec-id", "efaa21"))
        result = subprocess.run(command, check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(result.stdout)["sha256"], hashlib.sha256(self.raw).hexdigest())
        self.assertTrue(self.files[-1].exists())


if __name__ == "__main__":
    unittest.main()
