extern crate alloc;
extern crate libc;

use alloc::{borrow::Cow, format, string::String};
use core::ffi::CStr;
use core::mem::{MaybeUninit, size_of};
use hmac::{Hmac, Mac};
use sha2::Sha256;
use subtle::ConstantTimeEq;

mod assets;
mod props;
mod status;
mod tools;


#[derive(Copy, Clone, Debug)]
pub struct Errno(pub i32);

struct SocketFd {
    fd: libc::c_int,
}

impl SocketFd {
    fn new(fd: libc::c_int) -> Self {
        Self { fd }
    }
}

impl Drop for SocketFd {
    fn drop(&mut self) {
        unsafe { libc::close(self.fd) };
    }
}

pub struct WebServer {
    listen_fd: SocketFd,
    diagnostics: Option<LocalDiagnostics>,
}

/// Never inferred from HTTP headers or the wildcard listener.
struct LocalDiagnostics {
    ip: [u8; 4],
    snapshot_dir: &'static CStr,
    expected_uid: libc::uid_t,
}

impl LocalDiagnostics {
    fn accepts(&self, local: [u8; 4], peer: [u8; 4]) -> bool {
        if local != self.ip { return false; }
        if self.ip == [127, 0, 0, 1] { return peer == self.ip; }
        peer[..3] == self.ip[..3] && (1..=254).contains(&peer[3]) && peer != local
    }
}

/// A closed allowlist; adding a router endpoint cannot silently expose it.
fn optional_read_only_path(path: &str) -> bool {
    matches!(path,
        "/api/v1/events" | "/api/v1/diagnostics/headunit" |
        "/api/v1/diagnostics/wifi" | "/api/v1/firmware" |
        "/api/v1/diagnostics/usb" | "/api/v1/diagnostics/audio" |
        "/api/v1/diagnostics/audio/pipeline" | "/api/v1/diagnostics/health" |
        "/api/v1/diagnostics/recovery" | "/api/v1/phones")
}

struct HttpRequest<'a> {
    method: &'a str,
    path: &'a str,
    body: &'a [u8],
    host: &'a str,
    accept_encoding: Option<&'a str>,
    origin: Option<&'a str>,
    admin_token: Option<&'a str>,
    csrf_token: Option<&'a str>,
    action_header: Option<&'a str>,
    content_type: Option<&'a str>,
}

impl WebServer {
    pub fn new(port: u16) -> Result<Self, Errno> {
        Self::bind(port, None, None)
    }

    /// Manual, explicit opt-in. Refuse to start unless the kernel can bind
    /// both the known AP interface and its exact IPv4 address. No fallback.
    pub fn new_local_diagnostics(port: u16) -> Result<Self, Errno> {
        Self::bind(port, Some(c"wlan0"), Some(LocalDiagnostics {
            ip: [192, 168, 50, 2], snapshot_dir: c"/run/catplay", expected_uid: 0,
        }))
    }

    fn bind(port: u16, interface: Option<&CStr>, diagnostics: Option<LocalDiagnostics>) -> Result<Self, Errno> {
        unsafe {
            let fd = libc::socket(libc::AF_INET, libc::SOCK_STREAM, 0);
            if fd < 0 {
                return Err(Errno(*libc::__errno_location()));
            }

            let yes: libc::c_int = 1;
            libc::setsockopt(
                fd,
                libc::SOL_SOCKET,
                libc::SO_REUSEADDR,
                &yes as *const _ as *const libc::c_void,
                size_of::<libc::c_int>() as _,
            );

            if let Some(interface) = interface {
                if libc::setsockopt(fd, libc::SOL_SOCKET, libc::SO_BINDTODEVICE,
                    interface.as_ptr().cast(), interface.to_bytes_with_nul().len() as _) != 0 {
                    let e = *libc::__errno_location();
                    libc::close(fd);
                    return Err(Errno(e));
                }
            }

            let mut addr: libc::sockaddr_in = core::mem::zeroed();
            addr.sin_family = libc::AF_INET as _;
            addr.sin_port = port.to_be();
            addr.sin_addr = libc::in_addr {
                s_addr: u32::from_ne_bytes(diagnostics.as_ref().map_or([0; 4], |d| d.ip)),
            };

            if libc::bind(fd, &addr as *const _ as *const libc::sockaddr, size_of::<libc::sockaddr_in>() as _) < 0 {
                let e = *libc::__errno_location();
                libc::close(fd);
                return Err(Errno(e));
            }

            if libc::listen(fd, 16) < 0 {
                let e = *libc::__errno_location();
                libc::close(fd);
                return Err(Errno(e));
            }

            Ok(Self {
                listen_fd: SocketFd::new(fd),
                diagnostics,
            })
        }
    }

    pub fn run_forked(mut self) -> Result<(), Errno> {
        unsafe {
            let pid = libc::fork();
            if pid < 0 {
                return Err(Errno(*libc::__errno_location()));
            }

            if pid > 0 {
                return Ok(());
            }

            if libc::setsid() < 0 {
                libc::_exit(1);
            }

            self.run()
        }
    }

    fn run(&mut self) -> ! {
        loop {
            let mut peer = MaybeUninit::<libc::sockaddr_in>::uninit();
            let mut len = size_of::<libc::sockaddr_in>() as libc::socklen_t;

            unsafe {
                let cfd = libc::accept(self.listen_fd.fd, peer.as_mut_ptr() as *mut _, &mut len);
                if cfd < 0 {
                    continue;
                }

                self.handle_client(cfd);
                libc::close(cfd);
            }
        }
    }

    fn handle_client(&mut self, cfd: libc::c_int) {
        let mut req_buf = [0u8; 8192];
        let req_len = match read_request(cfd, &mut req_buf) {
            Some(v) => v,
            None => {
                let _ = write_response(cfd, "400 Bad Request", "text/plain; charset=utf-8", b"bad request");
                return;
            }
        };

        let req = match parse_http_request(&req_buf[..req_len]) {
            Some(v) => v,
            None => {
                let _ = write_response(cfd, "400 Bad Request", "text/plain; charset=utf-8", b"bad request");
                return;
            }
        };

        // Resolve Host against the local interface actually used for this
        // accepted IPv4 connection. An arbitrary DNS Host must not bypass the
        // explicit local-AP trust boundary, including DNS rebinding.
        if !host_matches_local_socket(cfd, req.host) {
            let _ = write_response(cfd, "403 Forbidden", "application/json; charset=utf-8", b"{\"error\":\"forbidden\"}");
            return;
        }
        let response = self.route_client(cfd, &req);
        let _ = write_response_internal(cfd, &response);
    }

    fn route_client(&self, cfd: libc::c_int, req: &HttpRequest<'_>) -> RouteResponse {
        let Some(config) = &self.diagnostics else { return route_request(req); };
        let forbidden = || RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}");
        let Some((local, port)) = socket_ipv4(cfd, false) else { return forbidden(); };
        let Some((peer, _)) = socket_ipv4(cfd, true) else { return forbidden(); };
        let host = ipv4_host(local, port);
        if !config.accepts(local, peer) || req.host != host ||
            req.origin.is_some_and(|o| o != format!("http://{}", host)) {
            return forbidden();
        }
        if req.method != "GET" || !optional_read_only_path(req.path) {
            return route_request(req);
        }
        let Ok((now_unix, now_monotonic_ms)) = tools::read_boot_clock() else {
            return RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}");
        };
        let mut ctx = tools::DeviceToolsContext {
            expected_local_host: &host, now_unix, now_monotonic_ms,
            snapshot_dir: Some(config.snapshot_dir), usb_udc_dir: None,
            phone_session_only: false, phone_identifiers_enabled: false,
            expected_uid: config.expected_uid, platform_radio: None, event_ring: None,
            headunit_json: None, wifi_json: None, firmware_json: None, actions: None,
        };
        route_request_with_tools(req, Some(&mut ctx))
    }
}

const MAX_HEADERS: usize = 4096;
const MAX_BODY: usize = 256;
const DEADLINE_MS: i64 = 3000;

struct HeaderFields<'a> {
    method: &'a str,
    path: &'a str,
    host: &'a str,
    content_length: Option<usize>,
    accept_encoding: Option<&'a str>,
    origin: Option<&'a str>,
    admin_token: Option<&'a str>,
    csrf_token: Option<&'a str>,
    action_header: Option<&'a str>,
    content_type: Option<&'a str>,
}

fn parse_headers(raw: &[u8]) -> Option<HeaderFields<'_>> {
    if raw.len() > MAX_HEADERS { return None; }
    let text = core::str::from_utf8(raw).ok()?;
    if !text.is_ascii() || text.contains('\0') { return None; }
    let mut lines = text.split("\r\n");
    let mut words = lines.next()?.split(' ');
    let method = words.next()?;
    let path = words.next()?;
    if words.next()? != "HTTP/1.1" || words.next().is_some() { return None; }
    if method.is_empty() || method.len() > 12 || !method.bytes().all(|b| b.is_ascii_uppercase()) {
        return None;
    }
    if !path.starts_with('/') || path.len() > 256 || path.bytes().any(|b| {
        !(33..=126).contains(&b) || b == b'%' || b == b'?' || b == b'#' || b == b'\\'
    }) { return None; }
    let mut host = None;
    let mut content_length = None;
    let mut accept_encoding = None;
    let mut origin = None;
    let mut admin_token = None;
    let mut csrf_token = None;
    let mut action_header = None;
    let mut content_type = None;
    for line in lines {
        if line.is_empty() || line.starts_with(' ') || line.starts_with('\t') { return None; }
        let (name, value) = line.split_once(':')?;
        if name.is_empty() || !name.bytes().all(|b| b.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~".contains(&b)) {
            return None;
        }
        let value = value.trim_matches(' ');
        if value.len() > 512 || value.bytes().any(|b| b < 32 || b == 127) { return None; }
        if name.eq_ignore_ascii_case("host") {
            if host.is_some() || value.is_empty() { return None; }
            host = Some(value);
        } else if name.eq_ignore_ascii_case("content-length") {
            if content_length.is_some() || value.is_empty() || value.len() > 3
                || !value.bytes().all(|b| b.is_ascii_digit())
                || (value.len() > 1 && value.starts_with('0')) { return None; }
            let parsed = value.parse::<usize>().ok()?;
            if parsed > MAX_BODY { return None; }
            content_length = Some(parsed);
        } else if name.eq_ignore_ascii_case("accept-encoding") {
            if accept_encoding.replace(value).is_some() { return None; }
        } else if name.eq_ignore_ascii_case("origin") {
            if origin.replace(value).is_some() { return None; }
        } else if name.eq_ignore_ascii_case("x-admin-token") {
            if admin_token.replace(value).is_some() { return None; }
        } else if name.eq_ignore_ascii_case("x-csrf-token") {
            if csrf_token.replace(value).is_some() { return None; }
        } else if name.eq_ignore_ascii_case("x-catplay-action") {
            if action_header.replace(value).is_some() { return None; }
        } else if name.eq_ignore_ascii_case("content-type") {
            if content_type.replace(value).is_some() { return None; }
        } else if name.eq_ignore_ascii_case("transfer-encoding") { return None; }
    }
    let host = host?;
    if method == "PUT" && content_length.is_none() { return None; }
    if !matches!(method, "PUT" | "POST") && content_length.unwrap_or(0) != 0 { return None; }
    Some(HeaderFields { method, path, host, content_length, accept_encoding,
        origin, admin_token, csrf_token, action_header, content_type })
}

fn monotonic_ms() -> Option<i64> {
    let mut now = MaybeUninit::<libc::timespec>::uninit();
    if unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, now.as_mut_ptr()) } != 0 { return None; }
    let now = unsafe { now.assume_init() };
    (now.tv_sec as i64).checked_mul(1000)?.checked_add(now.tv_nsec as i64 / 1_000_000)
}

fn set_client_timeouts(fd: libc::c_int) -> bool {
    let limit = libc::timeval { tv_sec: 0, tv_usec: 500_000 };
    let ptr = (&limit as *const libc::timeval).cast::<libc::c_void>();
    let size = size_of::<libc::timeval>() as libc::socklen_t;
    unsafe {
        libc::setsockopt(fd, libc::SOL_SOCKET, libc::SO_RCVTIMEO, ptr, size) == 0
            && libc::setsockopt(fd, libc::SOL_SOCKET, libc::SO_SNDTIMEO, ptr, size) == 0
    }
}

fn read_request(fd: libc::c_int, out: &mut [u8]) -> Option<usize> {
    if !set_client_timeouts(fd) { return None; }
    let start = monotonic_ms()?;
    let mut off = 0usize;
    let mut expected = None;
    while off < out.len() {
        if monotonic_ms()?.checked_sub(start)? >= DEADLINE_MS { return None; }
        let n = unsafe { libc::read(fd, out[off..].as_mut_ptr().cast(), out.len() - off) };
        if n <= 0 { return None; }
        off += n as usize;
        if expected.is_none() {
            if let Some(h_end) = find_header_terminator(&out[..off]) {
                let header = parse_headers(&out[..h_end])?;
                expected = Some(h_end.checked_add(4)?.checked_add(header.content_length.unwrap_or(0))?);
            } else if off > MAX_HEADERS + 4 { return None; }
        }
        if let Some(total) = expected {
            if off == total { return Some(off); }
            if off > total { return None; } // reject pipelined/request-smuggled trailing bytes
        }
    }
    None
}

fn parse_http_request(buf: &[u8]) -> Option<HttpRequest<'_>> {
    if buf.len() > 8192 { return None; }
    let header_end = find_header_terminator(buf)?;
    let header = parse_headers(&buf[..header_end])?;
    let body = &buf[header_end + 4..];
    if body.len() != header.content_length.unwrap_or(0) { return None; }
    Some(HttpRequest { method: header.method, path: header.path, body, host: header.host,
        accept_encoding: header.accept_encoding, origin: header.origin,
        admin_token: header.admin_token, csrf_token: header.csrf_token,
        action_header: header.action_header, content_type: header.content_type })
}

/// The local IPv4 socket address, not an arbitrary user-supplied DNS name,
/// determines which Host header is accepted. Binding INADDR_ANY must NOT be
/// treated as proof that the listener is restricted to the CarPlay AP.
fn socket_ipv4(fd: libc::c_int, peer: bool) -> Option<([u8; 4], u16)> {
    let mut addr = MaybeUninit::<libc::sockaddr_in>::zeroed();
    let mut len = size_of::<libc::sockaddr_in>() as libc::socklen_t;
    let rc = unsafe {
        if peer { libc::getpeername(fd, addr.as_mut_ptr().cast(), &mut len) }
        else { libc::getsockname(fd, addr.as_mut_ptr().cast(), &mut len) }
    };
    if rc != 0 || len as usize != size_of::<libc::sockaddr_in>() { return None; }
    let addr = unsafe { addr.assume_init() };
    if addr.sin_family as i32 != libc::AF_INET { return None; }
    Some((addr.sin_addr.s_addr.to_ne_bytes(), u16::from_be(addr.sin_port)))
}

fn ipv4_host(octets: [u8; 4], port: u16) -> String {
    format!("{}.{}.{}.{}:{}", octets[0], octets[1], octets[2], octets[3], port)
}

fn host_matches_local_socket(fd: libc::c_int, host: &str) -> bool {
    socket_ipv4(fd, false).is_some_and(|(ip, port)| host == ipv4_host(ip, port))
}

/// Firmware-resident static assets are borrowed directly (zero heap copy).
/// The redacted IPC JSON snapshot is the sole owned response buffer.
struct RouteResponse {
    code: &'static str,
    mime: &'static str,
    body: Cow<'static, [u8]>,
    content_encoding: Option<&'static str>,
    is_static_asset: bool,
    is_html: bool,
    allowed_methods: &'static str,
}

impl RouteResponse {
    fn json(code: &'static str, body: &'static [u8]) -> Self {
        Self { code, mime: "application/json; charset=utf-8", body: Cow::Borrowed(body),
               content_encoding: None, is_static_asset: false, is_html: false, allowed_methods: "" }
    }

    fn method_not_allowed(allowed_methods: &'static str) -> Self {
        let mut response = Self::json("405 Method Not Allowed", b"{\"error\":\"method_not_allowed\"}");
        response.allowed_methods = allowed_methods;
        response
    }
}

/// An authority is supplied only by a future independently audited TLS
/// endpoint after per-device secret provisioning. The existing plaintext
/// `handle_client` NEVER creates or passes one. Browser headers alone cannot
/// attest transport security. Test-only construction uses synthetic secrets.
#[allow(dead_code)]
struct AdminAuthority<'a> {
    device_secret: &'a [u8],
    expected_host: &'a str,
    expected_origin: &'a str,
    independently_secure_transport: bool,
}

fn decode_hex_32(raw: Option<&str>) -> Option<[u8; 32]> {
    let raw = raw?.as_bytes();
    if raw.len() != 64 { return None; }
    let mut out = [0u8; 32];
    for (idx, pair) in raw.chunks_exact(2).enumerate() {
        let nybble = |b: u8| match b {
            b'0'..=b'9' => Some(b - b'0'),
            b'a'..=b'f' => Some(b - b'a' + 10),
            _ => None,
        };
        out[idx] = (nybble(pair[0])? << 4) | nybble(pair[1])?;
    }
    Some(out)
}

impl AdminAuthority<'_> {
    fn authorizes(&self, req: &HttpRequest<'_>) -> bool {
        // Only exactly one HTTPS origin matching the supplied local authority.
        // No default password, proxy assertion header or AP-password shortcut.
        if !self.independently_secure_transport || self.device_secret.len() != 32
            || self.expected_origin != format!("https://{}", self.expected_host)
            || req.host != self.expected_host || req.origin != Some(self.expected_origin) {
            return false;
        }
        let Some(token) = decode_hex_32(req.admin_token) else { return false; };
        let Some(csrf) = decode_hex_32(req.csrf_token) else { return false; };
        if !bool::from(token.ct_eq(self.device_secret)) { return false; }
        let Ok(mut mac) = Hmac::<Sha256>::new_from_slice(self.device_secret) else { return false; };
        mac.update(b"catplay-admin-csrf-v1:");
        mac.update(self.expected_origin.as_bytes());
        mac.verify_slice(&csrf).is_ok()
    }
}

// Bound the admin listing separately from the 16-KiB status IPC payload.
const MAX_PROPS_RESPONSE: usize = 32 * 1024;

#[allow(dead_code)]
fn properties_response(props: &[props::Prop]) -> RouteResponse {
    let body = props::props_to_json(props).into_bytes();
    if body.len() > MAX_PROPS_RESPONSE {
        return RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}");
    }
    RouteResponse {
        code: "200 OK", mime: "application/json; charset=utf-8", body: Cow::Owned(body),
        content_encoding: None, is_static_asset: false, is_html: false, allowed_methods: "",
    }
}

/// All production manual server requests enter with no administrator authority.
fn route_request(req: &HttpRequest<'_>) -> RouteResponse {
    route_request_with_context(req, None, None)
}

#[allow(dead_code)]
fn route_request_with_admin(req: &HttpRequest<'_>, admin: Option<(&AdminAuthority<'_>, &mut props::PropStore)>) -> RouteResponse {
    route_request_with_context(req, admin, None)
}

/// Optional device-tools router. Default manual listener passes no context;
/// explicit AP-bound mode supplies read-only context for allowlisted GETs.
#[allow(dead_code)]
fn route_request_with_tools(req: &HttpRequest<'_>, tools: Option<&mut tools::DeviceToolsContext<'_>>) -> RouteResponse {
    route_request_with_context(req, None, tools)
}

/// Host-testable typed firmware route, deliberately unreachable from the
/// unencrypted manual WebServer. The future TLS/identity owner must provide
/// an independently authenticated authority before opting into writes.
#[allow(dead_code)]
fn route_request_with_context(
    req: &HttpRequest<'_>,
    admin: Option<(&AdminAuthority<'_>, &mut props::PropStore)>,
    tools: Option<&mut tools::DeviceToolsContext<'_>>,
) -> RouteResponse {
    if req.path == "/api/v1/status" {
        if req.method != "GET" {
            return RouteResponse::method_not_allowed("GET");
        }
        return match status::read_status() {
            Ok(body) => RouteResponse {
                code: "200 OK", mime: "application/json; charset=utf-8", body: Cow::Owned(body),
                content_encoding: None, is_static_asset: false, is_html: false, allowed_methods: "",
            },
            Err(()) => RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}"),
        };
    }
    if req.path == "/props" || req.path.starts_with("/prop/") {
        let Some((authority, store)) = admin else {
            return RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}");
        };
        if !authority.authorizes(req) {
            return RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}");
        }
        if req.path == "/props" && req.method == "GET" {
            return properties_response(store.all());
        }
        if let Some(name) = req.path.strip_prefix("/prop/") {
            if req.method == "GET" {
                let Some(prop) = store.all().iter().find(|prop| prop.name == name) else {
                    return RouteResponse::json("404 Not Found", b"{\"error\":\"not_found\"}");
                };
                return properties_response(core::slice::from_ref(prop));
            }
            if req.method == "PUT" {
                if req.content_type != Some("text/plain") {
                    return RouteResponse::json("415 Unsupported Media Type", b"{\"error\":\"unsupported_media_type\"}");
                }
                let Ok(value) = core::str::from_utf8(req.body) else {
                    return RouteResponse::json("400 Bad Request", b"{\"error\":\"invalid_value\"}");
                };
                return match store.set(name, value) {
                    Ok(value) => RouteResponse {
                        code: "200 OK", mime: "application/json; charset=utf-8",
                        body: Cow::Owned(serde_json::to_vec(&serde_json::json!({"normalized": value})).unwrap_or_default()),
                        content_encoding: None, is_static_asset: false, is_html: false, allowed_methods: "",
                    },
                    Err(_) => RouteResponse::json("400 Bad Request", b"{\"error\":\"invalid_value\"}"),
                };
            }
        }
        return RouteResponse::method_not_allowed(if req.path == "/props" { "GET" } else { "GET, PUT" });
    }
    if let Some(selection) = assets::select(req.path, req.accept_encoding) {
        if req.method != "GET" {
            return RouteResponse::method_not_allowed("GET");
        }
        return match selection {
            Ok(asset) => RouteResponse {
                code: "200 OK", mime: asset.mime, body: Cow::Borrowed(asset.bytes),
                content_encoding: asset.encoding, is_static_asset: true, is_html: asset.is_html, allowed_methods: "",
            },
            Err(()) => RouteResponse::json("406 Not Acceptable", b"{\"error\":\"not_acceptable\"}"),
        };
    }
    if let Some(tools_response) = tools::route(req, tools) {
        return tools_response;
    }
    RouteResponse::json("404 Not Found", b"{\"error\":\"not_found\"}")
}

fn find_header_terminator(buf: &[u8]) -> Option<usize> {
    if buf.len() < 4 {
        return None;
    }

    let mut i = 0usize;
    while i + 4 <= buf.len() {
        if &buf[i..i + 4] == b"\r\n\r\n" {
            return Some(i);
        }
        i += 1;
    }
    None
}

fn write_all(fd: libc::c_int, data: &[u8]) -> Result<(), Errno> {
    let mut off = 0usize;
    let start = monotonic_ms().ok_or(Errno(libc::EIO))?;
    while off < data.len() {
        if monotonic_ms().ok_or(Errno(libc::EIO))?.saturating_sub(start) >= DEADLINE_MS { return Err(Errno(libc::ETIMEDOUT)); }
        let n = unsafe { libc::write(fd, data[off..].as_ptr() as *const _, data.len() - off) };
        if n < 0 {
            return Err(Errno(unsafe { *libc::__errno_location() }));
        }
        if n == 0 {
            return Err(Errno(libc::EPIPE));
        }
        off += n as usize;
    }
    Ok(())
}

fn write_response_internal(fd: libc::c_int, resp: &RouteResponse) -> Result<(), Errno> {
    let vary = if resp.is_static_asset { "Vary: Accept-Encoding\r\n" } else { "" };
    let encoding = match resp.content_encoding {
        Some("br") => "Content-Encoding: br\r\n",
        Some("gzip") => "Content-Encoding: gzip\r\n",
        _ => "",
    };
    // The mobile-first page needs same-origin module JS and inline styles.
    // No inline JS, eval, remote connections, forms, frames or plugins.
    let csp = if resp.is_html {
        "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
    } else {
        "default-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    };
    let allow = match resp.allowed_methods {
        "GET" => "Allow: GET\r\n",
        "POST" => "Allow: POST\r\n",
        "GET, PUT" => "Allow: GET, PUT\r\n",
        _ => "",
    };
    // Cache only the content-hashed immutable JS: HTML and status can change,
    // must be revalidated, and must never be accidentally reused as stale UI.
    let cache = if resp.is_static_asset && !resp.is_html {
        "public, max-age=31536000, immutable"
    } else { "no-store" };
    let header = format!(
        "HTTP/1.1 {}\r\nContent-Type: {}\r\nContent-Length: {}\r\nCache-Control: {}\r\nX-Content-Type-Options: nosniff\r\nContent-Security-Policy: {}\r\n{}{}{}Connection: close\r\n\r\n",
        resp.code, resp.mime, resp.body.len(), cache, csp, allow, vary, encoding,
    );
    write_all(fd, header.as_bytes())?;
    write_all(fd, resp.body.as_ref())
}

fn write_response(fd: libc::c_int, status: &'static str, content_type: &'static str, body: &'static [u8]) -> Result<(), Errno> {
    let resp = RouteResponse { code: status, mime: content_type, body: Cow::Borrowed(body),
        content_encoding: None, is_static_asset: false, is_html: false, allowed_methods: "" };
    write_response_internal(fd, &resp)
}

#[cfg(test)]
mod tests {
    use super::{parse_http_request, read_request, route_request, write_response, write_response_internal};
    use super::{LocalDiagnostics, WebServer, SocketFd, socket_ipv4};
    use std::{fs, net::TcpStream, os::{fd::FromRawFd, unix::fs::PermissionsExt}, path::PathBuf};

    struct TempSnapshot(PathBuf);
    impl Drop for TempSnapshot {
        fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); }
    }

    // Real TCP and the production accept/handle/parser/route/writer path.
    // Only the bind address/interface, UID and private fixture path differ.
    #[test]
    fn local_diagnostics_listener_real_http() {
        let (now, boot_ms) = super::tools::read_boot_clock().unwrap();
        let tmp = TempSnapshot(std::env::temp_dir().join(std::format!(
            "catplay-listener-{}-{}", std::process::id(), boot_ms)));
        fs::create_dir(&tmp.0).unwrap();
        fs::set_permissions(&tmp.0, fs::Permissions::from_mode(0o700)).unwrap();
        let dir = std::ffi::CString::new(tmp.0.to_str().unwrap()).unwrap();
        let mut server = WebServer::bind(0, Some(c"lo"), Some(LocalDiagnostics {
            ip: [127, 0, 0, 1], snapshot_dir: std::boxed::Box::leak(dir.into_boxed_c_str()),
            expected_uid: unsafe { libc::geteuid() },
        })).unwrap();
        let (ip, port) = socket_ipv4(server.listen_fd.fd, false).unwrap();
        assert_eq!(ip, [127, 0, 0, 1]);
        let host = std::format!("127.0.0.1:{port}");
        let path = "/api/v1/diagnostics/audio/pipeline";
        let call = |server: &mut WebServer, method: &str, path: &str, headers: &str, expected: &str| {
            let raw = std::format!("{method} {path} HTTP/1.1\r\n{headers}\r\n");
            let mut client = TcpStream::connect(("127.0.0.1", port)).unwrap();
            client.set_read_timeout(Some(std::time::Duration::from_secs(5))).unwrap();
            client.write_all(raw.as_bytes()).unwrap();
            let fd = unsafe { libc::accept(server.listen_fd.fd, core::ptr::null_mut(), core::ptr::null_mut()) };
            assert!(fd >= 0);
            let accepted = SocketFd::new(fd);
            server.handle_client(fd);
            drop(accepted);
            let mut out = std::string::String::new();
            client.read_to_string(&mut out).unwrap();
            assert!(out.starts_with(expected), "{out}");
            assert!(out.contains("Cache-Control: no-store"), "{out}");
            assert!(!out.contains("Access-Control-Allow-Origin"), "{out}");
            out
        };
        let good = std::format!("Host: {host}\r\n");
        let same = std::format!("{good}Origin: http://{host}\r\n");
        let file = tmp.0.join("audio-pipeline-v1.json");
        let timestamp = time::OffsetDateTime::from_unix_timestamp(now).unwrap();
        let stamp = std::format!("{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z",
            timestamp.year(), timestamp.month() as u8, timestamp.day(), timestamp.hour(),
            timestamp.minute(), timestamp.second());
        let sample = std::format!(r#"{{"schema_version":1,"sampled_at":"{stamp}","sample_rate_hz":44100,"channels":2,"source_queued_ms":61,"output_queued_ms":42,"source_capacity_ms":171,"output_capacity_ms":42,"source_overflow_samples":0,"output_overflow_samples":3,"transferred_timeline_samples":4096,"transfer_ready":true}}"#);
        call(&mut server, "GET", path, &good, "HTTP/1.1 503");
        fs::write(&file, &sample).unwrap();
        fs::set_permissions(&file, fs::Permissions::from_mode(0o600)).unwrap();
        let out = call(&mut server, "GET", path, &same, "HTTP/1.1 200");
        assert!(out.contains(r#""source_queued_ms":61"#), "{out}");
        call(&mut server, "GET", "/api/v1/diagnostics/health", &good, "HTTP/1.1 200");
        call(&mut server, "GET", path, "Host: evil.example\r\n", "HTTP/1.1 403");
        call(&mut server, "GET", path, &std::format!("{good}Origin: http://evil.example\r\n"), "HTTP/1.1 403");
        call(&mut server, "GET", path, &std::format!("{good}Origin: https://{host}\r\n"), "HTTP/1.1 403");
        call(&mut server, "POST", path, &same, "HTTP/1.1 405");
        call(&mut server, "POST", "/api/v1/phones/identifiers", &same, "HTTP/1.1 403");
        call(&mut server, "POST", "/api/v1/phones/select", &same, "HTTP/1.1 403");
        call(&mut server, "POST", "/api/v1/actions/reboot-dongle", &same, "HTTP/1.1 403");
        call(&mut server, "GET", "/api/v1/actions", &same, "HTTP/1.1 503");
        call(&mut server, "GET", "/props", &same, "HTTP/1.1 403");
        fs::set_permissions(&file, fs::Permissions::from_mode(0o644)).unwrap();
        call(&mut server, "GET", path, &good, "HTTP/1.1 503");
        fs::set_permissions(&file, fs::Permissions::from_mode(0o600)).unwrap();
        fs::write(&file, sample.replace(&stamp, "2000-01-01T00:00:00Z")).unwrap();
        call(&mut server, "GET", path, &good, "HTTP/1.1 503");
        fs::write(&file, &sample).unwrap();
        let config = server.diagnostics.take().unwrap();
        call(&mut server, "GET", path, &good, "HTTP/1.1 503");
        server.diagnostics = Some(config);
        call(&mut server, "GET", path, &good, "HTTP/1.1 200");
        let uid = server.diagnostics.as_ref().unwrap().expected_uid;
        server.diagnostics.as_mut().unwrap().expected_uid = uid.wrapping_add(1);
        call(&mut server, "GET", path, &good, "HTTP/1.1 503");
        server.diagnostics.as_mut().unwrap().expected_uid = uid;

        // An actual connection from a different source address on the same
        // interface is refused even with a valid Host and same-origin header.
        let fd = unsafe { libc::socket(libc::AF_INET, libc::SOCK_STREAM, 0) };
        assert!(fd >= 0);
        let mut peer = unsafe { TcpStream::from_raw_fd(fd) };
        let address = |ip: [u8; 4], port: u16| {
            let mut addr: libc::sockaddr_in = unsafe { core::mem::zeroed() };
            addr.sin_family = libc::AF_INET as _;
            addr.sin_port = port.to_be();
            addr.sin_addr.s_addr = u32::from_ne_bytes(ip);
            addr
        };
        let source = address([127, 0, 0, 2], 0);
        let dest = address([127, 0, 0, 1], port);
        let len = core::mem::size_of::<libc::sockaddr_in>() as libc::socklen_t;
        assert_eq!(unsafe { libc::bind(fd, (&source as *const libc::sockaddr_in).cast(), len) }, 0);
        assert_eq!(unsafe { libc::connect(fd, (&dest as *const libc::sockaddr_in).cast(), len) }, 0);
        peer.set_read_timeout(Some(std::time::Duration::from_secs(5))).unwrap();
        peer.write_all(std::format!("GET {path} HTTP/1.1\r\n{same}\r\n").as_bytes()).unwrap();
        let fd = unsafe { libc::accept(server.listen_fd.fd, core::ptr::null_mut(), core::ptr::null_mut()) };
        assert!(fd >= 0);
        let accepted = SocketFd::new(fd);
        assert_eq!(socket_ipv4(fd, true).unwrap().0, [127,0,0,2]);
        server.handle_client(fd);
        drop(accepted);
        let mut out = std::string::String::new();
        peer.read_to_string(&mut out).unwrap();
        assert!(out.starts_with("HTTP/1.1 403"), "{out}");

        fs::remove_file(&file).unwrap();
        std::os::unix::fs::symlink("/dev/null", &file).unwrap();
        call(&mut server, "GET", path, &good, "HTTP/1.1 503");
    }

    #[test]
    fn diagnostics_scope_is_exact() {
        let config = LocalDiagnostics { ip: [192, 168, 50, 2],
            snapshot_dir: c"/run/catplay", expected_uid: 0 };
        assert!(config.accepts(config.ip, [192, 168, 50, 100]));
        for peer in [[192,168,50,0], [192,168,50,2], [192,168,50,255],
            [192,168,52,100], [10,0,0,1], [127,0,0,1]] {
            assert!(!config.accepts(config.ip, peer));
        }
        assert!(!config.accepts([192,168,50,3], [192,168,50,100]));
        assert!(WebServer::bind(0, Some(c"catplay-none"), Some(config)).is_err());
        for path in ["/props", "/api/v1/actions", "/api/v1/phones/identifiers",
            "/api/v1/phones/select", "/api/v1/diagnostics/new"] {
            assert!(!super::optional_read_only_path(path));
        }
    }

    use std::borrow::Cow;
    use std::{io::{Read, Write}, os::{fd::AsRawFd, unix::net::UnixStream}, vec::Vec};

    fn get(path: &str) -> Vec<u8> {
        std::format!("GET {path} HTTP/1.1\r\nHost: 192.168.50.2:8080\r\n\r\n").into_bytes()
    }

    #[test]
    fn parse_chrome_like_get() {
        let req = b"GET /props HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nConnection: keep-alive\r\n\r\n";
        let parsed = parse_http_request(req).unwrap();
        assert_eq!(parsed.method, "GET");
        assert_eq!(parsed.path, "/props");
        assert_eq!(parsed.host, "192.168.50.2:8080");
        assert!(parsed.body.is_empty());
    }

    #[test]
    fn unauthorized_property_reads_and_writes_are_always_denied() {
        for request in [
            get("/props"),
            get("/prop/personal-data"),
            b"PUT /prop/volume HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nOrigin: http://192.168.50.2:8080\r\nX-Admin-Token: fake\r\nContent-Length: 2\r\n\r\n42".to_vec(),
        ] {
            let parsed = parse_http_request(&request).expect("valid HTTP fixture");
            let response = route_request(&parsed);
            assert_eq!(response.code, "403 Forbidden");
            assert_eq!(response.mime, "application/json; charset=utf-8");
            assert_eq!(response.body.as_ref(), b"{\"error\":\"forbidden\"}");
        }
    }

    #[test]
    fn status_is_only_get_and_homepage_has_no_write_ui() {
        let post = b"POST /api/v1/status HTTP/1.1\r\nHost: 192.168.50.2:8080\r\n\r\n";
        assert_eq!(route_request(&parse_http_request(post).unwrap()).code, "405 Method Not Allowed");
        let home = get("/");
        let response = route_request(&parse_http_request(&home).unwrap());
        assert!(response.mime.starts_with("text/html"));
        assert!(response.is_static_asset && response.is_html);
        assert!(matches!(response.body, Cow::Borrowed(_)));
        let html = core::str::from_utf8(response.body.as_ref()).unwrap();
        assert!(html.contains("CatPlay"));
        assert!(html.contains("./assets/admin-FSlsVAA-.js"));
        assert!(!html.contains("innerHTML"));
        assert!(!html.contains("PUT /prop/"));
    }

    fn fixture_admin_store() -> (std::path::PathBuf, super::props::PropStore) {
        use std::os::unix::fs::PermissionsExt;
        let id = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
        let dir = std::env::temp_dir().join(std::format!("catplay-admin-route-{}-{id}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        let defs = dir.join("definitions.tsv");
        std::fs::write(&defs, "volume\tint\t0:10\t5\nactive\tbool\t-\ttrue\n").unwrap();
        let private_values = dir.join("props.tsv");
        let private_path = std::boxed::Box::leak(private_values.to_string_lossy().into_owned().into_boxed_str());
        let store = super::props::PropStore::load_with_paths(defs.to_str().unwrap(), private_path);
        (dir, store)
    }

    fn admin_request(method: &str, path: &str, body: &[u8], origin: &str,
        secret_hex: &str, csrf_hex: &str, content_type: &str) -> Vec<u8> {
        let prefix = std::format!("{method} {path} HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nOrigin: {origin}\r\nX-Admin-Token: {secret_hex}\r\nX-CSRF-Token: {csrf_hex}\r\nContent-Type: {content_type}\r\nContent-Length: {}\r\n\r\n", body.len());
        let mut req = prefix.into_bytes();
        req.extend_from_slice(body);
        req
    }

    fn test_csrf_hex(secret: &[u8], origin: &str) -> std::string::String {
        use hmac::Mac;
        let mut mac = <hmac::Hmac<sha2::Sha256> as Mac>::new_from_slice(secret).unwrap();
        mac.update(b"catplay-admin-csrf-v1:");
        mac.update(origin.as_bytes());
        mac.finalize().into_bytes().iter().map(|b| std::format!("{b:02x}")).collect()
    }

    #[test]
    fn oversized_authenticated_property_json_response_is_unavailable() {
        let oversized = super::props::Prop { name: "x".into(),
            ty: super::props::PropType::String { min_len: 0, max_len: 32768 },
            value: "A".repeat(32768) };
        let response = super::properties_response(&[oversized]);
        assert_eq!(response.code, "503 Service Unavailable");
        assert_eq!(response.body.as_ref(), b"{\"error\":\"unavailable\"}");
    }

    #[test]
    fn dormant_admin_route_requires_injected_secure_authority_and_persists_typed_writes() {
        let (dir, mut store) = fixture_admin_store();
        let secret = [0xa5u8; 32];
        let origin = "https://192.168.50.2:8080";
        let token = "a5".repeat(32);
        let csrf = test_csrf_hex(&secret, origin);
        let authority = super::AdminAuthority { device_secret: &secret,
            expected_host: "192.168.50.2:8080", expected_origin: origin,
            independently_secure_transport: true };
        let raw = admin_request("PUT", "/prop/volume", b"8", origin, &token, &csrf, "text/plain");
        let req = parse_http_request(&raw).unwrap();
        // The real plaintext listener always passes None, even when headers
        // happen to match a future test authority.
        assert_eq!(route_request(&req).code, "403 Forbidden");
        assert_eq!(store.get("volume"), Some("5"));
        let saved = super::route_request_with_admin(&req, Some((&authority, &mut store)));
        assert_eq!(saved.code, "200 OK");
        assert_eq!(saved.body.as_ref(), b"{\"normalized\":\"8\"}");
        assert_eq!(store.get("volume"), Some("8"));
        let private_snapshot = std::fs::read_to_string(dir.join("props.tsv")).unwrap();
        assert!(private_snapshot.contains("volume\tint\t0:10\t8"));
        let all_req = admin_request("GET", "/props", b"", origin, &token, &csrf, "text/plain");
        let all = super::route_request_with_admin(&parse_http_request(&all_req).unwrap(), Some((&authority, &mut store)));
        assert_eq!(all.code, "200 OK");
        assert!(std::str::from_utf8(all.body.as_ref()).unwrap().contains("\"name\":\"volume\""));
        let one_req = admin_request("GET", "/prop/volume", b"", origin, &token, &csrf, "text/plain");
        let one = super::route_request_with_admin(&parse_http_request(&one_req).unwrap(), Some((&authority, &mut store)));
        assert_eq!(one.code, "200 OK");
        assert!(std::str::from_utf8(one.body.as_ref()).unwrap().contains("\"value\":\"8\""));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn dormant_admin_route_denies_missing_transport_origin_token_csrf_and_invalid_values() {
        let (dir, mut store) = fixture_admin_store();
        let secret = [0xa5u8; 32];
        let origin = "https://192.168.50.2:8080";
        let token = "a5".repeat(32);
        let csrf = test_csrf_hex(&secret, origin);
        for (this_origin, this_token, this_csrf, secure, expected) in [
            (origin, token.as_str(), csrf.as_str(), false, "403 Forbidden"),
            ("http://192.168.50.2:8080", token.as_str(), csrf.as_str(), true, "403 Forbidden"),
            (origin, "00", csrf.as_str(), true, "403 Forbidden"),
            (origin, token.as_str(), "00", true, "403 Forbidden"),
            (origin, token.as_str(), csrf.as_str(), true, "200 OK"),
        ] {
            let req_raw = admin_request("PUT", "/prop/volume", b"8", this_origin, this_token, this_csrf, "text/plain");
            let req = parse_http_request(&req_raw).unwrap();
            let authority = super::AdminAuthority { device_secret: &secret,
                expected_host: "192.168.50.2:8080", expected_origin: origin,
                independently_secure_transport: secure };
            let result = super::route_request_with_admin(&req, Some((&authority, &mut store)));
            assert_eq!(result.code, expected);
        }
        // Even with the synthetic secure authority, typed constraints and
        // MIME checks are applied before persistent mutation.
        let authority = super::AdminAuthority { device_secret: &secret,
            expected_host: "192.168.50.2:8080", expected_origin: origin,
            independently_secure_transport: true };
        for (path, data, mime, status) in [
            ("/prop/volume", b"999".as_slice(), "text/plain", "400 Bad Request"),
            ("/prop/not-allowed", b"2".as_slice(), "text/plain", "400 Bad Request"),
            ("/prop/volume", b"2".as_slice(), "application/json", "415 Unsupported Media Type"),
            ("/prop/volume", b"\xff".as_slice(), "text/plain", "400 Bad Request"),
        ] {
            let raw = admin_request("PUT", path, data, origin, &token, &csrf, mime);
            let req = parse_http_request(&raw).unwrap();
            assert_eq!(super::route_request_with_admin(&req, Some((&authority, &mut store))).code, status);
        }
        assert_eq!(store.get("volume"), Some("8"));
        assert!(parse_http_request(b"GET /props HTTP/1.1\r\nHost: local\r\nOrigin: https://local\r\nOrigin: https://local\r\n\r\n").is_none());
        assert!(parse_http_request(b"GET /props HTTP/1.1\r\nHost: local\r\nX-Admin-Token: a\r\nX-Admin-Token: a\r\n\r\n").is_none());
        assert!(parse_http_request(b"GET /props HTTP/1.1\r\nHost: local\r\nX-CSRF-Token: a\r\nX-CSRF-Token: a\r\n\r\n").is_none());
        assert!(parse_http_request(b"PUT /prop/volume HTTP/1.1\r\nHost: local\r\nContent-Type: text/plain\r\nContent-Type: text/plain\r\nContent-Length: 1\r\n\r\n2").is_none());
        let raw = admin_request("POST", "/prop/volume", b"", origin, &token, &csrf, "text/plain");
        let method = super::route_request_with_admin(&parse_http_request(&raw).unwrap(), Some((&authority, &mut store)));
        assert_eq!(method.code, "405 Method Not Allowed");
        assert_eq!(method.allowed_methods, "GET, PUT");
        let raw = admin_request("POST", "/props", b"", origin, &token, &csrf, "text/plain");
        let method = super::route_request_with_admin(&parse_http_request(&raw).unwrap(), Some((&authority, &mut store)));
        assert_eq!(method.code, "405 Method Not Allowed");
        assert_eq!(method.allowed_methods, "GET");
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn malformed_and_smuggled_requests_fail_closed() {
        let bad: &[&[u8]] = &[
            b"GET / HTTP/1.0\r\nHost: local\r\n\r\n",
            b"GET / HTTP/1.1\r\n\r\n",
            b"GET / HTTP/1.1\r\nHost: local\r\nHost: evil\r\n\r\n",
            b"GET / HTTP/1.1\r\nHost: local\r\nContent-Length: 1\r\n\r\nx",
            b"GET / HTTP/1.1\r\nHost: local\r\nTransfer-Encoding: chunked\r\n\r\n",
            b"PUT /prop/volume HTTP/1.1\r\nHost: local\r\n\r\n",
            b"PUT /prop/volume HTTP/1.1\r\nHost: local\r\nContent-Length: 257\r\n\r\n",
            b"PUT /prop/volume HTTP/1.1\r\nHost: local\r\nContent-Length: 1\r\nContent-Length: 1\r\n\r\na",
            b"PUT /prop/volume HTTP/1.1\r\nHost: local\r\nContent-Length: 01\r\n\r\na",
            b"PUT /prop/volume HTTP/1.1\r\nHost: local\r\nContent-Length: 1\r\n\r\n",
            b"GET /api%2fv1/status HTTP/1.1\r\nHost: local\r\n\r\n",
            b"GET / HTTP/1.1\r\nHost: \xff\r\n\r\n",
            b"GET / HTTP/1.1\r\n Host: local\r\n\r\n",
            b"GET / HTTP/1.1\r\nHost: local\r\n\r\nGET / HTTP/1.1\r\nHost: local\r\n\r\n",
        ];
        for &raw in bad {
            assert!(parse_http_request(raw).is_none(), "unexpected accept: {:?}", raw);
        }
    }

    #[test]
    fn duplicate_accept_encoding_is_rejected_at_parser() {
        assert!(parse_http_request(b"GET / HTTP/1.1\r\nHost: local\r\nAccept-Encoding: br\r\nAccept-Encoding: gzip\r\n\r\n").is_none());
    }

    #[test]
    fn static_asset_socketpair_headers_body_and_policy() {
        for (path, accept, encoding, mime, body) in [
            ("/", "gzip, deflate", Some("gzip"), "text/html; charset=utf-8", super::assets::select("/", Some("gzip")).unwrap().unwrap().bytes),
            ("/assets/admin-FSlsVAA-.js", "br;q=1,gzip;q=0.4", Some("br"), "text/javascript; charset=utf-8", super::assets::select("/assets/admin-FSlsVAA-.js", Some("br")).unwrap().unwrap().bytes),
        ] {
            let raw = std::format!("GET {path} HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nAccept-Encoding: {accept}\r\n\r\n");
            let req = parse_http_request(raw.as_bytes()).unwrap();
            let response = route_request(&req);
            assert_eq!(response.code, "200 OK");
            assert_eq!(response.mime, mime);
            assert_eq!(response.content_encoding, encoding);
            assert!(matches!(response.body, Cow::Borrowed(_)));
            assert_eq!(response.body.as_ref(), body);
            let (out, mut client) = UnixStream::pair().unwrap();
            write_response_internal(out.as_raw_fd(), &response).unwrap();
            out.shutdown(std::net::Shutdown::Write).unwrap();
            let mut full = Vec::new();
            client.read_to_end(&mut full).unwrap();
            let sep = full.windows(4).position(|v| v == b"\r\n\r\n").unwrap();
            let headers = std::str::from_utf8(&full[..sep]).unwrap();
            assert!(headers.contains("Vary: Accept-Encoding\r\n"));
            assert!(headers.contains(&std::format!("Content-Encoding: {}\r\n", encoding.unwrap())));
            assert!(headers.contains(&std::format!("Content-Length: {}\r\n", body.len())));
            assert!(headers.contains(&std::format!("Content-Type: {}\r\n", mime)));
            assert!(headers.contains("X-Content-Type-Options: nosniff"));
            if path == "/" {
                assert!(headers.contains("Cache-Control: no-store"));
                assert!(headers.contains("script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'"));
            } else {
                assert!(headers.contains("Cache-Control: public, max-age=31536000, immutable"));
                assert!(headers.contains("default-src 'none'; base-uri"));
            }
            assert_eq!(&full[sep+4..], body);
        }
    }

    #[test]
    fn unicode_byte_boundary_is_not_indexed_as_utf8() {
        assert!(parse_http_request(b"GET / HTTP/1.1\r\nHost: local\r\ncontent-length\xe9: 1\r\n\r\nx").is_none());
        assert!(parse_http_request(b"GET / HTTP/1.1\r\nHost: local\r\nContent-Length: 18446744073709551616\r\n\r\n").is_none());
    }

    #[test]
    fn unix_socketpair_request_reader_no_network_listener() {
        let (socket, mut client) = UnixStream::pair().unwrap();
        let req = get("/api/v1/status");
        client.write_all(&req).unwrap();
        let mut out = [0u8; 8192];
        let len = read_request(socket.as_raw_fd(), &mut out).unwrap();
        assert_eq!(&out[..len], req);
    }

    #[test]
    fn unix_socketpair_partial_header_has_bounded_timeout() {
        let (socket, mut client) = UnixStream::pair().unwrap();
        client.write_all(b"GET /api/v1/status HTTP/1.1\r\nHost:").unwrap();
        let mut out = [0u8; 8192];
        let start = std::time::Instant::now();
        assert!(read_request(socket.as_raw_fd(), &mut out).is_none());
        assert!(start.elapsed().as_secs() < 2);
    }

    #[test]
    fn socketpair_response_includes_security_headers() {
        let (out, mut peer) = UnixStream::pair().unwrap();
        write_response(out.as_raw_fd(), "503 Service Unavailable", "application/json; charset=utf-8", b"{}").unwrap();
        out.shutdown(std::net::Shutdown::Write).unwrap();
        let mut body = std::string::String::new();
        peer.read_to_string(&mut body).unwrap();
        assert!(body.starts_with("HTTP/1.1 503 Service Unavailable\r\n"));
        assert!(body.contains("Content-Length: 2\r\n"));
        assert!(body.contains("Cache-Control: no-store\r\n"));
        assert!(body.contains("X-Content-Type-Options: nosniff\r\n"));
        assert!(body.contains("default-src 'none'"));
        assert!(!body.contains("Access-Control-Allow-Origin"));
        assert!(body.ends_with("\r\n\r\n{}"));

        let (out, mut peer) = UnixStream::pair().unwrap();
        write_response_internal(out.as_raw_fd(), &super::RouteResponse::method_not_allowed("GET")).unwrap();
        out.shutdown(std::net::Shutdown::Write).unwrap();
        let mut body = std::string::String::new();
        peer.read_to_string(&mut body).unwrap();
        assert!(body.contains("Allow: GET\r\n"));
    }
}
