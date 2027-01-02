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
# Helium-approved #991 car-ready durability/perf patch (C2/TCP_NODELAY/opt-level=3).
# Upstream 98846868 already carries the passkey zero-padding, audio fallback and
# audio negotiation v2 hunks.
SRC_URI:append:v851se = " file://0005-catplay-991-carready-and-perf.patch"

# #1116: upstream audio negotiation v2 (car-supported PCM intersection plus
# AAC-ELD/Opus realtime formats), rebased onto 98846868.
SRC_URI:append:v851se = " file://0008-catplay-1116-audio-negotiation-v2.patch"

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
# #1142 firmware-only residue after 98846868: persisted music_low_latency /
# music_low_latency_target_ms switches for the music backlog trim and optional
# trimmed_samples telemetry. PR 977 feedback/dashboard fixes are upstream.
SRC_URI:append:v851se = " file://0014-catplay-1142-pr977-and-music-low-latency.patch"
# #1151 wires the persisted music_adaptive_queue switch (default false) for the
# next music SETUP. It reuses music_low_latency_target_ms as the start target.
SRC_URI:append:v851se = " file://0018-catplay-1151-music-adaptive-queue-switch.patch"
# Remaining unconditional AtomicU64 sites for 32-bit MIPS: ring-buffer xrun
# counters (Mutex<u64>) and the test-only server_wireless counter.
SRC_URI:append:v851se = " file://0032-catplay-mips32-ring-buffer-and-server-wireless-atomics.patch"

# #991 CatPlay 98846868 feature switches: forward declared catplay_c2a features.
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
