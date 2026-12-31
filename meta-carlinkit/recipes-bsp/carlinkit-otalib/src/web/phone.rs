//! Phone control IPC and device name routes (#1125), the web side of the
//! receiver's file contract (#1122, `phone_control.rs` and `device_settings.rs`
//! in catplay_carplay). Nothing here talks to a radio or a service.
//!
//! - `GET  /api/v1/phones/control`: parsed `phone_control_status.txt`.
//! - `POST /api/v1/phones/control`: JSON `{"id","command","macs"}`, written to
//!   `phone_control.txt`. `202` means queued; poll the GET for the outcome. The
//!   receiver ignores an id it has already handled. `allow_quick_actions=false`
//!   denies the POST (see `WebServer::route_phone`), not the GET.
//! - `PUT  /api/v1/device/name`: `text/plain` name, written to
//!   `device_name.txt`. It is not a quick action, so the preference does not
//!   apply. Takes effect at the next boot; live hostapd is never touched.
//!
//! Host, Origin and recovery-mode checks run in `handle_client` first.

use super::alloc::{borrow::Cow, format, string::String, vec, vec::Vec};
use core::mem::MaybeUninit;

use serde::{Deserialize, Serialize};

use super::{HttpRequest, RouteResponse, is_plain_text_content_type};

pub(super) const CONTROL_PATH: &str = "/api/v1/phones/control";
pub(super) const DEVICE_NAME_PATH: &str = "/api/v1/device/name";
/// The receiver's `persist_dir`.
pub(super) const PERSIST_DIR: &str = "/persist";
/// Room for 16 addresses and modest JSON whitespace.
pub(super) const MAX_CONTROL_BODY: usize = 768;

const REQUEST_FILE: &str = "phone_control.txt";
const STATUS_FILE: &str = "phone_control_status.txt";
const DEVICE_NAME_FILE: &str = "device_name.txt";
const MAX_FILE_BYTES: usize = 8 * 1024;
const MAX_ID_BYTES: usize = 32;
const MAX_PHONES: usize = 16;
const MAX_DEVICE_NAME_BYTES: usize = 32;

pub(super) fn handles(path: &str) -> bool {
    path == CONTROL_PATH || path == DEVICE_NAME_PATH
}

pub(super) fn route(req: &HttpRequest<'_>, dir: &str) -> RouteResponse {
    if req.path == DEVICE_NAME_PATH {
        return match req.method {
            "PUT" => put_device_name(req, dir),
            _ => RouteResponse::method_not_allowed("PUT"),
        };
    }
    match req.method {
        "GET" => get_status(dir),
        "POST" => post_command(req, dir),
        _ => RouteResponse::method_not_allowed("GET, POST"),
    }
}

fn unavailable() -> RouteResponse {
    RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}")
}

fn json_body<T: Serialize>(code: &'static str, value: &T) -> RouteResponse {
    let Ok(body) = serde_json::to_vec(value) else {
        return unavailable();
    };
    let mut response = RouteResponse::json(code, b"");
    response.body = Cow::Owned(body);
    response
}

fn valid_id(id: &str) -> bool {
    (1..=MAX_ID_BYTES).contains(&id.len())
        && id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
}

/// Strict `XX:XX:XX:XX:XX:XX`, excluding the nil and broadcast addresses.
fn valid_mac(mac: &str) -> bool {
    mac.len() == 17
        && mac.bytes().enumerate().all(|(i, b)| {
            if i % 3 == 2 { b == b':' } else { b.is_ascii_hexdigit() }
        })
        && !mac.bytes().all(|b| b == b'0' || b == b':')
        && !mac.bytes().all(|b| matches!(b, b'f' | b'F' | b':'))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Command {
    id: String,
    command: String,
    #[serde(default)]
    macs: Vec<String>,
}

/// The exact request file text, or the error code for the client.
fn request_text(command: &Command) -> Result<String, &'static [u8]> {
    if !valid_id(&command.id) {
        return Err(b"{\"error\":\"invalid_id\"}");
    }
    let macs = &command.macs;
    let count_ok = match command.command.as_str() {
        "disconnect_phone" | "resume_phone_connections" => macs.is_empty(),
        "forget_phone" => macs.len() == 1,
        "set_phone_priority" => macs.len() <= MAX_PHONES,
        _ => return Err(b"{\"error\":\"unknown_command\"}"),
    };
    if !count_ok {
        return Err(b"{\"error\":\"invalid_mac_count\"}");
    }
    let mut text = format!("v1\nid={}\ncommand={}\n", command.id, command.command);
    for (i, mac) in macs.iter().enumerate() {
        if !valid_mac(mac) || macs[..i].iter().any(|other| other.eq_ignore_ascii_case(mac)) {
            return Err(b"{\"error\":\"invalid_address\"}");
        }
        text.push_str("mac=");
        text.push_str(mac);
        text.push('\n');
    }
    Ok(text)
}

fn is_json_content_type(value: Option<&str>) -> bool {
    value.is_some_and(|v| {
        v.eq_ignore_ascii_case("application/json")
            || v.eq_ignore_ascii_case("application/json; charset=utf-8")
    })
}

#[derive(Serialize)]
struct Queued<'a> {
    status: &'static str,
    id: &'a str,
}

fn post_command(req: &HttpRequest<'_>, dir: &str) -> RouteResponse {
    // A cross-site page cannot send this type without a preflight.
    if !is_json_content_type(req.content_type) {
        return RouteResponse::json("415 Unsupported Media Type", b"{\"error\":\"unsupported_media_type\"}");
    }
    let Ok(command) = serde_json::from_slice::<Command>(req.body) else {
        return RouteResponse::json("400 Bad Request", b"{\"error\":\"invalid_request\"}");
    };
    let text = match request_text(&command) {
        Ok(text) => text,
        Err(error) => return RouteResponse::json("400 Bad Request", error),
    };
    if write_atomic(dir, REQUEST_FILE, text.as_bytes()).is_err() {
        return unavailable();
    }
    json_body("202 Accepted", &Queued { status: "queued", id: &command.id })
}

/// `null` stands for a value the receiver does not have.
#[derive(Serialize)]
struct Status<'a> {
    id: Option<&'a str>,
    result: &'a str,
    error: Option<&'a str>,
    user_disconnected: bool,
    priority_count: Option<usize>,
    recent_ids: Vec<&'a str>,
}

/// Strict: every key exactly once, nothing else, complete final line.
fn parse_status(text: &str) -> Option<Status<'_>> {
    let mut lines = text.strip_suffix('\n')?.split('\n');
    if lines.next()? != "v1" {
        return None;
    }
    const KEYS: [&str; 6] = ["id", "result", "error", "user_disconnected", "priority_count", "recent_ids"];
    let mut values = [None; KEYS.len()];
    for line in lines {
        let (key, value) = line.split_once('=')?;
        let slot = &mut values[KEYS.iter().position(|k| *k == key)?];
        if slot.replace(value).is_some() {
            return None;
        }
    }
    let [id, result, error, user_disconnected, priority_count, recent_ids] = values;
    let (id, result, error, recent_ids) = (id?, result?, error?, recent_ids?);
    if !(id.is_empty() || valid_id(id)) || !matches!(result, "none" | "ok" | "error") {
        return None;
    }
    let known_error = matches!(error, "malformed" | "unsupported_version" | "unknown_command"
        | "invalid_address" | "no_receiver" | "failed");
    if (result == "error") != known_error || !(known_error || error.is_empty()) {
        return None;
    }
    let user_disconnected = match user_disconnected? {
        "0" => false,
        "1" => true,
        _ => return None,
    };
    let priority_count = match priority_count? {
        "unknown" => None,
        n if !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit()) => {
            Some(n.parse().ok().filter(|n| *n <= MAX_PHONES)?)
        }
        _ => return None,
    };
    let recent_ids: Vec<&str> = if recent_ids.is_empty() { Vec::new() } else { recent_ids.split(',').collect() };
    if recent_ids.len() > MAX_PHONES || !recent_ids.iter().all(|id| valid_id(id)) {
        return None;
    }
    Some(Status {
        id: (!id.is_empty()).then_some(id),
        result,
        error: (!error.is_empty()).then_some(error),
        user_disconnected,
        priority_count,
        recent_ids,
    })
}

fn get_status(dir: &str) -> RouteResponse {
    let Ok(text) = read_bounded(dir, STATUS_FILE) else {
        return unavailable();
    };
    match parse_status(&text) {
        Some(status) => json_body("200 OK", &status),
        None => unavailable(),
    }
}

/// The receiver's rule: input that sanitizing would alter is rejected, so no
/// control, zero-width or bidi characters, outer whitespace, or over 32 bytes.
fn valid_device_name(name: &str) -> bool {
    !name.is_empty()
        && name.len() <= MAX_DEVICE_NAME_BYTES
        && name.trim() == name
        && !name.chars().any(|c| {
            c.is_control()
                || matches!(c, '\u{200B}'..='\u{200F}' | '\u{2028}'..='\u{202E}' | '\u{2066}'..='\u{2069}' | '\u{FEFF}')
        })
}

#[derive(Serialize)]
struct Stored<'a> {
    name: &'a str,
    applies: &'static str,
    note: &'static str,
}

fn put_device_name(req: &HttpRequest<'_>, dir: &str) -> RouteResponse {
    if !is_plain_text_content_type(req.content_type) {
        return RouteResponse::json("415 Unsupported Media Type", b"{\"error\":\"unsupported_media_type\"}");
    }
    let Some(name) = core::str::from_utf8(req.body).ok().filter(|name| valid_device_name(name)) else {
        return RouteResponse::json("400 Bad Request", b"{\"error\":\"invalid_name\"}");
    };
    if write_atomic(dir, DEVICE_NAME_FILE, format!("{name}\n").as_bytes()).is_err() {
        return unavailable();
    }
    json_body("200 OK", &Stored {
        name,
        applies: "next_boot",
        note: "Saved. The Bluetooth name changes at the next boot; the Wi-Fi network name is unchanged.",
    })
}

struct Fd(libc::c_int);

impl Drop for Fd {
    fn drop(&mut self) {
        unsafe { libc::close(self.0) };
    }
}

fn open_dir(dir: &str) -> Result<Fd, ()> {
    let path = format!("{dir}\0");
    let fd = unsafe {
        libc::open(path.as_ptr().cast(), libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC)
    };
    if fd < 0 { Err(()) } else { Ok(Fd(fd)) }
}

/// `Ok(None)` if absent; symlinks and non-regular files are errors. Returns the
/// descriptor and size. `name` must be NUL-terminated.
fn open_regular(dir: &Fd, name: &str) -> Result<Option<(Fd, i64)>, ()> {
    let raw = unsafe {
        libc::openat(dir.0, name.as_ptr().cast(),
            libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC)
    };
    if raw < 0 {
        return if unsafe { *libc::__errno_location() } == libc::ENOENT { Ok(None) } else { Err(()) };
    }
    let fd = Fd(raw);
    let mut st = MaybeUninit::<libc::stat>::uninit();
    if unsafe { libc::fstat(fd.0, st.as_mut_ptr()) } != 0 {
        return Err(());
    }
    let st = unsafe { st.assume_init() };
    if (st.st_mode & libc::S_IFMT) != libc::S_IFREG {
        return Err(());
    }
    Ok(Some((fd, st.st_size as i64)))
}

fn read_bounded(dir: &str, name: &str) -> Result<String, ()> {
    let dir = open_dir(dir)?;
    let (fd, size) = open_regular(&dir, &format!("{name}\0"))?.ok_or(())?;
    if size > MAX_FILE_BYTES as i64 {
        return Err(());
    }
    // One spare byte detects growth past the limit after the stat.
    let mut buf = vec![0u8; MAX_FILE_BYTES + 1];
    let mut off = 0;
    while off < buf.len() {
        let n = unsafe { libc::read(fd.0, buf[off..].as_mut_ptr().cast(), buf.len() - off) };
        if n < 0 {
            return Err(());
        }
        if n == 0 {
            break;
        }
        off += n as usize;
    }
    if off > MAX_FILE_BYTES {
        return Err(());
    }
    buf.truncate(off);
    String::from_utf8(buf).map_err(|_| ())
}

/// Same-directory fsynced temporary file, then rename. Refuses to replace a
/// symlink or non-regular file.
fn write_atomic(dir: &str, name: &str, content: &[u8]) -> Result<(), ()> {
    let dir = open_dir(dir)?;
    let target = format!("{name}\0");
    open_regular(&dir, &target)?;
    let temp = format!(".{name}.{}.tmp\0", unsafe { libc::getpid() });
    // A crash can leave this behind and the next boot may reuse the pid. The
    // server handles one request at a time, so nothing else is writing it.
    unsafe { libc::unlinkat(dir.0, temp.as_ptr().cast(), 0) };
    let raw = unsafe {
        libc::openat(dir.0, temp.as_ptr().cast(),
            libc::O_WRONLY | libc::O_CREAT | libc::O_EXCL | libc::O_NOFOLLOW | libc::O_CLOEXEC, 0o600)
    };
    if raw < 0 {
        return Err(());
    }
    let fd = Fd(raw);
    let result = (|| {
        let mut off = 0;
        while off < content.len() {
            let n = unsafe { libc::write(fd.0, content[off..].as_ptr().cast(), content.len() - off) };
            if n <= 0 {
                return Err(());
            }
            off += n as usize;
        }
        if unsafe { libc::fsync(fd.0) } != 0
            || unsafe { libc::renameat(dir.0, temp.as_ptr().cast(), dir.0, target.as_ptr().cast()) } != 0
            || unsafe { libc::fsync(dir.0) } != 0
        {
            return Err(());
        }
        Ok(())
    })();
    if result.is_err() {
        unsafe { libc::unlinkat(dir.0, temp.as_ptr().cast(), 0) };
    }
    result
}

#[cfg(test)]
mod tests {
    use std::{
        fs,
        io::{Read, Write},
        net::TcpStream,
        os::unix::fs::{PermissionsExt, symlink},
        path::PathBuf,
        string::{String, ToString},
        sync::atomic::{AtomicUsize, Ordering},
        vec::Vec,
    };

    use super::super::{LocalDiagnostics, SocketFd, WebServer, props::PropStore, socket_ipv4};
    use super::*;

    const MAC: &str = "02:11:22:33:44:01";
    const STATUS: &str = "v1\nid=a-1\nresult=error\nerror=no_receiver\nuser_disconnected=1\npriority_count=2\nrecent_ids=z,a-1\n";

    struct Fixture {
        dir: PathBuf,
        server: WebServer,
        port: u16,
    }

    impl Drop for Fixture {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.dir);
        }
    }

    impl Fixture {
        /// `local` picks the AP-style listener (on loopback) over the wildcard one.
        fn new(local: bool) -> Self {
            static SEQUENCE: AtomicUsize = AtomicUsize::new(0);
            let dir = std::env::temp_dir().join(std::format!(
                "catplay-phone-{}-{}", std::process::id(), SEQUENCE.fetch_add(1, Ordering::Relaxed)));
            let _ = fs::remove_dir_all(&dir);
            fs::create_dir(&dir).unwrap();
            let mut server = if local {
                WebServer::bind(0, Some(c"lo"), Some(LocalDiagnostics {
                    ip: [127, 0, 0, 1], snapshot_dir: c"/nonexistent", expected_uid: 0,
                    usb_udc_dir: None, live_sources: false, actions_enabled: false,
                })).unwrap()
            } else {
                WebServer::new(0).unwrap()
            };
            let defs = dir.join("definitions.tsv");
            fs::write(&defs, include_str!("../../props.tsv")).unwrap();
            let values = std::boxed::Box::leak(dir.join("props.tsv").to_string_lossy().into_owned().into_boxed_str());
            server.props = PropStore::load_with_paths(defs.to_str().unwrap(), values);
            server.persist_dir = std::boxed::Box::leak(dir.to_string_lossy().into_owned().into_boxed_str());
            let (_, port) = socket_ipv4(server.listen_fd.fd, false).unwrap();
            Self { dir, server, port }
        }

        /// `{host}` in `headers` is replaced with the served authority.
        fn raw(&mut self, method: &str, path: &str, headers: &str, body: &[u8]) -> String {
            let host = std::format!("127.0.0.1:{}", self.port);
            let mut raw = std::format!("{method} {path} HTTP/1.1\r\n{}", headers.replace("{host}", &host));
            if method != "GET" {
                raw.push_str(&std::format!("Content-Length: {}\r\n", body.len()));
            }
            raw.push_str("\r\n");
            let mut raw = raw.into_bytes();
            raw.extend_from_slice(body);
            let mut client = TcpStream::connect(("127.0.0.1", self.port)).unwrap();
            client.set_read_timeout(Some(std::time::Duration::from_secs(5))).unwrap();
            client.write_all(&raw).unwrap();
            let fd = unsafe { libc::accept(self.server.listen_fd.fd, core::ptr::null_mut(), core::ptr::null_mut()) };
            assert!(fd >= 0);
            let accepted = SocketFd::new(fd);
            self.server.handle_client(fd);
            drop(accepted);
            let mut out = Vec::new();
            // A rejected oversized request can reset the connection after the reply.
            let _ = client.read_to_end(&mut out);
            String::from_utf8(out).unwrap()
        }

        fn get(&mut self) -> String {
            self.raw("GET", CONTROL_PATH, "Host: {host}\r\n", b"")
        }

        fn post(&mut self, body: &str) -> String {
            self.raw("POST", CONTROL_PATH,
                "Host: {host}\r\nOrigin: http://{host}\r\nContent-Type: application/json\r\n", body.as_bytes())
        }

        fn put_name(&mut self, name: &[u8]) -> String {
            self.raw("PUT", DEVICE_NAME_PATH,
                "Host: {host}\r\nOrigin: http://{host}\r\nContent-Type: text/plain\r\n", name)
        }

        fn file(&self, name: &str) -> Option<String> {
            fs::read_to_string(self.dir.join(name)).ok()
        }

        fn names(&self) -> Vec<String> {
            fs::read_dir(&self.dir).unwrap().map(|e| e.unwrap().file_name().to_string_lossy().into_owned()).collect()
        }
    }

    fn command(command: &str, macs: &[&str]) -> String {
        serde_json::json!({"id": "a-1", "command": command, "macs": macs}).to_string()
    }

    fn mac(n: usize) -> String {
        std::format!("02:11:22:33:44:{n:02X}")
    }

    #[test]
    fn post_writes_the_receiver_format_verbatim() {
        for local in [true, false] {
            let mut f = Fixture::new(local);
            let sixteen: Vec<String> = (1..=16).map(mac).collect();
            let sixteen: Vec<&str> = sixteen.iter().map(String::as_str).collect();
            for (name, macs) in [
                ("disconnect_phone", &[][..]),
                ("resume_phone_connections", &[]),
                ("forget_phone", &[MAC]),
                ("set_phone_priority", &[]),
                ("set_phone_priority", &[MAC, "aa:bb:cc:dd:ee:0f"]),
                ("set_phone_priority", &sixteen),
            ] {
                let out = f.post(&command(name, macs));
                assert!(out.starts_with("HTTP/1.1 202"), "{out}");
                assert!(out.ends_with(r#"{"status":"queued","id":"a-1"}"#), "{out}");
                let lines: String = macs.iter().map(|m| std::format!("mac={m}\n")).collect();
                assert_eq!(f.file(REQUEST_FILE).unwrap(), std::format!("v1\nid=a-1\ncommand={name}\n{lines}"));
            }
            // `macs` may be omitted; no temporary file is left behind.
            let out = f.post(r#"{"id":"b_2","command":"disconnect_phone"}"#);
            assert!(out.starts_with("HTTP/1.1 202"), "{out}");
            assert_eq!(f.file(REQUEST_FILE).unwrap(), "v1\nid=b_2\ncommand=disconnect_phone\n");
            assert!(!f.names().iter().any(|n| n.ends_with(".tmp")), "{:?}", f.names());
        }
    }

    #[test]
    fn post_rejects_bad_requests_without_writing() {
        let mut f = Fixture::new(true);
        let many: Vec<String> = (1..=17).map(mac).collect();
        let many: Vec<&str> = many.iter().map(String::as_str).collect();
        let long_id = "a".repeat(33);
        let mut bodies: Vec<String> = [
            "", "{}", "[]", "not json",
            r#"{"id":"1","command":"disconnect_phone","extra":1}"#,
            r#"{"id":"1","id":"2","command":"disconnect_phone"}"#,
            r#"{"id":"","command":"disconnect_phone"}"#,
            r#"{"id":"../x","command":"disconnect_phone"}"#,
            r#"{"id":"1\nmac=x","command":"disconnect_phone"}"#,
            r#"{"id":"1","command":"reboot"}"#,
        ].iter().map(|s| s.to_string()).collect();
        bodies.push(std::format!(r#"{{"id":"{long_id}","command":"disconnect_phone"}}"#));
        for (name, macs) in [
            ("disconnect_phone", &[MAC][..]),
            ("resume_phone_connections", &[MAC]),
            ("forget_phone", &[]),
            ("forget_phone", &[MAC, "02:11:22:33:44:02"]),
            ("set_phone_priority", &many),
            ("set_phone_priority", &[MAC, MAC]),
            ("set_phone_priority", &["aa:bb:cc:dd:ee:ff", "AA:BB:CC:DD:EE:FF"]),
            ("forget_phone", &["00:00:00:00:00:00"]),
            ("forget_phone", &["FF:ff:FF:ff:FF:ff"]),
            ("forget_phone", &["02-11-22-33-44-01"]),
            ("forget_phone", &["02:11:22:33:44:0g"]),
            ("forget_phone", &["02:11:22:33:44:01\n"]),
            ("forget_phone", &["$(reboot)"]),
        ] {
            bodies.push(command(name, macs));
        }
        for body in bodies {
            let out = f.post(&body);
            assert!(out.starts_with("HTTP/1.1 400"), "{body}: {out}");
        }
        let body = command("disconnect_phone", &[]);
        let out = f.raw("POST", CONTROL_PATH, "Host: {host}\r\nContent-Type: text/plain\r\n", body.as_bytes());
        assert!(out.starts_with("HTTP/1.1 415"), "{out}");
        assert_eq!(f.file(REQUEST_FILE), None);
    }

    #[test]
    fn body_limit_is_raised_only_for_the_command_post() {
        let mut f = Fixture::new(true);
        let mut body = command("disconnect_phone", &[]);
        body.push_str(&" ".repeat(MAX_CONTROL_BODY - body.len()));
        assert!(f.post(&body).starts_with("HTTP/1.1 202"));
        body.push(' ');
        assert!(f.post(&body).starts_with("HTTP/1.1 400"));
        let out = f.put_name(&[b'a'; 257]);
        assert!(out.starts_with("HTTP/1.1 400") && out.ends_with("bad request"), "{out}");
    }

    #[test]
    fn get_reports_the_status_file() {
        for local in [true, false] {
            let mut f = Fixture::new(local);
            fs::write(f.dir.join(STATUS_FILE), STATUS).unwrap();
            let out = f.get();
            assert!(out.starts_with("HTTP/1.1 200"), "{out}");
            assert!(out.ends_with(r#"{"id":"a-1","result":"error","error":"no_receiver","user_disconnected":true,"priority_count":2,"recent_ids":["z","a-1"]}"#), "{out}");
            fs::write(f.dir.join(STATUS_FILE),
                "v1\nid=\nresult=none\nerror=\nuser_disconnected=0\npriority_count=unknown\nrecent_ids=\n").unwrap();
            let out = f.get();
            assert!(out.ends_with(r#"{"id":null,"result":"none","error":null,"user_disconnected":false,"priority_count":null,"recent_ids":[]}"#), "{out}");
        }
    }

    #[test]
    fn get_is_unavailable_for_missing_invalid_oversized_or_linked_status() {
        let mut f = Fixture::new(true);
        let path = f.dir.join(STATUS_FILE);
        let check = |f: &mut Fixture, what: &str| {
            let out = f.get();
            assert!(out.starts_with("HTTP/1.1 503") && out.ends_with(r#"{"error":"unavailable"}"#), "{what}: {out}");
        };
        check(&mut f, "missing");
        for bad in [
            String::new(),
            STATUS.trim_end().to_string(),
            STATUS.replace("v1", "v2"),
            STATUS.replace("result=error", "result=done"),
            STATUS.replace("error=no_receiver", "error=nope"),
            STATUS.replace("result=error", "result=ok"),
            STATUS.replace("user_disconnected=1", "user_disconnected=yes"),
            STATUS.replace("priority_count=2", "priority_count=+2"),
            STATUS.replace("priority_count=2", "priority_count=17"),
            STATUS.replace("recent_ids=z,a-1", "recent_ids=z,,a-1"),
            STATUS.replace("id=a-1\n", ""),
            std::format!("{STATUS}extra=1\n"),
            std::format!("{STATUS}id=a-1\n"),
            std::format!("{STATUS}{}", "x".repeat(MAX_FILE_BYTES)),
        ] {
            fs::write(&path, &bad).unwrap();
            check(&mut f, &bad);
        }
        fs::write(&path, [0xff, b'\n']).unwrap();
        check(&mut f, "non-utf8");
        fs::remove_file(&path).unwrap();
        let real = f.dir.join("real");
        fs::write(&real, STATUS).unwrap();
        symlink(&real, &path).unwrap();
        check(&mut f, "symlink");
        fs::remove_file(&path).unwrap();
        fs::create_dir(&path).unwrap();
        check(&mut f, "directory");
    }

    #[test]
    fn status_rejects_error_result_with_empty_error() {
        // The receiver never writes `error=empty`; an empty error means no error.
        let rejected = STATUS.replace("error=no_receiver", "error=empty");
        assert!(parse_status(&rejected).is_none(), "{rejected}");
        let no_error = STATUS.replace("result=error\nerror=no_receiver", "result=none\nerror=");
        assert!(parse_status(&no_error).is_some(), "{no_error}");
    }

    #[test]
    fn device_name_is_stored_or_rejected_whole() {
        for local in [true, false] {
            let mut f = Fixture::new(local);
            let longest = "é".repeat(16);
            for name in ["Kitten", "My \"Car\" \\o/", &longest] {
                let out = f.put_name(name.as_bytes());
                assert!(out.starts_with("HTTP/1.1 200"), "{out}");
                assert!(out.contains(r#""applies":"next_boot""#), "{out}");
                assert_eq!(f.file(DEVICE_NAME_FILE).unwrap(), std::format!("{name}\n"));
            }
            let too_long = "a".repeat(33);
            for bad in ["", " ", " a", "a ", "a\nb", "a\r", "a\0", "a\tb", "a\u{202E}b", "a\u{200B}", "\u{2066}a",
                "\u{FEFF}a", "a\u{2028}b", "a\u{85}b", &too_long] {
                let out = f.put_name(bad.as_bytes());
                assert!(out.starts_with("HTTP/1.1 400"), "{bad:?}: {out}");
            }
            assert!(f.put_name(&[0xff]).starts_with("HTTP/1.1 400"));
            let out = f.raw("PUT", DEVICE_NAME_PATH, "Host: {host}\r\nContent-Type: application/json\r\n", b"a");
            assert!(out.starts_with("HTTP/1.1 415"), "{out}");
            assert_eq!(f.file(DEVICE_NAME_FILE).unwrap(), std::format!("{longest}\n"));
        }
    }

    #[test]
    fn writes_refuse_linked_targets_and_directory() {
        let mut f = Fixture::new(true);
        let victim = f.dir.join("victim");
        fs::write(&victim, "keep").unwrap();
        for name in [REQUEST_FILE, DEVICE_NAME_FILE] {
            symlink(&victim, f.dir.join(name)).unwrap();
        }
        let out = f.post(&command("disconnect_phone", &[]));
        assert!(out.starts_with("HTTP/1.1 503"), "{out}");
        let out = f.put_name(b"Kitten");
        assert!(out.starts_with("HTTP/1.1 503"), "{out}");
        assert_eq!(fs::read_to_string(&victim).unwrap(), "keep");
        for name in [REQUEST_FILE, DEVICE_NAME_FILE] {
            assert!(fs::symlink_metadata(f.dir.join(name)).unwrap().file_type().is_symlink());
        }
        // A linked persist directory is refused as well.
        let link = f.dir.join("link");
        symlink(&f.dir, &link).unwrap();
        fs::write(f.dir.join(STATUS_FILE), STATUS).unwrap();
        f.server.persist_dir = std::boxed::Box::leak(link.to_string_lossy().into_owned().into_boxed_str());
        assert!(f.get().starts_with("HTTP/1.1 503"));
        assert!(f.put_name(b"Kitten").starts_with("HTTP/1.1 503"));
    }

    #[test]
    fn stale_temporary_file_does_not_block_writes() {
        let mut f = Fixture::new(true);
        let stale = f.dir.join(std::format!(".{DEVICE_NAME_FILE}.{}.tmp", std::process::id()));
        fs::write(&stale, "partial").unwrap();
        assert!(f.put_name(b"Kitten").starts_with("HTTP/1.1 200"));
        assert_eq!(f.file(DEVICE_NAME_FILE).unwrap(), "Kitten\n");
        assert!(!stale.exists());
    }

    #[test]
    fn writes_need_the_served_host_and_origin() {
        for local in [true, false] {
            let mut f = Fixture::new(local);
            let body = command("disconnect_phone", &[]);
            for (method, path, kind, body) in [
                ("POST", CONTROL_PATH, "application/json", body.as_bytes()),
                ("PUT", DEVICE_NAME_PATH, "text/plain", b"Kitten".as_slice()),
            ] {
                for headers in ["Host: evil.example\r\n", "Host: {host}\r\nOrigin: http://evil.example\r\n",
                    "Host: {host}\r\nOrigin: null\r\n"] {
                    let out = f.raw(method, path, &std::format!("{headers}Content-Type: {kind}\r\n"), body);
                    assert!(out.starts_with("HTTP/1.1 403"), "{method} {headers}: {out}");
                }
            }
            assert_eq!((f.file(REQUEST_FILE), f.file(DEVICE_NAME_FILE)), (None, None));
        }
    }

    #[test]
    fn recovery_mode_refuses_writes_but_not_status() {
        for local in [true, false] {
            let mut f = Fixture::new(local);
            f.server.test_recovery = true;
            let out = f.post(&command("disconnect_phone", &[]));
            assert!(out.starts_with("HTTP/1.1 409") && out.contains("not_persisted_in_recovery"), "{out}");
            let out = f.put_name(b"Kitten");
            assert!(out.starts_with("HTTP/1.1 409") && out.contains("not_persisted_in_recovery"), "{out}");
            assert_eq!((f.file(REQUEST_FILE), f.file(DEVICE_NAME_FILE)), (None, None));
            fs::write(f.dir.join(STATUS_FILE), STATUS).unwrap();
            assert!(f.get().starts_with("HTTP/1.1 200"));
        }
    }

    #[test]
    fn quick_actions_preference_gates_only_the_command_post() {
        for local in [true, false] {
            let mut f = Fixture::new(local);
            fs::write(f.dir.join(STATUS_FILE), STATUS).unwrap();
            // The property store only writes into a private directory.
            fs::set_permissions(&f.dir, fs::Permissions::from_mode(0o700)).unwrap();
            f.server.props.set("allow_quick_actions", "false").unwrap();
            let body = command("disconnect_phone", &[]);
            let out = f.post(&body);
            assert!(out.starts_with("HTTP/1.1 403") && out.contains("disabled_by_preference"), "{out}");
            assert_eq!(f.file(REQUEST_FILE), None);
            assert!(f.get().starts_with("HTTP/1.1 200"));
            assert!(f.put_name(b"Kitten").starts_with("HTTP/1.1 200"));
            f.server.props.set("allow_quick_actions", "true").unwrap();
            assert!(f.post(&body).starts_with("HTTP/1.1 202"));
        }
    }

    #[test]
    fn other_methods_are_not_allowed() {
        for local in [true, false] {
            let mut f = Fixture::new(local);
            for (method, path, allow) in [
                ("PUT", CONTROL_PATH, "Allow: GET, POST\r\n"),
                ("DELETE", CONTROL_PATH, "Allow: GET, POST\r\n"),
                ("GET", DEVICE_NAME_PATH, "Allow: PUT\r\n"),
                ("POST", DEVICE_NAME_PATH, "Allow: PUT\r\n"),
            ] {
                let out = f.raw(method, path, "Host: {host}\r\n", b"");
                assert!(out.starts_with("HTTP/1.1 405") && out.contains(allow), "{method} {path}: {out}");
            }
        }
    }
}
