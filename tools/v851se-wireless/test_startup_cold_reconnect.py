"""Offline cold-start and saved-phone reconnect contracts for V851SE (#991/#992).

Static packaged-service and Rust boot-source checks only. No radio, network,
device, flash, boot or daemon action is performed or implied. These checks do
not prove WPA association, a real DHCP lease, BlueZ remembered-pairing
reconnect, target BusyBox ``ps`` argv rendering, or regulatory permission;
see docs/V851SE-STARTUP-OFFLINE-PREP.md for the exact coverage and remaining
uncertainty.
"""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
BOOT = ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib/src/boot"


class StartupColdReconnectContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ultra = (BOOT / "boot_ultra.rs").read_text()
        cls.radio = (BOOT / "boot_radio.rs").read_text()
        cls.dhcp = (BOOT / "udhcpd/udhcpd_boot.rs").read_text()
        cls.dhcp_formatter = (BOOT / "udhcpd/udhcpd_formatter.rs").read_text()
        cls.persist_config = (BOOT / "persist_config.rs").read_text()
        cls.persist = (BOOT / "boot_persist.rs").read_text()
        cls.busybox = (
            ROOT / "meta-carplay/conf/distro/include/c2a/busybox.conf"
        ).read_text()
        cls.common = (
            ROOT / "meta-carplay/conf/distro/include/c2a/common.conf"
        ).read_text()
        cls.catplay_svc = (
            ROOT / "meta-catplay/recipes-apps/catplay-svc.inc"
        ).read_text()
        cls.catplay_sh = (
            ROOT / "meta-catplay/recipes-apps/files/catplay.sh"
        ).read_text()
        cls.catplay_boot = (BOOT / "catplay/catplay_boot.rs").read_text()
        cls.hostapd_bbappend = (
            ROOT / "meta-carplay/recipes-connectivity/hostapd_%.bbappend"
        ).read_text()
        cls.hostapd_init = (
            ROOT / "meta-carplay/recipes-connectivity/hostapd/init"
        ).read_text()
        cls.overlay_init = (
            ROOT / "meta-carplay/recipes-core/c2a-overlay-init/c2a-overlay-init.sh"
        ).read_text()
        cls.hostapd_templates = (BOOT / "hostapd/hostapd_templates.rs").read_text()

    def test_packaged_startup_is_busybox_sysv_with_radio_services_disabled(self):
        # BusyBox/mdev SysV profile, not a systemd init manager.
        for expected in (
            'INIT_MANAGER = "mdev-busybox"',
            'DISTRO_FEATURES:append = " sysvinit"',
            'VIRTUAL-RUNTIME_init_manager = "busybox"',
        ):
            self.assertIn(expected, self.busybox)
        self.assertNotIn('VIRTUAL-RUNTIME_init_manager = "systemd"', self.busybox)
        for package in ("initscripts", "busybox", "bluez5", "hostapd", "wpa-supplicant"):
            self.assertIn(package, self.common)
        # Radio-dependent services are installed disabled and started by
        # carlinkit_otalib; no packaged unit/init script orders on a DHCP lease.
        self.assertIn('INITSCRIPT_PARAMS = "disable"', self.catplay_svc)
        self.assertIn("${sysconfdir}/init.d/catplay", self.catplay_svc)
        self.assertIn('INITSCRIPT_PARAMS = "disable"', self.hostapd_bbappend)
        for path in (
            self.catplay_svc,
            self.catplay_sh,
            self.hostapd_bbappend,
            self.hostapd_init,
            self.busybox,
            self.common,
        ):
            self.assertNotIn("udhcpd", path)
        # Interface setup precedes udhcpd for the shared AP paths.
        boot_radio = self.radio.split("pub fn boot_radio(", 1)[1].split(
            "pub fn boot_radio_p2p()", 1
        )[0]
        self.assertLess(
            boot_radio.index("Self::setup_wlan()"),
            boot_radio.index("Udhcpd::start(UdhcpdMode::Wlan)"),
        )
        boot_p2p = self.radio.split("pub fn boot_radio_p2p()", 1)[1].split(
            "fn setup_wlan()", 1
        )[0]
        self.assertLess(
            boot_p2p.index("Self::setup_p2p()"),
            boot_p2p.index("Udhcpd::start(UdhcpdMode::P2P)"),
        )

    def test_catplay_service_start_is_manual_and_ordered_after_config(self):
        self.assertIn('"/etc/init.d/catplay start"', self.catplay_boot)
        self.assertLess(
            self.catplay_boot.index('write_file("/etc/catplay/catplay.conf"'),
            self.catplay_boot.index('"/etc/init.d/catplay start"'),
        )
        self.assertIn("catplay_bin=/usr/bin/catplay_c2a", self.catplay_sh)
        self.assertIn("--background", self.catplay_sh)
        self.assertIn('--make-pidfile --pidfile "$pidfile"', self.catplay_sh)
        self.assertIn(
            "--startas /bin/sh -- -c \"${bt_backend_env}${feature_env}${snapshot_export_env}exec $catplay_bin >>'$logfile' 2>&1\"",
            self.catplay_sh,
        )
        self.assertIn("start-stop-daemon -S -x $DAEMON -- $ARGS", self.hostapd_init)

    def test_cold_setup_and_saved_phone_share_one_persist_and_radio_path(self):
        # No separate first-pairing boot branch: both first setup and a
        # saved-phone cold restart load the same /persist/config.txt and run
        # the single BootRadio::boot_radio() path.
        self.assertEqual(self.ultra.count("mount_persist_with_timeout(PERSIST_MOUNT_TIMEOUT)"), 1)
        self.assertEqual(self.ultra.count("PersistConfig::load_with_status()"), 1)
        self.assertEqual(self.ultra.count("mount_persist_overlays()"), 2)
        self.assertEqual(self.ultra.count("BootRadio::boot_radio("), 2)
        self.assertLess(
            self.ultra.index("mount_persist_with_timeout(PERSIST_MOUNT_TIMEOUT)"),
            self.ultra.index("PersistConfig::load_with_status()"),
        )
        self.assertLess(
            self.ultra.index("PersistConfig::load_with_status()"),
            self.ultra.index("BootRadio::boot_radio("),
        )
        self.assertLess(
            self.ultra.index("PersistConfig::load_with_status()"),
            self.ultra.index("CatPlay::start("),
        )
        self.assertIn('const CONFIG_PATH: &str = "/persist/config.txt";', self.persist_config)
        self.assertIn("SmallFd::open_readonly(CONFIG_PATH)", self.persist_config)
        for key in ('"wifi_name"', '"wifi_password"', '"bluetooth_name"'):
            self.assertIn(key, self.persist_config)

    def test_remembered_pairing_requires_verified_flash_and_bluetooth_bind(self):
        self.assertIn(
            "self.backing.is_verified_flash() && self.bluetooth_bind_verified",
            self.persist,
        )
        self.assertIn("verified_for_remembered_pairing", self.ultra)
        self.assertIn("TemporaryTmpfs", self.persist)

    def test_dhcp_config_precedes_bounded_retry_and_lease_is_ephemeral(self):
        # DHCP config is written before any launch attempt; retry/settle bounds
        # are 3 attempts, 250 ms probe settle and 500 ms between-attempt delay.
        self.assertLess(
            self.dhcp.index("SystemUtil::write_file(&path, cfg.as_str())"),
            self.dhcp.index("launch_udhcpd_with_retries("),
        )
        self.assertIn("const UDHCPD_START_ATTEMPTS: usize = 3;", self.dhcp)
        self.assertIn("const UDHCPD_SETTLE_MS: u64 = 250;", self.dhcp)
        self.assertIn("const UDHCPD_RETRY_DELAY_MS: u64 = 500;", self.dhcp)
        self.assertIn("if launch(attempt).is_ok() && alive() {", self.dhcp)
        self.assertIn("if attempt + 1 < attempts {", self.dhcp)
        self.assertIn("ps | grep -F 'udhcpd {}' | grep -v grep", self.dhcp)
        self.assertIn('Err("failed to start udhcpd")', self.dhcp)
        # Lease file lives under /var/lib, which the overlay init places on
        # the tmpfs-backed /run upper layer, not on persistent /persist.
        self.assertIn("lease_file\\t/var/lib/udhcpd.{}.leases\\n", self.dhcp_formatter)
        self.assertNotIn("/persist", self.dhcp_formatter)
        self.assertIn("mount -t tmpfs tmpfs /run", self.overlay_init)
        self.assertIn("upperdir=/run/upper", self.overlay_init)

    def test_failed_radio_or_hostapd_falls_back_to_recovery_usb(self):
        # Non-Yunlian: hostapd only starts while radio_started; failed
        # radio/hostapd sets radio_started=false and recovery runs once through
        # the admission gate. Yunlian: boot_flow brings recovery USB up on
        # every non-CarPlay path, including radio failure and post-start exit.
        self.assertIn("if radio_started", self.ultra)
        self.assertIn("radio_started = false", self.ultra)
        self.assertIn("if !recovery_attempted {", self.ultra)
        self.assertIn("Self::start_recovery_serialized(&boot);", self.ultra)
        self.assertIn("RecoveryGadget::start_with_admission(admission, actions);", self.ultra)
        self.assertIn("SystemRecoveryUsbActions", self.ultra)
        self.assertIn("recovery_attempted = true;", self.ultra)
        self.assertIn("Self::start_supervisor_best_effort(&boot)", self.ultra)
        self.assertIn("Self::restart_diagnostics_dropbear()", self.ultra)
        flow = (BOOT / "boot_flow.rs").read_text()
        self.assertIn("RadioFailed", flow)
        self.assertIn("CatplayExited", flow)
        self.assertIn("return BootFlowOutcome::Diagnostics {", flow)
        # Post-start liveness probe is bounded at 10 s and probes only
        # hostapd/wpa_supplicant, never udhcpd: a daemon that dies after the
        # 250 ms startup settle is not caught by this watchdog.
        self.assertIn("Duration::from_millis(10000)", self.ultra)
        watchdog = self.ultra.split("Duration::from_millis(10000)", 1)[1].split(
            "let _ = recovery_attempted;", 1
        )[0]
        self.assertIn('"ps | grep wpa_supplicant | grep -v grep"', watchdog)
        self.assertIn("Self::hostapd_process_alive()", watchdog)
        self.assertNotIn("udhcpd", watchdog)
        # catplay.sh does not check start-stop-daemon status and always exits
        # 0, so CatPlay start failure is masked for both cold setup and
        # saved-phone reconnect (documented gap; boot_flow now checks liveness).
        self.assertIn("start-stop-daemon --start --quiet", self.catplay_sh)
        self.assertIn('exec $catplay_bin', self.catplay_sh)
        self.assertIn("exit 0", self.catplay_sh.split("esac", 1)[1])

    def test_hostapd_country_preflight_passes_with_operator_au(self):
        # COO/operator country gate cleared (#991 comment 5120, 2026-12-22): AU.
        # PR #878 (rev4, c46992f, merged) makes the regulatory country a single
        # configurable default applied to both AP and P2P templates. Assert the
        # real templates declare AU and the offline preflight passes for a
        # rendered HOSTAPD_ULTRA config. No RF, no hardware, no country guess.
        ap_body = self.hostapd_templates.split("pub const HOSTAPD_ULTRA:", 1)[1].split(
            "pub const HOSTAPD_IMX:", 1
        )[0]
        ap_lines = re.findall(r'^\s*"([^"\\]*)",?\s*$', ap_body, re.MULTILINE)
        self.assertIn("country_code=AU", ap_lines)
        self.assertIn("channel=48", ap_lines)
        p2p_body = self.hostapd_templates.split("pub const P2P_ULTRA:", 1)[1].split(
            "pub fn match_hostapd_template", 1
        )[0]
        p2p_lines = re.findall(r'^\s*"([^"\\]*)",?\s*$', p2p_body, re.MULTILINE)
        self.assertIn("country=AU", p2p_lines)
        rendered = "\n".join(
            "ssid=CarPlay-Test" if line.startswith("ssid=") else
            "wpa_passphrase=private-pair-key" if line.startswith("wpa_passphrase=") else line
            for line in ap_lines
        ) + "\n"
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "hostapd.conf"
            report = Path(temp) / "report.json"
            config.write_text(rendered)
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "tools/v851se-wireless/check_hostapd_policy.py"),
                    "--config", str(config),
                    "--report", str(report),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertTrue(report.exists())


if __name__ == "__main__":
    unittest.main()
