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
