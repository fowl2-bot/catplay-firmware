extern crate alloc;
extern crate libc;

use alloc::{borrow::Cow, format, string::String};
use core::ffi::CStr;
use core::mem::{MaybeUninit, size_of};
mod assets;
mod ota;
mod phone;
pub mod props;
mod status;
pub mod tls;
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
    props: props::PropStore,
    actions: Option<tools::QuickActionsController>,
    /// Production-only nl80211 AP station-disconnect monitor (#1111).
    wifi_monitor: Option<tools::wifi_monitor::WifiDisconnectProducer>,
    /// Production-only background alternate FIT slot validation (#1111).
    fallback_scanner: Option<tools::FallbackScanner>,
    /// Default-off A/B OTA state; live backend is gated by ota_write_enabled.
    ota: ota::OtaService,
    /// Receiver IPC directory; `/persist` outside tests.
    persist_dir: &'static str,
    /// Host tests cannot boot into recovery.
    #[cfg(test)]
    test_recovery: bool,
}

/// Never inferred from HTTP headers or the wildcard listener.
#[derive(Clone, Copy)]
struct LocalDiagnostics {
    ip: [u8; 4],
    snapshot_dir: &'static CStr,
    expected_uid: libc::uid_t,
    /// Optional resolved real sysfs UDC directory (fixed class entry only).
    usb_udc_dir: Option<&'static CStr>,
    /// Explicit production-only live host probes (firmware/wifi/recovery).
    live_sources: bool,
    /// Enable real local quick-action handlers (production local listener only).
    actions_enabled: bool,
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
        "/api/v1/media/now-playing" |
        "/api/v1/media/album-art" |
        "/api/v1/diagnostics/bt-metrics" | "/api/v1/diagnostics/unknown-protocol" |
        "/api/v1/diagnostics/wifi" | "/api/v1/firmware" |
        "/api/v1/firmware/update/status" |
        "/api/v1/diagnostics/usb" | "/api/v1/diagnostics/audio" |
        "/api/v1/diagnostics/audio/pipeline" | "/api/v1/diagnostics/health" |
        "/api/v1/diagnostics/audio/negotiation" |
        "/api/v1/diagnostics/system" | "/api/v1/diagnostics/recovery" |
        "/api/v1/diagnostics/logs" | "/api/v1/phones" | "/api/v1/actions")
}

/// User preferences that turn off a device-tools surface. They are not
/// authentication: they only add a denial in front of every existing gate.
/// Read per request from the live store, so a saved change applies at once.
/// Only an explicit `false` disables; a missing definition keeps it enabled.
/// `/api/v1/diagnostics/audio/negotiation` is deliberately not behind
/// `allow_log_export`: like the other audio snapshots it carries only fixed
/// labels and format bit masks, no log text or identifiers.
fn disabled_by_preference(props: &props::PropStore, path: &str) -> bool {
    let key = if path == "/api/v1/phones/identifiers" {
        "allow_phone_identifiers"
    } else if path == "/api/v1/diagnostics/logs" {
        "allow_log_export"
    } else if path == "/api/v1/actions" || path.starts_with("/api/v1/actions/") {
        "allow_quick_actions"
    } else {
        return false;
    };
    props.get(key) == Some("false")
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
    firmware_manifest: Option<&'a str>,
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
            usb_udc_dir: tools::resolve_production_udc_dir(),
            live_sources: true,
            actions_enabled: true,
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

            let actions = diagnostics.filter(|d| d.actions_enabled).map(|_| {
                let mut ctrl = tools::QuickActionsController::new(
                    tools::ActionPreconditions::for_platform(
                        &crate::boot::boot_platform::BootPlatform::detect(),
                    ),
                );
                for action in tools::QuickActionId::ALL {
                    ctrl.enable_handler(action, true);
                }
                ctrl
            });
            let wifi_monitor = diagnostics.filter(|d| d.live_sources).map(|_| {
                tools::wifi_monitor::WifiDisconnectProducer::new(c"/sys/class/net/wlan0/ifindex")
            });
            let fallback_scanner = diagnostics.filter(|d| d.live_sources)
                .map(|_| tools::FallbackScanner::new());
            let props = props::PropStore::load();
            // Construction only selects the backend; no MTD I/O happens until
            // an explicitly enabled and fully verified POST reaches apply().
            let ota = ota::OtaService::production();
            Ok(Self {
                listen_fd: SocketFd::new(fd),
                diagnostics,
                props,
                actions,
                wifi_monitor,
                fallback_scanner,
                ota,
                persist_dir: phone::PERSIST_DIR,
                #[cfg(test)]
                test_recovery: false,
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

    /// Block until a client is ready, servicing the disconnect monitor so its
    /// kernel queue is drained between requests. Retry the subscription once
    /// per second until wlan0/nl80211 exist. Without a monitor, accept blocks.
    fn wait_for_client(&mut self) {
        let Some(monitor) = self.wifi_monitor.as_mut() else { return };
        loop {
            monitor.service();
            let mut fds = [
                libc::pollfd { fd: self.listen_fd.fd, events: libc::POLLIN, revents: 0 },
                libc::pollfd { fd: monitor.poll_fd().unwrap_or(-1), events: libc::POLLIN, revents: 0 },
            ];
            let timeout = if monitor.pending() { 1000 } else { -1 };
            let ready = unsafe { libc::poll(fds.as_mut_ptr(), fds.len() as libc::nfds_t, timeout) };
            if ready > 0 && fds[0].revents != 0 { return; }
        }
    }

    fn run(&mut self) -> ! {
        loop {
            self.wait_for_client();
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
        let local = socket_ipv4(cfd, false);
        let peer = socket_ipv4(cfd, true);
        let expected_local_host = local.map(|(ip, port)| ipv4_host(ip, port));
        let route_available = match (self.diagnostics, local, peer) {
            (Some(config), Some((local_ip, _)), Some((peer_ip, _))) => {
                config.accepts(local_ip, peer_ip)
            }
            _ => false,
        };
        let ota_gate = OtaReadGate {
            expected_local_host: expected_local_host.as_deref(),
            route_available,
            ota_write_enabled: self.props.get("ota_write_enabled") == Some("true"),
        };
        let req_buf = match read_request_vec(cfd, &ota_gate) {
            Ok(v) => v,
            Err(ReadError::TooLarge) => {
                let _ = write_response(cfd, "413 Payload Too Large", "application/json; charset=utf-8", b"{\"error\":\"upload_too_large\"}");
                return;
            }
            Err(ReadError::Forbidden) => {
                let _ = write_response(cfd, "403 Forbidden", "application/json; charset=utf-8", b"{\"error\":\"forbidden\"}");
                return;
            }
            Err(ReadError::OtaDisabled) => {
                let _ = write_response(cfd, "503 Service Unavailable", "application/json; charset=utf-8", b"{\"error\":\"ota_disabled\"}");
                return;
            }
            Err(ReadError::UnsupportedMediaType) => {
                let _ = write_response(cfd, "415 Unsupported Media Type", "application/json; charset=utf-8", b"{\"error\":\"unsupported_media_type\"}");
                return;
            }
            Err(ReadError::InvalidManifest) => {
                let _ = write_response(cfd, "400 Bad Request", "application/json; charset=utf-8", b"{\"error\":\"invalid_manifest\"}");
                return;
            }
            Err(ReadError::BadRequest) => {
                let _ = write_response(cfd, "400 Bad Request", "text/plain; charset=utf-8", b"bad request");
                return;
            }
        };

        let req = match parse_http_request(&req_buf) {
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
        // Open-access writes are still bound to the served local origin: reject
        // any write whose Origin is present and not http://<local socket>.
        if req.method != "GET" && req.origin.is_some_and(|origin| {
            !origin_matches_local_socket(cfd, origin)
        }) {
            let _ = write_response(cfd, "403 Forbidden", "application/json; charset=utf-8", b"{\"error\":\"forbidden\"}");
            return;
        }
        if matches!(req.method, "PUT" | "POST") && self.recovery_rejects(&req) {
            let _ = write_response(
                cfd,
                "409 Conflict",
                "application/json; charset=utf-8",
                b"{\"error\":\"not_persisted_in_recovery\"}",
            );
            return;
        }
        let response = self.route_client(cfd, &req);
        if response.code == "200 OK" && req.method == "PUT" && req.path == "/prop/ssh_enabled" {
            let enabled = crate::boot::BootUltra::ssh_enabled_from_value(self.props.get("ssh_enabled"));
            if let Err(err) = crate::boot::BootUltra::apply_ssh_setting(enabled) {
                crate::dmesg!("[web] ERROR: applying SSH setting failed: {err}");
            }
        }
        let _ = write_response_internal(cfd, &response);
    }

    fn recovery_rejects(&self, req: &HttpRequest<'_>) -> bool {
        #[cfg(test)]
        if self.test_recovery {
            return crate::boot::BootUltra::recovery_blocks_persisted_config_write(true, req.method, req.path);
        }
        crate::boot::BootUltra::persisted_config_write_rejected(req.method, req.path)
    }

    /// Phone control and device name, on either listener. Only the command
    /// POST is a device action, so only it follows `allow_quick_actions`.
    fn route_phone(&self, req: &HttpRequest<'_>) -> RouteResponse {
        if req.method == "POST" && req.path == phone::CONTROL_PATH
            && self.props.get("allow_quick_actions") == Some("false") {
            return RouteResponse::json("403 Forbidden", b"{\"error\":\"disabled_by_preference\"}");
        }
        phone::route(req, self.persist_dir)
    }

    fn route_client(&mut self, cfd: libc::c_int, req: &HttpRequest<'_>) -> RouteResponse {
        let is_props = req.path == "/props" || req.path.starts_with("/prop/");
        if let Some(config) = self.diagnostics {
            let forbidden = || RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}");
            let Some((local, port)) = socket_ipv4(cfd, false) else { return forbidden(); };
            let Some((peer, _)) = socket_ipv4(cfd, true) else { return forbidden(); };
            let host = ipv4_host(local, port);
            if !config.accepts(local, peer) || req.host != host ||
                req.origin.is_some_and(|o| o != format!("http://{}", host)) {
                return forbidden();
            }
            if is_props {
                return route_request_with_context(req, None, Some(&mut self.props));
            }
            if phone::handles(req.path) {
                return self.route_phone(req);
            }
            if req.path == tls::STATUS_PATH {
                return tls::status_response(req.method, self.persist_dir);
            }
            if disabled_by_preference(&self.props, req.path) {
                return RouteResponse::json("403 Forbidden", b"{\"error\":\"disabled_by_preference\"}");
            }
            let is_action = req.path == "/api/v1/actions"
                || req.path.starts_with("/api/v1/actions/");
            // The identifier disclosure and firmware update are the only
            // non-action POSTs given a device context; each route enforces
            // its own confirmation/freshness or local write gates.
            let is_identifiers = req.path == "/api/v1/phones/identifiers";
            let is_firmware_update = req.path == ota::UPDATE_PATH;
            let is_firmware_reboot = req.path == ota::REBOOT_PATH;
            if (req.method != "GET" || !optional_read_only_path(req.path))
                && !is_action && !is_identifiers && !is_firmware_update
                && !is_firmware_reboot {
                return route_request_with_context(req, None, None);
            }
            let Ok((now_unix, now_monotonic_ms)) = tools::read_boot_clock() else {
                return RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}");
            };
            let wifi_disconnects = self.wifi_monitor.as_mut().and_then(|m| m.disconnects());
            let ota_write_enabled = self.props.get("ota_write_enabled") == Some("true");
            let mut ctx = tools::DeviceToolsContext {
                expected_local_host: &host, now_unix, now_monotonic_ms,
                snapshot_dir: Some(config.snapshot_dir),
                usb_udc_dir: config.usb_udc_dir,
                phone_session_only: true,
                phone_identifiers_enabled: config.live_sources,
                expected_uid: config.expected_uid,
                platform_radio: Some(crate::Radio::detect()),
                live_host_diagnostics: config.live_sources,
                wifi_disconnects,
                event_ring: None,
                headunit_json: None, now_playing_json: None,
                bt_metrics_json: None, unknown_protocol_json: None,
                wifi_json: None, firmware_json: None,
                actions: self.actions.as_mut(),
                fallback_scanner: self.fallback_scanner.as_mut(),
                ota_write_enabled,
                ota: Some(&mut self.ota),
            };
            return route_request_with_context(req, Some(&mut ctx), Some(&mut self.props));
        }
        if phone::handles(req.path) {
            return self.route_phone(req);
        }
        if req.path == tls::STATUS_PATH {
            return tls::status_response(req.method, self.persist_dir);
        }
        route_request_with_context(req, None, Some(&mut self.props))
    }
}

const MAX_HEADERS: usize = 4096;
const MAX_BODY: usize = 256;
const MAX_REQUEST_BYTES: usize = MAX_HEADERS + 4 + ota::MAX_UPLOAD_BYTES;
const OTA_READ_DEADLINE_MS: i64 = 60_000;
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
    firmware_manifest: Option<&'a str>,
}

#[derive(Clone, Copy)]
enum HeaderError {
    Invalid,
    TooLarge,
}

fn parse_headers_checked(raw: &[u8]) -> Result<HeaderFields<'_>, HeaderError> {
    let invalid = || HeaderError::Invalid;
    if raw.len() > MAX_HEADERS { return Err(invalid()); }
    let text = core::str::from_utf8(raw).map_err(|_| invalid())?;
    if !text.is_ascii() || text.contains('\0') { return Err(invalid()); }
    let mut lines = text.split("\r\n");
    let mut words = lines.next().ok_or_else(invalid)?.split(' ');
    let method = words.next().ok_or_else(invalid)?;
    let path = words.next().ok_or_else(invalid)?;
    if words.next().ok_or_else(invalid)? != "HTTP/1.1" || words.next().is_some() { return Err(invalid()); }
    if method.is_empty() || method.len() > 12 || !method.bytes().all(|b| b.is_ascii_uppercase()) {
        return Err(invalid());
    }
    if !path.starts_with('/') || path.len() > 256 || path.bytes().any(|b| {
        !(33..=126).contains(&b) || b == b'%' || b == b'?' || b == b'#' || b == b'\\'
    }) { return Err(invalid()); }
    let mut host = None;
    let mut content_length = None;
    let mut accept_encoding = None;
    let mut origin = None;
    let mut admin_token = None;
    let mut csrf_token = None;
    let mut action_header = None;
    let mut content_type = None;
    let mut firmware_manifest = None;
    let is_ota_update = method == "POST" && path == ota::UPDATE_PATH;
    for line in lines {
        if line.is_empty() || line.starts_with(' ') || line.starts_with('\t') { return Err(invalid()); }
        let (name, value) = line.split_once(':').ok_or_else(invalid)?;
        if name.is_empty() || !name.bytes().all(|b| b.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~".contains(&b)) {
            return Err(invalid());
        }
        let value = value.trim_matches(' ');
        if value.len() > 512 || value.bytes().any(|b| b < 32 || b == 127) { return Err(invalid()); }
        if name.eq_ignore_ascii_case("host") {
            if host.is_some() || value.is_empty() { return Err(invalid()); }
            host = Some(value);
        } else if name.eq_ignore_ascii_case("content-length") {
            if content_length.is_some() || value.is_empty()
                || !value.bytes().all(|b| b.is_ascii_digit())
                || (value.len() > 1 && value.starts_with('0')) { return Err(invalid()); }
            if value.len() > 8 {
                return Err(if is_ota_update { HeaderError::TooLarge } else { invalid() });
            }
            let parsed = value.parse::<usize>().map_err(|_| invalid())?;
            let limit = if method == "POST" && path == phone::CONTROL_PATH {
                phone::MAX_CONTROL_BODY
            } else if is_ota_update {
                ota::MAX_UPLOAD_BYTES
            } else {
                MAX_BODY
            };
            if parsed > limit {
                return Err(if is_ota_update { HeaderError::TooLarge } else { invalid() });
            }
            content_length = Some(parsed);
        } else if name.eq_ignore_ascii_case("accept-encoding") {
            if accept_encoding.replace(value).is_some() { return Err(invalid()); }
        } else if name.eq_ignore_ascii_case("origin") {
            if origin.replace(value).is_some() { return Err(invalid()); }
        } else if name.eq_ignore_ascii_case("x-admin-token") {
            if admin_token.replace(value).is_some() { return Err(invalid()); }
        } else if name.eq_ignore_ascii_case("x-csrf-token") {
            if csrf_token.replace(value).is_some() { return Err(invalid()); }
        } else if name.eq_ignore_ascii_case("x-catplay-action") {
            if action_header.replace(value).is_some() { return Err(invalid()); }
        } else if name.eq_ignore_ascii_case("content-type") {
            if content_type.replace(value).is_some() { return Err(invalid()); }
        } else if name.eq_ignore_ascii_case(ota::MANIFEST_HEADER) {
            if firmware_manifest.replace(value).is_some() { return Err(invalid()); }
        } else if name.eq_ignore_ascii_case("transfer-encoding") { return Err(invalid()); }
    }
    let host = host.ok_or_else(invalid)?;
    if method == "PUT" && content_length.is_none() { return Err(invalid()); }
    if !matches!(method, "PUT" | "POST") && content_length.unwrap_or(0) != 0 { return Err(invalid()); }
    Ok(HeaderFields { method, path, host, content_length, accept_encoding,
        origin, admin_token, csrf_token, action_header, content_type,
        firmware_manifest })
}

fn parse_headers(raw: &[u8]) -> Option<HeaderFields<'_>> {
    parse_headers_checked(raw).ok()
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

#[cfg(test)]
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

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum ReadError {
    BadRequest,
    TooLarge,
    Forbidden,
    OtaDisabled,
    UnsupportedMediaType,
    InvalidManifest,
}

struct OtaReadGate<'a> {
    expected_local_host: Option<&'a str>,
    route_available: bool,
    ota_write_enabled: bool,
}

/// Enforce the OTA route's authorization, capability, media-type and manifest
/// header gates from headers alone, before the body buffer is grown or the
/// longer upload deadline is enabled. The later route handler repeats every
/// check; this is the early fail-closed read boundary.
fn ota_read_preflight(
    header: &HeaderFields<'_>,
    gate: &OtaReadGate<'_>,
) -> Result<(), ReadError> {
    let is_update = header.method == "POST" && header.path == ota::UPDATE_PATH;
    let is_reboot = header.method == "POST" && header.path == ota::REBOOT_PATH;
    if !is_update && !is_reboot {
        return Ok(());
    }
    let Some(expected) = gate.expected_local_host else {
        return Err(ReadError::Forbidden);
    };
    if !tools::is_local_management_host(expected) || header.host != expected {
        return Err(ReadError::Forbidden);
    }
    let expected_http = format!("http://{expected}");
    if header.origin != Some(expected_http.as_str()) || header.action_header != Some("1") {
        return Err(ReadError::Forbidden);
    }
    if !gate.route_available {
        return Err(ReadError::Forbidden);
    }
    if !gate.ota_write_enabled {
        return Err(ReadError::OtaDisabled);
    }
    if is_update {
        if !ota::is_octet_stream_content_type(header.content_type) {
            return Err(ReadError::UnsupportedMediaType);
        }
        if header.firmware_manifest.is_none() {
            return Err(ReadError::InvalidManifest);
        }
    }
    Ok(())
}

#[derive(Clone, Copy)]
struct ReadDeadlines {
    normal_ms: i64,
    ota_ms: i64,
}

/// Read one bounded request into a heap buffer. Normal requests stay small;
/// only an authorized and enabled OTA update route may grow to
/// `MAX_UPLOAD_BYTES` (16 MiB) and gets a longer absolute deadline for the
/// upload. All route gates are checked from parsed headers before resizing
/// the buffer or extending the deadline. Never allocates beyond the parsed
/// Content-Length and never accepts trailing bytes.
fn read_request_vec(
    fd: libc::c_int,
    gate: &OtaReadGate<'_>,
) -> Result<alloc::vec::Vec<u8>, ReadError> {
    read_request_vec_with_deadlines(
        fd,
        gate,
        ReadDeadlines {
            normal_ms: DEADLINE_MS,
            ota_ms: OTA_READ_DEADLINE_MS,
        },
    )
}

fn read_request_vec_with_deadlines(
    fd: libc::c_int,
    gate: &OtaReadGate<'_>,
    deadlines: ReadDeadlines,
) -> Result<alloc::vec::Vec<u8>, ReadError> {
    if !set_client_timeouts(fd) { return Err(ReadError::BadRequest); }
    let start = monotonic_ms().ok_or(ReadError::BadRequest)?;
    let mut buf = alloc::vec![0u8; MAX_HEADERS + 4];
    let mut off = 0usize;
    let mut expected: Option<usize> = None;
    let mut deadline_ms = deadlines.normal_ms;
    loop {
        if expected.is_none() {
            if monotonic_ms().ok_or(ReadError::BadRequest)? - start >= deadline_ms {
                return Err(ReadError::BadRequest);
            }
            if off >= buf.len() { return Err(ReadError::BadRequest); }
            let n = unsafe { libc::read(fd, buf[off..].as_mut_ptr().cast(), buf.len() - off) };
            if n <= 0 { return Err(ReadError::BadRequest); }
            off += n as usize;
            if let Some(h_end) = find_header_terminator(&buf[..off]) {
                let header = match parse_headers_checked(&buf[..h_end]) {
                    Ok(header) => header,
                    Err(HeaderError::TooLarge) => return Err(ReadError::TooLarge),
                    Err(HeaderError::Invalid) => return Err(ReadError::BadRequest),
                };
                ota_read_preflight(&header, gate)?;
                let total = h_end
                    .checked_add(4)
                    .and_then(|v| v.checked_add(header.content_length.unwrap_or(0)))
                    .ok_or(ReadError::BadRequest)?;
                if total > MAX_REQUEST_BYTES { return Err(ReadError::TooLarge); }
                if header.method == "POST" && header.path == ota::UPDATE_PATH {
                    deadline_ms = deadlines.ota_ms;
                }
                expected = Some(total);
                if total > buf.len() {
                    buf.resize(total, 0);
                }
            } else if off > MAX_HEADERS + 4 {
                return Err(ReadError::BadRequest);
            }
        }
        if let Some(total) = expected {
            if off > total { return Err(ReadError::BadRequest); }
            if off == total {
                buf.truncate(total);
                return Ok(buf);
            }
            if monotonic_ms().ok_or(ReadError::BadRequest)? - start >= deadline_ms {
                return Err(ReadError::BadRequest);
            }
            let n = unsafe {
                libc::read(fd, buf[off..total].as_mut_ptr().cast(), total - off)
            };
            if n <= 0 { return Err(ReadError::BadRequest); }
            off += n as usize;
        }
    }
}

fn parse_http_request(buf: &[u8]) -> Option<HttpRequest<'_>> {
    if buf.len() > MAX_REQUEST_BYTES { return None; }
    let header_end = find_header_terminator(buf)?;
    let header = parse_headers(&buf[..header_end])?;
    let body = &buf[header_end + 4..];
    if body.len() != header.content_length.unwrap_or(0) { return None; }
    Some(HttpRequest { method: header.method, path: header.path, body, host: header.host,
        accept_encoding: header.accept_encoding, origin: header.origin,
        admin_token: header.admin_token, csrf_token: header.csrf_token,
        action_header: header.action_header, content_type: header.content_type,
        firmware_manifest: header.firmware_manifest })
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

fn origin_matches_host(origin: &str, host: &str) -> bool {
    origin == format!("http://{host}")
}

fn origin_matches_local_socket(fd: libc::c_int, origin: &str) -> bool {
    socket_ipv4(fd, false).is_some_and(|(ip, port)| {
        origin_matches_host(origin, &ipv4_host(ip, port))
    })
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

fn is_plain_text_content_type(value: Option<&str>) -> bool {
    let Some(raw) = value else { return false; };
    let mut parts = raw.split(';');
    if !parts.next().is_some_and(|mime| mime.trim().eq_ignore_ascii_case("text/plain")) {
        return false;
    }
    for param in parts {
        let param = param.trim();
        if param.is_empty() || param.eq_ignore_ascii_case("charset=utf-8") {
            continue;
        }
        return false;
    }
    true
}

/// Request routing entrypoint used by tests without a property store.
#[allow(dead_code)]
fn route_request(req: &HttpRequest<'_>) -> RouteResponse {
    route_request_with_context(req, None, None)
}

/// Optional device-tools router. Explicit AP-bound mode supplies read-only
/// context for allowlisted GETs.
#[allow(dead_code)]
fn route_request_with_tools(req: &HttpRequest<'_>, tools: Option<&mut tools::DeviceToolsContext<'_>>) -> RouteResponse {
    route_request_with_context(req, tools, None)
}

/// Host-testable typed firmware route. Per the explicit open-access decision
/// (#991), the plaintext local WebUI listener receives the property store
/// directly (no login/authority); Host header validation still applies before
/// routing. The Host check is enforced in `handle_client`/`route_client`.
#[allow(dead_code)]
fn route_request_with_context(
    req: &HttpRequest<'_>,
    tools: Option<&mut tools::DeviceToolsContext<'_>>,
    properties: Option<&mut props::PropStore>,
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
        let Some(store) = properties else {
            return RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}");
        };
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
                if props::is_local_provision_only(name) {
                    return RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}");
                }
                if !is_plain_text_content_type(req.content_type) {
                    return RouteResponse::json("415 Unsupported Media Type", b"{\"error\":\"unsupported_media_type\"}");
                }
                let Ok(value) = core::str::from_utf8(req.body) else {
                    return RouteResponse::json("400 Bad Request", b"{\"error\":\"invalid_value\"}");
                };
                return match store.set(name, value) {
                    Ok(value) => RouteResponse {
                        // The shipped admin bundle expects the plain normalized
                        // value (not JSON): its save handler validates this body
                        // directly as bool/int/string/enum.
                        code: "200 OK", mime: "text/plain; charset=utf-8",
                        body: Cow::Owned(value.as_bytes().to_vec()),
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

fn http_date(unix: i64) -> Option<String> {
    let dt = time::OffsetDateTime::from_unix_timestamp(unix).ok()?;
    let weekday = match dt.weekday() {
        time::Weekday::Monday => "Mon",
        time::Weekday::Tuesday => "Tue",
        time::Weekday::Wednesday => "Wed",
        time::Weekday::Thursday => "Thu",
        time::Weekday::Friday => "Fri",
        time::Weekday::Saturday => "Sat",
        time::Weekday::Sunday => "Sun",
    };
    let month = match dt.month() {
        time::Month::January => "Jan",
        time::Month::February => "Feb",
        time::Month::March => "Mar",
        time::Month::April => "Apr",
        time::Month::May => "May",
        time::Month::June => "Jun",
        time::Month::July => "Jul",
        time::Month::August => "Aug",
        time::Month::September => "Sep",
        time::Month::October => "Oct",
        time::Month::November => "Nov",
        time::Month::December => "Dec",
    };
    let year = dt.year();
    if !(1970..=9999).contains(&year) { return None; }
    Some(format!(
        "{weekday}, {:02} {month} {year:04} {:02}:{:02}:{:02} GMT",
        dt.day(), dt.hour(), dt.minute(), dt.second()
    ))
}

fn write_response_internal(fd: libc::c_int, resp: &RouteResponse) -> Result<(), Errno> {
    let date = tools::read_boot_clock().ok().and_then(|(now, _)| http_date(now));
    let date_header = date.map_or_else(String::new, |d| format!("Date: {d}\r\n"));
    let vary = if resp.is_static_asset { "Vary: Accept-Encoding\r\n" } else { "" };
    let encoding = match resp.content_encoding {
        Some("br") => "Content-Encoding: br\r\n",
        Some("gzip") => "Content-Encoding: gzip\r\n",
        _ => "",
    };
    // The mobile-first page needs same-origin module JS and inline styles.
    // No inline JS, eval, remote connections, forms, frames or plugins.
    let csp = if resp.is_html {
        "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; img-src blob:; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
    } else {
        "default-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    };
    let allow = match resp.allowed_methods {
        "GET" => "Allow: GET\r\n",
        "POST" => "Allow: POST\r\n",
        "GET, PUT" => "Allow: GET, PUT\r\n",
        "PUT" => "Allow: PUT\r\n",
        "GET, POST" => "Allow: GET, POST\r\n",
        _ => "",
    };
    // Cache only the content-hashed immutable JS: HTML and status can change,
    // must be revalidated, and must never be accidentally reused as stale UI.
    let cache = if resp.is_static_asset && !resp.is_html {
        "public, max-age=31536000, immutable"
    } else { "no-store" };
    let header = format!(
        "HTTP/1.1 {}\r\n{date_header}Content-Type: {}\r\nContent-Length: {}\r\nCache-Control: {}\r\nX-Content-Type-Options: nosniff\r\nContent-Security-Policy: {}\r\n{}{}{}Connection: close\r\n\r\n",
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
    use super::{http_date, parse_http_request, read_request, route_request, write_response, write_response_internal};
    use super::{LocalDiagnostics, WebServer, SocketFd, socket_ipv4};
    use std::{fs, net::TcpStream, os::{fd::FromRawFd, unix::fs::PermissionsExt}, path::PathBuf};

    struct TempSnapshot(PathBuf);
    impl Drop for TempSnapshot {
        fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); }
    }

    #[test]
    fn http_date_is_standard_and_supports_unsynced_epoch_clock() {
        assert_eq!(http_date(0).unwrap(), "Thu, 01 Jan 1970 00:00:00 GMT");
        assert_eq!(http_date(1_700_000_000).unwrap(), "Tue, 14 Nov 2023 22:13:20 GMT");
        assert!(http_date(-1).is_none());
    }

    // #1132: no TLS state may change the plaintext listener.
    #[test]
    fn plain_http_is_unchanged_for_every_tls_state() {
        let tmp = TempSnapshot(std::env::temp_dir().join(std::format!(
            "catplay-tls-http-{}", std::process::id())));
        let config = tmp.0.join("c2a_config");
        fs::create_dir_all(&config).unwrap();
        let mut server = WebServer::bind(0, None, None).unwrap();
        server.persist_dir = std::boxed::Box::leak(std::string::String::from(
            tmp.0.to_str().unwrap()).into_boxed_str());
        let (_, port) = socket_ipv4(server.listen_fd.fd, false).unwrap();
        let mut get = |path: &str| {
            let raw = std::format!("GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n");
            let mut client = TcpStream::connect(("127.0.0.1", port)).unwrap();
            client.write_all(raw.as_bytes()).unwrap();
            let fd = unsafe { libc::accept(server.listen_fd.fd, core::ptr::null_mut(), core::ptr::null_mut()) };
            assert!(fd >= 0);
            let accepted = SocketFd::new(fd);
            server.handle_client(fd);
            drop(accepted);
            let mut out = Vec::new();
            client.read_to_end(&mut out).unwrap();
            assert!(out.starts_with(b"HTTP/1.1 200 OK"), "{path}");
            out
        };
        let body = |out: Vec<u8>| out[out.windows(4).position(|w| w == b"\r\n\r\n").unwrap() + 4..].to_vec();
        let page = body(get("/"));
        let pem = |label: &str| std::format!("-----BEGIN {label}-----\nQUJD\n-----END {label}-----\n");
        for (cert, reason) in [
            (None, "missing"),
            (Some("garbage".into()), "malformed_certificate"),
            (Some(pem("CERTIFICATE")), "ready"),
        ] {
            if let Some(cert) = cert {
                fs::write(config.join("tls_cert.pem"), cert).unwrap();
                fs::write(config.join("tls_key.pem"), pem("PRIVATE KEY")).unwrap();
                fs::set_permissions(config.join("tls_key.pem"), fs::Permissions::from_mode(0o600)).unwrap();
            }
            assert_eq!(body(get("/")), page, "{reason}");
            let status = std::string::String::from_utf8(body(get("/api/v1/tls"))).unwrap();
            assert!(status.contains(&std::format!("\"reason\":\"{reason}\"")), "{status}");
        }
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
            usb_udc_dir: None,
            live_sources: false,
            actions_enabled: false,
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
        let props_out = call(&mut server, "GET", "/props", &same, "HTTP/1.1 200");
        assert!(props_out.contains("\"name\":\"ssh_enabled\""), "{props_out}");
        assert!(props_out.contains("\"value\":\"true\""), "{props_out}");
        call(&mut server, "GET", "/props", "Host: evil.example\r\n", "HTTP/1.1 403");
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
    fn local_diagnostics_supported_sources_and_fail_closed() {
        let (now, boot_ms) = super::tools::read_boot_clock().unwrap();
        let tmp = TempSnapshot(std::env::temp_dir().join(std::format!(
            "catplay-live-wiring-{}-{}", std::process::id(), boot_ms)));
        fs::create_dir(&tmp.0).unwrap();
        fs::set_permissions(&tmp.0, fs::Permissions::from_mode(0o700)).unwrap();
        let dir = std::ffi::CString::new(tmp.0.to_str().unwrap()).unwrap();

        let udc = tmp.0.join("udc");
        fs::create_dir(&udc).unwrap();
        fs::set_permissions(&udc, fs::Permissions::from_mode(0o700)).unwrap();
        fs::write(udc.join("state"), b"configured\n").unwrap();
        fs::write(udc.join("current_speed"), b"high-speed\n").unwrap();
        let udc_c = std::ffi::CString::new(udc.to_str().unwrap()).unwrap();
        let udc_leak = std::boxed::Box::leak(udc_c.into_boxed_c_str());

        let mut server = WebServer::bind(0, Some(c"lo"), Some(LocalDiagnostics {
            ip: [127, 0, 0, 1], snapshot_dir: std::boxed::Box::leak(dir.into_boxed_c_str()),
            expected_uid: unsafe { libc::geteuid() }, usb_udc_dir: Some(udc_leak),
            live_sources: false,
            actions_enabled: false,
        })).unwrap();
        let (_, port) = socket_ipv4(server.listen_fd.fd, false).unwrap();
        let host = std::format!("127.0.0.1:{port}");
        let good = std::format!("Host: {host}\r\n");
        let same = std::format!("{good}Origin: http://{host}\r\n");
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
            assert!(out.contains("Date: "), "{out}");
            assert!(!out.contains("Access-Control-Allow-Origin"), "{out}");
            assert!(!out.contains(tmp.0.to_str().unwrap()), "{out}");
            out
        };

        let timestamp = time::OffsetDateTime::from_unix_timestamp(now).unwrap();
        let stamp = std::format!("{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z",
            timestamp.year(), timestamp.month() as u8, timestamp.day(), timestamp.hour(),
            timestamp.minute(), timestamp.second());
        let write_private = |name: &str, body: &str| {
            let path = tmp.0.join(name);
            fs::write(&path, body).unwrap();
            fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
        };

        for path in [
            "/api/v1/events", "/api/v1/diagnostics/headunit",
            "/api/v1/diagnostics/audio", "/api/v1/diagnostics/audio/pipeline",
            "/api/v1/diagnostics/system", "/api/v1/phones",
        ] {
            call(&mut server, "GET", path, &same, "HTTP/1.1 503");
        }
        // Health comes from the real host boot clock without a producer file.
        call(&mut server, "GET", "/api/v1/diagnostics/health", &good, "HTTP/1.1 200");
        // Live USB attributes come only from the explicitly wired real directory.
        let usb_out = call(&mut server, "GET", "/api/v1/diagnostics/usb", &good, "HTTP/1.1 200");
        assert!(usb_out.contains(r#""enumeration":"configured""#), "{usb_out}");
        assert!(usb_out.contains(r#""speed":"high""#), "{usb_out}");

        let status_template = r#"{"schema_version":1,"captured_at":"STAMP","source":{"availability":"available","last_transition_at":null},"revisions":{"engine":"v851se","firmware":null},"links":{"car_usb":"connected","phone_session":"connected","bluetooth":"unknown","wifi":"unknown"},"displays":{"main":"unknown","alternate":"unsupported","negotiated":{"width_px":null,"height_px":null,"max_fps":null,"dpi":null}},"platform":{"board_id":"v851se","soc":"Allwinner-V851S","radio":null,"ram_bytes":67108864},"acceptance":{"target_artifacts_verified":true,"root_medium_verified":false,"recovery_verified":null},"last_error":{"code":null,"origin":null}}"#;
        write_private("status-v1.json", &status_template.replace("STAMP", &stamp));
        write_private("events-v1.json", r#"{"schema_version":1,"truncated":false,"events":[{"seq":1,"uptime_ms":1,"source":"usb","state":"connected","reason":"none"}]}"#);
        write_private(
            "headunit-v1.json",
            &r#"{"schema_version":1,"car_observed_at":"STAMP","displays":[],"displays_truncated":false,"hid_devices_count":1,"hid_devices_truncated":false,"car_enabled":{"alt_screen":true,"hevc":false,"view_areas":true,"corner_masks":false,"vehicle_state_protocol":true,"session_management":false},"phone_negotiated":null}"#
                .replace("STAMP", &stamp),
        );
        write_private(
            "audio-v1.json",
            &r#"{"schema_version":1,"sampled_at":"STAMP","stream":"active","output_route":"headunit","input_route":"unknown","ducking":"unknown","sample_rate_hz":44100,"channels":2,"buffer_ms":null,"underruns":null,"overruns":null}"#
                .replace("STAMP", &stamp),
        );
        write_private(
            "audio-pipeline-v1.json",
            &r#"{"schema_version":1,"sampled_at":"STAMP","sample_rate_hz":44100,"channels":2,"source_queued_ms":61,"output_queued_ms":42,"source_capacity_ms":171,"output_capacity_ms":42,"source_overflow_samples":0,"output_overflow_samples":3,"transferred_timeline_samples":4096,"transfer_ready":true}"#
                .replace("STAMP", &stamp),
        );
        let system_template = r#"{"schema_version":1,"sampled_at":"STAMP","mem_total_bytes":67108864,"mem_available_bytes":33554432,"swap_total_bytes":0,"swap_free_bytes":0,"process_rss_bytes":8388608,"process_rss_peak_bytes":10485760,"uptime_seconds":422,"load_1":0.53,"load_5":1.25,"load_15":2.5}"#;
        write_private("system-v1.json", &system_template.replace("STAMP", &stamp));

        let events_out = call(&mut server, "GET", "/api/v1/events", &good, "HTTP/1.1 200");
        assert!(events_out.contains(r#""seq":1"#), "{events_out}");
        let headunit_out = call(&mut server, "GET", "/api/v1/diagnostics/headunit", &good, "HTTP/1.1 200");
        assert!(headunit_out.contains(r#""hid_devices_count":1"#), "{headunit_out}");
        let audio_out = call(&mut server, "GET", "/api/v1/diagnostics/audio", &good, "HTTP/1.1 200");
        assert!(audio_out.contains(r#""stream":"active""#), "{audio_out}");
        let pipeline_out = call(&mut server, "GET", "/api/v1/diagnostics/audio/pipeline", &good, "HTTP/1.1 200");
        assert!(pipeline_out.contains(r#""source_queued_ms":61"#), "{pipeline_out}");
        let system_out = call(&mut server, "GET", "/api/v1/diagnostics/system", &good, "HTTP/1.1 200");
        assert!(system_out.contains("\r\nDate: "), "{system_out}");
        assert!(system_out.contains(r#""mem_total_bytes":67108864"#), "{system_out}");
        assert!(system_out.contains(r#""load_15":2.5"#), "{system_out}");
        let system_body = system_out.split_once("\r\n\r\n").unwrap().1;
        let system_doc: serde_json::Value = serde_json::from_str(system_body).unwrap();
        let system_obj = system_doc.as_object().unwrap();
        assert_eq!(system_obj.len(), 12);
        for key in [
            "schema_version", "sampled_at", "mem_total_bytes", "mem_available_bytes",
            "swap_total_bytes", "swap_free_bytes", "process_rss_bytes",
            "process_rss_peak_bytes", "uptime_seconds", "load_1", "load_5", "load_15",
        ] {
            assert!(system_obj.contains_key(key), "missing {key}");
        }
        let phones_out = call(&mut server, "GET", "/api/v1/phones", &good, "HTTP/1.1 200");
        assert!(phones_out.contains(r#""session":"connected""#), "{phones_out}");
        assert!(phones_out.contains(r#""can_select":false"#), "{phones_out}");
        assert!(!phones_out.contains("device_id") && !phones_out.contains("phone_name"), "{phones_out}");

        // Unsupported producers and write/action surfaces stay fail-closed.
        for path in [
            "/api/v1/diagnostics/wifi", "/api/v1/firmware",
            "/api/v1/diagnostics/recovery", "/api/v1/actions",
        ] {
            call(&mut server, "GET", path, &same, "HTTP/1.1 503");
        }
        call(&mut server, "POST", "/api/v1/events", &same, "HTTP/1.1 405");
        call(&mut server, "POST", "/api/v1/diagnostics/system", &same, "HTTP/1.1 405");
        call(&mut server, "POST", "/api/v1/phones/identifiers", &same, "HTTP/1.1 403");
        call(&mut server, "POST", "/api/v1/phones/select", &same, "HTTP/1.1 403");
        call(&mut server, "GET", "/api/v1/phones", "Host: evil.example\r\n", "HTTP/1.1 403");
        call(&mut server, "GET", "/api/v1/phones", &std::format!("{good}Origin: http://evil.example\r\n"), "HTTP/1.1 403");

        // Stale producer data fails closed without leaking paths.
        write_private("status-v1.json", &status_template.replace("STAMP", "2000-01-01T00:00:00Z"));
        call(&mut server, "GET", "/api/v1/phones", &good, "HTTP/1.1 503");
        write_private("status-v1.json", &status_template.replace("STAMP", &stamp));
        call(&mut server, "GET", "/api/v1/phones", &good, "HTTP/1.1 200");
        write_private("headunit-v1.json", &r#"{"schema_version":1,"car_observed_at":"2000-01-01T00:00:00Z","displays":[],"displays_truncated":false,"hid_devices_count":1,"hid_devices_truncated":false,"car_enabled":{"alt_screen":true,"hevc":false,"view_areas":true,"corner_masks":false,"vehicle_state_protocol":true,"session_management":false},"phone_negotiated":null}"#);
        call(&mut server, "GET", "/api/v1/diagnostics/headunit", &good, "HTTP/1.1 503");
        write_private("system-v1.json", &system_template.replace("STAMP", "2000-01-01T00:00:00Z"));
        call(&mut server, "GET", "/api/v1/diagnostics/system", &good, "HTTP/1.1 503");
        write_private("system-v1.json", &system_template.replace("STAMP", &stamp));
        call(&mut server, "GET", "/api/v1/diagnostics/system", &good, "HTTP/1.1 200");

        // A broken USB source must not fall back to a stale snapshot or invented data.
        fs::write(udc.join("state"), b"").unwrap();
        call(&mut server, "GET", "/api/v1/diagnostics/usb", &good, "HTTP/1.1 503");
        let uid = server.diagnostics.as_ref().unwrap().expected_uid;
        server.diagnostics.as_mut().unwrap().expected_uid = uid.wrapping_add(1);
        write_private("audio-v1.json", &r#"{"schema_version":1,"sampled_at":"STAMP","stream":"active","output_route":"headunit","input_route":"unknown","ducking":"unknown","sample_rate_hz":44100,"channels":2,"buffer_ms":null,"underruns":null,"overruns":null}"#.replace("STAMP", &stamp));
        call(&mut server, "GET", "/api/v1/diagnostics/audio", &good, "HTTP/1.1 503");
    }

    // Production listener: identifiers are disclosed only when the live
    // producer is wired, and only for a confirmed same-origin POST of a
    // fresh private snapshot. Every refusal keeps identifiers out of the body.
    #[test]
    fn production_listener_discloses_identifiers_only_with_live_sources() {
        let (now, boot_ms) = super::tools::read_boot_clock().unwrap();
        let tmp = TempSnapshot(std::env::temp_dir().join(std::format!(
            "catplay-identifiers-{}-{}", std::process::id(), boot_ms)));
        fs::create_dir(&tmp.0).unwrap();
        fs::set_permissions(&tmp.0, fs::Permissions::from_mode(0o700)).unwrap();
        let dir = std::ffi::CString::new(tmp.0.to_str().unwrap()).unwrap();
        let mut server = WebServer::bind(0, Some(c"lo"), Some(LocalDiagnostics {
            ip: [127, 0, 0, 1], snapshot_dir: std::boxed::Box::leak(dir.into_boxed_c_str()),
            expected_uid: unsafe { libc::geteuid() }, usb_udc_dir: None,
            live_sources: false, actions_enabled: false,
        })).unwrap();
        let (_, port) = socket_ipv4(server.listen_fd.fd, false).unwrap();
        let host = std::format!("127.0.0.1:{port}");
        let origin = std::format!("http://{host}");
        let call = |server: &mut WebServer, host: &str, origin: &str, action: &str, body: &str| {
            let raw = std::format!("POST /api/v1/phones/identifiers HTTP/1.1\r\nHost: {host}\r\n\
                Origin: {origin}\r\nX-CatPlay-Action: {action}\r\nContent-Type: application/json\r\n\
                Content-Length: {}\r\n\r\n{body}", body.len());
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
            assert!(out.contains("Cache-Control: no-store"), "{out}");
            out
        };
        let stamp_at = |t: i64| {
            let ts = time::OffsetDateTime::from_unix_timestamp(t).unwrap();
            std::format!("{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z", ts.year(), ts.month() as u8,
                ts.day(), ts.hour(), ts.minute(), ts.second())
        };
        let file = tmp.0.join("phone-identifiers-v1.json");
        let write = |stamp: &str| {
            fs::write(&file, std::format!(r#"{{"schema_version":1,"sampled_at":"{stamp}","phones":[{{"slot":1,"name":"Synthetic","model":null,"bluetooth_mac":"02:00:00:00:00:01","wifi_mac":null,"device_id":"fixture-id"}}]}}"#)).unwrap();
            fs::set_permissions(&file, fs::Permissions::from_mode(0o600)).unwrap();
        };
        let confirm = r#"{"confirm":true}"#;
        let leaks = |out: &str| out.contains("fixture-id") || out.contains("02:00:00:00:00:01");
        write(&stamp_at(now));

        // Negative: without the live producer the gate stays closed.
        let out = call(&mut server, &host, &origin, "1", confirm);
        assert!(out.starts_with("HTTP/1.1 403") && !leaks(&out), "{out}");

        server.diagnostics.as_mut().unwrap().live_sources = true;
        let out = call(&mut server, &host, &origin, "1", confirm);
        assert!(out.starts_with("HTTP/1.1 200"), "{out}");
        assert!(out.contains(r#""device_id":"fixture-id""#), "{out}");
        for (h, o, a, b, expected) in [
            ("evil.example", origin.as_str(), "1", confirm, "HTTP/1.1 403"),
            (host.as_str(), "http://evil.example", "1", confirm, "HTTP/1.1 403"),
            (host.as_str(), origin.as_str(), "0", confirm, "HTTP/1.1 403"),
            (host.as_str(), origin.as_str(), "1", r#"{"confirm":false}"#, "HTTP/1.1 400"),
        ] {
            let out = call(&mut server, h, o, a, b);
            assert!(out.starts_with(expected) && !leaks(&out), "{out}");
        }

        // Stale and missing snapshots are unavailable, never cached.
        write(&stamp_at(now - 3600));
        let out = call(&mut server, &host, &origin, "1", confirm);
        assert!(out.starts_with("HTTP/1.1 503") && !leaks(&out), "{out}");
        fs::remove_file(&file).unwrap();
        let out = call(&mut server, &host, &origin, "1", confirm);
        assert!(out.starts_with("HTTP/1.1 503") && !leaks(&out), "{out}");
    }

    #[test]
    fn now_playing_route_enforces_local_diagnostics_methods_headers_and_fail_closed() {
        let (now, boot_ms) = super::tools::read_boot_clock().unwrap();
        let tmp = TempSnapshot(std::env::temp_dir().join(std::format!(
            "catplay-now-playing-{}-{}", std::process::id(), boot_ms)));
        fs::create_dir(&tmp.0).unwrap();
        fs::set_permissions(&tmp.0, fs::Permissions::from_mode(0o700)).unwrap();
        let dir = std::ffi::CString::new(tmp.0.to_str().unwrap()).unwrap();
        let mut server = WebServer::bind(0, Some(c"lo"), Some(LocalDiagnostics {
            ip: [127, 0, 0, 1], snapshot_dir: std::boxed::Box::leak(dir.into_boxed_c_str()),
            expected_uid: unsafe { libc::geteuid() }, usb_udc_dir: None,
            live_sources: false, actions_enabled: false,
        })).unwrap();
        let (_, port) = socket_ipv4(server.listen_fd.fd, false).unwrap();
        let host = std::format!("127.0.0.1:{port}");
        let origin = std::format!("http://{host}");
        let good = std::format!("Host: {host}\r\n");
        let same = std::format!("{good}Origin: {origin}\r\n");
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
            assert!(out.contains("X-Content-Type-Options: nosniff"), "{out}");
            assert!(out.contains("Content-Type: application/json; charset=utf-8"), "{out}");
            assert!(!out.contains("Access-Control-Allow-Origin"), "{out}");
            assert!(!out.contains(tmp.0.to_str().unwrap()), "{out}");
            out
        };
        let path = "/api/v1/media/now-playing";
        let file = tmp.0.join("now-playing-v1.json");
        let valid = |sampled_ms: u64| std::format!(
            r#"{{"schema_version":1,"title":"SECRET-TITLE-8f2d","artist":"SECRET-ARTIST-8f2d","album":"SECRET-ALBUM-8f2d","playback_state":"playing","duration_ms":180000,"elapsed_ms":42000,"sampled_at":{sampled_ms}}}"#
        );
        let now_ms = u64::try_from(now).unwrap() * 1000;
        let write_private = |body: &str| {
            fs::write(&file, body).unwrap();
            fs::set_permissions(&file, fs::Permissions::from_mode(0o600)).unwrap();
        };
        let set_mtime = |secs: i64| {
            std::fs::File::open(&file).unwrap()
                .set_modified(std::time::SystemTime::UNIX_EPOCH + std::time::Duration::from_secs(secs as u64))
                .unwrap();
        };

        call(&mut server, "GET", path, &good, "HTTP/1.1 503");
        write_private(&valid(now_ms));
        let ok = call(&mut server, "GET", path, &good, "HTTP/1.1 200");
        assert!(ok.contains(r#""title":"SECRET-TITLE-8f2d""#), "{ok}");
        assert!(ok.contains(r#""source":"iap2""#), "{ok}");
        assert!(ok.contains(r#""playback_status":"playing""#), "{ok}");
        assert!(!ok.contains("sampled_at") && !ok.contains("schema_version"), "{ok}");

        let denied_host = call(&mut server, "GET", path, "Host: evil.example\r\n", "HTTP/1.1 403");
        assert!(!denied_host.contains("SECRET-TITLE"), "{denied_host}");
        let denied_origin = call(&mut server, "GET", path,
            &std::format!("{good}Origin: http://evil.example\r\n"), "HTTP/1.1 403");
        assert!(!denied_origin.contains("SECRET-TITLE"), "{denied_origin}");
        let post = call(&mut server, "POST", path, &same, "HTTP/1.1 405");
        assert!(post.contains("Allow: GET\r\n"), "{post}");
        assert!(!post.contains("SECRET-TITLE"), "{post}");

        let secret_corrupt = r#"{"title":"SECRET-TITLE-8f2d""#;
        write_private(secret_corrupt);
        let corrupt = call(&mut server, "GET", path, &good, "HTTP/1.1 503");
        assert!(corrupt.ends_with("\r\n\r\n{\"error\":\"unavailable\"}"), "{corrupt}");
        assert!(!corrupt.contains("SECRET-TITLE"), "{corrupt}");
        write_private(&std::format!(
            r#"{{"schema_version":1,"title":"SECRET-TITLE-8f2d","artist":null,"album":null,"playback_state":"unknown","duration_ms":null,"elapsed_ms":null,"sampled_at":null,"artwork":77}}"#
        ));
        let unknown_field = call(&mut server, "GET", path, &good, "HTTP/1.1 503");
        assert!(!unknown_field.contains("SECRET-TITLE"), "{unknown_field}");
        write_private(&" ".repeat(2049));
        call(&mut server, "GET", path, &good, "HTTP/1.1 503");
        write_private(&valid(now_ms));
        set_mtime(now - 61);
        call(&mut server, "GET", path, &good, "HTTP/1.1 503");
        write_private(&valid(now_ms));
        set_mtime(now + 6);
        call(&mut server, "GET", path, &good, "HTTP/1.1 503");
        write_private(&valid(now_ms));
        std::fs::remove_file(&file).unwrap();
        std::os::unix::fs::symlink("/dev/null", &file).unwrap();
        call(&mut server, "GET", path, &good, "HTTP/1.1 503");
    }

    #[test]
    fn album_art_route_enforces_local_diagnostics_headers_and_returns_exact_images() {
        let (now, boot_ms) = super::tools::read_boot_clock().unwrap();
        let tmp = TempSnapshot(std::env::temp_dir().join(std::format!(
            "catplay-album-art-{}-{}", std::process::id(), boot_ms)));
        fs::create_dir(&tmp.0).unwrap();
        fs::set_permissions(&tmp.0, fs::Permissions::from_mode(0o700)).unwrap();
        let dir = std::ffi::CString::new(tmp.0.to_str().unwrap()).unwrap();
        let mut server = WebServer::bind(0, Some(c"lo"), Some(LocalDiagnostics {
            ip: [127, 0, 0, 1], snapshot_dir: std::boxed::Box::leak(dir.into_boxed_c_str()),
            expected_uid: unsafe { libc::geteuid() }, usb_udc_dir: None,
            live_sources: false, actions_enabled: false,
        })).unwrap();
        let (_, port) = socket_ipv4(server.listen_fd.fd, false).unwrap();
        let host = std::format!("127.0.0.1:{port}");
        let origin = std::format!("http://{host}");
        let good = std::format!("Host: {host}\r\n");
        let same = std::format!("{good}Origin: {origin}\r\n");
        let call = |server: &mut WebServer, method: &str, path: &str, headers: &str| -> Vec<u8> {
            let raw = std::format!("{method} {path} HTTP/1.1\r\n{headers}\r\n");
            let mut client = TcpStream::connect(("127.0.0.1", port)).unwrap();
            client.set_read_timeout(Some(std::time::Duration::from_secs(5))).unwrap();
            client.write_all(raw.as_bytes()).unwrap();
            let fd = unsafe { libc::accept(server.listen_fd.fd, core::ptr::null_mut(), core::ptr::null_mut()) };
            assert!(fd >= 0);
            let accepted = SocketFd::new(fd);
            server.handle_client(fd);
            drop(accepted);
            let mut out = Vec::new();
            client.read_to_end(&mut out).unwrap();
            out
        };
        let split = |out: &[u8]| -> (std::string::String, Vec<u8>) {
            let end = out.windows(4).position(|w| w == b"\r\n\r\n").unwrap() + 4;
            (std::string::String::from_utf8_lossy(&out[..end]).into_owned(), out[end..].to_vec())
        };
        let path = "/api/v1/media/album-art";
        let meta_path = tmp.0.join("album-art-v1.json");
        let bin_path = tmp.0.join("album-art-v1.bin");
        let timestamp = time::OffsetDateTime::from_unix_timestamp(now).unwrap();
        let stamp = std::format!("{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z",
            timestamp.year(), timestamp.month() as u8, timestamp.day(), timestamp.hour(),
            timestamp.minute(), timestamp.second());
        let jpeg = {
            let mut bytes = std::vec![0xFF, 0xD8, 0xFF, 0xE1];
            bytes.extend_from_slice(b"SECRET_ALBUM_ART_JPEG_PAYLOAD");
            bytes
        };
        let png = {
            let mut bytes = std::vec![0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A];
            bytes.extend_from_slice(b"SECRET_ALBUM_ART_PNG_PAYLOAD");
            bytes
        };
        let set_mtime = |path: &std::path::Path, secs: i64| {
            std::fs::File::open(path).unwrap()
                .set_modified(std::time::SystemTime::UNIX_EPOCH +
                    std::time::Duration::from_secs(secs as u64))
                .unwrap();
        };
        let write_private = |path: &std::path::Path, bytes: &[u8]| {
            fs::write(path, bytes).unwrap();
            fs::set_permissions(path, fs::Permissions::from_mode(0o600)).unwrap();
            set_mtime(path, now - 2);
        };
        let write_pair = |bytes: &[u8], mime: &str| {
            write_private(&bin_path, bytes);
            let metadata = std::format!(
                r#"{{"schema_version":1,"sampled_at":"{stamp}","mime":"{mime}","byte_len":{},"transfer_id":9,"generation":3,"bin_file":"album-art-v1.bin"}}"#,
                bytes.len()
            );
            write_private(&meta_path, metadata.as_bytes());
        };

        let missing = call(&mut server, "GET", path, &good);
        let (head, body) = split(&missing);
        assert!(head.starts_with("HTTP/1.1 503 Service Unavailable"), "{head}");
        assert!(head.contains("Content-Type: application/json; charset=utf-8"), "{head}");
        assert!(head.contains("Cache-Control: no-store"), "{head}");
        assert!(head.contains("X-Content-Type-Options: nosniff"), "{head}");
        assert!(!head.contains("Access-Control-Allow-Origin"), "{head}");
        assert!(!head.contains(tmp.0.to_str().unwrap()), "{head}");
        assert_eq!(body, br#"{"error":"unavailable"}"#);

        write_pair(&jpeg, "image/jpeg");
        let out = call(&mut server, "GET", path, &good);
        let (head, body) = split(&out);
        assert!(head.starts_with("HTTP/1.1 200 OK"), "{head}");
        assert!(head.contains("Content-Type: image/jpeg\r\n"), "{head}");
        assert!(head.contains("Cache-Control: no-store"), "{head}");
        assert!(head.contains("X-Content-Type-Options: nosniff"), "{head}");
        assert!(!head.contains("Access-Control-Allow-Origin"), "{head}");
        assert!(!head.contains(tmp.0.to_str().unwrap()), "{head}");
        assert_eq!(body, jpeg);
        let same_origin = call(&mut server, "GET", path, &same);
        assert!(split(&same_origin).0.starts_with("HTTP/1.1 200 OK"));

        for (headers, expected) in [
            ("Host: evil.example\r\n".to_string(), "HTTP/1.1 403 Forbidden"),
            (std::format!("{good}Origin: http://evil.example\r\n"), "HTTP/1.1 403 Forbidden"),
            (std::format!("{good}Origin: https://{host}\r\n"), "HTTP/1.1 403 Forbidden"),
        ] {
            let denied = call(&mut server, "GET", path, &headers);
            let (head, denied_body) = split(&denied);
            assert!(head.starts_with(expected), "{head}");
            assert!(!contains_bytes(&denied_body, b"SECRET_ALBUM_ART"), "{head}");
        }
        let post = call(&mut server, "POST", path, &same);
        let (head, post_body) = split(&post);
        assert!(head.starts_with("HTTP/1.1 405 Method Not Allowed"), "{head}");
        assert!(head.contains("Allow: GET\r\n"), "{head}");
        assert!(!contains_bytes(&post_body, b"SECRET_ALBUM_ART"), "{head}");

        write_pair(&png, "image/png");
        let out = call(&mut server, "GET", path, &good);
        let (head, body) = split(&out);
        assert!(head.starts_with("HTTP/1.1 200 OK"), "{head}");
        assert!(head.contains("Content-Type: image/png\r\n"), "{head}");
        assert_eq!(body, png);

        let uid = server.diagnostics.as_ref().unwrap().expected_uid;
        server.diagnostics.as_mut().unwrap().expected_uid = uid.wrapping_add(1);
        let wrong_owner = call(&mut server, "GET", path, &good);
        let (head, body) = split(&wrong_owner);
        assert!(head.starts_with("HTTP/1.1 503 Service Unavailable"), "{head}");
        assert_eq!(body, br#"{"error":"unavailable"}"#);
        server.diagnostics.as_mut().unwrap().expected_uid = uid;
        assert!(split(&call(&mut server, "GET", path, &good)).0.starts_with("HTTP/1.1 200 OK"));
    }

    fn contains_bytes(haystack: &[u8], needle: &[u8]) -> bool {
        !needle.is_empty() && haystack.windows(needle.len()).any(|window| window == needle)
    }

    #[test]
    fn diagnostics_new_routes_enforce_local_gate_methods_and_fail_closed_snapshots() {
        let (now, boot_ms) = super::tools::read_boot_clock().unwrap();
        let tmp = TempSnapshot(std::env::temp_dir().join(std::format!(
            "catplay-diagnostics-new-{}-{}", std::process::id(), boot_ms)));
        fs::create_dir(&tmp.0).unwrap();
        fs::set_permissions(&tmp.0, fs::Permissions::from_mode(0o700)).unwrap();
        let dir = std::ffi::CString::new(tmp.0.to_str().unwrap()).unwrap();
        let mut server = WebServer::bind(0, Some(c"lo"), Some(LocalDiagnostics {
            ip: [127, 0, 0, 1], snapshot_dir: std::boxed::Box::leak(dir.into_boxed_c_str()),
            expected_uid: unsafe { libc::geteuid() }, usb_udc_dir: None,
            live_sources: false, actions_enabled: false,
        })).unwrap();
        let (_, port) = socket_ipv4(server.listen_fd.fd, false).unwrap();
        let host = std::format!("127.0.0.1:{port}");
        let origin = std::format!("http://{host}");
        let good = std::format!("Host: {host}\r\n");
        let same = std::format!("{good}Origin: {origin}\r\n");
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
            assert!(out.contains("X-Content-Type-Options: nosniff"), "{out}");
            assert!(out.contains("Content-Type: application/json; charset=utf-8"), "{out}");
            assert!(!out.contains("Access-Control-Allow-Origin"), "{out}");
            assert!(!out.contains(tmp.0.to_str().unwrap()), "{out}");
            out
        };
        let timestamp = time::OffsetDateTime::from_unix_timestamp(now).unwrap();
        let stamp = std::format!("{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z",
            timestamp.year(), timestamp.month() as u8, timestamp.day(), timestamp.hour(),
            timestamp.minute(), timestamp.second());
        let backend = |name: &str| std::format!(
            r#"{{"backend":"{name}","connect_attempts":1,"connect_successes":1,"connect_failures":0,"reconnect_attempts":0,"reconnect_successes":0,"reconnect_failures":0,"pairing_attempts":0,"pairing_successes":0,"pairing_failures":0,"unexpected_drops":0,"connect_latency_ms":{{"count":0,"min_ms":null,"max_ms":null,"sum_ms":0,"average_ms":null,"last_ms":null}},"time_to_carplay_ms":{{"count":0,"min_ms":null,"max_ms":null,"sum_ms":0,"average_ms":null,"last_ms":null}},"pairing_latency_ms":{{"count":0,"min_ms":null,"max_ms":null,"sum_ms":0,"average_ms":null,"last_ms":null}}}}"#
        );
        let bt_valid = std::format!(
            r#"{{"schema_version":1,"sampled_at":"{stamp}","backends":[{},{}]}}"#,
            backend("bluez"), backend("kernel")
        );
        let unknown_valid = std::format!(
            r#"{{"schema_version":1,"sampled_at":"{stamp}","entries":[{{"channel":"iap2","kind":"message_id","key":"0x1234","count":3}}],"dropped_distinct":2,"total_observations":7}}"#
        );
        let unknown_capture = std::format!(
            r#"{{"schema_version":1,"sampled_at":"{stamp}","entries":[{{"channel":"iap2","kind":"message_id","key":"0x1234","count":3}}],"dropped_distinct":2,"total_observations":7,"capture":{{"schema_version":1,"enabled":true,"entries":[{{"channel":"iap2","kind":"message_id","key":"0x5678","count":1,"redacted":false,"byte_len":4,"hex":"deadbeef","truncated":false}}],"dropped_bytes":0,"dropped_entries":0,"truncated":false}}}}"#
        );
        let bt_path = "/api/v1/diagnostics/bt-metrics";
        let unknown_path = "/api/v1/diagnostics/unknown-protocol";
        let bt_file = tmp.0.join("bt-metrics-v1.json");
        let unknown_file = tmp.0.join("unknown-protocol-v1.json");
        let write_private = |path: &std::path::Path, body: &str| {
            fs::write(path, body).unwrap();
            fs::set_permissions(path, fs::Permissions::from_mode(0o600)).unwrap();
        };

        call(&mut server, "GET", bt_path, &good, "HTTP/1.1 503");
        write_private(&bt_file, &bt_valid);
        let bt_out = call(&mut server, "GET", bt_path, &good, "HTTP/1.1 200");
        assert!(bt_out.contains(r#""backend":"bluez""#), "{bt_out}");
        assert!(bt_out.contains(r#""backend":"kernel""#), "{bt_out}");
        call(&mut server, "GET", bt_path, "Host: evil.example\r\n", "HTTP/1.1 403");
        call(&mut server, "GET", bt_path, &std::format!("{good}Origin: http://evil.example\r\n"), "HTTP/1.1 403");
        let bt_post = call(&mut server, "POST", bt_path, &same, "HTTP/1.1 405");
        assert!(bt_post.contains("Allow: GET\r\n"), "{bt_post}");
        write_private(&bt_file, r#"{"backend":"SECRET-BT-PAYLOAD""#);
        let corrupt = call(&mut server, "GET", bt_path, &good, "HTTP/1.1 503");
        assert!(corrupt.ends_with("\r\n\r\n{\"error\":\"unavailable\"}"), "{corrupt}");
        assert!(!corrupt.contains("SECRET-BT-PAYLOAD"), "{corrupt}");
        write_private(&bt_file, &" ".repeat(4097));
        call(&mut server, "GET", bt_path, &good, "HTTP/1.1 503");
        write_private(&bt_file, &bt_valid);
        std::fs::File::open(&bt_file).unwrap()
            .set_modified(std::time::SystemTime::UNIX_EPOCH + std::time::Duration::from_secs((now - 61) as u64)).unwrap();
        call(&mut server, "GET", bt_path, &good, "HTTP/1.1 503");
        write_private(&bt_file, &bt_valid);
        fs::remove_file(&bt_file).unwrap();
        std::os::unix::fs::symlink("/dev/null", &bt_file).unwrap();
        call(&mut server, "GET", bt_path, &good, "HTTP/1.1 503");

        call(&mut server, "GET", unknown_path, &good, "HTTP/1.1 503");
        write_private(&unknown_file, &unknown_valid);
        let unknown_out = call(&mut server, "GET", unknown_path, &good, "HTTP/1.1 200");
        assert!(unknown_out.contains(r#""key":"0x1234""#), "{unknown_out}");
        assert!(!unknown_out.contains("capture"), "{unknown_out}");
        write_private(&unknown_file, &unknown_capture);
        let capture_out = call(&mut server, "GET", unknown_path, &good, "HTTP/1.1 200");
        assert!(capture_out.contains(r#""hex":"deadbeef""#), "{capture_out}");
        call(&mut server, "GET", unknown_path, "Host: evil.example\r\n", "HTTP/1.1 403");
        call(&mut server, "GET", unknown_path, &std::format!("{good}Origin: http://evil.example\r\n"), "HTTP/1.1 403");
        let unknown_post = call(&mut server, "POST", unknown_path, &same, "HTTP/1.1 405");
        assert!(unknown_post.contains("Allow: GET\r\n"), "{unknown_post}");
        write_private(&unknown_file, r#"{"payload":"SECRET-UNKNOWN-PAYLOAD""#);
        let corrupt = call(&mut server, "GET", unknown_path, &good, "HTTP/1.1 503");
        assert!(corrupt.ends_with("\r\n\r\n{\"error\":\"unavailable\"}"), "{corrupt}");
        assert!(!corrupt.contains("SECRET-UNKNOWN-PAYLOAD"), "{corrupt}");
        write_private(&unknown_file, &" ".repeat(16385));
        call(&mut server, "GET", unknown_path, &good, "HTTP/1.1 503");
        write_private(&unknown_file, &unknown_valid);
        fs::remove_file(&unknown_file).unwrap();
        std::os::unix::fs::symlink("/dev/null", &unknown_file).unwrap();
        call(&mut server, "GET", unknown_path, &good, "HTTP/1.1 503");
    }

    #[test]
    fn preference_helper_defaults_to_enabled_and_only_false_disables() {
        let (dir, store) = fixture_admin_store();
        // Old definition files without the new names keep every surface on.
        for path in ["/api/v1/phones/identifiers", "/api/v1/diagnostics/logs",
            "/api/v1/actions", "/api/v1/actions/reboot-dongle"] {
            assert!(!super::disabled_by_preference(&store, path));
        }
        // Unrelated routes never depend on a preference.
        assert!(!super::disabled_by_preference(&store, "/api/v1/phones"));
        assert!(!super::disabled_by_preference(&store, "/api/v1/actionsx"));
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn device_preferences_disable_and_reenable_routes_live() {
        let (now, boot_ms) = super::tools::read_boot_clock().unwrap();
        let tmp = TempSnapshot(std::env::temp_dir().join(std::format!(
            "catplay-prefs-{}-{}-{now}", std::process::id(), boot_ms)));
        fs::create_dir(&tmp.0).unwrap();
        fs::set_permissions(&tmp.0, fs::Permissions::from_mode(0o700)).unwrap();
        let dir = std::ffi::CString::new(tmp.0.to_str().unwrap()).unwrap();
        let mut server = WebServer::bind(0, Some(c"lo"), Some(LocalDiagnostics {
            ip: [127, 0, 0, 1], snapshot_dir: std::boxed::Box::leak(dir.into_boxed_c_str()),
            expected_uid: unsafe { libc::geteuid() }, usb_udc_dir: None,
            live_sources: false, actions_enabled: false,
        })).unwrap();
        // Isolated store with the shipped definitions; never touches /persist.
        let defs = tmp.0.join("definitions.tsv");
        fs::write(&defs, include_str!("../../props.tsv")).unwrap();
        let values = std::boxed::Box::leak(
            tmp.0.join("props.tsv").to_string_lossy().into_owned().into_boxed_str());
        server.props = super::props::PropStore::load_with_paths(defs.to_str().unwrap(), values);
        let (_, port) = socket_ipv4(server.listen_fd.fd, false).unwrap();
        let host = std::format!("127.0.0.1:{port}");
        let origin = std::format!("Origin: http://{host}\r\n");
        let call = |server: &mut WebServer, method: &str, path: &str, extra: &str, body: &str| {
            let raw = std::format!("{method} {path} HTTP/1.1\r\nHost: {host}\r\n{extra}\
                Content-Length: {}\r\n\r\n{body}", body.len());
            let raw = if method == "GET" { raw.replace("Content-Length: 0\r\n", "") } else { raw };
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
            out
        };
        let put = |server: &mut WebServer, name: &str, value: &str| {
            let out = call(server, "PUT", &std::format!("/prop/{name}"),
                &std::format!("{origin}Content-Type: text/plain\r\n"), value);
            assert!(out.starts_with("HTTP/1.1 200"), "{out}");
        };
        let denied = |out: &str| out.starts_with("HTTP/1.1 403") && out.contains("disabled_by_preference");
        let action = std::format!("{origin}X-CatPlay-Action: 1\r\nContent-Type: application/json\r\n");
        let probes: [(&str, &str, &str, &str); 4] = [
            ("allow_log_export", "GET", "/api/v1/diagnostics/logs", ""),
            ("allow_quick_actions", "GET", "/api/v1/actions", ""),
            ("allow_quick_actions", "POST", "/api/v1/actions/reboot-dongle", r#"{"confirm":true}"#),
            ("allow_phone_identifiers", "POST", "/api/v1/phones/identifiers", r#"{"confirm":true}"#),
        ];
        for (name, method, path, body) in probes {
            let extra = if method == "GET" { std::string::String::new() } else { action.clone() };
            // Default is enabled; the existing gates still answer.
            let out = call(&mut server, method, path, &extra, body);
            assert!(!denied(&out), "{path}: {out}");
            put(&mut server, name, "false");
            let out = call(&mut server, method, path, &extra, body);
            assert!(denied(&out), "{path}: {out}");
            put(&mut server, name, "true");
            let out = call(&mut server, method, path, &extra, body);
            assert!(!denied(&out), "{path} re-enabled: {out}");
        }
        // Each switch is independent of the others.
        put(&mut server, "allow_log_export", "false");
        let out = call(&mut server, "GET", "/api/v1/actions", "", "");
        assert!(!denied(&out), "{out}");
        let out = call(&mut server, "GET", "/api/v1/diagnostics/logs", "", "");
        assert!(denied(&out), "{out}");
        // Malformed values are rejected and do not change the preference.
        let bad = call(&mut server, "PUT", "/prop/allow_log_export",
            &std::format!("{origin}Content-Type: text/plain\r\n"), "maybe");
        assert!(bad.starts_with("HTTP/1.1 400"), "{bad}");
        let out = call(&mut server, "GET", "/api/v1/diagnostics/logs", "", "");
        assert!(denied(&out), "{out}");
        // Foreign host is forbidden for the right reason, not by preference.
        let foreign = std::format!("GET /api/v1/diagnostics/logs HTTP/1.1\r\nHost: evil.example\r\n\r\n");
        let mut client = TcpStream::connect(("127.0.0.1", port)).unwrap();
        client.set_read_timeout(Some(std::time::Duration::from_secs(5))).unwrap();
        client.write_all(foreign.as_bytes()).unwrap();
        let fd = unsafe { libc::accept(server.listen_fd.fd, core::ptr::null_mut(), core::ptr::null_mut()) };
        let accepted = SocketFd::new(fd);
        server.handle_client(fd);
        drop(accepted);
        let mut out = std::string::String::new();
        client.read_to_string(&mut out).unwrap();
        assert!(out.starts_with("HTTP/1.1 403") && !out.contains("disabled_by_preference"), "{out}");
    }

    #[test]
    fn ota_write_enabled_prop_is_local_provision_only_and_update_stays_503() {
        let (now, boot_ms) = super::tools::read_boot_clock().unwrap();
        let tmp = TempSnapshot(std::env::temp_dir().join(std::format!(
            "catplay-ota-prop-{}-{}-{now}", std::process::id(), boot_ms)));
        fs::create_dir(&tmp.0).unwrap();
        fs::set_permissions(&tmp.0, fs::Permissions::from_mode(0o700)).unwrap();
        let dir = std::ffi::CString::new(tmp.0.to_str().unwrap()).unwrap();
        let mut server = WebServer::bind(0, Some(c"lo"), Some(LocalDiagnostics {
            ip: [127, 0, 0, 1], snapshot_dir: std::boxed::Box::leak(dir.into_boxed_c_str()),
            expected_uid: unsafe { libc::geteuid() }, usb_udc_dir: None,
            live_sources: false, actions_enabled: false,
        })).unwrap();
        let defs = tmp.0.join("definitions.tsv");
        fs::write(&defs, include_str!("../../props.tsv")).unwrap();
        let values = std::boxed::Box::leak(
            tmp.0.join("props.tsv").to_string_lossy().into_owned().into_boxed_str());
        server.props = super::props::PropStore::load_with_paths(defs.to_str().unwrap(), values);
        assert_eq!(server.props.get("ota_write_enabled"), Some("false"));
        let (_, port) = socket_ipv4(server.listen_fd.fd, false).unwrap();
        let host = std::format!("127.0.0.1:{port}");
        let call = |server: &mut WebServer, raw: &str| {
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
            out
        };
        let put = std::format!(
            "PUT /prop/ota_write_enabled HTTP/1.1\r\nHost: {host}\r\nOrigin: http://{host}\r\nContent-Type: text/plain\r\nContent-Length: 4\r\n\r\ntrue"
        );
        let out = call(&mut server, &put);
        assert!(out.starts_with("HTTP/1.1 403 Forbidden"), "{out}");
        assert!(out.ends_with("{\"error\":\"forbidden\"}"), "{out}");
        assert_eq!(server.props.get("ota_write_enabled"), Some("false"));
        assert!(!tmp.0.join("props.tsv").exists());
        // Disabled update is rejected from headers alone, before any body is sent.
        let update = std::format!(
            "POST /api/v1/firmware/update HTTP/1.1\r\nHost: {host}\r\nOrigin: http://{host}\r\nX-CatPlay-Action: 1\r\nContent-Type: application/octet-stream\r\nX-CatPlay-Firmware-Manifest: {{}}\r\nContent-Length: {}\r\n\r\n",
            super::ota::MAX_UPLOAD_BYTES
        );
        let start = std::time::Instant::now();
        let out = call(&mut server, &update);
        assert!(out.starts_with("HTTP/1.1 503 Service Unavailable"), "{out}");
        assert!(out.ends_with("{\"error\":\"ota_disabled\"}"), "{out}");
        assert!(start.elapsed() < std::time::Duration::from_millis(500));
    }

    #[test]
    fn diagnostics_scope_is_exact() {
        let config = LocalDiagnostics { ip: [192, 168, 50, 2],
            snapshot_dir: c"/run/catplay", expected_uid: 0, usb_udc_dir: None,
            live_sources: true, actions_enabled: false };
        assert!(config.accepts(config.ip, [192, 168, 50, 100]));
        for peer in [[192,168,50,0], [192,168,50,2], [192,168,50,255],
            [192,168,52,100], [10,0,0,1], [127,0,0,1]] {
            assert!(!config.accepts(config.ip, peer));
        }
        assert!(!config.accepts([192,168,50,3], [192,168,50,100]));
        assert!(WebServer::bind(0, Some(c"catplay-none"), Some(config)).is_err());
        assert!(super::optional_read_only_path("/api/v1/diagnostics/system"));
        assert!(super::optional_read_only_path("/api/v1/firmware/update/status"));
        assert!(super::optional_read_only_path("/api/v1/media/now-playing"));
        assert!(super::optional_read_only_path("/api/v1/media/album-art"));
        assert!(super::optional_read_only_path("/api/v1/diagnostics/bt-metrics"));
        assert!(super::optional_read_only_path("/api/v1/diagnostics/unknown-protocol"));
        assert!(super::optional_read_only_path("/api/v1/diagnostics/audio/negotiation"));
        assert!(super::optional_read_only_path("/api/v1/actions"));
        for path in ["/props", "/api/v1/phones/identifiers",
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
    fn missing_property_store_fails_closed_but_plaintext_listener_supplies_it() {
        for request in [
            get("/props"),
            get("/prop/personal-data"),
        ] {
            let parsed = parse_http_request(&request).expect("valid HTTP fixture");
            let response = route_request(&parsed);
            assert_eq!(response.code, "403 Forbidden");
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
        assert!(html.contains("./assets/admin-jIGHGFKW.js"));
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

    #[test]
    fn oversized_authenticated_property_json_response_is_unavailable() {
        let oversized = super::props::Prop { name: "x".into(),
            ty: super::props::PropType::String { min_len: 0, max_len: 32768 },
            value: "A".repeat(32768), default: std::string::String::new() };
        let response = super::properties_response(&[oversized]);
        assert_eq!(response.code, "503 Service Unavailable");
        assert_eq!(response.body.as_ref(), b"{\"error\":\"unavailable\"}");
    }

    fn plain_request(method: &str, path: &str, body: &[u8], content_type: Option<&str>) -> Vec<u8> {
        let mut raw = std::format!(
            "{method} {path} HTTP/1.1\r\nHost: 192.168.50.2:8080\r\n"
        )
        .into_bytes();
        if let Some(ct) = content_type {
            raw.extend_from_slice(std::format!("Content-Type: {ct}\r\n").as_bytes());
        }
        if method == "PUT" {
            raw.extend_from_slice(std::format!("Content-Length: {}\r\n", body.len()).as_bytes());
        }
        raw.extend_from_slice(b"\r\n");
        raw.extend_from_slice(body);
        raw
    }

    #[test]
    fn write_origin_must_match_served_local_host_when_present() {
        assert!(super::origin_matches_host("http://192.168.50.2:8080", "192.168.50.2:8080"));
        assert!(super::origin_matches_host("http://192.168.51.2:8080", "192.168.51.2:8080"));
        for bad in [
            "https://192.168.50.2:8080",
            "http://evil.example:8080",
            "http://192.168.50.2:80",
            "null",
            "",
        ] {
            assert!(!super::origin_matches_host(bad, "192.168.50.2:8080"), "{bad}");
        }
    }

    #[test]
    fn open_plaintext_route_persists_typed_writes_without_login() {
        let (dir, mut store) = fixture_admin_store();
        let get_raw = plain_request("GET", "/props", b"", None);
        let get_req = parse_http_request(&get_raw).unwrap();
        let all = super::route_request_with_context(&get_req, None, Some(&mut store));
        assert_eq!(all.code, "200 OK");
        let all_text = std::str::from_utf8(all.body.as_ref()).unwrap();
        assert!(all_text.contains("\"name\":\"volume\""), "{all_text}");
        assert!(all_text.contains("\"value\":\"5\""), "{all_text}");

        // Browser fetch from admin bundle sends text/plain; charset=utf-8 and
        // no auth headers: accepted by explicit open-access decision.
        let put_raw = plain_request(
            "PUT",
            "/prop/volume",
            b"8",
            Some("text/plain; charset=utf-8"),
        );
        let put_req = parse_http_request(&put_raw).unwrap();
        let saved = super::route_request_with_context(&put_req, None, Some(&mut store));
        assert_eq!(saved.code, "200 OK");
        assert_eq!(saved.body.as_ref(), b"8");
        assert_eq!(store.get("volume"), Some("8"));
        let private_snapshot = std::fs::read_to_string(dir.join("props.tsv")).unwrap();
        assert!(private_snapshot.contains("volume\tint\t0:10\t8"));

        let one_raw = plain_request("GET", "/prop/volume", b"", None);
        let one_req = parse_http_request(&one_raw).unwrap();
        let one = super::route_request_with_context(&one_req, None, Some(&mut store));
        assert_eq!(one.code, "200 OK");
        assert!(std::str::from_utf8(one.body.as_ref()).unwrap().contains("\"value\":\"8\""));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn open_plaintext_route_validates_typed_values_methods_and_mime() {
        let (dir, mut store) = fixture_admin_store();
        for (path, data, mime, status) in [
            ("/prop/volume", b"999".as_slice(), Some("text/plain"), "400 Bad Request"),
            ("/prop/not-allowed", b"2".as_slice(), Some("text/plain"), "400 Bad Request"),
            ("/prop/volume", b"2".as_slice(), Some("application/json"), "415 Unsupported Media Type"),
            ("/prop/volume", b"2".as_slice(), Some("text/plain; charset=latin1"), "415 Unsupported Media Type"),
            ("/prop/volume", b"\xff".as_slice(), Some("text/plain"), "400 Bad Request"),
            ("/prop/volume", b"9".as_slice(), Some("text/plain; charset=utf-8"), "200 OK"),
        ] {
            let raw = plain_request("PUT", path, data, mime);
            let req = parse_http_request(&raw).unwrap();
            let code = super::route_request_with_context(&req, None, Some(&mut store)).code;
            assert_eq!(code, status, "path={path} mime={mime:?} data={data:?}");
        }
        assert_eq!(store.get("volume"), Some("9"));
        let raw = plain_request("POST", "/prop/volume", b"", Some("text/plain"));
        let method = super::route_request_with_context(&parse_http_request(&raw).unwrap(), None, Some(&mut store));
        assert_eq!(method.code, "405 Method Not Allowed");
        assert_eq!(method.allowed_methods, "GET, PUT");
        let raw = plain_request("POST", "/props", b"", Some("text/plain"));
        let method = super::route_request_with_context(&parse_http_request(&raw).unwrap(), None, Some(&mut store));
        assert_eq!(method.code, "405 Method Not Allowed");
        assert_eq!(method.allowed_methods, "GET");
        assert!(parse_http_request(b"GET /props HTTP/1.1\r\nHost: local\r\nOrigin: https://local\r\nOrigin: https://local\r\n\r\n").is_none());
        assert!(parse_http_request(b"PUT /prop/volume HTTP/1.1\r\nHost: local\r\nContent-Type: text/plain\r\nContent-Type: text/plain\r\nContent-Length: 1\r\n\r\n2").is_none());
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
            ("/assets/admin-jIGHGFKW.js", "br;q=1,gzip;q=0.4", Some("br"), "text/javascript; charset=utf-8", super::assets::select("/assets/admin-jIGHGFKW.js", Some("br")).unwrap().unwrap().bytes),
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
                assert!(headers.contains("script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; img-src blob:;"));
                assert!(!headers.contains("img-src data:"));
                assert!(!headers.contains("img-src *"));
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

    fn ota_read_gate(enabled: bool) -> super::OtaReadGate<'static> {
        super::OtaReadGate {
            expected_local_host: Some("192.168.50.2:8080"),
            route_available: true,
            ota_write_enabled: enabled,
        }
    }

    fn ota_read_headers(content_length: usize) -> std::string::String {
        std::format!(
            "POST /api/v1/firmware/update HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nOrigin: http://192.168.50.2:8080\r\nX-CatPlay-Action: 1\r\nContent-Type: application/octet-stream\r\nX-CatPlay-Firmware-Manifest: {{}}\r\nContent-Length: {content_length}\r\n\r\n"
        )
    }

    #[test]
    fn read_request_vec_disabled_ota_rejects_large_body_before_allocating_or_waiting() {
        let (server, mut client) = UnixStream::pair().unwrap();
        let headers = ota_read_headers(super::ota::MAX_UPLOAD_BYTES);
        client.write_all(headers.as_bytes()).unwrap();
        let start = std::time::Instant::now();
        let result = super::read_request_vec(server.as_raw_fd(), &ota_read_gate(false));
        assert_eq!(result.unwrap_err(), super::ReadError::OtaDisabled);
        assert!(start.elapsed() < std::time::Duration::from_millis(250));
    }

    #[test]
    fn read_request_vec_ota_unauthorized_and_header_gates_reject_before_body() {
        let headers = ota_read_headers(super::ota::MAX_UPLOAD_BYTES);
        let cases = [
            (
                "bad-host",
                headers.replace("Host: 192.168.50.2:8080", "Host: evil.example"),
            ),
            (
                "bad-origin",
                headers.replace(
                    "Origin: http://192.168.50.2:8080",
                    "Origin: http://evil.example",
                ),
            ),
            (
                "https-origin",
                headers.replace(
                    "Origin: http://192.168.50.2:8080",
                    "Origin: https://192.168.50.2:8080",
                ),
            ),
            (
                "missing-action",
                headers.replace("X-CatPlay-Action: 1\r\n", ""),
            ),
            (
                "bad-action",
                headers.replace("X-CatPlay-Action: 1", "X-CatPlay-Action: 0"),
            ),
        ];
        for (name, raw) in cases {
            let (server, mut client) = UnixStream::pair().unwrap();
            client.write_all(raw.as_bytes()).unwrap();
            let start = std::time::Instant::now();
            let result = super::read_request_vec(server.as_raw_fd(), &ota_read_gate(true));
            assert_eq!(result.unwrap_err(), super::ReadError::Forbidden, "{name}");
            assert!(start.elapsed() < std::time::Duration::from_millis(250), "{name}");
        }
        // Missing route context fails closed before the body is read.
        let (server, mut client) = UnixStream::pair().unwrap();
        client.write_all(headers.as_bytes()).unwrap();
        let gate = super::OtaReadGate {
            expected_local_host: Some("192.168.50.2:8080"),
            route_available: false,
            ota_write_enabled: true,
        };
        let start = std::time::Instant::now();
        assert_eq!(
            super::read_request_vec(server.as_raw_fd(), &gate).unwrap_err(),
            super::ReadError::Forbidden
        );
        assert!(start.elapsed() < std::time::Duration::from_millis(250));
        // Wrong media type and missing manifest reject from headers alone.
        let wrong_type = headers.replace("application/octet-stream", "text/plain");
        let (server, mut client) = UnixStream::pair().unwrap();
        client.write_all(wrong_type.as_bytes()).unwrap();
        assert_eq!(
            super::read_request_vec(server.as_raw_fd(), &ota_read_gate(true)).unwrap_err(),
            super::ReadError::UnsupportedMediaType
        );
        let missing_manifest =
            headers.replace("X-CatPlay-Firmware-Manifest: {}\r\n", "");
        let (server, mut client) = UnixStream::pair().unwrap();
        client.write_all(missing_manifest.as_bytes()).unwrap();
        assert_eq!(
            super::read_request_vec(server.as_raw_fd(), &ota_read_gate(true)).unwrap_err(),
            super::ReadError::InvalidManifest
        );
    }


    #[test]
    fn read_request_vec_ota_oversize_content_length_is_413() {
        for (value, gate) in [
            ((super::ota::MAX_UPLOAD_BYTES + 1).to_string(), ota_read_gate(true)),
            ("999999999".to_string(), ota_read_gate(false)),
        ] {
            let raw = std::format!(
                "POST /api/v1/firmware/update HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nOrigin: http://192.168.50.2:8080\r\nX-CatPlay-Action: 1\r\nContent-Type: application/octet-stream\r\nX-CatPlay-Firmware-Manifest: {{}}\r\nContent-Length: {value}\r\n\r\n"
            );
            let (server, mut client) = UnixStream::pair().unwrap();
            client.write_all(raw.as_bytes()).unwrap();
            let result = super::read_request_vec(server.as_raw_fd(), &gate);
            assert_eq!(result.unwrap_err(), super::ReadError::TooLarge, "{value}");
        }
    }

    #[test]
    fn read_request_vec_rejects_trailing_bytes() {
        let gate = super::OtaReadGate {
            expected_local_host: Some("192.168.50.2:8080"),
            route_available: false,
            ota_write_enabled: false,
        };
        for raw in [
            b"GET / HTTP/1.1\r\nHost: 192.168.50.2:8080\r\n\r\nx".as_slice(),
            b"PUT /prop/volume HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nContent-Length: 1\r\n\r\nab".as_slice(),
        ] {
            let (server, mut client) = UnixStream::pair().unwrap();
            client.write_all(raw).unwrap();
            assert_eq!(
                super::read_request_vec(server.as_raw_fd(), &gate).unwrap_err(),
                super::ReadError::BadRequest
            );
        }
    }

    #[test]
    fn read_request_vec_ota_deadline_extends_only_for_authorized_enabled_request() {
        let (server, mut client) = UnixStream::pair().unwrap();
        let headers = ota_read_headers(4);
        client.write_all(headers.as_bytes()).unwrap();
        let reader = std::thread::spawn(move || {
            super::read_request_vec_with_deadlines(
                server.as_raw_fd(),
                &super::OtaReadGate {
                    expected_local_host: Some("192.168.50.2:8080"),
                    route_available: true,
                    ota_write_enabled: true,
                },
                super::ReadDeadlines {
                    normal_ms: 150,
                    ota_ms: 1500,
                },
            )
        });
        std::thread::sleep(std::time::Duration::from_millis(300));
        client.write_all(b"bo").unwrap();
        std::thread::sleep(std::time::Duration::from_millis(100));
        client.write_all(b"dy").unwrap();
        let result = reader.join().unwrap().expect("OTA deadline must cover slow body");
        assert!(result.ends_with(b"\r\n\r\nbody"));
    }

    #[test]
    fn read_request_vec_normal_request_deadline_still_applies() {
        let (server, mut client) = UnixStream::pair().unwrap();
        let headers =
            b"PUT /prop/volume HTTP/1.1\r\nHost: 192.168.50.2:8080\r\nContent-Length: 4\r\n\r\n";
        client.write_all(headers).unwrap();
        let reader = std::thread::spawn(move || {
            super::read_request_vec_with_deadlines(
                server.as_raw_fd(),
                &super::OtaReadGate {
                    expected_local_host: Some("192.168.50.2:8080"),
                    route_available: true,
                    ota_write_enabled: true,
                },
                super::ReadDeadlines {
                    normal_ms: 150,
                    ota_ms: 1500,
                },
            )
        });
        std::thread::sleep(std::time::Duration::from_millis(300));
        client.write_all(b"bo").unwrap();
        let result = reader.join().unwrap();
        assert_eq!(result.unwrap_err(), super::ReadError::BadRequest);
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
