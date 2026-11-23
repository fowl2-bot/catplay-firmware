extern crate alloc;
extern crate libc;

use alloc::{borrow::Cow, format, vec::Vec};
use core::mem::{MaybeUninit, size_of};

mod assets;
mod props;
mod status;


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
}

struct HttpRequest<'a> {
    method: &'a str,
    path: &'a str,
    body: &'a [u8],
    host: &'a str,
    accept_encoding: Option<&'a str>,
}

impl WebServer {
    pub fn new(port: u16) -> Result<Self, Errno> {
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

            let mut addr: libc::sockaddr_in = core::mem::zeroed();
            addr.sin_family = libc::AF_INET as _;
            addr.sin_port = port.to_be();
            addr.sin_addr = libc::in_addr {
                s_addr: libc::INADDR_ANY.to_be(),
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
        let response = route_request(&req);
        let _ = write_response_internal(cfd, &response);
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
        } else if name.eq_ignore_ascii_case("transfer-encoding") { return None; }
    }
    let host = host?;
    if method == "PUT" && content_length.is_none() { return None; }
    if method != "PUT" && content_length.unwrap_or(0) != 0 { return None; }
    Some(HeaderFields { method, path, host, content_length, accept_encoding })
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
    Some(HttpRequest { method: header.method, path: header.path, body, host: header.host, accept_encoding: header.accept_encoding })
}

/// The local IPv4 socket address, not an arbitrary user-supplied DNS name,
/// determines which Host header is accepted. Binding INADDR_ANY must NOT be
/// treated as proof that the listener is restricted to the CarPlay AP.
fn host_matches_local_socket(fd: libc::c_int, host: &str) -> bool {
    let mut addr = MaybeUninit::<libc::sockaddr_in>::zeroed();
    let mut len = size_of::<libc::sockaddr_in>() as libc::socklen_t;
    if unsafe { libc::getsockname(fd, addr.as_mut_ptr().cast(), &mut len) } != 0
        || len as usize != size_of::<libc::sockaddr_in>() { return false; }
    let addr = unsafe { addr.assume_init() };
    if addr.sin_family as i32 != libc::AF_INET { return false; }
    let octets = addr.sin_addr.s_addr.to_ne_bytes();
    let expected = format!("{}.{}.{}.{}:{}", octets[0], octets[1], octets[2], octets[3], u16::from_be(addr.sin_port));
    host == expected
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
}

impl RouteResponse {
    fn json(code: &'static str, body: &'static [u8]) -> Self {
        Self { code, mime: "application/json; charset=utf-8", body: Cow::Borrowed(body),
               content_encoding: None, is_static_asset: false, is_html: false }
    }
}

/// Serving read-only admin HTML is NOT administrator authentication. Legacy
/// properties remain denied by default until credentials + secure transport.
fn route_request(req: &HttpRequest<'_>) -> RouteResponse {
    if req.path == "/api/v1/status" {
        if req.method != "GET" {
            return RouteResponse::json("405 Method Not Allowed", b"{\"error\":\"method_not_allowed\"}");
        }
        return match status::read_status() {
            Ok(body) => RouteResponse {
                code: "200 OK", mime: "application/json; charset=utf-8", body: Cow::Owned(body),
                content_encoding: None, is_static_asset: false, is_html: false,
            },
            Err(()) => RouteResponse::json("503 Service Unavailable", b"{\"error\":\"unavailable\"}"),
        };
    }
    if req.path == "/props" || req.path.starts_with("/prop/") {
        return RouteResponse::json("403 Forbidden", b"{\"error\":\"forbidden\"}");
    }
    if let Some(selection) = assets::select(req.path, req.accept_encoding) {
        if req.method != "GET" {
            return RouteResponse::json("405 Method Not Allowed", b"{\"error\":\"method_not_allowed\"}");
        }
        return match selection {
            Ok(asset) => RouteResponse {
                code: "200 OK", mime: asset.mime, body: Cow::Borrowed(asset.bytes),
                content_encoding: asset.encoding, is_static_asset: true, is_html: asset.is_html,
            },
            Err(()) => RouteResponse::json("406 Not Acceptable", b"{\"error\":\"not_acceptable\"}"),
        };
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
    let allow = if resp.code.starts_with("405 ") { "Allow: GET\r\n" } else { "" };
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
        content_encoding: None, is_static_asset: false, is_html: false };
    write_response_internal(fd, &resp)
}

#[cfg(test)]
mod tests {
    use super::{parse_http_request, read_request, route_request, write_response, write_response_internal};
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
        assert!(html.contains("./assets/admin-C3KPgVqj.js"));
        assert!(!html.contains("innerHTML"));
        assert!(!html.contains("PUT /prop/"));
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
            ("/assets/admin-C3KPgVqj.js", "br;q=1,gzip;q=0.4", Some("br"), "text/javascript; charset=utf-8", super::assets::select("/assets/admin-C3KPgVqj.js", Some("br")).unwrap().unwrap().bytes),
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
        let (mut out, mut peer) = UnixStream::pair().unwrap();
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

        let (mut out, mut peer) = UnixStream::pair().unwrap();
        write_response(out.as_raw_fd(), "405 Method Not Allowed", "application/json; charset=utf-8", b"{}").unwrap();
        out.shutdown(std::net::Shutdown::Write).unwrap();
        let mut body = std::string::String::new();
        peer.read_to_string(&mut body).unwrap();
        assert!(body.contains("Allow: GET\r\n"));
    }
}
