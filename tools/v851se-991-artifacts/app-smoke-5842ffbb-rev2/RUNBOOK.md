# #991 app-only tmpfs smoke rev2: packaged 5842ffbb catplay_c2a on diag candidate #7 (OFFLINE PREP, NOT RUN)

Proves: the exact packaged 5842ffbb userspace app (musl armhf, build 20261222154609) starts and stays up
in tmpfs under the USB-observable zero-NAND diag kernel #7. Does NOT prove: rev/5 FIT/U-Boot handoff,
the packaged 7.2.13-c2a clang kernel, c2a-overlay-init/c2a_no_ovl, BlueZ/dbus services, aic modules,
production UDC, projection. Those stay with rev/5 (needs UART0 or reviewed volatile observability).

## Pinned inputs (all sha256)
- Boot (op-11163-v5v636, dir live-guard-iova-889-chatgpt-6b19417b-boot on jLap): SPL 7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d (49152 B),
  proper c96ff38f2542a35c3a9a16244ddd79abd25c19501e7c841f5005bdce8e4907ec (139192 B),
  FIT encoder.fit 07c94fffd377e458de4d7ac9f20924f10e4afd4130c3b3c1b3a4412363f91d15 (7990660 B; Image 6f645628..07cf, board.dtb 8ec4fe19..7fb, initramfs b8404c07..250d, init dcf0205d..4803, busybox b5b26c90..782c).
- Stage archive c2a-app-smoke-stage.tgz 212ed6686b9411bf4d1bed27e92838bf10f3dc55729a877fbc12f9a7a3feae09 (5219406 B; contains SHA256SUMS 34c9b4d7b8699c83c1da38551083521f78af8c32b9ce8ec8c736eb7c8737e833 and smoke-run.sh eba904b484a0e91cca4550d61763eb3c8e89fafedde32a690d29fc6819e8ea4f).
- Source of runtime bytes: c2a-initrd-image-v851se-yunlian-20261222154609.tar.gz b119e820..45c5 (sibling of EROFS e256f82c..9417).

## Closure / ABI
catplay_c2a bd0a3559..4fe3: ELF32 ARM EABI5 PIE, interp /lib/ld-musl-armhf.so.1, VFPv3/NEON, NEEDED libdbus-1.so.3, libopus.so.0, libunwind.so.1, libc.so.
libc.so (musl loader) fa3f951d..4a64, libdbus 43664d51..a5db7, libopus 2b8e3d2f..b7d1, libunwind 735dda09..edf. All 331 app undefined symbols resolve in these four; the 5 unresolved are WEAK.
Diag rootfs has no libc, so the loader is invoked directly (`libc.so catplay_c2a`, LD_LIBRARY_PATH). No kernel modules are loaded (packaged clang kernel vs diag GCC 15.2 vermagic would differ).
Diag kernel config (config-encoder-rev2; #7 is "same config/DT/init as #5"; confirmed live by gate via /proc/config.gz): AEABI, VFPv3, NEON, ARM_THUMB, TMPFS, EROFS, IPV6, UNIX, I2C_CHARDEV, I2C_GPIO, RD_GZIP, CMA, PANIC_TIMEOUT=2.
Diag DT: memory 64 MiB @0x40000000, compatible catplay,v851se-yunlian (gets the loopback-only signer policy), i2c0 = i2c-gpio (MFi bus_offset 0, addr 0x10 per #283), only TWI3 enabled otherwise.
Diag busybox lacks awk, od, date, pidof, killall, cmp, mkfifo, rtcwake; script uses none of them.

## Memory gates (KiB MemAvailable)
Baseline on #6 (same config) 48852 (CMA 16 MiB separate, 16112 free). #7 not recorded: gate records it.
tmpfs cap 12m (stage 8.3 MiB + <=3.5 MiB obs). Start only if MemAvailable >= 32768 after staging. Watchdog TERM/KILL at < 12288, or app.log > 3145728 B. Stage is streamed nc|gunzip|tar, so no second copy. App binary pages are page-cache mapped from tmpfs (not double counted); heap/thread RSS is unmeasured, which this smoke measures (VmRSS/VmHWM samples).

## Run sequence (needs independent review, verified rollback, joint device approvals/leases first)
Resources: device:v851se-stock-usb + host:laptop-wsl-usb-operator. Every SH line is under the diag init's 1023-byte limit; each command is killed after 30 s.
Any failure or missing SMOKE_/GATE_/CLEAN_ marker: stop, run step 6, then step 7. No retries in the same boot.
0. STATUS shows installed Stage-N1, zero_nand=0, udc configured. Boot #7 exactly as op-11163 (SPL, proper, FIT exact readbacks) -> STATUS zero_nand=1, version "#7".
1. SH `ip addr show dev usb0 | grep -q '10.42.0.2/24' && mkdir -p /mnt/c2a && mount -t tmpfs -o size=12m,mode=0700 tmpfs /mnt/c2a && echo MOUNT_OK`
2. SH `(busybox timeout -s TERM -k 5 60 busybox nc -l -s 10.42.0.2 -p 9002 </dev/null | gunzip | tar -x -C /mnt/c2a) >/tmp/stage.log 2>&1 &`
   Host sends the tgz to 10.42.0.2:9002 (NCM; if usb0 vanishes, abort; no serial bulk transfer).
3. After the send completes, verify before executing anything from the stage:
   SH `cd /mnt/c2a && [ "$(sha256sum SHA256SUMS)" = "34c9b4d7b8699c83c1da38551083521f78af8c32b9ce8ec8c736eb7c8737e833  SHA256SUMS" ] && [ "$(sha256sum smoke-run.sh)" = "eba904b484a0e91cca4550d61763eb3c8e89fafedde32a690d29fc6819e8ea4f  smoke-run.sh" ] && cp smoke-run.sh /tmp/smoke-run.sh && echo STAGE_PINNED`
   (`run` additionally verifies all 8 listed files and rejects unlisted files or symlinks.) On mismatch: SH `rm -rf /mnt/c2a/*`, then steps 6-7.
4. SH `sh /mnt/c2a/smoke-run.sh gate` -> GATE_DONE, no SMOKE_FAIL.
5. Phase A: SH `sh /mnt/c2a/smoke-run.sh run A` (selftest=false, loopback MFi client so no I2C open; gadget, BT, wifi, MFi server disabled).
   Phase B only with separate approval (reads the MFi chip over i2c-gpio): `run B`.
6. SH `sh /tmp/smoke-run.sh clean` -> CLEAN mount_gone=ok (if step 3 never copied it, skip to step 7: the power cycle discards tmpfs). STATUS still zero_nand=1 with the single catplay_diag gadget.
7. Recovery (host side): `ssh -o BatchMode=yes -o StrictHostKeyChecking=yes jlap-build sh -s < recover-stage-n1.sh`
   (the exact script of op-11188-ct28e0, also used by op-17230-crkm08 and op-17234-ex9eh8: RTC S3 `rtcwake -m mem -s 40`, then STATUS). Require STAGE_N1_RECOVERY_VERIFIED. If it fails, keep the leases and report.

## Pass criteria for phase A
alive_full_window=yes (rc 143 or 124, no watchdog kill); app.log shows "Booting!!", "Calling start()", "Gadget manager is disabled", "Started"; proof-5s.txt maps list catplay_c2a and the 4 libs and i2c_fds=0; VmRSS/VmHWM/Threads recorded; MemAvailable never below 12288; gadgets/nets unchanged; app_gone=ok; no mtd; no NAND write.
An early exit is valid evidence of a failure: record rc, app.log, dmesg tail.

## Host checks done (not target proof)
The packaged ARM binary ran under qemu-arm with the phase-A config: reached "Started" and stayed up until the bounded TERM. smoke-run.sh ran under the diag7 busybox 1.37.0 (qemu-arm) with a wrapper loader.

## Known gaps
1. Behaviour on the target kernel with no dbus-daemon/BlueZ is unknown until run.
2. NCM dropped once in op-11163 evidence; the shell itself is serial.
3. EROFS e256f82c..9417 bytes not independently diffed against the tar.gz (same build; no fsck.erofs locally).
4. MemAvailable on #7 is unrecorded (#6: 48852 KiB); the gate records it, and `run` refuses below 32768.
