"""ISSUE158 offline boot-health state model, source drift and negative tests."""
import dataclasses
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "v851se_boot_health_contract", ROOT / ".ci/v851se_boot_health_contract.py"
)
assert SPEC and SPEC.loader
import sys
health = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = health
SPEC.loader.exec_module(health)


class BootHealthContractTests(unittest.TestCase):
    def policy(self):
        # Synthetic host simulation only; NOT target production timeout values.
        return health.Policy(boot_deadline_ms=30000, stable_window_ms=4000, freshness_ms=1000)

    def monitor(self):
        return health.BootHealthModel(boot_id="boot-A", started_ms=0, policy=self.policy())

    def sample(self, now, **changes):
        values = dict(boot_id="boot-A", now_ms=now, observed_ms=now,
                      rootfs_mounted=True, supervisor_alive=True,
                      application_ready=True, gadget_ready=True, network_ready=True,
                      watchdog_health_coupled=True, rom_usb_fel_verified=False,
                      rtc_clear_path_verified=False, boot_timing_verified=False)
        values.update(changes)
        return health.Sample(**values)

    def ready(self, monitor, **changes):
        self.assertEqual(monitor.observe(self.sample(1000, **changes)).phase,
                         health.Phase.STABILIZING)
        for t in (1800,2600,3400,4200):
            self.assertEqual(monitor.observe(self.sample(t, **changes)).phase,
                             health.Phase.STABILIZING)
        return monitor.observe(self.sample(5001, **changes))

    def test_real_tracked_sources_report_explicit_live_blockers(self):
        report = health.inspect_current_sources(ROOT)
        self.assertEqual(report["status"], "OFFLINE_BLOCKED_NOT_LIVE_READY")
        self.assertFalse(report["hardware_action_authorized"])
        self.assertGreaterEqual(len(report["blocking_facts"]), 6)
        self.assertTrue(
            any("live g_iphone/recovery" in fact for fact in report["blocking_facts"]),
            report["blocking_facts"],
        )
        self.assertFalse(
            any("recovery_io and carplay_io remain unverified/None" in fact
                for fact in report["blocking_facts"]),
            report["blocking_facts"],
        )
        self.assertTrue(all(not v for key,v in report.items()
                            if key not in ("status", "blocking_facts")))

    def test_no_feed_or_disarm_before_stable_boot(self):
        m=self.monitor()
        for t in (1000, 1800, 2600, 3400, 3900):
            result=m.observe(self.sample(t))
            self.assertFalse(result.feed_candidate)
            self.assertFalse(result.rtc_disarm_candidate)
            self.assertFalse(result.hardware_action_authorized)
        self.assertEqual(m.phase,health.Phase.STABILIZING)

    def test_healthy_continues_feeding_long_after_boot_deadline_only_with_fresh_heartbeats(self):
        m=self.monitor()
        r=self.ready(m)
        self.assertEqual(r.phase,health.Phase.HEALTHY)
        self.assertTrue(r.feed_candidate)
        self.assertFalse(r.rtc_disarm_candidate)
        r=None
        for t in range(5800,50001,800):
            r=m.observe(self.sample(t))
        self.assertEqual(r.phase,health.Phase.HEALTHY)
        self.assertTrue(r.feed_candidate)

    def test_all_health_checks_required_and_consecutive_stabilization_resets(self):
        for gate in ("rootfs_mounted", "supervisor_alive", "application_ready",
                     "gadget_ready", "network_ready", "watchdog_health_coupled"):
            with self.subTest(gate=gate):
                m=self.monitor()
                self.assertEqual(m.observe(self.sample(1000, **{gate:False})).phase,
                                 health.Phase.BOOT_PENDING)
                self.assertEqual(m.observe(self.sample(2000)).phase,health.Phase.STABILIZING)
                for t in (2800, 3600, 4400, 5200):
                    self.assertEqual(m.observe(self.sample(t)).phase,health.Phase.STABILIZING)
                self.assertEqual(m.observe(self.sample(6001)).phase,health.Phase.HEALTHY)

    def test_two_valid_samples_without_continuous_heartbeat_cannot_claim_stability(self):
        m=self.monitor()
        self.assertEqual(m.observe(self.sample(1000)).phase,health.Phase.STABILIZING)
        r=m.observe(self.sample(5001))
        self.assertEqual(r.phase,health.Phase.BOOT_PENDING)
        self.assertFalse(r.feed_candidate)
        self.assertFalse(r.rtc_disarm_candidate)

    def test_healthy_heartbeat_gap_latches_degraded(self):
        m=self.monitor()
        self.ready(m)
        r=m.observe(self.sample(6200))  # > 1000ms since the last report
        self.assertEqual(r.phase,health.Phase.DEGRADED)
        self.assertTrue(r.requires_fresh_boot)
        self.assertFalse(r.feed_candidate)

    def test_stale_heartbeat_does_not_feed_or_disarm(self):
        m=self.monitor()
        self.assertEqual(m.observe(self.sample(1000)).phase,health.Phase.STABILIZING)
        result=m.observe(self.sample(5001,observed_ms=3500))
        self.assertEqual(result.phase,health.Phase.BOOT_PENDING)
        self.assertFalse(result.feed_candidate)
        self.assertFalse(result.rtc_disarm_candidate)

    def test_missing_any_external_proof_blocks_even_hypothetical_rtc_clear(self):
        for omitted in ("rom_usb_fel_verified", "rtc_clear_path_verified", "boot_timing_verified"):
            m=self.monitor()
            evidence={k:True for k in ("rom_usb_fel_verified", "rtc_clear_path_verified", "boot_timing_verified")}
            evidence[omitted]=False
            with self.subTest(omitted=omitted):
                r=self.ready(m,**evidence)
                self.assertTrue(r.feed_candidate)
                self.assertFalse(r.rtc_disarm_candidate)
                self.assertFalse(r.hardware_action_authorized)

    def test_positive_flags_only_yield_host_simulation_candidate_not_actuation(self):
        m=self.monitor()
        all_proof=dict(rom_usb_fel_verified=True,rtc_clear_path_verified=True,
                       boot_timing_verified=True)
        r=self.ready(m,**all_proof)
        self.assertTrue(r.rtc_disarm_candidate)
        self.assertTrue(r.feed_candidate)
        self.assertFalse(r.hardware_action_authorized)
        self.assertIn("hypothetical",r.reason)

    def test_watchdog_liveness_loss_after_healthy_latches_degraded(self):
        m=self.monitor()
        self.ready(m)
        r=m.observe(self.sample(5500,watchdog_health_coupled=False))
        self.assertEqual(r.phase,health.Phase.DEGRADED)
        self.assertFalse(r.feed_candidate)
        self.assertFalse(r.rtc_disarm_candidate)
        self.assertTrue(r.requires_fresh_boot)
        r=m.observe(self.sample(6000))
        self.assertEqual(r.phase,health.Phase.DEGRADED)
        self.assertFalse(r.feed_candidate)

    def test_health_loss_after_proposed_disarm_cannot_promise_recovery_to_fel(self):
        m=self.monitor()
        proof=dict(rom_usb_fel_verified=True,rtc_clear_path_verified=True,boot_timing_verified=True)
        self.assertTrue(self.ready(m,**proof).rtc_disarm_candidate)
        r=m.observe(self.sample(6500,application_ready=False,**proof))
        self.assertEqual(r.phase,health.Phase.DEGRADED)
        self.assertIn("re-arm is unproven",r.reason)
        self.assertFalse(r.rtc_disarm_candidate)
        self.assertTrue(r.requires_fresh_boot)

    def test_missing_boot_readiness_expires_without_autofeeding(self):
        m=self.monitor()
        r=m.observe(self.sample(20000,rootfs_mounted=False))
        self.assertEqual(r.phase,health.Phase.BOOT_PENDING)
        r=m.observe(self.sample(30000,rootfs_mounted=False))
        self.assertEqual(r.phase,health.Phase.EXPIRED)
        self.assertTrue(r.requires_fresh_boot)
        self.assertFalse(m.observe(self.sample(31000)).feed_candidate)

    def test_reject_cross_boot_future_stale_and_nonmonotonic_samples(self):
        for bad in (self.sample(50,boot_id="boot-B"), self.sample(50,observed_ms=51),
                    self.sample(50,observed_ms=-1)):
            with self.subTest(bad=bad),self.assertRaises(health.ContractError):
                self.monitor().observe(bad)
        m=self.monitor()
        m.observe(self.sample(50))
        for t in (50,40):
            with self.subTest(t=t),self.assertRaises(health.ContractError):
                m.observe(self.sample(t))

    def test_bad_timing_policy_is_fail_closed(self):
        for args in ((0,4,1),(100,100,2),(100,-1,1),(100,2,0)):
            with self.subTest(args=args),self.assertRaises(health.ContractError):
                health.Policy(*args)

    def test_each_real_source_guard_detects_unreviewed_safety_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for rel in health.TRACKED_SOURCES.values():
                dest=root/rel
                dest.parent.mkdir(parents=True,exist_ok=True)
                dest.write_bytes((ROOT/rel).read_bytes())
            self.assertEqual(health.inspect_current_sources(root)["status"],
                             "OFFLINE_BLOCKED_NOT_LIVE_READY")
            mutations=(
                ("linux","CONFIG_WATCHDOG_OPEN_TIMEOUT=0"),
                ("watchdog","SystemUtil::sleep(Duration::from_secs(1))"),
                ("boot","Watchdog::start_best_effort();"),
                ("boot","let outcome = Self::run_yunlian_boot_flow("),
                ("boot","udc_state_present(udc)"),
                ("platform","conditions.board_identity_verified"),
                ("platform","if !conditions.recovery.is_proven() {"),
                ("platform","if !persist_backing.is_verified_flash() {"),
                ("platform","boot.recovery_io()"),
                ("flow","pub const DIAGNOSTIC_WINDOW: Duration = Duration::from_secs(5);"),
                ("probe","pub const DIAGNOSTIC_PROBE_PORT: u16 = 19997;"),
                ("flow","bring_up_recovery(actions"),
                ("fel_api","SUNXI_FEL_RTC_MAGIC\t\t0x5aa5a55a"),
                ("fel_flow","sunxi_fel_recover()"),
            )
            for key,anchor in mutations:
                target=root/health.TRACKED_SOURCES[key]
                original=target.read_text()
                self.assertIn(anchor,original)
                count = 1 if key in ("boot", "platform", "flow") else -1
                target.write_text(original.replace(anchor,"UNREVIEWED",count))
                with self.subTest(key=key,anchor=anchor),self.assertRaises(health.ContractError):
                    health.inspect_current_sources(root)
                target.write_text(original)
            # A constant-only recovery evidence probe must fail closed.
            boot_target=root/health.TRACKED_SOURCES["boot"]
            boot_orig=boot_target.read_text()
            boot_target.write_text(
                boot_orig.replace("Self::udc_state_present(udc)", "true", 1)
                .replace("Self::role_switch_present(role_switch)", "true", 1)
                .replace('Self::path_exists("/sys/kernel/config/usb_gadget")', "true", 1)
            )
            with self.subTest(key="boot",anchor="runtime_recovery_evidence=constant"),self.assertRaises(health.ContractError):
                health.inspect_current_sources(root)
            boot_target.write_text(boot_orig)
            # Recovery admission gaining a proof/persist denial must fail closed.
            plat_target=root/health.TRACKED_SOURCES["platform"]
            plat_orig=plat_target.read_text()
            plat_target.write_text(
                plat_orig.replace(
                    "RecoveryAdmission::Allowed { udc, role_switch }",
                    "if !persist_backing.is_verified_flash() { return RecoveryAdmission::Denied(RecoveryDenial::PersistNotVerified); }\n    RecoveryAdmission::Allowed { udc, role_switch }",
                    1,
                )
            )
            with self.subTest(key="platform",anchor="recovery_admission_persist_gate"),self.assertRaises(health.ContractError):
                health.inspect_current_sources(root)
            plat_target.write_text(plat_orig)
            # Removing the receiver allowed path must fail closed.
            plat_target.write_text(
                plat_orig.replace(
                    "ReceiverAdmission::Allowed { udc, mfi_bus, mfi_dev_addr }",
                    "ReceiverAdmission::Denied(ReceiverDenial::BoardNotAdmitted)",
                    1,
                )
            )
            with self.subTest(key="platform",anchor="yunlian_receiver_allowed"),self.assertRaises(health.ContractError):
                health.inspect_current_sources(root)
            plat_target.write_text(plat_orig)

    def test_source_contract_contains_no_mmio_or_live_actuator(self):
        text=(ROOT/'.ci/v851se_boot_health_contract.py').read_text()
        for forbidden in ('/dev/mem','/sys/class/sunxi_dump/write','os.system(',
                          'subprocess.run(', 'subprocess.Popen(', 'ioctl(', 'mmap(', 'ctypes.'):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden,text)


if __name__ == '__main__':
    unittest.main()
