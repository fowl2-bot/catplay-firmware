# r19 Gate 2 (#991 cmt 4016): recipe-scoped cargo job cap.
# NO global export: CARGO_BUILD_JOBS is never set in local.conf or __exportlist.
# cargo honours --jobs on its CLI; c2a-rust-app/cargo pass CARGO_BUILD_FLAGS.
C2A_CARGO_JOBS ??= "1"
CARGO_BUILD_FLAGS:append = " --jobs ${C2A_CARGO_JOBS}"

# #991 resume fix (product owner delegated): stable CAS replacement for the
# unstable AtomicUsize::try_update used by catplay_mfi. Remove to revert.
SRC_URI += "file://0001-mfi-slot-stable-atomic.patch"
