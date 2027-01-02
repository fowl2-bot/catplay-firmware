"""Offline wiring contracts for live WebUI telemetry (#1108).

No device, flash, network listener, dashboard asset edit or catplay repo edit.
Native Rust tests in carlinkit-otalib remain authoritative for HTTP behavior;
this file pins the boot/init wiring and fail-closed source boundaries.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from v851se_webui_contract import OfflineServerContract  # noqa: E402

OTALIB = ROOT / "meta-carlinkit/recipes-bsp/carlinkit-otalib"
BOOT = OTALIB / "src/boot"
WEB = OTALIB / "src/web"
ASSETS = WEB / "assets"
CATPLAY_INIT = ROOT / "meta-catplay/recipes-apps/files/catplay.sh"
OVERLAY_INIT_C = ROOT / "meta-carplay/recipes-core/c2a-overlay-init/c2a-overlay-init.c"
OVERLAY_INIT_SH = ROOT / "meta-carplay/recipes-core/c2a-overlay-init/c2a-overlay-init.sh"
GAPS_DOC = ROOT / "docs/agents/v851se/merge/ISSUE-1108-LIVE-DASHBOARD-TELEMETRY-2026-12-29.md"
HOST = "192.168.50.2:8080"


def encode(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def request(method: str, path: str) -> bytes:
    return (f"{method} {path} HTTP/1.1\r\nHost: {HOST}\r\n\r\n").encode()


def status() -> dict:
    return {
        "schema_version": 1,
        "captured_at": "2026-12-29T00:00:00Z",
        "source": {"availability": "available", "last_transition_at": None},
        "revisions": {"engine": "v851se", "firmware": None},
        "links": {"car_usb": "connected", "phone_session": "unknown",
                  "bluetooth": "unknown", "wifi": "unknown"},
        "displays": {"main": "unknown", "alternate": "unsupported",
                     "negotiated": {"width_px": None, "height_px": None,
                                    "max_fps": None, "dpi": None}},
        "platform": {"board_id": "v851se", "soc": "Allwinner-V851S",
                     "radio": None, "ram_bytes": 67108864},
        "acceptance": {"target_artifacts_verified": True,
                       "root_medium_verified": False, "recovery_verified": None},
        "last_error": {"code": None, "origin": None},
    }


class LiveDashboardWiringTests(unittest.TestCase):
    def test_init_script_prepares_private_snapshot_dir_and_explicit_opt_in(self):
        script = CATPLAY_INIT.read_text()
        subprocess.run(["sh", "-n", str(CATPLAY_INIT)], check=True)
        self.assertIn("snapshot_dir=/run/catplay", script)
        self.assertIn('mkdir -p "$snapshot_dir"', script)
        self.assertIn('chmod 0700 "$snapshot_dir"', script)
        self.assertIn('chown 0:0 "$snapshot_dir"', script)
        self.assertIn("CATPLAY_PRIVATE_SNAPSHOT_EXPORT=1", script)
        self.assertIn("unset CATPLAY_PRIVATE_SNAPSHOT_EXPORT", script)
        self.assertIn("continuing without telemetry export", script)
        self.assertIn("exec $catplay_bin", script)
        self.assertNotIn("0777", script)
        self.assertNotIn("chmod 0755", script)

    def test_failed_snapshot_prep_clears_inherited_export_env(self):
        script = CATPLAY_INIT.read_text()
        prefix = script.split('case "$1" in', 1)[0]
        with tempfile.TemporaryDirectory(prefix="v851se-snapshot-prep-", dir="/tmp") as tmp:
            tmp = Path(tmp)
            target = tmp / "target"
            target.mkdir()
            snap = tmp / "catplay"
            snap.symlink_to(target, target_is_directory=True)
            log = tmp / "catplay.log"
            prefix = prefix.replace('. /etc/init.d/functions\n', '')
            prefix = prefix.replace("snapshot_dir=/run/catplay", f"snapshot_dir={snap}")
            prefix = prefix.replace("logfile=/var/log/catplay.log", f"logfile={log}")
            probe = prefix + (
                '\nprepare_snapshot_export\n'
                'if [ "${CATPLAY_PRIVATE_SNAPSHOT_EXPORT+x}" = x ]; then '
                'printf "SET:%s" "$CATPLAY_PRIVATE_SNAPSHOT_EXPORT"; '
                'else printf UNSET; fi\n'
            )
            env = dict(os.environ, CATPLAY_PRIVATE_SNAPSHOT_EXPORT="1")
            result = subprocess.run(["/bin/sh", "-c", probe], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout, "UNSET")
            self.assertIn("is a symlink; continuing without telemetry export", log.read_text())
            self.assertEqual(snap.lstat().st_mode & 0o777, 0o777)

    def test_boot_creates_private_dir_before_runtime_start(self):
        boot = (BOOT / "catplay/catplay_boot.rs").read_text()
        for token in (
            'const PRIVATE_SNAPSHOT_DIR: &str = "/run/catplay";',
            'c"/run/catplay"',
            "libc::O_NOFOLLOW",
            "libc::fchmod(fd, 0o700)",
            "libc::fchown(fd, 0, 0)",
            '("CATPLAY_PRIVATE_SNAPSHOT_EXPORT", "1")',
            "continuing without telemetry export",
        ):
            with self.subTest(token=token):
                self.assertIn(token, boot)
        self.assertLess(
            boot.index("prepare_private_snapshot_dir()"),
            boot.index("/etc/init.d/catplay start"),
        )

    def test_web_server_is_ap_bound_and_starts_after_radio_ap(self):
        boot = (BOOT / "boot_ultra.rs").read_text()
        flow = (BOOT / "boot_flow.rs").read_text()
        radio = (BOOT / "boot_radio.rs").read_text()
        self.assertIn("WebServer::new_local_diagnostics(WEB_PORT)", boot)
        self.assertNotIn("WebServer::new(WEB_PORT)", boot)
        self.assertLess(
            boot.index("let outcome = Self::run_yunlian_boot_flow("),
            boot.index("Self::start_web_best_effort();"),
        )
        self.assertLess(
            flow.index("if let Err(err) = actions.start_radio()"),
            flow.index("BootFlowOutcome::CarPlayRunning"),
        )
        self.assertIn('setup_ap_addresses("wlan0", "192.168.50.2/24"', radio)
        self.assertLess(radio.index("Self::setup_wlan()"), radio.index("Udhcpd::start(UdhcpdMode::Wlan)"))

    def test_html_csp_allows_blob_album_art_only(self):
        web = (WEB / "mod.rs").read_text()
        html = (ASSETS / "admin.html").read_text()
        header = (
            "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; "
            "connect-src 'self'; img-src blob:; form-action 'none'; base-uri 'none'; "
            "frame-ancestors 'none'"
        )
        meta = (
            "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; "
            "connect-src 'self'; img-src blob:; form-action 'none'; base-uri 'none'"
        )
        header_csp = re.search(r'let csp = if resp\.is_html \{\s*"([^"]+)"', web)
        self.assertIsNotNone(header_csp)
        meta_csp = re.search(
            r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', html
        )
        self.assertIsNotNone(meta_csp)
        self.assertEqual(header_csp.group(1), header)
        self.assertEqual(meta_csp.group(1), meta)
        for text in (header_csp.group(1), meta_csp.group(1)):
            self.assertIn("img-src blob:", text)
            self.assertNotIn("img-src 'none'", text)
            self.assertNotIn("img-src data:", text)
            self.assertNotIn("img-src *", text)

    def test_firmware_update_panel_routes_stay_gated(self):
        web = (WEB / "mod.rs").read_text()
        ota = (WEB / "ota.rs").read_text()
        for token in (
            'const UPDATE_PATH: &str = "/api/v1/firmware/update";',
            'const STATUS_PATH: &str = "/api/v1/firmware/update/status";',
            'const REBOOT_PATH: &str = "/api/v1/firmware/reboot";',
        ):
            with self.subTest(token=token):
                self.assertIn(token, ota)
        for token in (
            "let is_firmware_update = req.path == ota::UPDATE_PATH;",
            "let is_firmware_reboot = req.path == ota::REBOOT_PATH;",
            '"/api/v1/firmware/update/status"',
            'b"{\\"error\\":\\"ota_disabled\\"}"',
            "Err(ReadError::OtaDisabled) =>",
        ):
            with self.subTest(token=token):
                self.assertIn(token, web)

    def test_rootfs_run_is_tmpfs_before_runtime_prepares_directory(self):
        c_init = OVERLAY_INIT_C.read_text()
        sh_init = OVERLAY_INIT_SH.read_text()
        self.assertIn('mount("tmpfs", "/run", "tmpfs"', c_init)
        self.assertIn("mount -t tmpfs tmpfs /run", sh_init)

    def test_context_wires_snapshots_phone_session_health_and_real_udc_only(self):
        web = (WEB / "mod.rs").read_text()
        tools = (WEB / "tools.rs").read_text()
        deep = (WEB / "tools/deep.rs").read_text()
        for token in (
            "ip: [192, 168, 50, 2]",
            'snapshot_dir: c"/run/catplay"',
            "expected_uid: 0",
            "usb_udc_dir: tools::resolve_production_udc_dir()",
            "snapshot_dir: Some(config.snapshot_dir)",
            "usb_udc_dir: config.usb_udc_dir",
            "phone_session_only: true",
            "phone_identifiers_enabled: config.live_sources",
            'let is_identifiers = req.path == "/api/v1/phones/identifiers";',
            "platform_radio: Some(crate::Radio::detect())",
            "headunit_json: None",
            "wifi_json: None",
            "firmware_json: None",
            "actions: self.actions.as_mut()",
            "actions_enabled: true",
        ):
            with self.subTest(token=token):
                self.assertIn(token, web)
        for token in (
            'c"/sys/class/udc"',
            'c"musb-hdrc.2.auto"',
            'b"/sys/devices/"',
            "libc::O_NOFOLLOW",
            "resolve_production_udc_dir",
        ):
            with self.subTest(token=token):
                self.assertTrue(token in deep or token in tools, token)
        # Phone identifiers are disclosed only with live producers wired; the
        # route keeps its confirmed same-origin POST gate and /select stays 403.
        self.assertNotIn("phone_identifiers_enabled: true", web)
        for token in (
            'req.action_header != Some("1")',
            "v.confirm",
            'c"phone-identifiers-v1.json"',
            'req.path=="/api/v1/phones/select"',
        ):
            with self.subTest(token=token):
                self.assertIn(token, deep)
        # fallback_available: only from the server-owned background FIT scanner
        # (production listener only); the web thread never runs the full read.
        fit = (WEB / "tools/fit_check.rs").read_text()
        recipe = (WEB.parents[1] / "carlinkit-otalib_git.bb").read_text()
        self.assertIn("fallback_scanner: self.fallback_scanner.as_mut()", web)
        self.assertIn("diagnostics.filter(|d| d.live_sources)\n                .map(|_| tools::FallbackScanner::new())", web)
        self.assertIn("scanner.and_then(|s| s.lookup(now_ms, number, size))", deep)
        self.assertNotIn("verify_mtd_slot", deep)
        for token in ("libc::fork()", "libc::WNOHANG", "pub(super) const RECHECK_MS: u64 = 300_000;",
                      "fn verify_mtd_slot("):
            with self.subTest(token=token):
                self.assertIn(token, fit)
        self.assertIn("file://src/web/tools/fit_check.rs", recipe)

    def test_fresh_private_status_snapshot_returns_200_and_fail_closed_cases_503(self):
        now = datetime(2026, 12, 29, 0, 0, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory(prefix="v851se-live-wiring-", dir="/tmp") as tmp:
            directory = Path(tmp) / "catplay"
            directory.mkdir(mode=0o700)
            current = status()
            current["captured_at"] = now.isoformat().replace("+00:00", "Z")
            snapshot = directory / "status-v1.json"
            snapshot.write_bytes(encode(current))
            snapshot.chmod(0o600)
            os.utime(snapshot, (now.timestamp(), now.timestamp()))
            server = OfflineServerContract(
                directory, os.getuid(), "192.168.50.2:8080",
                "http://192.168.50.2:8080", {},
            )
            ok = server.handle(request("GET", "/api/v1/status"), now)
            self.assertEqual(ok.status, 200)
            self.assertNotIn(str(directory).encode(), ok.body)
            directory.chmod(0o755)
            denied = server.handle(request("GET", "/api/v1/status"), now)
            self.assertEqual(denied.status, 503)
            self.assertNotIn(str(directory).encode(), denied.body)

    def test_unsynced_epoch_clock_is_accepted_honestly(self):
        deep = (WEB / "tools/deep.rs").read_text()
        mod = WEB.joinpath("mod.rs").read_text()
        self.assertIn("(1970..=2200)", deep)
        self.assertIn("1970..=2200", deep)
        self.assertIn("fn http_date", mod)
        self.assertIn("Date: {d}", mod)
        self.assertIn("Date: ", mod)

    def test_unavailable_producer_gaps_are_documented_not_fabricated(self):
        self.assertTrue(GAPS_DOC.is_file())
        doc = GAPS_DOC.read_text()
        for endpoint in (
            "/api/v1/diagnostics/headunit", "/api/v1/diagnostics/audio",
            "/api/v1/diagnostics/audio/pipeline", "/api/v1/diagnostics/health",
            "/api/v1/phones", "/api/v1/diagnostics/usb",
            "/api/v1/diagnostics/wifi", "/api/v1/firmware",
            "/api/v1/diagnostics/recovery", "/api/v1/diagnostics/system",
            "/api/v1/actions",
        ):
            with self.subTest(endpoint=endpoint):
                self.assertIn(endpoint, doc)


if __name__ == "__main__":
    unittest.main()
