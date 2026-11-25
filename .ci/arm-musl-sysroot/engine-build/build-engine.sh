#!/bin/bash
set -eu
W=/data/workspace/v851se-integration-20261121-reviewed
P=$W/build/issue228-private
R=/data/workspace/v851se-runtime-tooling
S=$W/build/issue-alpine-arm-private/sysroot
B=/data/workspace/v851se-boot-local-toolchain
U=$R/rustup/toolchains/stable-x86_64-unknown-linux-gnu
H=$R/dbus-deps/sysroot
export CARGO_HOME="$P/cargo" CARGO_TARGET_DIR="$P/target" CARGO_BUILD_JOBS=1 CARGO_INCREMENTAL=0 CARGO_NET_RETRY=0 CARGO_HTTP_TIMEOUT=15
export PATH="$P/bin:$R/bin:$U/bin:/usr/bin:/bin"
export LD_LIBRARY_PATH="$H/usr/lib/x86_64-linux-gnu:$H/lib/x86_64-linux-gnu:$H/usr/lib/llvm-14/lib:$B/extract/usr/lib/x86_64-linux-gnu"
export CC="$R/bin/cc" CXX="$R/bin/c++" AR="$R/bin/ar"
export CC_armv7_unknown_linux_musleabihf="$P/arm-cc" CXX_armv7_unknown_linux_musleabihf="$P/arm-cc" AR_armv7_unknown_linux_musleabihf="$P/bin/arm-ar" RANLIB_armv7_unknown_linux_musleabihf="$P/bin/arm-ranlib"
export CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER="$R/bin/cc" CARGO_TARGET_ARMV7_UNKNOWN_LINUX_MUSLEABIHF_LINKER="$P/arm-ld"
export CARGO_TARGET_ARMV7_UNKNOWN_LINUX_MUSLEABIHF_RUSTFLAGS="--sysroot $W/build/issue-cross-arm-private/sysroot -C target-cpu=cortex-a7 -C linker-flavor=ld -C link-self-contained=no -C target-feature=-crt-static"
export RUSTC="$U/bin/rustc" RUSTDOC="$U/bin/rustdoc" ZIG_GLOBAL_CACHE_DIR="$P/zig-global" ZIG_LOCAL_CACHE_DIR="$P/zig-local"
export PKG_CONFIG="$H/usr/bin/pkgconf" PKG_CONFIG_SYSROOT_DIR_armv7_unknown_linux_musleabihf="$S" PKG_CONFIG_LIBDIR_armv7_unknown_linux_musleabihf="$S/usr/lib/pkgconfig" PKG_CONFIG_PATH= PKG_CONFIG_ALLOW_CROSS=1 PKG_CONFIG_ALLOW_SYSTEM_CFLAGS=1 PKG_CONFIG_ALLOW_SYSTEM_LIBS=1
export LIBCLANG_PATH="$H/usr/lib/llvm-14/lib" BINDGEN_EXTRA_CLANG_ARGS_armv7_unknown_linux_musleabihf="--target=armv7-linux-musleabihf -nostdinc -I$S/usr/include -I$H/usr/lib/llvm-14/lib/clang/14.0.6/include"
export ARMV7_UNKNOWN_LINUX_MUSLEABIHF_OPENSSL_DIR="$S/usr" TURBOJPEG_DYNAMIC=1 TURBOJPEG_SOURCE=pkg-config
export MAKE="$P/bin/make"
cd "$P/source"
exec "$U/bin/cargo" "$@" --locked -p catplay_c2a --target armv7-unknown-linux-musleabihf
