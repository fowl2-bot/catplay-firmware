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
    "flow": "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot/boot_flow.rs",
    "linux": "meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig",
    "fel_api": "meta-sunxi/recipes-bsp/u-boot/files/v851s3/fel/0035-sunxi-arm-fel-api-poc.patch",
    "fel_flow": "meta-sunxi/recipes-bsp/u-boot/files/v851s3/fel/0036-v851s-fel-recovery-flow.patch",
}


def _production_source(text: str) -> str:
    """Strip trailing #[cfg(test)] modules so test assertions cannot mask drift."""
    marker = "\n#[cfg(test)]"
    idx = text.find(marker)
    return text if idx == -1 else text[:idx]


def _extract_braced(prod_src: str, start_idx: int, context: str) -> str:
    brace_start = prod_src.find("{", start_idx)
    if brace_start == -1:
        raise ContractError(f"{context}: missing opening brace")
    depth = 0
    for pos in range(brace_start, len(prod_src)):
        ch = prod_src[pos]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return prod_src[start_idx:pos + 1]
    raise ContractError(f"{context}: unterminated braced item")


def _extract_fn_body(prod_src: str, fn_name: str) -> str:
    fn_idx = prod_src.find(f"pub fn {fn_name}")
    if fn_idx == -1:
        raise ContractError(f"tracked platform changed: missing function {fn_name!r}")
    return _extract_braced(prod_src, fn_idx, fn_name)


def _extract_yunlian_match_arm(prod_src: str, fn_name: str) -> str:
    """Return the BootPlatform::V851SeYunlian match arm inside `fn_name`."""
    fn_idx = prod_src.find(f"pub fn {fn_name}")
    if fn_idx == -1:
        raise ContractError(f"tracked platform changed: missing function {fn_name!r}")
    arm_marker = "BootPlatform::V851SeYunlian => {"
    arm_idx = prod_src.find(arm_marker, fn_idx)
    if arm_idx == -1:
        raise ContractError(
            f"tracked platform changed: missing V851SeYunlian arm in {fn_name!r}"
        )
    return _extract_braced(prod_src, arm_idx, f"{fn_name} V851SeYunlian arm")


def inspect_current_sources(root: Path) -> dict[str, object]:
    """Fail on source drift; never mistake missing evidence for live readiness."""
    src = {key: (root / rel).read_text(encoding="utf-8")
           for key, rel in TRACKED_SOURCES.items()}
    prod = {
        key: _production_source(text) if key in ("boot", "platform", "flow") else text
        for key, text in src.items()
    }
    exact_invariants = {
        "watchdog": (
            "pub fn spawn_child<F>",
            "libc::fork()",
            "pub struct SupervisorState",
            "const SUPERVISION_GRACE_MS: u64 = 120_000;",
            "SupervisorAction::AttemptRecovery",
            "SupervisorAction::StopFeeding",
            "self.phase = SupervisorPhase::Stopped",
            "pub(crate) fn monotonic_ms() -> Option<u64>",
            "WATCHDOG_OPEN_FLAGS: libc::c_int = libc::O_WRONLY | libc::O_CLOEXEC",
        ),
        "boot": (
            "pub fn boot_early()",
            "Self::start_supervisor_best_effort(&boot);",
            "if boot.platform == BootPlatform::V851SeYunlian {",
            "let outcome = Self::run_yunlian_boot_flow(",
            "runtime_recovery_evidence(boot: &Boot<'_>)",
            "fn start_recovery_serialized",
            "Self::start_recovery_if_admitted(boot)",
            "Self::start_web_best_effort();",
            "pub fn perform_runtime_recovery",
            "crate::boot::fel_guard::fel_clear_gate",
            "crate::boot::fel_guard::clear_if_armed",
            "fn supervisor_healthy() -> bool",
            "fn recovery_verified() -> bool",
            "Self::recovery_gadget_ready()",
            "Self::dropbear_ready_for_iface(iface.as_str())",
            "fn attempt_recovery_once",
            "fn run_supervisor",
            "SystemUtil::fork_guard_checked()",
            "fn port_22_listening_by_pid_in",
            "fn dropbear_ready_for_iface",
            "SystemUtil::proc_net_listen_inodes_file",
            "SystemUtil::proc_dir_owns_socket_inodes",
            "fn acquire_transition_lock",
            "SystemUtil::proc_cmdline_is_dropbear",
            "SystemUtil::proc_cmdline_is_catplay",
            "SystemUtil::proc_cmdline_is_hostapd",
            "fn teardown_failed_recovery",
            "pub fn persisted_config_write_rejected",
            "clamp_g_iphone_start_delay",
        ),
        "platform": (
            "V851SeYunlian",
            "pub struct RuntimeConditions",
            "decide_receiver_admission",
            "decide_recovery_admission",
        ),
        "flow": (
            "pub fn run_boot_flow<A: BootFlowActions>(",
            "BootFlowOutcome::Diagnostics",
            "bring_up_recovery(actions",
            "DiagnosticsReason::ExplicitRecoveryTarget",
            "actions.start_recovery()",
            "catplay_running()",
            "MAX_G_IPHONE_START_DELAY_SECS",
        ),
        "linux": ("CONFIG_WATCHDOG_OPEN_TIMEOUT=0", "CONFIG_WATCHDOG_NOWAYOUT=y"),
        "fel_api": ("SUNXI_FEL_RTC_REG\t\t0x07090108", "SUNXI_FEL_RTC_MAGIC\t\t0x5aa5a55a"),
        "fel_flow": ("sunxi_fel_jump_if_requested()", "sunxi_fel_recover()"),
    }
    for name, tokens in exact_invariants.items():
        for token in tokens:
            if token not in prod[name]:
                raise ContractError(f"tracked {name} changed: must re-review {token!r}")

    # Runtime recovery evidence must be probed from actual sysfs/configfs
    # conditions, never a single jemmied constant.
    ev_idx = prod["boot"].find("pub(crate) fn runtime_recovery_evidence")
    if ev_idx == -1:
        raise ContractError("tracked boot changed: missing runtime_recovery_evidence() helper")
    ev_body = _extract_braced(prod["boot"], ev_idx, "runtime_recovery_evidence")
    for token in ("udc_state_present(udc)", "role_switch_present(role_switch)",
                  "/sys/kernel/config/usb_gadget", "RecoveryEvidence::Unproven",
                  "RecoveryEvidence::Proven"):
        if token not in ev_body:
            raise ContractError(
                f"tracked boot changed: runtime_recovery_evidence() must probe {token!r}"
            )

    # Recovery admission must only require recovery endpoints; persist and
    # proof flags must never gate recovery USB access.
    recovery_admission = _extract_fn_body(prod["platform"], "decide_recovery_admission")
    if "boot.recovery_io()" not in recovery_admission or "RecoveryAdmission::Allowed" not in recovery_admission:
        raise ContractError("tracked platform changed: recovery admission must allow complete endpoints")
    for forbidden in ("RecoveryEvidence", "PersistBacking", "RecoveryNotProven",
                      "PersistNotVerified", "BoardNotAdmitted"):
        if forbidden in recovery_admission:
            raise ContractError(
                f"tracked platform changed: recovery admission must not depend on {forbidden}"
            )

    # Receiver admission on Yunlian must evaluate real conditions and produce
    # all four denial reasons, plus the allowed path.
    arm = _extract_yunlian_match_arm(prod["platform"], "decide_receiver_admission")
    for token in (
        "ReceiverAdmission::Denied(ReceiverDenial::CarplayIoIncomplete)",
        "ReceiverAdmission::Denied(ReceiverDenial::BoardNotAdmitted)",
        "ReceiverAdmission::Denied(ReceiverDenial::RecoveryNotProven)",
        "ReceiverAdmission::Denied(ReceiverDenial::PersistNotVerified)",
        "ReceiverAdmission::Allowed",
        "conditions.board_identity_verified",
        "conditions.receiver_endpoints_present",
        "conditions.recovery.is_proven()",
        "persist_backing.is_verified_flash()",
    ):
        if token not in arm:
            raise ContractError(
                f"tracked platform changed: receiver admission missing {token!r}"
            )

    # Every non-CarPlay flow branch must attempt recovery USB; lock the reason
    # list to the host-tested state machine.
    flow_prod = prod["flow"]
    for reason in ("ExplicitRecoveryTarget", "ConfigDisabled", "ConfigCorrupt",
                   "AdmissionDenied(", "GphoneLoadFailed", "CatplayStartFailed",
                   "CatplayExited", "RadioFailed"):
        if reason not in flow_prod:
            raise ContractError(f"tracked boot flow changed: missing diagnostics reason {reason!r}")
    if flow_prod.count("bring_up_recovery(actions") < 6:
        raise ContractError("tracked boot flow changed: fallback recovery calls missing")
    for forbidden in (
        "rx_packets", "RECOVERY_LEASE_PATH", "udhcpd.recov.leases", "host_talk_observed",
        "DIAGNOSTIC_WINDOW", "DiagnosticProbe", "diagnostic_probe", "RecoveryStartKind",
        "start_contact_listener", "ip -6 addr replace",
    ):
        if forbidden in prod["flow"] or forbidden in prod["boot"]:
            raise ContractError(
                f"tracked boot changed: boot diagnostic window/probe artifact {forbidden!r} must be absent"
            )

    return {
        "status": "OFFLINE_BLOCKED_NOT_LIVE_READY",
        "hardware_action_authorized": False,
        "healthy_boot_rtc_clear_implemented": False,
        "rom_fel_externally_verified": False,
        "watchdog_health_coupled": False,
        "recovery_udc_verified": False,
        "boot_open_timeout_positive": False,
        "blocking_facts": (
            "U-Boot GP2+16s WDT guard and healthy userspace RTC GP2 clear are source-implemented; live reset-to-FEL timing/retention is hardware-unverified",
            "existing watchdog.run_forked feeds indefinitely without critical-service heartbeat",
            "Linux CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED is unset so early userspace hang relies on the 16s watchdog; live timing still unmeasured",
            "V851SE receiver admission now depends on probed UDC/role-switch/MFi/configfs conditions; live g_iphone/recovery UDC behavior still pending hardware proof",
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
