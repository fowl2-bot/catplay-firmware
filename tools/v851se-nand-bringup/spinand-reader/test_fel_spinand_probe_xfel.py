import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import fel_spinand_probe_xfel as probe


RESULT = probe.RESULT.pack(
    b"SNP1", 0x12, 0x3456, 0x789a, b"\x00\xef\xaa\x21", b"\xef\xaa\x21\x00",
    0x18, 0x10, 0, 0x40, 0,
)


class MockXfel:
    def __init__(self, result=RESULT, corrupt_upload=False):
        self.calls = []
        self.result = result
        self.corrupt_upload = corrupt_upload
        self.image = None

    def __call__(self, argv, *, check, capture_output, timeout):
        assert check and capture_output and timeout > 0
        self.calls.append(tuple(argv[:3]))
        _, verb, addr, *args = argv
        if verb == "write":
            assert int(addr, 16) == probe.LOAD_ADDRESS
            self.image = Path(args[0]).read_bytes()
        elif verb == "exec":
            assert int(addr, 16) == probe.LOAD_ADDRESS and not args
        elif verb == "read":
            data = self.image if int(addr, 16) == probe.LOAD_ADDRESS else self.result
            if data is self.image and self.corrupt_upload:
                data = b"x" + data[1:]
            assert len(data) == int(args[0])
            Path(args[1]).write_bytes(data)
        else:
            raise AssertionError(f"unexpected xfel verb {verb}")
        return subprocess.CompletedProcess(argv, 0, b"", b"")


class TestFelProbe(unittest.TestCase):
    def test_mock_upload_verify_exec_read(self):
        runner = MockXfel()
        report = probe.probe("mock-xfel", runner)
        self.assertEqual(runner.calls, [
            ("mock-xfel", "write", "0x28000"), ("mock-xfel", "read", "0x28000"),
            ("mock-xfel", "exec", "0x28000"), ("mock-xfel", "read", "0x28800"),
        ])
        self.assertEqual(runner.image[:len(probe.PAYLOAD.read_bytes())], probe.PAYLOAD.read_bytes())
        self.assertEqual(runner.image[probe.MAX_PAYLOAD:], bytes(probe.RESULT.size))
        self.assertEqual(report, {
            "pc_cfg0_init": 0x12, "spi0_clk_init": 0x3456, "spi_bgr_init": 0x789a, "status": 0,
            "rdid_no_dummy": "00efaa21", "rdid_dummy0": "efaa2100",
            "feat_a0": 0x18, "feat_b0": 0x10, "feat_c0": 0, "feat_d0": 0x40,
            "opcodes_used": ["0x9f", "0x0f"],
        })

    def test_corrupt_upload_prevents_exec(self):
        runner = MockXfel(corrupt_upload=True)
        with self.assertRaisesRegex(ValueError, "readback"):
            probe.probe(runner=runner)
        self.assertEqual([call[1] for call in runner.calls], ["write", "read"])

    def test_stale_or_truncated_result_rejected(self):
        with self.assertRaisesRegex(ValueError, "magic"):
            probe.probe(runner=MockXfel(result=bytes(probe.RESULT.size)))
        with self.assertRaisesRegex(ValueError, "length"):
            probe.parse_result(RESULT[:-1])

    def test_probe_status_error_reported(self):
        report = probe.parse_result(RESULT[:-4] + b"\x02\0\0\0")
        self.assertEqual(report["status"], 2)
        self.assertNotIn("rdid_no_dummy", report)

    def test_runner_failure_prevents_subsequent_commands(self):
        calls = []

        def fail(argv, **kwargs):
            calls.append(argv[1])
            raise subprocess.CalledProcessError(1, argv)

        with self.assertRaises(subprocess.CalledProcessError):
            probe.probe(runner=fail)
        self.assertEqual(calls, ["write"])

    def test_invalid_payload_prevents_upload(self):
        runner = MockXfel()
        with patch.object(probe, "PAYLOAD") as payload:
            payload.read_bytes.return_value = bytes(probe.MAX_PAYLOAD + 4)
            with self.assertRaisesRegex(ValueError, "size"):
                probe.probe(runner=runner)
        self.assertEqual(runner.calls, [])
