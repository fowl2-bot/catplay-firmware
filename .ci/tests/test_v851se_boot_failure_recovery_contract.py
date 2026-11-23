"""Fail-closed unit tests for V851SE ISSUE-157 boot-failure & trial ladder contract."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "v851se_boot_failure_recovery_contract",
    ROOT / ".ci" / "v851se_boot_failure_recovery_contract.py",
)
assert SPEC and SPEC.loader
contract = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(contract)


class V851SeBootFailureRecoveryContractTests(unittest.TestCase):
    def sources(self) -> dict[str, str]:
        return contract.load_sources(ROOT)

    def test_actual_sources_produce_grounded_stage_matrix_and_closed_live_gates(self) -> None:
        report = contract.inspect_recovery_contract(self.sources())
        self.assertEqual(report["status"], "PASS_OFFLINE_RECOVERY_CONTRACT_NOT_FLASHABLE")
        self.assertEqual(
            set(report["stages"].keys()),
            {"bootrom", "boot0_spl", "uboot_proper", "kernel", "init_rootfs", "application"},
        )
        for stage_data in report["stages"].values():
            self.assertFalse(stage_data["verified_live_on_dongle"])

        self.assertFalse(report["persistent_uboot_bootcount_rollback"])
        self.assertFalse(report["linux_rtc_fel_disarm_implemented"])
        self.assertFalse(report["stock_usb_0x88_recovery_supported"])
        self.assertFalse(report["stock_reboot_efex_sysfs_present"])
        self.assertFalse(report["stock_uboot_extend_recovery_verified"])
        self.assertFalse(report["logical_mtd_backup_is_raw_nand_restore"])
        self.assertFalse(report["bootrom_usb_fel_1f3a_efe8_observed"])
        self.assertFalse(report["nand_jedec_id_verified"])
        self.assertFalse(report["recovery_gadget_enabled_for_v851se"])
        self.assertFalse(report["ota_boot0_flasher_enabled_for_v851se"])
        self.assertFalse(report["flash_trial_authorized"])
        self.assertEqual(report["watchdog_open_timeout_seconds"], 0)

    def test_fel_rtc_and_watchdog_patch_invariants_reject_tampering(self) -> None:
        mutations = (
            ("fel_api_patch", "0x07090108", "0x0709010c"),
            ("fel_api_patch", "0x5aa5a55a", "0x12345678"),
            ("fel_api_patch", "#define SUNXI_FEL_ENTRY_ADDR\t\t0x20", "#define SUNXI_FEL_ENTRY_ADDR\t\t0x00"),
            ("spl_wdt_patch", "wdt_stop_all()", "0"),
            ("fel_flow_patch", "board_boot_failure(void)", "unused_failure_hook(void)"),
            ("uboot_defconfig", "CONFIG_SUNXI_FEL_RECOVERY=y", "# CONFIG_SUNXI_FEL_RECOVERY is not set"),
            ("uboot_defconfig", "CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES=y", "# CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES is not set"),
            ("linux_defconfig", "CONFIG_WATCHDOG_OPEN_TIMEOUT=0", "CONFIG_WATCHDOG_OPEN_TIMEOUT=999"),
        )
        for key, before, after in mutations:
            with self.subTest(key=key, before=before):
                src = self.sources()
                self.assertIn(before, src[key])
                src[key] = src[key].replace(before, after, 1)
                with self.assertRaises(contract.RecoveryContractError):
                    contract.inspect_recovery_contract(src)

    def test_ungrounded_bootcount_or_persistent_env_claim_rejected(self) -> None:
        for extra in (
            "\nCONFIG_BOOTCOUNT_LIMIT=y\n",
            "\nCONFIG_ENV_IS_IN_SPI_FLASH=y\n",
        ):
            with self.subTest(extra=extra.strip()):
                src = self.sources()
                src["uboot_defconfig"] += extra
                with self.assertRaises(contract.RecoveryContractError):
                    contract.inspect_recovery_contract(src)

        src_missing_nowhere = self.sources()
        src_missing_nowhere["uboot_defconfig"] = src_missing_nowhere["uboot_defconfig"].replace(
            "CONFIG_ENV_IS_NOWHERE=y", "# CONFIG_ENV_IS_NOWHERE is not set", 1
        )
        with self.assertRaises(contract.RecoveryContractError):
            contract.inspect_recovery_contract(src_missing_nowhere)

    def test_false_failover_mechanisms_rejected_by_trial_gate(self) -> None:
        for field, value in (
            ("mechanism", "usb_vendor_0x88"),
            ("mechanism", "stock_busybox_reboot_efex"),
            ("mechanism", "stock_uboot_extend_recovery"),
            ("mechanism", "catplay_uboot_bootcount_altbootcmd"),
            ("backup_kind", "logical_mtd_ecc_stream"),
        ):
            with self.subTest(field=field, value=value):
                with self.assertRaises(contract.RecoveryContractError):
                    contract.evaluate_trial_gate({
                        "target_stage": "L0_offline_static",
                        field: value,
                        "preconditions": {},
                    })

    def test_staged_trial_ladder_ordering_and_preconditions(self) -> None:
        l0 = contract.evaluate_trial_gate({"target_stage": "L0_offline_static", "preconditions": {}})
        self.assertTrue(l0["allowed"])

        l1 = contract.evaluate_trial_gate({
            "target_stage": "L1_host_simulation",
            "preconditions": {"l0_contract_passed": True},
        })
        self.assertTrue(l1["allowed"])

        # Each higher stage fails closed when any single required predecessor is missing.
        for stage in (
            "L1_host_simulation",
            "L2_live_fel_ram_probe",
            "L3_non_boot0_flash_trial",
            "L4_boot0_spl_overwrite",
        ):
            reqs = contract.STAGE_PREREQUISITES[stage]
            all_true = {k: True for k in reqs}
            self.assertTrue(
                contract.evaluate_trial_gate({"target_stage": stage, "preconditions": all_true})["allowed"]
            )
            for omitted in reqs:
                incomplete = dict(all_true)
                incomplete[omitted] = False
                with self.subTest(stage=stage, omitted=omitted):
                    with self.assertRaises(contract.RecoveryContractError):
                        contract.evaluate_trial_gate({"target_stage": stage, "preconditions": incomplete})

    def test_issue_157_memo_and_boot_contract_cross_references(self) -> None:
        memo_path = ROOT / "docs/agents/v851se/merge/ISSUE-157-BOOT-FAILURE-DETECTION-AND-TRIAL-LADDER-2026-11-23.md"
        text = memo_path.read_text(encoding="utf-8")
        for anchor in (
            "ISSUE-157",
            "0x07090108",
            "0x5aa5a55a",
            "1f3a:efe8",
            "05ac:12a8",
            "-EOPNOTSUPP",
            "0x88",
            "0x44800000",
            "extend",
            "F35SQA001G",
            "CD:71:71",
            "CONFIG_WATCHDOG_OPEN_TIMEOUT=0",
            "L0",
            "L1",
            "L2",
            "L3",
            "L4",
        ):
            self.assertIn(anchor, text, f"memo missing grounded anchor {anchor!r}")


if __name__ == "__main__":
    unittest.main()
