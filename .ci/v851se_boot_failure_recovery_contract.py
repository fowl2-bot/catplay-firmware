#!/usr/bin/env python3
"""Offline V851SE boot-failure detection & safe trial/rollback contract checker.

Inspects tracked U-Boot, SPL, FEL, watchdog, Linux kernel, and userspace source
contracts without touching hardware or private firmware backups. Refuses ungrounded
A/B bootcount/altbootcmd claims, false stock USB/sysfs FEL triggers, and unsafe
live/flash stage transitions when required physical prerequisites are absent.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re


class RecoveryContractError(ValueError):
    """Raised when source invariants or staged trial preconditions fail closed."""


SOURCE_FILES = {
    "uboot_defconfig": "meta-sunxi/recipes-bsp/u-boot/files/v851s3/v851se_yunlian_defconfig",
    "uboot_failure_hooks": "meta-sunxi/recipes-bsp/u-boot/files/shared/0003-uboot-boot-failure-hooks.patch",
    "fel_api_patch": "meta-sunxi/recipes-bsp/u-boot/files/v851s3/fel/0035-sunxi-arm-fel-api-poc.patch",
    "fel_flow_patch": "meta-sunxi/recipes-bsp/u-boot/files/v851s3/fel/0036-v851s-fel-recovery-flow.patch",
    "spl_wdt_patch": "meta-sunxi/recipes-bsp/u-boot/files/v851s3/watchdog/0037-sunxi-spl-watchdog-dt.patch",
    "spl_loader_patch": "meta-sunxi/recipes-bsp/u-boot/files/v851s3/spl/0039-sunxi-spinand-spl-loader.patch",
    "fit_hash_patch": "meta-sunxi/recipes-bsp/u-boot/files/v851s3/spl/0061-v851s-spl-require-fit-image-hashes.patch",
    "linux_defconfig": "meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig",
    "machine_conf": "meta-sunxi/conf/machine/v851se-yunlian.conf",
    "otalib_watchdog": "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/watchdog.rs",
    "otalib_flasher": "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/mini/ota_nand_flasher.rs",
    "otalib_fel_guard": "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/fel_guard.rs",
    "otalib_boot_ultra": "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/boot_ultra.rs",
}

FORBIDDEN_FALSE_MECHANISMS = frozenset({
    "usb_vendor_0x88",
    "stock_busybox_reboot_efex",
    "stock_uboot_extend_recovery",
    "catplay_uboot_bootcount_altbootcmd",
    "logical_mtd_ecc_stream",
})

STAGE_PREREQUISITES: dict[str, tuple[str, ...]] = {
    "L0_offline_static": (),
    "L1_host_simulation": (
        "l0_contract_passed",
    ),
    "L2_live_fel_ram_probe": (
        "l1_contract_passed",
        "explicit_user_approval",
        "atomic_host_and_device_leases",
        "kronos_wificoord_guard_active",
        "passive_usb_pnp_monitor_1f3a_efe8",
        "external_power_cycle_fallback_verified",
        "nand_write_prohibited",
    ),
    "L3_non_boot0_flash_trial": (
        "l2_ram_and_jedec_id_passed",
        "explicit_user_approval",
        "atomic_host_and_device_leases",
        "nand_jedec_id_verified",
        "raw_nand_oob_bbt_backup_verified",
        "linux_rtc_fel_disarm_verified",
        "mtd0_boot0_untouched",
    ),
    "L4_boot0_spl_overwrite": (
        "l3_non_boot0_trial_passed",
        "explicit_user_approval",
        "atomic_host_and_device_leases",
        "bootrom_usb_fel_independent_of_mtd0_verified",
        "mtd0_eight_slot_raw_restore_verified",
    ),
}


def _require_line(text: str, exact_line: str, context: str) -> None:
    if exact_line not in text.splitlines():
        raise RecoveryContractError(f"{context}: missing required line {exact_line!r}")


def _require_regex(text: str, pattern: str, context: str, *, flags: int = re.M) -> None:
    if not re.search(pattern, text, flags):
        raise RecoveryContractError(f"{context}: missing required pattern {pattern!r}")


def load_sources(root: Path) -> dict[str, str]:
    sources: dict[str, str] = {}
    for key, rel in SOURCE_FILES.items():
        path = root / rel
        try:
            sources[key] = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise RecoveryContractError(f"cannot read {rel}: {exc}") from exc
    return sources


def inspect_recovery_contract(sources: dict[str, str]) -> dict[str, object]:
    missing_keys = sorted(set(SOURCE_FILES) - set(sources))
    if missing_keys:
        raise RecoveryContractError(f"missing source inputs: {missing_keys}")

    uboot_cfg = sources["uboot_defconfig"]
    for line in (
        'CONFIG_DEFAULT_DEVICE_TREE="sun8i-v851s-yunlian"',
        "CONFIG_MACH_SUN8I_V851S=y",
        "CONFIG_SUNXI_FEL_RECOVERY=y",
        "CONFIG_SPL_WDT=y",
        "CONFIG_SPL_WATCHDOG=y",
        "CONFIG_WDT=y",
        "CONFIG_WDT_SUNXI=y",
        "CONFIG_WATCHDOG=y",
        "CONFIG_WATCHDOG_AUTOSTART=y",
        "CONFIG_WATCHDOG_TIMEOUT_MSECS=16000",
        "CONFIG_SPL_LOAD_FIT=y",
        "CONFIG_SPL_FIT_HASH_VERIFY=y",
        "CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES=y",
        "# CONFIG_SPL_RAW_IMAGE_SUPPORT is not set",
        "# CONFIG_SPL_LEGACY_IMAGE_FORMAT is not set",
        "CONFIG_SPL_OS_BOOT=y",
        'CONFIG_BOOTCOMMAND="catplay_ab_boot"',
        "CONFIG_SUNXI_AB_FIT_BOOT=y",
        "CONFIG_ENV_IS_NOWHERE=y",
        "# CONFIG_CMD_SAVEENV is not set",
        "CONFIG_HUSH_PARSER=y",
    ):
        _require_line(uboot_cfg, line, "v851se_yunlian_defconfig")

    if re.search(r"(?m)^CONFIG_BOOTCOUNT", uboot_cfg) or re.search(r"(?m)^CONFIG_ENV_IS_IN_", uboot_cfg):
        raise RecoveryContractError(
            "v851se_yunlian_defconfig gained persistent env or bootcount without rollback review"
        )

    fel_api = sources["fel_api_patch"]
    _require_regex(fel_api, r"^\+#define\s+SUNXI_FEL_RTC_REG\s+0x07090108\s*$", "0035-fel-api")
    _require_regex(fel_api, r"^\+#define\s+SUNXI_FEL_RTC_MAGIC\s+0x5aa5a55a\s*$", "0035-fel-api")
    _require_regex(fel_api, r"^\+#define\s+SUNXI_FEL_ENTRY_ADDR\s+0x20\s*$", "0035-fel-api")
    _require_regex(fel_api, r"0x020500a0", "0035-fel-api")
    _require_regex(
        fel_api,
        r"void sunxi_fel_jump_if_requested\(void\).*?sunxi_fel_probe\(\).*?sunxi_fel_clear\(\).*?sunxi_fel_set\(\)",
        "0035-fel-api",
        flags=re.M | re.S,
    )

    hooks = sources["uboot_failure_hooks"]
    _require_regex(hooks, r"^\+\s*board_boot_failure\(\);\s*$", "0003-failure-hooks")
    _require_regex(hooks, r"^\+\s*arch_hang\(\);\s*$", "0003-failure-hooks")

    fel_flow = sources["fel_flow_patch"]
    _require_regex(fel_flow, r"^\+\s*sunxi_fel_jump_if_requested\(\);\s*$", "0036-fel-flow")
    _require_regex(
        fel_flow,
        r"^\+void arch_hang\(void\)\s*\n\+\{\s*\n\+\s*sunxi_fel_recover\(\);",
        "0036-fel-flow",
    )
    _require_regex(
        fel_flow,
        r"^\+void board_boot_failure\(void\)\s*\n\+\{\s*\n\+\s*sunxi_fel_recover\(\);",
        "0036-fel-flow",
    )
    _require_regex(fel_flow, r"^\+\s*hang\(\);\s*$", "0036-fel-flow")

    spl_wdt = sources["spl_wdt_patch"]
    _require_regex(
        spl_wdt,
        r"if \(wdt_stop_all\(\)\).*?return_to_fel\(fel_stash\.sp, fel_stash\.lr\);",
        "0037-spl-wdt",
        flags=re.M | re.S,
    )
    _require_regex(spl_wdt, r"^\+\s*bootph-all;\s*$", "0037-spl-wdt")

    _require_regex(sources["spl_loader_patch"], r"ret = -ENODEV;\s*\n\+\s*goto out;", "0039-spl-loader")
    _require_regex(
        sources["fit_hash_patch"],
        r"CONFIG_SPL_FIT_REQUIRE_IMAGE_HASHES",
        "0061-fit-hash",
    )

    linux_cfg = sources["linux_defconfig"]
    for line in (
        "CONFIG_WATCHDOG=y",
        "CONFIG_WATCHDOG_NOWAYOUT=y",
        "# CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED is not set",
        "CONFIG_WATCHDOG_OPEN_TIMEOUT=0",
        "CONFIG_SUNXI_WATCHDOG=y",
        "CONFIG_PANIC_ON_OOPS=y",
        "CONFIG_PANIC_TIMEOUT=2",
        "CONFIG_RTC_DRV_SUN6I=y",
    ):
        _require_line(linux_cfg, line, "linux v851s_defconfig")

    machine_conf = sources["machine_conf"]
    # Candidate root policy: the EROFS system is the read-only NAND rootfs
    # partition (see .ci/v851se-root-medium-proof.py); still not boot-verified.
    _require_regex(machine_conf,
                   r'^C2A_APPEND\s*=\s*"console=ttyS0,115200 root=/dev/initrd rootfstype=erofs ro"\s*$',
                   "v851se-yunlian.conf")
    if re.search(r"(?m)^\s*(?:require|include)\s+.*flash-(?:nand|nor)\.conf\s*$", machine_conf):
        raise RecoveryContractError("v851se-yunlian.conf imported reference flash partition config")

    otalib_wd = sources["otalib_watchdog"]
    _require_regex(otalib_wd, r'SmallFd::open_with_flags\("/dev/watchdog0", WATCHDOG_OPEN_FLAGS\)', "watchdog.rs")
    _require_regex(otalib_wd, r"WATCHDOG_OPEN_FLAGS: libc::c_int = libc::O_WRONLY \| libc::O_CLOEXEC", "watchdog.rs")
    _require_regex(otalib_wd, r"libc::fork\(\)", "watchdog.rs")

    otalib_flasher = sources["otalib_flasher"]
    _require_regex(otalib_flasher, r'b"catplay,v851s3-aic8800d80"', "ota_nand_flasher.rs")
    if "v851se-yunlian" in otalib_flasher:
        raise RecoveryContractError(
            "ota_nand_flasher.rs unexpectedly added v851se-yunlian Boot0 flashing support"
        )

    linux_clears_rtc_fel = (
        "07090108" in sources["otalib_fel_guard"]
        and "5aa5a55a" in sources["otalib_fel_guard"]
        and "clear_if_armed" in sources["otalib_boot_ultra"]
    )

    stages = {
        "bootrom": {
            "stage_order": 1,
            "stock_detector": "eGON.BT0 magic, 512B align, additive checksum; ignores RTC 0x07090108",
            "catplay_detector": "Same silicon BootROM eGON.BT0 header check; requires valid MTD0 eGON SPL",
            "persistent_attempt_state": "none",
            "recovery_branch": "Datasheet v0.1 s3.5 describes SPI-NAND -> SPI-NOR -> USB FEL (1f3a:efe8) on Pin_Boot_Select=00",
            "verified_live_on_dongle": False,
        },
        "boot0_spl": {
            "stage_order": 2,
            "stock_detector": "8x128KiB eGON slots; probe RTC 0x07090108 == 0x5aa5a55a at 0x8cfa->0x2ef4; clear at 0x2f6c; load_package errors -> 0x8d04",
            "catplay_detector": "sunxi_fel_jump_if_requested(), JEDEC ID match (placeholder D8:81), FIT FDT_MAGIC only, mandatory non-ignored CRC32 hash",
            "persistent_attempt_state": "Stock clears one-shot RTC 0x07090108; CatPlay arms 0x07090108=0x5aa5a55a in board_init_f() before DRAM init",
            "recovery_branch": "Stock jumps to 0x20 (boot0_jmp); CatPlay stops SPL DM WDT and jumps to 0x20 or triggers WDT 0x020500a0 reset via arch_hang()",
            "verified_live_on_dongle": False,
        },
        "uboot_proper": {
            "stage_order": 3,
            "stock_detector": "3x1MiB sunxi-package TOC1; recovery env asks for missing volume 'extend' and stages at 0x44800000 (>64MiB)",
            "catplay_detector": "CONFIG_SPL_OS_BOOT=y (falcon FIT bypass) + proper board_boot_failure() hook when bootm returns",
            "persistent_attempt_state": "NONE: CONFIG_ENV_IS_NOWHERE=y, SAVEENV/HUSH off, zero CONFIG_BOOTCOUNT*",
            "recovery_branch": "Stock automatic UBI 'recovery' failover UNPROVEN; CatPlay board_boot_failure() -> sunxi_fel_recover()",
            "verified_live_on_dongle": False,
        },
        "kernel": {
            "stage_order": 4,
            "stock_detector": "Linux 4.9.191 #2824; zero literal 'efex'/'reboot_mode'; live /sys/.../rtc/flag absent; sunxi_dump/write raw MMIO only",
            "catplay_detector": "CONFIG_PANIC_ON_OOPS=y, CONFIG_PANIC_TIMEOUT=2, CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED unset (no kernel auto-feed), OPEN_TIMEOUT=0",
            "persistent_attempt_state": "No kernel handler clears SPL-armed RTC 0x07090108=0x5aa5a55a; PANIC_TIMEOUT=2 reboots into FEL if armed",
            "recovery_branch": "OPEN_TIMEOUT=0 keeps kernel feeding SPL WDT indefinitely until userspace opens /dev/watchdog0",
            "verified_live_on_dongle": False,
        },
        "init_rootfs": {
            "stage_order": 5,
            "stock_detector": "SquashFS4 rootfs BusyBox reboot efex targets absent RTC sysfs paths + absent 'misc' UBI vol",
            "catplay_detector": "Currently rootless source preflight (C2A_APPEND='quiet', INITRAMFS_IMAGE=''); ota_nand_flasher ignores v851se-yunlian",
            "persistent_attempt_state": "No A/B active root slot or boot-health latch; /persist UBI config only",
            "recovery_branch": "BootUltra starts forked /dev/watchdog0 feeder at top of boot_early(); Yunlian boot_flow starts CarPlay immediately and brings up RecoveryGadget on every non-CarPlay path, with runtime vendor request 0x99 switching to recovery USB",
            "verified_live_on_dongle": False,
        },
        "application": {
            "stage_order": 6,
            "stock_detector": "05ac:12a8 4 USB configs without DFU fe/01; apple_{mux,vsc}_sim_setup reject bRequest=0x88 with -EOPNOTSUPP (-95)",
            "catplay_detector": "carlinkit-otalib WebUI tools/actions disabled for unverified V851SeYunlian; blind 1s watchdog child ignores catplay_c2a hangs",
            "persistent_attempt_state": "No post-boot health commit clearing RTC 0x07090108",
            "recovery_branch": "U-Boot GP2+WDT guard + health-gated userspace RTC GP2 clear implemented in source; installed gp2only Boot0 honors GP2, live hardware proof still required",
            "verified_live_on_dongle": False,
        },
    }

    return {
        "status": "PASS_OFFLINE_RECOVERY_CONTRACT_NOT_FLASHABLE",
        "stages": stages,
        "persistent_uboot_bootcount_rollback": False,
        "linux_rtc_fel_disarm_implemented": linux_clears_rtc_fel,
        "stock_usb_0x88_recovery_supported": False,
        "stock_reboot_efex_sysfs_present": False,
        "stock_uboot_extend_recovery_verified": False,
        "logical_mtd_backup_is_raw_nand_restore": False,
        "bootrom_usb_fel_1f3a_efe8_observed": False,
        "nand_jedec_id_verified": False,
        "recovery_gadget_enabled_for_v851se": True,
        "ota_boot0_flasher_enabled_for_v851se": False,
        "watchdog_open_timeout_seconds": 0,
        "flash_trial_authorized": False,
        "stage_ladder": ["L0_offline_static", "L1_host_simulation", "L2_live_fel_ram_probe", "L3_non_boot0_flash_trial", "L4_boot0_spl_overwrite"],
    }


def evaluate_trial_gate(request: dict[str, object]) -> dict[str, object]:
    """Fail closed if a proposed trial invokes false assumptions or misses stage preconditions."""
    stage = request.get("target_stage")
    if not isinstance(stage, str) or stage not in STAGE_PREREQUISITES:
        raise RecoveryContractError(f"unknown trial stage: {stage!r}")

    mechanism = request.get("mechanism")
    if isinstance(mechanism, str) and mechanism in FORBIDDEN_FALSE_MECHANISMS:
        raise RecoveryContractError(
            f"rejected disproven failover/unbrick mechanism: {mechanism}"
        )

    backup_kind = request.get("backup_kind")
    if isinstance(backup_kind, str) and backup_kind in FORBIDDEN_FALSE_MECHANISMS:
        raise RecoveryContractError(
            f"rejected non-restorable NAND backup assumption: {backup_kind}"
        )

    preconditions = request.get("preconditions")
    if not isinstance(preconditions, dict):
        preconditions = {}

    required = STAGE_PREREQUISITES[stage]
    missing = [key for key in required if preconditions.get(key) is not True]
    if missing:
        raise RecoveryContractError(
            f"stage {stage} blocked by missing preconditions: {', '.join(missing)}"
        )

    return {
        "allowed": True,
        "target_stage": stage,
        "verified_preconditions": list(required),
    }


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print JSON contract report")
    parser.add_argument("--report", type=Path, help="Optional file path to write JSON report")
    args = parser.parse_args()
    try:
        report = inspect_recovery_contract(load_sources(root))
    except RecoveryContractError as exc:
        parser.exit(1, f"V851SE boot-failure/recovery contract failed: {exc}\n")

    encoded = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(encoded, encoding="utf-8")
    if args.json:
        print(encoded, end="")
    elif not args.report:
        print("V851SE ISSUE-157 boot-failure/recovery contract PASS (offline only; live/flash gates CLOSED)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
