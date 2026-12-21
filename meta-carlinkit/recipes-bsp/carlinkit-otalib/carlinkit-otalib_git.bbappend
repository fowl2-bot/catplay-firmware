# r19 Gate 2 (#991 cmt 4016): recipe-scoped cargo job cap.
# NO global export: CARGO_BUILD_JOBS is never set in local.conf or __exportlist.
# cargo honours --jobs on its CLI; c2a-rust-app/cargo pass CARGO_BUILD_FLAGS.
C2A_CARGO_JOBS ??= "1"
CARGO_BUILD_FLAGS:append = " --jobs ${C2A_CARGO_JOBS}"

# #991 resume fixes (product owner delegated):
# (a) musl struct stat has no st_mtime -> portable accessor patch.
# (b) file://*.gz SRC_URI entries are auto-decompressed by the unpacker, so the
#     pinned pre-compressed web assets never reach ${S}. Restore exact bytes.
FILESEXTRAPATHS:prepend := "${THISDIR}/files:"
SRC_URI += "file://0001-musl-stat-mtime.patch"

do_compile:prepend() {
    install -m 0644 ${THISDIR}/src/web/assets/admin.html.gz ${S}/src/web/assets/admin.html.gz
    install -m 0644 ${THISDIR}/src/web/assets/assets/admin-FSlsVAA-.js.gz ${S}/src/web/assets/assets/admin-FSlsVAA-.js.gz
}
SRC_URI += "file://0002-println-expression-position.patch"
