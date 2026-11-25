# ISSUE279 — approved WebUI convergence source pin

Exact independently approved ISSUE278 merge 4c9131a45c2e012b2e60b4c42314f2414b426a1d
verified against dawnha work/catplay-native-dashboard; parents 124fbbfd3d4beb27196ee62491b646130953c873
and 86e1a3908b8f3e33d2691ff4fdf342add974f129. The entire diff from
the previous pin is under docs/, including dashboard source and acceptance
harness. Runtime Rust unchanged. Owner reported 124 Node and 5 Python
tests passing. Two archive generations verified 957/38 committed blob
entries, byte-identical; a third explicit stage validated hashes and
reproduced the same archives:
catplay.tar.gz 3207073 B SHA256 cb5022fd8de2b50436359a362ce573237cd9acb1cd264eb81d84f315a9e79d63;
catplay-g-iphone.tar.gz 66223 B SHA256 723609cc908714757ab2f2ef48cac711f0f8d21e90462af1f18913425fabe4ec.
Retained build/issue279-private/{bundles,repeated-bundles,staged}.
Embedded dashboard 3d57643 / manifest 9bfb0958 unchanged; asset regression
passed. Existing ignored recipe tarballs, radio build state and approved FIT
untouched. No new target compilation or device activation. Explicit staging
required before any later target build. ISSUE256 still awaits kernel-owner
reuse handoff; reviewed grant already restored.
