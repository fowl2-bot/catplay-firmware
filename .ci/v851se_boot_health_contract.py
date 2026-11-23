#!/usr/bin/env python3
"""ISSUE-158: offline-only health-gated FEL/WD policy.

Pure state model and current tracked-source audit. This file does not open
devices, read MMIO, fork, reboot, or grant a live hardware action. Hypothetical
boolean inputs are NOT authorisation or physical proof.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path


class ContractError(ValueError):
    pass


class Phase(str, Enum):
    BOOT_PENDING = "boot_pending"
    STABILIZING = "stabilizing"
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    EXPIRED = "expired"


@dataclass(frozen=True)
class Policy:
    # Simulation parameters only. Production timings need measured cold boots.
    boot_deadline_ms: int
    stable_window_ms: int
    freshness_ms: int

    def __post_init__(self) -> None:
        if min(self.boot_deadline_ms, self.stable_window_ms, self.freshness_ms) <= 0:
            raise ContractError("all simulation timing bounds must be positive")
        if self.stable_window_ms >= self.boot_deadline_ms:
            raise ContractError("stabilization must fit within the boot deadline")


@dataclass(frozen=True)
class Sample:
    boot_id: str
    now_ms: int
    observed_ms: int
    rootfs_mounted: bool = False
    supervisor_alive: bool = False
    application_ready: bool = False
    gadget_ready: bool = False
    network_ready: bool = False
    watchdog_health_coupled: bool = False
    # Hypothetical independent proof, NOT user authorisation or live evidence.
    rom_usb_fel_verified: bool = False
    rtc_clear_path_verified: bool = False
    boot_timing_verified: bool = False

    def healthy_inputs(self) -> bool:
        return all((
            self.rootfs_mounted,
            self.supervisor_alive,
            self.application_ready,
            self.gadget_ready,
            self.network_ready,
            self.watchdog_health_coupled,
        ))

    def recovery_preconditions(self) -> bool:
        return all((
            self.rom_usb_fel_verified,
            self.rtc_clear_path_verified,
            self.boot_timing_verified,
        ))


@dataclass(frozen=True)
class Decision:
    phase: Phase
    # Candidates are for host design review ONLY, never real hardware commands.
    feed_candidate: bool = False
    rtc_disarm_candidate: bool = False
    requires_fresh_boot: bool = False
    reason: str = ""
    hardware_action_authorized: bool = False


class BootHealthModel:
    """One boot ID, monotonic samples, no recovery from failed health in-boot."""

    def __init__(self, *, boot_id: str, started_ms: int, policy: Policy):
        if not boot_id or started_ms < 0:
            raise ContractError("nonempty boot identity and nonnegative start required")
        self.boot_id = boot_id
        self.started_ms = started_ms
        self.policy = policy
        self.phase = Phase.BOOT_PENDING
        self._last_sample_ms: int | None = None
        self._healthy_since: int | None = None
        self._disarm_ever_proposed = False

    def observe(self, sample: Sample) -> Decision:
        if sample.boot_id != self.boot_id:
            raise ContractError("boot identity changed: require a new model")
        if sample.now_ms < self.started_ms:
            raise ContractError("time precedes boot")
        if self._last_sample_ms is not None and sample.now_ms <= self._last_sample_ms:
            raise ContractError("duplicate or nonmonotonic sample")
        if sample.observed_ms < self.started_ms or sample.observed_ms > sample.now_ms:
            raise ContractError("sample observed in wrong boot or future")
        previous_sample_ms = self._last_sample_ms
        self._last_sample_ms = sample.now_ms

        if self.phase in (Phase.DEGRADED, Phase.EXPIRED):
            return Decision(self.phase, requires_fresh_boot=True,
                            reason="failed boot is latched; no healthy resurrection")
        if self.phase != Phase.HEALTHY and sample.now_ms - self.started_ms >= self.policy.boot_deadline_ms:
            self.phase = Phase.EXPIRED
            return Decision(self.phase, requires_fresh_boot=True,
                            reason="boot deadline exceeded without a persisted healthy boot")

        fresh = sample.now_ms - sample.observed_ms <= self.policy.freshness_ms
        consecutive = (previous_sample_ms is None or
                       sample.now_ms - previous_sample_ms <= self.policy.freshness_ms)
        if not fresh or not consecutive or not sample.healthy_inputs():
            # Missing one required health indicator during startup is normal;
            # losing it *after* a healthy candidate is a latched degradation.
            if self.phase == Phase.HEALTHY:
                self.phase = Phase.DEGRADED
                reason = (
                    "previous RTC disarm candidate; actual RTC state unknown and re-arm is unproven"
                    if self._disarm_ever_proposed else
                    "health lost; SPL RTC remains armed, reset/FEL path unverified"
                )
                return Decision(self.phase, requires_fresh_boot=True, reason=reason)
            self.phase = Phase.BOOT_PENDING
            self._healthy_since = None
            return Decision(self.phase, reason="stale, discontinuous, or incomplete boot health")

        if self._healthy_since is None:
            self._healthy_since = sample.now_ms
        if sample.now_ms - self._healthy_since < self.policy.stable_window_ms:
            self.phase = Phase.STABILIZING
            return Decision(self.phase, reason="consecutive healthy dwell not yet established")

        self.phase = Phase.HEALTHY
        candidate = sample.recovery_preconditions()
        if candidate:
            self._disarm_ever_proposed = True
        return Decision(
            self.phase,
            feed_candidate=True,
            rtc_disarm_candidate=candidate,
            reason=("hypothetical RTC disarm eligible only; no hardware write"
                    if candidate else "recovery, RTC or timing proof missing: RTC remains armed"),
        )


TRACKED_SOURCES = {
    "watchdog": "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/watchdog.rs",
    "boot": "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/boot_ultra.rs",
    "platform": "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/boot_platform.rs",
    "linux": "meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig",
    "fel_api": "meta-sunxi/recipes-bsp/u-boot/files/v851s3/fel/0035-sunxi-arm-fel-api-poc.patch",
    "fel_flow": "meta-sunxi/recipes-bsp/u-boot/files/v851s3/fel/0036-v851s-fel-recovery-flow.patch",
}


def inspect_current_sources(root: Path) -> dict[str, object]:
    """Fail on source drift; never mistake missing evidence for live readiness."""
    src = {key: (root / rel).read_text(encoding="utf-8")
           for key, rel in TRACKED_SOURCES.items()}
    exact_invariants = {
        "watchdog": ("pub fn run_forked(self)", "libc::fork()", "SystemUtil::sleep(Duration::from_secs(1))"),
        "boot": ("Watchdog::start_best_effort();", "pub fn boot_early()"),
        "platform": ("V851SeYunlian", "assert!(profile.recovery_io().is_none());",
                     "assert!(profile.carplay_io().is_none());"),
        "linux": ("CONFIG_WATCHDOG_OPEN_TIMEOUT=0", "CONFIG_WATCHDOG_NOWAYOUT=y"),
        "fel_api": ("SUNXI_FEL_RTC_REG\t\t0x07090108", "SUNXI_FEL_RTC_MAGIC\t\t0x5aa5a55a"),
        "fel_flow": ("sunxi_fel_jump_if_requested()", "sunxi_fel_recover()"),
    }
    for name, tokens in exact_invariants.items():
        for token in tokens:
            if token not in src[name]:
                raise ContractError(f"tracked {name} changed: must re-review {token!r}")

    return {
        "status": "OFFLINE_BLOCKED_NOT_LIVE_READY",
        "hardware_action_authorized": False,
        "healthy_boot_rtc_clear_implemented": False,
        "rom_fel_externally_verified": False,
        "watchdog_health_coupled": False,
        "recovery_udc_verified": False,
        "boot_open_timeout_positive": False,
        "blocking_facts": (
            "SPL RTC FEL flag remains armed after Linux jump; no verified Linux healthy-boot disarm",
            "existing watchdog.run_forked feeds indefinitely without critical-service heartbeat",
            "Linux CONFIG_WATCHDOG_OPEN_TIMEOUT=0 masks early userland hangs",
            "V851SE recovery_io and carplay_io remain unverified/None",
            "Mini SE external immutable-ROM USB FEL 1f3a:efe8 never physically observed",
            "actual cold-boot health timings not measured; cannot select production timeout",
        ),
    }


def main() -> int:
    import argparse
    import json
    parser = argparse.ArgumentParser(description="Offline V851SE boot-health source audit (NO hardware)")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    try:
        report = inspect_current_sources(args.root)
    except (ContractError, OSError) as exc:
        parser.exit(2, f"OFFLINE_SOURCE_DRIFT: {exc}\n")
    print(json.dumps(report, indent=2, sort_keys=True))
    # A successful offline audit is NOT a live-boot or hardware GO result.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
