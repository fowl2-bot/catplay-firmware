//! Fixed-path, fail-closed CatPlay status-v1 snapshot consumer.
//!
//! This code performs no network operations.  The producer is separate and
//! currently opt-in.  Never confuse a successful host test with verified
//! target `/run` tmpfs mounts, runtime UID access, monotonic clock health,
//! or a production firmware release.

extern crate alloc;
use alloc::{string::String, vec::Vec};
use core::{ffi::CStr, mem::MaybeUninit};
use serde::{Deserialize, Deserializer};
use time::{OffsetDateTime, format_description::well_known::Rfc3339};

const LIMIT: usize = 16 * 1024;
const MAX_AGE: i64 = 60;
const FUTURE: i64 = 5;

struct Fd(libc::c_int);
impl Drop for Fd {
    fn drop(&mut self) {
        unsafe { libc::close(self.0) };
    }
}

// Track absent versus explicit null in a single typed serde pass. Avoid
// building a second dynamic JSON Value tree and its numerous allocations.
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

#[derive(Debug, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Availability {
    Available,
    Unavailable,
    Unknown,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Link {
    Unknown,
    Unavailable,
    Disconnected,
    Connecting,
    Paired,
    Connected,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Display {
    Unknown,
    Unsupported,
    Inactive,
    Offered,
    Negotiated,
    Active,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Origin {
    Engine,
    Firmware,
    Usb,
    Phone,
    Bluetooth,
    Wifi,
    Display,
    Platform,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Source {
    availability: Availability,
    #[serde(default)]
    last_transition_at: RequiredNullable<String>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Revisions {
    #[serde(default)]
    engine: RequiredNullable<String>,
    #[serde(default)]
    firmware: RequiredNullable<String>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Links {
    car_usb: Link,
    phone_session: Link,
    bluetooth: Link,
    wifi: Link,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Dimensions {
    #[serde(default)]
    width_px: RequiredNullable<u32>,
    #[serde(default)]
    height_px: RequiredNullable<u32>,
    #[serde(default)]
    max_fps: RequiredNullable<u32>,
    #[serde(default)]
    dpi: RequiredNullable<u32>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Displays {
    main: Display,
    alternate: Display,
    negotiated: Dimensions,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Platform {
    #[serde(default)]
    board_id: RequiredNullable<String>,
    #[serde(default)]
    soc: RequiredNullable<String>,
    #[serde(default)]
    radio: RequiredNullable<String>,
    #[serde(default)]
    ram_bytes: RequiredNullable<u64>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Acceptance {
    #[serde(default)]
    target_artifacts_verified: RequiredNullable<bool>,
    #[serde(default)]
    root_medium_verified: RequiredNullable<bool>,
    #[serde(default)]
    recovery_verified: RequiredNullable<bool>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct LastError {
    #[serde(default)]
    code: RequiredNullable<String>,
    #[serde(default)]
    origin: RequiredNullable<Origin>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct Document {
    schema_version: u8,
    captured_at: String,
    source: Source,
    revisions: Revisions,
    links: Links,
    displays: Displays,
    platform: Platform,
    acceptance: Acceptance,
    last_error: LastError,
}

fn timestamp(value: &str) -> Result<i64, ()> {
    if value.len() > 35 || value.is_empty() || !value.is_ascii() {
        return Err(());
    }
    OffsetDateTime::parse(value, &Rfc3339)
        .map(|stamp| stamp.unix_timestamp())
        .map_err(|_| ())
}

fn identifier(value: &str) -> bool {
    let bytes = value.as_bytes();
    (1..=64).contains(&bytes.len())
        && bytes[0].is_ascii_alphanumeric()
        && bytes
            .iter()
            .skip(1)
            .all(|&b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
}

fn bounded_option<T>(value: &RequiredNullable<T>, check: impl Fn(&T) -> bool) -> bool {
    value.value.as_ref().is_none_or(check)
}

fn dimension(value: &RequiredNullable<u32>, max: u32) -> bool {
    bounded_option(value, |&x| (1..=max).contains(&x))
}

/// Validate exact schema-v1: serde struct denies duplicate/unknown properties,
/// and no strings from the producer are ever interpreted as filesystem paths.
/// The snapshot time is *producer observation time*, not HTTP read time.
fn validated_document(raw: &[u8], now: i64) -> Result<Document, ()> {
    if raw.is_empty() || raw.len() > LIMIT {
        return Err(());
    }
    let doc: Document = serde_json::from_slice(raw).map_err(|_| ())?;
    // Serde's default marker only applies when the property is absent. JSON
    // `null` invokes the actual custom deserializer and sets present=true.
    if !doc.source.last_transition_at.present
        || !doc.revisions.engine.present
        || !doc.revisions.firmware.present
        || !doc.displays.negotiated.width_px.present
        || !doc.displays.negotiated.height_px.present
        || !doc.displays.negotiated.max_fps.present
        || !doc.displays.negotiated.dpi.present
        || !doc.platform.board_id.present
        || !doc.platform.soc.present
        || !doc.platform.radio.present
        || !doc.platform.ram_bytes.present
        || !doc.acceptance.target_artifacts_verified.present
        || !doc.acceptance.root_medium_verified.present
        || !doc.acceptance.recovery_verified.present
        || !doc.last_error.code.present
        || !doc.last_error.origin.present
    {
        return Err(());
    }
    if doc.schema_version != 1 {
        return Err(());
    }
    let age = now.checked_sub(timestamp(&doc.captured_at)?).ok_or(())?;
    if !(-FUTURE..=MAX_AGE).contains(&age) {
        return Err(());
    }
    if let Some(last) = doc.source.last_transition_at.value.as_ref() {
        if timestamp(last)? > now.saturating_add(FUTURE) {
            return Err(());
        }
    }
    for id in [
        doc.revisions.engine.value.as_ref(),
        doc.revisions.firmware.value.as_ref(),
        doc.platform.board_id.value.as_ref(),
        doc.platform.soc.value.as_ref(),
        doc.platform.radio.value.as_ref(),
    ] {
        if id.is_some_and(|v| !identifier(v)) {
            return Err(());
        }
    }
    if !dimension(&doc.displays.negotiated.width_px, 16_384)
        || !dimension(&doc.displays.negotiated.height_px, 16_384)
        || !dimension(&doc.displays.negotiated.max_fps, 240)
        || !dimension(&doc.displays.negotiated.dpi, 2_000)
        || !bounded_option(&doc.platform.ram_bytes, |&x| {
            (1..=1_099_511_627_776).contains(&x)
        })
    {
        return Err(());
    }
    if let Some(code) = doc.last_error.code.value.as_ref() {
        let bytes = code.as_bytes();
        if !(1..=32).contains(&bytes.len())
            || !bytes[0].is_ascii_uppercase()
            || bytes[1..]
                .iter()
                .any(|b| !b.is_ascii_uppercase() && !b.is_ascii_digit() && *b != b'_')
        {
            return Err(());
        }
    }
    // Enum, boolean and nullable types above are checked during deserialization.
    let _ = (
        &doc.source.availability,
        &doc.links,
        &doc.displays.main,
        &doc.displays.alternate,
        &doc.acceptance,
        &doc.last_error.origin,
    );
    Ok(doc)
}

pub(super) fn validate(raw: &[u8], now: i64) -> Result<(), ()> {
    validated_document(raw, now).map(drop)
}

/// Project only the validated current-session observation, never pairing
/// history or identifiers. The timestamp belongs to the producer.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum PhoneSessionObservation {
    Unknown,
    Disconnected,
    Connecting,
    Connected,
}

pub(super) fn phone_session_observation(raw: &[u8], now: i64)
    -> Result<(String, PhoneSessionObservation), ()>
{
    let doc = validated_document(raw, now)?;
    let session = if matches!(doc.source.availability, Availability::Available) {
        match doc.links.phone_session {
            Link::Disconnected => PhoneSessionObservation::Disconnected,
            Link::Connecting => PhoneSessionObservation::Connecting,
            Link::Connected => PhoneSessionObservation::Connected,
            _ => PhoneSessionObservation::Unknown,
        }
    } else {
        PhoneSessionObservation::Unknown
    };
    Ok((doc.captured_at, session))
}

fn stat(fd: libc::c_int) -> Result<libc::stat, ()> {
    let mut result = MaybeUninit::<libc::stat>::uninit();
    if unsafe { libc::fstat(fd, result.as_mut_ptr()) } != 0 {
        return Err(());
    }
    Ok(unsafe { result.assume_init() })
}

/// Reads an already-present private directory and its fixed snapshot filename.
/// The owner UID is root in production.  Test-only callers may supply their
/// test user's UID and a private temporary directory, without a listener.
fn read_from(dir: &CStr, uid: libc::uid_t, now: i64) -> Result<Vec<u8>, ()> {
    let parent = Fd(unsafe {
        libc::open(
            dir.as_ptr(),
            libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC,
        )
    });
    if parent.0 < 0 {
        return Err(());
    }
    let parent_st = stat(parent.0)?;
    if parent_st.st_uid != uid
        || parent_st.st_mode & libc::S_IFMT != libc::S_IFDIR
        || parent_st.st_mode & 0o077 != 0
    {
        return Err(());
    }

    let fd = Fd(unsafe {
        libc::openat(
            parent.0,
            c"status-v1.json".as_ptr(),
            libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_CLOEXEC | libc::O_NONBLOCK,
        )
    });
    if fd.0 < 0 {
        return Err(());
    }
    let before = stat(fd.0)?;
    if before.st_uid != uid
        || before.st_mode & libc::S_IFMT != libc::S_IFREG
        || before.st_mode & 0o177 != 0
        || !(1..=LIMIT as i64).contains(&before.st_size)
        || !(-FUTURE..=MAX_AGE).contains(&now.checked_sub(i64::from(before.st_mtime)).ok_or(())?)
    {
        return Err(());
    }

    let mut raw = alloc::vec![0u8; before.st_size as usize];
    let mut done = 0;
    while done < raw.len() {
        let n = unsafe { libc::read(fd.0, raw[done..].as_mut_ptr().cast(), raw.len() - done) };
        if n <= 0 {
            return Err(());
        }
        done += n as usize;
    }
    // A malicious in-place writer must not silently change the file we read.
    // Proper producers perform same-directory atomic rename instead.
    let after = stat(fd.0)?;
    if after.st_ino != before.st_ino
        || after.st_size != before.st_size
        || after.st_mtime != before.st_mtime
    {
        return Err(());
    }
    validate(&raw, now)?;
    Ok(raw)
}

/// Invoked only by an explicit, manually started firmware WebServer.
/// Any missing mount, wrong UID, malformed or stale snapshot returns `Err(())`.
pub(super) fn read_status() -> Result<Vec<u8>, ()> {
    let now = unsafe { libc::time(core::ptr::null_mut()) };
    if now < 0 {
        return Err(());
    }
    read_from(c"/run/catplay", 0, now as i64)
}

#[cfg(test)]
mod tests {
    use super::*;
    const DOC: &str = r#"{"schema_version":1,"captured_at":"2026-11-23T00:00:00Z","source":{"availability":"available","last_transition_at":null},"revisions":{"engine":"v851se","firmware":null},"links":{"car_usb":"connected","phone_session":"unknown","bluetooth":"unknown","wifi":"unknown"},"displays":{"main":"unknown","alternate":"unsupported","negotiated":{"width_px":null,"height_px":null,"max_fps":null,"dpi":null}},"platform":{"board_id":"v851se","soc":"Allwinner-V851S","radio":null,"ram_bytes":67108864},"acceptance":{"target_artifacts_verified":true,"root_medium_verified":false,"recovery_verified":null},"last_error":{"code":null,"origin":null}}"#;

    fn now() -> i64 {
        timestamp("2026-11-23T00:00:00Z").unwrap()
    }

    #[test]
    fn validates_exact_status_v1() {
        assert!(validate(DOC.as_bytes(), now()).is_ok());
    }

    #[test]
    fn projects_only_validated_current_phone_session() {
        let connected = DOC.replace("\"phone_session\":\"unknown\"", "\"phone_session\":\"connected\"");
        let (stamp, state) = phone_session_observation(connected.as_bytes(), now()).unwrap();
        assert_eq!(stamp, "2026-11-23T00:00:00Z");
        assert_eq!(state, PhoneSessionObservation::Connected);
        let unavailable = connected.replace("\"availability\":\"available\"", "\"availability\":\"unavailable\"");
        assert_eq!(
            phone_session_observation(unavailable.as_bytes(), now()).unwrap().1,
            PhoneSessionObservation::Unknown
        );
        assert!(phone_session_observation(connected.as_bytes(), now() + 61).is_err());
        let malformed = connected.replace("\"origin\":null", "\"origin\":null,\"origin\":null");
        assert!(phone_session_observation(malformed.as_bytes(), now()).is_err());
    }

    #[test]
    fn rejects_duplicate_unknown_and_unredacted_values() {
        assert!(
            validate(
                DOC.replace(
                    "\"schema_version\":1",
                    "\"schema_version\":1,\"schema_version\":1"
                )
                .as_bytes(),
                now()
            )
            .is_err()
        );
        assert!(
            validate(
                DOC.replace(
                    "\"wifi\":\"unknown\"",
                    "\"wifi\":\"unknown\",\"wifi_psk\":\"secret\""
                )
                .as_bytes(),
                now()
            )
            .is_err()
        );
        assert!(
            validate(
                DOC.replace("\"ram_bytes\":67108864", "\"ram_bytes\":true")
                    .as_bytes(),
                now()
            )
            .is_err()
        );
        assert!(
            validate(
                DOC.replace("\"board_id\":\"v851se\"", "\"board_id\":\"has space\"")
                    .as_bytes(),
                now()
            )
            .is_err()
        );
    }

    #[test]
    fn duplicate_nested_key_still_rejected_in_single_typed_pass() {
        let mutated = DOC.replace(
            "\"wifi\":\"unknown\"",
            "\"wifi\":\"unknown\",\"wifi\":\"connected\"",
        );
        assert_ne!(mutated, DOC);
        assert!(validate(mutated.as_bytes(), now()).is_err());
    }

    #[test]
    fn rejects_stale_future_bad_time_and_oversize() {
        assert!(validate(DOC.as_bytes(), now() + 61).is_err());
        assert!(validate(DOC.as_bytes(), now() - 6).is_err());
        assert!(validate(DOC.as_bytes(), now() + 60).is_ok());
        assert!(
            validate(
                DOC.replace("2026-11-23T00:00:00Z", "2026-13-23T00:00:00Z")
                    .as_bytes(),
                now()
            )
            .is_err()
        );
        assert!(validate(&alloc::vec![b' '; LIMIT + 1], now()).is_err());
    }

    #[test]
    fn requires_nullable_fields_even_if_null() {
        // All sixteen required nullable fields, including first, middle and
        // final object members, must differ from explicit JSON null.
        for missing in [
            ",\"last_transition_at\":null",
            "\"engine\":\"v851se\",",
            ",\"firmware\":null",
            "\"width_px\":null,",
            ",\"height_px\":null",
            ",\"max_fps\":null",
            ",\"dpi\":null",
            "\"board_id\":\"v851se\",",
            ",\"soc\":\"Allwinner-V851S\"",
            ",\"radio\":null",
            ",\"ram_bytes\":67108864",
            "\"target_artifacts_verified\":true,",
            ",\"root_medium_verified\":false",
            ",\"recovery_verified\":null",
            "\"code\":null,",
            ",\"origin\":null",
        ] {
            let mutated = DOC.replace(missing, "");
            assert_ne!(mutated, DOC, "test fixture did not remove {missing}");
            assert!(
                validate(mutated.as_bytes(), now()).is_err(),
                "accepted absent {missing}"
            );
        }
    }

    #[test]
    fn real_private_file_reader_rejects_unsafe_modes_links_and_staleness() {
        use std::os::unix::{
            ffi::OsStrExt,
            fs::{PermissionsExt, symlink},
        };
        use std::sync::atomic::{AtomicU64, Ordering};
        use std::{ffi::CString, fs};
        static SEQUENCE: AtomicU64 = AtomicU64::new(0);
        let root = std::env::temp_dir().join(format!(
            "issue84-rust-status-{}-{}",
            std::process::id(),
            SEQUENCE.fetch_add(1, Ordering::Relaxed)
        ));
        let parent = root.join("catplay");
        fs::create_dir_all(&parent).unwrap();
        fs::set_permissions(&parent, fs::Permissions::from_mode(0o700)).unwrap();
        let path = parent.join("status-v1.json");
        fs::write(&path, DOC).unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        let cparent = CString::new(parent.as_os_str().as_bytes()).unwrap();
        let cpath = CString::new(path.as_os_str().as_bytes()).unwrap();
        let clock = libc::timespec {
            tv_sec: now(),
            tv_nsec: 0,
        };
        let times = [clock, clock];
        assert_eq!(
            unsafe { libc::utimensat(libc::AT_FDCWD, cpath.as_ptr(), times.as_ptr(), 0) },
            0
        );
        let uid = unsafe { libc::geteuid() };
        assert_eq!(read_from(&cparent, uid, now()).unwrap(), DOC.as_bytes());
        assert!(read_from(&cparent, uid.wrapping_add(1), now()).is_err());

        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
        assert!(read_from(&cparent, uid, now()).is_err());
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        fs::set_permissions(&parent, fs::Permissions::from_mode(0o755)).unwrap();
        assert!(read_from(&cparent, uid, now()).is_err());
        fs::set_permissions(&parent, fs::Permissions::from_mode(0o700)).unwrap();

        let saved = parent.join("saved.json");
        fs::rename(&path, &saved).unwrap();
        symlink(&saved, &path).unwrap();
        assert!(read_from(&cparent, uid, now()).is_err());
        fs::remove_file(&path).unwrap();
        fs::rename(&saved, &path).unwrap();
        assert_eq!(read_from(&cparent, uid, now()).unwrap(), DOC.as_bytes());

        let tmp = parent.join("status-v1.json.tmp");
        fs::write(&tmp, b"{").unwrap();
        assert_eq!(read_from(&cparent, uid, now()).unwrap(), DOC.as_bytes());
        fs::write(&tmp, DOC).unwrap();
        fs::set_permissions(&tmp, fs::Permissions::from_mode(0o600)).unwrap();
        let ctmp = CString::new(tmp.as_os_str().as_bytes()).unwrap();
        assert_eq!(
            unsafe { libc::utimensat(libc::AT_FDCWD, ctmp.as_ptr(), times.as_ptr(), 0) },
            0
        );
        fs::rename(&tmp, &path).unwrap();
        assert_eq!(read_from(&cparent, uid, now()).unwrap(), DOC.as_bytes());
        assert!(read_from(&cparent, uid, now() + 61).is_err());
        fs::remove_dir_all(&root).unwrap();
    }
}
