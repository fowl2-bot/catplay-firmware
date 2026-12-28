use core::time::Duration;

use crate::{SystemUtil, dmesg, nostd::SmallFd};
use heapless::CString;

// Linux include/uapi/mtd/ubi-user.h: UBI_IOCATT = _IOW('o', 64, ubi_attach_req).
#[repr(C)]
#[derive(Default)]
struct UbiAttachReq {
    ubi_num: i32,
    mtd_num: i32,
    vid_hdr_offset: i32,
    max_beb_per1024: i16,
    disable_fm: i8,
    need_resv_pool: i8,
    padding: [i8; 8],
}

/// Backing actually found at `/persist` after a mount attempt.
///
/// A successful `mount(2)` alone does not prove the intended flash
/// volume was mounted (the `c2a_no_ovl` path deliberately mounts tmpfs
/// instead), so the packaged path re-reads `/proc/self/mountinfo` and
/// only reports [`PersistBacking::Flash`] for the single expected
/// writable volume. Failure and unknown states stay distinct from both
/// verified flash and the known-temporary fallback.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PersistBacking {
    /// Verified: one RW mount at the `/persist` root on the expected
    /// `persist` MTD volume (UBIFS `/dev/ubiN_0` attached to that MTD,
    /// or JFFS2 on its matching `mtdblock` device).
    Flash,
    /// Verified tmpfs: the `c2a_no_ovl` fallback mount. Usable
    /// diagnostically for this boot only; nothing here survives a
    /// reboot and it must never be treated as persistent storage.
    TemporaryTmpfs,
    /// Not proven: mount missing/failed, stacked mounts, read-only,
    /// wrong volume/filesystem, sub-directory root, or mount records
    /// that could not be read or matched. Boot continues
    /// diagnostically, but no remembered pairing may rely on this.
    Unverified,
}

impl PersistBacking {
    pub fn is_verified_flash(self) -> bool {
        matches!(self, Self::Flash)
    }
}

/// Outcome of the packaged persistence setup: verified backing plus the
/// Bluetooth bind result. Remembered pairing is usable only when both
/// hold; a successful bind of a temporary or unverified directory is
/// diagnostic/ephemeral, never persistent.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PersistOutcome {
    pub backing: PersistBacking,
    pub bluetooth_bind_verified: bool,
}

impl PersistOutcome {
    pub fn verified_for_remembered_pairing(self) -> bool {
        self.backing.is_verified_flash() && self.bluetooth_bind_verified
    }
}

fn persist_mtd_number(table: &str) -> Result<i32, &'static str> {
    let mut found = None;
    for line in table.lines() {
        let Some((entry, name)) = line.split_once('"') else { continue };
        if name.trim_end().strip_suffix('"') != Some("persist") {
            continue;
        }
        let number = entry.split_once(':')
            .and_then(|(device, _)| device.strip_prefix("mtd"))
            .and_then(|number| number.parse::<i32>().ok())
            .filter(|number| *number >= 0)
            .ok_or("invalid persist MTD number")?;
        if found.replace(number).is_some() {
            return Err("multiple persist MTD partitions");
        }
    }
    found.ok_or("persist MTD partition not found")
}

fn find_persist_mtd() -> Result<i32, &'static str> {
    let fd = SmallFd::open_readonly("/proc/mtd")?;
    let mut buf = [0u8; 4096];
    let len = fd.read(&mut buf)?;
    if len == buf.len() {
        return Err("MTD partition table too long");
    }
    persist_mtd_number(core::str::from_utf8(&buf[..len]).map_err(|_| "invalid MTD partition table")?)
}

fn ubi_mount_source(mtd_num: i32) -> Result<(CString<64>, Option<i32>), &'static str> {
    // Reuse an attachment if the caller retries mounting the same partition.
    let mut ubi_num = None;
    for number in 0..32 {
        let path = heapless::format!(64; "/sys/class/ubi/ubi{number}/mtd_num")
            .map_err(|_| "UBI sysfs path too long")?;
        if let Ok(fd) = SmallFd::open_readonly(path.as_str()) {
            let mut buf = [0u8; 16];
            if let Ok(len) = fd.read(&mut buf)
                && core::str::from_utf8(&buf[..len]).ok()
                    .and_then(|text| text.trim().parse::<i32>().ok()) == Some(mtd_num)
            {
                ubi_num = Some(number);
                break;
            }
        }
    }
    let number = match ubi_num {
        Some(number) => number,
        None => {
            let _ = SystemUtil::modprobe("ubi");
            let ctrl = SmallFd::open("/dev/ubi_ctrl")?;
            let mut request = UbiAttachReq { ubi_num: -1, mtd_num, ..Default::default() };
            let attach = ((1u32 << 30) | ((core::mem::size_of::<UbiAttachReq>() as u32) << 16)
                | (b'o' as u32) << 8 | 64) as libc::Ioctl;
            if unsafe { libc::ioctl(ctrl.raw_fd(), attach, &mut request) } < 0 {
                dmesg!("[boot] UBI attach failed for mtd{mtd_num}, errno {}", unsafe { *libc::__errno_location() });
                return Err("UBI attach failed");
            }
            request.ubi_num
        }
    };
    // Yocto's ubinize configuration puts the persist filesystem in volume 0.
    let path = heapless::format!(64; "/dev/ubi{number}_0").map_err(|_| "UBI volume path too long")?;
    let mut source = CString::new();
    source.extend_from_bytes(path.as_bytes()).map_err(|_| "UBI volume path too long")?;
    Ok((source, if ubi_num.is_none() { Some(number) } else { None }))
}

/// Extract `(root, options, fs_type, source)` from one mountinfo line
/// whose mount point is exactly `/persist`.
fn persist_mountinfo_entry(line: &str) -> Option<(&str, &str, &str, &str)> {
    let mut root = None;
    let mut mountpoint = None;
    let mut options = None;
    let mut fs_type = None;
    let mut source = None;
    let mut seen_separator = false;
    for (index, field) in line.split_whitespace().enumerate() {
        if seen_separator {
            if fs_type.is_none() {
                fs_type = Some(field);
            } else if source.is_none() {
                source = Some(field);
            } else {
                break;
            }
        } else if field == "-" {
            seen_separator = true;
        } else {
            match index {
                3 => root = Some(field),
                4 => mountpoint = Some(field),
                5 => options = Some(field),
                _ => {}
            }
        }
    }
    if mountpoint != Some("/persist") {
        return None;
    }
    Some((root?, options?, fs_type?, source?))
}

fn mount_options_writable(options: &str) -> bool {
    let mut writable = false;
    for option in options.split(',') {
        if option == "rw" {
            writable = true;
        } else if option == "ro" {
            return false;
        }
    }
    writable
}

fn dev_number(source: &str, prefix: &str, suffix: &str) -> Option<i32> {
    source
        .strip_prefix(prefix)?
        .strip_suffix(suffix)?
        .parse::<i32>()
        .ok()
        .filter(|number| *number >= 0)
}

/// Classify the `/persist` mount from mountinfo records.
/// `ubi_mtd_number` resolves a UBI device number to its MTD number; it
/// is injected so tests exercise this production decision with
/// synthetic records instead of real sysfs or mounts.
fn classify_persist_backing(
    mountinfo: &str,
    persist_mtd: Option<i32>,
    ubi_mtd_number: impl Fn(i32) -> Option<i32>,
) -> PersistBacking {
    let mut entry = None;
    let mut count = 0usize;
    for line in mountinfo.lines() {
        if let Some(candidate) = persist_mountinfo_entry(line) {
            count += 1;
            if entry.is_none() {
                entry = Some(candidate);
            }
        }
    }
    // Missing (0) and stacked (>1) mounts are both unproven; the
    // device-identity helper applies the same single-mount rule.
    if count != 1 {
        return PersistBacking::Unverified;
    }
    let Some((root, options, fs_type, source)) = entry else {
        return PersistBacking::Unverified;
    };
    if root != "/" {
        return PersistBacking::Unverified;
    }
    if fs_type == "tmpfs" && source == "tmpfs" {
        return PersistBacking::TemporaryTmpfs;
    }
    if !mount_options_writable(options) {
        return PersistBacking::Unverified;
    }
    let expected_volume = match fs_type {
        "ubifs" => {
            let (Some(mtd), Some(ubi)) = (persist_mtd, dev_number(source, "/dev/ubi", "_0")) else {
                return PersistBacking::Unverified;
            };
            ubi_mtd_number(ubi) == Some(mtd)
        }
        "jffs2" => {
            let Some(mtd) = persist_mtd else {
                return PersistBacking::Unverified;
            };
            dev_number(source, "/dev/mtdblock", "") == Some(mtd)
        }
        _ => false,
    };
    if expected_volume {
        PersistBacking::Flash
    } else {
        PersistBacking::Unverified
    }
}

fn read_mountinfo() -> Option<heapless::String<8192>> {
    let fd = SmallFd::open_readonly("/proc/self/mountinfo").ok()?;
    let mut out = heapless::String::new();
    let mut buf = [0u8; 512];
    loop {
        let len = fd.read(&mut buf).ok()?;
        if len == 0 {
            break;
        }
        // Mountinfo is ASCII (special bytes are octal-escaped). Any
        // decoding or overflow failure fails closed as Unverified.
        let text = core::str::from_utf8(&buf[..len]).ok()?;
        out.push_str(text).ok()?;
    }
    Some(out)
}

fn ubi_mtd_number(ubi_num: i32) -> Option<i32> {
    if ubi_num < 0 {
        return None;
    }
    let path = heapless::format!(64; "/sys/class/ubi/ubi{ubi_num}/mtd_num").ok()?;
    let fd = SmallFd::open_readonly(path.as_str()).ok()?;
    let mut buf = [0u8; 16];
    let len = fd.read(&mut buf).ok()?;
    core::str::from_utf8(&buf[..len])
        .ok()?
        .trim()
        .parse::<i32>()
        .ok()
        .filter(|number| *number >= 0)
}

fn verify_persist_backing() -> PersistBacking {
    let Some(mountinfo) = read_mountinfo() else {
        return PersistBacking::Unverified;
    };
    classify_persist_backing(&mountinfo, find_persist_mtd().ok(), ubi_mtd_number)
}

/// Hard bound for the mount/UBI-attach attempt before CarPlay or recovery may
/// proceed. A wedged kernel attach/mount must not block fallback to recovery
/// USB while the watchdog is still being fed.
pub const PERSIST_MOUNT_TIMEOUT: Duration = Duration::from_secs(5);

fn run_bounded_u8(worker: fn() -> u8, timeout: Duration) -> Result<u8, &'static str> {
    let mut pipe_fds = [0 as libc::c_int; 2];
    if unsafe { libc::pipe(pipe_fds.as_mut_ptr()) } != 0 {
        return Err("persist timeout pipe failed");
    }
    let pid = unsafe { libc::fork() };
    if pid < 0 {
        unsafe {
            libc::close(pipe_fds[0]);
            libc::close(pipe_fds[1]);
        }
        return Err("persist timeout fork failed");
    }
    if pid == 0 {
        unsafe {
            libc::close(pipe_fds[0]);
            let code = worker();
            let buf = [code];
            let _ = libc::write(pipe_fds[1], buf.as_ptr().cast(), 1);
            libc::close(pipe_fds[1]);
            libc::_exit(0);
        }
    }
    unsafe { libc::close(pipe_fds[1]); }
    let flags = unsafe { libc::fcntl(pipe_fds[0], libc::F_GETFL, 0) };
    if flags >= 0 {
        let _ = unsafe { libc::fcntl(pipe_fds[0], libc::F_SETFL, flags | libc::O_NONBLOCK) };
    }
    let deadline_ms = u64::try_from(timeout.as_millis()).unwrap_or(u64::MAX);
    let start = {
        let mut ts = core::mem::MaybeUninit::<libc::timespec>::uninit();
        if unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, ts.as_mut_ptr()) } != 0 {
            unsafe { libc::close(pipe_fds[0]); }
            return Err("persist timeout clock failed");
        }
        let ts = unsafe { ts.assume_init() };
        u64::try_from(ts.tv_sec).unwrap_or(0).saturating_mul(1000)
            .saturating_add(u64::try_from(ts.tv_nsec).unwrap_or(0) / 1_000_000)
    };
    let mut result = Err("persist mount timed out");
    let mut owned = [0u8; 1];
    loop {
        let now = {
            let mut ts = core::mem::MaybeUninit::<libc::timespec>::uninit();
            if unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, ts.as_mut_ptr()) } != 0 {
                u64::MAX
            } else {
                let ts = unsafe { ts.assume_init() };
                u64::try_from(ts.tv_sec).unwrap_or(0).saturating_mul(1000)
                    .saturating_add(u64::try_from(ts.tv_nsec).unwrap_or(0) / 1_000_000)
            }
        };
        let elapsed = now.saturating_sub(start);
        if elapsed >= deadline_ms {
            break;
        }
        let remaining = deadline_ms - elapsed;
        let mut pollfd = libc::pollfd {
            fd: pipe_fds[0],
            events: libc::POLLIN,
            revents: 0,
        };
        let timeout_i32 = remaining.min(i32::MAX as u64) as libc::c_int;
        let polled = unsafe { libc::poll(&mut pollfd as *mut _, 1, timeout_i32) };
        if polled < 0 {
            let errno = unsafe { *libc::__errno_location() };
            if errno == libc::EINTR {
                continue;
            }
            break;
        }
        if polled == 0 {
            continue;
        }
        let n = unsafe { libc::read(pipe_fds[0], owned.as_mut_ptr().cast(), 1) };
        if n == 1 {
            result = Ok(owned[0]);
        } else if n == 0 {
            result = Err("persist mount worker exited without result");
        }
        break;
    }
    unsafe { libc::close(pipe_fds[0]); }
    if result.is_err() {
        unsafe {
            libc::kill(pid, libc::SIGKILL);
            libc::kill(-pid, libc::SIGKILL);
        }
    }
    // Bounded reap; a D-state child must not block caller boot/recovery.
    for _ in 0..50 {
        let mut status: libc::c_int = 0;
        let r = unsafe { libc::waitpid(pid, &mut status, libc::WNOHANG) };
        if r == pid || r < 0 {
            return result;
        }
        SystemUtil::sleep(Duration::from_millis(10));
    }
    result
}

fn persist_mount_worker() -> u8 {
    match mount_persist_with_fallback() {
        Ok(PersistBacking::Flash) => 1,
        Ok(PersistBacking::TemporaryTmpfs) => 2,
        Ok(PersistBacking::Unverified) => 3,
        Err(_) => 4,
    }
}

/// Bounded `/persist` mount attempt. Child shares the mount namespace so a
/// successful attach/mount remains visible to this process; on timeout the
/// caller continues unverified and falls back to recovery USB.
pub fn mount_persist_with_timeout(timeout: Duration) -> Result<PersistBacking, &'static str> {
    match run_bounded_u8(persist_mount_worker, timeout)? {
        1 => Ok(PersistBacking::Flash),
        2 => Ok(PersistBacking::TemporaryTmpfs),
        3 => Ok(PersistBacking::Unverified),
        _ => Err("persist mount failed"),
    }
}

/// Mount `/persist`, falling back to the temporary `c2a_no_ovl` tmpfs
/// when the flash mount fails and that flag is present.
///
/// `Ok` carries the backing classification from mountinfo readback,
/// not the mount result alone: a mount that succeeded but cannot be
/// shown to be the expected volume is `Unverified`, and the tmpfs
/// fallback is `TemporaryTmpfs`. `Err` preserves the previous
/// no-mount error path; callers continue diagnostically either way,
/// but only `Flash` may be treated as persistent storage.
pub fn mount_persist_with_fallback() -> Result<PersistBacking, &'static str> {
    if let Err(err) = mount_persist() {
        let fd = SmallFd::open_readonly("/proc/cmdline")?;
        let mut buf = [0u8; 4096];
        let len = fd.read(&mut buf)?;
        let cmdline = core::str::from_utf8(&buf[..len]).map_err(|_| "invalid kernel cmdline")?;
        if !cmdline.split_ascii_whitespace().any(|arg| arg == "c2a_no_ovl") {
            return Err(err);
        }

        dmesg!("[boot] Failed to mount /persist: {err}; mounting temporary tmpfs (c2a_no_ovl)");
        mount_persist_source(c"tmpfs", c"tmpfs")?;
        return Ok(verify_persist_backing());
    }
    Ok(verify_persist_backing())
}

pub fn mount_persist() -> Result<(), &'static str> {
    let _ = SystemUtil::mkdir_if_missing("/persist");
    let mtd_num = find_persist_mtd()?;
    if let Err(err) = mount_persist_ubifs(mtd_num) {
        dmesg!("[boot] UBIFS persist probe failed: {err}; trying JFFS2 on mtd{mtd_num}");
        let _ = SystemUtil::modprobe("mtdblock");
        let _ = SystemUtil::modprobe("jffs2");
        let path = heapless::format!(64; "/dev/mtdblock{mtd_num}")
            .map_err(|_| "mount source path too long")?;
        let mut source = CString::<64>::new();
        source.extend_from_bytes(path.as_bytes()).map_err(|_| "mount source path too long")?;
        mount_persist_source(&source, c"jffs2")?;
    }
    Ok(())
}

fn mount_persist_ubifs(mtd_num: i32) -> Result<(), &'static str> {
    let _ = SystemUtil::modprobe("ubifs");
    let (source, attached) = ubi_mount_source(mtd_num)?;
    let result = mount_persist_source(&source, c"ubifs");
    if result.is_err()
        && let Some(mut number) = attached
    {
        // Release only the attachment created by this probe before trying JFFS2.
        // Linux UBI_IOCDET = _IOW('o', 65, __s32).
        let ctrl = SmallFd::open("/dev/ubi_ctrl")?;
        let detach = ((1u32 << 30) | ((core::mem::size_of::<i32>() as u32) << 16)
            | (b'o' as u32) << 8 | 65) as libc::Ioctl;
        if unsafe { libc::ioctl(ctrl.raw_fd(), detach, &mut number) } < 0 {
            dmesg!("[boot] Failed to detach ubi{number} after unsuccessful persist probe");
            return Err("UBI detach failed");
        }
    }
    result
}

fn mount_persist_source(source: &core::ffi::CStr, fs_type: &core::ffi::CStr) -> Result<(), &'static str> {
    let _ = SystemUtil::mkdir_if_missing("/persist");
    dmesg!("[boot] Starting persist mount ({fs_type:?})");
    let ret = unsafe { libc::mount(source.as_ptr(), c"/persist".as_ptr(), fs_type.as_ptr(), 0, core::ptr::null()) };
    dmesg!("[boot] Finished persist mount ({fs_type:?})");
    if ret == 0 { Ok(()) } else { Err("mount persist failed") }
}

/// Ensure the persist sub-directories and bind Bluetooth storage.
/// Returns true only when both directories are present and the bind
/// mount succeeded. Callers must still combine this with the verified
/// backing: binding a temporary/unverified directory succeeds the
/// same way but is not persistent storage.
pub fn mount_persist_overlays() -> bool {
    let _ = SystemUtil::mkdir_if_missing("/persist");
    let source_ok = SystemUtil::mkdir_if_missing("/persist/c2a_bluetooth").is_ok();
    let _ = SystemUtil::mkdir_if_missing("/persist/c2a_config");
    // PropStore requires exact root-owned 0700 directory for persisted WebUI
    // settings (/persist/c2a_config/props.tsv); enforce it even if an older
    // image created the directory with broader mode.
    let _ = unsafe { libc::chmod(c"/persist/c2a_config".as_ptr(), 0o700) };
    let target_ok = SystemUtil::mkdir_if_missing("/var/lib/bluetooth").is_ok();
    source_ok
        && target_ok
        && SystemUtil::mount_bind("/persist/c2a_bluetooth", "/var/lib/bluetooth").is_ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ubi_attach_matches_kernel_abi() {
        assert_eq!(core::mem::size_of::<UbiAttachReq>(), 24);
        assert_eq!(core::mem::offset_of!(UbiAttachReq, padding), 16);
    }

    #[test]
    fn persist_lookup_uses_exact_name_and_actual_index() {
        let table = "dev: size erasesize name\nmtd0: 01000000 00010000 \"flash.bin\"\nmtd3: 000e0000 00010000 \"persist-backup\"\nmtd12: 00100000 00010000 \"persist\"\n";
        assert_eq!(persist_mtd_number(table), Ok(12));
        assert_eq!(persist_mtd_number(&table.replace("mtd12:", "mtd6:")), Ok(6));
    }

    #[test]
    fn persist_lookup_rejects_missing_ambiguous_or_invalid_partition() {
        for table in [
            "dev: size erasesize name\n",
            "mtd3: 1000 1000 \"userdata\"\n",
            "mtd3: 1000 1000 \"persist-backup\"\n",
            "mtd3: 1000 1000 \"persist\"\nmtd4: 1000 1000 \"persist\"\n",
            "mtd-1: 1000 1000 \"persist\"\n",
            "mtd2147483648: 1000 1000 \"persist\"\n",
        ] {
            assert!(persist_mtd_number(table).is_err(), "{table}");
        }
    }

    fn ubi2_is_mtd6(ubi_num: i32) -> Option<i32> {
        (ubi_num == 2).then_some(6)
    }

    fn persist_mountline(root: &str, options: &str, fs_type: &str, source: &str) -> String {
        format!(
            "30 25 0:8 {root} /persist {options} shared:12 master:3 - {fs_type} {source} {options}\n"
        )
    }

    #[test]
    fn persist_backing_verifies_expected_flash_volumes() {
        // UBIFS on volume 0 of the UBI device attached to the named
        // persist MTD: the packaged Yocto layout.
        assert_eq!(
            classify_persist_backing(
                &persist_mountline("/", "rw,relatime", "ubifs", "/dev/ubi2_0"),
                Some(6),
                ubi2_is_mtd6,
            ),
            PersistBacking::Flash,
        );
        // JFFS2 fallback on the matching mtdblock device.
        assert_eq!(
            classify_persist_backing(
                &persist_mountline("/", "rw", "jffs2", "/dev/mtdblock6"),
                Some(6),
                ubi2_is_mtd6,
            ),
            PersistBacking::Flash,
        );
    }

    #[test]
    fn persist_backing_rejects_wrong_readonly_missing_and_stacked_mounts() {
        for (mountinfo, persist_mtd) in [
            // Wrong UBI volume index on the right UBI device.
            (persist_mountline("/", "rw", "ubifs", "/dev/ubi2_1"), Some(6)),
            // Right volume index on a UBI device bound to another MTD.
            (persist_mountline("/", "rw", "ubifs", "/dev/ubi3_0"), Some(6)),
            // Expected volume, but read-only.
            (persist_mountline("/", "ro", "ubifs", "/dev/ubi2_0"), Some(6)),
            // JFFS2 on a different MTD block device.
            (persist_mountline("/", "rw", "jffs2", "/dev/mtdblock7"), Some(6)),
            // Unexpected filesystem on the expected-looking device.
            (persist_mountline("/", "rw", "ext4", "/dev/mtdblock6"), Some(6)),
            // Flash-shaped mount but no named persist MTD to match.
            (persist_mountline("/", "rw", "ubifs", "/dev/ubi2_0"), None),
            // Sub-directory bind root, not the filesystem root.
            (persist_mountline("/c2a_bluetooth", "rw", "ubifs", "/dev/ubi2_0"), Some(6)),
            // No /persist mount at all.
            (String::from("25 1 0:1 / / rw,relatime - erofs /dev/ubi0_0 rw\n"), Some(6)),
            (String::new(), Some(6)),
        ] {
            assert_eq!(
                classify_persist_backing(&mountinfo, persist_mtd, ubi2_is_mtd6),
                PersistBacking::Unverified,
                "{mountinfo}",
            );
        }

        // Stacked mounts are ambiguous even when one layer is flash.
        let stacked = format!(
            "{}{}",
            persist_mountline("/", "rw", "ubifs", "/dev/ubi2_0"),
            persist_mountline("/", "rw", "tmpfs", "tmpfs"),
        );
        assert_eq!(
            classify_persist_backing(&stacked, Some(6), ubi2_is_mtd6),
            PersistBacking::Unverified,
        );
    }

    #[test]
    fn persist_backing_distinguishes_c2a_no_ovl_tmpfs_fallback() {
        // Tmpfs fallback with and without a named persist MTD present.
        for persist_mtd in [Some(6), None] {
            let backing = classify_persist_backing(
                &persist_mountline("/", "rw", "tmpfs", "tmpfs"),
                persist_mtd,
                ubi2_is_mtd6,
            );
            assert_eq!(backing, PersistBacking::TemporaryTmpfs);
            assert!(!backing.is_verified_flash());
            // A successful bind of the tmpfs directory is ephemeral.
            assert!(
                !PersistOutcome {
                    backing,
                    bluetooth_bind_verified: true,
                }
                .verified_for_remembered_pairing()
            );
        }
    }

    #[test]
    fn remembered_pairing_requires_verified_flash_and_bluetooth_bind() {
        // Production decision chain: classify, then combine with the
        // injectable bind result exactly as boot_ultra does.
        let flash = classify_persist_backing(
            &persist_mountline("/", "rw", "ubifs", "/dev/ubi2_0"),
            Some(6),
            ubi2_is_mtd6,
        );
        assert!(
            PersistOutcome { backing: flash, bluetooth_bind_verified: true }
                .verified_for_remembered_pairing()
        );
        // Failed Bluetooth bind: flash alone is not usable pairing storage.
        assert!(
            !PersistOutcome { backing: flash, bluetooth_bind_verified: false }
                .verified_for_remembered_pairing()
        );
        // Successful bind on unverified backing is not persistent either.
        assert!(
            !PersistOutcome {
                backing: PersistBacking::Unverified,
                bluetooth_bind_verified: true,
            }
            .verified_for_remembered_pairing()
        );
    }
    fn slow_worker() -> u8 {
        unsafe { libc::sleep(5) };
        7
    }

    fn fast_worker() -> u8 {
        9
    }

    #[test]
    fn bounded_worker_enforces_timeout_and_reaps_child() {
        let start = std::time::Instant::now();
        assert_eq!(
            run_bounded_u8(slow_worker, Duration::from_millis(100)),
            Err("persist mount timed out")
        );
        assert!(start.elapsed() < std::time::Duration::from_secs(2));
        assert_eq!(run_bounded_u8(fast_worker, Duration::from_secs(1)), Ok(9));
    }

}
