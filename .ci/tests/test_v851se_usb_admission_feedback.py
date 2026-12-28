"""Offline rev/3 contracts for V851SE immediate CarPlay, runtime request 0x99
recovery, bounded waits and open-access WebUI/SSH policy (#991).

Source and host-unit-test contracts only: no hardware, dongle, USB host or
network action is performed or implied.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
OTALIB = ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib"
BOOT = OTALIB / "src/boot"
WEB = OTALIB / "src/web"
TOOL = ROOT / "tools/v851se-diag-probe"
DROPBEAR_DIR = ROOT / "meta-carplay/recipes-core/dropbear"


def active_lines(source: str) -> str:
    return "\n".join(
        line for line in source.splitlines() if not line.lstrip().startswith("#")
    )


class UsbAdmissionFeedbackContracts(unittest.TestCase):
    def test_no_boot_diagnostic_window_probe_or_udp_ipv6_remains(self):
        self.assertFalse((BOOT / "diagnostic_probe.rs").exists())
        flow = (BOOT / "boot_flow.rs").read_text()
        boot = (BOOT / "boot_ultra.rs").read_text()
        gadget = (BOOT / "recovery_gadget.rs").read_text()
        tool = (TOOL / "src/main.rs").read_text()
        for forbidden in (
            "DIAGNOSTIC_WINDOW", "DIAGNOSTIC_PROBE", "DiagnosticProbe",
            "diagnostic_probe", "fe80::2", "19997", "CARLINKIT-DIAG-PROBE",
            "recvfrom", "ip -6 addr replace", "accept_dad", "RecoveryStartKind",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, flow)
                self.assertNotIn(forbidden, boot)
                self.assertNotIn(forbidden, gadget)
                self.assertNotIn(forbidden, tool)
        self.assertIn("pub const CATPLAY_STARTUP_GRACE: Duration = Duration::from_millis(1000);", flow)
        self.assertIn("pub fn run_boot_flow<A: BootFlowActions>(", flow)
        self.assertNotIn("HostContact", flow)
        self.assertGreaterEqual(flow.count("bring_up_recovery(actions"), 8)
        # CarPlay starts immediately in production: no initial window/network
        # wait; only the explicit Recovery target and failure paths call
        # bring_up_recovery, and the only startup wait is the CatPlay grace.
        start = flow.index("pub fn run_boot_flow<A: BootFlowActions>(")
        end = flow.index("#[cfg(test)]", start)
        prod = flow[start:end]
        self.assertIn("actions.wait(CATPLAY_STARTUP_GRACE)", prod)
        self.assertNotIn("Duration::from_secs(5)", prod)
        self.assertNotIn("RecoveryStartKind", prod)
        self.assertNotIn("RecoveryStartKind", boot)
        self.assertNotIn("start_contact_listener", boot)
        self.assertNotIn("stop_contact_listener", boot)

    def test_host_tool_sends_vendor_request_0x99_only(self):
        tool = (TOOL / "src/main.rs").read_text()
        self.assertIn("REQUEST_GADGET: u8 = 0x99", tool)
        self.assertIn("REQUEST_TYPE_VENDOR_HOST_TO_DEVICE_DEVICE: u8 = 0x40", tool)
        self.assertIn("USBDEVFS_CONTROL", tool)
        self.assertIn("length: 0", tool)
        self.assertIn("value: 0", tool)
        self.assertIn("index: 0", tool)
        self.assertIn("/sys/bus/usb/devices", tool)
        for forbidden in ("UdpSocket", "fe80", "CARLINKIT-DIAG-PROBE", "19997", "interval_ms", "send_to"):
            self.assertNotIn(forbidden, tool)
        readme = (TOOL / "README.md").read_text()
        self.assertIn("0x99", readme)
        self.assertIn("no boot window", readme)

    def test_recovery_gadget_runtime_transition_is_ordered_and_fail_closed(self):
        gadget = (BOOT / "recovery_gadget.rs").read_text()
        prod = gadget.split("#[cfg(test)]", 1)[0]
        self.assertIn("IPHONE_REMOVE_PATH", prod)
        self.assertIn("/sys/class/iphone/remove", prod)
        self.assertIn("IPHONE_DEFAULT_PATH", prod)
        self.assertIn("/sys/class/iphone/default", prod)
        self.assertIn("g_iphone removal failed", prod)
        # No rmmod: CONFIG_MODULE_UNLOAD is unset; release via class remove.
        self.assertNotIn("rmmod", prod)
        # Stage configfs before touching g_iphone/CarPlay; move CatPlay binary
        # only after NCM bind+network+udhcpd verified.
        order = [
            "Self::create_ncm_gadget_configfs(actions)",
            "Self::remove_g_iphone(actions)",
            "Self::bind_ncm_gadget(udc, actions)",
            "actions.start_udhcpd(iface.as_str())",
            "mv /usr/bin/catplay_c2a /usr/bin/catplay_c2a.bak",
        ]
        positions = [prod.index(token) for token in order]
        self.assertEqual(positions, sorted(positions), positions)
        self.assertIn("Self::teardown_configfs(actions)?;", prod)
        # Failures roll back partial configfs and never return Verified.
        self.assertGreaterEqual(prod.count("let _ = Self::teardown_configfs(actions);"), 4)
        self.assertIn("g_iphone is still present on this failure path", prod)
        self.assertNotIn("stop_diagnostic_gadget", prod)
        self.assertNotIn("prepare_diagnostic_cleanup", prod)

    def test_runtime_marker_shared_with_continuous_monitor_and_web_toggle(self):
        boot = (BOOT / "boot_ultra.rs").read_text()
        main = (OTALIB / "src/main.rs").read_text()
        self.assertIn('pub const DIAGNOSTICS_MARKER_PATH: &str = "/tmp/carlinkit_diagnostics_active";', boot)
        self.assertIn("DIAGNOSTICS_ACTIVE.store(active", boot)
        self.assertIn("set_marker_at(DIAGNOSTICS_MARKER_PATH, active)", boot)
        self.assertIn("marker_exists_at(DIAGNOSTICS_MARKER_PATH)", boot)
        # Explicit c2a_boot=recovery is routed through run_boot_flow too.
        self.assertIn("if boot.platform == BootPlatform::V851SeYunlian {", boot)
        self.assertNotIn(
            "if boot.platform == BootPlatform::V851SeYunlian && target == BootTarget::CatPlay {",
            boot,
        )
        self.assertIn("Self::monitor_carplay_health(&boot);", boot)
        monitor = boot.split("fn monitor_carplay_health", 1)[1].split("pub fn start_web_best_effort", 1)[0]
        self.assertIn("loop {", monitor)
        self.assertNotIn("for _ in 0..1 ", monitor)
        self.assertLess(
            monitor.index("Self::set_diagnostics_active(true);"),
            monitor.index("let outcome = Self::start_recovery_if_admitted(boot);"),
        )
        self.assertIn("restart_diagnostics_dropbear", monitor)
        gadget_arm = main.split('"gadget" => {', 1)[1].split('"ultraboot"', 1)[0]
        self.assertLess(
            gadget_arm.index("BootUltra::set_diagnostics_active(true);"),
            gadget_arm.index("RecoveryGadget::start_best_effort_with_admission(admission)"),
        )
        self.assertIn("BootUltra::restart_diagnostics_dropbear()", gadget_arm)
        self.assertIn("BootUltra::set_diagnostics_active(false);", gadget_arm)

    def test_bounded_waits_and_panic_or_fork_failure_cannot_skip_recovery(self):
        system = (OTALIB / "src/system_util.rs").read_text()
        persist = (BOOT / "boot_persist.rs").read_text()
        boot = (BOOT / "boot_ultra.rs").read_text()
        main = (OTALIB / "src/main.rs").read_text()
        self.assertIn("pub const DEFAULT_COMMAND_TIMEOUT: Duration = Duration::from_secs(5);", system)
        self.assertIn("pub fn run_shell_timeout(", system)
        self.assertIn("fn wait_child_bounded(", system)
        self.assertIn("libc::SIGKILL", system)
        self.assertIn("run_shell_timeout_bounds_hanging_commands", system)
        self.assertIn("pub const PERSIST_MOUNT_TIMEOUT: Duration = Duration::from_secs(5);", persist)
        self.assertIn("pub fn mount_persist_with_timeout(", persist)
        self.assertIn("bounded_worker_enforces_timeout_and_reaps_child", persist)
        self.assertIn("mount_persist_with_timeout(PERSIST_MOUNT_TIMEOUT)", boot)
        fork_guard = system.split("pub fn fork_guard()", 1)[1].split("pub fn readahead", 1)[0]
        self.assertNotIn("panic!", fork_guard)
        fork = system.split("pub fn fork()", 1)[1].split("pub fn fork_guard()", 1)[0]
        self.assertNotIn("panic!", fork)
        self.assertIn("spawn_panic_recovery_helper", main)
        self.assertIn("C2A_PANIC_RECOVERY", main)
        self.assertIn('c"/usr/bin/carlinkit_otalib"', main)
        self.assertIn('c"gadget"', main)
        self.assertIn("PANIC_RECOVERY_ATTEMPTED", main)

    def test_open_access_webui_persisted_ssh_toggle_and_interface_binding(self):
        cargo = (OTALIB / "Cargo.toml").read_text()
        props_tsv = (OTALIB / "props.tsv").read_text()
        recipe = (OTALIB / "carlinkit-otalib_git.bb").read_text()
        props = (WEB / "props.rs").read_text()
        web = (WEB / "mod.rs").read_text()
        boot = (BOOT / "boot_ultra.rs").read_text()
        dropbear = (DROPBEAR_DIR / "v851se-init").read_text()
        dropbear_bb = (ROOT / "meta-carplay/recipes-core/dropbear_%.bbappend").read_text()
        patch = (DROPBEAR_DIR / "0001-dropbear-fail-closed-interface-bind.patch").read_text()

        self.assertIn("Open-access decision (#991)", cargo)
        self.assertNotIn("never wired to the\n# plaintext manual WebUI listener", cargo)
        self.assertIn("ssh_enabled\tbool\t-\tfalse", props_tsv)
        self.assertIn("file://props.tsv", recipe)
        self.assertIn("${D}${sysconfdir}/carlinkit/props.tsv", recipe)
        self.assertIn('pub const PROP_VALUES_PATH: &str = "/persist/c2a_config/props.tsv";', props)
        self.assertIn('include_str!("../../props.tsv")', props)
        self.assertIn("props: props::PropStore", web)
        self.assertIn("Some(&mut self.props)", web)
        self.assertIn("host_matches_local_socket(cfd, req.host)", web)
        self.assertIn("route_request_with_context(req, None, Some(&mut self.props))", web)
        self.assertIn("crate::boot::BootUltra::apply_ssh_setting(enabled)", web)
        self.assertIn("fn is_plain_text_content_type", web)
        self.assertIn('eq_ignore_ascii_case("charset=utf-8")', web)
        self.assertNotIn("AdminAuthority", web)
        self.assertNotIn("authority.authorizes(req)", web)
        self.assertIn("pub fn start_web_best_effort()", boot)
        self.assertIn("WebServer::new(WEB_PORT)", boot)
        self.assertGreaterEqual(boot.count("Self::start_web_best_effort();"), 2)
        self.assertIn("SshMode::from_state(false, Self::persisted_ssh_enabled())", boot)
        self.assertIn("fn persisted_ssh_enabled()", boot)
        self.assertIn('store.get("ssh_enabled") == Some("true")', boot)
        self.assertIn("pub fn apply_ssh_setting(enabled: bool)", boot)
        self.assertIn("SshMode::Wifi", boot)
        self.assertIn("SshMode::Diagnostics", boot)
        self.assertIn("WIFI_SSH_IFACE: &str = \"wlan0\"", boot)
        self.assertIn("refusing unbound Dropbear", boot)

        active = active_lines(dropbear)
        self.assertNotIn("usb0", active)
        self.assertIn('SSH_IFACE="wlan0"', active)
        self.assertIn('DROPBEAR_EXTRA_ARGS="-B -l $SSH_IFACE"', active)
        self.assertIn("if ! check_key; then", active)
        self.assertNotIn("check_key || exit 1", active)
        self.assertIn("/tmp/dropbear_diag_host_key", active)
        self.assertIn("C2A_DIAGNOSTICS_IFACE", active)
        self.assertIn("0001-dropbear-fail-closed-interface-bind.patch", dropbear_bb)
        self.assertIn("SO_BINDTODEVICE", patch)
        self.assertIn("close(sock);", patch)
        self.assertIn("continue;", patch)

    def test_unbound_udc_enodev_is_tolerated_only_on_udc_unbind(self):
        system = (OTALIB / "src/system_util.rs").read_text()
        gadget = (BOOT / "recovery_gadget.rs").read_text()
        harness = (ROOT / "tools/v851se-usb-ram-test/src/device.rs").read_text()
        self.assertIn("errno == libc::ENOENT || errno == libc::ENODEV", system)
        self.assertIn("write_udc_unbind", system)
        self.assertIn("SystemUtil::write_udc_unbind(path)", gadget)
        self.assertIn("udc_unbind_error_is_already_unbound", harness)
        self.assertIn("err.raw_os_error() == Some(19)", harness)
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
