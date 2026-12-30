//! Alternate FIT slot validation for recovery-v1 `fallback_available` (#1111).
//!
//! The U-Boot `catplay_ab_boot` helper (patch 0065) boots a slot by reading
//! the FIT with `mtd read` (which skips bad eraseblocks) and running `bootm`
//! with `verify=yes`, which checks every hash node of the images used by the
//! default configuration. This module repeats that check, read-only, for the
//! slot that is not running. The boot path is not touched.
//!
//! * Valid: the FDT header and structure parse, the root has `description`,
//!   `/configurations/default` names a configuration with exactly one kernel,
//!   every referenced image (kernel, fdt, ramdisk, loadables, firmware) exists
//!   with embedded `data` and the expected `type` (kernel `arch = "arm"`), and
//!   every hash node of those images is crc32 and matches.
//! * Invalid: a definitive defect that would make U-Boot reject the slot
//!   (bad magic/size/structure, missing configuration or image, wrong type,
//!   missing hash algo/value, crc32 mismatch, read past the slot end).
//! * Unknown: anything this check cannot prove (read/ioctl error, ECC
//!   counters moved during the read, deadline, unsupported hash algo,
//!   external data, signature nodes, no hash node, parser memory bounds).
//!
//! Only Valid maps to `true` and only Invalid to `false`; Unknown is null.
//! Partition existence alone never produces a value. Memory is bounded to
//! one 4 KiB read buffer, the strings block (<= 64 KiB) and small properties;
//! image data is hashed while streaming and never buffered.
//!
//! Polling bound ([`FallbackScanner`]): a full slot read (about 12 MiB for
//! the production image) never runs on the web thread. It runs in a forked,
//! lowest-priority child that reports only through its exit status, at most
//! once per [`RECHECK_MS`] per web-server process however often the dashboard
//! polls, and is killed after [`CHILD_KILL_MS`]. The web thread only calls
//! non-blocking `waitpid` and, at most once per [`FINGERPRINT_MS`], reads a
//! fingerprint (crc32 of the first and last 4 KiB of the FIT, which include
//! the mkimage `timestamp` and the last image hash). A completed
//! Valid/Invalid verdict is served only while that fingerprint matches the
//! scanned one and the verdict is younger than [`MAX_AGE_MS`]. A slot
//! rewritten by the separate `ota` process changes the fingerprint and reads
//! null (after at most [`FINGERPRINT_MS`]) until the next permitted scan.
//! Until the first scan completes the value is null.

extern crate alloc;

use alloc::{vec, vec::Vec};
use core::mem::size_of;

/// Upper bound for one validation in the scan child, including NAND reads.
pub(super) const DEADLINE_MS: u64 = 20_000;
/// Minimum interval between full slot scans per web-server process.
pub(super) const RECHECK_MS: u64 = 300_000;
/// Oldest completed verdict that is still served.
pub(super) const MAX_AGE_MS: u64 = 600_000;
/// A scan child still running after this is killed; its result is Unknown.
pub(super) const CHILD_KILL_MS: u64 = 30_000;
/// Minimum interval between fingerprint reads on the web thread.
pub(super) const FINGERPRINT_MS: u64 = 60_000;
const FDT_MAGIC: u32 = 0xd00d_feed;
const HEADER: usize = 40;
const MAX_STRINGS: u32 = 64 * 1024;
const MAX_NAME: usize = 64;
const MAX_SMALL_PROP: u32 = 256;
const MAX_DEPTH: usize = 8;
const MAX_IMAGES: usize = 16;
const MAX_CONFIGS: usize = 16;
const MAX_REFS: usize = 8;
const CHUNK: usize = 4096;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum Verdict {
    Valid,
    Invalid,
    Unknown,
}

impl Verdict {
    pub(super) fn available(self) -> Option<bool> {
        match self {
            Verdict::Valid => Some(true),
            Verdict::Invalid => Some(false),
            Verdict::Unknown => None,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum ReadError {
    /// The read could not be completed; says nothing about the image.
    Unknown,
    /// Bad blocks push the logical offset past the slot end, as U-Boot would.
    PastEnd,
}

/// A slot addressed like U-Boot `mtd read`: logical offsets skip bad blocks.
pub(super) trait SlotSource {
    fn read_at(&mut self, offset: u64, buf: &mut [u8]) -> Result<(), ReadError>;
    fn expired(&mut self) -> bool;
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Stop {
    Invalid,
    Unknown,
}

impl From<ReadError> for Stop {
    fn from(e: ReadError) -> Self {
        match e {
            ReadError::Unknown => Stop::Unknown,
            ReadError::PastEnd => Stop::Invalid,
        }
    }
}

fn be32(b: &[u8], at: usize) -> u32 {
    u32::from_be_bytes([b[at], b[at + 1], b[at + 2], b[at + 3]])
}

struct Stream<'a, S: SlotSource> {
    src: &'a mut S,
    pos: u64,
    end: u64,
    buf: Vec<u8>,
    buf_pos: u64,
    buf_len: usize,
}

impl<'a, S: SlotSource> Stream<'a, S> {
    fn fill(&mut self) -> Result<(), Stop> {
        if self.src.expired() {
            return Err(Stop::Unknown);
        }
        let want = (self.end - self.pos).min(CHUNK as u64) as usize;
        if want == 0 {
            return Err(Stop::Invalid);
        }
        self.src.read_at(self.pos, &mut self.buf[..want])?;
        self.buf_pos = self.pos;
        self.buf_len = want;
        Ok(())
    }

    /// Feed the next `n` bytes to `sink`, in buffered chunks.
    fn take(&mut self, n: u64, mut sink: impl FnMut(&[u8])) -> Result<(), Stop> {
        if self.end - self.pos < n {
            return Err(Stop::Invalid);
        }
        let mut left = n;
        while left > 0 {
            let Some(start) = self.pos.checked_sub(self.buf_pos)
                .filter(|i| *i < self.buf_len as u64) else {
                self.fill()?;
                continue;
            };
            let start = start as usize;
            let k = (self.buf_len - start).min(left as usize);
            sink(&self.buf[start..start + k]);
            self.pos += k as u64;
            left -= k as u64;
        }
        Ok(())
    }

    fn u32(&mut self) -> Result<u32, Stop> {
        let mut out = [0u8; 4];
        let mut at = 0;
        self.take(4, |c| {
            out[at..at + c.len()].copy_from_slice(c);
            at += c.len();
        })?;
        Ok(u32::from_be_bytes(out))
    }

    fn small(&mut self, n: u32) -> Result<Vec<u8>, Stop> {
        let mut out = Vec::new();
        self.take(u64::from(n), |c| out.extend_from_slice(c))?;
        Ok(out)
    }

    fn align4(&mut self) -> Result<(), Stop> {
        let pad = (4 - (self.pos % 4)) % 4;
        self.take(pad, |_| {})
    }

    /// NUL-terminated node name, then padding.
    fn name(&mut self) -> Result<Vec<u8>, Stop> {
        let mut name = Vec::new();
        loop {
            let mut b = [0u8; 1];
            self.take(1, |c| b[0] = c[0])?;
            if b[0] == 0 {
                break;
            }
            if name.len() >= MAX_NAME {
                return Err(Stop::Unknown);
            }
            name.push(b[0]);
        }
        self.align4()?;
        Ok(name)
    }
}

#[derive(Default)]
struct Image {
    name: Vec<u8>,
    kind: Option<Vec<u8>>,
    arch: Option<Vec<u8>>,
    data_crc: Option<u32>,
    /// Offset and length of the embedded `data` bytes, for diagnostics/tests.
    data_span: (u64, u32),
    external: bool,
    signed: bool,
    hash_ok: bool,
    hash_bad: bool,
    hash_unsupported: bool,
}

#[derive(Default)]
struct Config {
    name: Vec<u8>,
    kernel: Vec<Vec<u8>>,
    fdt: Vec<Vec<u8>>,
    ramdisk: Vec<Vec<u8>>,
    loadables: Vec<Vec<u8>>,
    firmware: Vec<Vec<u8>>,
}

#[derive(Default)]
struct Hash {
    algo: Option<Vec<u8>>,
    value: Option<Vec<u8>>,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Node {
    Root,
    Images,
    Image(usize),
    Hash(usize),
    Configs,
    Config(usize),
    Other,
}

#[derive(Default)]
struct Fit {
    description: bool,
    images_seen: bool,
    configs_seen: bool,
    default: Option<Vec<u8>>,
    images: Vec<Image>,
    configs: Vec<Config>,
}

/// One NUL-terminated string without interior NULs.
fn one_string(v: &[u8]) -> Option<Vec<u8>> {
    let (last, body) = v.split_last()?;
    (*last == 0 && !body.is_empty() && !body.contains(&0)).then(|| body.to_vec())
}

/// NUL-terminated string list with no empty entries.
fn string_list(v: &[u8]) -> Option<Vec<Vec<u8>>> {
    let (last, body) = v.split_last()?;
    if *last != 0 || body.is_empty() {
        return None;
    }
    let list: Vec<Vec<u8>> = body.split(|b| *b == 0).map(|s| s.to_vec()).collect();
    (list.len() <= MAX_REFS && list.iter().all(|s| !s.is_empty())).then_some(list)
}

fn prop_name(strings: &[u8], off: u32) -> Result<&[u8], Stop> {
    let off = off as usize;
    let rest = strings.get(off..).ok_or(Stop::Invalid)?;
    let len = rest.iter().position(|b| *b == 0).ok_or(Stop::Invalid)?;
    Ok(&rest[..len])
}

fn finish_hash(img: &mut Image, h: Hash) {
    let (Some(algo), Some(value)) = (h.algo, h.value) else {
        // bootm fails a hash node without algo or value.
        img.hash_bad = true;
        return;
    };
    if algo != b"crc32" {
        img.hash_unsupported = true;
        return;
    }
    match img.data_crc {
        _ if value.len() != 4 => img.hash_bad = true,
        Some(crc) if crc == be32(&value, 0) => img.hash_ok = true,
        Some(_) => img.hash_bad = true,
        // External or absent data; decided per reference.
        None => img.hash_unsupported = true,
    }
}

fn parse<S: SlotSource>(src: &mut S, slot_size: u64) -> Result<Fit, Stop> {
    let mut hdr = [0u8; HEADER];
    src.read_at(0, &mut hdr)?;
    if be32(&hdr, 0) != FDT_MAGIC {
        return Err(Stop::Invalid);
    }
    let total = u64::from(be32(&hdr, 4));
    let (off_struct, off_strings) = (u64::from(be32(&hdr, 8)), u64::from(be32(&hdr, 12)));
    let (version, last_comp) = (be32(&hdr, 20), be32(&hdr, 24));
    let (size_strings, size_struct) = (be32(&hdr, 32), u64::from(be32(&hdr, 36)));
    if total < HEADER as u64 || total > slot_size || last_comp > 17 {
        return Err(Stop::Invalid);
    }
    if version < 17 {
        // No size_dt_struct; not produced by mkimage, not checked here.
        return Err(Stop::Unknown);
    }
    let struct_end = off_struct.checked_add(size_struct).ok_or(Stop::Invalid)?;
    let strings_end = off_strings.checked_add(u64::from(size_strings)).ok_or(Stop::Invalid)?;
    if off_struct < HEADER as u64 || off_strings < HEADER as u64 || off_struct % 4 != 0
        || struct_end > total || strings_end > total
    {
        return Err(Stop::Invalid);
    }
    if size_strings > MAX_STRINGS {
        return Err(Stop::Unknown);
    }
    let mut strings = vec![0u8; size_strings as usize];
    if !strings.is_empty() {
        src.read_at(off_strings, &mut strings)?;
    }

    let mut s = Stream { src, pos: off_struct, end: struct_end, buf: vec![0u8; CHUNK],
        buf_pos: 0, buf_len: 0 };
    let mut fit = Fit::default();
    let mut stack: Vec<Node> = Vec::new();
    let mut hash = Hash::default();
    let mut root_done = false;
    loop {
        match s.u32()? {
            1 => {
                let name = s.name()?;
                let node = match stack.last().copied() {
                    None if root_done || !name.is_empty() => return Err(Stop::Invalid),
                    None => Node::Root,
                    Some(Node::Root) if name == b"images" => {
                        if fit.images_seen { return Err(Stop::Unknown); }
                        fit.images_seen = true;
                        Node::Images
                    }
                    Some(Node::Root) if name == b"configurations" => {
                        if fit.configs_seen { return Err(Stop::Unknown); }
                        fit.configs_seen = true;
                        Node::Configs
                    }
                    Some(Node::Images) => {
                        if fit.images.len() >= MAX_IMAGES
                            || fit.images.iter().any(|i| i.name == name) {
                            return Err(Stop::Unknown);
                        }
                        fit.images.push(Image { name, ..Image::default() });
                        Node::Image(fit.images.len() - 1)
                    }
                    Some(Node::Image(i)) if name.starts_with(b"hash") => {
                        hash = Hash::default();
                        Node::Hash(i)
                    }
                    Some(Node::Image(i)) if name.starts_with(b"signature") => {
                        fit.images[i].signed = true;
                        Node::Other
                    }
                    Some(Node::Configs) => {
                        if fit.configs.len() >= MAX_CONFIGS
                            || fit.configs.iter().any(|c| c.name == name) {
                            return Err(Stop::Unknown);
                        }
                        fit.configs.push(Config { name, ..Config::default() });
                        Node::Config(fit.configs.len() - 1)
                    }
                    Some(_) => Node::Other,
                };
                if stack.len() >= MAX_DEPTH {
                    return Err(Stop::Unknown);
                }
                stack.push(node);
            }
            2 => {
                match stack.pop() {
                    None => return Err(Stop::Invalid),
                    Some(Node::Hash(i)) => finish_hash(&mut fit.images[i], core::mem::take(&mut hash)),
                    Some(Node::Root) => root_done = true,
                    Some(_) => {}
                }
            }
            3 => {
                let len = s.u32()?;
                let name = prop_name(&strings, s.u32()?)?;
                let at = stack.last().copied().ok_or(Stop::Invalid)?;
                let small = |s: &mut Stream<'_, S>| -> Result<Vec<u8>, Stop> {
                    if len > MAX_SMALL_PROP { return Err(Stop::Invalid); }
                    s.small(len)
                };
                match (at, name) {
                    (Node::Root, b"description") => {
                        fit.description = true;
                        s.take(u64::from(len), |_| {})?;
                    }
                    (Node::Image(i), b"data") => {
                        if fit.images[i].data_crc.is_some() { return Err(Stop::Invalid); }
                        fit.images[i].data_span = (s.pos, len);
                        let mut h = crc32fast::Hasher::new();
                        s.take(u64::from(len), |c| h.update(c))?;
                        fit.images[i].data_crc = Some(h.finalize());
                    }
                    (Node::Image(i), b"data-offset" | b"data-position" | b"data-size") => {
                        fit.images[i].external = true;
                        s.take(u64::from(len), |_| {})?;
                    }
                    (Node::Image(i), b"type") => {
                        fit.images[i].kind = Some(one_string(&small(&mut s)?).ok_or(Stop::Invalid)?);
                    }
                    (Node::Image(i), b"arch") => {
                        fit.images[i].arch = Some(one_string(&small(&mut s)?).ok_or(Stop::Invalid)?);
                    }
                    (Node::Hash(_), b"algo") => {
                        hash.algo = Some(one_string(&small(&mut s)?).ok_or(Stop::Invalid)?);
                    }
                    (Node::Hash(_), b"value") => {
                        if len > 64 { return Err(Stop::Invalid); }
                        hash.value = Some(s.small(len)?);
                    }
                    (Node::Configs, b"default") => {
                        fit.default = Some(one_string(&small(&mut s)?).ok_or(Stop::Invalid)?);
                    }
                    (Node::Config(c), b"kernel" | b"fdt" | b"ramdisk" | b"loadables" | b"firmware") => {
                        let list = string_list(&small(&mut s)?).ok_or(Stop::Invalid)?;
                        let cfg = &mut fit.configs[c];
                        *match name {
                            b"kernel" => &mut cfg.kernel,
                            b"fdt" => &mut cfg.fdt,
                            b"ramdisk" => &mut cfg.ramdisk,
                            b"loadables" => &mut cfg.loadables,
                            _ => &mut cfg.firmware,
                        } = list;
                    }
                    _ => s.take(u64::from(len), |_| {})?,
                }
                s.align4()?;
            }
            4 => {}
            9 => {
                if !stack.is_empty() || !root_done {
                    return Err(Stop::Invalid);
                }
                return Ok(fit);
            }
            _ => return Err(Stop::Invalid),
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Role {
    Kernel,
    Fdt,
    Ramdisk,
    Other,
}

fn decide(fit: &Fit) -> Verdict {
    if !fit.description || !fit.images_seen {
        return Verdict::Invalid;
    }
    let Some(default) = fit.default.as_ref() else { return Verdict::Invalid; };
    let Some(cfg) = fit.configs.iter().find(|c| &c.name == default) else {
        return Verdict::Invalid;
    };
    if cfg.kernel.len() != 1 {
        return Verdict::Invalid;
    }
    let mut unknown = false;
    let refs = [
        (Role::Kernel, &cfg.kernel), (Role::Fdt, &cfg.fdt), (Role::Ramdisk, &cfg.ramdisk),
        (Role::Other, &cfg.loadables), (Role::Other, &cfg.firmware),
    ];
    for (role, names) in refs {
        if role == Role::Ramdisk && names.len() > 1 {
            return Verdict::Invalid;
        }
        for name in names.iter() {
            let Some(img) = fit.images.iter().find(|i| &i.name == name) else {
                return Verdict::Invalid;
            };
            if img.hash_bad {
                return Verdict::Invalid;
            }
            if img.data_crc.is_none() && !img.external {
                return Verdict::Invalid;
            }
            let kind = img.kind.as_deref();
            let type_ok = match role {
                Role::Kernel => matches!(kind, Some(b"kernel" | b"kernel_noload"))
                    && img.arch.as_deref() == Some(&b"arm"[..]),
                Role::Fdt => kind == Some(&b"flat_dt"[..]),
                Role::Ramdisk => kind == Some(&b"ramdisk"[..]),
                Role::Other => kind.is_some(),
            };
            if !type_ok {
                return Verdict::Invalid;
            }
            if img.external || img.signed || img.hash_unsupported || !img.hash_ok {
                unknown = true;
            }
        }
    }
    if unknown { Verdict::Unknown } else { Verdict::Valid }
}

/// Validate one slot of `slot_size` bytes. Stateless; see [`FallbackScanner`].
pub(super) fn verify_fit<S: SlotSource>(src: &mut S, slot_size: u64) -> Verdict {
    match parse(src, slot_size) {
        Ok(fit) => decide(&fit),
        Err(Stop::Invalid) => Verdict::Invalid,
        Err(Stop::Unknown) => Verdict::Unknown,
    }
}

/// Logical-to-physical eraseblock map matching U-Boot `mtd read`: the k-th
/// logical block is the k-th good block of the partition.
struct BlockMap {
    blocks: u32,
    scanned: u32,
    good: Vec<u32>,
}

impl BlockMap {
    fn new(blocks: u32) -> Self {
        BlockMap { blocks, scanned: 0, good: Vec::new() }
    }

    fn physical(&mut self, logical: u32,
        mut is_bad: impl FnMut(u32) -> Result<bool, ()>) -> Result<u32, ReadError> {
        while self.good.len() as u32 <= logical {
            if self.scanned >= self.blocks {
                return Err(ReadError::PastEnd);
            }
            if !is_bad(self.scanned).map_err(|_| ReadError::Unknown)? {
                self.good.push(self.scanned);
            }
            self.scanned += 1;
        }
        Ok(self.good[logical as usize])
    }
}

// Linux include/uapi/mtd/mtd-abi.h.
const fn ioc(dir: u32, nr: u32, size: u32) -> libc::Ioctl {
    ((dir << 30) | (size << 16) | (b'M' as u32) << 8 | nr) as libc::Ioctl
}
const MTD_NANDFLASH: u8 = 4;
const MTD_MLCNANDFLASH: u8 = 8;
const MTD_CHAR_MAJOR: u64 = 90;
const MEMGETINFO: libc::Ioctl = ioc(2, 1, size_of::<MtdInfo>() as u32);
const MEMGETBADBLOCK: libc::Ioctl = ioc(1, 11, size_of::<i64>() as u32);
const ECCGETSTATS: libc::Ioctl = ioc(2, 18, size_of::<EccStats>() as u32);

#[repr(C)]
#[derive(Default)]
struct MtdInfo {
    kind: u8,
    flags: u32,
    size: u32,
    erasesize: u32,
    writesize: u32,
    oobsize: u32,
    padding: u64,
}

#[repr(C)]
#[derive(Default, Clone, Copy, PartialEq, Eq)]
struct EccStats {
    corrected: u32,
    failed: u32,
    badblocks: u32,
    bbtblocks: u32,
}

fn monotonic_ms() -> Option<u64> {
    let mut ts = core::mem::MaybeUninit::<libc::timespec>::uninit();
    if unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, ts.as_mut_ptr()) } != 0 {
        return None;
    }
    let ts = unsafe { ts.assume_init() };
    let sec = u64::try_from(ts.tv_sec).ok()?;
    let nsec = u64::try_from(ts.tv_nsec).ok()?;
    sec.checked_mul(1000)?.checked_add(nsec / 1_000_000)
}

fn dev_major_minor(dev: u64) -> (u64, u64) {
    let major = ((dev >> 8) & 0xfff) | ((dev >> 32) & !0xfff);
    let minor = (dev & 0xff) | ((dev >> 12) & !0xff);
    (major, minor)
}

/// Read-only `/dev/mtdN` slot with bad-block skipping and a deadline.
struct MtdSlot {
    fd: super::OwnedFd,
    erasesize: u32,
    map: BlockMap,
    started_ms: u64,
}

impl MtdSlot {
    fn open(number: u32, expected_size: u32) -> Result<(Self, EccStats), ()> {
        let started_ms = monotonic_ms().ok_or(())?;
        let path = alloc::format!("/dev/mtd{number}\0");
        let fd = super::OwnedFd(unsafe {
            libc::open(path.as_ptr().cast(), libc::O_RDONLY | libc::O_CLOEXEC | libc::O_NOFOLLOW)
        });
        if fd.0 < 0 {
            return Err(());
        }
        let st = super::fstat_fd(fd.0)?;
        let (major, minor) = dev_major_minor(st.st_rdev as u64);
        if (st.st_mode & libc::S_IFMT) != libc::S_IFCHR || major != MTD_CHAR_MAJOR
            || minor / 2 != u64::from(number)
        {
            return Err(());
        }
        let mut info = MtdInfo::default();
        if unsafe { libc::ioctl(fd.0, MEMGETINFO, &mut info) } < 0 {
            return Err(());
        }
        if !matches!(info.kind, MTD_NANDFLASH | MTD_MLCNANDFLASH) || info.size != expected_size
            || info.erasesize == 0 || info.writesize == 0 || info.size % info.erasesize != 0
        {
            return Err(());
        }
        let mut stats = EccStats::default();
        if unsafe { libc::ioctl(fd.0, ECCGETSTATS, &mut stats) } < 0 {
            return Err(());
        }
        let map = BlockMap::new(info.size / info.erasesize);
        Ok((MtdSlot { fd, erasesize: info.erasesize, map, started_ms }, stats))
    }

    fn ecc_stats(&self) -> Option<EccStats> {
        let mut stats = EccStats::default();
        (unsafe { libc::ioctl(self.fd.0, ECCGETSTATS, &mut stats) } >= 0).then_some(stats)
    }
}

impl SlotSource for MtdSlot {
    fn read_at(&mut self, offset: u64, buf: &mut [u8]) -> Result<(), ReadError> {
        let es = u64::from(self.erasesize);
        let fd = self.fd.0;
        let mut done = 0usize;
        while done < buf.len() {
            let off = offset + done as u64;
            let logical = u32::try_from(off / es).map_err(|_| ReadError::PastEnd)?;
            let phys = self.map.physical(logical, |block| {
                let mut at = i64::from(block) * es as i64;
                let r = unsafe { libc::ioctl(fd, MEMGETBADBLOCK, &mut at) };
                if r < 0 { Err(()) } else { Ok(r != 0) }
            })?;
            let within = off % es;
            let n = ((es - within) as usize).min(buf.len() - done);
            let at = u64::from(phys) * es + within;
            let r = unsafe {
                libc::pread(fd, buf[done..].as_mut_ptr().cast(), n,
                    libc::off_t::try_from(at).map_err(|_| ReadError::Unknown)?)
            };
            if r < 0 || r as usize != n {
                return Err(ReadError::Unknown);
            }
            done += n;
        }
        Ok(())
    }

    fn expired(&mut self) -> bool {
        monotonic_ms().is_none_or(|now| now.saturating_sub(self.started_ms) > DEADLINE_MS)
    }
}

/// Production check of `/dev/mtd{number}`. Any ECC counter movement during
/// the read (corrected, failed or bad blocks, possibly from another reader)
/// makes the result Unknown rather than trusting the bytes. Runs only in the
/// scan child.
fn verify_mtd_slot(number: u32, size: u32) -> Verdict {
    let Ok((mut slot, before)) = MtdSlot::open(number, size) else {
        return Verdict::Unknown;
    };
    let verdict = verify_fit(&mut slot, u64::from(size));
    if slot.expired() || slot.ecc_stats() != Some(before) {
        return Verdict::Unknown;
    }
    verdict
}

/// Identity of the slot contents a verdict was computed for.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct Fingerprint {
    number: u32,
    size: u32,
    head: u32,
    tail: u32,
}

/// crc32 of the first 4 KiB of the slot and of the last 4 KiB of the FIT
/// (by header totalsize, else of the slot). Two small reads.
fn fingerprint_of<S: SlotSource>(src: &mut S, size: u64) -> Result<(u32, u32), ReadError> {
    let mut buf = [0u8; CHUNK];
    let n = (CHUNK as u64).min(size) as usize;
    src.read_at(0, &mut buf[..n])?;
    let head = crc32fast::hash(&buf[..n]);
    let total = if n >= 8 && be32(&buf, 0) == FDT_MAGIC {
        u64::from(be32(&buf, 4)).min(size)
    } else {
        size
    };
    let start = total.saturating_sub(CHUNK as u64);
    let m = (total - start) as usize;
    src.read_at(start, &mut buf[..m])?;
    Ok((head, crc32fast::hash(&buf[..m])))
}

/// Device operations behind [`FallbackScanner`]; faked in tests.
pub(crate) trait ScanHost {
    /// Cheap read; None if it cannot be taken reliably.
    fn fingerprint(&mut self, number: u32, size: u32) -> Option<Fingerprint>;
    /// Start a background full scan; None if it could not start.
    fn spawn(&mut self, number: u32, size: u32) -> Option<i32>;
    /// Non-blocking: None while running, Some(verdict) once reaped.
    fn poll(&mut self, pid: i32) -> Option<Verdict>;
    fn kill(&mut self, pid: i32);
}

/// Production host: `/dev/mtdN` reads and a forked scan child.
pub(crate) struct MtdHost;

const EXIT_VALID: i32 = 10;
const EXIT_INVALID: i32 = 11;
const EXIT_UNKNOWN: i32 = 12;

impl ScanHost for MtdHost {
    fn fingerprint(&mut self, number: u32, size: u32) -> Option<Fingerprint> {
        let (mut slot, before) = MtdSlot::open(number, size).ok()?;
        let (head, tail) = fingerprint_of(&mut slot, u64::from(size)).ok()?;
        (!slot.expired() && slot.ecc_stats() == Some(before))
            .then_some(Fingerprint { number, size, head, tail })
    }

    fn spawn(&mut self, number: u32, size: u32) -> Option<i32> {
        let pid = unsafe { libc::fork() };
        if pid == 0 {
            // Child: drop inherited sockets (listener, client, netlink) so the
            // parent alone owns them, then run at lowest priority so audio and
            // the web thread win the CPU.
            unsafe {
                if libc::syscall(libc::SYS_close_range, 3u32, u32::MAX, 0u32) != 0 {
                    for fd in 3..1024 { libc::close(fd); }
                }
                libc::setpriority(libc::PRIO_PROCESS, 0, 19);
            }
            let code = match verify_mtd_slot(number, size) {
                Verdict::Valid => EXIT_VALID,
                Verdict::Invalid => EXIT_INVALID,
                Verdict::Unknown => EXIT_UNKNOWN,
            };
            unsafe { libc::_exit(code) }
        }
        (pid > 0).then_some(pid)
    }

    fn poll(&mut self, pid: i32) -> Option<Verdict> {
        let mut status = 0;
        match unsafe { libc::waitpid(pid, &mut status, libc::WNOHANG) } {
            0 => None,
            r if r == pid => Some(verdict_from_status(status)),
            // ECHILD or similar: nothing left to wait for.
            _ => Some(Verdict::Unknown),
        }
    }

    fn kill(&mut self, pid: i32) {
        unsafe { libc::kill(pid, libc::SIGKILL) };
    }
}

fn verdict_from_status(status: i32) -> Verdict {
    if !libc::WIFEXITED(status) {
        return Verdict::Unknown;
    }
    match libc::WEXITSTATUS(status) {
        EXIT_VALID => Verdict::Valid,
        EXIT_INVALID => Verdict::Invalid,
        _ => Verdict::Unknown,
    }
}

#[derive(Clone, Copy)]
struct Entry {
    fp: Fingerprint,
    verdict: Verdict,
    checked_ms: u64,
}

#[derive(Clone, Copy)]
struct Child {
    pid: i32,
    fp: Fingerprint,
    started_ms: u64,
    killed: bool,
}

/// Per-process, poll-safe `fallback_available` source (see module doc).
/// `now_ms` is the request's CLOCK_BOOTTIME milliseconds.
pub(crate) struct FallbackScanner<H: ScanHost = MtdHost> {
    host: H,
    entry: Option<Entry>,
    child: Option<Child>,
    last_spawn_ms: Option<u64>,
    last_fp: Option<(Fingerprint, u64)>,
}

impl FallbackScanner<MtdHost> {
    pub(crate) const fn new() -> Self {
        FallbackScanner::with_host(MtdHost)
    }
}

impl<H: ScanHost> FallbackScanner<H> {
    const fn with_host(host: H) -> Self {
        FallbackScanner { host, entry: None, child: None, last_spawn_ms: None, last_fp: None }
    }

    fn reap(&mut self, now_ms: u64) {
        let Some(child) = self.child.as_mut() else { return };
        let Some(verdict) = self.host.poll(child.pid) else {
            if !child.killed && now_ms.saturating_sub(child.started_ms) >= CHILD_KILL_MS {
                self.host.kill(child.pid);
                child.killed = true;
            }
            return;
        };
        let child = *child;
        self.child = None;
        if child.killed || verdict == Verdict::Unknown {
            return;
        }
        // Keep the verdict only if the slot did not change during the scan.
        let fp = child.fp;
        let now_fp = self.host.fingerprint(fp.number, fp.size);
        self.last_fp = now_fp.map(|f| (f, now_ms));
        if now_fp == Some(fp) {
            self.entry = Some(Entry { fp, verdict, checked_ms: child.started_ms });
        }
    }

    /// `fallback_available` for `/dev/mtd{number}` of `size` bytes.
    pub(super) fn lookup(&mut self, now_ms: u64, number: u32, size: u32) -> Option<bool> {
        self.reap(now_ms);
        let fp = match self.last_fp {
            Some((fp, taken)) if fp.number == number && fp.size == size
                && now_ms.checked_sub(taken).is_some_and(|d| d < FINGERPRINT_MS) => fp,
            _ => {
                let fp = self.host.fingerprint(number, size);
                self.last_fp = fp.map(|f| (f, now_ms));
                fp?
            }
        };
        let age = |e: &Entry| now_ms.checked_sub(e.checked_ms);
        self.entry = self.entry.filter(|e| e.fp == fp && age(e).is_some_and(|a| a < MAX_AGE_MS));
        let due = self.entry.is_none_or(|e| age(&e).is_none_or(|a| a >= RECHECK_MS));
        let allowed = self.last_spawn_ms
            .is_none_or(|t| now_ms.checked_sub(t).is_some_and(|d| d >= RECHECK_MS));
        if due && allowed && self.child.is_none() {
            self.last_spawn_ms = Some(now_ms);
            if let Some(pid) = self.host.spawn(number, size) {
                self.child = Some(Child { pid, fp, started_ms: now_ms, killed: false });
            }
        }
        self.entry.and_then(|e| e.verdict.available())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::vec::Vec;

    struct Mem {
        data: Vec<u8>,
        fail_at: Option<u64>,
        reads_left: Option<u32>,
    }
    impl Mem {
        fn new(data: Vec<u8>) -> Self { Mem { data, fail_at: None, reads_left: None } }
    }
    impl SlotSource for Mem {
        fn read_at(&mut self, offset: u64, buf: &mut [u8]) -> Result<(), ReadError> {
            if self.fail_at.is_some_and(|f| f >= offset && f < offset + buf.len() as u64) {
                return Err(ReadError::Unknown);
            }
            let end = offset as usize + buf.len();
            if end > self.data.len() {
                return Err(ReadError::PastEnd);
            }
            buf.copy_from_slice(&self.data[offset as usize..end]);
            Ok(())
        }
        fn expired(&mut self) -> bool {
            match self.reads_left.as_mut() {
                Some(0) => true,
                Some(n) => { *n -= 1; false }
                None => false,
            }
        }
    }

    /// Minimal FDT writer (version 17, dtc/mkimage block order).
    #[derive(Default)]
    struct Fdt { st: Vec<u8>, strings: Vec<u8> }
    impl Fdt {
        fn tok(&mut self, t: u32) { self.st.extend_from_slice(&t.to_be_bytes()); }
        fn pad(&mut self) { while self.st.len() % 4 != 0 { self.st.push(0); } }
        fn begin(&mut self, name: &str) -> &mut Self {
            self.tok(1); self.st.extend_from_slice(name.as_bytes()); self.st.push(0); self.pad(); self
        }
        fn end(&mut self) -> &mut Self { self.tok(2); self }
        fn prop(&mut self, name: &str, v: &[u8]) -> &mut Self {
            let mut key = Vec::from(name.as_bytes()); key.push(0);
            let off = match self.strings.windows(key.len()).position(|w| w == key.as_slice()) {
                Some(o) => o,
                None => { let o = self.strings.len(); self.strings.extend_from_slice(&key); o }
            };
            self.tok(3);
            self.tok(v.len() as u32);
            self.tok(off as u32);
            self.st.extend_from_slice(v); self.pad(); self
        }
        fn s(&mut self, name: &str, v: &str) -> &mut Self {
            let mut b = Vec::from(v.as_bytes()); b.push(0); self.prop(name, &b)
        }
        fn finish(mut self) -> Vec<u8> {
            self.tok(9);
            let off_struct = 40 + 16; // header + empty reserve map
            let off_strings = off_struct + self.st.len();
            let total = off_strings + self.strings.len();
            let mut out = Vec::new();
            for v in [FDT_MAGIC, total as u32, off_struct as u32, off_strings as u32, 40, 17, 16, 0,
                self.strings.len() as u32, self.st.len() as u32] {
                out.extend_from_slice(&v.to_be_bytes());
            }
            out.extend_from_slice(&[0u8; 16]);
            out.extend_from_slice(&self.st);
            out.extend_from_slice(&self.strings);
            out
        }
    }

    struct Img<'a> { name: &'a str, kind: &'a str, arch: Option<&'a str>, data: Vec<u8>,
        algo: &'a str, crc: Option<u32> }

    fn fit_with(images: &[Img<'_>], conf: &[(&str, &str)], default: Option<&str>,
        extra: impl FnOnce(&mut Fdt)) -> Vec<u8> {
        let mut f = Fdt::default();
        f.begin("").s("description", "C2A fitImage");
        f.begin("images");
        for img in images {
            f.begin(img.name).s("type", img.kind);
            if let Some(a) = img.arch { f.s("arch", a); }
            f.s("compression", "none").prop("data", &img.data);
            let crc = img.crc.unwrap_or_else(|| crc32fast::hash(&img.data));
            f.begin("hash-1").s("algo", img.algo).prop("value", &crc.to_be_bytes()).end();
            f.end();
        }
        f.end();
        f.begin("configurations");
        if let Some(d) = default { f.s("default", d); }
        f.begin("conf-1");
        for (k, v) in conf { f.s(k, v); }
        f.end().end();
        extra(&mut f);
        f.end();
        f.finish()
    }

    fn images() -> Vec<Img<'static>> {
        vec![
            Img { name: "kernel-1", kind: "kernel", arch: Some("arm"),
                data: (0..20_000u32).map(|i| (i * 7) as u8).collect(), algo: "crc32", crc: None },
            Img { name: "fdt-1", kind: "flat_dt", arch: Some("arm"), data: vec![0xd0; 700],
                algo: "crc32", crc: None },
            Img { name: "ramdisk-1", kind: "ramdisk", arch: Some("arm"),
                data: (0..9000u32).map(|i| (i % 251) as u8).collect(), algo: "crc32", crc: None },
        ]
    }
    const CONF: [(&str, &str); 3] = [("kernel", "kernel-1"), ("fdt", "fdt-1"), ("ramdisk", "ramdisk-1")];
    const SLOT: u64 = 16 << 20;

    fn good() -> Vec<u8> { fit_with(&images(), &CONF, Some("conf-1"), |_| {}) }
    fn verdict(raw: Vec<u8>) -> Verdict { verify_fit(&mut Mem::new(raw), SLOT) }

    #[test]
    fn valid_fit_with_matching_crc32_is_available() {
        assert_eq!(verdict(good()), Verdict::Valid);
        assert_eq!(Verdict::Valid.available(), Some(true));
        // Bytes after totalsize (rest of the slot) are not part of the FIT.
        let mut padded = good();
        padded.extend_from_slice(&[0xff; 4096]);
        assert_eq!(verdict(padded), Verdict::Valid);
    }

    #[test]
    fn definitive_defects_are_not_available() {
        // Corrupted image data: crc32 mismatch.
        let mut raw = good();
        let at = raw.windows(4).position(|w| w == [0, 7, 14, 21]).unwrap();
        raw[at + 100] ^= 1;
        assert_eq!(verdict(raw), Verdict::Invalid);
        assert_eq!(Verdict::Invalid.available(), Some(false));
        // Erased slot, wrong magic, oversize header, truncated slot.
        assert_eq!(verdict(vec![0xff; 8192]), Verdict::Invalid);
        let mut raw = good(); raw[4..8].copy_from_slice(&(SLOT as u32 + 1).to_be_bytes());
        assert_eq!(verdict(raw), Verdict::Invalid);
        let mut raw = good(); raw.truncate(raw.len() / 2);
        assert_eq!(verdict(raw), Verdict::Invalid);
        // Structure: no default configuration, unknown default, missing image.
        assert_eq!(verdict(fit_with(&images(), &CONF, None, |_| {})), Verdict::Invalid);
        assert_eq!(verdict(fit_with(&images(), &CONF, Some("conf-9"), |_| {})), Verdict::Invalid);
        assert_eq!(verdict(fit_with(&images(), &[("kernel", "kernel-1"), ("fdt", "fdt-9")],
            Some("conf-1"), |_| {})), Verdict::Invalid);
        assert_eq!(verdict(fit_with(&images(), &[("fdt", "fdt-1")], Some("conf-1"), |_| {})),
            Verdict::Invalid);
        // Wrong type or kernel arch.
        let mut imgs = images(); imgs[0].arch = Some("arm64");
        assert_eq!(verdict(fit_with(&imgs, &CONF, Some("conf-1"), |_| {})), Verdict::Invalid);
        let mut imgs = images(); imgs[1].kind = "ramdisk";
        assert_eq!(verdict(fit_with(&imgs, &CONF, Some("conf-1"), |_| {})), Verdict::Invalid);
        // An unreferenced image with a bad hash does not matter to bootm.
        let mut imgs = images(); imgs[2].crc = Some(1);
        assert_eq!(verdict(fit_with(&imgs, &CONF[..2], Some("conf-1"), |_| {})), Verdict::Valid);
        assert_eq!(verdict(fit_with(&imgs, &CONF, Some("conf-1"), |_| {})), Verdict::Invalid);
        // Bad blocks moving the FIT past the slot end.
        let mut m = Mem::new(good()); m.data.truncate(100);
        assert_eq!(verify_fit(&mut m, SLOT), Verdict::Invalid);
    }

    #[test]
    fn unverifiable_slots_stay_unknown() {
        let mut imgs = images(); imgs[0].algo = "sha1";
        assert_eq!(verdict(fit_with(&imgs, &CONF, Some("conf-1"), |_| {})), Verdict::Unknown);
        assert_eq!(Verdict::Unknown.available(), None);
        // A hash mismatch still wins over an unsupported algorithm elsewhere.
        imgs[1].crc = Some(5);
        assert_eq!(verdict(fit_with(&imgs, &CONF, Some("conf-1"), |_| {})), Verdict::Invalid);
        // Signature nodes are not verified here.
        let raw = fit_with(&images(), &CONF, Some("conf-1"), |_| {});
        let signed = {
            let mut f = Fdt::default();
            f.begin("").s("description", "x").begin("images");
            for img in images() {
                f.begin(img.name).s("type", img.kind).s("arch", "arm").prop("data", &img.data);
                f.begin("hash-1").s("algo", "crc32").prop("value", &crc32fast::hash(&img.data).to_be_bytes()).end();
                f.begin("signature-1").s("algo", "sha256,rsa2048").end();
                f.end();
            }
            f.end().begin("configurations").s("default", "conf-1").begin("conf-1");
            for (k, v) in CONF { f.s(k, v); }
            f.end().end().end();
            f.finish()
        };
        assert_eq!(verdict(raw), Verdict::Valid);
        assert_eq!(verdict(signed), Verdict::Unknown);
        // Read errors and the deadline are not evidence about the image.
        let mut m = Mem::new(good()); m.fail_at = Some(10_000);
        assert_eq!(verify_fit(&mut m, SLOT), Verdict::Unknown);
        let mut m = Mem::new(good()); m.reads_left = Some(2);
        assert_eq!(verify_fit(&mut m, SLOT), Verdict::Unknown);
        // Older FDT versions are outside the checked format.
        let mut raw = good(); raw[20..24].copy_from_slice(&16u32.to_be_bytes());
        assert_eq!(verdict(raw), Verdict::Unknown);
    }

    #[test]
    fn verify_fit_is_stateless_across_rewrites() {
        let mut m = Mem::new(good());
        assert_eq!(verify_fit(&mut m, SLOT), Verdict::Valid);
        let at = m.data.windows(4).position(|w| w == [0, 7, 14, 21]).unwrap();
        m.data[at + 5] ^= 0x80;
        assert_eq!(verify_fit(&mut m, SLOT), Verdict::Invalid);
        m.data = good();
        assert_eq!(verify_fit(&mut m, SLOT), Verdict::Valid);
        m.data = vec![0xff; 4096];
        assert_eq!(verify_fit(&mut m, SLOT), Verdict::Invalid);
    }

    /// Real production fitImage, supplied out of tree (not checked in):
    /// CATPLAY_FIT_FIXTURE or /tmp/catplay1112.ZigtA2/fitImage, sha256
    /// eac5bd3bb43f73ee37987ff5aeaff6517f08d9ed7b7ea04354d2cb799a46a8ee.
    #[test]
    fn production_fit_image_fixture_validates_and_corruption_is_rejected() {
        let path = std::env::var("CATPLAY_FIT_FIXTURE")
            .unwrap_or_else(|_| String::from("/tmp/catplay1112.ZigtA2/fitImage"));
        let Ok(raw) = std::fs::read(&path) else {
            std::eprintln!("skip: no fixture at {path}");
            return;
        };
        assert_eq!(be32(&raw, 0), FDT_MAGIC);
        let total = u64::from(be32(&raw, 4));
        assert!(total <= SLOT && total <= raw.len() as u64, "FIT must fit the 16 MiB slot");
        let fit = parse(&mut Mem::new(raw.clone()), SLOT).ok().expect("fixture parses");
        for img in &fit.images {
            std::eprintln!("image {} type={:?} arch={:?} data@{:#x}+{:#x} hash_ok={}",
                String::from_utf8_lossy(&img.name),
                img.kind.as_deref().map(String::from_utf8_lossy),
                img.arch.as_deref().map(String::from_utf8_lossy),
                img.data_span.0, img.data_span.1, img.hash_ok);
        }
        let cfg = fit.configs.iter().find(|c| Some(&c.name) == fit.default.as_ref()).unwrap();
        let kernel = fit.images.iter().find(|i| i.name == cfg.kernel[0]).unwrap();
        assert_eq!(kernel.arch.as_deref(), Some(&b"arm"[..]));
        let started = std::time::Instant::now();
        assert_eq!(verify_fit(&mut Mem::new(raw.clone()), SLOT), Verdict::Valid);
        std::eprintln!("verify_fit {} bytes in memory: {:?}", total, started.elapsed());
        let mut padded = raw.clone();
        padded.resize(SLOT as usize, 0xff);
        assert_eq!(verify_fit(&mut Mem::new(padded.clone()), SLOT), Verdict::Valid);
        assert!(fingerprint_of(&mut Mem::new(padded), SLOT).is_ok());
        // In-memory corruption of each referenced image's data is Invalid.
        let used: Vec<&Image> = fit.images.iter()
            .filter(|i| [&cfg.kernel, &cfg.fdt, &cfg.ramdisk, &cfg.loadables, &cfg.firmware]
                .iter().any(|l| l.contains(&i.name)))
            .collect();
        assert!(!used.is_empty());
        for img in used {
            let (at, len) = img.data_span;
            assert!(len > 0);
            let mut bad = raw.clone();
            bad[(at + u64::from(len) / 2) as usize] ^= 0x01;
            assert_eq!(verify_fit(&mut Mem::new(bad), SLOT), Verdict::Invalid);
        }
        // Truncated slot and erased header are Invalid; a read error is Unknown.
        assert_eq!(verify_fit(&mut Mem::new(raw[..raw.len() / 2].to_vec()), SLOT), Verdict::Invalid);
        let mut m = Mem::new(raw.clone()); m.fail_at = Some(total / 2);
        assert_eq!(verify_fit(&mut m, SLOT), Verdict::Unknown);
    }

    #[derive(Default)]
    struct FakeHost {
        content: u32,
        fp_fail: bool,
        fp_reads: u32,
        spawns: Vec<(u32, u32)>,
        result: Option<Verdict>,
        kills: u32,
    }
    impl ScanHost for FakeHost {
        fn fingerprint(&mut self, number: u32, size: u32) -> Option<Fingerprint> {
            self.fp_reads += 1;
            (!self.fp_fail).then_some(Fingerprint { number, size, head: self.content, tail: 0 })
        }
        fn spawn(&mut self, number: u32, size: u32) -> Option<i32> {
            self.spawns.push((number, size));
            Some(100 + self.spawns.len() as i32)
        }
        fn poll(&mut self, _pid: i32) -> Option<Verdict> { self.result.take() }
        fn kill(&mut self, _pid: i32) { self.kills += 1; }
    }
    const MIN: u64 = 60_000;

    #[test]
    fn scanner_runs_full_scans_off_thread_at_most_once_per_interval() {
        let mut sc = FallbackScanner::with_host(FakeHost::default());
        // First poll: null, one background scan started.
        assert_eq!(sc.lookup(MIN, 5, 1 << 24), None);
        assert_eq!(sc.host.spawns, [(5, 1 << 24)]);
        // Polling every second while it runs: no second scan, one fingerprint.
        for t in 1..=20 { assert_eq!(sc.lookup(MIN + t * 1000, 5, 1 << 24), None); }
        assert_eq!(sc.host.spawns.len(), 1);
        assert_eq!(sc.host.fp_reads, 1);
        assert_eq!(sc.host.kills, 0);
        // Completion is reaped on the next poll and served.
        sc.host.result = Some(Verdict::Valid);
        assert_eq!(sc.lookup(MIN + 21_000, 5, 1 << 24), Some(true));
        for t in 22..300 { assert_eq!(sc.lookup(MIN + t * 1000, 5, 1 << 24), Some(true)); }
        assert_eq!(sc.host.spawns.len(), 1);
        // Fingerprints are throttled to one per FINGERPRINT_MS.
        assert!(sc.host.fp_reads <= 2 + 300 / 60);
        // After RECHECK_MS a refresh starts while the current verdict is served.
        assert_eq!(sc.lookup(MIN + RECHECK_MS, 5, 1 << 24), Some(true));
        assert_eq!(sc.host.spawns.len(), 2);
        sc.host.result = Some(Verdict::Invalid);
        assert_eq!(sc.lookup(MIN + RECHECK_MS + 1000, 5, 1 << 24), Some(false));
    }

    #[test]
    fn scanner_never_serves_a_rewritten_or_aged_slot() {
        let mut sc = FallbackScanner::with_host(FakeHost::default());
        assert_eq!(sc.lookup(MIN, 5, 1 << 24), None);
        sc.host.result = Some(Verdict::Valid);
        assert_eq!(sc.lookup(MIN + 1000, 5, 1 << 24), Some(true));
        // `ota` rewrites the slot: null once the fingerprint is re-read, and
        // no rescan before RECHECK_MS since the last one.
        sc.host.content = 1;
        assert_eq!(sc.lookup(MIN + FINGERPRINT_MS + 1000, 5, 1 << 24), None);
        assert_eq!(sc.host.spawns.len(), 1);
        assert_eq!(sc.lookup(MIN + RECHECK_MS, 5, 1 << 24), None);
        assert_eq!(sc.host.spawns.len(), 2);
        // Slot changes while the child scans: the verdict is discarded.
        sc.host.result = Some(Verdict::Valid);
        sc.host.content = 2;
        assert_eq!(sc.lookup(MIN + RECHECK_MS + 1000, 5, 1 << 24), None);
        // Unknown results are never stored; a different partition is a new key.
        let mut sc = FallbackScanner::with_host(FakeHost::default());
        assert_eq!(sc.lookup(MIN, 5, 1 << 24), None);
        sc.host.result = Some(Verdict::Unknown);
        assert_eq!(sc.lookup(MIN + 1000, 5, 1 << 24), None);
        assert_eq!(sc.host.spawns.len(), 1);
        // Verdicts expire after MAX_AGE_MS even if unchanged and unrefreshed.
        let mut sc = FallbackScanner::with_host(FakeHost::default());
        sc.lookup(MIN, 5, 1 << 24);
        sc.host.result = Some(Verdict::Invalid);
        assert_eq!(sc.lookup(MIN + 1000, 5, 1 << 24), Some(false));
        sc.last_spawn_ms = Some(MIN + MAX_AGE_MS);
        assert_eq!(sc.lookup(MIN + MAX_AGE_MS + 1, 5, 1 << 24), None);
        // Unreadable fingerprint: null and no scan.
        let mut sc = FallbackScanner::with_host(FakeHost { fp_fail: true, ..FakeHost::default() });
        assert_eq!(sc.lookup(MIN, 5, 1 << 24), None);
        assert!(sc.host.spawns.is_empty());
    }

    #[test]
    fn scanner_kills_a_stuck_child_and_ignores_its_result() {
        let mut sc = FallbackScanner::with_host(FakeHost::default());
        sc.lookup(MIN, 5, 1 << 24);
        assert_eq!(sc.lookup(MIN + CHILD_KILL_MS, 5, 1 << 24), None);
        assert_eq!(sc.host.kills, 1);
        assert_eq!(sc.lookup(MIN + CHILD_KILL_MS + 1000, 5, 1 << 24), None);
        assert_eq!(sc.host.kills, 1);
        sc.host.result = Some(Verdict::Valid);
        assert_eq!(sc.lookup(MIN + CHILD_KILL_MS + 2000, 5, 1 << 24), None);
        assert!(sc.child.is_none());
        // Exit status mapping: only the dedicated codes count; signals do not.
        assert_eq!(verdict_from_status(EXIT_VALID << 8), Verdict::Valid);
        assert_eq!(verdict_from_status(EXIT_INVALID << 8), Verdict::Invalid);
        assert_eq!(verdict_from_status(EXIT_UNKNOWN << 8), Verdict::Unknown);
        assert_eq!(verdict_from_status(1 << 8), Verdict::Unknown);
        assert_eq!(verdict_from_status(libc::SIGKILL), Verdict::Unknown);
    }

    #[test]
    fn real_scan_child_reports_through_exit_status_only() {
        // No such device: the child's open fails, it exits Unknown, and the
        // parent reaps it without blocking.
        let mut host = MtdHost;
        assert_eq!(host.fingerprint(999_999, 1 << 24), None);
        let pid = host.spawn(999_999, 1 << 24).expect("fork");
        let started = std::time::Instant::now();
        let verdict = loop {
            if let Some(v) = host.poll(pid) { break v; }
            assert!(started.elapsed() < std::time::Duration::from_secs(10));
            std::thread::sleep(std::time::Duration::from_millis(5));
        };
        assert_eq!(verdict, Verdict::Unknown);
        // Already reaped: a further poll does not report a fresh verdict.
        assert_eq!(host.poll(pid), Some(Verdict::Unknown));
    }

    #[test]
    fn fingerprint_covers_fit_head_and_tail() {
        let mut slot = good();
        slot.resize(64 * 1024, 0xff);
        let base = fingerprint_of(&mut Mem::new(slot.clone()), slot.len() as u64).unwrap();
        let total = be32(&slot, 4) as usize;
        for at in [100, total - 10] {
            let mut changed = slot.clone(); changed[at] ^= 1;
            assert_ne!(fingerprint_of(&mut Mem::new(changed), slot.len() as u64).unwrap(), base);
        }
        // Bytes after totalsize are outside the FIT and the fingerprint.
        let mut after = slot.clone(); after[total + 10] ^= 1;
        assert_eq!(fingerprint_of(&mut Mem::new(after), slot.len() as u64).unwrap(), base);
        // Erased slot still fingerprints (whole-slot tail).
        assert!(fingerprint_of(&mut Mem::new(vec![0xff; 8192]), 8192).is_ok());
    }

    #[test]
    fn block_map_skips_bad_blocks_like_uboot_mtd_read() {
        let bad = [1u32, 2, 5];
        let mut map = BlockMap::new(6);
        let mut probe = |b: u32| Ok(bad.contains(&b));
        assert_eq!(map.physical(0, &mut probe), Ok(0));
        assert_eq!(map.physical(1, &mut probe), Ok(3));
        assert_eq!(map.physical(2, &mut probe), Ok(4));
        assert_eq!(map.physical(3, &mut probe), Err(ReadError::PastEnd));
        let mut map = BlockMap::new(6);
        assert_eq!(map.physical(0, |_| Err(())), Err(ReadError::Unknown));
        assert_eq!(dev_major_minor((90 << 8) | 6), (90, 6));
    }
}
