"""Offline contracts for the CatPlay 98846868 runtime repin and firmware patches.

The reviewed runtime pin is CatPlay main 988468683e19135777148e67b98831ed22000a0f.
Upstreamed recipe patches were dropped; only firmware-only patches remain and
must apply in order on top of that pin.
"""
from pathlib import Path
import json
import unittest

ROOT = Path(__file__).resolve().parents[2]
FILES = ROOT / "meta-catplay/recipes-apps/files"
BBAPPEND = ROOT / "meta-catplay/recipes-apps/catplay_git.bbappend"
PIN = ROOT / "meta-catplay/recipes-apps/reviewed-source-pin.json"

P1 = FILES / "0001-mfi-slot-stable-atomic.patch"
P2 = FILES / "0002-c2a-feature-forwarding-and-codec-selector.patch"
P3 = FILES / "0003-catplay-opus-v5te-neon-gate.patch"
P4 = FILES / "0004-catplay-raster-neon-target-abi.patch"
P5 = FILES / "0005-catplay-991-carready-and-perf.patch"
P8 = FILES / "0008-catplay-1116-audio-negotiation-v2.patch"
P11 = FILES / "0011-catplay-1111-dashboard-producers.patch"
P12 = FILES / "0012-catplay-1114-runtime-switches.patch"
P13 = FILES / "0013-catplay-1116-audio-knobs-and-diag.patch"
P14 = FILES / "0014-catplay-1142-pr977-and-music-low-latency.patch"
P18 = FILES / "0018-catplay-1151-music-adaptive-queue-switch.patch"
P32 = FILES / "0032-catplay-mips32-ring-buffer-and-server-wireless-atomics.patch"

KEPT = [P1, P2, P3, P4, P5, P8, P11, P12, P13, P14, P18, P32]
DROPPED = [
    "0006-catplay-1109-audio-fallback-heartbeat.patch",
    "0007-catplay-1108-system-v1-exporter.patch",
    "0009-catplay-1110-ui-pairing-oem-icon.patch",
    "0010-catplay-1109-audio-buffer-target.patch",
    "0015-catplay-1147-phone-controls.patch",
    "0016-catplay-1147-charcoal-ui-logo.patch",
    "0017-catplay-1151-adaptive-music-queue.patch",
    "0019-catplay-1157-native-session-home.patch",
    "0020-catplay-1157-native-pairing-screen.patch",
    "0021-catplay-1156-native-phone-picker.patch",
    "0022-catplay-1156-dismissible-setup-guidance.patch",
    "0023-catplay-1156-single-session-home.patch",
    "0024-catplay-1165-idle-clip-preview.patch",
    "0025-catplay-1165-headunit-inventory.patch",
    "0026-catplay-1199-audio-recorder-atomic.patch",
    "0027-catplay-1203-mips-atomic-counters.patch",
    "0028-catplay-1179-bt-metrics.patch",
    "0029-catplay-1183-bt-metrics-wiring.patch",
    "0030-catplay-1190-kernel-bt-bond-snapshot.patch",
    "0031-catplay-1222-geely-ex5-accept-start-session.patch",
    "0033-catplay-async-client-trace-redaction.patch",
]


class RuntimeAudioIntegrationTests(unittest.TestCase):
    def test_reviewed_runtime_pin_is_98846868(self):
        pin = json.loads(PIN.read_text())
        self.assertEqual(
            pin["runtime"]["commit"],
            "988468683e19135777148e67b98831ed22000a0f",
        )
        self.assertEqual(
            pin["runtime"]["approved_runtime_merge"],
            "988468683e19135777148e67b98831ed22000a0f",
        )
        self.assertEqual(
            set(pin["runtime"]["bundles"]),
            {"catplay.tar.gz", "catplay-g-iphone.tar.gz"},
        )

    def test_patch_inventory_is_exactly_the_twelve_firmware_patches(self):
        self.assertEqual(sorted(FILES.glob("00*.patch")), sorted(KEPT))
        for name in DROPPED:
            with self.subTest(dropped=name):
                self.assertFalse((FILES / name).exists())
        self.assertFalse((FILES / "catplay-1147-logo.png").exists())

    def test_recipe_applies_kept_patches_in_numeric_order(self):
        text = BBAPPEND.read_text()
        order = [text.index(f"file://{p.name}") for p in KEPT]
        self.assertEqual(order, sorted(order))
        for name in DROPPED:
            with self.subTest(dropped=name):
                self.assertNotIn(name, text)
        self.assertNotIn("catplay-1147-logo.png", text)
        self.assertNotIn("do_patch", text)

    def test_recipe_patches_declare_yocto_upstream_status(self):
        for patch in sorted(FILES.glob("00[0-9][0-9]-*.patch")):
            with self.subTest(patch=patch.name):
                self.assertRegex(
                    patch.read_text(),
                    r"(?m)^Upstream-Status: (Pending|Inappropriate .+)$",
                )

    def test_patch_0005_carries_durability_and_perf_against_98846868(self):
        body = P5.read_text()
        self.assertIn("core/catplay_hap/src/storage/storage_file.rs", body)
        self.assertIn("catplay_carplay_rx_gadget/src/server_wireless.rs", body)
        self.assertIn("carplay/catplay_carplay/src/screen/rx/screen_rx_session.rs", body)
        self.assertIn("carplay/catplay_carplay/src/screen/tx/screen_tx_session.rs", body)
        self.assertIn("c2a/catplay_c2a/src/airplay/output.rs", body)
        self.assertIn("c2a/catplay_c2a/src/airplay/socket.rs", body)
        self.assertIn("set_nodelay(true)", body)
        self.assertIn("[profile.release.package.catplay_carplay]", body)
        # Upstream 98846868 already has passkey zero-padding and audio fallback.
        self.assertNotIn("diff --git a/c2a/catplay_c2a/src/proxy_rpc/overlay_default.rs", body)
        self.assertNotIn("diff --git a/c2a/catplay_c2a/src/proxy_rpc/audio_info.rs", body)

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

    def test_patch_0011_carries_xrun_and_phone_identity_producers(self):
        body = P11.read_text()
        for token in (
            "c2a/catplay_c2a/src/status_export.rs",
            "c2a/catplay_c2a/src/proxy_rpc/tx_adapter.rs",
            "carplay/catplay_ring/src/ring_buffer.rs",
            "XRunCounters",
            "PHONE_IDENTIFIERS_FILENAME",
            "phone-identifiers-v1.json",
            "MAX_PHONE_IDENTIFIERS_BYTES: usize = 4096",
            "PhoneIdentifiersFileExporter",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)

    def test_patch_0012_carries_runtime_switches_and_dashboard_preference(self):
        body = P12.read_text()
        for token in (
            "c2a/catplay_c2a/src/device_switches.rs",
            "native_dashboard",
            "force_avc",
            "pause_auto_connect",
            "dashboard_env_forced",
            "dashboard_parked",
            "offer_dashboard",
            "apply_dashboard_preference",
            "set_phone_bridge",
            "CATPLAY_IDLE_CLIPS_DIR",
            "dashboard_env_forced && !d.is_empty()",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        # Both session_home dashboard helpers must force the env gate so the
        # reconcile pass does not park the negotiated dashboard.
        self.assertEqual(body.count("f.manager.dashboard_env_forced = true;"), 2)

    def test_patch_0013_carries_audio_switches_and_negotiation_snapshot(self):
        body = P13.read_text()
        for token in (
            "c2a/catplay_c2a/src/device_switches.rs",
            "c2a/catplay_c2a/src/audio_negotiation_snapshot.rs",
            "audio_codec_profile",
            "audio_fallback",
            "audio_buffer_ms",
            "audio-negotiation-v1.json",
            "MAX_AUDIO_NEGOTIATION_BYTES: usize = 8192",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)

    def test_patch_0014_carries_music_low_latency_switches_and_telemetry(self):
        body = P14.read_text()
        for token in (
            "c2a/catplay_c2a/src/audio_pipeline.rs",
            "c2a/catplay_c2a/src/audiov2/audio_proxy.rs",
            "c2a/catplay_c2a/src/device_switches.rs",
            "c2a/catplay_c2a/src/proxy/pcm_proxy.rs",
            "fn pause_recorder(&mut self) -> u64",
            "music_low_latency_target_ms",
            "DEFAULT_MUSIC_LOW_LATENCY_TARGET_MS",
            "trimmed_samples",
            "Upstream-Status: Pending",
        ):
            with self.subTest(token=token):
                self.assertIn(token, body)
        # PR 977 / upstream trim engine is already in 98846868.
        for upstreamed in (
            "carplay/catplay_carplay/src/rtsp_session/exchange_log.rs",
            "carplay/catplay_carplay/src/audio/backlog_trim.rs",
            "carplay/catplay_carplay/src/rtp/record/rtp_recorder.rs",
            "c2a/catplay_c2a/src/ui/native_dashboard/controller.rs",
        ):
            with self.subTest(upstreamed=upstreamed):
                self.assertNotIn(f"diff --git a/{upstreamed}", body)
        self.assertNotIn("libdbus-sys", body)
        self.assertNotIn("diff --git a/c2a/catplay_c2a/Cargo.toml", body)

    def test_patch_0018_wires_persisted_adaptive_switch(self):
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

    def test_patch_0032_removes_remaining_mips_unconditional_atomics(self):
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
        added = "\n".join(
            line for line in body.splitlines()
            if line.startswith("+") and not line.startswith("+++")
        )
        self.assertNotIn("AtomicU64", added)
        self.assertNotIn("AtomicI64", added)

    def test_final_patches_do_not_reintroduce_unconditional_atomics(self):
        # 0005/0011 introduce counters that 0032 replaces; no later kept patch
        # may add an unconditional AtomicU64/AtomicI64 site.
        later = [P12, P13, P14, P18, P32]
        for patch in later:
            added = "\n".join(
                line for line in patch.read_text().splitlines()
                if line.startswith("+") and not line.startswith("+++")
            )
            with self.subTest(patch=patch.name):
                self.assertNotIn("AtomicU64", added)
                self.assertNotIn("AtomicI64", added)


if __name__ == "__main__":
    unittest.main()
