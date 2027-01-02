# r19 Gate 2 (#991 cmt 4016): recipe-scoped cargo job cap.
# NO global export: CARGO_BUILD_JOBS is never set in local.conf or __exportlist.
# cargo honours --jobs on its CLI; c2a-rust-app/cargo pass CARGO_BUILD_FLAGS.
C2A_CARGO_JOBS ??= "1"
CARGO_BUILD_FLAGS:append = " --jobs ${C2A_CARGO_JOBS}"

# #991 resume fix (product owner delegated): stable CAS replacement for the
# unstable AtomicUsize::try_update used by catplay_mfi. Remove to revert.
SRC_URI += "file://0001-mfi-slot-stable-atomic.patch"
# #991 feature forwarding (fb_export, chacha_fused, codec_c_opus, codec_c_aac)
# and persisted [audio] runtime codec backend selector (default auto).
SRC_URI += "file://0002-c2a-feature-forwarding-and-codec-selector.patch"

# V851SE Rust 1.94.1: stable rustc hides unstable ARM target features from
# cfg(target_feature), so explicit NEON modules were never compiled. Enable
# nightly-gated feature parsing only for this recipe on this machine.
RUSTC_BOOTSTRAP:v851se = "1"
export RUSTC_BOOTSTRAP
do_compile[vardeps] += "RUSTC_BOOTSTRAP"

# Exposing ARM target features also activates catplay_opus v5te arithmetic,
# which intentionally changes split32 golden PCM; keep the scalar profile on
# NEON ARM so the enabled NEON kernel remains output-identical to scalar.
# The raster NEON gate also required target_abi="eabihf", which this custom
# Yocto target does not emit; keep the integer NEON path usable on armv7.
SRC_URI:append:v851se = " file://0003-catplay-opus-v5te-neon-gate.patch"
SRC_URI:append:v851se = " file://0004-catplay-raster-neon-target-abi.patch"
# Helium-approved #991 car-ready durability/perf patch (C2/TCP_NODELAY/opt-level=3/passkey).
# Audio negotiation/default-format hunks live in #1109 rev2 patch 0006.
SRC_URI:append:v851se = " file://0005-catplay-991-carready-and-perf.patch"
# #1109 rev2 (catplay ea0bc18c): car-supported PCM fallback, redacted audio
# negotiation diagnostics, and active head-unit heartbeat freshness.
SRC_URI:append:v851se = " file://0006-catplay-1109-audio-fallback-heartbeat.patch"
# #1108 runtime PR #957 (catplay c2dcf69f / source ed280e8f): publish bounded
# atomic system-v1 diagnostics snapshots from RuntimeSnapshotPublisher.
SRC_URI:append:v851se = " file://0007-catplay-1108-system-v1-exporter.patch"
# #1116: upstream audio negotiation v2 (car-supported PCM intersection plus
# AAC-ELD/Opus realtime formats), replacing the #1109 rev3 AAC-ELD patch.
SRC_URI:append:v851se = " file://0008-catplay-1116-audio-negotiation-v2.patch"
# #1110 UI fixes (2026-12-30): wrap/shrink pairing overlay text and publish the
# CatPlay PNG in both legacy oemIcon and modern oemIcons for the return-to-car
# button (iOS 27 ignores the car-only legacy icon and shows it transparent).
SRC_URI:append:v851se = " file://0009-catplay-1110-ui-pairing-oem-icon.patch"
# #1109 audio-v1: expose the PCM latency configured for car SETUP as buffer_ms.
SRC_URI:append:v851se = " file://0010-catplay-1109-audio-buffer-target.patch"
# #1111 dashboard producers: measured PCM xrun episodes (counted at ring read
# commit) and the connected phone identity, exported only as private 0600
# phone-identifiers-v1.json.
SRC_URI:append:v851se = " file://0011-catplay-1111-dashboard-producers.patch"
# #1114 runtime switches read from persisted device props: native_dashboard
# (live while idle), force_avc (next head-unit session) and
# pause_auto_connect (next phone admission, fresh read).
SRC_URI:append:v851se = " file://0012-catplay-1114-runtime-switches.patch"
# #1116 audio switches (audio_codec_profile, audio_fallback, audio_buffer_ms),
# upstream PR #44/#86 and the private audio-negotiation-v1.json snapshot.
SRC_URI:append:v851se = " file://0013-catplay-1116-audio-knobs-and-diag.patch"

# #1142 reviewed PR 977 (feedback log fix, multi-HID dashboard), #1143
# stale-sample discard on pause/stop, and the opt-in music backlog trim
# (music_low_latency, music_low_latency_target_ms; default off).
SRC_URI:append:v851se = " file://0014-catplay-1142-pr977-and-music-low-latency.patch"

# #1147 merged CatPlay #1118/#1122 phone controls (preferred order, deliberate
# disconnect, forget, device name, radio validation, file-based
# phone_control.txt IPC) and #1136/#1137 charcoal idle UI with logo.
SRC_URI:append:v851se = " file://0015-catplay-1147-phone-controls.patch"
SRC_URI:append:v851se = " file://0016-catplay-1147-charcoal-ui-logo.patch"
# The #1137 logo is binary, so it is not part of a text patch.
SRC_URI:append:v851se = " file://catplay-1147-logo.png"
# #1151 merged CatPlay #1146 (adaptive music queue, 5 ms handoff fade-in) and
# wires the persisted music_adaptive_queue switch (default false) for the next
# music SETUP. It reuses music_low_latency_target_ms as the start target.
SRC_URI:append:v851se = " file://0017-catplay-1151-adaptive-music-queue.patch"
SRC_URI:append:v851se = " file://0018-catplay-1151-music-adaptive-queue-switch.patch"
# #1157 reviewed CatPlay PR 986 (#1153 native session home from the CarPlay
# icon) and PR 987 (#1154 native pairing screen, setup guidance). Both stay
# opt-in via the existing native_dashboard switch (default false).
SRC_URI:append:v851se = " file://0019-catplay-1157-native-session-home.patch"
SRC_URI:append:v851se = " file://0020-catplay-1157-native-pairing-screen.patch"
# #1156 reviewed CatPlay PR 989 (#1155 native phone picker), PR 990 (#1158
# dismissible setup guidance) and PR 992 (#1159 single session home). The
# native screens stay behind the native_dashboard switch (default false).
SRC_URI:append:v851se = " file://0021-catplay-1156-native-phone-picker.patch"
SRC_URI:append:v851se = " file://0022-catplay-1156-dismissible-setup-guidance.patch"
SRC_URI:append:v851se = " file://0023-catplay-1156-single-session-home.patch"
# #1165 reviewed CatPlay PR 998 (#1149 idle clip preview; needs both
# CATPLAY_NATIVE_DASHBOARD=1 and CATPLAY_IDLE_CLIPS_DIR, default off) and PR
# 999/1000 (#1162/#1163 write-once head-unit /info inventory under persist_dir).
SRC_URI:append:v851se = " file://0024-catplay-1165-idle-clip-preview.patch"
SRC_URI:append:v851se = " file://0025-catplay-1165-headunit-inventory.patch"
# #1199/#1203 MIPS32 AtomicU64 fixes: Mutex<u64> counters in the audio
# recorder (PR 1038) and remaining cross-crate counters (PR 1041).
SRC_URI:append:v851se = " file://0026-catplay-1199-audio-recorder-atomic.patch"
SRC_URI:append:v851se = " file://0027-catplay-1203-mips-atomic-counters.patch"
# #1179/#1183 per-backend Bluetooth metrics (PR 1019) and backend wiring
# (PR 1022), plus #1190 kernel Bluetooth bond snapshot/transactional forget
# (PR 1027).
SRC_URI:append:v851se = " file://0028-catplay-1179-bt-metrics.patch"
SRC_URI:append:v851se = " file://0029-catplay-1183-bt-metrics-wiring.patch"
SRC_URI:append:v851se = " file://0030-catplay-1190-kernel-bt-bond-snapshot.patch"
# #1222 Geely EX5 E245EU head-unit compatibility: accept IdentificationInformation
# advertising CarPlayStartSession (0x4301) and ignore accessory start-session by
# default; CATPLAY_IAP2_REJECT_START_SESSION=1 (or true) restores the old rejection.
SRC_URI:append:v851se = " file://0031-catplay-1222-geely-ex5-accept-start-session.patch"
# Remaining unconditional AtomicU64 sites for 32-bit MIPS: ring-buffer xrun
# counters (Mutex<u64>, wrapping_add) and the test-only server_wireless counter.
SRC_URI:append:v851se = " file://0032-catplay-mips32-ring-buffer-and-server-wireless-atomics.patch"
# Port upstream AsyncClient trace/debug redaction (3604fd1c + 00ace800) so
# RUST_LOG=trace cannot emit raw CarPlayStartSession (0x4301) or other private
# iAP2 payload bytes.
SRC_URI:append:v851se = " file://0033-catplay-async-client-trace-redaction.patch"
python do_patch:append:v851se() {
    import os
    import shutil

    unpackdir = d.getVar("UNPACKDIR")
    srcdir = d.getVar("S")
    assets = os.path.join(srcdir, "c2a", "catplay_c2a", "assets")
    dst = os.path.join(assets, "logo.png")
    shutil.copy2(os.path.join(unpackdir, "catplay-1147-logo.png"), dst)
    os.chmod(dst, 0o644)
    legacy = os.path.join(assets, "logo.jpg")
    if os.path.exists(legacy):
        os.remove(legacy)
}

# #991 8fba0bf4 feature switches: forward declared catplay_c2a features.
# Risky/experimental features default off in v851se-yunlian.conf; enabling
# CATPLAY_FEATURE_CODEC_C_FALLBACK_OPUS=1 links C Opus for stereo Opus /
# [audio] opus_backend = "c" or "auto" fallback.
# Note: catplay_decoder is not a dependency of catplay_c2a.
CATPLAY_FEATURE_UI ??= "1"
CATPLAY_FEATURE_FB_EXPORT ??= "0"
CATPLAY_FEATURE_CHACHA_FUSED ??= "0"
CATPLAY_FEATURE_CODEC_C_FALLBACK_OPUS ??= "0"
CATPLAY_FEATURE_CODEC_C_FALLBACK_AAC ??= "0"

def catplay_c2a_cargo_feature_flags(d):
    extra = []
    if d.getVar('CATPLAY_FEATURE_FB_EXPORT') == '1':
        extra.append('fb_export')
    if d.getVar('CATPLAY_FEATURE_CHACHA_FUSED') == '1':
        extra.append('chacha_fused')
    if d.getVar('CATPLAY_FEATURE_CODEC_C_FALLBACK_OPUS') == '1':
        extra.append('codec_c_opus')
    if d.getVar('CATPLAY_FEATURE_CODEC_C_FALLBACK_AAC') == '1':
        extra.append('codec_c_aac')
    if d.getVar('CATPLAY_FEATURE_UI') == '0':
        feats = ['jemalloc'] + extra
        return ' --no-default-features --features ' + ','.join(feats)
    if extra:
        return ' --features ' + ','.join(extra)
    return ''

CARGO_BUILD_FLAGS:append = "${@catplay_c2a_cargo_feature_flags(d)}"
