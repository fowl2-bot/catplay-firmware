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
        self.assertIn("let _ = Self::teardown_configfs(actions);", prod)
        cleanup = prod.split("fn cleanup_failed_switch", 1)[1].split("fn remove_g_iphone", 1)[0]
        self.assertIn("Self::stop_recovery_udhcpd(actions);", cleanup)
        self.assertIn("Self::teardown_configfs(actions)", cleanup)
        self.assertGreaterEqual(prod.count("Self::cleanup_failed_switch("), 5)
        # Restore-CarPlay rollback path is deleted (supervisor retries or resets).
        self.assertNotIn("restore_carplay", prod)
        self.assertNotIn("IPHONE_CREATE_PATH", prod)
        self.assertNotIn("/etc/init.d/catplay start", prod)
        # Uses the /24 recovery network and stops only recovery DHCP (never AP DHCP).
        self.assertIn("ip addr replace 192.168.51.2/24", prod)
        self.assertIn("udhcpd /tmp/udhcpd.recov.conf", prod)
        self.assertNotIn("killall udhcpd", prod)
        self.assertIn("Self::remove_g_iphone(actions)", prod)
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
        self.assertIn("Self::start_supervisor_best_effort(&boot)", boot)
        self.assertIn("SystemUtil::fork_guard_checked()", boot)
        self.assertIn("pub fn perform_runtime_recovery", boot)
        rec = boot.split("fn attempt_recovery_once_locked", 1)[1].split(
            "fn attempt_recovery_once(", 1
        )[0]
        self.assertIn("Self::set_diagnostics_active(true);", rec)
        self.assertIn("Self::start_recovery_if_admitted(boot)", rec)
        self.assertIn("Self::restart_diagnostics_dropbear_locked()", rec)
        self.assertIn("Self::teardown_failed_recovery()", rec)
        teardown = boot.split("fn teardown_failed_recovery()", 1)[1].split(
            "fn attempt_recovery_once_locked", 1
        )[0]
        self.assertIn("Self::stop_dropbear_locked()", teardown)
        self.assertIn("RecoveryGadget::teardown_recovery_best_effort()", teardown)
        self.assertIn("Self::set_diagnostics_active(false)", teardown)
        lock_wrapped = boot.split("fn attempt_recovery_once(", 1)[1].split(
            "pub fn perform_runtime_recovery", 1
        )[0]
        self.assertIn("Self::acquire_transition_lock()", lock_wrapped)
        self.assertIn("Self::attempt_recovery_once_locked(boot)", lock_wrapped)
        self.assertNotIn("monitor_carplay_health", boot)
        self.assertNotIn("spawn_recovery_retry_worker", boot)
        self.assertNotIn("request_guarded_reboot", boot)
        self.assertNotIn("perform_runtime_switch", boot)
        gadget_arm = main.split('"gadget" => {', 1)[1].split('"ultraboot"', 1)[0]
        self.assertIn("BootUltra::perform_runtime_recovery(&boot)", gadget_arm)
        self.assertNotIn("RecoveryGadget::start_best_effort_with_admission", gadget_arm)

    def test_supervisor_owns_watchdog_and_recovery_requires_listening_ssh(self):
        boot = (BOOT / "boot_ultra.rs").read_text()
        watchdog = (OTALIB / "src/watchdog.rs").read_text()
        main = (OTALIB / "src/main.rs").read_text()
        self.assertIn("pub struct SupervisorState", watchdog)
        self.assertIn("const SUPERVISION_GRACE_MS: u64 = 120_000;", watchdog)
        self.assertIn("pub fn step(&mut self, now_ms: u64, healthy: bool)", watchdog)
        self.assertIn("SupervisorAction::AttemptRecovery", watchdog)
        self.assertIn("SupervisorAction::StopFeeding", watchdog)
        self.assertIn("pub fn spawn_child<F>", watchdog)
        self.assertIn("F: FnOnce(&Watchdog) -> core::convert::Infallible", watchdog)
        self.assertIn("match child_main(&self) {}", watchdog)
        self.assertIn("match Self::run_supervisor(wd, boot) {}", boot)
        # Hard reset path: nowayout configured, never magic-close, keep fd open.
        defconfig = (ROOT / "meta-sunxi/recipes-kernel/linux-sunxi/files/v851s_defconfig").read_text()
        self.assertIn("CONFIG_WATCHDOG_NOWAYOUT=y", defconfig)
        self.assertIn("# CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED is not set", defconfig)
        self.assertNotIn('write(b"V")', watchdog)
        self.assertIn(r'write(b"\0")', watchdog)
        self.assertIn("fd kept open, no magic close", boot)
        # Single health definition + recovery verification includes real listener.
        health = boot.split("fn recovery_verified() -> bool", 1)[1].split(
            "fn start_supervisor_best_effort", 1
        )[0]
        for token in (
            "Self::diagnostics_active()",
            "Self::recovery_gadget_ready()",
            "Self::dropbear_ready_for_iface(iface.as_str())",
            "Self::catplay_process_alive() && Self::hostapd_process_alive()",
        ):
            self.assertIn(token, health)
        self.assertIn("fn port_22_listening_by_pid_in(proc_root: &str, pid: libc::pid_t) -> bool", boot)
        self.assertIn("fn dropbear_ready_for_iface(iface: &str) -> bool", boot)
        self.assertIn("fn dropbear_ready_in(proc_root: &str, pidfile: &str, iface: &str) -> bool", boot)
        self.assertIn("/net/tcp6", boot)
        self.assertIn("SystemUtil::proc_net_listen_inodes_file", boot)
        self.assertIn("SystemUtil::proc_dir_owns_socket_inodes", boot)
        self.assertIn("SystemUtil::proc_count_comm(\"/proc\", \"dropbear\")", boot)
        self.assertIn("SystemUtil::proc_signal_comm(\"/proc\", \"dropbear\"", boot)
        self.assertNotIn("count != 1", boot)
        self.assertIn("SystemUtil::proc_cmdline_is_dropbear", boot)
        self.assertIn("SystemUtil::proc_cmdline_is_catplay", boot)
        self.assertIn("SystemUtil::proc_cmdline_is_hostapd", boot)
        self.assertNotIn("ps | grep hostapd", boot)
        self.assertNotIn("kill(pid, 0)", boot)
        self.assertIn("RecoveryGadget::teardown_recovery_best_effort()", boot)
        self.assertIn("Self::set_diagnostics_active(false)", boot)
        # Watchdog O_CLOEXEC + fail-closed monotonic clock.
        self.assertIn("WATCHDOG_OPEN_FLAGS: libc::c_int = libc::O_WRONLY | libc::O_CLOEXEC", watchdog)
        self.assertIn("pub(crate) fn monotonic_ms() -> Option<u64>", watchdog)
        self.assertIn("let Some(start) = monotonic_ms() else", boot)
        self.assertIn("let Some(now) = monotonic_ms() else", boot)
        self.assertIn("Self::stop_feeding_forever(recovery_child.take())", boot)
        # Dropbear retry worst-case stays under the 120s supervision bound.
        self.assertIn("const DROPBEAR_START_ATTEMPTS: usize = 2;", boot)
        self.assertIn("const DROPBEAR_START_TIMEOUT: Duration = Duration::from_secs(12);", boot)
        self.assertIn("recovery_start_plus_dropbear_retry_worst_case_fits_supervision_grace", boot)
        self.assertIn("dropbear_ready_accepts_session_children_and_rejects_other_listener", boot)
        self.assertIn("MAX_G_IPHONE_START_DELAY_SECS: u64 = 30", (BOOT / "boot_flow.rs").read_text())
        self.assertIn("clamp_g_iphone_start_delay", boot)
        self.assertIn("gphone_delay_is_clamped_well_below_supervision_grace", (BOOT / "boot_flow.rs").read_text())
        # Dropbear start retries bounded and requires listening, not just PID.
        start = boot.split("fn start_dropbear_mode_locked", 1)[1].split(
            "fn start_dropbear_wifi_locked", 1
        )[0]
        self.assertIn("for _ in 0..DROPBEAR_START_ATTEMPTS {", start)
        self.assertIn("Self::wait_dropbear_ready(iface)", start)
        self.assertIn("Self::stop_dropbear_locked()?;", start)
        self.assertIn("run_shell_with_env_timeout", start)
        self.assertIn("DROPBEAR_START_TIMEOUT", start)
        self.assertIn("fn wait_dropbear_ready", boot)
        # Deleted supervision machinery: no ready marker/guard/retry worker/restore.
        for forbidden in (
            "BOOT_READY_PATH",
            "mark_boot_ready",
            "RECOVERY_REBOOT_GUARD",
            "recovery_reboot_guard",
            "spawn_recovery_retry_worker",
            "request_guarded_reboot",
            "restore_carplay_after_recovery_failure",
        ):
            self.assertNotIn(forbidden, boot)
            self.assertNotIn(forbidden, main)
        self.assertNotIn("BOOT_READY_PATH", watchdog)
        # Patch carries required QA header and init passes explicit pidfile.
        patch = (DROPBEAR_DIR / "0001-dropbear-fail-closed-interface-bind.patch").read_text()
        self.assertIn("Upstream-Status: Inappropriate", patch)
        self.assertIn('-P "$PIDFILE"', (DROPBEAR_DIR / "v851se-init").read_text())

    def test_single_transition_lock_and_atomic_key_policy(self):
        boot = (BOOT / "boot_ultra.rs").read_text()
        dropbear = (DROPBEAR_DIR / "v851se-init").read_text()
        catplay = (ROOT / "meta-catplay/recipes-apps/files/catplay.sh").read_text()
        self.assertIn('const TRANSITION_LOCK_PATH: &str = "/tmp/carlinkit_ssh_recovery.lock";', boot)
        lock = boot.split("fn acquire_transition_lock", 1)[1].split("fn spawn_recovery_attempt_child", 1)[0]
        self.assertIn("libc::flock(fd.raw_fd(), libc::LOCK_EX)", lock)
        self.assertIn("libc::O_CLOEXEC", lock)
        # Public transitions take the same lock; Wi-Fi rechecks diagnostics inside.
        for fn in ("start_dropbear_wifi", "restart_diagnostics_dropbear"):
            body = boot.split(f"pub fn {fn}()", 1)[1].split("\n    }", 1)[0]
            self.assertIn("Self::acquire_transition_lock()", body)
        apply = boot.split("pub fn apply_ssh_setting", 1)[1].split("pub(crate) fn recovery_blocks_persisted_config_write", 1)[0]
        self.assertIn("Self::acquire_transition_lock()", apply)
        wifi = boot.split("fn start_dropbear_wifi_locked", 1)[1].split("pub fn start_dropbear_wifi", 1)[0]
        self.assertGreaterEqual(wifi.count("Self::diagnostics_active()"), 2)
        self.assertIn("Self::stop_dropbear_locked()?", wifi)
        start_mode = boot.split("fn start_dropbear_mode_locked", 1)[1].split(
            "fn start_dropbear_wifi_locked", 1
        )[0]
        self.assertGreaterEqual(start_mode.count("Self::diagnostics_active()"), 2)
        # Atomic diagnostic host key: ed25519 temp + verify + rename, no truncate-in-place.
        self.assertIn('tmp="${key}.tmp.$$"', dropbear)
        self.assertIn('dropbearkey -t ed25519 -f "$tmp"', dropbear)
        self.assertIn('dropbearkey -y -f "$tmp"', dropbear)
        self.assertIn('mv -f "$tmp" "$key"', dropbear)
        self.assertIn('rm -f "$tmp"', dropbear)
        self.assertIn('rm -f "${tmp}.pub"', dropbear)
        self.assertIn('rm -f "${key}.tmp."*', dropbear)
        # Slow-boot diagnostics decision is serialized and never clears verified recovery.
        reconcile = boot.split("fn apply_boot_flow_diagnostics(", 1)[1].split(
            "pub fn diagnostics_active", 1
        )[0]
        self.assertIn("Self::acquire_transition_lock()", reconcile)
        self.assertIn("Self::recovery_verified()", boot)
        self.assertLess(
            reconcile.index("Self::acquire_transition_lock()"),
            reconcile.index("Self::set_diagnostics_active(active)"),
        )
        self.assertIn("boot_flow_diagnostics_action(carplay, true)", boot)
        self.assertIn("boot_early_diagnostics_reconcile_is_locked_and_preserves_verified_recovery", boot)
        # Catplay pidfile belongs to the actual binary, not /bin/sh -c.
        self.assertIn('exec $catplay_bin', catplay)
        # Recovery boot writes are not falsely acknowledged as persisted.
        web = (WEB / "mod.rs").read_text()
        self.assertIn("BootUltra::persisted_config_write_rejected(req.method, req.path)", web)
        self.assertIn("not_persisted_in_recovery", web)
        self.assertIn('"409 Conflict"', web)
        self.assertIn("fn recovery_blocks_persisted_config_write", boot)
        # #1114: every persisted device switch is rejected in recovery boot.
        blocked = boot.split("fn recovery_blocks_persisted_config_write", 1)[1].split("\n    }\n", 1)[0]
        for key in (
            "ssh_enabled",
            "unify_device_names",
            "native_dashboard",
            "force_avc",
            "pause_auto_connect",
            "audio_codec_profile",
            "audio_fallback",
            "audio_buffer_ms",
            "music_low_latency",
            "music_low_latency_target_ms",
            "music_adaptive_queue",
            "allow_phone_identifiers",
            "allow_log_export",
            "allow_quick_actions",
        ):
            self.assertIn(f'"/prop/{key}"', blocked)
        self.assertIn('method == "PUT"', blocked)
        self.assertIn("recovery_boot", blocked)
        self.assertIn("fn start_recovery_serialized", boot)
        self.assertIn("BootUltra::start_recovery_serialized(self.boot)", boot)
        self.assertNotIn("BootUltra::start_recovery_if_admitted(self.boot)", boot)

    def test_audio_switches_bounds_and_negotiation_endpoint(self):
        props = (OTALIB / "props.tsv").read_text()
        for row in (
            "audio_codec_profile\tenum\tauto,pcm_only,aac_eld\tauto",
            "audio_fallback\tbool\t-\ttrue",
            "audio_buffer_ms\tint\t20:250\t32",
            "music_low_latency\tbool\t-\tfalse",
            "music_low_latency_target_ms\tint\t20:2000\t150",
            "music_adaptive_queue\tbool\t-\tfalse",
        ):
            self.assertIn(f"\n{row}\n", props)
        web = (WEB / "mod.rs").read_text()
        self.assertIn('"/api/v1/diagnostics/audio/negotiation"', web)
        deep = (WEB / "tools/deep.rs").read_text()
        self.assertIn("const NEGOTIATION_LIMIT: usize = 8192;", deep)
        self.assertIn('NEGOTIATION_PATH=>c"audio-negotiation-v1.json"', deep)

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
        self.assertIn("pub fn fork_guard_checked", system)
        self.assertIn("pub fn fork_guard()", system)
        self.assertIn("spawn_panic_recovery_helper", main)
        self.assertIn("exec_panic_recovery_helper", main)
        self.assertIn("C2A_PANIC_RECOVERY", main)
        self.assertIn('c"/usr/bin/carlinkit_otalib"', main)
        self.assertIn('c"gadget"', main)
        self.assertIn("PANIC_RECOVERY_ATTEMPTED", main)
        self.assertNotIn("BOOT_READY_PATH", main)
        self.assertIn("libc::SYS_reboot", main)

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
        self.assertIn("ssh_enabled\tbool\t-\ttrue", props_tsv)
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
        self.assertIn("WebServer::new_local_diagnostics(WEB_PORT)", boot)
        self.assertGreaterEqual(boot.count("Self::start_web_best_effort();"), 1)
        self.assertIn("SshMode::from_state(false, Self::persisted_ssh_enabled())", boot)
        self.assertIn("fn persisted_ssh_enabled()", boot)
        self.assertIn("pub(crate) fn ssh_enabled_from_value(value: Option<&str>) -> bool", boot)
        self.assertIn('value != Some("false")', boot)
        self.assertIn("let enabled = crate::boot::BootUltra::ssh_enabled_from_value(self.props.get(\"ssh_enabled\"));", web)
        self.assertIn("pub fn apply_ssh_setting(enabled: bool)", boot)
        self.assertIn("SshMode::Wifi", boot)
        self.assertIn("SshMode::Diagnostics", boot)
        self.assertIn("WIFI_SSH_IFACE: &str = \"wlan0\"", boot)
        self.assertIn("refusing unbound Dropbear", boot)

        active = active_lines(dropbear)
        self.assertNotIn("usb0", active)
        self.assertIn('SSH_IFACE="wlan0"', active)
        self.assertIn('-B -l "$SSH_IFACE"', active)
        self.assertNotIn("DROPBEAR_EXTRA_ARGS", active)
        self.assertIn("C2A_SSH_OWNER", active)
        self.assertIn("C2A_SSH_MODE", active)
        self.assertIn("start refused", active)
        self.assertIn("restart refused", active)
        self.assertIn("if [ -n \"$SSH_IFACE\" ] && ! check_key; then", active)
        self.assertNotIn("check_key || exit 1", active)
        self.assertIn("/tmp/dropbear_diag_host_key", active)
        self.assertIn("C2A_DIAGNOSTICS_IFACE", active)
        self.assertIn("0001-dropbear-fail-closed-interface-bind.patch", dropbear_bb)
        self.assertIn('INITSCRIPT_PACKAGES:v851se-yunlian = ""', dropbear_bb)
        self.assertIn("SO_BINDTODEVICE", patch)
        self.assertIn("close(sock);", patch)
        self.assertIn("continue;", patch)
        # WebUI writes with a foreign Origin are rejected; missing Origin stays
        # allowed for local tooling, matching the Python contract oracle.
        self.assertIn("fn origin_matches_local_socket", web)
        self.assertIn("req.method != \"GET\"", web)
        self.assertIn("origin_matches_local_socket(cfd, origin)", web)
        self.assertIn('("C2A_SSH_OWNER", "carlinkit_otalib")', boot)
        self.assertIn('("C2A_SSH_MODE", "diagnostics")', boot)
        self.assertIn('("C2A_SSH_MODE", "wifi")', boot)
        self.assertIn("remove_v851se_dropbear_rc_links", (ROOT / "meta-carplay/classes/c2a-x-ro.bbclass").read_text())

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
