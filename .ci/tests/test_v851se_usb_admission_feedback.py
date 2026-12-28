"""Offline contracts for the V851SE deliberate-probe and diagnostics login path (#991)."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
OTALIB = ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib"
BOOT = OTALIB / "src/boot"
TOOL = ROOT / "tools/v851se-diag-probe"


class UsbAdmissionFeedbackContracts(unittest.TestCase):
    def test_device_and_host_tool_share_magic_port_ipv6_and_host_mac(self):
        probe = (BOOT / "diagnostic_probe.rs").read_text()
        tool = (TOOL / "src/main.rs").read_text()
        self.assertIn('DIAGNOSTIC_PROBE_PORT: u16 = 19997', probe)
        self.assertIn('b"CARLINKIT-DIAG-PROBE-V1\\n"', probe)
        self.assertIn('DIAGNOSTIC_PROBE_IPV6: &str = "fe80::2"', probe)
        self.assertIn('DEFAULT_PORT: u16 = 19997', tool)
        self.assertIn('b"CARLINKIT-DIAG-PROBE-V1\\n"', tool)
        self.assertIn('DEFAULT_TARGET: &str = "fe80::2"', tool)
        self.assertIn('DEFAULT_HOST_MAC: &str = "02:00:00:00:00:01"', tool)
        # The host tool must actually wait for the NCM interface and repeat.
        self.assertIn("wait_for_interface", tool)
        self.assertIn("send_to(DIAGNOSTIC_PROBE_MAGIC", tool)
        self.assertIn("--interval-ms", tool)

    def test_boot_window_counts_only_deliberate_magic_not_automatic_traffic(self):
        flow = (BOOT / "boot_flow.rs").read_text()
        probe = (BOOT / "diagnostic_probe.rs").read_text()
        boot = (BOOT / "boot_ultra.rs").read_text()
        for old in ("rx_packets", "RECOVERY_LEASE_PATH", "udhcpd.recov.leases", "host_talk_observed"):
            self.assertNotIn(old, flow)
            self.assertNotIn(old, boot)
        self.assertIn("pub const DIAGNOSTIC_WINDOW: Duration = Duration::from_secs(5);", flow)
        self.assertIn("DIAGNOSTIC_WINDOW_POLLS", flow)
        self.assertIn("start_contact_listener", flow)
        self.assertIn("stop_contact_listener", flow)
        self.assertIn("DiagnosticProbeListener::open()", boot)
        self.assertIn("DiagnosticProbeListener::recv_magic", boot)
        self.assertIn("payload == DIAGNOSTIC_PROBE_MAGIC", probe)
        # Device configures IPv6 link-local and disables DAD for the window address.
        gadget = (BOOT / "recovery_gadget.rs").read_text()
        self.assertIn("ip -6 addr replace", gadget)
        self.assertIn("accept_dad", gadget)
        self.assertIn("ip -6 addr flush", gadget)

    def test_diagnostics_path_reaches_usb_only_ssh_login(self):
        boot = (BOOT / "boot_ultra.rs").read_text()
        main = (OTALIB / "src/main.rs").read_text()
        dropbear = (ROOT / "meta-carplay/recipes-core/dropbear/v851se-init").read_text()
        # PID1 child still runs boot_late after boot_early returns in diagnostics.
        self.assertIn("BootUltra::boot_early();", main)
        self.assertIn("BootUltra::boot_late();", main)
        self.assertIn("C2A_DIAGNOSTICS", boot)
        self.assertIn('run_shell_with_env(', boot)
        self.assertIn("diagnostics_active()", boot)
        # Diagnostics Dropbear binds only usb0, permits the image root/blank
        # password path, and only uses a tmpfs host key when identity is absent.
        self.assertIn('DROPBEAR_EXTRA_ARGS="-B -l $DIAG_IFACE"', dropbear)
        self.assertIn("C2A_DIAGNOSTICS_IFACE", dropbear)
        self.assertIn("C2A_DIAGNOSTICS", dropbear)
        self.assertIn("diagnostic_gadget_iface()", boot)
        self.assertIn("/tmp/dropbear_diag_host_key", dropbear)
        self.assertIn('DROPBEAR_EXTRA_ARGS="-w"', dropbear)
        # Normal path still requires enrolled persistent identity.
        self.assertEqual(dropbear.count("check_key || exit 1"), 2)

    def test_unbound_udc_enodev_is_tolerated_only_on_udc_unbind(self):
        system = (OTALIB / "src/system_util.rs").read_text()
        gadget = (BOOT / "recovery_gadget.rs").read_text()
        harness = (ROOT / "tools/v851se-usb-ram-test/src/device.rs").read_text()
        self.assertIn("errno == libc::ENOENT || errno == libc::ENODEV", system)
        self.assertIn("write_udc_unbind", system)
        self.assertIn("SystemUtil::write_udc_unbind(path)", gadget)
        self.assertIn("udc_unbind_error_is_already_unbound", harness)
        self.assertIn("err.raw_os_error() == Some(19)", harness)
        # Ordinary write helper stays strict (no ENODEV tolerance).
        ordinary = system.split("pub fn write_file_if_exists", 1)[1].split(
            "Self::write_all_to_fd", 1
        )[0]
        self.assertNotIn("ENODEV", ordinary)
        self.assertIn("SmallFd::open_writeonly_if_exists(path)", ordinary)

    def test_production_recovery_ram_entrypoint_is_guarded_and_built(self):
        cargo = (ROOT / "tools/v851se-usb-ram-test/Cargo.toml").read_text()
        entry = (ROOT / "tools/v851se-usb-ram-test/src/bin/test_production_recovery.rs").read_text()
        self.assertIn('name = "test-production-recovery"', cargo)
        self.assertIn("carlinkit_otalib", cargo)
        self.assertIn("RecoveryGadget::start_with_admission(", entry)
        self.assertIn("SystemRecoveryUsbActions", entry)
        self.assertIn("RecoveryAdmission::Allowed", entry)
        self.assertIn("arm_reboot_guard(", entry)
        self.assertLess(
            entry.index("arm_reboot_guard("), entry.index("unbind_catplay_diag(&guard")
        )
        self.assertIn("restore_catplay_diag_and_disarm(", entry)
        self.assertNotIn("guard.disarm(", entry)
        self.assertNotIn("CATPLAY_DIAG_UDC", entry)


if __name__ == "__main__":
    unittest.main()
