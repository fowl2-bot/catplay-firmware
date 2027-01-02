//! Optional read-only deep diagnostics; explicit local-only opt-in.
//! Strict DTOs admit only bounded categorical/numeric data from private producers.
//! Unavailable sources stay unavailable; no raw identifiers or command execution.
use super::*;
use serde::de::DeserializeOwned;

const LIMIT: usize = 4096;
/// Matches the producer's cap for `audio-negotiation-v1.json`.
const NEGOTIATION_LIMIT: usize = 8192;
const COUNTER: u64 = 1_000_000_000;
const MAX_LOGS_BYTES: usize = 256 * 1024;
const MAX_LOG_LINES: usize = 512;
const MAX_LOG_LINE_BYTES: usize = 4096;
const MAX_LOG_STREAM_BYTES: usize = 192 * 1024;
const CATPLAY_LOG_TAIL: u64 = 128 * 1024;
const DMESG_LOG_TAIL: u64 = 32 * 1024;
const MAX_KERNEL_LOG_BYTES: usize = 512 * 1024;
const SYSLOG_ACTION_READ_ALL: usize = 3;
const SYSLOG_ACTION_SIZE_BUFFER: usize = 10;

// Unlike ordinary Option deserialization, a missing key is an error.
fn nullable<'de, D: Deserializer<'de>, T: Deserialize<'de>>(d: D) -> Result<Option<T>, D::Error> {
    Option::<T>::deserialize(d)
}
macro_rules! dto {
    ($name:ident { $($field:ident : $ty:ty),* ; $($opt:ident : $ot:ty),* }) => {
        #[derive(Debug, Serialize, Deserialize)]
        #[serde(deny_unknown_fields)]
        struct $name {
            schema_version: u8,
            sampled_at: String,
            $($field: $ty,)*
            $(#[serde(deserialize_with = "nullable")] $opt: Option<$ot>,)*
        }
    }
}
dto!(Usb { role:String, enumeration:String, speed:String;
    vbus_present:bool, advertised_ma:u64, resets:u64, disconnects:u64,
    protocol_errors:u64, last_failure:String });
dto!(Audio { stream:String, output_route:String, input_route:String, ducking:String;
    sample_rate_hz:u64, channels:u64, buffer_ms:u64, underruns:u64, overruns:u64 });
// An optional key that, when present, must hold a value (not null).
fn present<'de, D: Deserializer<'de>, T: Deserialize<'de>>(d: D) -> Result<Option<T>, D::Error> {
    T::deserialize(d).map(Some)
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct AudioPipeline {
    schema_version: u8,
    sampled_at: String,
    sample_rate_hz: u64,
    channels: u64,
    source_queued_ms: u64,
    output_queued_ms: u64,
    source_capacity_ms: u64,
    output_capacity_ms: u64,
    source_overflow_samples: u64,
    output_overflow_samples: u64,
    transferred_timeline_samples: u64,
    transfer_ready: bool,
    /// #1142: cumulative interleaved samples dropped by the opt-in music
    /// backlog trim. Present only while the trim is enabled.
    #[serde(default, deserialize_with = "present", skip_serializing_if = "Option::is_none")]
    trimmed_samples: Option<u64>,
}
dto!(AudioNegotiation { realtime_codec:String, codec_profile:String,
    fallback_enabled:bool, fallback_applied:bool, buffer_ms_target:u64,
    car_raw_formats:Vec<FormatEntry>, filtered_formats:Vec<FormatEntry>,
    issues:Vec<NegotiationIssue>, recent_events:Vec<NegotiationEvent>;
    active_stream:ActiveStream });
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct ActiveStream {
    stream_type: String,
    audio_type: String,
    negotiated_format: String,
    duplex: bool,
    playing: bool,
    recorder_ready: bool,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct FormatEntry {
    stream_type: String,
    audio_type: String,
    #[serde(deserialize_with = "nullable")]
    input: Option<String>,
    #[serde(deserialize_with = "nullable")]
    output: Option<String>,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct NegotiationIssue {
    stream_type: String,
    audio_type: String,
    missing: String,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct NegotiationEvent {
    at: String,
    event: String,
}
dto!(Health { last_boot_reason:String, watchdog:String;
    uptime_seconds:u64, soc_temp_mc:i32, service_restarts:u64, brownouts:u64 });
dto!(System { ;
    mem_total_bytes:u64, mem_available_bytes:u64, swap_total_bytes:u64,
    swap_free_bytes:u64, process_rss_bytes:u64, process_rss_peak_bytes:u64,
    uptime_seconds:u64, load_1:f64, load_5:f64, load_15:f64 });
dto!(Recovery { boot_medium:String, active_slot:String, fallback_slot:String,
    image_integrity:String, recovery_tested:String, last_boot:String;
    fallback_available:bool });
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Slot {
    slot: u8,
    state: String,
    #[serde(deserialize_with = "nullable")]
    priority: Option<u8>,
    can_select: bool,
}
dto!(Phones { session:String, slots:Vec<Slot>; });

#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct LogStream {
    truncated: bool,
    lines: Vec<String>,
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct DiagnosticLogs {
    schema_version: u8,
    sampled_at: String,
    catplay: LogStream,
    dmesg: LogStream,
}

// Separate from anonymous slots: no default payload, no implicit join or
// action authority. This source must never include a pairing credential.
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct PhoneIdentity {
    slot: u8,
    #[serde(deserialize_with = "nullable")]
    name: Option<String>,
    #[serde(deserialize_with = "nullable")]
    model: Option<String>,
    #[serde(deserialize_with = "nullable")]
    bluetooth_mac: Option<String>,
    #[serde(deserialize_with = "nullable")]
    wifi_mac: Option<String>,
    #[serde(deserialize_with = "nullable")]
    device_id: Option<String>,
}
dto!(PhoneIdentities { phones:Vec<PhoneIdentity>; });

fn display_label(v: &str) -> bool {
    !v.trim().is_empty() && v.len() <= 128
        && !v.chars().any(|c| c.is_control() || matches!(c,
            '\u{061c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' |
            '\u{2066}'..='\u{2069}'))
}
fn mac_address(v: &str) -> bool {
    v.len() == 17 && v.bytes().enumerate().all(|(i,b)|
        if i % 3 == 2 { b == b':' } else { b.is_ascii_hexdigit() })
}
fn device_id(v: &str) -> bool {
    !v.is_empty() && v.len() <= 64 && v.bytes().all(|b|
        b.is_ascii_alphanumeric() || matches!(b,b'.'|b'_'|b':'|b'-'))
}
fn identities_valid(d: &PhoneIdentities) -> bool {
    if d.phones.len() > 4 {return false;}
    let mut slots = 0u8;
    for p in &d.phones {
        if !(1..=4).contains(&p.slot) || slots & (1u8 << p.slot) != 0
            || !p.name.as_deref().is_none_or(display_label)
            || !p.model.as_deref().is_none_or(display_label)
            || !p.bluetooth_mac.as_deref().is_none_or(mac_address)
            || !p.wifi_mac.as_deref().is_none_or(mac_address)
            || !p.device_id.as_deref().is_none_or(device_id) {return false;}
        slots |= 1u8 << p.slot;
    }
    true
}

fn choice(v: &str, options: &[&str]) -> bool { options.contains(&v) }
fn bounded(v: Option<u64>, min: u64, max: u64) -> bool {
    v.is_none_or(|n| (min..=max).contains(&n))
}
fn base(version: u8, stamp: &str, now: i64, boot_ms: u64) -> bool {
    // Same boot check on the actual sample, not just on file mtime.
    version == 1 && check_freshness(stamp, now).is_ok()
        && parse_rfc3339(stamp).is_ok_and(|ts|
            now.checked_sub(ts).is_some_and(|age|
                age <= i64::try_from(boot_ms / 1000).unwrap_or(i64::MAX)))
        // Devices without a trustworthy RTC start at the Unix epoch. Accept
        // 1970..2200 while still requiring relative freshness and same-boot
        // origin above; never invent or normalize a wall-clock timestamp.
        && stamp.get(..4).and_then(|y| y.parse::<u16>().ok()).is_some_and(|y| (1970..=2200).contains(&y))
}
fn decode<T: DeserializeOwned>(raw: &[u8]) -> Result<T, ()> {
    if raw.is_empty() || raw.len() > LIMIT { return Err(()); }
    serde_json::from_slice(raw).map_err(|_| ())
}
fn encode<T: Serialize>(d: &T) -> Result<Vec<u8>, ()> {
    let raw = serde_json::to_vec(d).map_err(|_| ())?;
    if raw.len() > LIMIT { return Err(()); }
    Ok(raw)
}

fn usb_valid(d: &Usb) -> bool {
    choice(&d.role, &["unknown","device","host","dual_role"])
        && choice(&d.enumeration, &["unknown","detached","enumerating","configured","failed"])
        && choice(&d.speed, &["unknown","low","full","high","super"])
        && bounded(d.advertised_ma,0,5000)
        && [d.resets,d.disconnects,d.protocol_errors].iter().all(|n| bounded(*n,0,COUNTER))
        && d.last_failure.as_deref().is_none_or(|v| choice(v,
            &["none","not_reported","timeout","enumeration","link_lost","usb_reset","protocol_error"]))
}
fn audio_valid(d: &Audio) -> bool {
    choice(&d.stream, &["unknown","stopped","starting","active","stalled"])
        && [&d.output_route,&d.input_route].iter().all(|v| choice(v,&["unknown","none","headunit","phone","usb"]))
        && choice(&d.ducking,&["unknown","inactive","active"])
        && bounded(d.sample_rate_hz,8000,192000) && bounded(d.channels,1,8)
        && bounded(d.buffer_ms,0,2000) && bounded(d.underruns,0,COUNTER) && bounded(d.overruns,0,COUNTER)
}
const PIPELINE_PATH: &str = "/api/v1/diagnostics/audio/pipeline";
fn pipeline_valid(d: &AudioPipeline, now: i64) -> bool {
    // The event timestamp must stay fresh even when file mtime is refreshed.
    // Existing wall clock context and parser use whole seconds.
    parse_rfc3339(&d.sampled_at).is_ok_and(|ts|
        now.checked_sub(ts).is_some_and(|age| (-5..=10).contains(&age)))
        && (8000..=192000).contains(&d.sample_rate_hz)
        && (1..=8).contains(&d.channels)
        && d.source_capacity_ms <= 20_000 && d.output_capacity_ms <= 20_000
        && d.source_queued_ms <= d.source_capacity_ms
        && d.output_queued_ms <= d.output_capacity_ms
        && d.source_overflow_samples <= COUNTER && d.output_overflow_samples <= COUNTER
        && d.transferred_timeline_samples <= 1_000_000_000_000
        && d.trimmed_samples.is_none_or(|v| v <= 1_000_000_000_000)
}
const NEGOTIATION_PATH: &str = "/api/v1/diagnostics/audio/negotiation";
fn stream_labels(stream_type: &str, audio_type: &str) -> bool {
    choice(stream_type, &["invalid","general_audio","main_audio","alt_audio",
        "main_high_audio","buffered_audio","screen","alt_screen"])
        && choice(audio_type, &["default","alert","media","telephony",
            "speech_recognition","compatibility","any"])
}
/// An audio format bit set: `0x` plus the hex digits of at most 128 bits.
fn format_mask(v: &str) -> bool {
    v.strip_prefix("0x").is_some_and(|h|
        (1..=32).contains(&h.len()) && h.bytes().all(|b| b.is_ascii_hexdigit()))
}
/// `<codec label>:<mask>`, e.g. `AAC-ELD/48000/2:0x2000000`.
fn format_label(v: &str) -> bool {
    v.split_once(':').is_some_and(|(label, mask)|
        (1..=32).contains(&label.len())
            && label.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'/' | b'_'))
            && format_mask(mask))
}
fn formats_valid(list: &[FormatEntry]) -> bool {
    list.len() <= 12 && list.iter().all(|e|
        stream_labels(&e.stream_type, &e.audio_type)
            && e.input.as_deref().is_none_or(format_mask)
            && e.output.as_deref().is_none_or(format_mask))
}
fn negotiation_valid(d: &AudioNegotiation) -> bool {
    choice(&d.realtime_codec, &["none","aac_eld","opus"])
        && choice(&d.codec_profile, &["auto","pcm_only","aac_eld"])
        && d.buffer_ms_target <= 2000
        && d.active_stream.as_ref().is_none_or(|s|
            stream_labels(&s.stream_type, &s.audio_type) && format_label(&s.negotiated_format))
        && formats_valid(&d.car_raw_formats)
        && formats_valid(&d.filtered_formats)
        && d.issues.len() <= 16
        && d.issues.iter().all(|i| stream_labels(&i.stream_type, &i.audio_type)
            && choice(&i.missing, &["pcm","realtime_compressed","media_aac_lc"]))
        && d.recent_events.len() <= 8
        && d.recent_events.iter().all(|e| parse_rfc3339(&e.at).is_ok()
            && choice(&e.event, &["negotiated","stream_setup","playing","paused","stream_stopped"]))
}
/// Same strict decode, freshness and same-boot rules as `validated`, with the
/// larger size cap this document needs.
fn validated_negotiation(raw: &[u8], ctx: &DeviceToolsContext<'_>) -> Result<Vec<u8>, ()> {
    if raw.is_empty() || raw.len() > NEGOTIATION_LIMIT { return Err(()); }
    let d: AudioNegotiation = serde_json::from_slice(raw).map_err(|_| ())?;
    if !base(d.schema_version, &d.sampled_at, ctx.now_unix, ctx.now_monotonic_ms)
        || !negotiation_valid(&d) { return Err(()); }
    let out = serde_json::to_vec(&d).map_err(|_| ())?;
    if out.len() > NEGOTIATION_LIMIT { return Err(()); }
    Ok(out)
}
fn health_valid(d: &Health, boot_ms: u64) -> bool {
    bounded(d.uptime_seconds,0,10_000_000_000)
        && d.uptime_seconds.is_none_or(|n| n <= boot_ms / 1000)
        && d.soc_temp_mc.is_none_or(|n| (-40_000..=150_000).contains(&n))
        && bounded(d.service_restarts,0,100_000_000) && bounded(d.brownouts,0,100_000_000)
        && choice(&d.last_boot_reason,&["unknown","power_on","software_restart","watchdog","brownout","crash"])
        && choice(&d.watchdog,&["unknown","armed","not_armed"])
}
fn system_valid(d: &System) -> bool {
    const MAX_SYSTEM_BYTES: u64 = 1_099_511_627_776;
    const MAX_SYSTEM_UPTIME: u64 = 100_000_000_000;
    const MAX_SYSTEM_LOAD: f64 = 100_000.0;
    [d.mem_total_bytes,d.mem_available_bytes,d.swap_total_bytes,d.swap_free_bytes,
        d.process_rss_bytes,d.process_rss_peak_bytes]
        .into_iter().all(|v| bounded(v,0,MAX_SYSTEM_BYTES))
        && bounded(d.uptime_seconds,0,MAX_SYSTEM_UPTIME)
        && [d.load_1,d.load_5,d.load_15].into_iter()
            .all(|v| v.is_none_or(|n| n.is_finite() && (0.0..=MAX_SYSTEM_LOAD).contains(&n)))
}
fn recovery_valid(d: &Recovery) -> bool {
    // Mirror the dashboard recovery-v1 validator exactly. Only direct
    // boot/partition evidence may be asserted; image integrity is never
    // inferred from a successful boot.
    choice(&d.boot_medium, &["unknown", "nand", "sd", "spi", "usb"])
        && choice(&d.active_slot, &["unknown", "a", "b", "single"])
        && choice(&d.fallback_slot, &["unknown", "a", "b", "none"])
        && choice(&d.image_integrity, &["unknown", "verified", "failed"])
        && choice(&d.recovery_tested, &["unknown", "observed", "not_tested"])
        && choice(&d.last_boot, &["unknown", "normal", "fallback", "failed"])
        && !((d.active_slot == "a" && d.fallback_slot == "a")
            || (d.active_slot == "b" && d.fallback_slot == "b")
            || (d.active_slot == "single" && matches!(d.fallback_slot.as_str(), "a" | "b")))
        && !(d.fallback_available == Some(true)
            && matches!(d.fallback_slot.as_str(), "none" | "unknown"))
        && !(d.recovery_tested == "observed" && d.image_integrity == "failed")
}
fn phones_valid(d: &Phones) -> bool {
    if !choice(&d.session,&["unknown","none","connecting","connected"]) || d.slots.len()>4 {return false;}
    let (mut ids,mut priorities,mut active)=(0u8,0u8,0);
    for p in &d.slots {
        if !(1..=4).contains(&p.slot) || !choice(&p.state,&["unknown","paired","connecting","connected","disconnected"])
            || p.can_select {return false;}
        let bit=1u8<<p.slot;
        if ids&bit!=0 {return false;} ids|=bit;
        if let Some(n)=p.priority {
            if !(1..=4).contains(&n) || priorities&(1u8<<n)!=0 {return false;}
            priorities|=1u8<<n;
        }
        if p.state=="connected" {active+=1;}
    }
    active<=1 && (d.session=="connected")== (active==1)
}

// UDC ABI (state/current_speed) only. The owner of the selected UDC may use
// this producer with an actual read. No role, VBUS or counters inferred from
// link status. No enumeration/reset or other writes. Unknown values stay unknown.
#[allow(dead_code)]
fn usb_role_from_sysfs(raw: Option<&[u8]>) -> &'static str {
    match raw.and_then(|b| core::str::from_utf8(b).ok()).map(str::trim) {
        Some("device") => "device",
        Some("host") => "host",
        _ => "unknown",
    }
}

pub(super) fn usb_from_udc_role(
    sampled_at: &str,
    state: &str,
    speed: &str,
    role_raw: Option<&[u8]>,
) -> Result<Vec<u8>, ()> {
    parse_rfc3339(sampled_at)?;
    let enumeration=match state.trim() {
        "not attached" => "detached",
        "attached"|"powered"|"default"|"addressed" => "enumerating",
        "configured" => "configured", _ => "unknown",
    };
    let speed=match speed.trim() {
        "low-speed"=>"low","full-speed"=>"full","high-speed"=>"high",
        "super-speed"|"super-speed-plus"=>"super",_=>"unknown",
    };
    encode(&Usb {schema_version:1,sampled_at:String::from(sampled_at),
        role:String::from(usb_role_from_sysfs(role_raw)),enumeration:String::from(enumeration),speed:String::from(if enumeration == "detached" || enumeration == "unknown" {"unknown"} else {speed}),
        vbus_present:None,advertised_ma:None,resets:None,disconnects:None,protocol_errors:None,last_failure:None})
}

pub(super) fn usb_from_udc(sampled_at:&str, state:&str, speed:&str)->Result<Vec<u8>,()> {
    usb_from_udc_role(sampled_at, state, speed, None)
}

// A source owner must explicitly identify the actual controller and pass its
// resolved sysfs directory. V851SE populates main_udc from Stage-N1 sysfs
// capture, but admission gates stay closed until g_iphone/RecoveryGadget are
// proven live.
// No scanning, gadget binding, role switching, or user-controlled paths.
fn read_udc_token(dir: libc::c_int, name: &CStr) -> Result<String, ()> {
    let fd = OwnedFd(unsafe { libc::openat(dir, name.as_ptr(),
        libc::O_RDONLY | libc::O_CLOEXEC | libc::O_NONBLOCK | libc::O_NOFOLLOW) });
    if fd.0 < 0 || fstat_fd(fd.0)?.st_mode & libc::S_IFMT != libc::S_IFREG { return Err(()); }
    // Sysfs st_size is not the actual attribute length. Limit reads directly.
    let mut buf = [0u8; 65];
    let mut used = 0;
    loop {
        let n = unsafe { libc::read(fd.0, buf[used..].as_mut_ptr().cast(), buf.len()-used) };
        if n < 0 { return Err(()); }
        if n == 0 { break; }
        used += n as usize;
        if used == buf.len() { return Err(()); }
    }
    if used == 0 || !buf[..used].is_ascii() || buf[..used].contains(&0) { return Err(()); }
    let text = core::str::from_utf8(&buf[..used]).map_err(|_| ())?.trim();
    if text.is_empty() { return Err(()); }
    Ok(String::from(text))
}
fn sample_udc(dir: &CStr, sampled_at: &str) -> Result<Vec<u8>, ()> {
    let dir = OwnedFd(unsafe { libc::open(dir.as_ptr(),
        libc::O_RDONLY | libc::O_DIRECTORY | libc::O_CLOEXEC | libc::O_NOFOLLOW) });
    if dir.0 < 0 { return Err(()); }
    let state = read_udc_token(dir.0, c"state")?;
    let speed = read_udc_token(dir.0, c"current_speed")?;
    // Best-effort transition detection, not an atomic hardware snapshot.
    if state != read_udc_token(dir.0, c"state")? || speed != read_udc_token(dir.0, c"current_speed")? {
        return Err(());
    }
    let role = read_bounded_regular(c"/sys/class/usb_role/4100000.usb-role-switch/role", 32).ok();
    usb_from_udc_role(sampled_at, &state, &speed, role.as_deref())
}
/// Resolve a fixed kernel `/sys/class/udc/<name>` class symlink to its real
/// sysfs device directory. The class root and name are compile-time constants
/// in production; only the kernel-created class symlink is followed, and the
/// resolved canonical path must remain under `/sys/devices/`.
fn resolve_udc_dir(
    class_dir: &CStr,
    name: &CStr,
    allowed_prefix: &[u8],
) -> Result<alloc::ffi::CString, ()> {
    let name_bytes = name.to_bytes();
    if name_bytes.is_empty()
        || name_bytes.len() > 64
        || name_bytes.iter().any(|&b| b == b'/' || b == 0)
    {
        return Err(());
    }
    let root = OwnedFd(unsafe {
        libc::open(
            class_dir.as_ptr(),
            libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC,
        )
    });
    if root.0 < 0 {
        return Err(());
    }
    let dir = OwnedFd(unsafe {
        libc::openat(
            root.0,
            name.as_ptr(),
            libc::O_RDONLY | libc::O_DIRECTORY | libc::O_CLOEXEC,
        )
    });
    if dir.0 < 0 {
        return Err(());
    }
    let link = format!("/proc/self/fd/{}", dir.0);
    let link_c = alloc::ffi::CString::new(link.as_bytes()).map_err(|_| ())?;
    let mut buf = [0u8; 256];
    let n = unsafe {
        libc::readlink(link_c.as_ptr(), buf.as_mut_ptr().cast(), buf.len())
    };
    if n <= 0 || n as usize >= buf.len() {
        return Err(());
    }
    let path = &buf[..n as usize];
    if !path.starts_with(allowed_prefix)
        || !path.iter().all(|&b| {
            b.is_ascii() && b != 0 && b != b'\n' && b != b'\\'
        })
    {
        return Err(());
    }
    let text = core::str::from_utf8(path).map_err(|_| ())?;
    if text.split('/').any(|part| part == "." || part == "..") {
        return Err(());
    }
    alloc::ffi::CString::new(text).map_err(|_| ())
}

/// Production V851SE Yunlian UDC is the fixed kernel class entry
/// `musb-hdrc.2.auto`. If it cannot be resolved to a real sysfs directory,
/// USB diagnostics remain unavailable (503) rather than using a guessed path.
pub(super) fn resolve_production_udc_dir() -> Option<&'static CStr> {
    let resolved = resolve_udc_dir(
        c"/sys/class/udc",
        c"musb-hdrc.2.auto",
        b"/sys/devices/",
    )
    .ok()?;
    Some(alloc::boxed::Box::leak(resolved.into_boxed_c_str()))
}

pub(super) fn read_bounded_regular(path: &CStr, max: usize) -> Result<Vec<u8>, ()> {
    let fd = OwnedFd(unsafe {
        libc::open(
            path.as_ptr(),
            libc::O_RDONLY | libc::O_CLOEXEC | libc::O_NOFOLLOW | libc::O_NONBLOCK,
        )
    });
    if fd.0 < 0 {
        return Err(());
    }
    let st = fstat_fd(fd.0)?;
    if (st.st_mode & libc::S_IFMT) != libc::S_IFREG {
        return Err(());
    }
    let mut buf = Vec::new();
    let mut chunk = [0u8; 256];
    loop {
        let n = unsafe { libc::read(fd.0, chunk.as_mut_ptr().cast(), chunk.len()) };
        if n < 0 {
            return Err(());
        }
        if n == 0 {
            break;
        }
        let n = n as usize;
        if buf.len() + n > max {
            return Err(());
        }
        buf.extend_from_slice(&chunk[..n]);
    }
    Ok(buf)
}

fn hostapd_channel_frequency(raw: &[u8]) -> (Option<u16>, Option<u16>) {
    let Ok(text) = core::str::from_utf8(raw) else {
        return (None, None);
    };
    let mut channel = None;
    let mut hw_mode = None;
    for line in text.lines() {
        let line = line.trim();
        if let Some(value) = line.strip_prefix("channel=") {
            if let Ok(ch) = value.trim().parse::<u16>() {
                if (1..=196).contains(&ch) {
                    channel = Some(ch);
                }
            }
        } else if let Some(value) = line.strip_prefix("hw_mode=") {
            hw_mode = value.trim().chars().next();
        }
    }
    let Some(ch) = channel else {
        return (None, None);
    };
    let frequency_mhz = match hw_mode {
        Some('a') | Some('A') => {
            if (32..=177).contains(&ch) {
                Some(5000 + ch * 5)
            } else {
                None
            }
        }
        Some('b') | Some('B') | Some('g') | Some('G') => match ch {
            1..=13 => Some(2407 + ch * 5),
            14 => Some(2484),
            _ => None,
        },
        None => {
            if (1..=13).contains(&ch) {
                Some(2407 + ch * 5)
            } else if (32..=177).contains(&ch) {
                Some(5000 + ch * 5)
            } else {
                None
            }
        }
        _ => None,
    };
    (Some(ch), frequency_mhz)
}

const HOSTAPD_CTRL_PATH: &str = "/var/run/hostapd/wlan0";
const MAX_HOSTAPD_REPLY: usize = 4096;

/// Parse only hostapd's bounded STATUS counters. Prefer the per-BSS counter
/// when present and reject values outside the dashboard schema so the caller
/// can keep client_count null rather than emit an invalid document.
fn hostapd_client_count(raw: &[u8]) -> Option<u16> {
    if raw.is_empty() || raw.len() > MAX_HOSTAPD_REPLY { return None; }
    let text = core::str::from_utf8(raw).ok()?;
    let mut per_bss = None;
    let mut total = None;
    for line in text.lines() {
        if let Some(value) = line.trim().strip_prefix("num_sta[0]=") {
            per_bss = value.trim().parse::<u16>().ok();
        } else if let Some(value) = line.trim().strip_prefix("num_sta=") {
            total = value.trim().parse::<u16>().ok();
        }
    }
    per_bss.or(total).filter(|count| *count <= 64)
}

/// Read-only, bounded hostapd control query. The client binds an abstract
/// local socket so no filesystem path is created; failures/timeouts are
/// treated as missing telemetry by the caller, never as route failures.
fn hostapd_status_query(ctrl_path: &str, timeout_ms: i32) -> Result<Vec<u8>, ()> {
    let socket = OwnedFd(unsafe {
        libc::socket(libc::AF_UNIX, libc::SOCK_DGRAM | libc::SOCK_CLOEXEC, 0)
    });
    if socket.0 < 0 { return Err(()); }

    let mut local: libc::sockaddr_un = unsafe { core::mem::zeroed() };
    local.sun_family = libc::AF_UNIX as libc::sa_family_t;
    let local_name = format!("\0catplay-hd-{}", unsafe { libc::getpid() });
    let local_bytes = local_name.as_bytes();
    if local_bytes.len() > local.sun_path.len() { return Err(()); }
    for (i, byte) in local_bytes.iter().enumerate() {
        local.sun_path[i] = *byte as libc::c_char;
    }
    let local_len = (core::mem::size_of::<libc::sa_family_t>() + local_bytes.len()) as libc::socklen_t;
    if unsafe { libc::bind(socket.0, &local as *const _ as *const libc::sockaddr, local_len) } != 0 {
        return Err(());
    }

    let path_bytes = ctrl_path.as_bytes();
    if path_bytes.is_empty() || path_bytes.len() + 1 > local.sun_path.len() { return Err(()); }
    let mut dest: libc::sockaddr_un = unsafe { core::mem::zeroed() };
    dest.sun_family = libc::AF_UNIX as libc::sa_family_t;
    for (i, byte) in path_bytes.iter().enumerate() {
        dest.sun_path[i] = *byte as libc::c_char;
    }
    let dest_len = (core::mem::size_of::<libc::sa_family_t>() + path_bytes.len() + 1) as libc::socklen_t;
    let sent = unsafe {
        libc::sendto(
            socket.0,
            b"STATUS\n".as_ptr().cast(),
            b"STATUS\n".len(),
            0,
            &dest as *const _ as *const libc::sockaddr,
            dest_len,
        )
    };
    if sent != b"STATUS\n".len() as libc::ssize_t { return Err(()); }

    let mut pollfd = libc::pollfd { fd: socket.0, events: libc::POLLIN, revents: 0 };
    let ready = unsafe { libc::poll(&mut pollfd, 1, timeout_ms) };
    if ready <= 0 || pollfd.revents & libc::POLLIN == 0 { return Err(()); }

    let mut buf = alloc::vec![0u8; MAX_HOSTAPD_REPLY + 1];
    let n = unsafe {
        libc::recv(socket.0, buf.as_mut_ptr().cast(), buf.len(), 0)
    };
    if n <= 0 || n as usize > MAX_HOSTAPD_REPLY { return Err(()); }
    buf.truncate(n as usize);
    Ok(buf)
}

/// Production-only live Wi-Fi sample from the actual interface state and the
/// runtime hostapd configuration. Unmeasured counters stay null.
pub(super) fn wifi_from_host(ctx: &DeviceToolsContext<'_>) -> Result<Vec<u8>, ()> {
    let radio = ctx.platform_radio.ok_or(())?;
    let stamp = utc_sample(ctx.now_unix)?;
    if matches!(radio, crate::Radio::Offline | crate::Radio::Unknown) {
        return WifiDiagnosticsV1::from_platform_radio(radio, &stamp, None)?.to_json_bytes();
    }
    let interface_up = read_bounded_regular(c"/sys/class/net/wlan0/operstate", 32)
        .ok()
        .and_then(|raw| core::str::from_utf8(&raw).ok().map(|s| s.trim() == "up"))
        .unwrap_or(false);
    let hostapd_alive = crate::SystemUtil::proc_count_comm("/proc", "hostapd")
        .is_ok_and(|count| count > 0);
    let sample = if interface_up && hostapd_alive {
        let (channel, frequency_mhz) = read_bounded_regular(c"/etc/hostapd.conf", 8192)
            .map(|raw| hostapd_channel_frequency(&raw))
            .unwrap_or((None, None));
        let client_count = hostapd_status_query(HOSTAPD_CTRL_PATH, 50)
            .ok()
            .and_then(|raw| hostapd_client_count(&raw));
        WifiPlatformSample {
            state: WifiState::Connected,
            mode: WifiMode::Ap,
            channel,
            frequency_mhz,
            signal_dbm: None,
            client_count,
            // Kernel NL80211_STA_INFO_TX_RETRIES for the single station, or
            // null if unsupported/ambiguous/stale; see wifi_monitor.rs.
            tx_retries: super::wifi_monitor::single_station_tx_retries(client_count, || {
                super::wifi_monitor::station_tx_retries(c"/sys/class/net/wlan0/ifindex")
            }),
            disconnects: ctx.wifi_disconnects,
        }
    } else {
        WifiPlatformSample {
            state: WifiState::Disconnected,
            mode: WifiMode::Unknown,
            channel: None,
            frequency_mhz: None,
            signal_dbm: None,
            client_count: None,
            tx_retries: None,
            // Observed AP station removals remain measured while the AP is down.
            disconnects: ctx.wifi_disconnects,
        }
    };
    WifiDiagnosticsV1::from_platform_radio(radio, &stamp, Some(sample))?.to_json_bytes()
}

fn parse_build_info(raw: Option<&[u8]>) -> (Option<String>, Option<String>) {
    let Some(text) = raw.and_then(|b| core::str::from_utf8(b).ok()) else {
        return (None, None);
    };
    let mut rootfs = None;
    let mut build = None;
    for line in text.lines() {
        if let Some(value) = line.strip_prefix("rootfs_version=") {
            if rootfs.is_some() || !valid_firmware_label(value) { return (None, None); }
            rootfs = Some(String::from(value));
        } else if let Some(value) = line.strip_prefix("build_id=") {
            if build.is_some() || !valid_firmware_label(value) { return (None, None); }
            build = Some(String::from(value));
        }
    }
    (rootfs, build)
}

/// Production-only firmware/storage metadata from the running rootfs and
/// actual persist mount accounting. Missing fields stay null.
pub(super) fn firmware_from_host(ctx: &DeviceToolsContext<'_>) -> Result<Vec<u8>, ()> {
    let stamp = utc_sample(ctx.now_unix)?;
    let version = read_bounded_regular(c"/etc/version", 64)
        .ok()
        .and_then(|raw| core::str::from_utf8(&raw).ok().map(|s| String::from(s.trim())))
        .filter(|s| valid_firmware_label(s));
    let kernel = read_bounded_regular(c"/proc/sys/kernel/osrelease", 128)
        .ok()
        .and_then(|raw| core::str::from_utf8(&raw).ok().map(|s| String::from(s.trim())))
        .filter(|s| valid_firmware_label(s));
    // /etc/version is the raw image build marker. Separate rootfs/build labels
    // come from the reviewed /etc/carlinkit/build-info artifact file installed
    // by the firmware recipe (not synthesized from the same timestamp).
    let firmware_version = version.clone();
    let build_info = read_bounded_regular(c"/etc/carlinkit/build-info", 256).ok();
    let (rootfs_version, build_id) = parse_build_info(build_info.as_deref());
    let mut st: libc::statvfs = unsafe { core::mem::zeroed() };
    let ok = unsafe { libc::statvfs(c"/persist".as_ptr(), &mut st) } == 0;
    let (storage_total_bytes, storage_free_bytes) = if ok && st.f_frsize > 0 {
        let total = (st.f_blocks as u64).checked_mul(st.f_frsize as u64);
        let free = (st.f_bavail as u64).checked_mul(st.f_frsize as u64);
        match (total, free) {
            (Some(t), Some(f)) if t > 0 && f <= t => (Some(t), Some(f)),
            _ => (None, None),
        }
    } else {
        (None, None)
    };
    FirmwareInfoV1::build(
        &stamp,
        firmware_version.as_deref(),
        kernel.as_deref(),
        rootfs_version.as_deref(),
        build_id.as_deref(),
        storage_total_bytes,
        storage_free_bytes,
        UpdateState::Unknown,
    )?
    .to_json_bytes()
}

/// Parse exact quoted fit_a/fit_b partition names from /proc/mtd. Substrings
/// in unrelated labels are ignored; each line must be a canonical mtd device
/// line with exactly four whitespace-separated fields.
fn parse_mtd_fit_slots(raw: &[u8]) -> (bool, bool) {
    let mut fit_a = false;
    let mut fit_b = false;
    for line in raw.split(|&b| b == b'\n') {
        let mut fields = line
            .split(|b| b.is_ascii_whitespace())
            .filter(|f| !f.is_empty());
        let (Some(dev), Some(_size), Some(_erase), Some(name), None) = (
            fields.next(),
            fields.next(),
            fields.next(),
            fields.next(),
            fields.next(),
        ) else {
            continue;
        };
        if !dev.starts_with(b"mtd")
            || !dev.ends_with(b":")
            || dev.len() <= 4
            || !dev[3..dev.len() - 1].iter().all(|b| b.is_ascii_digit())
        {
            continue;
        }
        if name == b"\"fit_a\"" {
            fit_a = true;
        } else if name == b"\"fit_b\"" {
            fit_b = true;
        }
    }
    (fit_a, fit_b)
}

/// Device number and size of the one canonical /proc/mtd line whose quoted
/// name is exactly `label`. Missing, duplicate or malformed entries are None.
fn parse_mtd_slot(raw: &[u8], label: &[u8]) -> Option<(u32, u32)> {
    let mut found = None;
    for line in raw.split(|&b| b == b'\n') {
        let mut fields = line
            .split(|b| b.is_ascii_whitespace())
            .filter(|f| !f.is_empty());
        let (Some(dev), Some(size), Some(_erase), Some(name), None) = (
            fields.next(),
            fields.next(),
            fields.next(),
            fields.next(),
            fields.next(),
        ) else {
            continue;
        };
        if name.len() != label.len() + 2 || name[0] != b'"' || name[name.len() - 1] != b'"'
            || &name[1..name.len() - 1] != label
        {
            continue;
        }
        let number = dev.strip_prefix(b"mtd").and_then(|d| d.strip_suffix(b":"))
            .filter(|d| !d.is_empty() && d.iter().all(|b| b.is_ascii_digit()))
            .and_then(|d| core::str::from_utf8(d).ok()?.parse::<u32>().ok());
        let size = (size.len() == 8 && size.iter().all(|b| b.is_ascii_hexdigit()))
            .then(|| core::str::from_utf8(size).ok().and_then(|t| u32::from_str_radix(t, 16).ok()))
            .flatten();
        let (Some(number), Some(size)) = (number, size) else { continue };
        if found.replace((number, size)).is_some() {
            return None;
        }
    }
    found
}

/// Parse only the two U-Boot evidence tokens from /proc/cmdline. Duplicate,
/// invalid or mutually inconsistent tokens fail closed to unknown.
fn parse_cmdline_boot_evidence(raw: &[u8]) -> (Option<&'static str>, Option<bool>) {
    let Ok(text) = core::str::from_utf8(raw) else {
        return (None, None);
    };
    let mut slot = None;
    let mut slot_seen = false;
    let mut slot_valid = true;
    let mut fallback = None;
    let mut fallback_seen = false;
    let mut fallback_valid = true;
    for token in text.split_ascii_whitespace() {
        if let Some(value) = token.strip_prefix("c2a.boot_slot=") {
            let parsed = match value {
                "fit_a" => Some("a"),
                "fit_b" => Some("b"),
                _ => None,
            };
            if slot_seen || parsed.is_none() {
                slot_valid = false;
            } else {
                slot = parsed;
            }
            slot_seen = true;
        } else if let Some(value) = token.strip_prefix("c2a.boot_fallback=") {
            let parsed = match value {
                "0" => Some(false),
                "1" => Some(true),
                _ => None,
            };
            if fallback_seen || parsed.is_none() {
                fallback_valid = false;
            } else {
                fallback = parsed;
            }
            fallback_seen = true;
        }
    }
    // Any malformed/duplicate evidence token makes the whole boot evidence
    // unknown rather than combining one bad token with the other field.
    if !slot_valid || !fallback_valid {
        return (None, None);
    }
    let slot = slot_seen.then_some(slot).flatten();
    let fallback = fallback_seen.then_some(fallback).flatten();
    if let (Some(slot), Some(fallback)) = (slot, fallback) {
        let coherent = (slot == "a" && !fallback) || (slot == "b" && fallback);
        if !coherent {
            return (None, None);
        }
    }
    (slot, fallback)
}

/// U-Boot appends this token only after selecting a FIT slot and before bootm;
/// bootm runs with verify=yes, so a running kernel with the token came from a
/// FIT whose hash/CRC verification passed. Missing/duplicate/other values are
/// unknown (a failed slot never reaches userspace).
fn parse_cmdline_image_integrity(raw: &[u8]) -> Option<&'static str> {
    let text = core::str::from_utf8(raw).ok()?;
    let mut seen = false;
    for token in text.split_ascii_whitespace() {
        if let Some(value) = token.strip_prefix("c2a.image_integrity=") {
            if seen || value != "verified" { return None; }
            seen = true;
        }
    }
    seen.then_some("verified")
}

#[cfg(test)]
fn recovery_from_evidence(
    stamp: String,
    is_board: bool,
    mtd_raw: Option<&[u8]>,
    cmdline_raw: Option<&[u8]>,
) -> Result<Vec<u8>, ()> {
    recovery_with_fallback_check(stamp, is_board, mtd_raw, cmdline_raw, |_, _| None)
}

/// Production-only recovery evidence: exact /proc/mtd partition labels and
/// the boot slot tokens appended by U-Boot. Image integrity is never guessed.
/// `check_fallback(mtd_number, size)` is the validated availability of the
/// non-running FIT slot (see fit_check); None stays null.
fn recovery_with_fallback_check(
    stamp: String,
    is_board: bool,
    mtd_raw: Option<&[u8]>,
    cmdline_raw: Option<&[u8]>,
    check_fallback: impl FnOnce(u32, u32) -> Option<bool>,
) -> Result<Vec<u8>, ()> {
    if !is_board {
        return Err(());
    }
    let mtd_raw = mtd_raw.ok_or(())?;
    let (has_fit_a, has_fit_b) = parse_mtd_fit_slots(mtd_raw);
    if !(has_fit_a || has_fit_b) {
        return Err(());
    }
    let (slot, fallback) = cmdline_raw
        .map(parse_cmdline_boot_evidence)
        .unwrap_or((None, None));
    let image_integrity = cmdline_raw
        .and_then(parse_cmdline_image_integrity)
        .unwrap_or("unknown");
    let active_slot = slot.unwrap_or("unknown");
    let fallback_slot = match active_slot {
        "a" if has_fit_b => "b",
        "b" if has_fit_a => "a",
        "a" | "b" => "none",
        _ => "unknown",
    };
    // A partition label in /proc/mtd proves only that the node exists, not
    // that the other slot holds a bootable, valid image. Availability comes
    // only from validating that slot's FIT the way U-Boot bootm verifies it;
    // an unknown active slot, missing slot or unverifiable FIT stays null.
    let fallback_label: Option<&[u8]> = match fallback_slot {
        "a" => Some(b"fit_a"),
        "b" => Some(b"fit_b"),
        _ => None,
    };
    let fallback_available = fallback_label
        .and_then(|label| parse_mtd_slot(mtd_raw, label))
        .and_then(|(number, size)| check_fallback(number, size));
    let last_boot = match fallback {
        Some(true) => "fallback",
        Some(false) => "normal",
        None => "unknown",
    };
    // A normal boot does not prove fallback recovery was ever tested.
    let recovery_tested = if fallback == Some(true) { "observed" } else { "unknown" };
    let doc = Recovery {
        schema_version: 1,
        sampled_at: stamp,
        boot_medium: String::from("nand"),
        active_slot: String::from(active_slot),
        fallback_slot: String::from(fallback_slot),
        image_integrity: String::from(image_integrity),
        recovery_tested: String::from(recovery_tested),
        fallback_available,
        last_boot: String::from(last_boot),
    };
    if !recovery_valid(&doc) {
        return Err(());
    }
    encode(&doc)
}

/// Production-only boot evidence. Must not assert an active slot, verified
/// image or tested recovery without a source that proves them.
pub(super) fn recovery_from_host(ctx: &mut DeviceToolsContext<'_>) -> Result<Vec<u8>, ()> {
    let stamp = utc_sample(ctx.now_unix)?;
    let is_board = crate::boot::boot_platform::BootPlatform::detect()
        == crate::boot::boot_platform::BootPlatform::V851SeYunlian;
    let mtd = read_bounded_regular(c"/proc/mtd", 4096).ok();
    let cmdline = read_bounded_regular(c"/proc/cmdline", 4096).ok();
    let now_ms = ctx.now_monotonic_ms;
    let scanner = ctx.fallback_scanner.as_deref_mut();
    recovery_with_fallback_check(stamp, is_board, mtd.as_deref(), cmdline.as_deref(),
        |number, size| scanner.and_then(|s| s.lookup(now_ms, number, size)))
}

/// Read at most `window` bytes from the current offset. The file may grow
/// while it is being read (catplay.log is live); stop at the window instead
/// of rejecting a tail whose size moved past the initial stat.
fn read_tail_window(
    fd: libc::c_int,
    window: u64,
    mut after_chunk: impl FnMut(),
) -> Result<Vec<u8>, ()> {
    let window = usize::try_from(window).map_err(|_| ())?;
    let mut buf = Vec::new();
    let mut chunk = [0u8; 512];
    let mut remaining = window;
    while remaining > 0 {
        let want = chunk.len().min(remaining);
        let n = unsafe { libc::read(fd, chunk.as_mut_ptr().cast(), want) };
        if n < 0 {
            return Err(());
        }
        if n == 0 {
            break;
        }
        buf.extend_from_slice(&chunk[..n as usize]);
        remaining -= n as usize;
        after_chunk();
    }
    Ok(buf)
}

/// Keep at most the newest `window` bytes, dropping a leading partial line
/// when the raw buffer was clipped. The returned flag reports that older
/// bytes were discarded.
fn tail_bytes_window(raw: &[u8], window: u64) -> (Vec<u8>, bool) {
    let window = usize::try_from(window).unwrap_or(usize::MAX);
    if raw.len() <= window {
        return (raw.to_vec(), false);
    }
    let start = raw.len() - window;
    let tail = match raw[start..].iter().position(|b| *b == b'\n') {
        Some(pos) => &raw[start + pos + 1..],
        None => &[][..],
    };
    (tail.to_vec(), true)
}

/// Current kernel ring buffer tail, used instead of the stale early-boot
/// /var/log/dmesg snapshot so post-boot USB events are exported.
fn read_live_kernel_log() -> Result<Vec<u8>, ()> {
    let size = unsafe {
        libc::syscall(libc::SYS_syslog, SYSLOG_ACTION_SIZE_BUFFER, 0usize, 0usize)
    };
    if size <= 0 {
        return Err(());
    }
    let size = usize::try_from(size).map_err(|_| ())?;
    if size > MAX_KERNEL_LOG_BYTES {
        return Err(());
    }
    let mut buf = alloc::vec![0u8; size];
    let n = unsafe {
        libc::syscall(
            libc::SYS_syslog,
            SYSLOG_ACTION_READ_ALL,
            buf.as_mut_ptr(),
            buf.len(),
        )
    };
    if n <= 0 {
        return Err(());
    }
    let n = usize::try_from(n).map_err(|_| ())?;
    if n > buf.len() {
        return Err(());
    }
    buf.truncate(n);
    Ok(buf)
}

fn read_log_tail(path: &CStr, window: u64) -> Result<(Vec<u8>, bool), ()> {
    // /var/log/catplay.log may be a root-owned symlink to /persist/catplay.log
    // when log_persist is enabled; the fixed parent directories are trusted.
    let fd = OwnedFd(unsafe {
        libc::open(path.as_ptr(), libc::O_RDONLY | libc::O_CLOEXEC | libc::O_NONBLOCK)
    });
    if fd.0 < 0 {
        return Err(());
    }
    let st = fstat_fd(fd.0)?;
    if (st.st_mode & libc::S_IFMT) != libc::S_IFREG || st.st_size <= 0 {
        return Err(());
    }
    let size = u64::try_from(st.st_size).map_err(|_| ())?;
    let start = size.saturating_sub(window);
    if unsafe { libc::lseek(fd.0, start as libc::off_t, libc::SEEK_SET) } < 0 {
        return Err(());
    }
    let mut buf = read_tail_window(fd.0, window, || {})?;
    let mut truncated = start > 0;
    if start > 0 {
        if let Some(nl) = buf.iter().position(|b| *b == b'\n') {
            buf.drain(..=nl);
        } else {
            buf.clear();
        }
    }
    if buf.len() as u64 >= window {
        truncated = true;
    }
    Ok((buf, truncated))
}

fn ansi_clean_line(raw: &[u8]) -> String {
    let mut out = String::new();
    let mut i = 0usize;
    while i < raw.len() {
        let b = raw[i];
        if b == 0x1b {
            // Skip CSI/ANSI escapes (ESC [ ... final byte, or ESC + one byte).
            i += 1;
            if i < raw.len() && raw[i] == b'[' {
                i += 1;
                while i < raw.len() && !(0x40..=0x7e).contains(&raw[i]) {
                    i += 1;
                }
                if i < raw.len() {
                    i += 1;
                }
            } else if i < raw.len() {
                i += 1;
            }
            continue;
        }
        if b == b'\r' {
            i += 1;
            continue;
        }
        let ch = if (0x20..=0x7e).contains(&b) || b == b'\t' {
            b as char
        } else {
            '?'
        };
        if out.len() + ch.len_utf8() > MAX_LOG_LINE_BYTES {
            break;
        }
        out.push(ch);
        i += 1;
    }
    String::from(out.trim())
}

/// Redact common device/network identifiers from a cleaned log line before
/// exposing log tails on the local AP. Diagnostic wording is preserved.
fn redact_log_line(line: &str) -> String {
    let assigned = redact_sensitive_assignments(line);
    let macs = redact_macs(&assigned);
    redact_ipv4s(&macs)
}

fn redact_sensitive_assignments(line: &str) -> String {
    // Longest first so "ssid" does not shadow "bssid" and "name" does not
    // shadow "device_name". Names/SSIDs and USB serial numbers are redacted
    // to end of line because free-form values may contain spaces or punctuation.
    const KEYS: &[&str] = &[
        "bluetooth_name", "serial_number", "serialnumber", "device_name", "phone_name",
        "wifi_name",
        "mac_address", "ip_address", "device_id", "local_name", "hostname", "bssid",
        "serial", "address", "alias", "ssid", "name", "udid", "imei", "mac", "ip",
    ];
    const TO_EOL_KEYS: &[&str] = &[
        "bluetooth_name", "device_name", "phone_name", "wifi_name", "local_name",
        "hostname", "address", "alias", "ssid", "name", "serial_number",
        "serialnumber", "serial",
    ];
    let bytes = line.as_bytes();
    let mut out = String::with_capacity(line.len());
    let mut i = 0usize;
    while i < bytes.len() {
        let boundary = i == 0 || !(bytes[i - 1].is_ascii_alphanumeric() || bytes[i - 1] == b'_');
        let mut consumed = None;
        if boundary {
            for key in KEYS {
                let k = key.as_bytes();
                if i + k.len() > bytes.len()
                    || !bytes[i..i + k.len()].eq_ignore_ascii_case(k)
                {
                    continue;
                }
                let mut j = i + k.len();
                // JSON-style `"ssid":"..."` closes the key quote before ':'.
                if j < bytes.len() && (bytes[j] == b'"' || bytes[j] == b'\'') {
                    j += 1;
                }
                while j < bytes.len() && bytes[j] == b' ' {
                    j += 1;
                }
                if j >= bytes.len() || !(bytes[j] == b'=' || bytes[j] == b':') {
                    continue;
                }
                let mut value = j + 1;
                while value < bytes.len() && bytes[value] == b' ' {
                    value += 1;
                }
                if value >= bytes.len() {
                    continue;
                }
                let mut some_open = false;
                if bytes[value..].starts_with(b"Some(") {
                    some_open = true;
                    value += 5;
                    while value < bytes.len() && bytes[value] == b' ' {
                        value += 1;
                    }
                    if value >= bytes.len() {
                        continue;
                    }
                }
                let to_eol = TO_EOL_KEYS.iter().any(|k| k.eq_ignore_ascii_case(key));
                if bytes[value] == b'"' || bytes[value] == b'\'' {
                    let quote = bytes[value];
                    let mut x = value + 1;
                    while x < bytes.len() && bytes[x] != quote {
                        x += 1;
                    }
                    let closed = x < bytes.len();
                    let mut end = if closed { x + 1 } else { x };
                    if some_open {
                        while end < bytes.len() && bytes[end] == b' ' {
                            end += 1;
                        }
                        if end < bytes.len() && bytes[end] == b')' {
                            end += 1;
                        }
                    }
                    out.push_str(&line[i..value + 1]);
                    out.push_str("<redacted>");
                    if closed {
                        out.push_str(&line[x..end]);
                    }
                    consumed = Some(end);
                } else {
                    let mut end = value;
                    if some_open && !to_eol {
                        while end < bytes.len() && bytes[end] != b')' {
                            end += 1;
                        }
                        if end < bytes.len() {
                            end += 1;
                        }
                    } else if to_eol {
                        end = bytes.len();
                    } else {
                        while end < bytes.len()
                            && !bytes[end].is_ascii_whitespace()
                            && !matches!(bytes[end], b',' | b';' | b'}' | b']' | b')')
                        {
                            end += 1;
                        }
                        if some_open && end < bytes.len() && bytes[end] == b')' {
                            end += 1;
                        }
                    }
                    out.push_str(&line[i..value]);
                    out.push_str("<redacted>");
                    consumed = Some(end);
                }
                break;
            }
        }
        if let Some(end) = consumed {
            i = end;
        } else {
            let ch = line[i..].chars().next().map_or('?', |c| c);
            out.push(ch);
            i += ch.len_utf8();
        }
    }
    out
}

fn redact_macs(line: &str) -> String {
    let bytes = line.as_bytes();
    let is_hex = |b: u8| b.is_ascii_hexdigit();
    let mut out = String::with_capacity(line.len());
    let mut i = 0usize;
    let mut last = 0usize;
    while i + 17 <= bytes.len() {
        let sep = bytes[i + 2];
        let ok = matches!(sep, b':' | b'-' | b'_')
            && (0..17).all(|k| {
                if k % 3 == 2 {
                    bytes[i + k] == sep
                } else {
                    is_hex(bytes[i + k])
                }
            });
        // Only reject adjacency to additional hex digits; colons, hyphens,
        // underscores, quotes and punctuation can surround a MAC (BlueZ
        // dev_AA_BB_... paths, "addr:AA:..." or "AA:...: connected").
        let boundary = (i == 0 || !is_hex(bytes[i - 1]))
            && (i + 17 == bytes.len() || !is_hex(bytes[i + 17]));
        if ok && boundary {
            out.push_str(&line[last..i]);
            out.push_str("<mac>");
            i += 17;
            last = i;
        } else {
            i += 1;
        }
    }
    out.push_str(&line[last..]);
    out
}

fn redact_ipv4s(line: &str) -> String {
    let bytes = line.as_bytes();
    let mut out = String::with_capacity(line.len());
    let mut i = 0usize;
    let mut last = 0usize;
    while i < bytes.len() {
        let mut pos = i;
        let mut groups = 0usize;
        let mut ok = true;
        while groups < 4 {
            let start = pos;
            let mut value = 0u32;
            while pos < bytes.len()
                && bytes[pos].is_ascii_digit()
                && pos - start < 3
            {
                value = value * 10 + u32::from(bytes[pos] - b'0');
                pos += 1;
            }
            if pos == start || value > 255 {
                ok = false;
                break;
            }
            groups += 1;
            if groups < 4 {
                if pos >= bytes.len() || bytes[pos] != b'.' {
                    ok = false;
                    break;
                }
                pos += 1;
            }
        }
        let dot_part_of_number = |at: usize| {
            at < bytes.len()
                && bytes[at] == b'.'
                && at + 1 < bytes.len()
                && bytes[at + 1].is_ascii_digit()
        };
        let before_ok = i == 0
            || !(bytes[i - 1].is_ascii_digit()
                || (bytes[i - 1] == b'.' && i >= 2 && bytes[i - 2].is_ascii_digit()));
        let after_ok = pos == bytes.len()
            || !(bytes[pos].is_ascii_digit() || dot_part_of_number(pos));
        if ok && groups == 4 && before_ok && after_ok {
            out.push_str(&line[last..i]);
            out.push_str("<ip>");
            i = pos;
            last = i;
        } else {
            i += 1;
        }
    }
    out.push_str(&line[last..]);
    out
}

fn clean_log_stream(raw: &[u8], initial_truncated: bool) -> LogStream {
    let mut truncated = initial_truncated;
    let mut lines: alloc::collections::VecDeque<String> = alloc::collections::VecDeque::new();
    let mut total_bytes = 0usize;
    for raw_line in raw.split(|b| *b == b'\n') {
        let line = ansi_clean_line(raw_line);
        if line.is_empty() {
            continue;
        }
        if raw_line.len() > MAX_LOG_LINE_BYTES {
            truncated = true;
        }
        while lines.len() >= MAX_LOG_LINES {
            if let Some(removed) = lines.pop_front() {
                total_bytes -= removed.len();
            }
            truncated = true;
        }
        let mut line = redact_log_line(&line);
        if line.len() > MAX_LOG_LINE_BYTES {
            line.truncate(MAX_LOG_LINE_BYTES);
            truncated = true;
        }
        while total_bytes + line.len() > MAX_LOG_STREAM_BYTES {
            let Some(removed) = lines.pop_front() else { break; };
            total_bytes -= removed.len();
            truncated = true;
        }
        if line.len() > MAX_LOG_STREAM_BYTES {
            line.truncate(MAX_LOG_STREAM_BYTES);
            truncated = true;
        }
        total_bytes += line.len();
        lines.push_back(line);
    }
    LogStream { truncated, lines: lines.into_iter().collect() }
}

fn dmesg_stream_from_raw(raw: &[u8], window: u64) -> LogStream {
    let (tail, truncated) = tail_bytes_window(raw, window);
    clean_log_stream(&tail, truncated)
}

/// Serialize while preserving the newest lines; drop oldest lines from the
/// larger stream until the whole document fits the strict export budget.
fn serialize_logs_bounded(
    stamp: &str,
    catplay: LogStream,
    dmesg: LogStream,
) -> Result<Vec<u8>, ()> {
    let mut doc = DiagnosticLogs {
        schema_version: 1,
        sampled_at: String::from(stamp),
        catplay,
        dmesg,
    };
    loop {
        let bytes = serde_json::to_vec(&doc).map_err(|_| ())?;
        if bytes.len() <= MAX_LOGS_BYTES {
            return Ok(bytes);
        }
        let cat_bytes: usize = doc.catplay.lines.iter().map(String::len).sum();
        let dmesg_bytes: usize = doc.dmesg.lines.iter().map(String::len).sum();
        let drop_catplay = if doc.catplay.lines.is_empty() {
            false
        } else if doc.dmesg.lines.is_empty() {
            true
        } else {
            cat_bytes >= dmesg_bytes
        };
        if drop_catplay {
            doc.catplay.lines.remove(0);
            doc.catplay.truncated = true;
        } else {
            if doc.dmesg.lines.is_empty() {
                return Err(());
            }
            doc.dmesg.lines.remove(0);
            doc.dmesg.truncated = true;
        }
    }
}

/// Production-only export of the RAM-backed CatPlay log and live kernel log
/// tails. Bounded in size; lines are ANSI-cleaned with best-effort identifier
/// redaction for field diagnosis of failures such as audio negotiation.
pub(super) fn logs_from_host(ctx: &DeviceToolsContext<'_>) -> Result<Vec<u8>, ()> {
    let stamp = utc_sample(ctx.now_unix)?;
    let (catplay_raw, catplay_truncated) =
        read_log_tail(c"/var/log/catplay.log", CATPLAY_LOG_TAIL).or_else(|_| {
            read_log_tail(c"/persist/catplay.log", CATPLAY_LOG_TAIL)
        })?;
    let catplay = clean_log_stream(&catplay_raw, catplay_truncated);
    let dmesg = read_live_kernel_log()
        .map(|raw| dmesg_stream_from_raw(&raw, DMESG_LOG_TAIL))
        .ok()
        .filter(|stream| !stream.lines.is_empty())
        .or_else(|| {
            read_log_tail(c"/persist/dmesg.log", DMESG_LOG_TAIL)
                .or_else(|_| read_log_tail(c"/var/log/dmesg", DMESG_LOG_TAIL))
                .ok()
                .map(|(raw, truncated)| clean_log_stream(&raw, truncated))
        })
        .unwrap_or(LogStream { truncated: false, lines: Vec::new() });
    serialize_logs_bounded(&stamp, catplay, dmesg)
}

fn utc_sample(now: i64) -> Result<String, ()> {
    let dt=OffsetDateTime::from_unix_timestamp(now).map_err(|_| ())?;
    // An unsynced V851SE boots at 1970 + uptime; represent it honestly and
    // let consumers use device-relative freshness rather than a fake date.
    if !(1970..=2200).contains(&dt.year()) {return Err(());}
    Ok(format!("{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z",dt.year(),dt.month() as u8,
        dt.day(),dt.hour(),dt.minute(),dt.second()))
}

// Existing context contract: now_monotonic_ms is CLOCK_BOOTTIME, not
// CLOCK_MONOTONIC or a service timer. No thermal/cause/watchdog assumptions.
fn health_from_boot_clock(now: i64, boot_ms: u64) -> Result<Vec<u8>, ()> {
    let sampled_at=utc_sample(now)?;
    let d=Health {schema_version:1,sampled_at,last_boot_reason:String::from("unknown"),
        watchdog:String::from("unknown"),uptime_seconds:Some(boot_ms/1000),
        soc_temp_mc:None,service_restarts:None,brownouts:None};
    if !health_valid(&d,boot_ms) {return Err(());}
    encode(&d)
}

fn thermal_mc_from_sysfs(raw: &[u8]) -> Option<i32> {
    let text = core::str::from_utf8(raw).ok()?.trim();
    if text.is_empty() || text.len() > 12 { return None; }
    let value = text.parse::<i32>().ok()?;
    ((-40_000..=150_000).contains(&value)).then_some(value)
}

fn watchdog_state_from_sysfs(raw: Option<&[u8]>) -> &'static str {
    match raw.and_then(|bytes| core::str::from_utf8(bytes).ok()).map(str::trim) {
        Some("active") => "armed",
        Some("inactive") => "not_armed",
        _ => "unknown",
    }
}

fn watchdog_boot_reason_from_sysfs(raw: Option<&[u8]>) -> &'static str {
    const WDIOF_CARDRESET: u32 = 0x0020;
    let Some(text) = raw.and_then(|bytes| core::str::from_utf8(bytes).ok()).map(str::trim) else {
        return "unknown";
    };
    if text.is_empty() || text.len() > 16 { return "unknown"; }
    let bits = if let Some(hex) = text.strip_prefix("0x").or_else(|| text.strip_prefix("0X")) {
        u32::from_str_radix(hex, 16).ok()
    } else {
        text.parse::<u32>().ok()
    };
    if bits.is_some_and(|value| value & WDIOF_CARDRESET != 0) { "watchdog" } else { "unknown" }
}

fn service_restarts_from_raw(raw: Option<&[u8]>) -> Option<u64> {
    let text = core::str::from_utf8(raw?).ok()?.trim();
    if text.is_empty() || text.len() > 12 || !text.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    text.parse::<u64>().ok().filter(|n| *n <= 100_000_000)
}

fn health_from_host_parts(
    now: i64,
    boot_ms: u64,
    soc_temp_mc: Option<i32>,
    watchdog_state: Option<&[u8]>,
    watchdog_bootstatus: Option<&[u8]>,
    service_restarts: Option<u64>,
) -> Result<Vec<u8>, ()> {
    let sampled_at = utc_sample(now)?;
    let d = Health {
        schema_version: 1,
        sampled_at,
        last_boot_reason: String::from(watchdog_boot_reason_from_sysfs(watchdog_bootstatus)),
        watchdog: String::from(watchdog_state_from_sysfs(watchdog_state)),
        uptime_seconds: Some(boot_ms / 1000),
        soc_temp_mc,
        service_restarts,
        brownouts: None,
    };
    if !health_valid(&d, boot_ms) { return Err(()); }
    encode(&d)
}

/// Production-only live health sample from bounded kernel sysfs attributes.
/// Missing or unrecognised attributes remain null/unknown; restart and
/// brownout counters have no source and stay null.
pub(super) fn health_from_host(ctx: &DeviceToolsContext<'_>) -> Result<Vec<u8>, ()> {
    let soc_temp_mc = read_bounded_regular(c"/sys/class/thermal/thermal_zone0/temp", 64)
        .ok()
        .and_then(|raw| thermal_mc_from_sysfs(&raw));
    let watchdog_state = read_bounded_regular(c"/sys/class/watchdog/watchdog0/state", 64).ok();
    let watchdog_bootstatus =
        read_bounded_regular(c"/sys/class/watchdog/watchdog0/bootstatus", 64).ok();
    let restart_raw = read_bounded_regular(c"/run/c2a_service_restarts", 32).ok();
    health_from_host_parts(
        ctx.now_unix,
        ctx.now_monotonic_ms,
        soc_temp_mc,
        watchdog_state.as_deref(),
        watchdog_bootstatus.as_deref(),
        service_restarts_from_raw(restart_raw.as_deref()),
    )
}
// The engine already publishes a generation-guarded current session in
// status-v1. Slot 1 exists only during a reported current connection; it
// is not an identity, saved pairing, priority, or selectable phone.
fn phones_from_status(raw: &[u8], ctx: &DeviceToolsContext<'_>) -> Result<Vec<u8>, ()> {
    use crate::web::status::{phone_session_observation, PhoneSessionObservation as Session};
    let (sampled_at, observation) = phone_session_observation(raw, ctx.now_unix)?;
    if !base(1, &sampled_at, ctx.now_unix, ctx.now_monotonic_ms) { return Err(()); }
    let (session, slots) = match observation {
        Session::Connected => ("connected", alloc::vec![Slot {
            slot: 1, state: String::from("connected"), priority: None, can_select: false,
        }]),
        Session::Connecting => ("connecting", Vec::new()),
        Session::Disconnected => ("none", Vec::new()),
        Session::Unknown => ("unknown", Vec::new()),
    };
    let doc = Phones { schema_version: 1, sampled_at, session: String::from(session), slots };
    if !phones_valid(&doc) { return Err(()); }
    encode(&doc)
}

fn validated(raw:&[u8], path:&str, ctx:&DeviceToolsContext<'_>)->Result<Vec<u8>,()> {
    macro_rules! check {
        ($ty:ty,$validate:expr) => {{
            let d:$ty=decode(raw)?;
            if !base(d.schema_version,&d.sampled_at,ctx.now_unix,ctx.now_monotonic_ms) || !($validate)(&d) {
                return Err(());
            }
            encode(&d)
        }}
    }
    match path {
        "/api/v1/diagnostics/usb"=>check!(Usb,usb_valid),
        "/api/v1/diagnostics/audio"=>check!(Audio,audio_valid),
        PIPELINE_PATH=>check!(AudioPipeline,|d:&AudioPipeline|pipeline_valid(d,ctx.now_unix)),
        "/api/v1/diagnostics/health"=>check!(Health,|d:&Health|health_valid(d,ctx.now_monotonic_ms)),
        "/api/v1/diagnostics/system"=>check!(System,system_valid),
        "/api/v1/diagnostics/recovery"=>check!(Recovery,recovery_valid),
        "/api/v1/phones"=>check!(Phones,phones_valid),
        _=>Err(()),
    }
}
/// Read-only disclosure request. Consent is not authentication; the caller
/// must still provide a reviewed local-only management context. No data
/// is read on a default GET or unconfirmed request.
fn disclose_phone_identifiers(req: &HttpRequest<'_>, tools: Option<&DeviceToolsContext<'_>>) -> RouteResponse {
    if req.method != "POST" { return RouteResponse::method_not_allowed("POST"); }
    let forbidden = || RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}");
    let Some(ctx) = tools else { return forbidden(); };
    if !ctx.phone_identifiers_enabled || !is_local_management_host(ctx.expected_local_host)
        || req.host != ctx.expected_local_host || req.action_header != Some("1") {
        return forbidden();
    }
    let http = format!("http://{}", ctx.expected_local_host);
    let https = format!("https://{}", ctx.expected_local_host);
    if req.origin != Some(http.as_str()) && req.origin != Some(https.as_str()) {
        return forbidden();
    }
    if !is_json_content_type(req.content_type) {
        return RouteResponse::json("415 Unsupported Media Type", b"{\"error\":\"unsupported_media_type\"}");
    }
    if req.body.len() > 64 || !serde_json::from_slice::<ConfirmBody>(req.body).is_ok_and(|v| v.confirm) {
        return RouteResponse::json("400 Bad Request", b"{\"error\":\"bad_request\"}");
    }
    let data = load_active_snapshot(None, ctx, c"phone-identifiers-v1.json", LIMIT)
        .and_then(|raw| {
            let doc: PhoneIdentities = decode(&raw)?;
            if !base(doc.schema_version, &doc.sampled_at, ctx.now_unix, ctx.now_monotonic_ms)
                || !identities_valid(&doc) { return Err(()); }
            encode(&doc)
        });
    match data {
        Ok(raw) => ok_json_bytes(raw),
        Err(()) => RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}"),
    }
}

pub(super) fn route(req:&HttpRequest<'_>, tools:Option<&mut DeviceToolsContext<'_>>)->Option<RouteResponse> {
    if req.path=="/api/v1/phones/identifiers" {
        return Some(disclose_phone_identifiers(req, tools.as_deref()));
    }
    if req.path=="/api/v1/phones/select" {
        return Some(if req.method=="POST" {RouteResponse::json("403 Forbidden",b"{\"error\":\"forbidden\"}")}
            else {RouteResponse::method_not_allowed("POST")});
    }
    let name=match req.path {
        "/api/v1/diagnostics/usb"=>c"usb-v1.json",
        "/api/v1/diagnostics/audio"=>c"audio-v1.json",
        PIPELINE_PATH=>c"audio-pipeline-v1.json",
        NEGOTIATION_PATH=>c"audio-negotiation-v1.json",
        "/api/v1/diagnostics/health"=>c"health-v1.json",
        "/api/v1/diagnostics/system"=>c"system-v1.json",
        "/api/v1/diagnostics/recovery"=>c"recovery-v1.json",
        "/api/v1/diagnostics/logs"=>c"",
        "/api/v1/phones"=>c"phones-v1.json",
        _=>return None,
    };
    if req.method!="GET" {return Some(RouteResponse::method_not_allowed("GET"));}
    let unavailable=||RouteResponse::json("503 Service Unavailable",b"{\"error\":\"unavailable\"}");
    let Some(ctx)=tools else {return Some(unavailable());};
    if req.host!=ctx.expected_local_host || !is_local_management_host(ctx.expected_local_host)
        || req.origin.is_some_and(|o| o!=format!("http://{}",ctx.expected_local_host)
            && o!=format!("https://{}",ctx.expected_local_host)) {
        return Some(RouteResponse::json("403 Forbidden",b"{\"error\":\"forbidden\"}"));
    }
    // Health uses the real boot clock; recovery boot-medium is live-probed
    // only in the explicit production context. Other snapshots require an
    // explicit source-owned publisher; absent means 503, not invented data.
    let result=if req.path=="/api/v1/diagnostics/health" {
        if ctx.live_host_diagnostics {
            health_from_host(ctx)
        } else {
            health_from_boot_clock(ctx.now_unix,ctx.now_monotonic_ms)
        }
    } else if req.path=="/api/v1/diagnostics/logs" {
        if ctx.live_host_diagnostics { logs_from_host(ctx) } else { Err(()) }
    } else if req.path=="/api/v1/diagnostics/recovery" && ctx.live_host_diagnostics {
        recovery_from_host(ctx)
    } else if req.path=="/api/v1/diagnostics/usb" && ctx.usb_udc_dir.is_some() {
        // Prefer the explicit live source. Never mask a failed read using a stale snapshot.
        ctx.usb_udc_dir.ok_or(()).and_then(|dir| utc_sample(ctx.now_unix).and_then(|stamp| sample_udc(dir,&stamp)))
            .and_then(|raw|validated(&raw,req.path,ctx))
    } else if req.path == "/api/v1/phones" && ctx.phone_session_only {
        // Explicit session-only mode cannot silently mix with an inventory.
        // Preserve the original observed timestamp and same-boot file gates.
        load_active_snapshot(None, ctx, c"status-v1.json", 16 * 1024)
            .and_then(|raw| phones_from_status(&raw, ctx))
    } else if req.path == NEGOTIATION_PATH {
        load_active_snapshot(None, ctx, name, NEGOTIATION_LIMIT)
            .and_then(|raw| validated_negotiation(&raw, ctx))
    } else {
        load_active_snapshot(None,ctx,name,LIMIT).and_then(|raw|validated(&raw,req.path,ctx))
    };
    Some(match result {Ok(raw)=>ok_json_bytes(raw),Err(())=>unavailable()})
}

/// Collect actual kernel clock values for explicit opt-in source wiring.
/// No reads of /dev/watchdog, raw logs, thermal guesses or device operations.
#[allow(dead_code)]
pub(super) fn read_boot_clock() -> Result<(i64,u64),()> {
    fn read(clock: libc::clockid_t) -> Result<libc::timespec,()> {
        let mut ts=MaybeUninit::<libc::timespec>::uninit();
        if unsafe {libc::clock_gettime(clock,ts.as_mut_ptr())}!=0 {return Err(());}
        let ts=unsafe {ts.assume_init()};
        if ts.tv_sec<0 || !(0..1_000_000_000).contains(&ts.tv_nsec) {return Err(());}
        Ok(ts)
    }
    let boot=read(libc::CLOCK_BOOTTIME)?;
    let wall=read(libc::CLOCK_REALTIME)?;
    let ms=u64::try_from(boot.tv_sec).map_err(|_|())?.checked_mul(1000)
        .and_then(|v|v.checked_add(u64::try_from(boot.tv_nsec).ok()?/1_000_000)).ok_or(())?;
    Ok((i64::try_from(wall.tv_sec).map_err(|_|())?,ms))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::web::{parse_http_request,route_request,route_request_with_tools};
    use std::{fs,os::unix::fs::PermissionsExt};
    const STAMP:&str="2026-11-24T07:10:00Z";
    const USB:&str=r#"{"schema_version":1,"sampled_at":"2026-11-24T07:10:00Z","role":"unknown","enumeration":"configured","speed":"high","vbus_present":null,"advertised_ma":null,"resets":null,"disconnects":null,"protocol_errors":null,"last_failure":null}"#;
    const AUDIO:&str=r#"{"schema_version":1,"sampled_at":"2026-11-24T07:10:00Z","stream":"active","output_route":"headunit","input_route":"unknown","sample_rate_hz":48000,"channels":2,"buffer_ms":null,"underruns":null,"overruns":null,"ducking":"unknown"}"#;
    const RECOVERY:&str=r#"{"schema_version":1,"sampled_at":"2026-11-24T07:10:00Z","boot_medium":"unknown","active_slot":"unknown","fallback_slot":"unknown","image_integrity":"unknown","recovery_tested":"unknown","fallback_available":null,"last_boot":"unknown"}"#;
    const PHONES:&str=r#"{"schema_version":1,"sampled_at":"2026-11-24T07:10:00Z","session":"connected","slots":[{"slot":1,"state":"connected","priority":null,"can_select":false}]}"#;
    const SYSTEM:&str=r#"{"schema_version":1,"sampled_at":"2026-11-24T07:10:00Z","mem_total_bytes":67108864,"mem_available_bytes":33554432,"swap_total_bytes":0,"swap_free_bytes":0,"process_rss_bytes":8388608,"process_rss_peak_bytes":10485760,"uptime_seconds":422,"load_1":0.53,"load_5":1.25,"load_15":2.5}"#;
    const PATHS:[&str;6]=["/api/v1/diagnostics/usb","/api/v1/diagnostics/audio",
        "/api/v1/diagnostics/health","/api/v1/diagnostics/recovery","/api/v1/phones",
        "/api/v1/diagnostics/system"];

    fn context<'a>() -> DeviceToolsContext<'a> {
        DeviceToolsContext {expected_local_host:"192.168.50.2:8080",
            now_unix:parse_rfc3339(STAMP).unwrap(),now_monotonic_ms:50_000,
            snapshot_dir:None,usb_udc_dir:None,phone_session_only:false,phone_identifiers_enabled:false,expected_uid:unsafe {libc::geteuid()},platform_radio:None,
            live_host_diagnostics:false,wifi_disconnects:None,
            event_ring:None,headunit_json:None,now_playing_json:None,bt_metrics_json:None,unknown_protocol_json:None,wifi_json:None,firmware_json:None,actions:None,fallback_scanner:None,ota_write_enabled:false,ota:None}
    }
    fn request(path:&str)->Vec<u8> {
        format!("GET {path} HTTP/1.1\r\nHost: 192.168.50.2:8080\r\n\r\n").into_bytes()
    }
    const PIPELINE: &str = r#"{"schema_version":1,"sampled_at":"2026-11-24T07:10:00Z","sample_rate_hz":44100,"channels":2,"source_queued_ms":61,"output_queued_ms":42,"source_capacity_ms":171,"output_capacity_ms":42,"source_overflow_samples":0,"output_overflow_samples":3,"transferred_timeline_samples":4096,"transfer_ready":true}"#;
    #[test]
    fn pipeline_event_freshness_and_strict_contract() {
        let mut ctx = context();
        let now = ctx.now_unix;
        assert!(validated(PIPELINE.as_bytes(), PIPELINE_PATH, &ctx).is_ok());
        for (age, valid) in [(10,true),(11,false),(-5,true),(-6,false)] {
            ctx.now_unix = now + age;
            assert_eq!(validated(PIPELINE.as_bytes(), PIPELINE_PATH, &ctx).is_ok(), valid);
        }
        ctx.now_unix = now + 2;
        ctx.now_monotonic_ms = 1000;
        assert!(validated(PIPELINE.as_bytes(), PIPELINE_PATH, &ctx).is_err());
        ctx = context();
        for bad in [PIPELINE.replace("44100", "7999"), PIPELINE.replace("\"channels\":2", "\"channels\":9"),
                    PIPELINE.replace("171", "20001"), PIPELINE.replace("61", "172"),
                    PIPELINE.replace("4096", "1000000000001"),
                    PIPELINE.replace("\"output_overflow_samples\":3", "\"output_overflow_samples\":1000000001"),
                    PIPELINE.replace("true", "null"), PIPELINE.replace("true", "1"),
                    PIPELINE.replace(",\"transfer_ready\":true", ""),
                    PIPELINE.replacen("{", "{\"raw_pcm\":[],", 1),
                    PIPELINE.replacen("{", "{\"channels\":2,", 1),
                    PIPELINE.replace("}", ",\"trimmed_samples\":null}"),
                    PIPELINE.replace("}", ",\"trimmed_samples\":-1}"),
                    PIPELINE.replace("}", ",\"trimmed_samples\":\"0\"}"),
                    PIPELINE.replace("}", ",\"trimmed_samples\":1000000000001}"),
                    PIPELINE.replace("}", ",\"trimmed_samples\":1,\"trimmed_samples\":2}")] {
            assert!(validated(bad.as_bytes(), PIPELINE_PATH, &ctx).is_err(), "{bad}");
        }
        // trimmed_samples is optional: absent stays absent, present is echoed.
        let out = validated(PIPELINE.as_bytes(), PIPELINE_PATH, &ctx).unwrap();
        assert!(!String::from_utf8(out).unwrap().contains("trimmed_samples"));
        for v in ["0", "4410", "1000000000000"] {
            let with = PIPELINE.replace("}", &format!(",\"trimmed_samples\":{v}}}"));
            let out = validated(with.as_bytes(), PIPELINE_PATH, &ctx).unwrap();
            let d: AudioPipeline = decode(&out).unwrap();
            assert_eq!(d.trimmed_samples, Some(v.parse().unwrap()), "{with}");
        }
        assert!(validated(&alloc::vec![b' '; LIMIT+1], PIPELINE_PATH, &ctx).is_err());
    }
    #[test]
    fn pipeline_private_source_route_fails_closed() {
        let mut ctx = context();
        let (now,ms) = read_boot_clock().unwrap();
        ctx.now_unix = now; ctx.now_monotonic_ms = ms;
        let dir = std::env::temp_dir().join(format!("catplay-pipeline-{}-{}",std::process::id(),ms));
        fs::create_dir(&dir).unwrap();
        fs::set_permissions(&dir,fs::Permissions::from_mode(0o700)).unwrap();
        let name = std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        ctx.snapshot_dir = Some(&name);
        let raw = request(PIPELINE_PATH); let req = parse_http_request(&raw).unwrap();
        assert_eq!(route_request(&req).code,"503 Service Unavailable");
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        let file = dir.join("audio-pipeline-v1.json");
        let sample = PIPELINE.replace(STAMP,&utc_sample(now).unwrap());
        fs::write(&file,&sample).unwrap();
        fs::set_permissions(&file,fs::Permissions::from_mode(0o600)).unwrap();
        let resp = route_request_with_tools(&req,Some(&mut ctx));
        assert_eq!(resp.code,"200 OK");
        let d:AudioPipeline = decode(resp.body.as_ref()).unwrap();
        assert_eq!(d.sample_rate_hz,44100); assert_eq!(d.output_overflow_samples,3);
        let bad = format!("GET {PIPELINE_PATH} HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nOrigin: http://evil.example\r\n\r\n");
        assert_eq!(route_request_with_tools(&parse_http_request(bad.as_bytes()).unwrap(),Some(&mut ctx)).code,"403 Forbidden");
        let post = format!("POST {PIPELINE_PATH} HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nContent-Length: 0\r\n\r\n");
        assert_eq!(route_request_with_tools(&parse_http_request(post.as_bytes()).unwrap(),Some(&mut ctx)).code,"405 Method Not Allowed");
        ctx.now_unix = now+11; ctx.now_monotonic_ms = ms+11000;
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        ctx.now_unix = now; ctx.now_monotonic_ms = ms;
        fs::set_permissions(&file,fs::Permissions::from_mode(0o644)).unwrap();
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        fs::remove_file(&file).unwrap();
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        fs::remove_dir_all(dir).unwrap();
    }
    const NEGOTIATION: &str = r#"{"schema_version":1,"sampled_at":"2026-11-24T07:10:00Z","realtime_codec":"aac_eld","codec_profile":"auto","fallback_enabled":true,"fallback_applied":false,"buffer_ms_target":75,"active_stream":{"stream_type":"main_high_audio","audio_type":"media","negotiated_format":"AAC-LC/48000/2:0x800000","duplex":false,"playing":true,"recorder_ready":false},"car_raw_formats":[{"stream_type":"main_audio","audio_type":"default","input":null,"output":"0x8000"}],"filtered_formats":[],"issues":[{"stream_type":"main_audio","audio_type":"telephony","missing":"pcm"}],"recent_events":[{"at":"2026-11-24T07:10:00Z","event":"negotiated"}]}"#;
    #[test]
    fn negotiation_contract_is_strict_and_fresh() {
        let mut ctx = context();
        assert!(validated_negotiation(NEGOTIATION.as_bytes(), &ctx).is_ok());
        let idle = NEGOTIATION.split(r#""active_stream":"#).next().unwrap().to_string()
            + r#""active_stream":null,"car_raw_formats":[],"filtered_formats":[],"issues":[],"recent_events":[]}"#;
        assert!(validated_negotiation(idle.as_bytes(), &ctx).is_ok());
        let event = r#"{"at":"2026-11-24T07:10:00Z","event":"playing"}"#;
        let events = |n| idle.replace("\"recent_events\":[]",
            &format!("\"recent_events\":[{}]", [event].repeat(n).join(",")));
        assert!(validated_negotiation(events(8).as_bytes(), &ctx).is_ok());
        for bad in [events(9),
            NEGOTIATION.replace("\"schema_version\":1", "\"schema_version\":2"),
            NEGOTIATION.replacen('{', "{\"phone\":\"private\",", 1),
            NEGOTIATION.replace("\"codec_profile\":\"auto\"", "\"codec_profile\":\"opus\""),
            NEGOTIATION.replace("0x8000\"", "private\""),
            NEGOTIATION.replace("AAC-LC/48000/2:0x800000", "free text"),
            NEGOTIATION.replace("\"missing\":\"pcm\"", "\"missing\":\"other\""),
            NEGOTIATION.replace("\"input\":null,", ""),
            NEGOTIATION.replace(STAMP, "2026-11-24T07:08:59Z"),
            NEGOTIATION.replace(STAMP, "2026-11-24T07:10:06Z")] {
            assert!(validated_negotiation(bad.as_bytes(), &ctx).is_err(), "{bad}");
        }
        assert!(validated_negotiation(&alloc::vec![b' '; NEGOTIATION_LIMIT + 1], &ctx).is_err());
        ctx.now_monotonic_ms = 1000;
        ctx.now_unix += 2;
        assert!(validated_negotiation(NEGOTIATION.as_bytes(), &ctx).is_err());
    }
    #[test]
    fn negotiation_private_source_route_fails_closed() {
        let mut ctx = context();
        let (now, ms) = read_boot_clock().unwrap();
        ctx.now_unix = now; ctx.now_monotonic_ms = ms;
        let dir = std::env::temp_dir().join(format!("catplay-negotiation-{}-{}", std::process::id(), ms));
        fs::create_dir(&dir).unwrap();
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o700)).unwrap();
        let name = std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        ctx.snapshot_dir = Some(&name);
        let raw = request(NEGOTIATION_PATH); let req = parse_http_request(&raw).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        let file = dir.join("audio-negotiation-v1.json");
        // Larger than the 4096-byte cap of the other snapshots.
        let entry = r#"{"stream_type":"main_audio","audio_type":"speech_recognition","input":"0xffffffffffffffffffffffffffffffff","output":"0xffffffffffffffffffffffffffffffff"}"#;
        let sample = NEGOTIATION.replace(STAMP, &utc_sample(now).unwrap()).replace(
            "\"filtered_formats\":[]",
            &format!("\"filtered_formats\":[{}]", [entry; 12].join(",")))
            + &" ".repeat(3000);
        assert!(sample.len() > LIMIT && sample.len() <= NEGOTIATION_LIMIT);
        fs::write(&file, &sample).unwrap();
        fs::set_permissions(&file, fs::Permissions::from_mode(0o600)).unwrap();
        let resp = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(resp.code, "200 OK");
        let d: AudioNegotiation = serde_json::from_slice(resp.body.as_ref()).unwrap();
        assert_eq!(d.buffer_ms_target, 75);
        assert_eq!(d.filtered_formats.len(), 12);
        let post = format!("POST {NEGOTIATION_PATH} HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nContent-Length: 0\r\n\r\n");
        assert_eq!(route_request_with_tools(&parse_http_request(post.as_bytes()).unwrap(), Some(&mut ctx)).code, "405 Method Not Allowed");
        fs::set_permissions(&file, fs::Permissions::from_mode(0o644)).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        fs::remove_dir_all(dir).unwrap();
    }
    #[test]
    fn typed_strict_schema_all_sources() {
        let ctx=context();
        for (path,raw) in [(PATHS[0],USB),(PATHS[1],AUDIO),(PATHS[3],RECOVERY),(PATHS[4],PHONES),(PATHS[5],SYSTEM)] {
            assert!(validated(raw.as_bytes(),path,&ctx).is_ok(),"{path}");
            let extra=raw.replacen("{","{\"device_name\":\"private\",",1);
            let duplicate=raw.replacen("{","{\"schema_version\":1,",1);
            let badver=raw.replace("\"schema_version\":1","\"schema_version\":2");
            let old=raw.replace(STAMP,"2026-11-24T07:08:59Z");
            let preboot=raw.replace(STAMP,"2026-11-24T07:09:05Z");
            let future=raw.replace(STAMP,"2026-11-24T07:10:06Z");
            for invalid in [extra,duplicate,badver,old,preboot,future] {
                assert!(validated(invalid.as_bytes(),path,&ctx).is_err(),"{invalid}");
            }
            assert!(validated(&alloc::vec![b' ';LIMIT+1],path,&ctx).is_err());
        }
        assert!(validated(USB.replace(",\"vbus_present\":null","").as_bytes(),PATHS[0],&ctx).is_err());
        assert!(validated(AUDIO.replace(",\"buffer_ms\":null","").as_bytes(),PATHS[1],&ctx).is_err());
        assert!(validated(RECOVERY.replace(",\"fallback_available\":null","").as_bytes(),PATHS[3],&ctx).is_err());
        assert!(validated(PHONES.replace(",\"priority\":null","").as_bytes(),PATHS[4],&ctx).is_err());
        assert!(validated(SYSTEM.replace(",\"load_15\":2.5","").as_bytes(),PATHS[5],&ctx).is_err());
    }
    #[test]
    fn reject_unverified_recovery_selectable_or_identifying_phone() {
        let ctx=context();
        let valid_a = RECOVERY
            .replace(r#""boot_medium":"unknown""#, r#""boot_medium":"nand""#)
            .replace(r#""active_slot":"unknown""#, r#""active_slot":"a""#)
            .replace(r#""fallback_slot":"unknown""#, r#""fallback_slot":"b""#)
            .replace(r#""recovery_tested":"unknown""#, r#""recovery_tested":"not_tested""#)
            .replace(r#""fallback_available":null"#, r#""fallback_available":true"#)
            .replace(r#""last_boot":"unknown""#, r#""last_boot":"normal""#);
        let valid_b = RECOVERY
            .replace(r#""boot_medium":"unknown""#, r#""boot_medium":"nand""#)
            .replace(r#""active_slot":"unknown""#, r#""active_slot":"b""#)
            .replace(r#""fallback_slot":"unknown""#, r#""fallback_slot":"a""#)
            .replace(r#""recovery_tested":"unknown""#, r#""recovery_tested":"observed""#)
            .replace(r#""fallback_available":null"#, r#""fallback_available":true"#)
            .replace(r#""last_boot":"unknown""#, r#""last_boot":"fallback""#);
        for raw in [
            valid_a,
            valid_b,
            RECOVERY.replace(r#""recovery_tested":"unknown""#, r#""recovery_tested":"observed""#),
            RECOVERY.replace(r#""image_integrity":"unknown""#, r#""image_integrity":"verified""#),
            RECOVERY.replace(r#""active_slot":"unknown""#, r#""active_slot":"a""#),
        ] {
            assert!(validated(raw.as_bytes(), PATHS[3], &ctx).is_ok(), "{raw}");
        }
        for raw in [
            RECOVERY.replace(r#""active_slot":"unknown""#, r#""active_slot":"a""#)
                .replace(r#""fallback_slot":"unknown""#, r#""fallback_slot":"a""#),
            RECOVERY.replace(r#""active_slot":"unknown""#, r#""active_slot":"b""#)
                .replace(r#""fallback_slot":"unknown""#, r#""fallback_slot":"b""#),
            RECOVERY.replace(r#""active_slot":"unknown""#, r#""active_slot":"single""#)
                .replace(r#""fallback_slot":"unknown""#, r#""fallback_slot":"a""#),
            RECOVERY.replace(r#""fallback_available":null"#, r#""fallback_available":true"#),
            RECOVERY.replace(r#""fallback_slot":"unknown""#, r#""fallback_slot":"none""#)
                .replace(r#""fallback_available":null"#, r#""fallback_available":true"#),
            RECOVERY.replace(r#""recovery_tested":"unknown""#, r#""recovery_tested":"observed""#)
                .replace(r#""image_integrity":"unknown""#, r#""image_integrity":"failed""#),
            RECOVERY.replace(r#""boot_medium":"unknown""#, r#""boot_medium":"flash""#),
            RECOVERY.replace(r#""active_slot":"unknown""#, r#""active_slot":"c""#),
            RECOVERY.replace(r#""fallback_slot":"unknown""#, r#""fallback_slot":"c""#),
            RECOVERY.replace(r#""image_integrity":"unknown""#, r#""image_integrity":"maybe""#),
            RECOVERY.replace(r#""recovery_tested":"unknown""#, r#""recovery_tested":"tested""#),
            RECOVERY.replace(r#""last_boot":"unknown""#, r#""last_boot":"watchdog""#),
        ] {
            assert!(validated(raw.as_bytes(), PATHS[3], &ctx).is_err(), "{raw}");
        }
        for raw in [PHONES.replace("\"can_select\":false","\"can_select\":true"),
                    PHONES.replace("\"slot\":1","\"slot\":5"),
                    PHONES.replace("\"slot\":1","\"slot\":1,\"mac\":\"aa:bb:cc:dd:ee:ff\""),
                    PHONES.replace("}]}","},{\"slot\":1,\"state\":\"paired\",\"priority\":null,\"can_select\":false}]}")] {
            assert!(validated(raw.as_bytes(),PATHS[4],&ctx).is_err(),"{raw}");
        }
        assert!(validated(USB.replace("\"resets\":null","\"resets\":-1").as_bytes(),PATHS[0],&ctx).is_err());
        assert!(validated(AUDIO.replace("48000","200000").as_bytes(),PATHS[1],&ctx).is_err());
    }
    #[test]
    fn actual_boot_clock_and_udc_mapping_no_guesses() {
        let (now,ms)=read_boot_clock().unwrap();
        let d:Health=decode(&health_from_boot_clock(now,ms).unwrap()).unwrap();
        assert_eq!(d.uptime_seconds,Some(ms/1000));
        assert!(base(d.schema_version,&d.sampled_at,now,ms));
        assert!(d.soc_temp_mc.is_none() && d.service_restarts.is_none() && d.brownouts.is_none());
        assert_eq!(d.watchdog,"unknown");assert_eq!(d.last_boot_reason,"unknown");
        let d:Usb=decode(&usb_from_udc(STAMP,"configured\n","high-speed\n").unwrap()).unwrap();
        assert_eq!(d.enumeration,"configured");assert_eq!(d.speed,"high");
        assert_eq!(d.role,"unknown");
        let d:Usb=decode(&usb_from_udc_role(STAMP,"configured\n","high-speed\n",Some(b"device\n")).unwrap()).unwrap();
        assert_eq!(d.role,"device");
        let d:Usb=decode(&usb_from_udc_role(STAMP,"configured\n","high-speed\n",Some(b"garbage\n")).unwrap()).unwrap();
        assert_eq!(d.role,"unknown");
        assert!(d.vbus_present.is_none() && d.resets.is_none() && d.advertised_ma.is_none());
        let d:Usb=decode(&usb_from_udc(STAMP,"private string","unrecognized").unwrap()).unwrap();
        assert_eq!(d.enumeration,"unknown");assert_eq!(d.speed,"unknown");
    }
    #[test]
    fn unsynced_epoch_clock_is_honest_and_still_enforces_relative_freshness() {
        assert_eq!(utc_sample(0).unwrap(), "1970-01-01T00:00:00Z");
        assert_eq!(utc_sample(30).unwrap(), "1970-01-01T00:00:30Z");
        assert!(utc_sample(-1).is_err());
        let stamp = utc_sample(30).unwrap();
        let mut ctx = context();
        ctx.now_unix = 30;
        ctx.now_monotonic_ms = 30_000;
        let audio = AUDIO.replace(STAMP, &stamp);
        assert!(validated(audio.as_bytes(), PATHS[1], &ctx).is_ok());
        let health = health_from_boot_clock(30, 30_000).unwrap();
        let decoded: Health = decode(&health).unwrap();
        assert_eq!(decoded.sampled_at, stamp);
        assert_eq!(decoded.uptime_seconds, Some(30));
        // A snapshot from before this boot or more than 60s stale still fails.
        let preboot = AUDIO.replace(STAMP, "1970-01-01T00:00:20Z");
        ctx.now_monotonic_ms = 10_000; // boot_epoch = 20; age 10 <= 10 but check preboot? stamp 20 == boot_epoch
        assert!(validated(preboot.as_bytes(), PATHS[1], &ctx).is_ok());
        let before_boot = AUDIO.replace(STAMP, "1970-01-01T00:00:19Z");
        assert!(validated(before_boot.as_bytes(), PATHS[1], &ctx).is_err());
        let old = AUDIO.replace(STAMP, "1969-12-31T23:59:29Z");
        assert!(validated(old.as_bytes(), PATHS[1], &ctx).is_err());
        let future = AUDIO.replace(STAMP, "1970-01-01T00:00:36Z");
        ctx.now_unix = 30;
        ctx.now_monotonic_ms = 30_000;
        assert!(validated(future.as_bytes(), PATHS[1], &ctx).is_err());
    }
    #[test]
    fn optional_routes_fail_closed_no_mutations() {
        let mut ctx=context();
        for path in PATHS {
            let raw=request(path);
            let req=parse_http_request(&raw).unwrap();
            assert_eq!(route_request(&req).code,"503 Service Unavailable");
            let expected=if path==PATHS[2] {"200 OK"} else {"503 Service Unavailable"};
            assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,expected);
            let bad=format!("GET {path} HTTP/1.1\r\nHost: evil.example:8080\r\n\r\n");
            assert_eq!(route_request_with_tools(&parse_http_request(bad.as_bytes()).unwrap(),Some(&mut ctx)).code,"403 Forbidden");
        }
        let raw=b"POST /api/v1/phones/select HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nOrigin: http://192.168.50.2:8080\r\nX-CatPlay-Action: 1\r\nContent-Type: application/json\r\nContent-Length: 25\r\n\r\n{\"slot\":2,\"confirm\":true}";
        let req=parse_http_request(raw).unwrap();
        assert_eq!(route_request(&req).code,"403 Forbidden");
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"403 Forbidden");
    }
    #[test]
    fn explicit_udc_source_reads_only_bounded_attributes_and_fails_closed() {
        use std::os::unix::fs::symlink;
        let mut ctx=context();
        let (_,ms)=read_boot_clock().unwrap();
        let dir=std::env::temp_dir().join(format!("catplay-udc-source-{}-{}",std::process::id(),ms));
        fs::create_dir(&dir).unwrap();
        fs::set_permissions(&dir,fs::Permissions::from_mode(0o700)).unwrap();
        let state=dir.join("state");
        let speed=dir.join("current_speed");
        fs::write(&state,b"configured\n").unwrap();
        fs::write(&speed,b"high-speed\n").unwrap();
        let path=std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        ctx.usb_udc_dir=Some(&path);
        let raw=request(PATHS[0]);let req=parse_http_request(&raw).unwrap();
        // Production caller still has no opt-in context.
        assert_eq!(route_request(&req).code,"503 Service Unavailable");
        let response=route_request_with_tools(&req,Some(&mut ctx));
        assert_eq!(response.code,"200 OK");
        let d:Usb=decode(response.body.as_ref()).unwrap();
        assert_eq!(d.enumeration,"configured");assert_eq!(d.speed,"high");
        assert!(d.resets.is_none() && d.vbus_present.is_none());
        assert_eq!(fs::read(&state).unwrap(),b"configured\n");
        assert_eq!(fs::read(&speed).unwrap(),b"high-speed\n");
        // Detached state must not present a stale speed as a measured link.
        fs::write(&state,b"not attached\n").unwrap();
        let response=route_request_with_tools(&req,Some(&mut ctx));
        let d:Usb=decode(response.body.as_ref()).unwrap();
        assert_eq!(d.enumeration,"detached");assert_eq!(d.speed,"unknown");
        for invalid in [&[b'x';65][..],b"bad\0token",b"",b"\xff"] {
            fs::write(&state,invalid).unwrap();
            assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        }
        fs::write(&state,b"configured").unwrap();
        fs::remove_file(&speed).unwrap();
        symlink(&state,&speed).unwrap();
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        fs::remove_file(&speed).unwrap();
        let fifo=std::ffi::CString::new(speed.to_str().unwrap()).unwrap();
        assert_eq!(unsafe {libc::mkfifo(fifo.as_ptr(),0o600)},0);
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        fs::remove_file(&speed).unwrap();
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        fs::remove_dir_all(dir).unwrap();
    }
    #[test]
    fn current_session_projection_is_anonymous_and_not_inventory() {
        let mut ctx=context();
        let raw=r#"{"schema_version":1,"captured_at":"2026-11-24T07:10:00Z","source":{"availability":"available","last_transition_at":null},"revisions":{"engine":"v851se","firmware":null},"links":{"car_usb":"connected","phone_session":"connected","bluetooth":"unknown","wifi":"unknown"},"displays":{"main":"unknown","alternate":"unsupported","negotiated":{"width_px":null,"height_px":null,"max_fps":null,"dpi":null}},"platform":{"board_id":"v851se","soc":"Allwinner-V851S","radio":null,"ram_bytes":67108864},"acceptance":{"target_artifacts_verified":true,"root_medium_verified":false,"recovery_verified":null},"last_error":{"code":null,"origin":null}}"#;
        let d:Phones=decode(&phones_from_status(raw.as_bytes(),&ctx).unwrap()).unwrap();
        assert_eq!(d.session,"connected");assert_eq!(d.sampled_at,STAMP);
        assert_eq!(d.slots.len(),1);assert_eq!(d.slots[0].slot,1);
        assert!(d.slots[0].priority.is_none() && !d.slots[0].can_select);
        for (link, expected) in [("disconnected","none"),("connecting","connecting"),
                                 ("paired","unknown"),("unknown","unknown"),("unavailable","unknown")] {
            let changed=raw.replace(r#""phone_session":"connected""#, &format!(r#""phone_session":"{link}""#));
            let d:Phones=decode(&phones_from_status(changed.as_bytes(),&ctx).unwrap()).unwrap();
            assert_eq!(d.session,expected);assert!(d.slots.is_empty());
        }
        let stopped=raw.replace(r#""availability":"available""#,r#""availability":"unavailable""#);
        let d:Phones=decode(&phones_from_status(stopped.as_bytes(),&ctx).unwrap()).unwrap();
        assert_eq!(d.session,"unknown");assert!(d.slots.is_empty());
        let secret=raw.replace(r#""phone_session":"connected""#,r#""phone_session":"connected","phone_name":"private""#);
        assert!(phones_from_status(secret.as_bytes(),&ctx).is_err());
        ctx.now_unix+=51; // still within TTL, but before current boot
        assert!(phones_from_status(raw.as_bytes(),&ctx).is_err());

        let (now,ms)=read_boot_clock().unwrap();
        ctx.now_unix=now;ctx.now_monotonic_ms=ms;
        let dir=std::env::temp_dir().join(format!("catplay-phone-source-{}-{}",std::process::id(),ms));
        fs::create_dir(&dir).unwrap();
        fs::set_permissions(&dir,fs::Permissions::from_mode(0o700)).unwrap();
        let file=dir.join("status-v1.json");
        let stamp=utc_sample(now).unwrap();
        fs::write(&file,raw.replace(STAMP,&stamp)).unwrap();
        fs::set_permissions(&file,fs::Permissions::from_mode(0o600)).unwrap();
        let name=std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        ctx.snapshot_dir=Some(&name);
        let request=request(PATHS[4]);let req=parse_http_request(&request).unwrap();
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        ctx.phone_session_only=true;
        let response=route_request_with_tools(&req,Some(&mut ctx));
        assert_eq!(response.code,"200 OK");
        let d:Phones=decode(response.body.as_ref()).unwrap();
        assert_eq!(d.sampled_at,stamp);assert_eq!(d.slots.len(),1);
        fs::remove_file(&file).unwrap();
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        fs::remove_dir_all(dir).unwrap();
    }
    #[test]
    fn audio_producer_lifecycle_contract_and_private_snapshot_invalidation() {
        // Exact field set of C2A AudioDiagnosticsV1 (64f317f, ISSUE189).
        // Synthetic observations, not a claim that a target stream played.
        let mut ctx=context();
        let (now,ms)=read_boot_clock().unwrap();
        ctx.now_unix=now;ctx.now_monotonic_ms=ms;
        let stamp=utc_sample(now).unwrap();
        let dir=std::env::temp_dir().join(format!("catplay-audio-source-{}-{}",std::process::id(),ms));
        fs::create_dir(&dir).unwrap();
        fs::set_permissions(&dir,fs::Permissions::from_mode(0o700)).unwrap();
        let file=dir.join("audio-v1.json");
        let name=std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        ctx.snapshot_dir=Some(&name);
        let raw=request(PATHS[1]);let req=parse_http_request(&raw).unwrap();
        for (stream,route,rate,channels) in [("starting","unknown",None,None),
                ("starting","headunit",Some(44100),Some(2)),
                ("active","headunit",Some(44100),Some(2)),
                ("stopped","headunit",Some(44100),Some(2))] {
            let sample=serde_json::json!({"schema_version":1,"sampled_at":stamp,
                "stream":stream,"output_route":route,"input_route":"unknown",
                "sample_rate_hz":rate,"channels":channels,"buffer_ms":null,
                "underruns":null,"overruns":null,"ducking":"unknown"});
            let temp=dir.join(".audio-next");
            fs::write(&temp,serde_json::to_vec(&sample).unwrap()).unwrap();
            fs::set_permissions(&temp,fs::Permissions::from_mode(0o600)).unwrap();
            fs::rename(temp,&file).unwrap();
            let resp=route_request_with_tools(&req,Some(&mut ctx));
            assert_eq!(resp.code,"200 OK");
            let d:Audio=decode(resp.body.as_ref()).unwrap();
            assert_eq!(d.stream,stream);assert_eq!(d.output_route,route);
            assert_eq!(d.sampled_at,stamp);assert_eq!(d.sample_rate_hz,rate);
            assert_eq!(d.channels,channels);assert!(d.underruns.is_none() && d.overruns.is_none() && d.buffer_ms.is_none());
            assert_eq!(d.input_route,"unknown");assert_eq!(d.ducking,"unknown");
            assert_eq!(route_request(&req).code,"503 Service Unavailable");
        }
        // A dead producer's last snapshot must expire even if not unlinked.
        ctx.now_unix+=61;
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        ctx.now_unix=now;
        // Disconnect/Stop removes the producer file; no cached success.
        fs::remove_file(&file).unwrap();
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        fs::remove_dir_all(dir).unwrap();
    }
    #[test]
    fn identifier_disclosure_requires_explicit_local_confirmation_and_private_source() {
        let mut ctx=context();
        let (now,ms)=read_boot_clock().unwrap();
        ctx.now_unix=now;ctx.now_monotonic_ms=ms;
        let stamp=utc_sample(now).unwrap();
        let dir=std::env::temp_dir().join(format!("catplay-identity-source-{}-{}",std::process::id(),ms));
        fs::create_dir(&dir).unwrap();
        fs::set_permissions(&dir,fs::Permissions::from_mode(0o700)).unwrap();
        let file=dir.join("phone-identifiers-v1.json");
        let sample=serde_json::json!({"schema_version":1,"sampled_at":stamp,
            "phones":[{"slot":1,"name":"Synthetic phone <example>","model":null,
                "bluetooth_mac":"02:00:00:00:00:01","wifi_mac":null,"device_id":"fixture-id"}]});
        fs::write(&file,serde_json::to_vec(&sample).unwrap()).unwrap();
        fs::set_permissions(&file,fs::Permissions::from_mode(0o600)).unwrap();
        let name=std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        ctx.snapshot_dir=Some(&name);
        let make_post=|host:&str,origin:&str,action:&str,ct:&str,body:&str| {
            format!("POST /api/v1/phones/identifiers HTTP/1.1\r\nHost: {host}\r\nOrigin: {origin}\r\nX-CatPlay-Action: {action}\r\nContent-Type: {ct}\r\nContent-Length: {}\r\n\r\n{body}",body.len())
        };
        let host="192.168.50.2:8080";let origin="http://192.168.50.2:8080";
        let good=make_post(host,origin,"1","application/json",r#"{"confirm":true}"#);
        let req=parse_http_request(good.as_bytes()).unwrap();
        assert_eq!(route_request(&req).code,"403 Forbidden");
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"403 Forbidden");
        ctx.phone_identifiers_enabled=true;
        let get=request("/api/v1/phones/identifiers");
        assert_eq!(route_request_with_tools(&parse_http_request(&get).unwrap(),Some(&mut ctx)).code,"405 Method Not Allowed");
        let ordinary=request(PATHS[4]);
        assert_eq!(route_request_with_tools(&parse_http_request(&ordinary).unwrap(),Some(&mut ctx)).code,"503 Service Unavailable");
        let response=route_request_with_tools(&req,Some(&mut ctx));
        assert_eq!(response.code,"200 OK");
        let d:PhoneIdentities=decode(response.body.as_ref()).unwrap();
        assert_eq!(d.phones[0].name.as_deref(),Some("Synthetic phone <example>"));
        assert_eq!(d.sampled_at,stamp);
        assert_eq!(d.phones[0].bluetooth_mac.as_deref(),Some("02:00:00:00:00:01"));
        for (h,o,a,ct,b,expected) in [
            ("example.invalid:8080",origin,"1","application/json",r#"{"confirm":true}"#,"403 Forbidden"),
            (host,"http://example.invalid","1","application/json",r#"{"confirm":true}"#,"403 Forbidden"),
            (host,origin,"0","application/json",r#"{"confirm":true}"#,"403 Forbidden"),
            (host,origin,"1","text/plain",r#"{"confirm":true}"#,"415 Unsupported Media Type"),
            (host,origin,"1","application/json",r#"{"confirm":false}"#,"400 Bad Request"),
            (host,origin,"1","application/json",r#"{"confirm":true,"extra":1}"#,"400 Bad Request"),
            (host,origin,"1","application/json",r#"{"confirm":true,"confirm":true}"#,"400 Bad Request"),
        ] {
            let raw=make_post(h,o,a,ct,b);
            let r=route_request_with_tools(&parse_http_request(raw.as_bytes()).unwrap(),Some(&mut ctx));
            assert_eq!(r.code,expected);
            assert!(!r.body.as_ref().windows(b"fixture-id".len()).any(|w|w==b"fixture-id"));
        }
        let no_origin=good.replace(&format!("Origin: {origin}\r\n"),"");
        assert_eq!(route_request_with_tools(&parse_http_request(no_origin.as_bytes()).unwrap(),Some(&mut ctx)).code,"403 Forbidden");
        for (key,value) in [
            ("name",serde_json::json!("bad\u{202e}label")),
            ("model",serde_json::json!("a".repeat(129))),
            ("bluetooth_mac",serde_json::json!("not-a-mac")),
            ("device_id",serde_json::json!("bad/id")),
            ("slot",serde_json::json!(5)),
            ("pairing_pin",serde_json::json!("0000")),
        ] {
            let mut bad=sample.clone();bad["phones"][0][key]=value;
            fs::write(&file,serde_json::to_vec(&bad).unwrap()).unwrap();
            assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        }
        let mut missing=sample.clone();missing["phones"][0].as_object_mut().unwrap().remove("wifi_mac");
        fs::write(&file,serde_json::to_vec(&missing).unwrap()).unwrap();
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        let mut dup=sample.clone();dup["phones"].as_array_mut().unwrap().push(sample["phones"][0].clone());
        fs::write(&file,serde_json::to_vec(&dup).unwrap()).unwrap();
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        fs::write(&file,serde_json::to_vec(&sample).unwrap()).unwrap();
        ctx.now_unix+=61;
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        ctx.now_unix=now;
        fs::set_permissions(&file,fs::Permissions::from_mode(0o644)).unwrap();
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        fs::remove_file(&file).unwrap();
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        fs::remove_dir_all(dir).unwrap();
    }
    #[test]
    fn production_udc_class_resolution_requires_real_sysfs_device_directory() {
        use std::os::unix::fs::{PermissionsExt, symlink};
        let base = std::env::temp_dir().join(format!(
            "catplay-udc-resolve-{}-{}",
            std::process::id(),
            read_boot_clock().unwrap().1
        ));
        let class = base.join("class/udc");
        let device = base.join("devices/platform/soc/4100000.usb/musb-hdrc.2.auto");
        fs::create_dir_all(&class).unwrap();
        fs::create_dir_all(&device).unwrap();
        fs::write(device.join("state"), b"configured\n").unwrap();
        fs::write(device.join("current_speed"), b"high-speed\n").unwrap();
        let entry = class.join("musb-hdrc.2.auto");
        symlink(&device, &entry).unwrap();
        let class_c = std::ffi::CString::new(class.to_str().unwrap()).unwrap();
        let name = c"musb-hdrc.2.auto";
        let prefix = std::format!("{}/devices/", base.to_str().unwrap());
        let resolved = resolve_udc_dir(&class_c, name, prefix.as_bytes()).unwrap();
        let d: Usb = decode(&sample_udc(&resolved, STAMP).unwrap()).unwrap();
        assert_eq!(d.enumeration, "configured");
        assert_eq!(d.speed, "high");

        // A target outside the expected sysfs subtree, missing entry, or
        // non-constant path-like name must remain unavailable.
        let outside = base.join("outside");
        fs::create_dir_all(&outside).unwrap();
        let bad_entry = class.join("outside");
        symlink(&outside, &bad_entry).unwrap();
        assert!(resolve_udc_dir(&class_c, c"outside", prefix.as_bytes()).is_err());
        assert!(resolve_udc_dir(&class_c, c"missing", prefix.as_bytes()).is_err());
        assert!(resolve_udc_dir(&class_c, c"../udc", prefix.as_bytes()).is_err());
        assert!(resolve_udc_dir(&class_c, c"", prefix.as_bytes()).is_err());
        fs::set_permissions(&device, fs::Permissions::from_mode(0o755)).unwrap();
        fs::remove_dir_all(&base).unwrap();
    }

    #[test]
    fn actual_private_snapshot_route_permissions_and_freshness() {
        let mut ctx=context();
        // Sample on the real host clock and use real CLOCK_BOOTTIME.
        let (now,ms)=read_boot_clock().unwrap();
        ctx.now_unix=now;ctx.now_monotonic_ms=ms;
        let health:Health=decode(&health_from_boot_clock(now,ms).unwrap()).unwrap();
        let dir=std::env::temp_dir().join(format!("catplay-deep-{}-{}",std::process::id(),ms));
        fs::create_dir(&dir).unwrap();
        fs::set_permissions(&dir,fs::Permissions::from_mode(0o700)).unwrap();
        let file=dir.join("usb-v1.json");
        fs::write(&file,USB.replace(STAMP,&health.sampled_at)).unwrap();
        fs::set_permissions(&file,fs::Permissions::from_mode(0o600)).unwrap();
        let name=std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        ctx.snapshot_dir=Some(&name);
        let raw=request(PATHS[0]);let req=parse_http_request(&raw).unwrap();
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"200 OK");
        fs::set_permissions(&file,fs::Permissions::from_mode(0o644)).unwrap();
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        fs::set_permissions(&file,fs::Permissions::from_mode(0o600)).unwrap();
        ctx.now_unix+=61;
        assert_eq!(route_request_with_tools(&req,Some(&mut ctx)).code,"503 Service Unavailable");
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn system_diagnostics_strict_schema_bounds_and_epoch_clock() {
        let path = "/api/v1/diagnostics/system";
        let ctx = context();
        assert!(validated(SYSTEM.as_bytes(), path, &ctx).is_ok());
        let nulls = SYSTEM
            .replace("67108864", "null").replace("33554432", "null")
            .replace("\"swap_total_bytes\":0", "\"swap_total_bytes\":null")
            .replace("\"swap_free_bytes\":0", "\"swap_free_bytes\":null")
            .replace("8388608", "null").replace("10485760", "null")
            .replace("422", "null").replace("0.53", "null")
            .replace("1.25", "null").replace("2.5", "null");
        assert!(validated(nulls.as_bytes(), path, &ctx).is_ok());
        for invalid in [
            SYSTEM.replace(",\"load_15\":2.5", ""),
            SYSTEM.replacen("{", "{\"extra\":1,", 1),
            SYSTEM.replacen("{", "{\"schema_version\":1,", 1),
            SYSTEM.replace("\"schema_version\":1", "\"schema_version\":2"),
            SYSTEM.replace("67108864", "1099511627777"),
            SYSTEM.replace("67108864", "-1"),
            SYSTEM.replace("67108864", "67108864.5"),
            SYSTEM.replace("422", "100000000001"),
            SYSTEM.replace("0.53", "100000.01"),
            SYSTEM.replace("0.53", "-0.01"),
            SYSTEM.replace("0.53", "\"0.53\""),
            SYSTEM.replace("0.53", "true"),
            SYSTEM.replace(STAMP, "2026-11-24T07:08:59Z"),
            SYSTEM.replace(STAMP, "2026-11-24T07:10:06Z"),
        ] {
            assert!(validated(invalid.as_bytes(), path, &ctx).is_err(), "{invalid}");
        }
        assert!(validated(b"{", path, &ctx).is_err());
        assert!(validated(&alloc::vec![b' '; LIMIT + 1], path, &ctx).is_err());

        // Unsynced devices start at 1970 + uptime; relative freshness and
        // same-boot origin still apply, and the year is bounded to 1970..=2200.
        let mut epoch_ctx = context();
        epoch_ctx.now_unix = 30;
        epoch_ctx.now_monotonic_ms = 30_000;
        let epoch = SYSTEM.replace(STAMP, &utc_sample(30).unwrap());
        assert!(validated(epoch.as_bytes(), path, &epoch_ctx).is_ok());
        epoch_ctx.now_monotonic_ms = 10_000; // boot epoch 20: sample before boot
        assert!(validated(SYSTEM.replace(STAMP, "1970-01-01T00:00:19Z").as_bytes(), path, &epoch_ctx).is_err());
        assert!(validated(SYSTEM.replace(STAMP, "1970-01-01T00:00:36Z").as_bytes(), path, &epoch_ctx).is_err());
        assert!(validated(SYSTEM.replace(STAMP, "1969-12-31T23:59:59Z").as_bytes(), path, &epoch_ctx).is_err());
        let y2200 = parse_rfc3339("2200-01-01T00:00:00Z").unwrap();
        epoch_ctx.now_unix = y2200;
        epoch_ctx.now_monotonic_ms = 1_000_000;
        assert!(validated(SYSTEM.replace(STAMP, "2200-01-01T00:00:00Z").as_bytes(), path, &epoch_ctx).is_ok());
        epoch_ctx.now_unix = parse_rfc3339("2201-01-01T00:00:00Z").unwrap();
        assert!(validated(SYSTEM.replace(STAMP, "2201-01-01T00:00:00Z").as_bytes(), path, &epoch_ctx).is_err());
    }

    #[test]
    fn system_diagnostics_private_snapshot_route_fails_closed() {
        use std::os::unix::fs::symlink;
        use std::time::{Duration, SystemTime};
        let path = "/api/v1/diagnostics/system";
        let mut ctx = context();
        let (now, ms) = read_boot_clock().unwrap();
        ctx.now_unix = now;
        ctx.now_monotonic_ms = ms;
        let stamp = utc_sample(now).unwrap();
        let dir = std::env::temp_dir().join(format!(
            "catplay-system-source-{}-{}", std::process::id(), ms
        ));
        fs::create_dir(&dir).unwrap();
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o700)).unwrap();
        let file = dir.join("system-v1.json");
        let fresh = SYSTEM.replace(STAMP, &stamp);
        fs::write(&file, &fresh).unwrap();
        fs::set_permissions(&file, fs::Permissions::from_mode(0o600)).unwrap();
        let name = std::ffi::CString::new(dir.to_str().unwrap()).unwrap();
        ctx.snapshot_dir = Some(&name);
        let request = request(path);
        let req = parse_http_request(&request).unwrap();
        assert_eq!(route_request(&req).code, "503 Service Unavailable");
        let resp = route_request_with_tools(&req, Some(&mut ctx));
        assert_eq!(resp.code, "200 OK");
        let d: System = decode(resp.body.as_ref()).unwrap();
        assert_eq!(d.mem_total_bytes, Some(67_108_864));
        assert_eq!(d.mem_available_bytes, Some(33_554_432));
        assert_eq!(d.process_rss_bytes, Some(8_388_608));
        assert_eq!(d.process_rss_peak_bytes, Some(10_485_760));
        assert_eq!(d.uptime_seconds, Some(422));
        assert_eq!(d.load_1, Some(0.53));
        assert_eq!(d.load_5, Some(1.25));
        assert_eq!(d.load_15, Some(2.5));
        assert_eq!(d.sampled_at, stamp);

        let post = format!(
            "POST {path} HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nContent-Length: 0\r\n\r\n"
        );
        let post = route_request_with_tools(&parse_http_request(post.as_bytes()).unwrap(), Some(&mut ctx));
        assert_eq!(post.code, "405 Method Not Allowed");
        assert_eq!(post.allowed_methods, "GET");

        for bad in [
            fresh.replace("\"schema_version\":1", "\"schema_version\":2"),
            fresh.replacen("{", "{\"extra\":1,", 1),
            fresh.replace(",\"load_15\":2.5", ""),
            "{".to_string(),
        ] {
            fs::write(&file, bad).unwrap();
            assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        }
        fs::write(&file, &fresh).unwrap();
        ctx.now_unix = now + 61;
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        ctx.now_unix = now;

        // Unsafe directory mode and symlink substitution are rejected.
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o755)).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o700)).unwrap();
        let victim = dir.join("victim.json");
        fs::rename(&file, &victim).unwrap();
        symlink(&victim, &file).unwrap();
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "503 Service Unavailable");

        // Full route accepts an epoch timestamp when mtime/freshness/same-boot agree.
        fs::remove_file(&file).unwrap();
        fs::write(&file, SYSTEM.replace(STAMP, "1970-01-01T00:00:30Z")).unwrap();
        fs::set_permissions(&file, fs::Permissions::from_mode(0o600)).unwrap();
        fs::File::open(&file).unwrap()
            .set_modified(SystemTime::UNIX_EPOCH + Duration::from_secs(30)).unwrap();
        ctx.now_unix = 30;
        ctx.now_monotonic_ms = 30_000;
        assert_eq!(route_request_with_tools(&req, Some(&mut ctx)).code, "200 OK");
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn log_stream_cleaning_strips_ansi_and_bounds_lines() {
        let raw = b"\x1b[0m\x1b[32m[  0.004s INFO  catplay_c2a] Calling start()\x1b[0m\r\n\nbad\x01line\n";
        let stream = clean_log_stream(raw, false);
        assert_eq!(stream.lines, alloc::vec![
            String::from("[  0.004s INFO  catplay_c2a] Calling start()"),
            String::from("bad?line"),
        ]);
        let long = alloc::vec![b'x'; MAX_LOG_LINE_BYTES + 20];
        let stream = clean_log_stream(&long, false);
        assert!(stream.truncated);
        assert_eq!(stream.lines[0].len(), MAX_LOG_LINE_BYTES);
    }

    #[test]
    fn long_identification_information_line_is_kept_bounded() {
        let ids = (0..120)
            .map(|i| std::format!("{}", 20995 + i))
            .collect::<alloc::vec::Vec<_>>()
            .join(", ");
        let line = std::format!(
            "[  5.123s INFO  iap2] IdentificationInformation {{ messages_sent_by_accessory: [{}] }} end_marker",
            ids
        );
        assert!(line.len() > 512 && line.len() < MAX_LOG_LINE_BYTES);
        let stream = clean_log_stream(
            std::format!("{}\n", line).as_bytes(),
            false,
        );
        assert!(!stream.truncated);
        assert_eq!(stream.lines, alloc::vec![line]);
        assert!(stream.lines[0].ends_with("end_marker"));
    }

    #[test]
    fn dmesg_tail_keeps_newest_post_boot_usb_events() {
        let mut raw = String::from(
            "[    0.000000] Booting Linux\n[    1.970000] pivot_root\n",
        );
        for i in 0..400 {
            raw.push_str(&std::format!(
                "[    2.{:06}] early boot filler {:060}\n",
                i, i
            ));
        }
        raw.push_str(
            "[   12.345678] usb 1-1: new high-speed USB device number 2 using musb-hdrc\n",
        );
        raw.push_str(
            "[   18.900000] usb 1-1: USB disconnect, device number 2\n",
        );
        let stream = dmesg_stream_from_raw(raw.as_bytes(), DMESG_LOG_TAIL);
        assert!(stream.truncated);
        assert_eq!(stream.lines.last().map(String::as_str),
            Some("[   18.900000] usb 1-1: USB disconnect, device number 2"));
        assert!(stream.lines.iter().any(|line|
            line.contains("new high-speed USB device")));
        assert!(!stream.lines.iter().any(|line| line.contains("pivot_root")));
    }

    #[test]
    fn dmesg_live_usb_serial_number_is_redacted() {
        let mut raw = String::from(
            "[    0.000000] Booting Linux\n[    1.970000] pivot_root\n",
        );
        for i in 0..400 {
            raw.push_str(&std::format!(
                "[    2.{:06}] early boot filler {:060}\n",
                i, i
            ));
        }
        raw.push_str(
            "[   12.345678] usb 1-1: new high-speed USB device number 2 using musb-hdrc\n",
        );
        raw.push_str("[   12.400000] usb 1-1: Product: iPhone\n");
        raw.push_str("[   12.400001] usb 1-1: Manufacturer: Apple Inc.\n");
        raw.push_str("[   12.400002] usb 1-1: SerialNumber: 00008030-001234567890002E\n");
        let stream = dmesg_stream_from_raw(raw.as_bytes(), DMESG_LOG_TAIL);
        assert!(stream.truncated);
        assert!(stream.lines.iter().any(|line|
            line == "[   12.400002] usb 1-1: SerialNumber: <redacted>"));
        assert!(!stream.lines.iter().any(|line|
            line.contains("00008030-001234567890002E")));
        assert!(stream.lines.iter().any(|line|
            line == "[   12.400000] usb 1-1: Product: iPhone"));
        assert!(stream.lines.iter().any(|line|
            line == "[   12.400001] usb 1-1: Manufacturer: Apple Inc."));
    }

    #[test]
    fn total_log_export_stays_bounded_while_keeping_newest_lines() {
        let long = |tag: &str, n: usize| {
            std::format!("[  5.000s INFO] {} {}", tag, "x".repeat(n))
        };
        let catplay = LogStream {
            truncated: false,
            lines: (0..500).map(|i| long(&std::format!("c{i}"), 3000)).collect(),
        };
        let dmesg = LogStream {
            truncated: false,
            lines: (0..100).map(|i| long(&std::format!("d{i}"), 3000)).collect(),
        };
        let bytes = serialize_logs_bounded("2026-11-23T08:00:00Z", catplay, dmesg).unwrap();
        assert!(bytes.len() <= MAX_LOGS_BYTES);
        let doc: DiagnosticLogs = serde_json::from_slice(&bytes).unwrap();
        assert!(doc.catplay.truncated || doc.dmesg.truncated);
        assert!(doc.catplay.lines.last().is_some_and(|line| line.contains("c499")));
        assert!(doc.dmesg.lines.last().is_some_and(|line| line.contains("d99")));
    }

    #[test]
    fn log_stream_redacts_network_and_device_identifiers() {
        let raw = b"hostapd: bssid=aa:bb:cc:dd:ee:ff ssid=HomeNet ip=192.168.50.23\nbluetooth: device_name=\"Alice iPhone\" serial=ABC123\nplain 1.2.3.4 and 255.255.255.0 10.0.0.1:8080\n";
        let stream = clean_log_stream(raw, false);
        assert_eq!(stream.lines, alloc::vec![
            String::from("hostapd: bssid=<redacted> ssid=<redacted>"),
            String::from("bluetooth: device_name=\"<redacted>\" serial=<redacted>"),
            String::from("plain <ip> and <ip> <ip>:8080"),
        ]);
        // Unrelated keys with the same substring are not over-redacted.
        assert_eq!(redact_log_line("interface=wlan0 client_count=2"), "interface=wlan0 client_count=2");
        for (input, expected) in [
            ("AA:BB:CC:DD:EE:FF: connected", "<mac>: connected"),
            ("addr:AA:BB:CC:DD:EE:FF", "addr:<mac>"),
            ("dev_AA_BB_CC_DD_EE_FF", "dev_<mac>"),
            ("aa-bb-cc-dd-ee-ff", "<mac>"),
            ("\"ssid\":\"Home\"", "\"ssid\":\"<redacted>\""),
            ("ssid: Some(\"My Home\")", "ssid: Some(\"<redacted>\")"),
            ("device_name=Alice iPhone", "device_name=<redacted>"),
            ("alias=My Device", "alias=<redacted>"),
            ("address=10.0.0.1", "address=<redacted>"),
            ("host 192.168.50.23. end", "host <ip>. end"),
            ("usb 1-1: SerialNumber: 00008030-001234567890002E",
             "usb 1-1: SerialNumber: <redacted>"),
            ("usb 1-1: New USB device strings: Mfr=1, Product=2, SerialNumber=3",
             "usb 1-1: New USB device strings: Mfr=1, Product=2, SerialNumber=<redacted>"),
            ("serialnumber=ABC123", "serialnumber=<redacted>"),
            ("usb 1-1: Manufacturer: Apple Inc.", "usb 1-1: Manufacturer: Apple Inc."),
            ("usb 1-1: Product: iPhone", "usb 1-1: Product: iPhone"),
        ] {
            assert_eq!(redact_log_line(input), expected, "{input}");
        }
        // Redaction expansion is capped so one line cannot exceed the schema.
        let mut long = String::from("x");
        while long.len() < MAX_LOG_LINE_BYTES - 5 {
            long.push('x');
        }
        long.push_str(" ip=1");
        let stream = clean_log_stream(long.as_bytes(), false);
        assert!(stream.truncated);
        assert_eq!(stream.lines[0].len(), MAX_LOG_LINE_BYTES);
    }

    #[test]
    fn usb_serialnumber_with_spaces_and_punctuation_is_redacted_to_eol() {
        for (input, expected, secret) in [
            (
                "usb 1-1: SerialNumber: 00008030 0012-3456/7890! trailing",
                "usb 1-1: SerialNumber: <redacted>",
                "00008030",
            ),
            (
                "serialnumber=ABC 123,XYZ;next=value",
                "serialnumber=<redacted>",
                "ABC 123",
            ),
            (
                "serial=ABC 123,XYZ;next=value",
                "serial=<redacted>",
                "ABC 123",
            ),
            (
                "serial_number=ABC 123 trailing",
                "serial_number=<redacted>",
                "ABC 123",
            ),
        ] {
            assert_eq!(redact_log_line(input), expected, "{input}");
            assert!(!redact_log_line(input).contains(secret));
        }
    }

    #[test]
    fn log_tail_read_stops_at_window_when_file_grows_mid_read() {
        let base = std::env::temp_dir().join(format!(
            "catplay-log-grow-{}-{}",
            std::process::id(),
            read_boot_clock().unwrap().1
        ));
        fs::create_dir(&base).unwrap();
        let path = base.join("catplay.log");
        fs::write(&path, vec![b'a'; 100]).unwrap();
        let path_c = std::ffi::CString::new(path.to_str().unwrap()).unwrap();
        let fd = unsafe { libc::open(path_c.as_ptr(), libc::O_RDONLY | libc::O_CLOEXEC) };
        assert!(fd >= 0);
        let write_path = path.clone();
        let buf = read_tail_window(fd, 1024, || {
            let mut f = std::fs::OpenOptions::new().append(true).open(&write_path).unwrap();
            std::io::Write::write_all(&mut f, &vec![b'b'; 5000]).unwrap();
        }).unwrap();
        assert_eq!(buf.len(), 1024);
        unsafe { libc::close(fd) };
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn hostapd_channel_frequency_maps_declared_band_without_guessing() {
        assert_eq!(hostapd_channel_frequency(b"interface=wlan0\nchannel=44\nhw_mode=a\n"), (Some(44), Some(5220)));
        assert_eq!(hostapd_channel_frequency(b"channel=6\nhw_mode=g\n"), (Some(6), Some(2437)));
        assert_eq!(hostapd_channel_frequency(b"channel=14\nhw_mode=b\n"), (Some(14), Some(2484)));
        assert_eq!(hostapd_channel_frequency(b"channel=44\nhw_mode=g\n"), (Some(44), None));
        assert_eq!(hostapd_channel_frequency(b"channel=6\nhw_mode=a\n"), (Some(6), None));
        assert_eq!(hostapd_channel_frequency(b"channel=0\nhw_mode=a\n"), (None, None));
        assert_eq!(hostapd_channel_frequency(b"not utf8 \xff"), (None, None));
    }

    #[test]
    fn hostapd_status_parser_only_accepts_bounded_num_sta_counters() {
        assert_eq!(hostapd_client_count(b"state=ENABLED\nnum_sta[0]=2\n"), Some(2));
        assert_eq!(hostapd_client_count(b"state=ENABLED\nnum_sta=3\nnum_sta[0]=1\n"), Some(1));
        assert_eq!(hostapd_client_count(b"num_sta=0\n"), Some(0));
        assert_eq!(hostapd_client_count(b"num_sta[0]=65\n"), None);
        assert_eq!(hostapd_client_count(b"num_sta=65536\n"), None);
        assert_eq!(hostapd_client_count(b"state=ENABLED\n"), None);
        assert_eq!(hostapd_client_count(b"num_sta[0]=-1\n"), None);
        assert_eq!(hostapd_client_count(b"num_sta[0]=not-a-number\n"), None);
        assert_eq!(hostapd_client_count(b""), None);
        assert_eq!(hostapd_client_count(&alloc::vec![b'x'; MAX_HOSTAPD_REPLY + 1]), None);
    }

    #[test]
    fn hostapd_status_query_reads_reply_and_fails_closed_without_server() {
        let base = std::env::temp_dir().join(format!(
            "catplay-hd-ctrl-{}-{}",
            std::process::id(),
            read_boot_clock().unwrap().1
        ));
        std::fs::create_dir(&base).unwrap();
        let server_path = base.join("wlan0");
        let server = unsafe { libc::socket(libc::AF_UNIX, libc::SOCK_DGRAM | libc::SOCK_CLOEXEC, 0) };
        assert!(server >= 0);
        let mut addr: libc::sockaddr_un = unsafe { core::mem::zeroed() };
        addr.sun_family = libc::AF_UNIX as libc::sa_family_t;
        let path_bytes = server_path.to_str().unwrap().as_bytes();
        for (i, byte) in path_bytes.iter().enumerate() {
            addr.sun_path[i] = *byte as libc::c_char;
        }
        let len = (core::mem::size_of::<libc::sa_family_t>() + path_bytes.len() + 1) as libc::socklen_t;
        assert_eq!(unsafe { libc::bind(server, &addr as *const _ as *const libc::sockaddr, len) }, 0);

        let server_path_str = server_path.to_str().unwrap().to_string();
        let handle = std::thread::spawn(move || {
            let mut buf = [0u8; 64];
            let mut from: libc::sockaddr_un = unsafe { core::mem::zeroed() };
            let mut from_len = core::mem::size_of::<libc::sockaddr_un>() as libc::socklen_t;
            let n = unsafe {
                libc::recvfrom(server, buf.as_mut_ptr().cast(), buf.len(), 0,
                    &mut from as *mut _ as *mut libc::sockaddr, &mut from_len)
            };
            assert_eq!(&buf[..n as usize], b"STATUS\n");
            let reply = b"state=ENABLED\nnum_sta[0]=4\n";
            let sent = unsafe {
                libc::sendto(server, reply.as_ptr().cast(), reply.len(), 0,
                    &from as *const _ as *const libc::sockaddr, from_len)
            };
            assert_eq!(sent, reply.len() as libc::ssize_t);
            unsafe { libc::close(server) };
        });
        let raw = hostapd_status_query(&server_path_str, 1000).unwrap();
        assert_eq!(hostapd_client_count(&raw), Some(4));
        handle.join().unwrap();
        std::fs::remove_file(&server_path).unwrap();
        // A missing server or a reply timeout is a query error, not a panic.
        assert!(hostapd_status_query(&format!("{}/missing", base.to_str().unwrap()), 20).is_err());
        std::fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn health_host_producer_only_maps_bounded_sysfs_evidence() {
        let temp = Some(48_500);
        let doc: Health = decode(
            &health_from_host_parts(100, 50_000, temp, Some(b"active\n"), Some(b"0x20\n"), Some(3)).unwrap()
        ).unwrap();
        assert_eq!(doc.sampled_at, utc_sample(100).unwrap());
        assert_eq!(doc.uptime_seconds, Some(50));
        assert_eq!(doc.soc_temp_mc, Some(48_500));
        assert_eq!(doc.watchdog, "armed");
        assert_eq!(doc.last_boot_reason, "watchdog");
        assert_eq!(doc.service_restarts, Some(3));
        assert!(doc.brownouts.is_none());

        let inactive: Health = decode(
            &health_from_host_parts(100, 50_000, None, Some(b"inactive\n"), Some(b"32"), Some(0)).unwrap()
        ).unwrap();
        assert_eq!(inactive.watchdog, "not_armed");
        assert_eq!(inactive.last_boot_reason, "watchdog");

        for (state, reason) in [
            (Some(&b"garbage\n"[..]), Some(&b"0x00\n"[..])),
            (None, None),
            (Some(&b"unhealthy\n"[..]), Some(&b"0x80\n"[..])),
        ] {
            let doc: Health =
                decode(&health_from_host_parts(100, 50_000, None, state, reason, None).unwrap()).unwrap();
            assert_eq!(doc.watchdog, "unknown");
            assert_eq!(doc.last_boot_reason, "unknown");
            assert!(doc.soc_temp_mc.is_none());
        }
        assert_eq!(thermal_mc_from_sysfs(b"48500\n"), Some(48_500));
        assert_eq!(thermal_mc_from_sysfs(b"-40000\n"), Some(-40_000));
        for bad in [&b""[..], b"nan", b"150001", b"-40001", b"999999999999"] {
            assert_eq!(thermal_mc_from_sysfs(bad), None, "{bad:?}");
        }
    }

    #[test]
    fn recovery_fallback_available_only_from_validated_fallback_slot() {
        let mtd = b"dev:    size   erasesize  name\n\
mtd3: 01000000 00020000 \"fit_a\"\n\
mtd4: 01000000 00020000 \"fit_b\"\n";
        assert_eq!(parse_mtd_slot(mtd, b"fit_a"), Some((3, 0x0100_0000)));
        assert_eq!(parse_mtd_slot(mtd, b"fit_b"), Some((4, 0x0100_0000)));
        assert_eq!(parse_mtd_slot(mtd, b"fit"), None);
        assert_eq!(parse_mtd_slot(b"mtd3: 01000000 00020000 \"fit_b\"\nmtd5: 01000000 00020000 \"fit_b\"\n", b"fit_b"), None);
        assert_eq!(parse_mtd_slot(b"mtd3: 1000000 00020000 \"fit_b\"\n", b"fit_b"), None);
        assert_eq!(parse_mtd_slot(b"mtdx: 01000000 00020000 \"fit_b\"\n", b"fit_b"), None);

        let run = |mtd: &[u8], cmdline: &[u8], answer: Option<bool>| {
            let mut asked = None;
            let raw = recovery_with_fallback_check(String::from(STAMP), true, Some(mtd), Some(cmdline),
                |n, size| { asked = Some((n, size)); answer });
            (raw.map(|r| decode::<Recovery>(&r).unwrap()), asked)
        };
        let normal_a = &b"c2a.boot_slot=fit_a c2a.boot_fallback=0"[..];
        // Only the non-running slot is checked, and its verdict is reported.
        for (answer, want) in [(Some(true), Some(true)), (Some(false), Some(false)), (None, None)] {
            let (doc, asked) = run(mtd, normal_a, answer);
            let doc = doc.unwrap();
            assert_eq!(asked, Some((4, 0x0100_0000)));
            assert_eq!((doc.fallback_slot.as_str(), doc.fallback_available), ("b", want));
            assert!(recovery_valid(&doc));
        }
        let (doc, asked) = run(mtd, b"c2a.boot_slot=fit_b c2a.boot_fallback=1", Some(true));
        assert_eq!(asked, Some((3, 0x0100_0000)));
        assert_eq!(doc.unwrap().fallback_available, Some(true));
        // Unknown active slot, missing or duplicate fallback partition: the
        // checker is never asked and the value stays null.
        let (doc, asked) = run(mtd, b"console=ttyS0", Some(true));
        assert_eq!((asked, doc.unwrap().fallback_available), (None, None));
        let only_a = b"mtd3: 01000000 00020000 \"fit_a\"\n";
        let (doc, asked) = run(only_a, normal_a, Some(true));
        let doc = doc.unwrap();
        assert_eq!((asked, doc.fallback_slot.as_str(), doc.fallback_available), (None, "none", None));
        let dup = b"mtd3: 01000000 00020000 \"fit_a\"\nmtd4: 01000000 00020000 \"fit_b\"\nmtd5: 01000000 00020000 \"fit_b\"\n";
        let (doc, asked) = run(dup, normal_a, Some(true));
        assert_eq!((asked, doc.unwrap().fallback_available), (None, None));
    }

    #[test]
    fn recovery_producer_only_asserts_observed_boot_medium() {
        let mtd_both = b"dev:    size   erasesize  name\n\
mtd0: 01000000 00020000 \"fit_a\"\n\
mtd1: 01000000 00020000 \"fit_b\"\n";
        let mtd_a = b"dev:    size   erasesize  name\n\
mtd0: 01000000 00020000 \"fit_a\"\n";
        let mtd_b = b"dev:    size   erasesize  name\n\
mtd0: 01000000 00020000 \"fit_b\"\n";
        let mtd_fake = b"mtd0: 01000000 00020000 \"fit_a_extra\"\n\
mtd1: 01000000 00020000 \"other\"\n";
        assert_eq!(parse_mtd_fit_slots(mtd_both), (true, true));
        assert_eq!(parse_mtd_fit_slots(mtd_a), (true, false));
        assert_eq!(parse_mtd_fit_slots(mtd_b), (false, true));
        assert_eq!(parse_mtd_fit_slots(mtd_fake), (false, false));
        assert_eq!(parse_mtd_fit_slots(b"mtd0: 1 2 fit_a\n"), (false, false));
        assert_eq!(parse_mtd_fit_slots(b"mtd0: 1 2 \"fit_a\" junk\n"), (false, false));
        assert_eq!(parse_mtd_fit_slots(b"mtd: 1 2 \"fit_a\"\n"), (false, false));
        assert_eq!(parse_mtd_fit_slots(b"mtdX: 1 2 \"fit_a\"\n"), (false, false));

        assert_eq!(
            parse_cmdline_boot_evidence(b"console=ttyS0 c2a.boot_slot=fit_a c2a.boot_fallback=0 quiet"),
            (Some("a"), Some(false))
        );
        assert_eq!(
            parse_cmdline_boot_evidence(b"c2a.boot_slot=fit_b c2a.boot_fallback=1"),
            (Some("b"), Some(true))
        );
        assert_eq!(parse_cmdline_boot_evidence(b"console=ttyS0"), (None, None));
        assert_eq!(
            parse_cmdline_boot_evidence(b"c2a.boot_slot=fit_a c2a.boot_fallback=1"),
            (None, None)
        );
        assert_eq!(
            parse_cmdline_boot_evidence(b"c2a.boot_slot=fit_b c2a.boot_fallback=0"),
            (None, None)
        );
        assert_eq!(
            parse_cmdline_boot_evidence(b"c2a.boot_slot=fit_a c2a.boot_slot=fit_b c2a.boot_fallback=0"),
            (None, None)
        );
        assert_eq!(
            parse_cmdline_boot_evidence(b"c2a.boot_slot=fit_a c2a.boot_fallback=0 c2a.boot_fallback=1"),
            (None, None)
        );
        assert_eq!(
            parse_cmdline_boot_evidence(b"c2a.boot_slot=fit_c c2a.boot_fallback=0"),
            (None, None)
        );
        assert_eq!(
            parse_cmdline_boot_evidence(b"c2a.boot_slot=fit_a c2a.boot_fallback=maybe"),
            (None, None)
        );
        assert_eq!(parse_cmdline_boot_evidence(b"c2a.boot_slot=fit_c"), (None, None));
        assert_eq!(parse_cmdline_boot_evidence(b"c2a.boot_fallback=yes"), (None, None));
        assert_eq!(parse_cmdline_boot_evidence(&[0xff, 0xfe]), (None, None));
        assert_eq!(parse_cmdline_image_integrity(b"console=ttyS0 c2a.image_integrity=verified"), Some("verified"));
        assert_eq!(parse_cmdline_image_integrity(b"console=ttyS0"), None);
        assert_eq!(parse_cmdline_image_integrity(b"c2a.image_integrity=failed"), None);
        assert_eq!(parse_cmdline_image_integrity(b"c2a.image_integrity=verified c2a.image_integrity=verified"), None);
        assert_eq!(parse_build_info(Some(b"rootfs_version=erofs-2026.12.30\nbuild_id=catplay-2026.12.30\n")),
            (Some(String::from("erofs-2026.12.30")), Some(String::from("catplay-2026.12.30"))));
        assert_eq!(parse_build_info(Some(b"rootfs_version=bad/name\n")), (None, None));

        let decode_doc = |raw: Vec<u8>| -> Recovery { decode(&raw).unwrap() };
        let doc = decode_doc(
            recovery_from_evidence(
                String::from(STAMP),
                true,
                Some(mtd_both),
                Some(b"console=ttyS0 c2a.boot_slot=fit_a c2a.boot_fallback=0"),
            )
            .unwrap(),
        );
        assert_eq!(doc.boot_medium, "nand");
        assert_eq!(doc.active_slot, "a");
        assert_eq!(doc.fallback_slot, "b");
        assert_eq!(doc.fallback_available, None);
        assert_eq!(doc.image_integrity, "unknown");
        assert_eq!(doc.recovery_tested, "unknown");
        assert_eq!(doc.last_boot, "normal");
        assert!(recovery_valid(&doc));

        let doc = decode_doc(
            recovery_from_evidence(
                String::from(STAMP),
                true,
                Some(mtd_both),
                Some(b"c2a.boot_slot=fit_b c2a.boot_fallback=1"),
            )
            .unwrap(),
        );
        assert_eq!(doc.active_slot, "b");
        assert_eq!(doc.fallback_slot, "a");
        assert_eq!(doc.fallback_available, None);
        assert_eq!(doc.recovery_tested, "observed");
        assert_eq!(doc.last_boot, "fallback");

        let doc = decode_doc(
            recovery_from_evidence(
                String::from(STAMP),
                true,
                Some(mtd_both),
                Some(b"c2a.boot_slot=fit_a c2a.boot_fallback=0 c2a.image_integrity=verified"),
            )
            .unwrap(),
        );
        assert_eq!(doc.image_integrity, "verified");
        let doc = decode_doc(
            recovery_from_evidence(
                String::from(STAMP),
                true,
                Some(mtd_both),
                Some(b"c2a.boot_slot=fit_a c2a.boot_fallback=0 c2a.image_integrity=failed"),
            )
            .unwrap(),
        );
        assert_eq!(doc.image_integrity, "unknown");
        let doc = decode_doc(
            recovery_from_evidence(String::from(STAMP), true, Some(mtd_both), None).unwrap(),
        );
        assert_eq!(doc.boot_medium, "nand");
        assert_eq!(doc.active_slot, "unknown");
        assert_eq!(doc.fallback_slot, "unknown");
        assert_eq!(doc.fallback_available, None);
        assert_eq!(doc.recovery_tested, "unknown");
        assert_eq!(doc.last_boot, "unknown");

        let doc = decode_doc(
            recovery_from_evidence(
                String::from(STAMP),
                true,
                Some(mtd_a),
                Some(b"c2a.boot_slot=fit_a c2a.boot_fallback=0"),
            )
            .unwrap(),
        );
        assert_eq!(doc.active_slot, "a");
        assert_eq!(doc.fallback_slot, "none");
        assert_eq!(doc.fallback_available, None);
        assert_eq!(doc.recovery_tested, "unknown");

        let doc = decode_doc(
            recovery_from_evidence(
                String::from(STAMP),
                true,
                Some(mtd_b),
                Some(b"c2a.boot_slot=fit_b c2a.boot_fallback=1"),
            )
            .unwrap(),
        );
        assert_eq!(doc.active_slot, "b");
        assert_eq!(doc.fallback_slot, "none");
        assert_eq!(doc.fallback_available, None);
        assert_eq!(doc.recovery_tested, "observed");

        let doc = decode_doc(
            recovery_from_evidence(
                String::from(STAMP),
                true,
                Some(mtd_both),
                Some(b"c2a.boot_fallback=1"),
            )
            .unwrap(),
        );
        assert_eq!(doc.active_slot, "unknown");
        assert_eq!(doc.fallback_slot, "unknown");
        assert_eq!(doc.fallback_available, None);
        assert_eq!(doc.recovery_tested, "observed");
        assert_eq!(doc.last_boot, "fallback");

        let doc = decode_doc(
            recovery_from_evidence(
                String::from(STAMP),
                true,
                Some(mtd_both),
                Some(b"c2a.boot_slot=fit_a c2a.boot_fallback=1"),
            )
            .unwrap(),
        );
        assert_eq!(doc.active_slot, "unknown");
        assert_eq!(doc.last_boot, "unknown");
        assert_eq!(doc.recovery_tested, "unknown");

        assert!(recovery_from_evidence(String::from(STAMP), false, Some(mtd_both), None).is_err());
        assert!(recovery_from_evidence(String::from(STAMP), true, None, None).is_err());
        assert!(recovery_from_evidence(String::from(STAMP), true, Some(mtd_fake), None).is_err());
    }

    #[test]
    fn live_wifi_carries_measured_disconnects_or_null() {
        // The test host has no AP wlan0/hostapd, so this is the AP-down branch:
        // disconnects come only from the server-owned monitor, tx_retries is null.
        if read_bounded_regular(c"/sys/class/net/wlan0/operstate", 32).is_ok() { return; }
        let mut ctx = context();
        ctx.platform_radio = Some(crate::Radio::AIC8800D80);
        ctx.wifi_disconnects = Some(3);
        let doc = String::from_utf8(wifi_from_host(&ctx).unwrap()).unwrap();
        assert!(doc.contains("\"disconnects\":3"), "{doc}");
        assert!(doc.contains("\"tx_retries\":null"), "{doc}");
        ctx.wifi_disconnects = None;
        let doc = String::from_utf8(wifi_from_host(&ctx).unwrap()).unwrap();
        assert!(doc.contains("\"disconnects\":null"), "{doc}");
    }
}
