# ISSUE285 — actual production engine metadata, fetch and unpack

Longer one-parser BitBake run succeeded. First retry failed OE sanity
because runner umask 077 was incompatible with builds; corrected to 022
with exclusive 0600 log creation. Initial successful metadata dump
exposed source selection mismatch: CATPLAY_SRC_BUNDLE and checksum pointed
to reviewed archive, but recipe prepends selected old files/catplay.tar.gz
in FILESPATH. Verification gate rejected it. Replaced private postread
FILESEXTRAPATHS override with explicit absolute file URI via SRC_URI
remove/append, preserving file://catplay.sh. Same pattern for gadget and
bench, but only engine effective metadata verified this run.
No existing recipe files overwritten. Effective metadata now verified
against approved 4c9131a archive from d17a3bb pin: exact source
cb5022fd8de2b50436359a362ce573237cd9acb1cd264eb81d84f315a9e79d63,
absolute URI and expected service script; BB_NO_NETWORK=1,
CARGO_NET_OFFLINE=true, release, ARM cortexa7 hard-float musl.
Actual BitBake recipe QA/fetch 2/2 succeeded; actual unpack succeeded.
Compared ALL 957 archive regular files byte-for-byte with actual unpack.
Actual normal package graph dry-run 1360/1360, 457 already satisfied;
sstate Wanted314 Local33 Missed281 Current134 (10% match, 37% complete).
Not actual compile or package closure; normal dependencies still include
clang-cross-arm, cargo-native, rust-native, libstd-rs 1.94.1, native RPM
and production multimedia libraries. Avoid duplicate expensive LLVM
work until kernel-owner ISSUE280 genuine original graph reuse resolves.
No package pruning, fabricated stamps, hardware or deployment.
Host memory pressure remained healthy after umask correction. Each
bounded runner drained private children before releasing shared OS lock.

Private build/issue285-private/{engine.conf,run-engine.py,verified-env.json};
logs in build/issue87-yocto/logs/:
- issue285-env-225934.txt f796be4be223d91f997a54398bb40354c1933f7a9875017df005f0370655870d
- issue285-fetch-230255.txt 35ef313d2891d627b8fdc397eba27257e229809d9417ffab76e283d2c5c861e7
- issue285-dry-230317.txt c18da457e6795956901c302257d11f7da56541a0dcf2234fb9109b5d0a633458
- issue285-unpack-230538.txt bd755cbcf96a1889c39f32685f26788649458fd2b33f3e8b99b52e85cf5096f1

Future actual compile must verify complete reviewed recipe configuration,
production dependencies and offline Cargo source availability. Preflight
used existing mixed owner integration/kernel layer overlay; exact source
pin is proved, not complete production image ABI. No claim of complete
production layer closure.
