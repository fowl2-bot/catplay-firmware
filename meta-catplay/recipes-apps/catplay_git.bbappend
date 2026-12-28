# r19 Gate 2 (#991 cmt 4016): recipe-scoped cargo job cap.
# NO global export: CARGO_BUILD_JOBS is never set in local.conf or __exportlist.
# cargo honours --jobs on its CLI; c2a-rust-app/cargo pass CARGO_BUILD_FLAGS.
C2A_CARGO_JOBS ??= "1"
CARGO_BUILD_FLAGS:append = " --jobs ${C2A_CARGO_JOBS}"

# #991 resume fix (product owner delegated): stable CAS replacement for the
# unstable AtomicUsize::try_update used by catplay_mfi. Remove to revert.
SRC_URI += "file://0001-mfi-slot-stable-atomic.patch"

# #991 c81b0c84 feature switches: forward only catplay_c2a-declared features.
# Sub-crate features (catplay_audio C fallbacks, catplay_fb/export,
# catplay_decoder/openh264, catplay_hap/chacha_fused) remain declared in
# v851se-yunlian.conf and default off until wired in catplay_c2a/Cargo.toml.
CATPLAY_FEATURE_UI ??= "1"
CARGO_BUILD_FLAGS:append = "${@' --no-default-features --features jemalloc' if d.getVar('CATPLAY_FEATURE_UI') == '0' else ''}"
