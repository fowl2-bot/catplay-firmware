"""Offline integration checks for #1109 rev2 runtime audio/head-unit patch.

The firmware runtime pin remains the reviewed 8fba0bf4 tree; #1109 rev2 is
applied as recipe patch 0006. Patch 0005 no longer owns the three audio files
that 0006 replaces, avoiding duplicate/conflicting hunks at BitBake do_patch.
"""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
FILES = ROOT / "meta-catplay/recipes-apps/files"
BBAPPEND = ROOT / "meta-catplay/recipes-apps/catplay_git.bbappend"
P5 = FILES / "0005-catplay-991-carready-and-perf.patch"
P6 = FILES / "0006-catplay-1109-audio-fallback-heartbeat.patch"
P7 = FILES / "0007-catplay-1108-system-v1-exporter.patch"
P8 = FILES / "0008-catplay-1116-audio-negotiation-v2.patch"
P9 = FILES / "0009-catplay-1110-ui-pairing-oem-icon.patch"
P13 = FILES / "0013-catplay-1116-audio-knobs-and-diag.patch"
P14 = FILES / "0014-catplay-1142-pr977-and-music-low-latency.patch"
P15 = FILES / "0015-catplay-1147-phone-controls.patch"
P16 = FILES / "0016-catplay-1147-charcoal-ui-logo.patch"
LOGO = FILES / "catplay-1147-logo.png"
P17 = FILES / "0017-catplay-1151-adaptive-music-queue.patch"
P18 = FILES / "0018-catplay-1151-music-adaptive-queue-switch.patch"
P19 = FILES / "0019-catplay-1157-native-session-home.patch"
P20 = FILES / "0020-catplay-1157-native-pairing-screen.patch"
P21 = FILES / "0021-catplay-1156-native-phone-picker.patch"
P22 = FILES / "0022-catplay-1156-dismissible-setup-guidance.patch"
P23 = FILES / "0023-catplay-1156-single-session-home.patch"
P24 = FILES / "0024-catplay-1165-idle-clip-preview.patch"
P25 = FILES / "0025-catplay-1165-headunit-inventory.patch"
P26 = FILES / "0026-catplay-1199-audio-recorder-atomic.patch"
P27 = FILES / "0027-catplay-1203-mips-atomic-counters.patch"
P28 = FILES / "0028-catplay-1179-bt-metrics.patch"
P29 = FILES / "0029-catplay-1183-bt-metrics-wiring.patch"
P30 = FILES / "0030-catplay-1190-kernel-bt-bond-snapshot.patch"
P31 = FILES / "0031-catplay-1222-geely-ex5-accept-start-session.patch"
P32 = FILES / "0032-catplay-mips32-ring-buffer-and-server-wireless-atomics.patch"
P33 = FILES / "0033-catplay-async-client-trace-redaction.patch"


class RuntimeAudioIntegrationTests(unittest.TestCase):
    def test_patch_0005_no_longer_contains_1109_owned_audio_hunks(self):
        body = P5.read_text()
        for path in (
            "c2a/catplay_c2a/src/proxy_rpc/audio_info.rs",
            "carplay/catplay_carplay/src/carplay_rx/sink/audio_defaults.rs",
            "catplay_c2a__proxy_rpc__audio_info__tests__mhi2q_210_81_uses_48k_for_media_and_16k_for_alt_audio.snap",
        ):
            with self.subTest(path=path):
                self.assertNotIn(f"diff --git a/{path}", body)
                self.assertNotIn(f"+++ b/{path}", body)
        self.assertIn("0006-catplay-1109-audio-fallback-heartbeat.patch", body)

    def test_patch_0006_carries_audio_fallback_diagnostics_and_heartbeat(self):
        body = P6.read_text()
        for token in (
            "c2a/catplay_c2a/src/proxy_rpc/audio_info.rs",
            "c2a/catplay_c2a/src/proxy_rpc/audio_negotiation.rs",
            "c2a/catplay_c2a/src/status.rs",
            "carplay/catplay_carplay/src/carplay_rx/sink/receiver.rs",
            "FALLBACK_PCM",
            "preferred_car_pcm",
            "active_headunit_heartbeat_refreshes_observation_time",
            "+                headunit.car_observed_at = now;",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        self.assertNotIn("diff --git a/docs/", body)

    def test_recipe_applies_0006_after_0005(self):
        text = BBAPPEND.read_text()
        self.assertIn('file://0005-catplay-991-carready-and-perf.patch', text)
        self.assertIn('file://0006-catplay-1109-audio-fallback-heartbeat.patch', text)
        self.assertLess(
            text.index("file://0005-catplay-991-carready-and-perf.patch"),
            text.index("file://0006-catplay-1109-audio-fallback-heartbeat.patch"),
        )

    def test_recipe_patches_declare_yocto_upstream_status(self):
        for patch in sorted(FILES.glob("00[0-9][0-9]-*.patch")):
            with self.subTest(patch=patch.name):
                self.assertRegex(
                    patch.read_text(),
                    r"(?m)^Upstream-Status: (Pending|Inappropriate .+)$",
                )

    def test_patch_0007_carries_system_v1_exporter(self):
        body = P7.read_text()
        for token in (
            "c2a/catplay_c2a/src/status_export.rs",
            "SYSTEM_FILENAME",
            "MAX_SYSTEM_BYTES: usize = 2048",
            "pub struct SystemFileExporter",
            "crate::system_diagnostics::collect()",
            "system-v1.json",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        self.assertNotIn("diff --git a/docs/", body)

    def test_recipe_applies_0007_after_0006(self):
        text = BBAPPEND.read_text()
        self.assertIn('file://0006-catplay-1109-audio-fallback-heartbeat.patch', text)
        self.assertIn('file://0007-catplay-1108-system-v1-exporter.patch', text)
        self.assertLess(
            text.index("file://0006-catplay-1109-audio-fallback-heartbeat.patch"),
            text.index("file://0007-catplay-1108-system-v1-exporter.patch"),
        )

    def test_patch_0008_negotiates_realtime_audio_in_the_carplay_crate(self):
        body = P8.read_text()
        for token in (
            "carplay/catplay_carplay/src/audio/audio_negotiation.rs",
            "c2a/catplay_c2a/src/proxy_rpc/audio_info.rs",
            "fn negotiate_proxy_audio",
            "fn compressed_for_pcm",
            "AudioFormat::AAC_ELD_48000_STEREO",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)

    def test_patch_0013_carries_audio_switches_and_negotiation_snapshot(self):
        body = P13.read_text()
        for token in (
            "c2a/catplay_c2a/src/device_switches.rs",
            "audio_codec_profile",
            "audio_fallback",
            "audio_buffer_ms",
            "audio-negotiation-v1.json",
            "MAX_AUDIO_NEGOTIATION_BYTES: usize = 8192",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)

    def test_recipe_applies_0013_after_0012(self):
        text = BBAPPEND.read_text()
        self.assertLess(
            text.index("file://0012-catplay-1114-runtime-switches.patch"),
            text.index("file://0013-catplay-1116-audio-knobs-and-diag.patch"),
        )

    def test_patch_0014_carries_pr977_and_opt_in_music_trim(self):
        body = P14.read_text()
        for token in (
            "carplay/catplay_carplay/src/rtsp_session/exchange_log.rs",
            "c2a/catplay_c2a/src/ui/native_dashboard/hid.rs",
            "carplay/catplay_carplay/src/audio/backlog_trim.rs",
            "fn pause_recorder(&mut self) -> u64",
            "music_low_latency_target_ms",
            "DEFAULT_MUSIC_LOW_LATENCY_TARGET_MS",
            "trimmed_samples",
            "fn backlog_trim_is_music_only",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        # Scratch-only test dependency must never ship.
        self.assertNotIn("libdbus-sys", body)
        self.assertNotIn("diff --git a/c2a/catplay_c2a/Cargo.toml", body)

    def test_recipe_applies_0014_after_0013(self):
        text = BBAPPEND.read_text()
        self.assertLess(
            text.index("file://0013-catplay-1116-audio-knobs-and-diag.patch"),
            text.index("file://0014-catplay-1142-pr977-and-music-low-latency.patch"),
        )

    def test_patch_0015_carries_phone_controls_without_new_actions(self):
        body = P15.read_text()
        for token in (
            "carplay/catplay_carplay/src/phone_control.rs",
            "c2a/catplay_c2a/src/phone_control.rs",
            "carplay/catplay_carplay/src/phone_priority.rs",
            "disconnect_phone",
            "forget_phone",
            "resume_phone_connections",
            "set_phone_priority",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        self.assertNotIn("GIT binary patch", body)
        self.assertNotIn("diff --git a/c2a/catplay_c2a/src/ui/", body)
        self.assertNotIn("diff --git a/meta-", body)

    def test_patch_0016_is_text_only_ui_polish(self):
        body = P16.read_text()
        self.assertIn("diff --git a/c2a/catplay_c2a/src/ui/ui_state.rs", body)
        self.assertIn('include_bytes!("../../assets/logo.png")', body)
        self.assertNotIn("GIT binary patch", body)
        self.assertNotIn("Cargo.lock", body)

    def test_logo_is_shipped_as_separate_file_and_installed_after_patch(self):
        import hashlib
        self.assertEqual(
            hashlib.sha256(LOGO.read_bytes()).hexdigest(),
            "ffd08c5ef5ca461bc8116436231bddcba4ffde6e7e142c255b2c6e908a4fdae7",
        )
        text = BBAPPEND.read_text()
        self.assertIn('file://catplay-1147-logo.png', text)
        self.assertIn("python do_patch:append:v851se()", text)
        self.assertIn("logo.jpg", text)

    def test_recipe_applies_0015_0016_in_order_after_0014(self):
        text = BBAPPEND.read_text()
        order = [text.index(f"file://{n}") for n in (
            "0014-catplay-1142-pr977-and-music-low-latency.patch",
            "0015-catplay-1147-phone-controls.patch",
            "0016-catplay-1147-charcoal-ui-logo.patch",
        )]
        self.assertEqual(order, sorted(order))

    def test_patch_0017_carries_1146_adaptive_queue_and_ramp(self):
        body = P17.read_text()
        for token in (
            "carplay/catplay_carplay/src/audio/backlog_trim.rs",
            "carplay/catplay_carplay/src/rtp/record/rtp_recorder.rs",
            "carplay/catplay_carplay/src/rtp/record/rtp_session_tx.rs",
            "carplay/catplay_carplay/src/rtp/record/rtp_tx_pacer.rs",
            "CATPLAY_MUSIC_ADAPTIVE_QUEUE",
            "pub struct AdaptiveBounds",
            "fn lateness",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        self.assertNotIn("GIT binary patch", body)
        self.assertNotIn("Cargo.", body)
        self.assertNotIn("diff --git a/meta-", body)

    def test_patch_0018_wires_persisted_switch_without_touching_voice_or_fixed(self):
        body = P18.read_text()
        self.assertEqual(body.count("\ndiff --git "), 1)
        self.assertIn("diff --git a/c2a/catplay_c2a/src/device_switches.rs", body)
        for token in (
            "pub music_adaptive_queue: bool",
            "music_adaptive_queue: false,",
            '"music_adaptive_queue" =>',
            "BacklogTrim::with_adaptive",
            "BacklogTrim::DEFAULT_ADAPTIVE_MIN",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        self.assertNotIn("audio_proxy.rs", body)

    def test_recipe_applies_0017_0018_in_order_after_0016(self):
        text = BBAPPEND.read_text()
        order = [text.index(f"file://{n}") for n in (
            "0016-catplay-1147-charcoal-ui-logo.patch",
            "0017-catplay-1151-adaptive-music-queue.patch",
            "0018-catplay-1151-music-adaptive-queue-switch.patch",
        )]
        self.assertEqual(order, sorted(order))

    def _assert_text_only_ui_patch(self, body):
        self.assertIn("Upstream-Status: Pending", body)
        self.assertNotIn("GIT binary patch", body)
        self.assertNotIn("Cargo.", body)
        self.assertNotIn("diff --git a/meta-", body)
        self.assertNotIn("phone_control", body)
        self.assertNotIn("audio_proxy", body)
        self.assertNotIn("carplay/catplay_carplay/", body)

    def test_patch_0019_carries_1153_native_session_home(self):
        body = P19.read_text()
        for token in (
            "c2a/catplay_c2a/src/proxy_rpc/car_manager.rs",
            "c2a/catplay_c2a/src/ui/native_dashboard/controller.rs",
            "enter_session_home",
            "SessionAction",
            "dashboard_env_forced = true",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        self._assert_text_only_ui_patch(body)

    def test_patch_0020_carries_1154_native_pairing_screen(self):
        body = P20.read_text()
        for token in (
            "c2a/catplay_c2a/src/proxy_rpc/overlay_default.rs",
            "pairing_code_valid",
            "car_confirms",
            "NativePairingSetup",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        self._assert_text_only_ui_patch(body)

    def test_recipe_applies_0019_0020_in_order_after_0018(self):
        text = BBAPPEND.read_text()
        order = [text.index(f"file://{n}") for n in (
            "0018-catplay-1151-music-adaptive-queue-switch.patch",
            "0019-catplay-1157-native-session-home.patch",
            "0020-catplay-1157-native-pairing-screen.patch",
        )]
        self.assertEqual(order, sorted(order))
        self.assertLess(order[-1], text.index("do_patch:append:v851se()"))

    def test_patch_0021_carries_1155_phone_picker(self):
        body = P21.read_text()
        for token in (
            "c2a/catplay_c2a/src/phone_picker.rs",
            "c2a/catplay_c2a/src/ui/native_dashboard/phones.rs",
            "catplay_carplay_rx_gadget/src/server_wireless.rs",
            "release_orphan_phone_contact",
            "overlay.apply_dashboard_preference(dashboard_wanted);",
            "overlay.set_phone_bridge(",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        # The picker drives phone control in-process; the file IPC contract the
        # WebUI uses lives under carplay/ and is not changed.
        for token in ("GIT binary patch", "Cargo.", "diff --git a/meta-", "audio_proxy", "diff --git a/carplay/"):
            with self.subTest(token=token):
                self.assertNotIn(token, body)

    def test_patches_0022_0023_carry_setup_dismissal_and_single_home(self):
        for patch, tokens in (
            (P22, ("Back to CatPlay", "setup_input")),
            (P23, ("Resume CarPlay", "Back to car", "Connections", "Diagnostics", "About")),
        ):
            body = patch.read_text()
            for token in tokens:
                with self.subTest(patch=patch.name, token=token):
                    self.assertIn(token, body)
            self._assert_text_only_ui_patch(body)

    def test_recipe_applies_0021_to_0023_in_order_after_0020(self):
        text = BBAPPEND.read_text()
        order = [text.index(f"file://{p.name}") for p in (P20, P21, P22, P23)]
        self.assertEqual(order, sorted(order))
        self.assertLess(order[-1], text.index("do_patch:append:v851se()"))

    def test_patches_0024_0025_carry_idle_preview_and_inventory(self):
        for patch, tokens in (
            (P24, ("c2a/catplay_c2a/src/airplay/idle_clip.rs", "CATPLAY_IDLE_CLIPS_DIR",
                   "dashboard_env_forced && !d.is_empty()")),
            (P25, ("c2a/catplay_c2a/src/headunit_inventory.rs", "record_in_background",
                   "MAX_ENTRIES: usize = 10;", "MAX_ENTRY_BYTES: usize = 64 * 1024;")),
        ):
            body = patch.read_text()
            for token in tokens + ("Upstream-Status: Pending",):
                with self.subTest(patch=patch.name, token=token):
                    self.assertIn(token, body)
            self.assertNotIn("GIT binary patch", body)
            self.assertNotIn("diff --git a/meta-", body)

    def test_recipe_applies_0024_0025_in_order_after_0023(self):
        text = BBAPPEND.read_text()
        order = [text.index(f"file://{p.name}") for p in (P23, P24, P25)]
        self.assertEqual(order, sorted(order))
        self.assertLess(order[-1], text.index("do_patch:append:v851se()"))

    def test_patches_0026_0027_carry_mips32_atomic_fixes(self):
        for patch, tokens in (
            (P26, (
                "carplay/catplay_carplay/src/audio/api_tx.rs",
                "trimmed_samples: Arc<Mutex<u64>>",
                "trimmed.wrapping_add(samples as u64)",
                "trimmed_samples_accumulates_and_wraps_like_atomic_fetch_add",
            )),
            (P27, (
                "c2a/catplay_c2a/src/status_export.rs",
                "static TEMP_COUNTER: Mutex<u64>",
                "catplay_carplay_rx_gadget/src/host_ncm_linux.rs",
                "usb/catplay_iap2_usb_host/src/phone_gadget_driver.rs",
                "wrapping_add(1)",
            )),
        ):
            body = patch.read_text()
            for token in tokens + ("Upstream-Status: Pending",):
                with self.subTest(patch=patch.name, token=token):
                    self.assertIn(token, body)
            self.assertNotIn("GIT binary patch", body)
            self.assertNotIn("diff --git a/meta-", body)

    def test_patches_0028_0029_carry_bt_metrics_and_wiring(self):
        for patch, tokens in (
            (P28, (
                "bluetooth/catplay_bt/src/metrics.rs",
                "pub struct BtMetrics",
                "pub struct BtMetricsSnapshot",
                "serde = { version = \"1.0\", features = [\"derive\"] }",
                "pub fn backend_metrics",
            )),
            (P29, (
                "bluetooth/catplay_bt/src/bluez_manager.rs",
                "bluetooth/catplay_bt/src/kernel/controller.rs",
                "backend_metrics(backend)",
                "record_connect_without_latency",
                "assert_eq!(backend_metrics(BluetoothBackend::Kernel).snapshot(), kernel_before);",
            )),
        ):
            body = patch.read_text()
            for token in tokens + ("Upstream-Status: Pending",):
                with self.subTest(patch=patch.name, token=token):
                    self.assertIn(token, body)
            self.assertNotIn("GIT binary patch", body)
            self.assertNotIn("diff --git a/meta-", body)

    def test_patch_0030_carries_kernel_bond_snapshot_and_forget(self):
        body = P30.read_text()
        for token in (
            "bluetooth/catplay_bt/src/kernel/controller.rs",
            "struct BondSnapshot(Arc<RwLock<BTreeSet<[u8; 6]>>>);",
            "pub(crate) async fn paired_devices_with_backend(",
            "Command::Forget(peer, reply)",
            "kernel_bond_listing_without_owner_fails_closed",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        self.assertNotIn("GIT binary patch", body)
        self.assertNotIn("diff --git a/meta-", body)

    def test_patch_0031_carries_geely_ex5_start_session_acceptance(self):
        body = P31.read_text()
        for token in (
            "catplay_carplay_tx_gadget/src/carplay_client_session.rs",
            "catplay_carplay_tx_gadget/src/client.rs",
            "CATPLAY_IAP2_REJECT_START_SESSION",
            "StartSessionPolicy",
            "AcceptAndIgnore",
            "CarPlayClientSession::from_env()",
            "Ignoring accessory CarPlayStartSession",
            "geely_ex5_identification_accepted_and_start_session_ignored",
            "E245EU",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        self.assertNotIn("GIT binary patch", body)
        self.assertNotIn("diff --git a/meta-", body)

    def test_patch_0031_redacts_packet_logs_to_id_and_length(self):
        body = P31.read_text()
        added = "\n".join(
            line[1:]
            for line in body.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        for token in (
            "/// Redacted packet log summary: message ID and payload length only, never payload bytes.",
            "fn packet_log_summary(packet: &dyn CsmPacket) -> String",
            'format!("id=0x{id:04x} bytes={bytes}")',
            'format!("unknown bytes={bytes}")',
            '"-> Incoming packet @ {:?}: {}"',
            "packet_log_summary(&*packet)",
            '"<- Outgoing packet @ {:?}: {}"',
            "packet_log_summary(packet.as_csm())",
            '"Ignoring accessory CarPlayStartSession (0x{:04x}, {} bytes); CatPlay continues its NCM/AirPlay bootstrap"',
            "(&*packet).measure()",
            'debug!("Got Wi-Fi configuration details (redacted)");',
        ):
            with self.subTest(token=token):
                self.assertIn(token, added)
        for forbidden in (
            '"-> Incoming packet @ {:?}: {:?}"',
            '"<- Outgoing packet @ {:?}: {:?}"',
            "{packet:?}",
            "{cpss:?}",
            "Got Wi-Fi details: {awci:?}",
            'debug!("Got modern CarPlay handshake:',
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, added)

    def test_patch_0032_carries_mips32_ring_buffer_and_wireless_atomics(self):
        body = P32.read_text()
        for token in (
            "carplay/catplay_ring/src/ring_buffer.rs",
            "catplay_carplay_rx_gadget/src/server_wireless.rs",
            "overflow_events: Mutex<u64>",
            "underflow_events: Mutex<u64>",
            "saturating_add(1)",
            "static COUNTER: Mutex<u64>",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        ring, wireless = body.split(
            "diff --git a/catplay_carplay_rx_gadget/src/server_wireless.rs", 1
        )
        self.assertIn("saturating_add(1)", ring)
        self.assertNotIn("wrapping_add(1)", ring)
        self.assertNotIn("Counters wrap at `u64::MAX`", ring)
        self.assertIn("wrapping_add(1)", wireless)
        self.assertNotIn("GIT binary patch", body)
        self.assertNotIn("diff --git a/meta-", body)

    def test_patch_0033_redacts_async_client_trace_payloads(self):
        body = P33.read_text()
        added = "\n".join(
            line[1:]
            for line in body.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        self.assertIn(
            "diff --git a/async/catplay_iap2_client/src/tokio/async_client.rs "
            "b/async/catplay_iap2_client/src/tokio/async_client.rs",
            body,
        )
        for token in (
            "fn private_packet_id(packet: &dyn CsmPacket) -> Option<u16>",
            "CarPlayStartSession::PACKET_ID",
            "AccessoryWiFiConfigurationInformation::PACKET_ID",
            'debug!("Writing private CSM id=0x{id:04x} bytes={}", d.len());',
            'debug!("Received private CSM id=0x{id:04x} bytes={}", value.len());',
            'trace!("Forwarding link packet from link handler: -> {}", link_packet_summary(&packet));',
            "incoming_and_outgoing_carplay_start_session_never_log_payload_bytes",
        ):
            with self.subTest(token=token):
                self.assertIn(token, added)
        self.assertIn("Upstream-Status: Pending", body)
        self.assertNotIn("GIT binary patch", body)
        self.assertNotIn("diff --git a/meta-", body)
        self.assertLess(
            added.index("if let Some(id) = private_packet_id(pkt.as_ref())"),
            added.index('trace!("Received CSM bytes: {value:?}")'),
        )

    def test_recipe_applies_0033_after_0032(self):
        text = BBAPPEND.read_text()
        order = [text.index(f"file://{p.name}") for p in (P32, P33)]
        self.assertEqual(order, sorted(order))
        self.assertLess(order[-1], text.index("do_patch:append:v851se()"))

    def test_recipe_applies_0026_to_0030_in_order_after_0025(self):
        text = BBAPPEND.read_text()
        order = [text.index(f"file://{p.name}") for p in (P25, P26, P27, P28, P29, P30)]
        self.assertEqual(order, sorted(order))
        self.assertLess(order[-1], text.index("do_patch:append:v851se()"))

    def test_recipe_applies_0031_and_0032_in_order_after_0030(self):
        text = BBAPPEND.read_text()
        order = [text.index(f"file://{p.name}") for p in (P30, P31, P32)]
        self.assertEqual(order, sorted(order))
        self.assertLess(order[-1], text.index("do_patch:append:v851se()"))

    def test_recipe_applies_0008_after_0007(self):
        text = BBAPPEND.read_text()
        self.assertIn('file://0007-catplay-1108-system-v1-exporter.patch', text)
        self.assertIn('file://0008-catplay-1116-audio-negotiation-v2.patch', text)
        self.assertLess(
            text.index("file://0007-catplay-1108-system-v1-exporter.patch"),
            text.index("file://0008-catplay-1116-audio-negotiation-v2.patch"),
        )


    def test_patch_0009_wraps_pairing_prompt_and_supplies_oem_icons(self):
        body = P9.read_text()
        for token in (
            "c2a/catplay_c2a/src/ui/ui_state.rs",
            "c2a/catplay_fb/src/renderer.rs",
            "c2a/catplay_c2a/src/proxy_rpc/car_manager.rs",
            "TEXT_MAX_SCREEN_FRACTION",
            "fn pairing_ops",
            "Press any key to pair:",
            "CATPLAY_OEM_ICON_PNG",
            "oem_icons: vec![catplay_oem_icon()]",
            "oem_icon: Some(PlistByteArray::from(CATPLAY_OEM_ICON_PNG.to_vec()))",
            "catplay_oem_icon_is_a_valid_104px_png",
            "modern_oem_icons_use_camelcase_wire_fields",
            "pairing_prompt_wraps_and_stays_on_screen",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)

    def test_recipe_applies_0009_after_0008(self):
        text = BBAPPEND.read_text()
        self.assertIn('file://0008-catplay-1116-audio-negotiation-v2.patch', text)
        self.assertIn('file://0009-catplay-1110-ui-pairing-oem-icon.patch', text)
        self.assertLess(
            text.index("file://0008-catplay-1116-audio-negotiation-v2.patch"),
            text.index("file://0009-catplay-1110-ui-pairing-oem-icon.patch"),
        )


if __name__ == "__main__":
    unittest.main()
