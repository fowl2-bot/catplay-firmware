# ISSUE-205 — reviewed C2A source bundle pin (offline)

Pinned reviewed, published CatPlay `work/catplay-dashboard@84f95b5f420977eb6276ae17634cbf078037ccc2`, matching ISSUE199. Local bare branch and clean source checkout verified; no peer checkout modification. Existing CatPlay recipes use local tarballs, not SRCREV. Added explicit immutable commit mode to `meta-catplay/scripts/create-src-bundle.sh`, preserving the existing development mode. Requires a full literal SHA-1 and explicit output directory, disables replace refs, verifies all archived blob bytes (Git object hash), executable bits/symlinks and completeness against the exact tree. Rejects gitlinks, archive-attribute omissions/substitutions and unknown/duplicate leaf entries. No new dependencies for existing developer mode; pinned mode requires Python3. Tests cover dirty/untracked source exclusion, older commit, deterministic repeat, invalid revisions and export-ignore rejection without replacing previous valid output.

Reproduce in private integration build directory:

```
bash meta-catplay/scripts/create-src-bundle.sh /data/workspace/catplay-dashboard --commit 84f95b5f420977eb6276ae17634cbf078037ccc2 --output-dir build/issue205-private
```

Retained inputs (Git 2.39.5, gzip 1.12):

| Archive | Committed leaves | Bytes | SHA-256 |
| --- | ---: | ---: | --- |
| catplay.tar.gz | 871 | 2893660 | 867e772011aa34c1f729fb0a32462eed9df3e01d89ef7c82ea94726b75895fb6 |
| catplay-g-iphone.tar.gz | 38 | 66219 | 6f9d1b4982849764305800f1c82dfca5c814bd12b452cd3b576319ab5556e997 |

Both archives independently generated twice and byte-compared; source includes `audio_diagnostics.rs`, `status.rs`, `status_export.rs` from reviewed engine. Existing recipe input tarballs remain unchanged. These are private source package inputs, not built packages or production pin activation. Two native Python bundler regression tests pass. Installed host Rust sysroot contains x86_64 only; no ARM ABI/size/runtime result claimed. Full C2A target build requires appropriate ARM Rust std/sysroot, native dependency/linker and separate bounded build scope. Actual UID, listener/source, memory budget and hardware acceptance remain unverified. No device access or live activation.
