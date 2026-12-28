# #991 app-only tmpfs smoke: packaged 5842ffbb catplay_c2a on diag candidate #7 (OFFLINE PREP, NOT RUN)

Proves: the exact packaged 5842ffbb userspace app (musl armhf, build 20261222154609) starts and stays up
in tmpfs under the USB-observable zero-NAND diag kernel #7. Does NOT prove: rev/5 FIT/U-Boot handoff,
the packaged 7.2.13-c2a clang kernel, c2a-overlay-init/c2a_no_ovl, BlueZ/dbus services, aic modules,
production UDC, projection. Those stay with rev/5 (needs UART0 or reviewed volatile observability).

## Pinned inputs (all sha256)
- Boot (op-11163-v5v636, dir live-guard-iova-889-chatgpt-6b19417b-boot on jLap): SPL 7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d (49152 B),
  proper c96ff38f2542a35c3a9a16244ddd79abd25c19501e7c841f5005bdce8e4907ec (139192 B),
  FIT encoder.fit 07c94fffd377e458de4d7ac9f20924f10e4afd4130c3b3c1b3a4412363f91d15 (7990660 B; Image 6f645628..07cf, board.dtb 8ec4fe19..7fb, initramfs b8404c07..250d, init dcf0205d..4803, busybox b5b26c90..782c).
- Stage archive c2a-app-smoke-stage.tgz 76a9cfcb3f82e9736de84ba2531f821a5c050bf87fb9d9bcd857cd35f7ef16cb (5218572 B, 8701925 B extracted, reproducible; contains SHA256SUMS).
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

## Run sequence (needs fresh independent review, verified rollback, joint device approvals/leases first)
Resources: device:v851se-stock-usb + host:laptop-wsl-usb-operator (per #283), plus recovery tooling from op-11188-ct28e0 (see gaps).
0. STATUS must show installed Stage-N1, zero_nand=0, udc configured. Boot #7 exactly as op-11163 (SPL, proper, FIT exact readbacks) -> STATUS zero_nand=1, version "#7".
1. SH `mkdir -p /mnt/c2a && mount -t tmpfs -o size=12m,mode=0700 tmpfs /mnt/c2a`
2. SH `(busybox nc -l -s 10.42.0.2 -p 9002 | gunzip | tar -x -C /mnt/c2a) >/tmp/stage.log 2>&1 &`; host sends the tgz to 10.42.0.2:9002 (NCM; if usb0 vanishes, abort, no serial bulk transfer). SH `sh -c 'cd /mnt/c2a && sha256sum -c SHA256SUMS'`
3. SH `sh /mnt/c2a/smoke-run.sh gate` -> must pass; record MemAvailable, gadgets, nets, config.gz flags.
4. Phase A: SH `WINDOW=20 sh /mnt/c2a/smoke-run.sh run A` (selftest=false; gadget, BT, wifi, MFi server all disabled; no I2C access).
5. Phase B only with separate approval (reads MFi chip over i2c-gpio, read-only like #283): `run B`.
6. SH `sh /mnt/c2a/smoke-run.sh clean`; STATUS must still show zero_nand=1 and the same single catplay_diag gadget. Then recovery to installed Stage-N1 (bounded S3, op-11188-ct28e0 shape); require STATUS zero_nand=0 and version "#1 ... c2a".
## Pass criteria for "app startup"
Process alive until bounded TERM (SMOKE_RC=124), app.log shows the app's own startup output with config loaded (debug=true), /proc/PID/maps lists catplay_c2a + the 4 libs, VmRSS/VmHWM/Threads recorded, MemAvailable never < 12288, gadgets/nets unchanged, no mtd, no NAND write. Early exit is also valid evidence: record rc, app.log, dmesg tail (e.g. missing /dev/i2c-0, dbus, hci). Exact app log markers are NOT known statically (binary not runnable on host; QEMU optional, not done).
## Known gaps
1. S3 recovery command/tool used by op-11188 and op-17234 is not in op metadata or local files. The "rtcwake" output in op-11188 looks like a host-side laptop suspend power-cycling the dongle (inference). The dispatcher must name the exact reviewed recovery.
2. Diag #7 busybox has no rtcwake, so recovery cannot be run from the target.
3. Behaviour with no dbus-daemon/BlueZ is unknown until run.
4. The shell is serial/NCM; NCM address dropped once in op-11163 evidence (retrieval via serial). SH is synchronous, so each step is bounded.
5. EROFS e256f82c..9417 bytes not independently diffed against the tar.gz (same build; no fsck.erofs locally).
