# ISSUE274 — alternate ARM musl OTA/WebUI refresh

Actual release build succeeded using the existing private ISSUE211 Rust
1.100.0/Zig 0.14.1 cortex-a7 musleabihf toolchain, rebuilt core/alloc,
one job, cached dependencies offline. Ran
`bash build/issue-cross-arm-private/build-arm-std.sh` at 47ba155;
`git diff --exit-code 45f33e5 HEAD -- meta-carlinkit/recipes-bsp/carlinkit-otalib`
passed before build, so exact OTA source equals 45f33e5 (new local listener
and dashboard 3d57643). The later 47ba155 diagnostic FIT work is separate.
Scratch 715 MiB after build. No new dependency acquisition, independent
clean rebuild, Yocto build or production activation.

Preserved artifact `build/issue-cross-arm-private/issue274-carlinkit_otalib-45f33e5`:
597048 bytes, SHA256
5bd4e65843d41c0ec688d56e1568eff63babee811eac843b1729cecc6b84c2bf.
Actual readelf report `issue274-elf-report.txt` in the same directory:
ELF32 little endian ET_EXEC EM_ARM, EABI5 hard-float flags 0x05000400,
ARMv7 Cortex-A7, Thumb2, VFPv4, NEON and VFP register arguments.
No dynamic section, PT_INTERP or PT_DYNAMIC. Four PT_LOAD total
596124 file bytes and 598908 memory bytes. GNU_STACK requests 16 MiB,
not a measured resident allocation. Relative to ISSUE211: file +116252 B,
PT_LOAD memory +114692 B. Do not attribute all growth to assets: additional
router/diagnostic code is now reachable. Neither segment total nor stack
reservation measures runtime RSS.

All six exact manifest asset variants found in actual binary, after
checking individual SHA256/size: HTML identity/br/gzip offsets
146491/186241/195047; JS identity/br/gzip offsets 32758/106190/125122.
Manifest SHA256 9bfb0958cdec9681c44a71bdb42b4b5c1618f3e25ba8e9bccee4cf7ba4a27531.
The local opt-in CLI argument is present in the actual binary.
No execution of ARM artifact, target interface bind, kernel syscall
validation of this revision, target RSS, Safari/HTTPS, actual OE ABI,
rootfs or device proof. Existing host HTTP and browser acceptance gates
remain independent. No flash, RF or USB operations.
