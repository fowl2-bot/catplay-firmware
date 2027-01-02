//! Offline-compiled, fail-closed `#![no_std]` device-console route handlers.
//!
//! Covers optional same-origin routes for:
//! - `GET /api/v1/events` (bounded 128-event RAM ring / private snapshot)
//! - `GET /api/v1/diagnostics/headunit` (existing `HeadUnitDiagnosticsV1` DTO)
//! - `GET /api/v1/media/now-playing` (bounded redacted iAP2 Now Playing summary)
//! - `GET /api/v1/diagnostics/wifi` (platform-grounded radio metrics)
//! - `GET /api/v1/firmware` (sanitized build/version/storage metadata)
//! - `GET /api/v1/actions` & `POST /api/v1/actions/{id}` (safe local-only actions)
//!
//! Default plaintext listeners pass no context; explicit AP-bound opt-in
//! supplies only read-only context for a closed GET allowlist. Unwired callers fail
//! closed (`503 Service Unavailable` on optional GET routes, `403 Forbidden`
//! on action POST routes). Never fabricate telemetry, log raw phone/device
//! identifiers, or trigger live commands in tests.

mod deep;
pub(super) mod wifi_monitor;
mod fit_check;
pub(super) use fit_check::FallbackScanner;

pub(super) fn read_boot_clock() -> Result<(i64, u64), ()> { deep::read_boot_clock() }

pub(super) fn resolve_production_udc_dir() -> Option<&'static CStr> {
    deep::resolve_production_udc_dir()
}

extern crate alloc;
extern crate libc;

use alloc::{borrow::Cow, format, string::String, vec::Vec};
use core::{ffi::CStr, mem::MaybeUninit};
use serde::{Deserialize, Deserializer, Serialize};
use time::{OffsetDateTime, format_description::well_known::Rfc3339};

use crate::{Radio, SystemUtil, boot::boot_platform::BootPlatform};

use super::{HttpRequest, RouteResponse};

pub const MAX_EVENTS_BYTES: usize = 16 * 1024;
pub const MAX_HEADUNIT_BYTES: usize = 16 * 1024;
pub const MAX_NOW_PLAYING_BYTES: usize = 2 * 1024;
pub const MAX_ALBUM_ART_METADATA_BYTES: usize = 1024;
pub const MAX_ALBUM_ART_BYTES: usize = 262_144;
pub const MAX_BT_METRICS_BYTES: usize = 4 * 1024;
pub const MAX_UNKNOWN_PROTOCOL_BYTES: usize = 16 * 1024;
pub const MAX_WIFI_BYTES: usize = 4 * 1024;
pub const MAX_FIRMWARE_BYTES: usize = 4 * 1024;
pub const MAX_ACTIONS_BYTES: usize = 2 * 1024;
pub const MAX_EVENTS: usize = 128;
pub const MAX_UPTIME_MS: u64 = 1_000_000_000_000;
const MAX_DISPLAYS: usize = 4;
const MAX_HID_DEVICES: u8 = 64;
const MAX_STORAGE_BYTES: u64 = 1_099_511_627_776;
const MAX_AGE_SECS: i64 = 60;
const FUTURE_SLOP_SECS: i64 = 5;

const COOLDOWN_NON_REBOOT_MS: u64 = 10_000;
const COOLDOWN_DISRUPTIVE_MS: u64 = 30_000;
const COOLDOWN_GLOBAL_MS: u64 = 2_000;
/// Watchdog fallback only: a quick-action child still running this long after
/// spawn (normal sequences take about 1-5s) has its process group killed. The
/// guard is still released only once the child is actually reaped.
const QUICK_ACTION_WATCHDOG_MS: u64 = 120_000;

#[derive(Debug)]
struct RequiredNullable<T> {
    value: Option<T>,
    present: bool,
}

impl<T> Default for RequiredNullable<T> {
    fn default() -> Self {
        Self {
            value: None,
            present: false,
        }
    }
}

impl<'de, T: Deserialize<'de>> Deserialize<'de> for RequiredNullable<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let value = Option::<T>::deserialize(deserializer)?;
        Ok(Self {
            value,
            present: true,
        })
    }
}

struct OwnedFd(libc::c_int);

impl Drop for OwnedFd {
    fn drop(&mut self) {
        unsafe { libc::close(self.0) };
    }
}

fn fstat_fd(fd: libc::c_int) -> Result<libc::stat, ()> {
    let mut st = MaybeUninit::<libc::stat>::uninit();
    if unsafe { libc::fstat(fd, st.as_mut_ptr()) } != 0 {
        return Err(());
    }
    Ok(unsafe { st.assume_init() })
}

/// Reads a private `0600` regular snapshot inside a `0700` owned directory.
/// Rejects symlinks, hardlinks, wrong owner UID, wrong modes, oversized files,
/// future mtimes and concurrent in-place overwrites. A maximum mtime age is
/// enforced only when `max_age_secs` is supplied; boot-boundary validation
/// still requires `now` when `boot_elapsed_ms` is supplied.
fn read_private_snapshot(
    dir: &CStr,
    filename: &CStr,
    uid: libc::uid_t,
    now: Option<i64>,
    boot_elapsed_ms: Option<u64>,
    max_age_secs: Option<i64>,
    max_bytes: usize,
) -> Result<Vec<u8>, ()> {
    let parent = OwnedFd(unsafe {
        libc::open(
            dir.as_ptr(),
            libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC,
        )
    });
    if parent.0 < 0 {
        return Err(());
    }
    let parent_st = fstat_fd(parent.0)?;
    if parent_st.st_uid != uid
        || (parent_st.st_mode & libc::S_IFMT) != libc::S_IFDIR
        || (parent_st.st_mode & 0o7777) != 0o700
    {
        return Err(());
    }

    let fd = OwnedFd(unsafe {
        libc::openat(
            parent.0,
            filename.as_ptr(),
            libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_CLOEXEC | libc::O_NONBLOCK,
        )
    });
    if fd.0 < 0 {
        return Err(());
    }
    let before = fstat_fd(fd.0)?;
    if before.st_uid != uid
        || (before.st_mode & libc::S_IFMT) != libc::S_IFREG
        || (before.st_mode & 0o7777) != 0o600
        || before.st_nlink != 1
        || !(1..=max_bytes as i64).contains(&before.st_size)
    {
        return Err(());
    }
    if let Some(now_ts) = now {
        let age = now_ts.checked_sub(i64::from(before.st_mtime)).ok_or(())?;
        if age < -FUTURE_SLOP_SECS || max_age_secs.is_some_and(|max_age| age > max_age) {
            return Err(());
        }
        if let Some(elapsed_ms) = boot_elapsed_ms {
            // `now_monotonic_ms` must be CLOCK_BOOTTIME for this host. Reject
            // files from a previous boot even if they are less than 60s old.
            // Round boot uptime up to a second, allowing only timestamp
            // granularity, not a discretionary cross-boot grace period.
            let elapsed_secs = i64::try_from(elapsed_ms.div_ceil(1000)).map_err(|_| ())?;
            let boot_epoch = now_ts.checked_sub(elapsed_secs).ok_or(())?;
            if i64::from(before.st_mtime) < boot_epoch {
                return Err(());
            }
        }
    } else if boot_elapsed_ms.is_some() {
        // A boot boundary without wall-clock time cannot be validated.
        return Err(());
    }

    let mut buf = alloc::vec![0u8; before.st_size as usize];
    let mut done = 0usize;
    while done < buf.len() {
        let n = unsafe { libc::read(fd.0, buf[done..].as_mut_ptr().cast(), buf.len() - done) };
        if n <= 0 {
            return Err(());
        }
        done += n as usize;
    }

    let after = fstat_fd(fd.0)?;
    if after.st_ino != before.st_ino
        || after.st_size != before.st_size
        || after.st_mtime != before.st_mtime
    {
        return Err(());
    }
    Ok(buf)
}

fn parse_rfc3339(value: &str) -> Result<i64, ()> {
    if value.is_empty() || value.len() > 35 || !value.is_ascii() {
        return Err(());
    }
    OffsetDateTime::parse(value, &Rfc3339)
        .map(|stamp| stamp.unix_timestamp())
        .map_err(|_| ())
}

fn check_freshness(sampled_at: &str, now: i64) -> Result<(), ()> {
    let ts = parse_rfc3339(sampled_at)?;
    let age = now.checked_sub(ts).ok_or(())?;
    if !(-FUTURE_SLOP_SECS..=MAX_AGE_SECS).contains(&age) {
        return Err(());
    }
    Ok(())
}

// ---------------------------------------------------------------------------
// Feature 1: Bounded 128-event RAM flight recorder (/api/v1/events)
// ---------------------------------------------------------------------------

#[derive(Copy, Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum EventSource {
    Usb,
    Phone,
    Wifi,
    Display,
    Service,
    Error,
}

#[derive(Copy, Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum EventState {
    Unknown,
    Connecting,
    Connected,
    Disconnected,
    Active,
    Inactive,
    Unavailable,
    Failed,
    Recovered,
}

#[derive(Copy, Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum EventReason {
    None,
    NotReported,
    Timeout,
    LinkLost,
    UsbDetached,
    PeerReset,
    ServiceRestart,
    ProtocolError,
}

#[derive(Copy, Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FlightEvent {
    pub seq: u32,
    pub uptime_ms: u64,
    pub source: EventSource,
    pub state: EventState,
    pub reason: EventReason,
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct EventsDocument {
    schema_version: u8,
    truncated: bool,
    events: Vec<FlightEvent>,
}

/// Fixed-memory 128-slot ring buffer for categorical connection transitions.
/// No wall clock, raw logs, phone IDs, MACs, or dynamic slot growth.
#[allow(dead_code)]
pub struct EventRing {
    slots: [Option<FlightEvent>; MAX_EVENTS],
    head: usize,
    len: usize,
    next_seq: u32,
    last_uptime_ms: u64,
    truncated: bool,
}

impl Default for EventRing {
    fn default() -> Self {
        Self::new()
    }
}

#[allow(dead_code)]
impl EventRing {
    pub const fn new() -> Self {
        Self {
            slots: [None; MAX_EVENTS],
            head: 0,
            len: 0,
            next_seq: 1,
            last_uptime_ms: 0,
            truncated: false,
        }
    }

    pub fn record(
        &mut self,
        uptime_ms: u64,
        source: EventSource,
        state: EventState,
        reason: EventReason,
    ) -> Result<u32, ()> {
        if uptime_ms > MAX_UPTIME_MS || uptime_ms < self.last_uptime_ms {
            return Err(());
        }
        let seq = self.next_seq;
        self.next_seq = self.next_seq.checked_add(1).ok_or(())?;
        self.last_uptime_ms = uptime_ms;

        let event = FlightEvent {
            seq,
            uptime_ms,
            source,
            state,
            reason,
        };
        if self.len < MAX_EVENTS {
            let idx = (self.head + self.len) % MAX_EVENTS;
            self.slots[idx] = Some(event);
            self.len += 1;
        } else {
            self.slots[self.head] = Some(event);
            self.head = (self.head + 1) % MAX_EVENTS;
            self.truncated = true;
        }
        Ok(seq)
    }

    pub fn len(&self) -> usize {
        self.len
    }

    pub fn is_truncated(&self) -> bool {
        self.truncated
    }

    pub fn to_json_bytes(&self) -> Result<Vec<u8>, ()> {
        let mut events = Vec::with_capacity(self.len);
        for offset in 0..self.len {
            let idx = (self.head + offset) % MAX_EVENTS;
            if let Some(ev) = self.slots[idx] {
                events.push(ev);
            }
        }
        let doc = EventsDocument {
            schema_version: 1,
            truncated: self.truncated,
            events,
        };
        let bytes = serde_json::to_vec(&doc).map_err(|_| ())?;
        if bytes.len() > MAX_EVENTS_BYTES {
            return Err(());
        }
        Ok(bytes)
    }
}

pub(super) fn validate_events_json(raw: &[u8]) -> Result<(), ()> {
    if raw.is_empty() || raw.len() > MAX_EVENTS_BYTES {
        return Err(());
    }
    let doc: EventsDocument = serde_json::from_slice(raw).map_err(|_| ())?;
    if doc.schema_version != 1 || doc.events.len() > MAX_EVENTS {
        return Err(());
    }
    let mut prev_seq: Option<u32> = None;
    let mut prev_uptime: u64 = 0;
    for ev in &doc.events {
        if ev.uptime_ms > MAX_UPTIME_MS {
            return Err(());
        }
        if let Some(last) = prev_seq {
            if ev.seq <= last {
                return Err(());
            }
        }
        if ev.uptime_ms < prev_uptime {
            return Err(());
        }
        prev_seq = Some(ev.seq);
        prev_uptime = ev.uptime_ms;
    }
    Ok(())
}

// ---------------------------------------------------------------------------
// Feature 6: Head-unit capability explorer (/api/v1/diagnostics/headunit)
// ---------------------------------------------------------------------------

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct ControllerCapabilitiesWire {
    alt_screen: bool,
    hevc: bool,
    view_areas: bool,
    corner_masks: bool,
    vehicle_state_protocol: bool,
    session_management: bool,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "snake_case")]
enum PrimaryInputKind {
    TouchScreen,
    Touchpad,
    Knob,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct InputCapabilitiesWire {
    knob: bool,
    low_fidelity_touch: bool,
    high_fidelity_touch: bool,
    touchpad: bool,
    #[serde(default)]
    primary_input_device: RequiredNullable<PrimaryInputKind>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct DisplayCapabilitiesWire {
    #[serde(default)]
    width_px: RequiredNullable<u32>,
    #[serde(default)]
    height_px: RequiredNullable<u32>,
    #[serde(default)]
    max_fps: RequiredNullable<u32>,
    input: InputCapabilitiesWire,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct HeadUnitDiagnosticsWire {
    schema_version: u8,
    car_observed_at: String,
    displays: Vec<DisplayCapabilitiesWire>,
    displays_truncated: bool,
    hid_devices_count: u8,
    hid_devices_truncated: bool,
    car_enabled: ControllerCapabilitiesWire,
    #[serde(default)]
    phone_negotiated: RequiredNullable<ControllerCapabilitiesWire>,
}

pub(super) fn validate_headunit_json(raw: &[u8], now: i64) -> Result<(), ()> {
    if raw.is_empty() || raw.len() > MAX_HEADUNIT_BYTES {
        return Err(());
    }
    let doc: HeadUnitDiagnosticsWire = serde_json::from_slice(raw).map_err(|_| ())?;
    if doc.schema_version != 1
        || !doc.phone_negotiated.present
        || doc.displays.len() > MAX_DISPLAYS
        || doc.hid_devices_count > MAX_HID_DEVICES
    {
        return Err(());
    }
    // Historical handshakes are not current-boot diagnostic snapshots.
    // The exporter must publish an active-session heartbeat or this route
    // goes unavailable rather than presenting old car capabilities as live.
    check_freshness(&doc.car_observed_at, now)?;
    for display in &doc.displays {
        if !display.width_px.present
            || !display.height_px.present
            || !display.max_fps.present
            || !display.input.primary_input_device.present
        {
            return Err(());
        }
        if display.width_px.value.is_some_and(|w| !(1..=16_384).contains(&w))
            || display.height_px.value.is_some_and(|h| !(1..=16_384).contains(&h))
            || display.max_fps.value.is_some_and(|fps| !(1..=240).contains(&fps))
        {
            return Err(());
        }
        let _ = (
            display.input.knob,
            display.input.low_fidelity_touch,
            display.input.high_fidelity_touch,
            display.input.touchpad,
            &display.input.primary_input_device.value,
        );
    }
    let _ = (
        doc.displays_truncated,
        doc.hid_devices_truncated,
        &doc.car_enabled.alt_screen,
        &doc.car_enabled.hevc,
        &doc.car_enabled.view_areas,
        &doc.car_enabled.corner_masks,
        &doc.car_enabled.vehicle_state_protocol,
        &doc.car_enabled.session_management,
        &doc.phone_negotiated.value,
    );
    Ok(())
}

// ---------------------------------------------------------------------------
// Media: Now Playing (/api/v1/media/now-playing)
// ---------------------------------------------------------------------------

const MAX_NOW_PLAYING_TEXT_BYTES: usize = 256;

#[derive(Copy, Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
enum NowPlayingState {
    Playing,
    Paused,
    Stopped,
    Unknown,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NowPlayingWire {
    schema_version: u8,
    #[serde(default)]
    title: RequiredNullable<String>,
    #[serde(default)]
    artist: RequiredNullable<String>,
    #[serde(default)]
    album: RequiredNullable<String>,
    playback_state: NowPlayingState,
    #[serde(default)]
    duration_ms: RequiredNullable<u32>,
    #[serde(default)]
    elapsed_ms: RequiredNullable<u32>,
    #[serde(default)]
    sampled_at: RequiredNullable<u64>,
}

#[derive(Serialize)]
struct NowPlayingUnavailableDoc {
    available: bool,
}

#[derive(Serialize)]
struct NowPlayingAvailableDoc<'a> {
    available: bool,
    title: Option<&'a str>,
    artist: Option<&'a str>,
    album: Option<&'a str>,
    duration_ms: Option<u32>,
    elapsed_ms: Option<u32>,
    playback_status: NowPlayingState,
    source: &'static str,
}

fn is_hidden_now_playing_char(c: char) -> bool {
    matches!(
        c,
        '\u{00AD}'
            | '\u{061C}'
            | '\u{180E}'
            | '\u{200B}'
            | '\u{200E}'
            | '\u{200F}'
            | '\u{202A}'..='\u{202E}'
            | '\u{2060}'..='\u{206F}'
            | '\u{FEFF}'
            | '\u{FFF9}'..='\u{FFFB}'
            | '\u{E0000}'..='\u{E007F}'
    )
}

fn valid_now_playing_text(value: &str) -> bool {
    if value.is_empty() || value.len() > MAX_NOW_PLAYING_TEXT_BYTES {
        return false;
    }
    if value.trim() != value {
        return false;
    }
    if value
        .chars()
        .any(|c| c.is_control() || is_hidden_now_playing_char(c) || (c.is_whitespace() && c != ' '))
    {
        return false;
    }
    // The producer sanitizes a value made only of joiners to no text.
    !value.chars().all(|c| matches!(c, '\u{200C}' | '\u{200D}'))
}

fn parse_now_playing(raw: &[u8], now: i64, boot_elapsed_ms: u64) -> Result<NowPlayingWire, ()> {
    if raw.is_empty() || raw.len() > MAX_NOW_PLAYING_BYTES {
        return Err(());
    }
    let doc: NowPlayingWire = serde_json::from_slice(raw).map_err(|_| ())?;
    if doc.schema_version != 1
        || !doc.title.present
        || !doc.artist.present
        || !doc.album.present
        || !doc.duration_ms.present
        || !doc.elapsed_ms.present
        || !doc.sampled_at.present
    {
        return Err(());
    }
    for text in [&doc.title.value, &doc.artist.value, &doc.album.value]
        .into_iter()
        .flatten()
    {
        if !valid_now_playing_text(text) {
            return Err(());
        }
    }
    if let (Some(elapsed), Some(duration)) = (doc.elapsed_ms.value, doc.duration_ms.value) {
        if elapsed > duration {
            return Err(());
        }
    }
    // The producer sets sampled_at exactly while a position observation exists.
    if doc.elapsed_ms.value.is_some() != doc.sampled_at.value.is_some() {
        return Err(());
    }
    if let Some(sampled_ms) = doc.sampled_at.value {
        let sampled = i64::try_from(sampled_ms).map_err(|_| ())?;
        let now_ms = now.checked_mul(1000).ok_or(())?;
        let future_ms = i64::from(FUTURE_SLOP_SECS).saturating_mul(1000);
        if sampled > now_ms.saturating_add(future_ms) {
            return Err(());
        }
        let elapsed_secs = i64::try_from(boot_elapsed_ms.div_ceil(1000)).map_err(|_| ())?;
        let boot_epoch = now.checked_sub(elapsed_secs).ok_or(())?;
        let boot_epoch_ms = boot_epoch.checked_mul(1000).ok_or(())?;
        if sampled < boot_epoch_ms {
            return Err(());
        }
    }
    Ok(doc)
}

#[allow(dead_code)]
pub(super) fn validate_now_playing_json(
    raw: &[u8],
    now: i64,
    boot_elapsed_ms: u64,
) -> Result<(), ()> {
    parse_now_playing(raw, now, boot_elapsed_ms).map(|_| ())
}

fn now_playing_json(raw: &[u8], now: i64, boot_elapsed_ms: u64) -> Result<Vec<u8>, ()> {
    let doc = parse_now_playing(raw, now, boot_elapsed_ms)?;
    let available = doc.title.value.is_some()
        || doc.artist.value.is_some()
        || doc.album.value.is_some()
        || doc.duration_ms.value.is_some()
        || doc.elapsed_ms.value.is_some()
        || doc.playback_state != NowPlayingState::Unknown;
    let bytes = if available {
        serde_json::to_vec(&NowPlayingAvailableDoc {
            available: true,
            title: doc.title.value.as_deref(),
            artist: doc.artist.value.as_deref(),
            album: doc.album.value.as_deref(),
            duration_ms: doc.duration_ms.value,
            elapsed_ms: doc.elapsed_ms.value,
            playback_status: doc.playback_state,
            source: "iap2",
        })
        .map_err(|_| ())?
    } else {
        serde_json::to_vec(&NowPlayingUnavailableDoc { available: false }).map_err(|_| ())?
    };
    if bytes.len() > MAX_NOW_PLAYING_BYTES {
        return Err(());
    }
    Ok(bytes)
}

// ---------------------------------------------------------------------------
// Media: Album art (/api/v1/media/album-art)
//
// Reads the private `album-art-v1.json` metadata and `album-art-v1.bin` pair
// exported by catplay PR #1058. Both files pass the same private snapshot
// checks as the other producers; the metadata is re-read after the binary to
// detect any pair race, and the binary must match the declared length, MIME
// magic and metadata identity. Refusals never expose paths, metadata or bytes.
// ---------------------------------------------------------------------------

const ALBUM_ART_METADATA_FILENAME: &CStr = c"album-art-v1.json";
const ALBUM_ART_BIN_FILENAME: &CStr = c"album-art-v1.bin";
const ALBUM_ART_BIN_FIELD: &str = "album-art-v1.bin";
const ALBUM_ART_MIME_JPEG: &str = "image/jpeg";
const ALBUM_ART_MIME_PNG: &str = "image/png";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AlbumArtMetadata {
    schema_version: u8,
    sampled_at: String,
    mime: String,
    byte_len: usize,
    transfer_id: u8,
    generation: u64,
    bin_file: String,
}

fn album_art_mime(value: &str) -> Option<&'static str> {
    match value {
        ALBUM_ART_MIME_JPEG => Some(ALBUM_ART_MIME_JPEG),
        ALBUM_ART_MIME_PNG => Some(ALBUM_ART_MIME_PNG),
        _ => None,
    }
}

fn album_art_magic_matches(mime: &str, bytes: &[u8]) -> bool {
    match mime {
        ALBUM_ART_MIME_JPEG => bytes.starts_with(&[0xFF, 0xD8, 0xFF]),
        ALBUM_ART_MIME_PNG => {
            bytes.starts_with(&[0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])
        }
        _ => false,
    }
}

fn parse_album_art_metadata(raw: &[u8], now: i64) -> Result<AlbumArtMetadata, ()> {
    if raw.is_empty() || raw.len() > MAX_ALBUM_ART_METADATA_BYTES {
        return Err(());
    }
    let doc: AlbumArtMetadata = serde_json::from_slice(raw).map_err(|_| ())?;
    if doc.schema_version != 1
        || doc.bin_file != ALBUM_ART_BIN_FIELD
        || album_art_mime(&doc.mime).is_none()
        || !(1..=MAX_ALBUM_ART_BYTES).contains(&doc.byte_len)
    {
        return Err(());
    }
    check_freshness(&doc.sampled_at, now)?;
    Ok(doc)
}

fn album_art_pair_matches(
    first: &AlbumArtMetadata,
    bytes: &[u8],
    second: &AlbumArtMetadata,
) -> bool {
    bytes.len() == first.byte_len
        && album_art_magic_matches(&first.mime, bytes)
        && second.byte_len == first.byte_len
        && second.mime == first.mime
        && second.transfer_id == first.transfer_id
        && second.generation == first.generation
}

fn load_album_art(
    ctx: &DeviceToolsContext<'_>,
) -> Result<(&'static str, Vec<u8>), ()> {
    let dir = ctx.snapshot_dir.ok_or(())?;
    let mtime_now = Some(ctx.now_unix);
    let boot_elapsed_ms = Some(ctx.now_monotonic_ms);
    let first_raw = read_private_snapshot(
        dir,
        ALBUM_ART_METADATA_FILENAME,
        ctx.expected_uid,
        mtime_now,
        boot_elapsed_ms,
        Some(MAX_AGE_SECS),
        MAX_ALBUM_ART_METADATA_BYTES,
    )?;
    let first = parse_album_art_metadata(&first_raw, ctx.now_unix)?;
    // The producer intentionally leaves `album-art-v1.bin` in place while it
    // refreshes metadata for unchanged art, so the binary has no max mtime age;
    // future skew and the same-boot floor still apply.
    let bytes = read_private_snapshot(
        dir,
        ALBUM_ART_BIN_FILENAME,
        ctx.expected_uid,
        mtime_now,
        boot_elapsed_ms,
        None,
        MAX_ALBUM_ART_BYTES,
    )?;
    let second_raw = read_private_snapshot(
        dir,
        ALBUM_ART_METADATA_FILENAME,
        ctx.expected_uid,
        mtime_now,
        boot_elapsed_ms,
        Some(MAX_AGE_SECS),
        MAX_ALBUM_ART_METADATA_BYTES,
    )?;
    let second = parse_album_art_metadata(&second_raw, ctx.now_unix)?;
    if !album_art_pair_matches(&first, &bytes, &second) {
        return Err(());
    }
    let mime = album_art_mime(&second.mime).ok_or(())?;
    Ok((mime, bytes))
}

// ---------------------------------------------------------------------------
// Diagnostics: BT metrics (/api/v1/diagnostics/bt-metrics)
//
// Strict reader for the private `bt-metrics-v1.json` snapshot exported by
// catplay PR #1050. Only fixed backend discriminators and numeric aggregates
// are accepted; unknown fields, wrong backend ordering, invalid latency
// summaries and stale/future/previous-boot samples fail closed.
// ---------------------------------------------------------------------------

const MAX_UNKNOWN_PROTOCOL_ENTRIES: usize = 64;
const MAX_UNKNOWN_PROTOCOL_KEY_BYTES: usize = 48;
const MAX_UNKNOWN_PROTOCOL_CAPTURE_ENTRIES: usize = 64;
const MAX_UNKNOWN_PROTOCOL_CAPTURE_BYTES: usize = 1024;
const MAX_UNKNOWN_PROTOCOL_CAPTURE_HEX_BYTES: usize = MAX_UNKNOWN_PROTOCOL_CAPTURE_BYTES * 2;

fn required_nullable<'de, D, T>(deserializer: D) -> Result<Option<T>, D::Error>
where
    D: Deserializer<'de>,
    T: Deserialize<'de>,
{
    Option::<T>::deserialize(deserializer)
}

fn present_required<'de, D, T>(deserializer: D) -> Result<Option<T>, D::Error>
where
    D: Deserializer<'de>,
    T: Deserialize<'de>,
{
    T::deserialize(deserializer).map(Some)
}

fn check_active_sampled_at(sampled_at: &str, now: i64, boot_elapsed_ms: u64) -> Result<(), ()> {
    if !sampled_at.is_ascii() {
        return Err(());
    }
    let ts = parse_rfc3339(sampled_at)?;
    let year = sampled_at
        .get(..4)
        .and_then(|value| value.parse::<u16>().ok())
        .ok_or(())?;
    if !(1970..=2200).contains(&year) {
        return Err(());
    }
    check_freshness(sampled_at, now)?;
    // Same-boot check on the embedded sample timestamp as well as file mtime.
    let elapsed_secs = i64::try_from(boot_elapsed_ms.div_ceil(1000)).map_err(|_| ())?;
    let boot_epoch = now.checked_sub(elapsed_secs).ok_or(())?;
    if ts < boot_epoch {
        return Err(());
    }
    Ok(())
}

#[derive(Copy, Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
enum BtBackend {
    Bluez,
    Kernel,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct BtLatencyWire {
    count: u64,
    #[serde(deserialize_with = "required_nullable")]
    min_ms: Option<u64>,
    #[serde(deserialize_with = "required_nullable")]
    max_ms: Option<u64>,
    sum_ms: u64,
    #[serde(deserialize_with = "required_nullable")]
    average_ms: Option<f64>,
    #[serde(deserialize_with = "required_nullable")]
    last_ms: Option<u64>,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct BtMetricsSnapshotWire {
    backend: BtBackend,
    connect_attempts: u64,
    connect_successes: u64,
    connect_failures: u64,
    reconnect_attempts: u64,
    reconnect_successes: u64,
    reconnect_failures: u64,
    pairing_attempts: u64,
    pairing_successes: u64,
    pairing_failures: u64,
    unexpected_drops: u64,
    connect_latency_ms: BtLatencyWire,
    time_to_carplay_ms: BtLatencyWire,
    pairing_latency_ms: BtLatencyWire,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct BtMetricsWire {
    schema_version: u8,
    sampled_at: String,
    backends: [BtMetricsSnapshotWire; 2],
}

fn valid_bt_latency(latency: &BtLatencyWire) -> bool {
    if latency.average_ms.is_some_and(|avg| !avg.is_finite() || avg < 0.0) {
        return false;
    }
    if latency.count == 0 {
        latency.sum_ms == 0
            && latency.min_ms.is_none()
            && latency.max_ms.is_none()
            && latency.average_ms.is_none()
            && latency.last_ms.is_none()
    } else {
        match (latency.min_ms, latency.max_ms, latency.last_ms) {
            (Some(min), Some(max), Some(last)) => {
                min <= max && min <= last && last <= max && latency.average_ms.is_some()
            }
            _ => false,
        }
    }
}

fn parse_bt_metrics(raw: &[u8], now: i64, boot_elapsed_ms: u64) -> Result<BtMetricsWire, ()> {
    if raw.is_empty() || raw.len() > MAX_BT_METRICS_BYTES {
        return Err(());
    }
    let doc: BtMetricsWire = serde_json::from_slice(raw).map_err(|_| ())?;
    if doc.schema_version != 1
        || doc.backends[0].backend != BtBackend::Bluez
        || doc.backends[1].backend != BtBackend::Kernel
    {
        return Err(());
    }
    check_active_sampled_at(&doc.sampled_at, now, boot_elapsed_ms)?;
    for backend in &doc.backends {
        if !valid_bt_latency(&backend.connect_latency_ms)
            || !valid_bt_latency(&backend.time_to_carplay_ms)
            || !valid_bt_latency(&backend.pairing_latency_ms)
        {
            return Err(());
        }
    }
    Ok(doc)
}

#[allow(dead_code)]
pub(super) fn validate_bt_metrics_json(
    raw: &[u8],
    now: i64,
    boot_elapsed_ms: u64,
) -> Result<(), ()> {
    parse_bt_metrics(raw, now, boot_elapsed_ms).map(|_| ())
}

fn bt_metrics_json(raw: &[u8], now: i64, boot_elapsed_ms: u64) -> Result<Vec<u8>, ()> {
    let doc = parse_bt_metrics(raw, now, boot_elapsed_ms)?;
    let bytes = serde_json::to_vec(&doc).map_err(|_| ())?;
    if bytes.len() > MAX_BT_METRICS_BYTES {
        return Err(());
    }
    Ok(bytes)
}

// ---------------------------------------------------------------------------
// Diagnostics: unknown protocol (/api/v1/diagnostics/unknown-protocol)
//
// Strict reader for the private `unknown-protocol-v1.json` snapshot exported
// by catplay PR #1050. Optional `capture` is omitted when disabled and
// accepted when present; raw hex is never logged by this module.
// ---------------------------------------------------------------------------

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct UnknownProtocolEntryWire {
    channel: String,
    kind: String,
    key: String,
    count: u64,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct UnknownProtocolCaptureEntryWire {
    channel: String,
    kind: String,
    key: String,
    count: u64,
    redacted: bool,
    byte_len: usize,
    #[serde(deserialize_with = "required_nullable")]
    hex: Option<String>,
    truncated: bool,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct UnknownProtocolCaptureWire {
    schema_version: u8,
    enabled: bool,
    entries: Vec<UnknownProtocolCaptureEntryWire>,
    dropped_bytes: u64,
    dropped_entries: u64,
    truncated: bool,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct UnknownProtocolWire {
    schema_version: u8,
    sampled_at: String,
    entries: Vec<UnknownProtocolEntryWire>,
    dropped_distinct: u64,
    total_observations: u64,
    #[serde(
        default,
        deserialize_with = "present_required",
        skip_serializing_if = "Option::is_none"
    )]
    capture: Option<UnknownProtocolCaptureWire>,
}

fn valid_unknown_protocol_label(value: &str) -> bool {
    (1..=MAX_UNKNOWN_PROTOCOL_KEY_BYTES).contains(&value.len())
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
}

fn valid_unknown_protocol_key(value: &str) -> bool {
    (1..=MAX_UNKNOWN_PROTOCOL_KEY_BYTES).contains(&value.len())
        && value
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'.'))
}

fn valid_unknown_protocol_entry(entry: &UnknownProtocolEntryWire) -> bool {
    valid_unknown_protocol_label(&entry.channel)
        && valid_unknown_protocol_label(&entry.kind)
        && valid_unknown_protocol_key(&entry.key)
}

fn valid_unknown_protocol_capture_entry(entry: &UnknownProtocolCaptureEntryWire) -> bool {
    if !valid_unknown_protocol_label(&entry.channel)
        || !valid_unknown_protocol_label(&entry.kind)
        || !valid_unknown_protocol_key(&entry.key)
    {
        return false;
    }
    if entry.redacted && entry.hex.is_some() {
        return false;
    }
    if let Some(hex) = &entry.hex {
        if hex.is_empty()
            || hex.len() > MAX_UNKNOWN_PROTOCOL_CAPTURE_HEX_BYTES
            || hex.len() % 2 != 0
            || !hex
                .bytes()
                .all(|b| b.is_ascii_digit() || matches!(b, b'a'..=b'f'))
            || hex.len() / 2 > entry.byte_len
        {
            return false;
        }
    }
    true
}

fn parse_unknown_protocol(
    raw: &[u8],
    now: i64,
    boot_elapsed_ms: u64,
) -> Result<UnknownProtocolWire, ()> {
    if raw.is_empty() || raw.len() > MAX_UNKNOWN_PROTOCOL_BYTES {
        return Err(());
    }
    let doc: UnknownProtocolWire = serde_json::from_slice(raw).map_err(|_| ())?;
    if doc.schema_version != 1 || doc.entries.len() > MAX_UNKNOWN_PROTOCOL_ENTRIES {
        return Err(());
    }
    check_active_sampled_at(&doc.sampled_at, now, boot_elapsed_ms)?;
    if !doc.entries.iter().all(valid_unknown_protocol_entry) {
        return Err(());
    }
    if let Some(capture) = &doc.capture {
        if capture.schema_version != 1
            || capture.entries.len() > MAX_UNKNOWN_PROTOCOL_CAPTURE_ENTRIES
        {
            return Err(());
        }
        if !capture
            .entries
            .iter()
            .all(valid_unknown_protocol_capture_entry)
        {
            return Err(());
        }
        if !capture.enabled
            && (!capture.entries.is_empty()
                || capture.dropped_bytes != 0
                || capture.dropped_entries != 0
                || capture.truncated)
        {
            return Err(());
        }
    }
    Ok(doc)
}

#[allow(dead_code)]
pub(super) fn validate_unknown_protocol_json(
    raw: &[u8],
    now: i64,
    boot_elapsed_ms: u64,
) -> Result<(), ()> {
    parse_unknown_protocol(raw, now, boot_elapsed_ms).map(|_| ())
}

fn unknown_protocol_json(raw: &[u8], now: i64, boot_elapsed_ms: u64) -> Result<Vec<u8>, ()> {
    let doc = parse_unknown_protocol(raw, now, boot_elapsed_ms)?;
    let bytes = serde_json::to_vec(&doc).map_err(|_| ())?;
    if bytes.len() > MAX_UNKNOWN_PROTOCOL_BYTES {
        return Err(());
    }
    Ok(bytes)
}

// ---------------------------------------------------------------------------
// Feature 7: Wi-Fi diagnostics (/api/v1/diagnostics/wifi)
// ---------------------------------------------------------------------------

#[derive(Copy, Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum WifiState {
    Unknown,
    Unavailable,
    Disconnected,
    Connecting,
    Connected,
}

#[derive(Copy, Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum WifiMode {
    Unknown,
    Ap,
    Station,
}

#[allow(dead_code)]
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct WifiDiagnosticsV1 {
    pub schema_version: u8,
    pub sampled_at: String,
    pub state: WifiState,
    pub mode: WifiMode,
    pub channel: Option<u16>,
    pub frequency_mhz: Option<u16>,
    pub signal_dbm: Option<i16>,
    pub client_count: Option<u16>,
    pub tx_retries: Option<u64>,
    pub disconnects: Option<u64>,
}

#[allow(dead_code)]
#[derive(Copy, Clone, Debug)]
pub struct WifiPlatformSample {
    pub state: WifiState,
    pub mode: WifiMode,
    pub channel: Option<u16>,
    pub frequency_mhz: Option<u16>,
    pub signal_dbm: Option<i16>,
    pub client_count: Option<u16>,
    pub tx_retries: Option<u64>,
    pub disconnects: Option<u64>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct WifiDiagnosticsWire {
    schema_version: u8,
    sampled_at: String,
    state: WifiState,
    mode: WifiMode,
    #[serde(default)]
    channel: RequiredNullable<u16>,
    #[serde(default)]
    frequency_mhz: RequiredNullable<u16>,
    #[serde(default)]
    signal_dbm: RequiredNullable<i16>,
    #[serde(default)]
    client_count: RequiredNullable<u16>,
    #[serde(default)]
    tx_retries: RequiredNullable<u64>,
    #[serde(default)]
    disconnects: RequiredNullable<u64>,
}

fn channel_matches_frequency(channel: u16, freq: u16) -> bool {
    if (2412..=2472).contains(&freq) {
        (1..=13).contains(&channel) && freq == 2407 + channel * 5
    } else if freq == 2484 {
        channel == 14
    } else if (5160..=5885).contains(&freq) {
        (32..=177).contains(&channel) && freq == 5000 + channel * 5
    } else if (5955..=7115).contains(&freq) {
        (1..=233).contains(&channel) && freq == 5950 + channel * 5
    } else {
        false
    }
}

fn validate_wifi_fields(
    state: WifiState,
    mode: WifiMode,
    channel: Option<u16>,
    frequency_mhz: Option<u16>,
    signal_dbm: Option<i16>,
    client_count: Option<u16>,
    tx_retries: Option<u64>,
    disconnects: Option<u64>,
    platform_radio: Option<Radio>,
) -> Result<(), ()> {
    if channel.is_some_and(|c| !(1..=196).contains(&c))
        || frequency_mhz.is_some_and(|f| !(2300..=7200).contains(&f))
        || signal_dbm.is_some_and(|s| !(-120..=0).contains(&s))
        || client_count.is_some_and(|c| c > 64)
        || tx_retries.is_some_and(|t| t > 1_000_000_000)
        || disconnects.is_some_and(|d| d > 1_000_000_000)
    {
        return Err(());
    }
    // An AP cannot report its own received signal strength; station mode has no client count.
    if mode != WifiMode::Station && signal_dbm.is_some() {
        return Err(());
    }
    if mode == WifiMode::Station && client_count.is_some() {
        return Err(());
    }
    if matches!(state, WifiState::Unavailable | WifiState::Disconnected) {
        if signal_dbm.is_some() || client_count.is_some_and(|c| c != 0) {
            return Err(());
        }
    }
    if let (Some(ch), Some(freq)) = (channel, frequency_mhz) {
        if !channel_matches_frequency(ch, freq) {
            return Err(());
        }
    }
    if platform_radio == Some(Radio::Offline) {
        if matches!(state, WifiState::Connected | WifiState::Connecting)
            || mode != WifiMode::Unknown
            || channel.is_some()
            || frequency_mhz.is_some()
            || signal_dbm.is_some()
            || client_count.is_some()
        {
            return Err(());
        }
    }
    Ok(())
}

#[allow(dead_code)]
impl WifiDiagnosticsV1 {
    pub fn from_platform_radio(
        radio: Radio,
        sampled_at: &str,
        sample: Option<WifiPlatformSample>,
    ) -> Result<Self, ()> {
        parse_rfc3339(sampled_at)?;
        let out = match (radio, sample) {
            (Radio::Offline, _) => Self {
                schema_version: 1,
                sampled_at: String::from(sampled_at),
                state: WifiState::Unavailable,
                mode: WifiMode::Unknown,
                channel: None,
                frequency_mhz: None,
                signal_dbm: None,
                client_count: None,
                tx_retries: None,
                disconnects: None,
            },
            (Radio::Unknown, None) => Self {
                schema_version: 1,
                sampled_at: String::from(sampled_at),
                state: WifiState::Unknown,
                mode: WifiMode::Unknown,
                channel: None,
                frequency_mhz: None,
                signal_dbm: None,
                client_count: None,
                tx_retries: None,
                disconnects: None,
            },
            (_, Some(s)) => Self {
                schema_version: 1,
                sampled_at: String::from(sampled_at),
                state: s.state,
                mode: s.mode,
                channel: s.channel,
                frequency_mhz: s.frequency_mhz,
                signal_dbm: s.signal_dbm,
                client_count: s.client_count,
                tx_retries: s.tx_retries,
                disconnects: s.disconnects,
            },
            (_, None) => Self {
                schema_version: 1,
                sampled_at: String::from(sampled_at),
                state: WifiState::Disconnected,
                mode: WifiMode::Unknown,
                channel: None,
                frequency_mhz: None,
                signal_dbm: None,
                client_count: None,
                tx_retries: None,
                disconnects: None,
            },
        };
        validate_wifi_fields(
            out.state,
            out.mode,
            out.channel,
            out.frequency_mhz,
            out.signal_dbm,
            out.client_count,
            out.tx_retries,
            out.disconnects,
            Some(radio),
        )?;
        Ok(out)
    }

    pub fn to_json_bytes(&self) -> Result<Vec<u8>, ()> {
        let bytes = serde_json::to_vec(self).map_err(|_| ())?;
        if bytes.len() > MAX_WIFI_BYTES {
            return Err(());
        }
        Ok(bytes)
    }
}

pub(super) fn validate_wifi_json(
    raw: &[u8],
    now: i64,
    platform_radio: Option<Radio>,
) -> Result<(), ()> {
    if raw.is_empty() || raw.len() > MAX_WIFI_BYTES {
        return Err(());
    }
    let doc: WifiDiagnosticsWire = serde_json::from_slice(raw).map_err(|_| ())?;
    if doc.schema_version != 1
        || !doc.channel.present
        || !doc.frequency_mhz.present
        || !doc.signal_dbm.present
        || !doc.client_count.present
        || !doc.tx_retries.present
        || !doc.disconnects.present
    {
        return Err(());
    }
    check_freshness(&doc.sampled_at, now)?;
    validate_wifi_fields(
        doc.state,
        doc.mode,
        doc.channel.value,
        doc.frequency_mhz.value,
        doc.signal_dbm.value,
        doc.client_count.value,
        doc.tx_retries.value,
        doc.disconnects.value,
        platform_radio,
    )
}

// ---------------------------------------------------------------------------
// Feature 8: Firmware metadata & storage info (/api/v1/firmware)
// ---------------------------------------------------------------------------

#[derive(Copy, Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum UpdateState {
    Unknown,
    Idle,
    Updating,
    Failed,
}

#[allow(dead_code)]
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct FirmwareInfoV1 {
    pub schema_version: u8,
    pub sampled_at: String,
    pub firmware_version: Option<String>,
    pub kernel_release: Option<String>,
    pub rootfs_version: Option<String>,
    pub build_id: Option<String>,
    pub storage_total_bytes: Option<u64>,
    pub storage_free_bytes: Option<u64>,
    pub update_state: UpdateState,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct FirmwareInfoWire {
    schema_version: u8,
    sampled_at: String,
    #[serde(default)]
    firmware_version: RequiredNullable<String>,
    #[serde(default)]
    kernel_release: RequiredNullable<String>,
    #[serde(default)]
    rootfs_version: RequiredNullable<String>,
    #[serde(default)]
    build_id: RequiredNullable<String>,
    #[serde(default)]
    storage_total_bytes: RequiredNullable<u64>,
    #[serde(default)]
    storage_free_bytes: RequiredNullable<u64>,
    update_state: UpdateState,
}

fn contains_ascii_ignore_case(haystack: &[u8], needle: &[u8]) -> bool {
    if needle.is_empty() || haystack.len() < needle.len() {
        return false;
    }
    haystack.windows(needle.len()).any(|win| win.eq_ignore_ascii_case(needle))
}

fn valid_firmware_label(value: &str) -> bool {
    let bytes = value.as_bytes();
    if !(1..=64).contains(&bytes.len()) || !bytes[0].is_ascii_alphanumeric() {
        return false;
    }
    if !bytes
        .iter()
        .all(|&b| b.is_ascii_alphanumeric() || b" ._+()-".contains(&b))
    {
        return false;
    }
    if bytes.windows(2).any(|w| w == b"..") {
        return false;
    }
    for forbidden in [
        b"secret".as_slice(),
        b"token".as_slice(),
        b"password".as_slice(),
        b"serial".as_slice(),
        b"mac".as_slice(),
        b"uuid".as_slice(),
    ] {
        if contains_ascii_ignore_case(bytes, forbidden) {
            return false;
        }
    }
    true
}

fn validate_firmware_fields(
    firmware_version: Option<&str>,
    kernel_release: Option<&str>,
    rootfs_version: Option<&str>,
    build_id: Option<&str>,
    storage_total_bytes: Option<u64>,
    storage_free_bytes: Option<u64>,
) -> Result<(), ()> {
    for label in [firmware_version, kernel_release, rootfs_version, build_id] {
        if label.is_some_and(|v| !valid_firmware_label(v)) {
            return Err(());
        }
    }
    if storage_total_bytes.is_some_and(|t| t == 0 || t > MAX_STORAGE_BYTES)
        || storage_free_bytes.is_some_and(|f| f > MAX_STORAGE_BYTES)
    {
        return Err(());
    }
    match (storage_total_bytes, storage_free_bytes) {
        (None, Some(_)) => return Err(()),
        (Some(total), Some(free)) if free > total => return Err(()),
        _ => {}
    }
    Ok(())
}

#[allow(dead_code)]
impl FirmwareInfoV1 {
    pub fn build(
        sampled_at: &str,
        firmware_version: Option<&str>,
        kernel_release: Option<&str>,
        rootfs_version: Option<&str>,
        build_id: Option<&str>,
        storage_total_bytes: Option<u64>,
        storage_free_bytes: Option<u64>,
        update_state: UpdateState,
    ) -> Result<Self, ()> {
        parse_rfc3339(sampled_at)?;
        validate_firmware_fields(
            firmware_version,
            kernel_release,
            rootfs_version,
            build_id,
            storage_total_bytes,
            storage_free_bytes,
        )?;
        Ok(Self {
            schema_version: 1,
            sampled_at: String::from(sampled_at),
            firmware_version: firmware_version.map(String::from),
            kernel_release: kernel_release.map(String::from),
            rootfs_version: rootfs_version.map(String::from),
            build_id: build_id.map(String::from),
            storage_total_bytes,
            storage_free_bytes,
            update_state,
        })
    }

    pub fn to_json_bytes(&self) -> Result<Vec<u8>, ()> {
        let bytes = serde_json::to_vec(self).map_err(|_| ())?;
        if bytes.len() > MAX_FIRMWARE_BYTES {
            return Err(());
        }
        Ok(bytes)
    }
}

pub(super) fn validate_firmware_json(raw: &[u8], now: i64) -> Result<(), ()> {
    if raw.is_empty() || raw.len() > MAX_FIRMWARE_BYTES {
        return Err(());
    }
    let doc: FirmwareInfoWire = serde_json::from_slice(raw).map_err(|_| ())?;
    if doc.schema_version != 1
        || !doc.firmware_version.present
        || !doc.kernel_release.present
        || !doc.rootfs_version.present
        || !doc.build_id.present
        || !doc.storage_total_bytes.present
        || !doc.storage_free_bytes.present
    {
        return Err(());
    }
    let _ = doc.update_state;
    check_freshness(&doc.sampled_at, now)?;
    validate_firmware_fields(
        doc.firmware_version.value.as_deref(),
        doc.kernel_release.value.as_deref(),
        doc.rootfs_version.value.as_deref(),
        doc.build_id.value.as_deref(),
        doc.storage_total_bytes.value,
        doc.storage_free_bytes.value,
    )
}

// ---------------------------------------------------------------------------
// Feature 4: Safe local quick actions (/api/v1/actions, POST /api/v1/actions/{id})
// ---------------------------------------------------------------------------

#[derive(Copy, Clone, Debug, PartialEq, Eq)]
pub enum QuickActionId {
    ReconnectPhone,
    RescanUsb,
    RestartService,
    RebootDongle,
}

impl QuickActionId {
    pub const ALL: [QuickActionId; 4] = [
        QuickActionId::ReconnectPhone,
        QuickActionId::RescanUsb,
        QuickActionId::RestartService,
        QuickActionId::RebootDongle,
    ];

    pub fn as_str(self) -> &'static str {
        match self {
            QuickActionId::ReconnectPhone => "reconnect-phone",
            QuickActionId::RescanUsb => "rescan-usb",
            QuickActionId::RestartService => "restart-service",
            QuickActionId::RebootDongle => "reboot-dongle",
        }
    }

    pub fn from_str(raw: &str) -> Option<Self> {
        match raw {
            "reconnect-phone" => Some(QuickActionId::ReconnectPhone),
            "rescan-usb" => Some(QuickActionId::RescanUsb),
            "restart-service" => Some(QuickActionId::RestartService),
            "reboot-dongle" => Some(QuickActionId::RebootDongle),
            _ => None,
        }
    }

    fn index(self) -> usize {
        match self {
            QuickActionId::ReconnectPhone => 0,
            QuickActionId::RescanUsb => 1,
            QuickActionId::RestartService => 2,
            QuickActionId::RebootDongle => 3,
        }
    }

    fn cooldown_ms(self) -> u64 {
        match self {
            QuickActionId::ReconnectPhone | QuickActionId::RescanUsb => COOLDOWN_NON_REBOOT_MS,
            QuickActionId::RestartService | QuickActionId::RebootDongle => COOLDOWN_DISRUPTIVE_MS,
        }
    }
}

/// Owned quick-action child holding the global in-flight guard.
#[derive(Copy, Clone, Debug, PartialEq, Eq)]
struct InFlightAction {
    action: QuickActionId,
    pid: i32,
    started_ms: u64,
    watchdog_killed: bool,
}

/// Test double for the owned child: tests decide when it "completes".
#[cfg(test)]
#[derive(Debug, Default)]
struct SimChild {
    spawn_fails: bool,
    running: bool,
    next_pid: i32,
    spawned: std::vec::Vec<(QuickActionId, &'static str)>,
    kills: u32,
    polls: u32,
}

#[derive(Copy, Clone, Debug, Default, PartialEq, Eq)]
pub struct ActionPreconditions {
    pub phone_session_controllable: bool,
    pub udc_controller_verified: bool,
    pub service_supervisor_verified: bool,
    pub recovery_verified: bool,
}

#[allow(dead_code)]
impl ActionPreconditions {
    /// Derive action preconditions from the platform profile. Handlers are
    /// implemented for the local service/gadget/reboot paths; obtain concrete
    /// hardware plus capabilities from the platform parameters rather than
    /// hard-coding V851SE off.
    pub fn for_platform(platform: &BootPlatform) -> Self {
        let params = platform.params();
        let has_udc = params.main_udc.is_some();
        let has_recovery = params.recovery_io().is_some();
        Self {
            phone_session_controllable: has_udc,
            udc_controller_verified: has_udc,
            service_supervisor_verified: true,
            recovery_verified: has_recovery,
        }
    }

    fn satisfied(self, action: QuickActionId) -> bool {
        match action {
            QuickActionId::ReconnectPhone => self.phone_session_controllable,
            QuickActionId::RescanUsb => self.udc_controller_verified,
            QuickActionId::RestartService => self.service_supervisor_verified,
            QuickActionId::RebootDongle => self.recovery_verified,
        }
    }
}

/// Safe state machine for local quick actions. Tracks handler readiness,
/// platform preconditions, in-flight serialization, and per-action/global
/// cooldown windows without spawning live OS commands in offline tests.
pub struct QuickActionsController {
    preconditions: ActionPreconditions,
    implemented_handlers: [bool; 4],
    /// Action whose owned shell child has not been reaped yet.
    in_flight: Option<InFlightAction>,
    last_accepted_ms: [Option<u64>; 4],
    last_any_action_ms: Option<u64>,
    queued_history: heapless::Vec<(QuickActionId, u64), 16>,
    #[cfg(test)]
    sim: SimChild,
}

#[allow(dead_code)]
impl QuickActionsController {
    pub fn new(preconditions: ActionPreconditions) -> Self {
        Self {
            preconditions,
            implemented_handlers: [false; 4],
            in_flight: None,
            last_accepted_ms: [None; 4],
            last_any_action_ms: None,
            queued_history: heapless::Vec::new(),
            #[cfg(test)]
            sim: SimChild::default(),
        }
    }

    pub fn enable_handler(&mut self, action: QuickActionId, implemented: bool) {
        self.implemented_handlers[action.index()] = implemented;
    }

    pub fn is_enabled(&self, action: QuickActionId) -> bool {
        self.implemented_handlers[action.index()] && self.preconditions.satisfied(action)
    }

    pub fn is_in_cooldown(&self, action: QuickActionId, now_ms: u64) -> bool {
        if let Some(last_any) = self.last_any_action_ms {
            if now_ms < last_any || now_ms.saturating_sub(last_any) < COOLDOWN_GLOBAL_MS {
                return true;
            }
        }
        if let Some(last) = self.last_accepted_ms[action.index()] {
            if now_ms < last || now_ms.saturating_sub(last) < action.cooldown_ms() {
                return true;
            }
        }
        false
    }

    pub fn is_advertised(&self, action: QuickActionId, now_ms: u64) -> bool {
        self.is_enabled(action) && self.in_flight.is_none() && !self.is_in_cooldown(action, now_ms)
    }

    pub fn in_flight(&self) -> Option<QuickActionId> {
        self.in_flight.map(|f| f.action)
    }

    /// Release the guard only when the owned child has exited (non-blocking
    /// waitpid). Called at the start of every actions request. If the child
    /// outlives the watchdog fallback its process group is killed once; the
    /// guard stays held until a later poll reaps it.
    pub fn poll_in_flight(&mut self, now_ms: u64) {
        let Some(mut f) = self.in_flight else {
            return;
        };
        if self.child_exited(f.pid) {
            self.in_flight = None;
            return;
        }
        if !f.watchdog_killed
            && now_ms >= f.started_ms
            && now_ms - f.started_ms >= QUICK_ACTION_WATCHDOG_MS
        {
            self.kill_child(f.pid);
            f.watchdog_killed = true;
            self.in_flight = Some(f);
        }
    }

    fn spawn_child(&mut self, action: QuickActionId) -> Result<i32, &'static str> {
        let command = quick_action_command(action);
        #[cfg(test)]
        {
            // Unit tests exercise the HTTP/state machine without executing
            // host commands or touching a device service.
            if self.sim.spawn_fails {
                return Err("test spawn failure");
            }
            self.sim.spawned.push((action, command));
            self.sim.running = true;
            self.sim.next_pid += 1;
            Ok(self.sim.next_pid)
        }
        #[cfg(not(test))]
        {
            SystemUtil::spawn_shell(command)
        }
    }

    fn child_exited(&mut self, pid: i32) -> bool {
        #[cfg(test)]
        {
            let _ = pid;
            self.sim.polls += 1;
            !self.sim.running
        }
        #[cfg(not(test))]
        {
            SystemUtil::try_reap_child(pid).is_some()
        }
    }

    fn kill_child(&mut self, pid: i32) {
        #[cfg(test)]
        {
            let _ = pid;
            self.sim.kills += 1;
        }
        #[cfg(not(test))]
        {
            SystemUtil::kill_child_group(pid);
        }
    }

    pub fn queued_history(&self) -> &[(QuickActionId, u64)] {
        &self.queued_history
    }

    pub fn available_json(&self, now_ms: u64) -> Result<Vec<u8>, ()> {
        let mut available: Vec<&'static str> = Vec::new();
        for action in QuickActionId::ALL {
            if self.is_advertised(action, now_ms) {
                available.push(action.as_str());
            }
        }
        #[derive(Serialize)]
        struct ActionsAvailableDoc<'a> {
            schema_version: u8,
            available: &'a [&'static str],
        }
        let bytes = serde_json::to_vec(&ActionsAvailableDoc {
            schema_version: 1,
            available: &available,
        })
        .map_err(|_| ())?;
        if bytes.len() > MAX_ACTIONS_BYTES {
            return Err(());
        }
        Ok(bytes)
    }
}

fn parse_u8_strict(s: &str) -> Option<u8> {
    if s.is_empty() || s.len() > 3 || !s.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    if s.len() > 1 && s.starts_with('0') {
        return None;
    }
    s.parse::<u8>().ok()
}

/// Accepts only local management IPv4 host:port strings:
/// - CarPlay AP `192.168.50.1..=254`
/// - P2P AP `192.168.52.1..=254`
/// - Loopback `127.0.0.1`
/// Rejects DNS names, `0.0.0.0`, broadcast/network addresses, and WAN IPs.
pub fn is_local_management_host(host: &str) -> bool {
    let Some((ip_str, port_str)) = host.split_once(':') else {
        return false;
    };
    if port_str.is_empty()
        || port_str.starts_with('0')
        || !port_str.bytes().all(|b| b.is_ascii_digit())
    {
        return false;
    }
    if port_str.parse::<u16>().ok().is_none_or(|p| p == 0) {
        return false;
    }
    let mut parts = ip_str.split('.');
    let (Some(a), Some(b), Some(c), Some(d), None) =
        (parts.next(), parts.next(), parts.next(), parts.next(), parts.next())
    else {
        return false;
    };
    let (Some(a), Some(b), Some(c), Some(d)) = (
        parse_u8_strict(a),
        parse_u8_strict(b),
        parse_u8_strict(c),
        parse_u8_strict(d),
    ) else {
        return false;
    };
    match (a, b, c, d) {
        (127, 0, 0, 1) => true,
        (192, 168, 50 | 52, host_octet) => (1..=254).contains(&host_octet),
        _ => false,
    }
}

fn is_json_content_type(ct: Option<&str>) -> bool {
    let Some(raw) = ct else {
        return false;
    };
    let trimmed = raw.trim();
    if trimmed.eq_ignore_ascii_case("application/json") {
        return true;
    }
    let Some((media, param)) = trimmed.split_once(';') else {
        return false;
    };
    media.trim().eq_ignore_ascii_case("application/json")
        && param.trim().eq_ignore_ascii_case("charset=utf-8")
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ConfirmBody {
    confirm: bool,
}

// ---------------------------------------------------------------------------
// Context & Route Dispatcher
// ---------------------------------------------------------------------------

pub struct DeviceToolsContext<'a> {
    pub expected_local_host: &'a str,
    pub now_unix: i64,
    pub now_monotonic_ms: u64,
    pub snapshot_dir: Option<&'a CStr>,
    // Explicit source-owner verified, resolved UDC sysfs directory. Never HTTP input.
    pub usb_udc_dir: Option<&'a CStr>,
    // Explicitly opt into one current-session projection, not paired inventory.
    pub phone_session_only: bool,
    // Separate explicitly provisioned disclosure source; default false.
    pub phone_identifiers_enabled: bool,
    pub expected_uid: libc::uid_t,
    pub platform_radio: Option<Radio>,
    // Explicit production-only live host probes (firmware/wifi/recovery).
    // Host tests leave this false and remain snapshot-only/fail-closed.
    pub live_host_diagnostics: bool,
    // Measured AP station disconnects from the server-owned nl80211 monitor;
    // None unless subscribed with no lost events.
    pub wifi_disconnects: Option<u64>,
    pub event_ring: Option<&'a EventRing>,
    pub headunit_json: Option<&'a [u8]>,
    pub now_playing_json: Option<&'a [u8]>,
    pub bt_metrics_json: Option<&'a [u8]>,
    pub unknown_protocol_json: Option<&'a [u8]>,
    pub wifi_json: Option<&'a [u8]>,
    pub firmware_json: Option<&'a [u8]>,
    pub actions: Option<&'a mut QuickActionsController>,
    // Server-owned alternate FIT slot scanner for recovery `fallback_available`;
    // None never reads NAND and reports null.
    pub fallback_scanner: Option<&'a mut FallbackScanner>,
    // Default-off A/B OTA capability and server-owned update state.
    pub ota_write_enabled: bool,
    pub ota: Option<&'a mut super::ota::OtaService>,
}

fn ok_json_bytes(body: Vec<u8>) -> RouteResponse {
    RouteResponse {
        code: "200 OK",
        mime: "application/json; charset=utf-8",
        body: Cow::Owned(body),
        content_encoding: None,
        is_static_asset: false,
        is_html: false,
        allowed_methods: "",
    }
}

fn load_bytes_or_snapshot(
    inline: Option<&[u8]>,
    ctx: &DeviceToolsContext<'_>,
    filename: &CStr,
    mtime_now: Option<i64>,
    max_bytes: usize,
) -> Result<Vec<u8>, ()> {
    if let Some(raw) = inline {
        return Ok(raw.to_vec());
    }
    let dir = ctx.snapshot_dir.ok_or(())?;
    read_private_snapshot(
        dir,
        filename,
        ctx.expected_uid,
        mtime_now,
        None,
        mtime_now.map(|_| MAX_AGE_SECS),
        max_bytes,
    )
}

/// Active producer snapshots require both freshness and same-boot origin.
/// An in-memory payload is trusted only as far as its caller's live context;
/// production has not wired that producer and therefore remains disabled.
fn load_active_snapshot(
    inline: Option<&[u8]>,
    ctx: &DeviceToolsContext<'_>,
    filename: &CStr,
    max_bytes: usize,
) -> Result<Vec<u8>, ()> {
    if let Some(raw) = inline {
        return Ok(raw.to_vec());
    }
    let dir = ctx.snapshot_dir.ok_or(())?;
    read_private_snapshot(
        dir,
        filename,
        ctx.expected_uid,
        Some(ctx.now_unix),
        Some(ctx.now_monotonic_ms),
        Some(MAX_AGE_SECS),
        max_bytes,
    )
}

fn validate_events_current_boot(raw: &[u8], boot_elapsed_ms: u64) -> Result<(), ()> {
    validate_events_json(raw)?;
    let doc: EventsDocument = serde_json::from_slice(raw).map_err(|_| ())?;
    // A previous boot's high uptime or a future producer timestamp is not
    // a live event for the currently running firmware instance.
    if doc.events.iter().any(|event| event.uptime_ms > boot_elapsed_ms) {
        return Err(());
    }
    Ok(())
}

/// Fixed, user-uncontrolled commands for local quick actions. Each runs as an
/// owned `/bin/sh -c` child (no trailing `&`) after the HTTP 202 response has
/// a chance to flush, with output on /dev/null. The web server never waits on
/// it; the next actions request reaps it with a non-blocking waitpid, which is
/// what releases the in-flight guard. No path/input is injected.
/// Keep a space between a value and `>`: `echo 0>file` is parsed by the shell
/// as an fd-0 redirect and writes nothing to the file.
fn quick_action_command(action: QuickActionId) -> &'static str {
    match action {
        QuickActionId::ReconnectPhone | QuickActionId::RestartService =>
            "(sleep 1;/etc/init.d/catplay restart) >/dev/null 2>&1",
        QuickActionId::RescanUsb =>
            "(sleep 1;/etc/init.d/catplay stop;sleep 1;echo 0 > /sys/class/iphone/default/bind;sleep 1;echo 1 > /sys/class/iphone/default/bind;sleep 1;/etc/init.d/catplay start) >/dev/null 2>&1",
        QuickActionId::RebootDongle =>
            "(sleep 1;sync;/sbin/reboot) >/dev/null 2>&1",
    }
}

fn handle_action_post(
    req: &HttpRequest<'_>,
    action_id: QuickActionId,
    ctx: &mut DeviceToolsContext<'_>,
) -> RouteResponse {
    let Some(actions) = ctx.actions.as_deref_mut() else {
        return RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}");
    };
    if !is_local_management_host(ctx.expected_local_host) || req.host != ctx.expected_local_host {
        return RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}");
    }
    let expected_http = format!("http://{}", ctx.expected_local_host);
    let expected_https = format!("https://{}", ctx.expected_local_host);
    let origin_ok = req.origin == Some(expected_http.as_str())
        || req.origin == Some(expected_https.as_str());
    if !origin_ok || req.action_header != Some("1") {
        return RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}");
    }
    if !is_json_content_type(req.content_type) {
        return RouteResponse::json(
            "415 Unsupported Media Type",
            b"{\"error\":\"unsupported_media_type\"}",
        );
    }
    let Ok(parsed) = serde_json::from_slice::<ConfirmBody>(req.body) else {
        return RouteResponse::json("400 Bad Request", b"{\"error\":\"invalid_body\"}");
    };
    if !parsed.confirm {
        return RouteResponse::json("400 Bad Request", b"{\"error\":\"invalid_body\"}");
    }
    if !actions.is_enabled(action_id) {
        return RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}");
    }
    actions.poll_in_flight(ctx.now_monotonic_ms);
    if actions.in_flight.is_some() {
        return RouteResponse::json("409 Conflict", b"{\"error\":\"action_in_progress\"}");
    }
    if actions.is_in_cooldown(action_id, ctx.now_monotonic_ms) {
        return RouteResponse::json("429 Too Many Requests", b"{\"error\":\"rate_limited\"}");
    }

    actions.last_accepted_ms[action_id.index()] = Some(ctx.now_monotonic_ms);
    actions.last_any_action_ms = Some(ctx.now_monotonic_ms);
    if actions.queued_history.is_full() {
        actions.queued_history.remove(0);
    }
    let _ = actions.queued_history.push((action_id, ctx.now_monotonic_ms));

    let Ok(pid) = actions.spawn_child(action_id) else {
        // Nothing was spawned, so there is nothing to hold the guard for.
        actions.in_flight = None;
        return RouteResponse::json(
            "503 Service Unavailable",
            b"{\"error\":\"action_failed\"}",
        );
    };
    // Hold the global guard until the child is reaped (see poll_in_flight).
    actions.in_flight = Some(InFlightAction {
        action: action_id,
        pid,
        started_ms: ctx.now_monotonic_ms,
        watchdog_killed: false,
    });

    let body = format!(
        "{{\"status\":\"accepted\",\"action\":\"{}\"}}",
        action_id.as_str()
    )
    .into_bytes();
    RouteResponse {
        code: "202 Accepted",
        mime: "application/json; charset=utf-8",
        body: Cow::Owned(body),
        content_encoding: None,
        is_static_asset: false,
        is_html: false,
        allowed_methods: "",
    }
}

pub(super) fn route(
    req: &HttpRequest<'_>,
    mut tools: Option<&mut DeviceToolsContext<'_>>,
) -> Option<RouteResponse> {
    if let Some(response) = super::ota::route(req, tools.as_deref_mut()) { return Some(response); }
    if let Some(response) = deep::route(req, tools.as_deref_mut()) { return Some(response); }
    if req.path == "/api/v1/events" {
        if req.method != "GET" {
            return Some(RouteResponse::method_not_allowed("GET"));
        }
        let Some(ctx) = tools else {
            return Some(RouteResponse::json(
                "503 Service Unavailable",
                b"{\"error\":\"unavailable\"}",
            ));
        };
        let bytes = if let Some(ring) = ctx.event_ring {
            ring.to_json_bytes().ok()
        } else {
            load_active_snapshot(None, ctx, c"events-v1.json", MAX_EVENTS_BYTES).ok()
        };
        return Some(match bytes.filter(|b| validate_events_current_boot(b, ctx.now_monotonic_ms).is_ok()) {
            Some(valid) => ok_json_bytes(valid),
            None => RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}"),
        });
    }

    if req.path == "/api/v1/diagnostics/headunit" {
        if req.method != "GET" {
            return Some(RouteResponse::method_not_allowed("GET"));
        }
        let Some(ctx) = tools else {
            return Some(RouteResponse::json(
                "503 Service Unavailable",
                b"{\"error\":\"unavailable\"}",
            ));
        };
        let bytes = load_active_snapshot(
            ctx.headunit_json,
            ctx,
            c"headunit-v1.json",
            MAX_HEADUNIT_BYTES,
        )
        .ok();
        return Some(
            match bytes.filter(|b| validate_headunit_json(b, ctx.now_unix).is_ok()) {
                Some(valid) => ok_json_bytes(valid),
                None => {
                    RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}")
                }
            },
        );
    }

    if req.path == "/api/v1/media/now-playing" {
        if req.method != "GET" {
            return Some(RouteResponse::method_not_allowed("GET"));
        }
        let Some(ctx) = tools else {
            return Some(RouteResponse::json(
                "503 Service Unavailable",
                b"{\"error\":\"unavailable\"}",
            ));
        };
        let bytes = load_active_snapshot(
            ctx.now_playing_json,
            ctx,
            c"now-playing-v1.json",
            MAX_NOW_PLAYING_BYTES,
        )
        .ok();
        return Some(
            match bytes.and_then(|b| now_playing_json(&b, ctx.now_unix, ctx.now_monotonic_ms).ok()) {
                Some(valid) => ok_json_bytes(valid),
                None => {
                    RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}")
                }
            },
        );
    }

    if req.path == "/api/v1/diagnostics/wifi" {
        if req.method != "GET" {
            return Some(RouteResponse::method_not_allowed("GET"));
        }
        let Some(ctx) = tools else {
            return Some(RouteResponse::json(
                "503 Service Unavailable",
                b"{\"error\":\"unavailable\"}",
            ));
        };
        let bytes = if ctx.wifi_json.is_some() {
            load_bytes_or_snapshot(
                ctx.wifi_json,
                ctx,
                c"wifi-v1.json",
                Some(ctx.now_unix),
                MAX_WIFI_BYTES,
            )
            .ok()
        } else if ctx.live_host_diagnostics {
            deep::wifi_from_host(ctx).ok().or_else(|| {
                load_bytes_or_snapshot(
                    None,
                    ctx,
                    c"wifi-v1.json",
                    Some(ctx.now_unix),
                    MAX_WIFI_BYTES,
                )
                .ok()
            })
        } else {
            load_bytes_or_snapshot(
                None,
                ctx,
                c"wifi-v1.json",
                Some(ctx.now_unix),
                MAX_WIFI_BYTES,
            )
            .ok()
        };
        return Some(
            match bytes.filter(|b| validate_wifi_json(b, ctx.now_unix, ctx.platform_radio).is_ok()) {
                Some(valid) => ok_json_bytes(valid),
                None => {
                    RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}")
                }
            },
        );
    }

    if req.path == "/api/v1/media/album-art" {
        if req.method != "GET" {
            return Some(RouteResponse::method_not_allowed("GET"));
        }
        let Some(ctx) = tools else {
            return Some(RouteResponse::json(
                "503 Service Unavailable",
                b"{\"error\":\"unavailable\"}",
            ));
        };
        return Some(match load_album_art(ctx) {
            Ok((mime, bytes)) => RouteResponse {
                code: "200 OK",
                mime,
                body: Cow::Owned(bytes),
                content_encoding: None,
                is_static_asset: false,
                is_html: false,
                allowed_methods: "",
            },
            Err(()) => {
                RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}")
            }
        });
    }

    if req.path == "/api/v1/diagnostics/bt-metrics" {
        if req.method != "GET" {
            return Some(RouteResponse::method_not_allowed("GET"));
        }
        let Some(ctx) = tools else {
            return Some(RouteResponse::json(
                "503 Service Unavailable",
                b"{\"error\":\"unavailable\"}",
            ));
        };
        let bytes = load_active_snapshot(
            ctx.bt_metrics_json,
            ctx,
            c"bt-metrics-v1.json",
            MAX_BT_METRICS_BYTES,
        )
        .ok();
        return Some(
            match bytes.and_then(|b| bt_metrics_json(&b, ctx.now_unix, ctx.now_monotonic_ms).ok()) {
                Some(valid) => ok_json_bytes(valid),
                None => {
                    RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}")
                }
            },
        );
    }

    if req.path == "/api/v1/diagnostics/unknown-protocol" {
        if req.method != "GET" {
            return Some(RouteResponse::method_not_allowed("GET"));
        }
        let Some(ctx) = tools else {
            return Some(RouteResponse::json(
                "503 Service Unavailable",
                b"{\"error\":\"unavailable\"}",
            ));
        };
        let bytes = load_active_snapshot(
            ctx.unknown_protocol_json,
            ctx,
            c"unknown-protocol-v1.json",
            MAX_UNKNOWN_PROTOCOL_BYTES,
        )
        .ok();
        return Some(
            match bytes
                .and_then(|b| unknown_protocol_json(&b, ctx.now_unix, ctx.now_monotonic_ms).ok())
            {
                Some(valid) => ok_json_bytes(valid),
                None => {
                    RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}")
                }
            },
        );
    }

    if req.path == "/api/v1/firmware" {
        if req.method != "GET" {
            return Some(RouteResponse::method_not_allowed("GET"));
        }
        let Some(ctx) = tools else {
            return Some(RouteResponse::json(
                "503 Service Unavailable",
                b"{\"error\":\"unavailable\"}",
            ));
        };
        let bytes = if ctx.firmware_json.is_some() {
            load_bytes_or_snapshot(
                ctx.firmware_json,
                ctx,
                c"firmware-v1.json",
                Some(ctx.now_unix),
                MAX_FIRMWARE_BYTES,
            )
            .ok()
        } else if ctx.live_host_diagnostics {
            deep::firmware_from_host(ctx).ok().or_else(|| {
                load_bytes_or_snapshot(
                    None,
                    ctx,
                    c"firmware-v1.json",
                    Some(ctx.now_unix),
                    MAX_FIRMWARE_BYTES,
                )
                .ok()
            })
        } else {
            load_bytes_or_snapshot(
                None,
                ctx,
                c"firmware-v1.json",
                Some(ctx.now_unix),
                MAX_FIRMWARE_BYTES,
            )
            .ok()
        };
        return Some(
            match bytes.filter(|b| validate_firmware_json(b, ctx.now_unix).is_ok()) {
                Some(valid) => ok_json_bytes(valid),
                None => {
                    RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}")
                }
            },
        );
    }

    if req.path == "/api/v1/actions" {
        if req.method != "GET" {
            return Some(RouteResponse::method_not_allowed("GET"));
        }
        let Some(ctx) = tools else {
            return Some(RouteResponse::json(
                "503 Service Unavailable",
                b"{\"error\":\"unavailable\"}",
            ));
        };
        let Some(actions) = ctx.actions.as_deref_mut() else {
            return Some(RouteResponse::json(
                "503 Service Unavailable",
                b"{\"error\":\"unavailable\"}",
            ));
        };
        actions.poll_in_flight(ctx.now_monotonic_ms);
        return Some(match actions.available_json(ctx.now_monotonic_ms) {
            Ok(bytes) => ok_json_bytes(bytes),
            Err(()) => RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}"),
        });
    }

    if let Some(raw_id) = req.path.strip_prefix("/api/v1/actions/") {
        let action_id = QuickActionId::from_str(raw_id)?;
        if req.method != "POST" {
            return Some(RouteResponse::method_not_allowed("POST"));
        }
        let Some(ctx) = tools else {
            return Some(RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}"));
        };
        return Some(handle_action_post(req, action_id, ctx));
    }

    None
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::web::{parse_http_request, route_request, route_request_with_tools};
    use std::os::unix::fs::{PermissionsExt, symlink};
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::time::{Duration, SystemTime};

    fn set_mtime(path: &std::path::Path, secs: i64) {
        std::fs::File::open(path)
            .unwrap()
            .set_modified(SystemTime::UNIX_EPOCH + Duration::from_secs(secs as u64))
            .unwrap();
    }

    const NOW_STR: &str = "2026-11-23T09:00:00Z";

    fn now_unix() -> i64 {
        parse_rfc3339(NOW_STR).unwrap()
    }

    fn base_ctx<'a>() -> DeviceToolsContext<'a> {
        DeviceToolsContext {
            expected_local_host: "192.168.50.2:8080",
            now_unix: now_unix(),
            now_monotonic_ms: 50_000,
            snapshot_dir: None,
            usb_udc_dir: None,
            phone_session_only: false,
            phone_identifiers_enabled: false,
            expected_uid: unsafe { libc::geteuid() },
            platform_radio: None,
            live_host_diagnostics: false,
            wifi_disconnects: None,
            event_ring: None,
            headunit_json: None,
            now_playing_json: None,
            bt_metrics_json: None,
            unknown_protocol_json: None,
            wifi_json: None,
            firmware_json: None,
            actions: None,
            fallback_scanner: None,
            ota_write_enabled: false,
            ota: None,
        }
    }

    fn get_req(path: &str) -> Vec<u8> {
        std::format!("GET {path} HTTP/1.1\r\nHost: 192.168.50.2:8080\r\n\r\n").into_bytes()
    }

    fn post_action_req(
        host: &str,
        path: &str,
        origin: Option<&str>,
        action_header: Option<&str>,
        content_type: Option<&str>,
        body: &[u8],
    ) -> Vec<u8> {
        let mut raw = std::format!("POST {path} HTTP/1.1\r\nHost: {host}\r\n");
        if let Some(o) = origin {
            raw.push_str(&std::format!("Origin: {o}\r\n"));
        }
        if let Some(ah) = action_header {
            raw.push_str(&std::format!("X-CatPlay-Action: {ah}\r\n"));
        }
        if let Some(ct) = content_type {
            raw.push_str(&std::format!("Content-Type: {ct}\r\n"));
        }
        raw.push_str(&std::format!("Content-Length: {}\r\n\r\n", body.len()));
        let mut out = raw.into_bytes();
        out.extend_from_slice(body);
        out
    }

    fn temp_private_dir(label: &str) -> std::path::PathBuf {
        static SEQ: AtomicU64 = AtomicU64::new(0);
        let dir = std::env::temp_dir().join(std::format!(
            "catplay-tools-{label}-{}-{}",
            std::process::id(),
            SEQ.fetch_add(1, Ordering::Relaxed)
        ));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        dir
    }

    #[test]
    fn event_ring_bounds_monotonicity_and_private_snapshot_validation() {
        let mut ring = EventRing::new();
        assert_eq!(
            ring.record(100, EventSource::Usb, EventState::Connected, EventReason::None),
            Ok(1)
        );
        assert_eq!(
            ring.record(100, EventSource::Phone, EventState::Connecting, EventReason::None),
            Ok(2)
        );
        // Uptime regression must fail closed.
        assert!(ring.record(99, EventSource::Phone, EventState::Failed, EventReason::Timeout).is_err());
        assert!(ring.record(MAX_UPTIME_MS + 1, EventSource::Error, EventState::Failed, EventReason::ProtocolError).is_err());

        for i in 3..=135u64 {
            let seq = ring.record(i * 100, EventSource::Service, EventState::Active, EventReason::None).unwrap();
            assert_eq!(seq, i as u32);
        }
        assert_eq!(ring.len(), 128);
        assert!(ring.is_truncated());

        let json_bytes = ring.to_json_bytes().unwrap();
        assert!(validate_events_json(&json_bytes).is_ok());
        let text = core::str::from_utf8(&json_bytes).unwrap();
        assert!(text.contains("\"seq\":8"));
        assert!(text.contains("\"seq\":135"));
        assert!(!text.contains("\"seq\":1,"));

        let mut ctx = base_ctx();
        ctx.event_ring = Some(&ring);
        let raw = get_req("/api/v1/events");
        let req = parse_http_request(&raw).unwrap();
        let resp = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(resp.code, "200 OK");
        assert_eq!(resp.body.as_ref(), json_bytes.as_slice());

        // A stale in-memory ring from a previous, longer-running boot cannot
        // claim its event monotonic uptime occurred during this new boot.
        ctx.now_monotonic_ms = 1_000;
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        ctx.now_monotonic_ms = 50_000;
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "200 OK");

        // Reject unknown fields, non-monotonic uptime, non-increasing seq, oversize.
        let bad_unknown = br#"{"schema_version":1,"truncated":false,"events":[{"seq":1,"uptime_ms":10,"source":"usb","state":"connected","reason":"none","mac":"aa:bb"}]}"#;
        assert!(validate_events_json(bad_unknown).is_err());
        let bad_uptime = br#"{"schema_version":1,"truncated":false,"events":[{"seq":1,"uptime_ms":200,"source":"usb","state":"connected","reason":"none"},{"seq":2,"uptime_ms":100,"source":"phone","state":"disconnected","reason":"timeout"}]}"#;
        assert!(validate_events_json(bad_uptime).is_err());
        let bad_seq = br#"{"schema_version":1,"truncated":false,"events":[{"seq":2,"uptime_ms":100,"source":"usb","state":"connected","reason":"none"},{"seq":2,"uptime_ms":200,"source":"phone","state":"disconnected","reason":"timeout"}]}"#;
        assert!(validate_events_json(bad_seq).is_err());
        assert!(validate_events_json(&alloc::vec![b' '; MAX_EVENTS_BYTES + 1]).is_err());

        // Private 0700/0600 file snapshot + symlink rejection.
        let dir = temp_private_dir("events");
        let file = dir.join("events-v1.json");
        std::fs::write(&file, &json_bytes).unwrap();
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o600)).unwrap();
        set_mtime(&file, now_unix() - 2);
        let cdir = std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        let mut fctx = base_ctx();
        fctx.snapshot_dir = Some(&cdir);
        let fresp = route_request_with_tools(&req, Some(&mut fctx));
        assert_eq!(fresp.code, "200 OK");

        // The same secure file must not be accepted after producer death,
        // device reboot, future-mtime tampering, or uptime reset.
        set_mtime(&file, now_unix() - 61);
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "503 Service Unavailable");
        set_mtime(&file, now_unix() - 55); // within TTL but from before this boot (50s)
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "503 Service Unavailable");
        set_mtime(&file, now_unix() + 6);
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "503 Service Unavailable");
        set_mtime(&file, now_unix() - 2);
        fctx.now_monotonic_ms = 50; // old snapshot from previous boot
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "503 Service Unavailable");
        fctx.now_monotonic_ms = 50_000;
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "200 OK");

        let victim = dir.join("victim.json");
        std::fs::rename(&file, &victim).unwrap();
        symlink(&victim, &file).unwrap();
        let sresp = route_request_with_tools(&req, Some(&mut fctx));
        assert_eq!(sresp.code, "503 Service Unavailable");
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn headunit_dto_validates_strict_schema_and_rejects_identifiers_or_absent_nullables() {
        let valid = br#"{"schema_version":1,"car_observed_at":"2026-11-23T08:59:30Z","displays":[{"width_px":800,"height_px":480,"max_fps":60,"input":{"knob":true,"low_fidelity_touch":false,"high_fidelity_touch":true,"touchpad":false,"primary_input_device":"touch_screen"}}],"displays_truncated":false,"hid_devices_count":3,"hid_devices_truncated":false,"car_enabled":{"alt_screen":true,"hevc":false,"view_areas":true,"corner_masks":false,"vehicle_state_protocol":true,"session_management":false},"phone_negotiated":null}"#;
        assert!(validate_headunit_json(valid, now_unix()).is_ok());

        let mut ctx = base_ctx();
        ctx.headunit_json = Some(valid);
        let raw = get_req("/api/v1/diagnostics/headunit");
        let req = parse_http_request(&raw).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "200 OK");

        // Future timestamp rejected.
        let future = std::str::from_utf8(valid).unwrap().replace("2026-11-23T08:59:30Z", "2026-11-23T09:00:10Z");
        assert!(validate_headunit_json(future.as_bytes(), now_unix()).is_err());

        // A valid historical handshake is NOT current live car context.
        let old = std::str::from_utf8(valid).unwrap().replace(
            "2026-11-23T08:59:30Z", "2026-11-23T08:58:00Z"
        );
        assert!(validate_headunit_json(old.as_bytes(), now_unix()).is_err());

        // An old or cross-reboot file with otherwise-valid current JSON
        // must never serve head-unit metadata as active.
        let dir = temp_private_dir("headunit-freshness");
        let file = dir.join("headunit-v1.json");
        std::fs::write(&file, valid).unwrap();
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o600)).unwrap();
        let cdir = std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        let mut file_ctx = base_ctx();
        file_ctx.snapshot_dir = Some(&cdir);
        set_mtime(&file, now_unix() - 2);
        assert_eq!(route_request_with_tools(&req, Some(&mut file_ctx)).code, "200 OK");
        for age_secs in [61, 55] {
            set_mtime(&file, now_unix() - age_secs);
            assert_eq!(route_request_with_tools(&req, Some(&mut file_ctx)).code,
                       "503 Service Unavailable");
        }
        set_mtime(&file, now_unix() + 6);
        assert_eq!(route_request_with_tools(&req, Some(&mut file_ctx)).code,
                   "503 Service Unavailable");
        std::fs::remove_dir_all(dir).unwrap();

        // Missing required nullable fields rejected.
        for omitted in [
            "\"phone_negotiated\":null",
            "\"width_px\":800,",
            "\"max_fps\":60,",
            "\"primary_input_device\":\"touch_screen\"",
        ] {
            let mutated = std::str::from_utf8(valid).unwrap().replace(omitted, "").replace(",}", "}");
            assert!(validate_headunit_json(mutated.as_bytes(), now_unix()).is_err(), "accepted omitted {omitted}");
        }

        // Unknown phone/car identifier rejected.
        let with_uuid = std::str::from_utf8(valid).unwrap().replace("\"hid_devices_count\":3", "\"hid_devices_count\":3,\"uuid\":\"ABC\"");
        assert!(validate_headunit_json(with_uuid.as_bytes(), now_unix()).is_err());

        // >64 HID devices rejected.
        let too_many_hid = std::str::from_utf8(valid).unwrap().replace("\"hid_devices_count\":3", "\"hid_devices_count\":65");
        assert!(validate_headunit_json(too_many_hid.as_bytes(), now_unix()).is_err());
    }

    #[test]
    fn now_playing_route_validates_private_snapshot_and_never_leaks_metadata() {
        let now = now_unix();
        let now_ms = u64::try_from(now).unwrap() * 1000;
        let sampled_ms = now_ms - 2_000;
        let valid = format!(
            r#"{{"schema_version":1,"title":"Night Drive","artist":"Band Name","album":"Album","playback_state":"playing","duration_ms":180000,"elapsed_ms":42000,"sampled_at":{sampled_ms}}}"#
        );
        let empty = r#"{"schema_version":1,"title":null,"artist":null,"album":null,"playback_state":"unknown","duration_ms":null,"elapsed_ms":null,"sampled_at":null}"#;
        assert!(validate_now_playing_json(valid.as_bytes(), now, 50_000).is_ok());

        let mut ctx = base_ctx();
        ctx.now_playing_json = Some(valid.as_bytes());
        let raw = get_req("/api/v1/media/now-playing");
        let req = parse_http_request(&raw).unwrap();
        let resp = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(resp.code, "200 OK");
        assert_eq!(resp.mime, "application/json; charset=utf-8");
        assert_eq!(
            resp.body.as_ref(),
            br#"{"available":true,"title":"Night Drive","artist":"Band Name","album":"Album","duration_ms":180000,"elapsed_ms":42000,"playback_status":"playing","source":"iap2"}"#
        );

        ctx.now_playing_json = Some(empty.as_bytes());
        let empty_resp = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(empty_resp.code, "200 OK");
        assert_eq!(empty_resp.body.as_ref(), br#"{"available":false}"#);

        let post_raw = b"POST /api/v1/media/now-playing HTTP/1.1\r\nHost: 192.168.50.2:8080\r\n\r\n";
        let post_req = parse_http_request(post_raw).unwrap();
        let post_resp = route_request_with_tools(&post_req, Some(&mut ctx));
        assert_eq!(post_resp.code, "405 Method Not Allowed");
        assert_eq!(post_resp.allowed_methods, "GET");

        ctx.now_playing_json = Some(valid.as_bytes());
        assert_eq!(route_request(&req).code, "503 Service Unavailable");

        let long_title = "A".repeat(MAX_NOW_PLAYING_TEXT_BYTES + 1);
        let mut invalid = std::vec![
            "{".to_string(),
            String::new(),
            valid.replace(r#""schema_version":1"#, r#""schema_version":1,"artwork":77"#),
            valid.replace(r#""schema_version":1"#, r#""schema_version":2"#),
            valid.replace(r#""playing""#, r#""buffering""#),
            valid.replace("Night Drive", &long_title),
            valid.replace("Night Drive", r"Night\nDrive"),
            valid.replace("Night Drive", "Night\u{202E}Drive"),
            valid.replace(r#""elapsed_ms":42000"#, r#""elapsed_ms":190000"#),
            valid.replace(r#""elapsed_ms":42000"#, r#""elapsed_ms":null"#),
            valid.replace(
                &format!(r#","sampled_at":{sampled_ms}"#),
                "",
            ),
            valid.replace(
                &format!(r#""sampled_at":{sampled_ms}"#),
                r#""sampled_at":null"#,
            ),
            valid.replace(
                &format!(r#""sampled_at":{sampled_ms}"#),
                &format!(r#""sampled_at":{}"#, now_ms + 6_000),
            ),
            valid.replace(
                &format!(r#""sampled_at":{sampled_ms}"#),
                &format!(r#""sampled_at":{}"#, now_ms - 51_000),
            ),
        ];
        let mut oversized = Vec::new();
        oversized.resize(MAX_NOW_PLAYING_BYTES + 1, b' ');
        invalid.push(std::string::String::from_utf8(oversized).unwrap());
        for bad in &invalid {
            assert!(
                validate_now_playing_json(bad.as_bytes(), now, 50_000).is_err(),
                "accepted invalid now-playing snapshot: {bad}"
            );
            ctx.now_playing_json = Some(bad.as_bytes());
            let refused = route_request_with_tools(&req, Some(&mut ctx));
            assert_eq!(refused.code, "503 Service Unavailable");
            assert_eq!(refused.body.as_ref(), br#"{"error":"unavailable"}"#);
        }

        let dir = temp_private_dir("now-playing");
        let file = dir.join("now-playing-v1.json");
        std::fs::write(&file, valid.as_bytes()).unwrap();
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o600)).unwrap();
        let cdir = std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        let mut fctx = base_ctx();
        fctx.snapshot_dir = Some(&cdir);
        set_mtime(&file, now - 2);
        let ok_file = route_request_with_tools(&req, Some(&mut fctx));
        assert_eq!(ok_file.code, "200 OK");
        assert_eq!(
            ok_file.body.as_ref(),
            br#"{"available":true,"title":"Night Drive","artist":"Band Name","album":"Album","duration_ms":180000,"elapsed_ms":42000,"playback_status":"playing","source":"iap2"}"#
        );
        for mtime in [now - 61, now - 55, now + 6] {
            set_mtime(&file, mtime);
            let refused = route_request_with_tools(&req, Some(&mut fctx));
            assert_eq!(refused.code, "503 Service Unavailable");
            assert_eq!(refused.body.as_ref(), br#"{"error":"unavailable"}"#);
        }
        set_mtime(&file, now - 2);
        fctx.now_monotonic_ms = 50;
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "503 Service Unavailable");
        fctx.now_monotonic_ms = 50_000;
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "200 OK");
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o644)).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "503 Service Unavailable");
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o600)).unwrap();
        std::fs::write(&file, b"").unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "503 Service Unavailable");
        std::fs::write(&file, valid.as_bytes()).unwrap();
        set_mtime(&file, now - 2);
        let victim = dir.join("victim.json");
        std::fs::rename(&file, &victim).unwrap();
        symlink(&victim, &file).unwrap();
        let linked = route_request_with_tools(&req, Some(&mut fctx));
        assert_eq!(linked.code, "503 Service Unavailable");
        assert_eq!(linked.body.as_ref(), br#"{"error":"unavailable"}"#);
        std::fs::remove_dir_all(dir).unwrap();
    }

    fn album_art_metadata(
        byte_len: usize,
        mime: &str,
        transfer_id: u8,
        generation: u64,
        sampled_at: &str,
    ) -> String {
        format!(
            r#"{{"schema_version":1,"sampled_at":"{sampled_at}","mime":"{mime}","byte_len":{byte_len},"transfer_id":{transfer_id},"generation":{generation},"bin_file":"album-art-v1.bin"}}"#
        )
    }

    fn album_art_jpeg() -> Vec<u8> {
        let mut bytes = std::vec![0xFF, 0xD8, 0xFF, 0xE0];
        bytes.extend_from_slice(b"SECRET_ALBUM_ART_JPEG_PAYLOAD");
        bytes
    }

    fn album_art_png() -> Vec<u8> {
        let mut bytes = std::vec![0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];
        bytes.extend_from_slice(b"SECRET_ALBUM_ART_PNG_PAYLOAD");
        bytes
    }

    #[test]
    fn album_art_route_validates_private_snapshot_pair_and_never_leaks_bytes() {
        let now = now_unix();
        let jpeg = album_art_jpeg();
        let png = album_art_png();
        let dir = temp_private_dir("album-art");
        let meta_path = dir.join("album-art-v1.json");
        let bin_path = dir.join("album-art-v1.bin");
        let cdir = std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        let mut ctx = base_ctx();
        ctx.snapshot_dir = Some(&cdir);
        let raw = get_req("/api/v1/media/album-art");
        let req = parse_http_request(&raw).unwrap();
        let write_private = |path: &std::path::Path, bytes: &[u8]| {
            std::fs::write(path, bytes).unwrap();
            std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o600)).unwrap();
            set_mtime(path, now - 2);
        };
        let write_pair = |bytes: &[u8], mime: &str, byte_len: usize,
                          transfer_id: u8, generation: u64, sampled_at: &str| {
            write_private(&bin_path, bytes);
            write_private(
                &meta_path,
                album_art_metadata(byte_len, mime, transfer_id, generation, sampled_at)
                    .as_bytes(),
            );
        };
        let contains = |haystack: &[u8], needle: &[u8]| {
            haystack.windows(needle.len()).any(|window| window == needle)
        };
        let leaks = |resp: &RouteResponse| {
            let body = resp.body.as_ref();
            !contains(body, b"SECRET_ALBUM_ART")
                && !contains(body, b"album-art-v1")
                && !contains(body, dir.to_str().unwrap().as_bytes())
        };

        // No context (unwired/default listener) fails closed.
        let unwired = route_request(&req);
        assert_eq!(unwired.code, "503 Service Unavailable");
        assert_eq!(unwired.body.as_ref(), br#"{"error":"unavailable"}"#);

        // GET-only route with an explicit Allow header on other methods.
        let post_raw = b"POST /api/v1/media/album-art HTTP/1.1\r\nHost: 192.168.50.2:8080\r\n\r\n";
        let post_req = parse_http_request(post_raw).unwrap();
        let post_resp = route_request_with_tools(&post_req, Some(&mut ctx));
        assert_eq!(post_resp.code, "405 Method Not Allowed");
        assert_eq!(post_resp.allowed_methods, "GET");
        assert_eq!(post_resp.body.as_ref(), br#"{"error":"method_not_allowed"}"#);

        write_pair(&jpeg, ALBUM_ART_MIME_JPEG, jpeg.len(), 129, 42, NOW_STR);
        let ok_jpeg = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(ok_jpeg.code, "200 OK");
        assert_eq!(ok_jpeg.mime, "image/jpeg");
        assert_eq!(ok_jpeg.body.as_ref(), jpeg.as_slice());
        assert_eq!(ok_jpeg.allowed_methods, "");

        write_pair(&png, ALBUM_ART_MIME_PNG, png.len(), 7, 99, NOW_STR);
        let ok_png = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(ok_png.code, "200 OK");
        assert_eq!(ok_png.mime, "image/png");
        assert_eq!(ok_png.body.as_ref(), png.as_slice());

        // Missing metadata or binary.
        write_pair(&jpeg, ALBUM_ART_MIME_JPEG, jpeg.len(), 129, 42, NOW_STR);
        std::fs::remove_file(&meta_path).unwrap();
        let missing_meta = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(missing_meta.code, "503 Service Unavailable");
        assert!(leaks(&missing_meta));
        assert_eq!(missing_meta.body.as_ref(), br#"{"error":"unavailable"}"#);
        write_pair(&jpeg, ALBUM_ART_MIME_JPEG, jpeg.len(), 129, 42, NOW_STR);
        std::fs::remove_file(&bin_path).unwrap();
        let missing_bin = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(missing_bin.code, "503 Service Unavailable");
        assert!(leaks(&missing_bin));

        // Oversized metadata or binary.
        write_pair(&jpeg, ALBUM_ART_MIME_JPEG, jpeg.len(), 129, 42, NOW_STR);
        write_private(&meta_path, &std::vec![b' '; MAX_ALBUM_ART_METADATA_BYTES + 1]);
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        write_private(&meta_path, album_art_metadata(jpeg.len(), "image/jpeg", 129, 42, NOW_STR).as_bytes());
        let mut oversized_bin = std::vec![0u8; MAX_ALBUM_ART_BYTES + 1];
        oversized_bin[..3].copy_from_slice(&[0xFF, 0xD8, 0xFF]);
        write_private(&bin_path, &oversized_bin);
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");

        // Declared MIME magic must match the actual binary bytes.
        for (bytes, mime) in [
            (png.as_slice(), ALBUM_ART_MIME_JPEG),
            (jpeg.as_slice(), ALBUM_ART_MIME_PNG),
            (b"not an image".as_slice(), ALBUM_ART_MIME_JPEG),
        ] {
            write_pair(bytes, mime, bytes.len(), 129, 42, NOW_STR);
            let bad = route_request_with_tools(&req, Some(&mut ctx));
            assert_eq!(bad.code, "503 Service Unavailable", "{mime}");
            assert!(leaks(&bad));
        }

        // Metadata length mismatch and strict schema rejections.
        write_pair(&jpeg, ALBUM_ART_MIME_JPEG, jpeg.len() + 1, 129, 42, NOW_STR);
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        let valid_meta = album_art_metadata(jpeg.len(), "image/jpeg", 129, 42, NOW_STR);
        let invalid_metadata = std::vec![
            valid_meta.replace(r#""schema_version":1"#, r#""schema_version":2"#),
            valid_meta.replace(r#""bin_file":"album-art-v1.bin""#, r#""bin_file":"other.bin""#),
            valid_meta.replace(r#""mime":"image/jpeg""#, r#""mime":"image/gif""#),
            valid_meta.replace(r#""schema_version":1"#, r#""schema_version":1,"extra":1"#),
            valid_meta.replace(NOW_STR, "2000-01-01T00:00:00Z"),
            std::string::String::from("{"),
            std::string::String::new(),
        ];
        for bad_meta in invalid_metadata {
            write_pair(&jpeg, ALBUM_ART_MIME_JPEG, jpeg.len(), 129, 42, NOW_STR);
            write_private(&meta_path, bad_meta.as_bytes());
            let refused = route_request_with_tools(&req, Some(&mut ctx));
            assert_eq!(refused.code, "503 Service Unavailable", "{bad_meta}");
            assert!(leaks(&refused));
        }

        // Stale/future metadata and future binary mtimes fail closed. The
        // binary is intentionally allowed past the 60 s metadata age window
        // while it remains from the current boot.
        write_pair(&jpeg, ALBUM_ART_MIME_JPEG, jpeg.len(), 129, 42, NOW_STR);
        for mtime in [now - 61, now + 6] {
            set_mtime(&meta_path, mtime);
            let stale_meta = route_request_with_tools(&req, Some(&mut ctx));
            assert_eq!(stale_meta.code, "503 Service Unavailable");
            assert_eq!(stale_meta.body.as_ref(), br#"{"error":"unavailable"}"#);
            set_mtime(&meta_path, now - 2);
        }
        set_mtime(&bin_path, now + 6);
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        set_mtime(&bin_path, now - 2);

        // A same-boot binary older than 60 s is accepted when metadata is fresh.
        ctx.now_monotonic_ms = 200_000;
        set_mtime(&bin_path, now - 61);
        let old_bin = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(old_bin.code, "200 OK");
        assert_eq!(old_bin.mime, "image/jpeg");
        assert_eq!(old_bin.body.as_ref(), jpeg.as_slice());
        set_mtime(&bin_path, now - 2);

        // Previous-boot metadata or binary is still rejected.
        ctx.now_monotonic_ms = 50_000;
        set_mtime(&meta_path, now - 55);
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        set_mtime(&meta_path, now - 2);
        set_mtime(&bin_path, now - 55);
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        set_mtime(&bin_path, now - 2);

        // Wrong file mode, wrong directory mode and symlinks are rejected.
        std::fs::set_permissions(&meta_path, std::fs::Permissions::from_mode(0o644)).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        std::fs::set_permissions(&meta_path, std::fs::Permissions::from_mode(0o600)).unwrap();
        std::fs::set_permissions(&bin_path, std::fs::Permissions::from_mode(0o644)).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        std::fs::set_permissions(&bin_path, std::fs::Permissions::from_mode(0o600)).unwrap();
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        let meta_victim = dir.join("meta-victim.json");
        std::fs::rename(&meta_path, &meta_victim).unwrap();
        symlink(&meta_victim, &meta_path).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        std::fs::remove_file(&meta_path).unwrap();
        std::fs::rename(&meta_victim, &meta_path).unwrap();
        let bin_victim = dir.join("bin-victim.bin");
        std::fs::rename(&bin_path, &bin_victim).unwrap();
        symlink(&bin_victim, &bin_path).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");

        // Restoring a valid private pair succeeds again.
        std::fs::remove_file(&bin_path).unwrap();
        std::fs::rename(&bin_victim, &bin_path).unwrap();
        set_mtime(&bin_path, now - 2);
        let restored = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(restored.code, "200 OK");
        assert_eq!(restored.mime, "image/jpeg");
        assert_eq!(restored.body.as_ref(), jpeg.as_slice());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn album_art_accepts_fresh_metadata_with_same_boot_old_binary() {
        let now = now_unix();
        let jpeg = album_art_jpeg();
        let dir = temp_private_dir("album-art-old-bin");
        let meta_path = dir.join("album-art-v1.json");
        let bin_path = dir.join("album-art-v1.bin");
        std::fs::write(&bin_path, &jpeg).unwrap();
        std::fs::set_permissions(&bin_path, std::fs::Permissions::from_mode(0o600)).unwrap();
        set_mtime(&bin_path, now - 120);
        std::fs::write(
            &meta_path,
            album_art_metadata(jpeg.len(), ALBUM_ART_MIME_JPEG, 129, 42, NOW_STR).as_bytes(),
        )
        .unwrap();
        std::fs::set_permissions(&meta_path, std::fs::Permissions::from_mode(0o600)).unwrap();
        set_mtime(&meta_path, now - 2);

        let cdir = std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        let mut ctx = base_ctx();
        ctx.snapshot_dir = Some(&cdir);
        ctx.now_monotonic_ms = 300_000;
        let raw = get_req("/api/v1/media/album-art");
        let req = parse_http_request(&raw).unwrap();
        let resp = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(resp.code, "200 OK");
        assert_eq!(resp.mime, "image/jpeg");
        assert_eq!(resp.body.as_ref(), jpeg.as_slice());

        // Fresh metadata is still required: an old metadata mtime fails closed.
        set_mtime(&meta_path, now - 61);
        let stale_meta = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(stale_meta.code, "503 Service Unavailable");
        assert_eq!(stale_meta.body.as_ref(), br#"{"error":"unavailable"}"#);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn album_art_pair_race_on_metadata_identity_fails_closed() {
        let now = now_unix();
        let jpeg = album_art_jpeg();
        let first_raw = album_art_metadata(jpeg.len(), ALBUM_ART_MIME_JPEG, 4, 11, NOW_STR);
        let first = parse_album_art_metadata(first_raw.as_bytes(), now).unwrap();
        let same = parse_album_art_metadata(first_raw.as_bytes(), now).unwrap();
        assert!(album_art_pair_matches(&first, &jpeg, &same));

        for changed in [
            album_art_metadata(jpeg.len() + 1, ALBUM_ART_MIME_JPEG, 4, 11, NOW_STR),
            album_art_metadata(jpeg.len(), ALBUM_ART_MIME_PNG, 4, 11, NOW_STR),
            album_art_metadata(jpeg.len(), ALBUM_ART_MIME_JPEG, 5, 11, NOW_STR),
            album_art_metadata(jpeg.len(), ALBUM_ART_MIME_JPEG, 4, 12, NOW_STR),
        ] {
            let second = parse_album_art_metadata(changed.as_bytes(), now).unwrap();
            assert!(!album_art_pair_matches(&first, &jpeg, &second), "{changed}");
        }
        // The binary must also still satisfy the declared metadata length/magic.
        assert!(!album_art_pair_matches(&first, &jpeg[..jpeg.len() - 1], &same));
        let mut wrong_magic = jpeg.clone();
        wrong_magic[0] = 0;
        assert!(!album_art_pair_matches(&first, &wrong_magic, &same));
    }

    fn bt_backend_fixture(backend: &str) -> String {
        std::format!(
            r#"{{"backend":"{backend}","connect_attempts":3,"connect_successes":2,"connect_failures":1,"reconnect_attempts":1,"reconnect_successes":1,"reconnect_failures":0,"pairing_attempts":2,"pairing_successes":2,"pairing_failures":0,"unexpected_drops":0,"connect_latency_ms":{{"count":3,"min_ms":80,"max_ms":160,"sum_ms":360,"average_ms":120.0,"last_ms":160}},"time_to_carplay_ms":{{"count":0,"min_ms":null,"max_ms":null,"sum_ms":0,"average_ms":null,"last_ms":null}},"pairing_latency_ms":{{"count":1,"min_ms":40,"max_ms":40,"sum_ms":40,"average_ms":40.0,"last_ms":40}}}}"#
        )
    }

    fn bt_metrics_fixture() -> String {
        std::format!(
            r#"{{"schema_version":1,"sampled_at":"{NOW_STR}","backends":[{},{}]}}"#,
            bt_backend_fixture("bluez"),
            bt_backend_fixture("kernel"),
        )
    }

    fn unknown_protocol_fixture(capture: Option<&str>) -> String {
        let capture = capture.map_or(String::new(), |value| std::format!(r#","capture":{value}"#));
        std::format!(
            r#"{{"schema_version":1,"sampled_at":"{NOW_STR}","entries":[{{"channel":"iap2","kind":"message_id","key":"0x1234","count":3}}],"dropped_distinct":2,"total_observations":7{capture}}}"#
        )
    }

    #[test]
    fn bt_metrics_route_validates_private_snapshot_and_never_leaks_data() {
        let now = now_unix();
        let valid = bt_metrics_fixture();
        assert!(validate_bt_metrics_json(valid.as_bytes(), now, 50_000).is_ok());

        let mut ctx = base_ctx();
        ctx.bt_metrics_json = Some(valid.as_bytes());
        let raw = get_req("/api/v1/diagnostics/bt-metrics");
        let req = parse_http_request(&raw).unwrap();
        let resp = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(resp.code, "200 OK");
        assert_eq!(resp.mime, "application/json; charset=utf-8");
        let body: serde_json::Value = serde_json::from_slice(resp.body.as_ref()).unwrap();
        assert_eq!(body["schema_version"], 1);
        assert_eq!(body["sampled_at"], NOW_STR);
        assert_eq!(body["backends"][0]["backend"], "bluez");
        assert_eq!(body["backends"][1]["backend"], "kernel");
        assert_eq!(body["backends"][0]["connect_attempts"], 3);
        assert_eq!(body["backends"][0]["connect_latency_ms"]["average_ms"], 120.0);
        assert!(body["backends"][0].get("mac").is_none());

        let post_raw = b"POST /api/v1/diagnostics/bt-metrics HTTP/1.1\r\nHost: 192.168.50.2:8080\r\n\r\n";
        let post_req = parse_http_request(post_raw).unwrap();
        let post_resp = route_request_with_tools(&post_req, Some(&mut ctx));
        assert_eq!(post_resp.code, "405 Method Not Allowed");
        assert_eq!(post_resp.allowed_methods, "GET");
        assert_eq!(route_request(&req).code, "503 Service Unavailable");

        let null_latency = r#"{"count":0,"min_ms":null,"max_ms":null,"sum_ms":0,"average_ms":null,"last_ms":null}"#;
        let missing_min = r#"{"count":0,"max_ms":null,"sum_ms":0,"average_ms":null,"last_ms":null}"#;
        let bad_count_zero = r#"{"count":0,"min_ms":0,"max_ms":null,"sum_ms":0,"average_ms":null,"last_ms":null}"#;
        let bad_latency_bounds = r#"{"count":1,"min_ms":9,"max_ms":8,"sum_ms":17,"average_ms":8.5,"last_ms":8}"#;
        let mut invalid = std::vec![
            String::new(),
            "{".to_string(),
            valid.replace(r#""schema_version":1"#, r#""schema_version":2"#),
            valid.replace(r#""schema_version":1"#, r#""schema_version":1,"mac":"aa:bb:cc:dd:ee:ff""#),
            valid.replace(r#""backend":"bluez""#, r#""backend":"hci0""#),
            valid.replace(r#""backend":"kernel""#, r#""backend":"bluez""#),
            valid.replace(&std::format!(r#""backends":[{},{}]"#, bt_backend_fixture("bluez"), bt_backend_fixture("kernel")),
                &std::format!(r#""backends":[{}]"#, bt_backend_fixture("bluez"))),
            valid.replace(null_latency, missing_min),
            valid.replace(null_latency, bad_count_zero),
            valid.replace(
                r#"{"count":3,"min_ms":80,"max_ms":160,"sum_ms":360,"average_ms":120.0,"last_ms":160}"#,
                bad_latency_bounds,
            ),
            valid.replace(NOW_STR, "2026-11-23T08:58:30Z"),
            valid.replace(NOW_STR, "2026-11-23T09:00:10Z"),
            valid.replace(NOW_STR, "2026-11-23T08:59:05Z"),
        ];
        let mut oversized = Vec::new();
        oversized.resize(MAX_BT_METRICS_BYTES + 1, b' ');
        invalid.push(String::from_utf8(oversized).unwrap());
        for bad in &invalid {
            assert!(
                validate_bt_metrics_json(bad.as_bytes(), now, 50_000).is_err(),
                "accepted invalid bt-metrics snapshot: {bad}"
            );
            ctx.bt_metrics_json = Some(bad.as_bytes());
            let refused = route_request_with_tools(&req, Some(&mut ctx));
            assert_eq!(refused.code, "503 Service Unavailable");
            assert_eq!(refused.body.as_ref(), br#"{"error":"unavailable"}"#);
        }

        let dir = temp_private_dir("bt-metrics");
        let file = dir.join("bt-metrics-v1.json");
        std::fs::write(&file, valid.as_bytes()).unwrap();
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o600)).unwrap();
        let cdir = std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        let mut fctx = base_ctx();
        fctx.snapshot_dir = Some(&cdir);
        set_mtime(&file, now - 2);
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "200 OK");
        for mtime in [now - 61, now - 55, now + 6] {
            set_mtime(&file, mtime);
            assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "503 Service Unavailable");
        }
        set_mtime(&file, now - 2);
        fctx.now_monotonic_ms = 50;
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "503 Service Unavailable");
        fctx.now_monotonic_ms = 50_000;
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o644)).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "503 Service Unavailable");
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o600)).unwrap();
        std::fs::write(&file, valid.as_bytes()).unwrap();
        set_mtime(&file, now - 2);
        let victim = dir.join("victim.json");
        std::fs::rename(&file, &victim).unwrap();
        symlink(&victim, &file).unwrap();
        let linked = route_request_with_tools(&req, Some(&mut fctx));
        assert_eq!(linked.code, "503 Service Unavailable");
        assert_eq!(linked.body.as_ref(), br#"{"error":"unavailable"}"#);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn unknown_protocol_route_validates_strict_schema_optional_capture_and_never_logs_hex() {
        let now = now_unix();
        let disabled = unknown_protocol_fixture(None);
        assert!(validate_unknown_protocol_json(disabled.as_bytes(), now, 50_000).is_ok());
        let capture = r#"{"schema_version":1,"enabled":true,"entries":[{"channel":"iap2","kind":"message_id","key":"0x5678","count":1,"redacted":false,"byte_len":4,"hex":"deadbeef","truncated":false},{"channel":"airplay","kind":"command","key":"passphrase","count":2,"redacted":true,"byte_len":12,"hex":null,"truncated":false}],"dropped_bytes":0,"dropped_entries":0,"truncated":false}"#;
        let enabled = unknown_protocol_fixture(Some(capture));
        assert!(validate_unknown_protocol_json(enabled.as_bytes(), now, 50_000).is_ok());

        let mut ctx = base_ctx();
        ctx.unknown_protocol_json = Some(disabled.as_bytes());
        let raw = get_req("/api/v1/diagnostics/unknown-protocol");
        let req = parse_http_request(&raw).unwrap();
        let resp = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(resp.code, "200 OK");
        let body: serde_json::Value = serde_json::from_slice(resp.body.as_ref()).unwrap();
        assert_eq!(body["schema_version"], 1);
        assert_eq!(body["sampled_at"], NOW_STR);
        assert_eq!(body["dropped_distinct"], 2);
        assert_eq!(body["total_observations"], 7);
        assert_eq!(body["entries"][0]["key"], "0x1234");
        assert!(body.get("capture").is_none());

        ctx.unknown_protocol_json = Some(enabled.as_bytes());
        let with_capture = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(with_capture.code, "200 OK");
        let body: serde_json::Value = serde_json::from_slice(with_capture.body.as_ref()).unwrap();
        assert_eq!(body["capture"]["schema_version"], 1);
        assert_eq!(body["capture"]["enabled"], true);
        assert_eq!(body["capture"]["entries"][0]["hex"], "deadbeef");
        assert!(body["capture"]["entries"][1]["hex"].is_null());

        let post_raw = b"POST /api/v1/diagnostics/unknown-protocol HTTP/1.1\r\nHost: 192.168.50.2:8080\r\n\r\n";
        let post_req = parse_http_request(post_raw).unwrap();
        let post_resp = route_request_with_tools(&post_req, Some(&mut ctx));
        assert_eq!(post_resp.code, "405 Method Not Allowed");
        assert_eq!(post_resp.allowed_methods, "GET");
        assert_eq!(route_request(&req).code, "503 Service Unavailable");

        let mut invalid = std::vec![
            String::new(),
            "{".to_string(),
            disabled.replace(r#""schema_version":1"#, r#""schema_version":2"#),
            disabled.replace(r#""schema_version":1"#, r#""schema_version":1,"payload":"SECRET""#),
            disabled.replace(r#""dropped_distinct":2,"#, ""),
            disabled.replace(r#""channel":"iap2""#, r#""channel":"ia p2""#),
            disabled.replace(r#""key":"0x1234""#, &std::format!(r#""key":"{}""#, "A".repeat(49))),
            disabled.replace(r#""key":"0x1234""#, r#""key":"has space""#),
            disabled.replace(NOW_STR, "2026-11-23T08:58:30Z"),
            disabled.replace(NOW_STR, "2026-11-23T09:00:10Z"),
            disabled.replace(NOW_STR, "2026-11-23T08:59:05Z"),
            unknown_protocol_fixture(Some("null")),
            unknown_protocol_fixture(Some(capture)).replace(r#""schema_version":1,"enabled""#, r#""schema_version":2,"enabled""#),
            unknown_protocol_fixture(Some(capture)).replace(r#""hex":"deadbeef""#, r#""hex":"DEADBEEF""#),
            unknown_protocol_fixture(Some(capture)).replace(r#""hex":"deadbeef""#, r#""hex":"abc""#),
            unknown_protocol_fixture(Some(capture)).replace(r#""byte_len":4,"hex":"deadbeef""#, r#""byte_len":1,"hex":"deadbeef""#),
            unknown_protocol_fixture(Some(capture)).replace(r#""redacted":true,"byte_len":12,"hex":null"#, r#""redacted":true,"byte_len":12,"hex":"abcd""#),
            unknown_protocol_fixture(Some(capture)).replace(r#""hex":null,"#, ""),
            unknown_protocol_fixture(Some(capture)).replace(r#""enabled":true,"entries":["#, r#""enabled":false,"entries":["#),
        ];
        let mut oversized = Vec::new();
        oversized.resize(MAX_UNKNOWN_PROTOCOL_BYTES + 1, b' ');
        invalid.push(String::from_utf8(oversized).unwrap());
        for bad in &invalid {
            assert!(
                validate_unknown_protocol_json(bad.as_bytes(), now, 50_000).is_err(),
                "accepted invalid unknown-protocol snapshot: {bad}"
            );
            ctx.unknown_protocol_json = Some(bad.as_bytes());
            let refused = route_request_with_tools(&req, Some(&mut ctx));
            assert_eq!(refused.code, "503 Service Unavailable");
            assert_eq!(refused.body.as_ref(), br#"{"error":"unavailable"}"#);
        }

        let dir = temp_private_dir("unknown-protocol");
        let file = dir.join("unknown-protocol-v1.json");
        std::fs::write(&file, enabled.as_bytes()).unwrap();
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o600)).unwrap();
        let cdir = std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        let mut fctx = base_ctx();
        fctx.snapshot_dir = Some(&cdir);
        set_mtime(&file, now - 2);
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "200 OK");
        for mtime in [now - 61, now - 55, now + 6] {
            set_mtime(&file, mtime);
            assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "503 Service Unavailable");
        }
        set_mtime(&file, now - 2);
        fctx.now_monotonic_ms = 50;
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "503 Service Unavailable");
        fctx.now_monotonic_ms = 50_000;
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o644)).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut fctx)).code, "503 Service Unavailable");
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o600)).unwrap();
        std::fs::write(&file, enabled.as_bytes()).unwrap();
        set_mtime(&file, now - 2);
        let victim = dir.join("victim.json");
        std::fs::rename(&file, &victim).unwrap();
        symlink(&victim, &file).unwrap();
        let linked = route_request_with_tools(&req, Some(&mut fctx));
        assert_eq!(linked.code, "503 Service Unavailable");
        assert_eq!(linked.body.as_ref(), br#"{"error":"unavailable"}"#);
        assert!(!std::str::from_utf8(linked.body.as_ref()).unwrap().contains("deadbeef"));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn wifi_diagnostics_enforces_platform_grounding_ap_null_rssi_and_band_coherence() {
        let ap_doc = WifiDiagnosticsV1::from_platform_radio(
            Radio::AIC8800D80,
            NOW_STR,
            Some(WifiPlatformSample {
                state: WifiState::Connected,
                mode: WifiMode::Ap,
                channel: Some(36),
                frequency_mhz: Some(5180),
                signal_dbm: None,
                client_count: Some(1),
                tx_retries: Some(12),
                disconnects: Some(2),
            }),
        )
        .unwrap()
        .to_json_bytes()
        .unwrap();

        let mut ctx = base_ctx();
        ctx.platform_radio = Some(Radio::AIC8800D80);
        ctx.wifi_json = Some(&ap_doc);
        let raw = get_req("/api/v1/diagnostics/wifi");
        let req = parse_http_request(&raw).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "200 OK");

        // Station mode with RSSI and null client_count is valid.
        let sta_doc = WifiDiagnosticsV1::from_platform_radio(
            Radio::AIC8800D80,
            NOW_STR,
            Some(WifiPlatformSample {
                state: WifiState::Connected,
                mode: WifiMode::Station,
                channel: Some(6),
                frequency_mhz: Some(2437),
                signal_dbm: Some(-58),
                client_count: None,
                tx_retries: Some(0),
                disconnects: Some(0),
            }),
        )
        .unwrap()
        .to_json_bytes()
        .unwrap();
        assert!(validate_wifi_json(&sta_doc, now_unix(), Some(Radio::AIC8800D80)).is_ok());

        // Reject AP mode with invented RSSI.
        assert!(WifiDiagnosticsV1::from_platform_radio(
            Radio::AIC8800D80,
            NOW_STR,
            Some(WifiPlatformSample {
                state: WifiState::Connected,
                mode: WifiMode::Ap,
                channel: Some(36),
                frequency_mhz: Some(5180),
                signal_dbm: Some(-40),
                client_count: Some(1),
                tx_retries: None,
                disconnects: None,
            }),
        ).is_err());

        // Reject mismatched channel/frequency (ch 6 on 5180 MHz).
        let mismatch = core::str::from_utf8(&ap_doc).unwrap().replace("\"channel\":36", "\"channel\":6");
        assert!(validate_wifi_json(mismatch.as_bytes(), now_unix(), Some(Radio::AIC8800D80)).is_err());

        // Reject connected claim when actual platform radio is Offline.
        assert!(validate_wifi_json(&ap_doc, now_unix(), Some(Radio::Offline)).is_err());

        // Platform Offline helper emits truthful unavailable state.
        let offline_doc = WifiDiagnosticsV1::from_platform_radio(Radio::Offline, NOW_STR, None)
            .unwrap()
            .to_json_bytes()
            .unwrap();
        assert!(validate_wifi_json(&offline_doc, now_unix(), Some(Radio::Offline)).is_ok());

        // Reject stale (>60s) and future (>5s).
        assert!(validate_wifi_json(&ap_doc, now_unix() + 61, None).is_err());
        assert!(validate_wifi_json(&ap_doc, now_unix() - 6, None).is_err());
    }

    #[test]
    fn firmware_info_sanitizes_labels_and_rejects_incoherent_storage_or_secrets() {
        let valid = FirmwareInfoV1::build(
            NOW_STR,
            Some("v851se-2026.11"),
            Some("7.2.13-c2a"),
            Some("erofs-2026-11-23"),
            Some("dev-host-1"),
            Some(16 * 1024 * 1024),
            Some(4 * 1024 * 1024),
            UpdateState::Idle,
        )
        .unwrap()
        .to_json_bytes()
        .unwrap();

        let mut ctx = base_ctx();
        ctx.firmware_json = Some(&valid);
        let raw = get_req("/api/v1/firmware");
        let req = parse_http_request(&raw).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "200 OK");

        // Reject paths, MAC/colon identifiers, secrets, and free > total.
        assert!(FirmwareInfoV1::build(NOW_STR, Some("/etc/passwd"), None, None, None, None, None, UpdateState::Unknown).is_err());
        assert!(FirmwareInfoV1::build(NOW_STR, None, None, None, Some("aa:bb:cc:dd:ee:ff"), None, None, UpdateState::Unknown).is_err());
        assert!(FirmwareInfoV1::build(NOW_STR, None, None, None, Some("admin-secret-1"), None, None, UpdateState::Unknown).is_err());
        assert!(FirmwareInfoV1::build(NOW_STR, Some("1.0"), None, None, None, Some(100), Some(101), UpdateState::Idle).is_err());
        assert!(FirmwareInfoV1::build(NOW_STR, Some("1.0"), None, None, None, None, Some(50), UpdateState::Idle).is_err());

        // Reject omitted nullable key and stale timestamp on wire.
        let omitted = core::str::from_utf8(&valid).unwrap().replace("\"build_id\":\"dev-host-1\",", "");
        assert!(validate_firmware_json(omitted.as_bytes(), now_unix()).is_err());
        assert!(validate_firmware_json(&valid, now_unix() + 61).is_err());
    }

    #[test]
    fn yunlian_advertises_implemented_actions_only_with_handlers_enabled() {
        let preconditions = ActionPreconditions::for_platform(&BootPlatform::V851SeYunlian);
        assert!(preconditions.phone_session_controllable);
        assert!(preconditions.udc_controller_verified);
        assert!(preconditions.service_supervisor_verified);
        assert!(preconditions.recovery_verified);

        let mut ctrl = QuickActionsController::new(preconditions);
        assert!(!ctrl.is_enabled(QuickActionId::RestartService));
        assert_eq!(ctrl.available_json(0).unwrap(), br#"{"schema_version":1,"available":[]}"#);
        for action in QuickActionId::ALL {
            ctrl.enable_handler(action, true);
            assert!(ctrl.is_enabled(action), "{action:?} enabled once handler is wired");
            assert!(ctrl.is_advertised(action, 0), "{action:?} advertised");
        }
        assert_eq!(ctrl.available_json(0).unwrap(), br#"{"schema_version":1,"available":["reconnect-phone","rescan-usb","restart-service","reboot-dongle"]}"#);
    }

    #[test]
    fn quick_actions_enforce_preconditions_same_origin_json_confirm_and_rate_limits() {
        // Disabled preconditions remain fail-closed even with a handler flag.
        let disabled = ActionPreconditions::default();
        let mut disabled_ctrl = QuickActionsController::new(disabled);
        disabled_ctrl.enable_handler(QuickActionId::RebootDongle, true);
        assert_eq!(disabled_ctrl.available_json(50_000).unwrap(), br#"{"schema_version":1,"available":[]}"#);

        // Verified preconditions + explicit handler opt-in advertises only safe subset.
        let mut ctrl = QuickActionsController::new(ActionPreconditions {
            phone_session_controllable: true,
            udc_controller_verified: true,
            service_supervisor_verified: false,
            recovery_verified: false,
        });
        ctrl.enable_handler(QuickActionId::ReconnectPhone, true);
        ctrl.enable_handler(QuickActionId::RescanUsb, true);
        ctrl.enable_handler(QuickActionId::RebootDongle, true); // still blocked by recovery_verified=false

        let mut ctx = base_ctx();
        ctx.actions = Some(&mut ctrl);

        let avail_raw = get_req("/api/v1/actions");
        let avail_req = parse_http_request(&avail_raw).unwrap();
        let avail_resp = route_request_with_tools(&avail_req, Some(&mut ctx));
        assert_eq!(avail_resp.code, "200 OK");
        assert_eq!(
            avail_resp.body.as_ref(),
            br#"{"schema_version":1,"available":["reconnect-phone","rescan-usb"]}"#
        );

        // Reject wrong methods, unknown actions, non-local/DNS hosts, CSRF, bad content-type/body.
        let wrong_get_raw = get_req("/api/v1/actions/reconnect-phone");
        let wrong_get_action = parse_http_request(&wrong_get_raw).unwrap();
        let wrong_get_resp = route_request_with_tools(&wrong_get_action, Some(&mut ctx));
        assert_eq!(wrong_get_resp.code, "405 Method Not Allowed");
        assert_eq!(wrong_get_resp.allowed_methods, "POST");

        let wrong_post_list = post_action_req("192.168.50.2:8080", "/api/v1/actions", Some("http://192.168.50.2:8080"), Some("1"), Some("application/json"), b"{}");
        let wrong_post_resp = route_request_with_tools(&parse_http_request(&wrong_post_list).unwrap(), Some(&mut ctx));
        assert_eq!(wrong_post_resp.code, "405 Method Not Allowed");
        assert_eq!(wrong_post_resp.allowed_methods, "GET");

        let unknown_act = post_action_req("192.168.50.2:8080", "/api/v1/actions/flash-image", Some("http://192.168.50.2:8080"), Some("1"), Some("application/json"), br#"{"confirm":true}"#);
        assert_eq!(route_request_with_tools(&parse_http_request(&unknown_act).unwrap(), Some(&mut ctx)).code, "404 Not Found");

        assert!(!is_local_management_host("0.0.0.0:8080"));
        assert!(!is_local_management_host("evil.example:8080"));
        assert!(!is_local_management_host("10.0.0.1:8080"));
        assert!(is_local_management_host("192.168.50.2:8080"));
        assert!(is_local_management_host("127.0.0.1:8080"));

        for (host, origin, hdr, ct, body, expected) in [
            ("evil.example:8080", Some("http://evil.example:8080"), Some("1"), Some("application/json"), br#"{"confirm":true}"#.as_slice(), "403 Forbidden"),
            ("192.168.50.2:8080", Some("http://192.168.50.9:8080"), Some("1"), Some("application/json"), br#"{"confirm":true}"#.as_slice(), "403 Forbidden"),
            ("192.168.50.2:8080", None, Some("1"), Some("application/json"), br#"{"confirm":true}"#.as_slice(), "403 Forbidden"),
            ("192.168.50.2:8080", Some("http://192.168.50.2:8080"), None, Some("application/json"), br#"{"confirm":true}"#.as_slice(), "403 Forbidden"),
            ("192.168.50.2:8080", Some("http://192.168.50.2:8080"), Some("0"), Some("application/json"), br#"{"confirm":true}"#.as_slice(), "403 Forbidden"),
            ("192.168.50.2:8080", Some("http://192.168.50.2:8080"), Some("1"), Some("text/plain"), br#"{"confirm":true}"#.as_slice(), "415 Unsupported Media Type"),
            ("192.168.50.2:8080", Some("http://192.168.50.2:8080"), Some("1"), Some("application/json"), br#"{"confirm":false}"#.as_slice(), "400 Bad Request"),
            ("192.168.50.2:8080", Some("http://192.168.50.2:8080"), Some("1"), Some("application/json"), br#"{"confirm":true,"extra":1}"#.as_slice(), "400 Bad Request"),
        ] {
            let raw = post_action_req(host, "/api/v1/actions/reconnect-phone", origin, hdr, ct, body);
            let parsed = parse_http_request(&raw).unwrap();
            assert_eq!(route_request_with_tools(&parsed, Some(&mut ctx)).code, expected);
        }

        // Duplicate X-CatPlay-Action header fails HTTP parser.
        let dup_hdr = b"POST /api/v1/actions/reconnect-phone HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nOrigin: http://192.168.50.2:8080\r\nX-CatPlay-Action: 1\r\nX-CatPlay-Action: 1\r\nContent-Type: application/json\r\nContent-Length: 16\r\n\r\n{\"confirm\":true}";
        assert!(parse_http_request(dup_hdr).is_none());

        // Disabled action stays 403 even with valid origin/headers/confirm body.
        let disabled_raw = post_action_req("192.168.50.2:8080", "/api/v1/actions/reboot-dongle", Some("http://192.168.50.2:8080"), Some("1"), Some("application/json"), br#"{"confirm":true}"#);
        assert_eq!(route_request_with_tools(&parse_http_request(&disabled_raw).unwrap(), Some(&mut ctx)).code, "403 Forbidden");

        // Valid POST accepts and queues action (202 Accepted) without executing live OS commands.
        let ok_raw = post_action_req("192.168.50.2:8080", "/api/v1/actions/reconnect-phone", Some("http://192.168.50.2:8080"), Some("1"), Some("application/json"), br#"{"confirm":true}"#);
        let ok_req = parse_http_request(&ok_raw).unwrap();
        let ok_resp = route_request_with_tools(&ok_req, Some(&mut ctx));
        assert_eq!(ok_resp.code, "202 Accepted");
        assert_eq!(ctx.actions.as_deref().unwrap().in_flight(), Some(QuickActionId::ReconnectPhone));
        assert_eq!(
            ctx.actions.as_deref().unwrap().sim.spawned,
            std::vec![(QuickActionId::ReconnectPhone, quick_action_command(QuickActionId::ReconnectPhone))]
        );
        assert_eq!(ctx.actions.as_deref().unwrap().queued_history(), &[(QuickActionId::ReconnectPhone, 50_000)]);
        assert_eq!(route_request_with_tools(&avail_req, Some(&mut ctx)).body.as_ref(), br#"{"schema_version":1,"available":[]}"#);

        // The running child holds the global guard: another action gets 409.
        let other_raw = post_action_req("192.168.50.2:8080", "/api/v1/actions/rescan-usb", Some("http://192.168.50.2:8080"), Some("1"), Some("application/json"), br#"{"confirm":true}"#);
        ctx.now_monotonic_ms = 51_000;
        assert_eq!(route_request_with_tools(&parse_http_request(&other_raw).unwrap(), Some(&mut ctx)).code, "409 Conflict");
        // Once the child is reaped, cooldowns apply.
        ctx.actions.as_deref_mut().unwrap().sim.running = false;
        ctx.now_monotonic_ms = 55_000;
        assert_eq!(route_request_with_tools(&ok_req, Some(&mut ctx)).code, "429 Too Many Requests");

        // Same action remains cooldown-limited after global window; another action becomes available.
        ctx.now_monotonic_ms = 59_000;
        assert_eq!(
            route_request_with_tools(&avail_req, Some(&mut ctx)).body.as_ref(),
            br#"{"schema_version":1,"available":["rescan-usb"]}"#
        );
        assert_eq!(route_request_with_tools(&ok_req, Some(&mut ctx)).code, "429 Too Many Requests");
        assert_eq!(route_request_with_tools(&parse_http_request(&other_raw).unwrap(), Some(&mut ctx)).code, "202 Accepted");
    }

    fn all_actions_ctrl() -> QuickActionsController {
        let mut ctrl = QuickActionsController::new(ActionPreconditions {
            phone_session_controllable: true,
            udc_controller_verified: true,
            service_supervisor_verified: true,
            recovery_verified: true,
        });
        for action in QuickActionId::ALL {
            ctrl.enable_handler(action, true);
        }
        ctrl
    }

    fn confirmed_post(action: &str) -> Vec<u8> {
        post_action_req(
            "192.168.50.2:8080",
            &format!("/api/v1/actions/{action}"),
            Some("http://192.168.50.2:8080"),
            Some("1"),
            Some("application/json"),
            br#"{"confirm":true}"#,
        )
    }

    fn post_code(raw: &[u8], ctx: &mut DeviceToolsContext<'_>) -> &'static str {
        route_request_with_tools(&parse_http_request(raw).unwrap(), Some(ctx)).code
    }

    #[test]
    fn quick_action_commands_have_no_digit_adjacent_redirects_and_fit_run_shell() {
        for action in QuickActionId::ALL {
            let command = quick_action_command(action);
            // run_shell copies into CString<256> (255 bytes + NUL).
            assert!(command.len() < 256, "{action:?} command is {} bytes", command.len());
            // The only intended fd redirect is ` 2>&1`. Any other digit
            // directly before `>`/`<` would be parsed as an fd number.
            let stripped = command.replace(" 2>&1", "");
            // Owned child: no backgrounding, so waitpid sees completion.
            assert!(!stripped.contains('&'), "{action:?} backgrounds work: {command:?}");
            let bytes = stripped.as_bytes();
            for (i, b) in bytes.iter().enumerate() {
                if (*b == b'>' || *b == b'<') && i > 0 {
                    assert!(
                        !bytes[i - 1].is_ascii_digit(),
                        "{action:?}: digit-adjacent redirect at byte {i} in {command:?}"
                    );
                }
            }
        }
    }

    /// Run the real rescan-usb command with `/bin/sh`, with the sysfs bind
    /// path, the init script and `sleep` swapped for harmless files in a
    /// private temp directory. Only text substitution of those three tokens
    /// is done, so the redirect syntax under test is unchanged.
    #[test]
    fn rescan_usb_command_writes_bind_values_under_real_sh() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!(
            "catplay-rescan-sh-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir(&dir).unwrap();
        let bind = dir.join("bind");
        let log = dir.join("log");
        let init = dir.join("catplay");
        let tick = dir.join("tick");
        let write_script = |path: &std::path::Path, body: String| {
            std::fs::write(path, body).unwrap();
            std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o700)).unwrap();
        };
        write_script(&init, format!("#!/bin/sh\necho \"init $1\" >> '{}'\n", log.display()));
        // Record the bind file content at each former `sleep 1` step.
        write_script(
            &tick,
            format!(
                "#!/bin/sh\nif [ -e '{b}' ]; then echo \"bind=$(cat '{b}')\" >> '{l}'; else echo bind=absent >> '{l}'; fi\n",
                b = bind.display(),
                l = log.display()
            ),
        );

        let original = quick_action_command(QuickActionId::RescanUsb);
        let command = original
            .replace("/sys/class/iphone/default/bind", &bind.display().to_string())
            .replace("/etc/init.d/catplay", &init.display().to_string())
            .replace("sleep 1", &tick.display().to_string());
        assert!(!command.contains("/sys/") && !command.contains("/etc/"));

        let status = std::process::Command::new("/bin/sh")
            .arg("-c")
            .arg(&command)
            .env_clear()
            .env("PATH", "/usr/bin:/bin")
            .status()
            .unwrap();
        let log_text = std::fs::read_to_string(&log).unwrap_or_default();
        let bind_text = std::fs::read_to_string(&bind).ok();
        let _ = std::fs::remove_dir_all(&dir);

        assert!(status.success(), "sh failed: {status:?}");
        assert_eq!(
            log_text,
            "bind=absent\ninit stop\nbind=absent\nbind=0\nbind=1\ninit start\n",
            "command: {command}"
        );
        assert_eq!(bind_text.as_deref(), Some("1\n"));
    }

    fn actions_body(ctx: &mut DeviceToolsContext<'_>) -> Vec<u8> {
        route_request_with_tools(&parse_http_request(&get_req("/api/v1/actions")).unwrap(), Some(ctx))
            .body
            .into_owned()
    }

    #[test]
    fn quick_action_guard_is_held_until_child_completes_not_a_timer() {
        let mut ctrl = all_actions_ctrl();
        let mut ctx = base_ctx();
        ctx.actions = Some(&mut ctrl);

        assert_eq!(post_code(&confirmed_post("rescan-usb"), &mut ctx), "202 Accepted");
        // Long-running work (slow sync/service): the guard stays held well
        // past any fixed sequence estimate, for every other action.
        for (t, other) in [
            (51_000, "reconnect-phone"),
            (57_000, "restart-service"),
            (80_000, "reboot-dongle"),
            (169_999, "rescan-usb"),
        ] {
            ctx.now_monotonic_ms = t;
            assert_eq!(post_code(&confirmed_post(other), &mut ctx), "409 Conflict", "{other} at {t}");
            assert_eq!(actions_body(&mut ctx), br#"{"schema_version":1,"available":[]}"#);
        }
        {
            let a = ctx.actions.as_deref().unwrap();
            assert_eq!(a.in_flight(), Some(QuickActionId::RescanUsb));
            assert_eq!(a.queued_history(), &[(QuickActionId::RescanUsb, 50_000)]);
            assert_eq!(a.sim.spawned.len(), 1, "rejected overlaps must not spawn");
            assert_eq!(a.sim.kills, 0);
            assert!(a.sim.polls >= 8, "each request polls the child");
        }

        // Completion releases the guard on the next request.
        ctx.actions.as_deref_mut().unwrap().sim.running = false;
        assert_eq!(
            actions_body(&mut ctx),
            br#"{"schema_version":1,"available":["reconnect-phone","rescan-usb","restart-service","reboot-dongle"]}"#
        );
        assert_eq!(ctx.actions.as_deref().unwrap().in_flight(), None);
        assert_eq!(post_code(&confirmed_post("restart-service"), &mut ctx), "202 Accepted");
        assert_eq!(ctx.actions.as_deref().unwrap().in_flight(), Some(QuickActionId::RestartService));

        // A completed child with no further time passing releases at once.
        ctx.actions.as_deref_mut().unwrap().sim.running = false;
        ctx.now_monotonic_ms = 172_000;
        assert_eq!(post_code(&confirmed_post("reconnect-phone"), &mut ctx), "202 Accepted");
        assert_eq!(ctx.actions.as_deref().unwrap().sim.spawned.len(), 3);
    }

    #[test]
    fn quick_action_watchdog_kills_hung_child_but_guard_waits_for_reap() {
        let mut ctrl = all_actions_ctrl();
        let mut ctx = base_ctx();
        ctx.actions = Some(&mut ctrl);

        assert_eq!(post_code(&confirmed_post("restart-service"), &mut ctx), "202 Accepted");
        ctx.now_monotonic_ms = 50_000 + QUICK_ACTION_WATCHDOG_MS - 1;
        assert_eq!(post_code(&confirmed_post("reconnect-phone"), &mut ctx), "409 Conflict");
        assert_eq!(ctx.actions.as_deref().unwrap().sim.kills, 0);

        ctx.now_monotonic_ms = 50_000 + QUICK_ACTION_WATCHDOG_MS;
        assert_eq!(post_code(&confirmed_post("reconnect-phone"), &mut ctx), "409 Conflict");
        assert_eq!(ctx.actions.as_deref().unwrap().sim.kills, 1);
        // Killed once only; still held while not yet reaped.
        ctx.now_monotonic_ms += 5_000;
        assert_eq!(post_code(&confirmed_post("reconnect-phone"), &mut ctx), "409 Conflict");
        assert_eq!(ctx.actions.as_deref().unwrap().sim.kills, 1);

        ctx.actions.as_deref_mut().unwrap().sim.running = false;
        assert_eq!(post_code(&confirmed_post("reconnect-phone"), &mut ctx), "202 Accepted");

        // A clock reading before the spawn time never triggers the watchdog.
        ctx.now_monotonic_ms = 1_000;
        assert_eq!(post_code(&confirmed_post("rescan-usb"), &mut ctx), "409 Conflict");
        assert_eq!(ctx.actions.as_deref().unwrap().sim.kills, 1);
    }

    #[test]
    fn quick_action_spawn_failure_releases_in_flight_guard_immediately() {
        let mut ctrl = all_actions_ctrl();
        ctrl.sim.spawn_fails = true;
        let mut ctx = base_ctx();
        ctx.actions = Some(&mut ctrl);

        let resp = route_request_with_tools(&parse_http_request(&confirmed_post("rescan-usb")).unwrap(), Some(&mut ctx));
        assert_eq!(resp.code, "503 Service Unavailable");
        assert_eq!(resp.body.as_ref(), br#"{"error":"action_failed"}"#);
        assert_eq!(ctx.actions.as_deref().unwrap().in_flight(), None);

        // Not blocked by the guard (409); only the existing global cooldown (429).
        ctx.now_monotonic_ms = 51_000;
        assert_eq!(post_code(&confirmed_post("reconnect-phone"), &mut ctx), "429 Too Many Requests");
        ctx.actions.as_deref_mut().unwrap().sim.spawn_fails = false;
        ctx.now_monotonic_ms = 52_000;
        assert_eq!(post_code(&confirmed_post("reconnect-phone"), &mut ctx), "202 Accepted");
        assert_eq!(ctx.actions.as_deref().unwrap().in_flight(), Some(QuickActionId::ReconnectPhone));
    }

    /// Real owned children through the production SystemUtil path, using
    /// only harmless shell builtins/`sleep`: running, completion, failure
    /// status and watchdog kill are all observed through non-blocking waitpid.
    #[test]
    fn system_util_owned_child_completion_is_observed_by_nonblocking_reap() {
        let wait_exit = |pid: i32| -> Option<bool> {
            for _ in 0..500 {
                if let Some(ok) = SystemUtil::try_reap_child(pid) {
                    return Some(ok);
                }
                std::thread::sleep(std::time::Duration::from_millis(10));
            }
            None
        };

        let pid = SystemUtil::spawn_shell("sleep 1").unwrap();
        assert_eq!(SystemUtil::try_reap_child(pid), None, "still running");
        assert_eq!(wait_exit(pid), Some(true), "completion observed");
        // Already reaped: ECHILD counts as exited, never as running.
        assert_eq!(SystemUtil::try_reap_child(pid), Some(false));

        let pid = SystemUtil::spawn_shell("exit 3").unwrap();
        assert_eq!(wait_exit(pid), Some(false));

        let pid = SystemUtil::spawn_shell("sleep 30").unwrap();
        assert_eq!(SystemUtil::try_reap_child(pid), None);
        SystemUtil::kill_child_group(pid);
        assert_eq!(wait_exit(pid), Some(false), "killed child is reaped");
    }

    #[test]
    fn unwired_production_route_request_fails_closed_on_all_new_routes() {
        for path in [
            "/api/v1/events",
            "/api/v1/diagnostics/headunit",
            "/api/v1/media/now-playing",
            "/api/v1/media/album-art",
            "/api/v1/diagnostics/wifi",
            "/api/v1/firmware",
            "/api/v1/actions",
        ] {
            let raw = get_req(path);
            let req = parse_http_request(&raw).unwrap();
            assert_eq!(route_request(&req).code, "503 Service Unavailable", "{path}");
        }
        let post = post_action_req("192.168.50.2:8080", "/api/v1/actions/reconnect-phone", Some("http://192.168.50.2:8080"), Some("1"), Some("application/json"), br#"{"confirm":true}"#);
        let resp = route_request(&parse_http_request(&post).unwrap());
        assert_eq!(resp.code, "403 Forbidden");
    }
}
