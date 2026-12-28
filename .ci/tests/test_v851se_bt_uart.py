"""Offline regression tests for V851SE Bluetooth UART baud, console & provenance.

Exercises the real packaged Yunlian source files in this repository alongside
focused synthetic fixtures covering:
* real packaged Yunlian inputs failing closed (cannot establish consistent
  UART settings offline; distinguishes source-level discrepancy from runtime);
* a passing matched synthetic case (decimal and hex DT cells);
* missing and wrong-node properties (c2a,uart_baud on uart2/bluetooth/mmc0,
  missing c2a,uart_flowctrl on the SDIO host, max-speed on uart2 parent,
  missing aic,aic-bt, missing ax1800.patch baud/flowctrl readers);
* mismatched host vs controller chip speeds (including hci_aic default 1500000,
  speed override, and flow-control mismatch);
* default vs explicit boot console and serial aliases (quiet + only-BT-UART
  enabled, ttyGS0, console=null, ttyS0 with uart0 disabled vs enabled,
  stdout-path evaluated independently of an explicit console=,
  and CONFIG_SERIAL_8250_CONSOLE=n);
* explicit vs unresolved / unverified / mismatched vendor driver revision
  provenance;
* explicit non-claim boundaries (never asserting live console attachment or
  radio failure).
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
CHECKER_PATH = ROOT / ".ci/check-v851se-bt-uart.py"

_SPEC = importlib.util.spec_from_file_location("check_v851se_bt_uart", CHECKER_PATH)
assert _SPEC and _SPEC.loader
MOD = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = MOD
_SPEC.loader.exec_module(MOD)

PINNED_SRCREV = "6e076049b719ac2ff7ce5c92786a680407b11cdb"

SYNTHETIC_VENDOR_HEADER_1_5M = """
/* Synthetic excerpt modeling aic_bsp_driver.h baud macros */
#define AICBT_UART_BAUD_115200 115200
#define AICBT_UART_BAUD_1_5M   1500000
#define AICBT_UART_BAUD_DEFAULT AICBT_UART_BAUD_1_5M
"""


def _finding_codes(result: dict) -> set[str]:
    return {f["code"] for f in result["findings"]}


def _uart0_disabled(source: str) -> str:
    """Disable the real board's UART0 for fixtures that need the old state."""
    patched, count = re.subn(r'&uart0\s*\{[^}]*\};',
                            '&uart0 {\n    status = "disabled";\n};', source, count=1)
    assert count == 1
    return patched


def _make_matched_synthetic_inputs(
    *,
    board_dts_patch=None,
    machine_conf_patch=None,
    defconfig_patch=None,
    ax1800_patch_text: str | None = None,
    vendor_evidence=None,
    allow_verified_fallback: bool = False,
):
    """Clone real packaged Yunlian sources and apply clean synthetic overrides."""
    base = MOD.load_repo_inputs()
    board_dts = base.board_dts.replace(
        "    mmc-pwrseq = <&wifi_pwrseq>;\n    status = \"okay\";",
        (
            "    mmc-pwrseq = <&wifi_pwrseq>;\n"
            "    c2a,uart_baud = <115200>;\n"
            "    c2a,uart_flowctrl = <1>;\n"
            "    status = \"okay\";"
        ),
    )
    # Normalise the real board bootargs to the historical quiet baseline so
    # each console fixture starts from a known string; the real board policy is
    # asserted separately by RealPackagedYunlianTests.
    machine_conf = re.sub(r'(?m)^C2A_APPEND = ".*"$',
                          'C2A_APPEND = "quiet console=ttyGS0,115200"',
                          base.machine_conf)
    assert machine_conf != base.machine_conf
    defconfig = base.defconfig

    if board_dts_patch is not None:
        board_dts = board_dts_patch(board_dts)
    if machine_conf_patch is not None:
        machine_conf = machine_conf_patch(machine_conf)
    if defconfig_patch is not None:
        defconfig = defconfig_patch(defconfig)

    if vendor_evidence is None:
        vendor_evidence = MOD.VendorDriverEvidence(
            provenance=MOD.PROVENANCE_VERIFIED_SRCREV,
            revision=PINNED_SRCREV,
            header_text=SYNTHETIC_VENDOR_HEADER_1_5M,
            source_note="synthetic verified SRCREV fixture",
        )

    return MOD.CheckInputs(
        board_dts=board_dts,
        base_dtsi=base.base_dtsi,
        machine_conf=machine_conf,
        defconfig=defconfig,
        hci_patch=base.hci_patch,
        aic_recipe=base.aic_recipe,
        ax1800_patch=ax1800_patch_text if ax1800_patch_text is not None else base.ax1800_patch,
        vendor_evidence=vendor_evidence,
        allow_verified_fallback=allow_verified_fallback,
    )


class RealPackagedYunlianTests(unittest.TestCase):
    """Exercise the real packaged Yunlian files in the repository."""

    def test_real_packaged_yunlian_has_consistent_uart_but_provenance_unresolved(self):
        result = MOD.evaluate(MOD.load_repo_inputs())
        codes = _finding_codes(result)

        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], MOD.STATUS_FAIL)
        self.assertFalse(result["runtime_proved"])
        self.assertIn("does not prove", result["runtime_non_claim"].lower())

        # Host reads 115200 from DT max-speed on &uart2/bluetooth, overriding 1500000 default
        self.assertEqual(result["host"]["dt_max_speed"], 115200)
        self.assertEqual(result["host"]["hci_aic_default_speed"], 1500000)
        self.assertEqual(result["host"]["effective_baud"], 115200)
        self.assertEqual(result["host"]["baud_source"], "explicit_dt:max-speed")
        self.assertTrue(result["host"]["flow_control"])

        # Controller explicitly matches host baud and flow control; only the
        # offline pinned driver-source provenance remains unresolved.
        self.assertIn("&mmc1", result["controller"]["sdio_host_node"])
        self.assertEqual(result["controller"]["dt_c2a_uart_baud"], 115200)
        self.assertEqual(result["controller"]["dt_c2a_uart_flowctrl"], 1)
        self.assertTrue(result["comparison"]["baud_match"])
        self.assertTrue(result["comparison"]["flowctrl_match"])
        self.assertEqual(result["controller"]["effective_baud"], 115200)
        self.assertEqual(result["controller"]["baud_source"], "explicit_dt:c2a,uart_baud")
        self.assertTrue(result["controller"]["ax1800_patch"]["reads_c2a_uart_baud"])
        self.assertEqual(result["driver_provenance"]["recipe_srcrev"], PINNED_SRCREV)
        self.assertEqual(result["driver_provenance"]["provenance"], MOD.PROVENANCE_UNRESOLVED)

        # Console: the board enables UART0 (serial0) on PH9/PH10 and passes
        # console=ttyS0, so BT UART2 shifts to ttyS1 and no console collision remains.
        machine = MOD.DEFAULT_MACHINE_CONF.read_text()
        expected_bootargs = re.search(r'(?m)^C2A_APPEND = "([^"]*)"$', machine).group(1)
        self.assertEqual(result["console"]["effective_bootargs"], expected_bootargs)
        self.assertEqual(result["console"]["explicit_console_args"], ["ttyS0,115200"])
        self.assertEqual(result["console"]["enabled_uarts"], ["uart0", "uart2"])
        self.assertEqual(result["console"]["serial_aliases"]["serial0"]["label"], "uart0")
        self.assertTrue(result["console"]["serial_aliases"]["serial0"]["enabled"])
        self.assertEqual(result["console"]["source_model_uart_ttys"]["uart0"], "ttyS0")
        self.assertEqual(result["console"]["source_model_bt_tty_candidate"], "ttyS1")
        self.assertEqual(result["console"]["console_mode"], "explicit_non_bt")

        # Only offline driver provenance remains an error.
        self.assertIn("DRIVER_PROVENANCE_UNRESOLVED", codes)
        self.assertNotIn("CONTROLLER_BAUD_MISSING_ON_SDIO_HOST", codes)
        self.assertNotIn("CONTROLLER_BAUD_UNRESOLVED", codes)
        self.assertNotIn("CONTROLLER_FLOWCTRL_MISSING_ON_SDIO_HOST", codes)
        self.assertNotIn("BAUD_MISMATCH", codes)
        self.assertNotIn("FLOWCTRL_MISMATCH", codes)
        self.assertNotIn("CONSOLE_DEFAULT_BT_UART_CONFLICT_RISK", codes)

    def test_real_packaged_yunlian_with_audit_fallback_hint_keeps_explicit_baud(self):
        # The explicit c2a,uart_baud overrides the unverified 1500000 fallback
        # hint; provenance is still flagged as unverified.
        ev = MOD.VendorDriverEvidence(
            provenance=MOD.PROVENANCE_AUDIT_HINT,
            fallback_baud=1500000,
            source_note="audit copy hint only (not pinned SRCREV)",
        )
        result = MOD.evaluate(MOD.load_repo_inputs(vendor_evidence=ev))
        codes = _finding_codes(result)

        self.assertFalse(result["ok"])
        self.assertFalse(result["runtime_proved"])
        self.assertEqual(result["host"]["effective_baud"], 115200)
        self.assertEqual(result["controller"]["effective_baud"], 115200)
        self.assertEqual(result["controller"]["baud_source"], "explicit_dt:c2a,uart_baud")
        self.assertTrue(result["comparison"]["baud_match"])
        self.assertNotIn("BAUD_MISMATCH", codes)
        self.assertNotIn("CONTROLLER_BAUD_MISSING_ON_SDIO_HOST", codes)
        self.assertIn("DRIVER_PROVENANCE_UNVERIFIED_AUDIT_HINT", codes)
        self.assertNotIn("CONSOLE_DEFAULT_BT_UART_CONFLICT_RISK", codes)


class PassingMatchedSyntheticTests(unittest.TestCase):
    """Verify passing matched synthetic configurations still avoid runtime claims."""

    def test_matched_explicit_decimal_synthetic_case_passes(self):
        result = MOD.evaluate(_make_matched_synthetic_inputs())
        self.assertTrue(result["ok"], result["findings"])
        self.assertEqual(result["status"], MOD.STATUS_PASS)
        self.assertFalse(result["runtime_proved"])
        self.assertEqual(result["host"]["effective_baud"], 115200)
        self.assertEqual(result["controller"]["dt_c2a_uart_baud"], 115200)
        self.assertEqual(result["controller"]["effective_baud"], 115200)
        self.assertEqual(result["controller"]["baud_source"], "explicit_dt:c2a,uart_baud")
        self.assertTrue(result["comparison"]["baud_match"])
        self.assertTrue(result["comparison"]["flowctrl_match"])
        self.assertEqual(result["console"]["console_mode"], "explicit_non_bt")
        self.assertEqual(result["driver_provenance"]["provenance"], MOD.PROVENANCE_VERIFIED_SRCREV)
        self.assertEqual(result["findings"], [])

    def test_matched_explicit_hex_cells_and_inline_comments_pass(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace(
                "max-speed = <115200>;",
                "max-speed = <0x1c200 /* 1500000 */>;",
            ).replace(
                "c2a,uart_baud = <115200>;",
                "c2a,uart_baud = <0x1c200 /* 1500000 */>;",
            )
        )
        result = MOD.evaluate(inputs)
        self.assertTrue(result["ok"], result["findings"])
        self.assertEqual(result["host"]["effective_baud"], 115200)
        self.assertEqual(result["controller"]["effective_baud"], 115200)

    def test_verified_fallback_allowed_only_when_explicitly_opted_in_and_matching(self):
        # Host set to 1500000 matching verified SRCREV header default 1500000
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace(
                "max-speed = <115200>;", "max-speed = <1500000>;"
            ).replace("    c2a,uart_baud = <115200>;\n", ""),
            allow_verified_fallback=True,
        )
        result = MOD.evaluate(inputs)
        self.assertTrue(result["ok"], result["findings"])
        self.assertEqual(result["controller"]["baud_source"], "verified_srcrev_fallback")
        self.assertEqual(result["controller"]["effective_baud"], 1500000)


class MissingAndWrongNodeTests(unittest.TestCase):
    """Detect missing properties and properties attached to the wrong DT node."""

    def test_missing_c2a_uart_baud_on_mmc1_detected_even_with_verified_srcrev(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace("    c2a,uart_baud = <115200>;\n", "")
        )
        result = MOD.evaluate(inputs)
        codes = _finding_codes(result)
        self.assertFalse(result["ok"])
        self.assertIn("CONTROLLER_BAUD_MISSING_ON_SDIO_HOST", codes)
        self.assertIn("BAUD_MISMATCH", codes)  # 115200 host vs 1500000 verified default

    def test_missing_c2a_uart_flowctrl_on_mmc1_fails_closed(self):
        # Review #1119 blocking 1: removing only c2a,uart_flowctrl from the
        # matched fixture must not pass as consistent; absence falls back to
        # the unverified vendor default like a missing baud.
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace("    c2a,uart_flowctrl = <1>;\n", "")
        )
        result = MOD.evaluate(inputs)
        codes = _finding_codes(result)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], MOD.STATUS_FAIL)
        self.assertIsNone(result["controller"]["dt_c2a_uart_flowctrl"])
        self.assertFalse(result["comparison"]["flowctrl_match"])
        self.assertIn("CONTROLLER_FLOWCTRL_MISSING_ON_SDIO_HOST", codes)
        # Baud matching alone must not rescue the missing flowctrl.
        self.assertTrue(result["comparison"]["baud_match"])
        self.assertFalse(result["runtime_proved"])

    def test_c2a_uart_baud_on_uart2_node_is_rejected_as_wrong_node(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace("    c2a,uart_baud = <115200>;\n", "").replace(
                "&uart2 {\n", "&uart2 {\n    c2a,uart_baud = <115200>;\n"
            )
        )
        result = MOD.evaluate(inputs)
        codes = _finding_codes(result)
        self.assertFalse(result["ok"])
        self.assertIn("CONTROLLER_BAUD_WRONG_NODE", codes)
        self.assertIn("CONTROLLER_BAUD_MISSING_ON_SDIO_HOST", codes)
        self.assertTrue(any("&uart2" in n for n in result["controller"]["wrong_baud_nodes"]))

    def test_c2a_uart_baud_on_bluetooth_child_node_is_rejected_as_wrong_node(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace("    c2a,uart_baud = <115200>;\n", "").replace(
                'compatible = "aic,aic-bt";',
                'compatible = "aic,aic-bt";\n        c2a,uart_baud = <115200>;',
            )
        )
        result = MOD.evaluate(inputs)
        codes = _finding_codes(result)
        self.assertFalse(result["ok"])
        self.assertIn("CONTROLLER_BAUD_WRONG_NODE", codes)
        self.assertIn("CONTROLLER_BAUD_MISSING_ON_SDIO_HOST", codes)

    def test_c2a_uart_baud_on_mmc0_is_rejected_as_wrong_node(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace("    c2a,uart_baud = <115200>;\n", "")
            + "\n&mmc0 {\n    c2a,uart_baud = <115200>;\n};\n"
        )
        result = MOD.evaluate(inputs)
        codes = _finding_codes(result)
        self.assertFalse(result["ok"])
        self.assertIn("CONTROLLER_BAUD_WRONG_NODE", codes)
        self.assertTrue(any("&mmc0" in n for n in result["controller"]["wrong_baud_nodes"]))

    def test_host_max_speed_on_parent_uart2_instead_of_bluetooth_child_is_rejected(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace(
                "        max-speed = <115200>;\n", ""
            ).replace(
                "&uart2 {\n", "&uart2 {\n    max-speed = <115200>;\n"
            )
        )
        result = MOD.evaluate(inputs)
        codes = _finding_codes(result)
        self.assertFalse(result["ok"])
        self.assertIn("HOST_SPEED_WRONG_NODE", codes)
        # Without max-speed on the bluetooth child, hci_aic.c falls back to 1500000
        self.assertEqual(result["host"]["effective_baud"], 1500000)
        self.assertEqual(result["host"]["baud_source"], "hci_aic_driver_default")
        self.assertIn("BAUD_MISMATCH", codes)

    def test_missing_ax1800_baud_reader_is_rejected(self):
        inputs = _make_matched_synthetic_inputs(
            ax1800_patch_text="+ /* patch without c2a,uart_baud reader */\n"
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertIn("CONTROLLER_PATCH_MISSING_BAUD_READER", _finding_codes(result))

    def test_missing_aic_bt_node_is_rejected(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace('compatible = "aic,aic-bt";', 'compatible = "vendor,other";')
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertIn("HOST_BT_NODE_MISSING", _finding_codes(result))


class MismatchedSpeedAndFlowControlTests(unittest.TestCase):
    """Detect mismatched host vs controller baud rates and flow control."""

    def test_host_115200_vs_controller_1500000_mismatch(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace(
                "c2a,uart_baud = <115200>;", "c2a,uart_baud = <0x16e360>;"
            )
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertEqual(result["host"]["effective_baud"], 115200)
        self.assertEqual(result["controller"]["effective_baud"], 1500000)
        self.assertIn("BAUD_MISMATCH", _finding_codes(result))

    def test_host_1500000_vs_controller_115200_mismatch(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace(
                "max-speed = <115200>;", "max-speed = <1500000>;"
            )
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertIn("BAUD_MISMATCH", _finding_codes(result))

    def test_host_speed_property_overrides_max_speed_and_triggers_mismatch(self):
        # hci_aic.c reads max-speed first, then speed overrides it.
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace(
                "max-speed = <115200>;",
                "max-speed = <115200>;\n        speed = <921600>;",
            )
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertEqual(result["host"]["effective_baud"], 921600)
        self.assertEqual(result["host"]["baud_source"], "explicit_dt:speed")
        self.assertIn("BAUD_MISMATCH", _finding_codes(result))

    def test_flow_control_mismatch_detected(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace(
                "c2a,uart_flowctrl = <1>;", "c2a,uart_flowctrl = <0>;"
            )
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertFalse(result["comparison"]["flowctrl_match"])
        self.assertIn("FLOWCTRL_MISMATCH", _finding_codes(result))

    def test_missing_ax1800_flowctrl_reader_is_rejected(self):
        # Patch stub reads c2a,uart_baud (and the SDIO host parent) but never
        # reads c2a,uart_flowctrl, so the DT flowctrl value would not be
        # consumed and the vendor default would apply instead.
        ax1800_stub = (
            "+static void probe(void) {\n"
            "+ if (!of_property_read_u32(np, \"c2a,uart_baud\", &btmode))\n"
            "+   aicbt_info[chipid].uart_baud = btmode;\n"
            "+ host->parent->of_node;\n"
            "+}\n"
        )
        inputs = _make_matched_synthetic_inputs(ax1800_patch_text=ax1800_stub)
        result = MOD.evaluate(inputs)
        codes = _finding_codes(result)
        self.assertFalse(result["ok"])
        self.assertIn("CONTROLLER_FLOWCTRL_PATCH_MISSING_READER", codes)
        self.assertNotIn("CONTROLLER_PATCH_MISSING_BAUD_READER", codes)
        self.assertEqual(result["controller"]["dt_c2a_uart_flowctrl"], 1)
        self.assertFalse(result["comparison"]["flowctrl_match"])
        self.assertTrue(result["comparison"]["baud_match"])

    def test_host_omitted_max_speed_uses_hci_aic_default_1500000_and_mismatches_115200(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace("        max-speed = <115200>;\n", "")
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertEqual(result["host"]["effective_baud"], 1500000)
        self.assertEqual(result["host"]["baud_source"], "hci_aic_driver_default")
        self.assertEqual(result["controller"]["effective_baud"], 115200)
        self.assertIn("BAUD_MISMATCH", _finding_codes(result))


class ConsoleAndAliasTests(unittest.TestCase):
    """Distinguish default vs explicit boot console and serial alias resolution."""

    def test_default_console_quiet_with_only_bt_uart_enabled_flags_conflict_risk(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=_uart0_disabled,
            machine_conf_patch=lambda s: s.replace(
                'C2A_APPEND = "quiet console=ttyGS0,115200"', 'C2A_APPEND = "quiet"'
            )
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertEqual(result["console"]["console_mode"], "default_8250_only_bt_uart")
        self.assertIn("CONSOLE_DEFAULT_BT_UART_CONFLICT_RISK", _finding_codes(result))
        # Ensure we do not falsely claim runtime attachment
        self.assertFalse(result["runtime_proved"])

    def test_explicit_console_null_passes(self):
        inputs = _make_matched_synthetic_inputs(
            machine_conf_patch=lambda s: s.replace(
                'C2A_APPEND = "quiet console=ttyGS0,115200"',
                'C2A_APPEND = "quiet console=null"',
            )
        )
        result = MOD.evaluate(inputs)
        self.assertTrue(result["ok"], result["findings"])
        self.assertEqual(result["console"]["console_mode"], "explicit_non_bt")

    def test_explicit_ttys0_conflicts_when_serial0_uart0_is_disabled(self):
        # serial0 = &uart0 is disabled, so the only enabled 8250 UART (&uart2)
        # takes line 0 (ttyS0) in the source model.
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=_uart0_disabled,
            machine_conf_patch=lambda s: s.replace(
                'C2A_APPEND = "quiet console=ttyGS0,115200"',
                'C2A_APPEND = "quiet console=ttyS0,115200"',
            )
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertEqual(result["console"]["source_model_bt_tty_candidate"], "ttyS0")
        self.assertIn("CONSOLE_EXPLICIT_BT_UART_CONFLICT", _finding_codes(result))

    def test_explicit_ttys0_passes_when_serial0_uart0_is_enabled(self):
        # When &uart0 (serial0) is enabled, uart0 takes ttyS0 and BT &uart2 shifts to ttyS1.
        inputs = _make_matched_synthetic_inputs(
            machine_conf_patch=lambda s: s.replace(
                'C2A_APPEND = "quiet console=ttyGS0,115200"',
                'C2A_APPEND = "quiet console=ttyS0,115200"',
            ),
        )
        result = MOD.evaluate(inputs)
        self.assertTrue(result["ok"], result["findings"])
        self.assertEqual(result["console"]["source_model_uart_ttys"]["uart0"], "ttyS0")
        self.assertEqual(result["console"]["source_model_bt_tty_candidate"], "ttyS1")
        self.assertEqual(result["console"]["console_mode"], "explicit_non_bt")

    def test_stdout_path_pointing_to_disabled_serial0_fails(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: _uart0_disabled(s).replace(
                "bootargs = C2A_BOOTARGS;",
                'bootargs = C2A_BOOTARGS;\n        stdout-path = "serial0:115200n8";',
            ),
            machine_conf_patch=lambda s: s.replace(
                'C2A_APPEND = "quiet console=ttyGS0,115200"', 'C2A_APPEND = "quiet"'
            ),
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertIn("CONSOLE_STDOUT_PATH_DISABLED_UART", _finding_codes(result))

    def test_stdout_path_pointing_to_enabled_non_bt_serial0_passes(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace(
                "bootargs = C2A_BOOTARGS;",
                'bootargs = C2A_BOOTARGS;\n        stdout-path = "serial0:115200n8";',
            ),
            machine_conf_patch=lambda s: s.replace(
                'C2A_APPEND = "quiet console=ttyGS0,115200"', 'C2A_APPEND = "quiet"'
            ),
        )
        result = MOD.evaluate(inputs)
        self.assertTrue(result["ok"], result["findings"])
        self.assertEqual(result["console"]["console_mode"], "explicit_stdout_path_non_bt")

    def test_stdout_path_to_bt_uart_conflicts_even_with_explicit_non_bt_console(self):
        # Review #1119 blocking 2: stdout-path to the BT UART must not be
        # silently ignored just because an explicit console=ttyGS0 is present.
        # Matched synthetic keeps console=ttyGS0,115200 (machine conf default).
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace(
                "serial0 = &uart0;", "serial0 = &uart0;\n        serial2 = &uart2;"
            ).replace(
                "bootargs = C2A_BOOTARGS;",
                'bootargs = C2A_BOOTARGS;\n        stdout-path = "serial2:115200n8";',
            )
        )
        result = MOD.evaluate(inputs)
        codes = _finding_codes(result)
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], MOD.STATUS_FAIL)
        self.assertEqual(result["console"]["chosen_stdout_path"], "serial2:115200n8")
        self.assertEqual(result["console"]["explicit_console_args"], ["ttyGS0,115200"])
        self.assertEqual(result["console"]["console_mode"], "stdout_path_bt_uart_conflict")
        self.assertIn("CONSOLE_STDOUT_PATH_BT_UART_CONFLICT", codes)
        # Source-level conflict only: never claim live console attachment.
        self.assertFalse(result["runtime_proved"])

    def test_stdout_path_to_disabled_uart_conflicts_even_with_explicit_non_bt_console(self):
        # stdout-path is evaluated independently of console= for the
        # disabled-UART branch as well (uart0 explicitly disabled here).
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: _uart0_disabled(s).replace(
                "bootargs = C2A_BOOTARGS;",
                'bootargs = C2A_BOOTARGS;\n        stdout-path = "serial0:115200n8";',
            )
        )
        result = MOD.evaluate(inputs)
        codes = _finding_codes(result)
        self.assertFalse(result["ok"])
        self.assertEqual(result["console"]["console_mode"], "stdout_path_disabled_uart")
        self.assertIn("CONSOLE_STDOUT_PATH_DISABLED_UART", codes)
        self.assertFalse(result["runtime_proved"])

    def test_8250_console_disabled_in_defconfig_avoids_default_8250_conflict(self):
        inputs = _make_matched_synthetic_inputs(
            machine_conf_patch=lambda s: s.replace(
                'C2A_APPEND = "quiet console=ttyGS0,115200"', 'C2A_APPEND = "quiet"'
            ),
            defconfig_patch=lambda s: s.replace(
                "CONFIG_SERIAL_8250_CONSOLE=y",
                "# CONFIG_SERIAL_8250_CONSOLE is not set",
            ),
        )
        result = MOD.evaluate(inputs)
        self.assertTrue(result["ok"], result["findings"])
        self.assertEqual(result["console"]["console_mode"], "no_8250_console_compiled")

    def test_explicit_ttys2_conflicts_when_serial2_aliases_bt_uart2(self):
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace(
                "serial0 = &uart0;", "serial0 = &uart0;\n        serial2 = &uart2;"
            ),
            machine_conf_patch=lambda s: s.replace(
                'C2A_APPEND = "quiet console=ttyGS0,115200"',
                'C2A_APPEND = "quiet console=ttyS2,115200"',
            ),
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertEqual(result["console"]["source_model_bt_tty_candidate"], "ttyS2")
        self.assertIn("CONSOLE_EXPLICIT_BT_UART_CONFLICT", _finding_codes(result))


class DriverProvenanceTests(unittest.TestCase):
    """Ensure explicit vs unresolved/mismatched driver revision provenance is enforced."""

    def test_unresolved_offline_srcrev_fails_even_when_dt_speeds_and_console_match(self):
        inputs = _make_matched_synthetic_inputs(
            vendor_evidence=MOD.VendorDriverEvidence(provenance=MOD.PROVENANCE_UNRESOLVED)
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertIn("DRIVER_PROVENANCE_UNRESOLVED", _finding_codes(result))
        self.assertTrue(result["comparison"]["baud_match"])

    def test_unverified_audit_copy_hint_fails_provenance(self):
        inputs = _make_matched_synthetic_inputs(
            vendor_evidence=MOD.VendorDriverEvidence(
                provenance=MOD.PROVENANCE_AUDIT_HINT,
                fallback_baud=1500000,
                source_note="non-git audit snapshot",
            )
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertIn("DRIVER_PROVENANCE_UNVERIFIED_AUDIT_HINT", _finding_codes(result))

    def test_mismatched_srcrev_is_rejected(self):
        inputs = _make_matched_synthetic_inputs(
            vendor_evidence=MOD.VendorDriverEvidence(
                provenance=MOD.PROVENANCE_VERIFIED_SRCREV,
                revision="deadbeef" * 5,
                header_text=SYNTHETIC_VENDOR_HEADER_1_5M,
            )
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertEqual(result["driver_provenance"]["provenance"], MOD.PROVENANCE_SRCREV_MISMATCH)
        self.assertIn("DRIVER_PROVENANCE_SRCREV_MISMATCH", _finding_codes(result))

    def test_verified_srcrev_header_without_default_macro_is_rejected(self):
        inputs = _make_matched_synthetic_inputs(
            vendor_evidence=MOD.VendorDriverEvidence(
                provenance=MOD.PROVENANCE_VERIFIED_SRCREV,
                revision=PINNED_SRCREV,
                header_text="/* missing AICBT_UART_BAUD_DEFAULT */\n",
            )
        )
        result = MOD.evaluate(inputs)
        self.assertFalse(result["ok"])
        self.assertIn("DRIVER_PROVENANCE_HEADER_DEFAULT_MISSING", _finding_codes(result))


class VendorHeaderBaudParsingTests(unittest.TestCase):
    """Resolve AICBT_UART_BAUD_DEFAULT through macro and enum indirection."""

    ENUM_INDIRECTED_HEADER = """
enum aicbt_uart_baud_type {
    AICBT_UART_BAUD_115200     = 115200,
    AICBT_UART_BAUD_921600     = 921600,
    AICBT_UART_BAUD_1_5M       = 1500000,
    AICBT_UART_BAUD_3_25M      = 3250000,
};
#define AICBT_UART_BAUD_DEFAULT AICBT_UART_BAUD_1_5M
"""

    def test_default_indirected_to_enum_member_resolves(self):
        self.assertEqual(
            MOD.parse_vendor_header_default_baud(self.ENUM_INDIRECTED_HEADER),
            1500000,
        )

    def test_default_indirected_to_implicit_enum_value_resolves(self):
        header = """
enum bauds {
    BAUD_BEFORE_1_5M = 1499999,
    BAUD_1_5M,
};
#define AICBT_UART_BAUD_DEFAULT BAUD_1_5M
"""
        self.assertEqual(MOD.parse_vendor_header_default_baud(header), 1500000)

    def test_default_indirected_to_missing_enum_member_fails_closed(self):
        header = """
enum aicbt_uart_baud_type {
    AICBT_UART_BAUD_115200 = 115200,
};
#define AICBT_UART_BAUD_DEFAULT AICBT_UART_BAUD_1_5M
"""
        self.assertIsNone(MOD.parse_vendor_header_default_baud(header))

    def test_default_indirected_to_unresolvable_enum_expression_fails_closed(self):
        header = """
enum aicbt_uart_baud_type {
    AICBT_UART_BAUD_1_5M = 1000000 + 500000,
};
#define AICBT_UART_BAUD_DEFAULT AICBT_UART_BAUD_1_5M
"""
        self.assertIsNone(MOD.parse_vendor_header_default_baud(header))

    def test_default_indirected_to_conflicting_duplicate_enum_member_fails_closed(self):
        header = """
enum first {
    AICBT_UART_BAUD_1_5M = 1500000,
};
enum second {
    AICBT_UART_BAUD_1_5M = 921600,
};
#define AICBT_UART_BAUD_DEFAULT AICBT_UART_BAUD_1_5M
"""
        self.assertIsNone(MOD.parse_vendor_header_default_baud(header))

    def test_missing_default_macro_fails_closed_even_with_enum(self):
        self.assertIsNone(
            MOD.parse_vendor_header_default_baud(
                "enum bauds { AICBT_UART_BAUD_1_5M = 1500000 };\n"
            )
        )

    def test_existing_define_chain_behavior_unchanged(self):
        header = """
#define AICBT_UART_BAUD_1_5M   1500000
#define AICBT_UART_BAUD_ALIAS  AICBT_UART_BAUD_1_5M
#define AICBT_UART_BAUD_DEFAULT (AICBT_UART_BAUD_ALIAS)
"""
        self.assertEqual(MOD.parse_vendor_header_default_baud(header), 1500000)

    def test_define_cycle_still_fails_closed(self):
        header = """
#define AICBT_UART_BAUD_DEFAULT AICBT_UART_BAUD_ALIAS
#define AICBT_UART_BAUD_ALIAS   AICBT_UART_BAUD_DEFAULT
"""
        self.assertIsNone(MOD.parse_vendor_header_default_baud(header))

    def test_verified_srcrev_enum_header_reports_baud_mismatch_not_default_missing(self):
        # SDIO host omits c2a,uart_baud so the enum-resolved vendor default applies.
        inputs = _make_matched_synthetic_inputs(
            board_dts_patch=lambda s: s.replace("    c2a,uart_baud = <115200>;\n", ""),
            vendor_evidence=MOD.VendorDriverEvidence(
                provenance=MOD.PROVENANCE_VERIFIED_SRCREV,
                revision=PINNED_SRCREV,
                header_text=self.ENUM_INDIRECTED_HEADER,
                source_note="synthetic enum-indirected verified SRCREV fixture",
            ),
        )
        result = MOD.evaluate(inputs)
        codes = _finding_codes(result)
        self.assertFalse(result["ok"])
        self.assertEqual(result["driver_provenance"]["parsed_header_default_baud"], 1500000)
        self.assertEqual(result["controller"]["effective_baud"], 1500000)
        self.assertEqual(result["controller"]["baud_source"], "verified_srcrev_fallback")
        self.assertFalse(result["comparison"]["baud_match"])
        self.assertIn("BAUD_MISMATCH", codes)
        self.assertNotIn("DRIVER_PROVENANCE_HEADER_DEFAULT_MISSING", codes)


class CliContractTests(unittest.TestCase):
    """Exercise the standalone CLI on real Yunlian inputs and synthetic fixtures."""

    def test_cli_real_yunlian_fails_closed_with_json_and_text_non_claim(self):
        proc = subprocess.run(
            [sys.executable, str(CHECKER_PATH), "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["status"], MOD.STATUS_FAIL)
        self.assertFalse(payload["runtime_proved"])
        codes = _finding_codes(payload)
        self.assertIn("DRIVER_PROVENANCE_UNRESOLVED", codes)
        self.assertNotIn("CONTROLLER_BAUD_MISSING_ON_SDIO_HOST", codes)
        self.assertNotIn("CONTROLLER_FLOWCTRL_MISSING_ON_SDIO_HOST", codes)
        self.assertNotIn("CONSOLE_DEFAULT_BT_UART_CONFLICT_RISK", codes)

        proc_text = subprocess.run(
            [sys.executable, str(CHECKER_PATH)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_text.returncode, 1, proc_text.stderr)
        self.assertIn(MOD.STATUS_FAIL, proc_text.stdout)
        self.assertIn("runtime_proved: False", proc_text.stdout)

    def test_cli_synthetic_matched_fixture_exits_zero(self):
        matched = _make_matched_synthetic_inputs()
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            dts = t / "board.dts"
            conf = t / "machine.conf"
            hdr = t / "aic_bsp_driver.h"
            dts.write_text(matched.board_dts, encoding="utf-8")
            conf.write_text(matched.machine_conf, encoding="utf-8")
            hdr.write_text(SYNTHETIC_VENDOR_HEADER_1_5M, encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(CHECKER_PATH),
                    "--board-dts",
                    str(dts),
                    "--machine-conf",
                    str(conf),
                    "--vendor-provenance",
                    MOD.PROVENANCE_VERIFIED_SRCREV,
                    "--vendor-rev",
                    PINNED_SRCREV,
                    "--vendor-header",
                    str(hdr),
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], MOD.STATUS_PASS)
            self.assertFalse(payload["runtime_proved"])


if __name__ == "__main__":
    unittest.main()
