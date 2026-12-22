"""Offline tests for packaged BT UART/console vs successful NAND evidence parity.

No hardware, build, network, NAND access, or repository writes are performed.
"""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
PARITY_PATH = ROOT / ".ci/check-v851se-bt-nand-parity.py"
CHECKER_PATH = ROOT / ".ci/check-v851se-bt-uart.py"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


PARITY = _load_module("check_v851se_bt_nand_parity_test", PARITY_PATH)
CHECKER = PARITY._load_checker()

NAND_DTS_FIXTURE = """\
/dts-v1/;

/ {
    soc {
        serial@2500800 {
            compatible = "snps,dw-apb-uart";
            status = "okay";
            uart-has-rtscts;

            bluetooth {
                compatible = "aic,aic-bt";
                max-speed = <0x1c200>;
                uart-has-rtscts;
            };
        };

        mmc@4021000 {
            compatible = "allwinner,sun20i-d1-mmc";
            status = "okay";
            no-mmc;
            no-sd;
            c2a,uart_baud = <0x1c200>;
        };
    };
};
"""

NAND_BOOT_EVIDENCE_FIXTURE = """\
## First boot of the fixed NAND image

    /proc/cmdline  = rdinit=/init console=ttyGS0,115200
    /proc/consoles = ttyGS0 -W- (EC p ) 251:0        <- ttyS0 GONE (was the BT UART)
    aicbt_patch_table_load bt uart_baud[3]:115200
    hci_uart_aic serial0-0: AIC UART speed: 115200
    (NO "Frame reassembly failed", NO "Opcode 0x0c03 failed", NO "hardware error")
    /sys/class/bluetooth/hci0 present
"""

NAND_INIT_FIXTURE = """\
mkdir_required("/sys/kernel/config/usb_gadget/catplay_diag/functions/acm.usb0");
build_path(acm_link, sizeof(acm_link), "/sys/kernel/config/usb_gadget/catplay_diag/configs/c.1/acm.usb0");
sys_symlink(acm_func, acm_link);
"""


def _write_nand_fixture(
    directory: Path,
    *,
    dts: str = NAND_DTS_FIXTURE,
    boot: str = NAND_BOOT_EVIDENCE_FIXTURE,
    init: str | None = NAND_INIT_FIXTURE,
):
    dts_path = directory / "board-nand-mtd.dts"
    boot_path = directory / "btfix-nand-flash-and-boot.txt"
    dts_path.write_text(dts, encoding="utf-8")
    boot_path.write_text(boot, encoding="utf-8")
    init_path = directory / "nand_init.c"
    if init is not None:
        init_path.write_text(init, encoding="utf-8")
    return dts_path, boot_path, (init_path if init is not None else None)


def _finding_codes(result: dict) -> set[str]:
    return {f["code"] for f in result["findings"]}


def _error_codes(result: dict) -> set[str]:
    return {f["code"] for f in result["findings"] if f["severity"] == "error"}


class NandParityFixtureTests(unittest.TestCase):
    """Exercise the parity checker with explicit NAND evidence fixtures."""

    def test_real_packaged_sources_report_baud_and_console_mismatches(self):
        with tempfile.TemporaryDirectory() as tmp:
            dts_path, boot_path, init_path = _write_nand_fixture(Path(tmp))
            nand = PARITY.load_nand_sources(
                nand_dts=dts_path,
                nand_boot_evidence=boot_path,
                nand_init=init_path,
            )
            result = PARITY.evaluate(nand, checker_module=CHECKER)

        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], PARITY.STATUS_MISMATCH)
        self.assertFalse(result["runtime_proved"])
        self.assertIn("does not prove", result["runtime_non_claim"].lower())

        parity = result["parity"]
        self.assertTrue(parity["host_baud"]["match"])
        self.assertEqual(parity["host_baud"]["packaged"], 115200)
        self.assertEqual(parity["host_baud"]["nand"], 115200)
        self.assertTrue(parity["host_dt_max_speed"]["match"])
        self.assertTrue(parity["host_flow_control"]["match"])
        self.assertFalse(parity["controller_explicit_baud"]["match"])
        self.assertIsNone(parity["controller_explicit_baud"]["packaged"])
        self.assertEqual(parity["controller_explicit_baud"]["nand"], 115200)
        self.assertFalse(parity["console_args"]["match"])
        self.assertEqual(parity["console_args"]["packaged"], ["ttyS0,115200"])
        self.assertEqual(parity["console_args"]["nand"], ["ttyGS0,115200"])

        codes = _finding_codes(result)
        self.assertNotIn("HOST_BAUD_NAND_PARITY_MISMATCH", codes)
        self.assertIn("CONTROLLER_BAUD_NAND_PARITY_MISMATCH", codes)
        self.assertIn("CONSOLE_NAND_PARITY_MISMATCH", codes)
        self.assertIn("CONTROLLER_FLOWCTRL_UNPROVED_BY_NAND_EVIDENCE", codes)
        self.assertIn("CONSOLE_USB_GADGET_TARGET_RUNTIME_UNPROVED", codes)
        self.assertIn("ON_TARGET_PACKAGED_BOOT_PROOF_REQUIRED", codes)
        self.assertEqual(
            _error_codes(result),
            {
                "CONTROLLER_BAUD_NAND_PARITY_MISMATCH",
                "CONSOLE_NAND_PARITY_MISMATCH",
            },
        )

        # The clean-evidence "(NO ...)" line must not be mistaken for a failure.
        self.assertTrue(result["nand_reference"]["boot_evidence"]["clean_hci_no_failure_lines"])

    def test_matched_source_parity_has_no_errors_but_keeps_nonclaims(self):
        with tempfile.TemporaryDirectory() as tmp:
            dts_path, boot_path, init_path = _write_nand_fixture(Path(tmp))
            nand = PARITY.load_nand_sources(
                nand_dts=dts_path,
                nand_boot_evidence=boot_path,
                nand_init=init_path,
            )
        packaged = copy.deepcopy(CHECKER.evaluate(CHECKER.load_repo_inputs()))
        packaged["host"]["dt_max_speed"] = 115200
        packaged["host"]["effective_baud"] = 115200
        packaged["host"]["flow_control"] = True
        packaged["controller"]["dt_c2a_uart_baud"] = 115200
        packaged["controller"]["dt_c2a_uart_flowctrl"] = None
        packaged["console"]["explicit_console_args"] = ["ttyGS0,115200"]

        result = PARITY.compare_packaged_to_nand(packaged, nand)

        self.assertTrue(result["ok"], result["findings"])
        self.assertEqual(result["status"], PARITY.STATUS_MATCH)
        self.assertFalse(result["runtime_proved"])
        self.assertEqual(_error_codes(result), set())
        codes = _finding_codes(result)
        self.assertIn("CONSOLE_USB_GADGET_TARGET_RUNTIME_UNPROVED", codes)
        self.assertIn("CONTROLLER_FLOWCTRL_UNPROVED_BY_NAND_EVIDENCE", codes)
        self.assertIn("ON_TARGET_PACKAGED_BOOT_PROOF_REQUIRED", codes)
        self.assertTrue(all(f["severity"] == "note" for f in result["findings"]))

    def test_missing_nand_controller_baud_fails_closed(self):
        dts = NAND_DTS_FIXTURE.replace("            c2a,uart_baud = <0x1c200>;\n", "")
        with tempfile.TemporaryDirectory() as tmp:
            dts_path, boot_path, init_path = _write_nand_fixture(Path(tmp), dts=dts)
            nand = PARITY.load_nand_sources(
                nand_dts=dts_path,
                nand_boot_evidence=boot_path,
                nand_init=init_path,
            )
            result = PARITY.evaluate(nand, checker_module=CHECKER)

        self.assertFalse(result["ok"])
        self.assertIn("NAND_EVIDENCE_INCOMPLETE", _error_codes(result))
        self.assertIsNone(result["nand_reference"]["dts"]["controller_c2a_uart_baud"])

    def test_recorded_hci_failure_line_fails_nand_evidence(self):
        boot = NAND_BOOT_EVIDENCE_FIXTURE + (
            "    Bluetooth: hci0: Opcode 0x0c03 failed: -110\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            dts_path, boot_path, init_path = _write_nand_fixture(Path(tmp), boot=boot)
            nand = PARITY.load_nand_sources(
                nand_dts=dts_path,
                nand_boot_evidence=boot_path,
                nand_init=init_path,
            )
            result = PARITY.evaluate(nand, checker_module=CHECKER)

        self.assertFalse(result["ok"])
        self.assertFalse(
            result["nand_reference"]["boot_evidence"]["clean_hci_no_failure_lines"]
        )
        self.assertIn("NAND_EVIDENCE_REPORTS_HCI_FAILURE", _error_codes(result))

    def test_missing_evidence_file_cli_fails_closed_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does-not-exist"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(PARITY_PATH),
                    "--json",
                    "--nand-dts",
                    str(missing),
                    "--nand-boot-evidence",
                    str(missing),
                    "--nand-init",
                    str(missing),
                ],
                check=False,
                capture_output=True,
                text=True,
                env={"PYTHONDONTWRITEBYTECODE": "1"},
            )
            self.assertEqual(proc.returncode, 2, proc.stderr)
            result = json.loads(proc.stdout)
            self.assertEqual(result["status"], PARITY.STATUS_UNAVAILABLE)
            self.assertFalse(result["ok"])
            self.assertFalse(result["runtime_proved"])
            self.assertIn("NAND_EVIDENCE_UNAVAILABLE", _finding_codes(result))

            text_proc = subprocess.run(
                [
                    sys.executable,
                    str(PARITY_PATH),
                    "--nand-dts",
                    str(missing),
                    "--nand-boot-evidence",
                    str(missing),
                    "--nand-init",
                    str(missing),
                ],
                check=False,
                capture_output=True,
                text=True,
                env={"PYTHONDONTWRITEBYTECODE": "1"},
            )
            self.assertEqual(text_proc.returncode, 2, text_proc.stderr)
            self.assertIn(PARITY.STATUS_UNAVAILABLE, text_proc.stdout)


class CommittedNandReferenceTests(unittest.TestCase):
    """Optional integration check when commit 88ef195b is present in Git."""

    def test_committed_reference_extracts_expected_values_and_mismatches(self):
        probe = subprocess.run(
            ["git", "-C", str(ROOT), "cat-file", "-e", f"{PARITY.NAND_REF}^{{commit}}"],
            check=False,
            capture_output=True,
            text=True,
        )
        if probe.returncode != 0:
            self.skipTest(
                f"NAND reference commit {PARITY.NAND_REF} is not present in this clone"
            )

        nand = PARITY.load_nand_sources()
        result = PARITY.evaluate(nand, checker_module=CHECKER)

        self.assertEqual(nand.dts["host_max_speed"], 115200)
        self.assertEqual(nand.dts["controller_c2a_uart_baud"], 115200)
        self.assertTrue(nand.dts["host_flow_control"])
        self.assertEqual(nand.boot["console_args"], ["ttyGS0,115200"])
        self.assertEqual(nand.boot["controller_live_bt_uart_baud"], 115200)
        self.assertEqual(nand.boot["host_live_aic_uart_speed"], 115200)
        self.assertTrue(nand.boot["hci0_present"])
        self.assertTrue(nand.boot["clean_hci_no_failure_lines"])
        self.assertTrue(nand.init and nand.init["mentions_acm_usb0_function"])
        self.assertIn("git:", nand.inputs["nand_dts"])

        self.assertFalse(result["ok"])
        self.assertTrue(result["parity"]["host_baud"]["match"])
        self.assertFalse(result["parity"]["controller_explicit_baud"]["match"])
        self.assertFalse(result["parity"]["console_args"]["match"])
        self.assertIn("CONTROLLER_BAUD_NAND_PARITY_MISMATCH", _error_codes(result))
        self.assertIn("CONSOLE_NAND_PARITY_MISMATCH", _error_codes(result))


if __name__ == "__main__":
    unittest.main()
