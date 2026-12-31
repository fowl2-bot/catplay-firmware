//! Opt-in loader for a TLS certificate and key installed after flashing (#1132).
//!
//! The firmware ships no key material and links no TLS library, so nothing here
//! serves HTTPS: the WebUI stays plain HTTP. [`load`] is the single entry point
//! a future TLS listener must use; until then only [`status_response`] calls it.
//!
//! The checks are on file safety and PEM framing. They do not parse X.509,
//! check expiry, or prove that the key matches the certificate; the TLS library
//! must do that and keep plain HTTP if it fails.

extern crate alloc;

use alloc::{borrow::Cow, format, vec::Vec};
use core::mem::MaybeUninit;

const CERT_NAME: &str = "tls_cert.pem";
const KEY_NAME: &str = "tls_key.pem";
const MAX_PEM_BYTES: usize = 16 * 1024;
pub(super) const STATUS_PATH: &str = "/api/v1/tls";

/// Why the installed material is or is not usable. Never carries file contents.
#[derive(Copy, Clone, Debug, PartialEq, Eq)]
pub enum TlsReason {
    Ready,
    Missing,
    Unreadable,
    /// Symlink, or not a regular file (config directory: not a real directory).
    InsecureFile,
    InsecureKeyMode,
    TooLarge,
    MalformedCert,
    MalformedKey,
}

impl TlsReason {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Ready => "ready",
            Self::Missing => "missing",
            Self::Unreadable => "unreadable",
            Self::InsecureFile => "insecure_file",
            Self::InsecureKeyMode => "insecure_key_mode",
            Self::TooLarge => "too_large",
            Self::MalformedCert => "malformed_certificate",
            Self::MalformedKey => "malformed_key",
        }
    }
}

/// Validated PEM bytes. Deliberately not `Debug`, so the key cannot be logged
/// by formatting; both buffers are wiped on drop.
pub struct TlsMaterial {
    cert: Secret,
    key: Secret,
}

impl TlsMaterial {
    pub fn cert_pem(&self) -> &[u8] {
        &self.cert.0
    }

    pub fn key_pem(&self) -> &[u8] {
        &self.key.0
    }
}

struct Secret(Vec<u8>);

impl Drop for Secret {
    fn drop(&mut self) {
        for byte in self.0.iter_mut() {
            unsafe { core::ptr::write_volatile(byte, 0) };
        }
    }
}

struct Fd(libc::c_int);

impl Drop for Fd {
    fn drop(&mut self) {
        unsafe { libc::close(self.0) };
    }
}

/// `O_NOFOLLOW` rejects a symlinked final component. `O_NONBLOCK` keeps a FIFO
/// planted at the path from stalling the single-threaded web server.
fn open_at(dir: libc::c_int, name: &str, extra: libc::c_int) -> Result<Fd, TlsReason> {
    let mut path = Vec::with_capacity(name.len() + 1);
    path.extend_from_slice(name.as_bytes());
    path.push(0);
    let flags = libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_CLOEXEC | libc::O_NONBLOCK | extra;
    let fd = unsafe { libc::openat(dir, path.as_ptr().cast(), flags) };
    if fd >= 0 {
        return Ok(Fd(fd));
    }
    Err(match unsafe { *libc::__errno_location() } {
        libc::ENOENT => TlsReason::Missing,
        libc::ELOOP | libc::ENOTDIR => TlsReason::InsecureFile,
        _ => TlsReason::Unreadable,
    })
}

fn read_pem(dir: &Fd, name: &str, private: bool) -> Result<Secret, TlsReason> {
    let file = open_at(dir.0, name, 0)?;
    // All checks use the opened descriptor, so the path cannot be swapped
    // between the check and the read.
    let mut stat = MaybeUninit::<libc::stat>::zeroed();
    if unsafe { libc::fstat(file.0, stat.as_mut_ptr()) } != 0 {
        return Err(TlsReason::Unreadable);
    }
    let stat = unsafe { stat.assume_init() };
    if stat.st_mode & libc::S_IFMT != libc::S_IFREG {
        return Err(TlsReason::InsecureFile);
    }
    if private && !matches!(stat.st_mode & 0o7777, 0o600 | 0o400) {
        return Err(TlsReason::InsecureKeyMode);
    }
    if stat.st_size as u64 > MAX_PEM_BYTES as u64 {
        return Err(TlsReason::TooLarge);
    }
    // One spare byte detects a file that grew after fstat. The buffer never
    // reallocates, so no unwiped copy of the key is left behind.
    let mut data = Secret(alloc::vec![0u8; MAX_PEM_BYTES + 1]);
    let mut len = 0;
    while len < data.0.len() {
        let rest = &mut data.0[len..];
        let n = unsafe { libc::read(file.0, rest.as_mut_ptr().cast(), rest.len()) };
        if n < 0 {
            return Err(TlsReason::Unreadable);
        }
        if n == 0 {
            break;
        }
        len += n as usize;
    }
    if len > MAX_PEM_BYTES {
        return Err(TlsReason::TooLarge);
    }
    data.0.truncate(len);
    Ok(data)
}

fn is_base64(body_len: usize, padding: usize) -> bool {
    body_len > 0 && padding <= 2 && (body_len + padding) % 4 == 0
}

/// Accepts one or more complete PEM blocks with a label from `labels`, and
/// nothing but whitespace around them. Returns the block count.
fn pem_blocks(data: &[u8], labels: &[&str]) -> Option<usize> {
    let text = core::str::from_utf8(data).ok()?;
    let mut lines = text.lines().map(str::trim_ascii_end);
    let mut blocks = 0;
    while let Some(line) = lines.next() {
        if line.is_empty() {
            continue;
        }
        let label = line.strip_prefix("-----BEGIN ")?.strip_suffix("-----")?;
        if !labels.contains(&label) {
            return None;
        }
        let (mut body_len, mut padding) = (0, 0);
        loop {
            let line = lines.next()?;
            if let Some(end) = line.strip_prefix("-----END ") {
                if end.strip_suffix("-----")? != label {
                    return None;
                }
                break;
            }
            for byte in line.bytes() {
                match byte {
                    b'=' => padding += 1,
                    b'+' | b'/' if padding == 0 => body_len += 1,
                    b if b.is_ascii_alphanumeric() && padding == 0 => body_len += 1,
                    _ => return None,
                }
            }
        }
        if !is_base64(body_len, padding) {
            return None;
        }
        blocks += 1;
    }
    (blocks > 0).then_some(blocks)
}

/// Load `tls_cert.pem` and `tls_key.pem` from `config_dir`. Any failure means
/// "no TLS"; the caller carries on with plain HTTP.
pub fn load(config_dir: &str) -> Result<TlsMaterial, TlsReason> {
    let dir = open_at(libc::AT_FDCWD, config_dir, libc::O_DIRECTORY)?;
    let cert = read_pem(&dir, CERT_NAME, false)?;
    if pem_blocks(&cert.0, &["CERTIFICATE"]).is_none() {
        return Err(TlsReason::MalformedCert);
    }
    let key = read_pem(&dir, KEY_NAME, true)?;
    // Encrypted keys are rejected: nothing on the device can supply a passphrase.
    if pem_blocks(&key.0, &["PRIVATE KEY", "EC PRIVATE KEY", "RSA PRIVATE KEY"]) != Some(1) {
        return Err(TlsReason::MalformedKey);
    }
    Ok(TlsMaterial { cert, key })
}

/// `GET /api/v1/tls`. `https_serving` is always false until a TLS library is
/// linked, so `configured: true` cannot be mistaken for a working HTTPS port.
pub(super) fn status_response(method: &str, persist_dir: &str) -> super::RouteResponse {
    if method != "GET" {
        return super::RouteResponse::method_not_allowed("GET");
    }
    let reason = match load(&format!("{persist_dir}/c2a_config")) {
        Ok(_) => TlsReason::Ready,
        Err(reason) => reason,
    };
    let body = format!(
        "{{\"configured\":{},\"reason\":\"{}\",\"https_serving\":false}}",
        reason == TlsReason::Ready,
        reason.as_str()
    );
    let mut response = super::RouteResponse::json("200 OK", b"");
    response.body = Cow::Owned(body.into_bytes());
    response
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{PermissionsExt, symlink};
    use std::path::PathBuf;
    use std::string::String;

    // Framing fixtures only; these are not real certificates or keys.
    const CERT: &str = "-----BEGIN CERTIFICATE-----\nQUJDREVGRw==\n-----END CERTIFICATE-----\n";
    const KEY: &str = "-----BEGIN PRIVATE KEY-----\nQUJDREVGRw==\n-----END PRIVATE KEY-----\n";

    pub(crate) struct Dir(pub PathBuf);

    impl Dir {
        fn new(tag: &str) -> Self {
            let path = std::env::temp_dir()
                .join(std::format!("c2a-tls-{tag}-{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&path);
            std::fs::create_dir(&path).unwrap();
            Self(path)
        }

        fn path(&self) -> &str {
            self.0.to_str().unwrap()
        }

        fn write(&self, name: &str, data: &[u8], mode: u32) {
            let path = self.0.join(name);
            let _ = std::fs::remove_file(&path);
            std::fs::write(&path, data).unwrap();
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(mode)).unwrap();
        }

        fn valid(tag: &str) -> Self {
            let dir = Self::new(tag);
            dir.write(CERT_NAME, CERT.as_bytes(), 0o644);
            dir.write(KEY_NAME, KEY.as_bytes(), 0o600);
            dir
        }

        fn reason(&self) -> Option<TlsReason> {
            load(self.path()).err()
        }
    }

    impl Drop for Dir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn valid_pem_is_accepted_with_either_private_mode() {
        let dir = Dir::valid("valid");
        for mode in [0o600, 0o400] {
            dir.write(KEY_NAME, KEY.as_bytes(), mode);
            let material = load(dir.path()).ok().unwrap();
            assert_eq!(material.cert_pem(), CERT.as_bytes());
            assert_eq!(material.key_pem(), KEY.as_bytes());
        }
        // A CRLF certificate chain is valid PEM.
        dir.write(CERT_NAME, CERT.repeat(2).replace('\n', "\r\n").as_bytes(), 0o644);
        assert_eq!(dir.reason(), None);
    }

    #[test]
    fn missing_directory_or_either_file_is_missing() {
        let dir = Dir::new("missing");
        assert_eq!(load("/nonexistent/c2a_config").err(), Some(TlsReason::Missing));
        assert_eq!(dir.reason(), Some(TlsReason::Missing));
        dir.write(CERT_NAME, CERT.as_bytes(), 0o644);
        assert_eq!(dir.reason(), Some(TlsReason::Missing));
        dir.write(KEY_NAME, KEY.as_bytes(), 0o600);
        std::fs::remove_file(dir.0.join(CERT_NAME)).unwrap();
        assert_eq!(dir.reason(), Some(TlsReason::Missing));
    }

    #[test]
    fn symlinks_and_non_regular_files_are_rejected() {
        for name in [CERT_NAME, KEY_NAME] {
            let dir = Dir::valid("symlink");
            let target = dir.0.join("real");
            std::fs::rename(dir.0.join(name), &target).unwrap();
            symlink(&target, dir.0.join(name)).unwrap();
            assert_eq!(dir.reason(), Some(TlsReason::InsecureFile), "{name}");

            std::fs::remove_file(dir.0.join(name)).unwrap();
            std::fs::create_dir(dir.0.join(name)).unwrap();
            assert_eq!(dir.reason(), Some(TlsReason::InsecureFile), "{name}");

            std::fs::remove_dir(dir.0.join(name)).unwrap();
            let fifo = std::ffi::CString::new(dir.0.join(name).to_str().unwrap()).unwrap();
            assert_eq!(unsafe { libc::mkfifo(fifo.as_ptr(), 0o600) }, 0);
            assert_eq!(dir.reason(), Some(TlsReason::InsecureFile), "{name}");
        }
        let real = Dir::valid("symlink-dir-target");
        let parent = Dir::new("symlink-dir");
        let link = parent.0.join("c2a_config");
        symlink(&real.0, &link).unwrap();
        assert_eq!(load(link.to_str().unwrap()).err(), Some(TlsReason::InsecureFile));
    }

    #[test]
    fn oversized_files_are_rejected_at_the_exact_bound() {
        for (name, pem, mode) in [(CERT_NAME, CERT, 0o644), (KEY_NAME, KEY, 0o600)] {
            let dir = Dir::valid("size");
            let mut data = String::from(pem);
            data.push_str(&"\n".repeat(MAX_PEM_BYTES - pem.len()));
            dir.write(name, data.as_bytes(), mode);
            assert_eq!(dir.reason(), None, "{name}");
            data.push('\n');
            dir.write(name, data.as_bytes(), mode);
            assert_eq!(dir.reason(), Some(TlsReason::TooLarge), "{name}");
        }
    }

    #[test]
    fn key_modes_other_than_owner_only_are_rejected() {
        let dir = Dir::valid("mode");
        for mode in [0o644, 0o640, 0o604, 0o660, 0o620, 0o700, 0o4600] {
            dir.write(KEY_NAME, KEY.as_bytes(), mode);
            assert_eq!(dir.reason(), Some(TlsReason::InsecureKeyMode), "{mode:o}");
        }
    }

    #[test]
    fn malformed_pem_is_rejected() {
        let bad = [
            "",
            "not pem",
            "-----BEGIN CERTIFICATE-----\nQUJD\n",
            "-----BEGIN CERTIFICATE-----\n-----END CERTIFICATE-----\n",
            "-----BEGIN CERTIFICATE-----\nQUJD\n-----END PRIVATE KEY-----\n",
            "-----BEGIN CERTIFICATE-----\nQU!D\n-----END CERTIFICATE-----\n",
            "-----BEGIN CERTIFICATE-----\nQU=D\n-----END CERTIFICATE-----\n",
            "-----BEGIN CERTIFICATE-----\nQUJDR\n-----END CERTIFICATE-----\n",
        ];
        let dir = Dir::valid("pem");
        for text in bad {
            dir.write(CERT_NAME, text.as_bytes(), 0o644);
            assert_eq!(dir.reason(), Some(TlsReason::MalformedCert), "{text:?}");
        }
        // A key pasted into the certificate slot, and trailing junk.
        for text in [String::from(KEY), std::format!("{CERT}junk\n")] {
            dir.write(CERT_NAME, text.as_bytes(), 0o644);
            assert_eq!(dir.reason(), Some(TlsReason::MalformedCert), "{text:?}");
        }
        dir.write(CERT_NAME, CERT.as_bytes(), 0o644);
        let encrypted = KEY.replace("PRIVATE KEY", "ENCRYPTED PRIVATE KEY");
        for text in [String::from(CERT), KEY.repeat(2), encrypted] {
            dir.write(KEY_NAME, text.as_bytes(), 0o600);
            assert_eq!(dir.reason(), Some(TlsReason::MalformedKey), "{text:?}");
        }
    }

    #[test]
    fn status_reports_only_fixed_fields() {
        let persist = Dir::new("status");
        let config = persist.0.join("c2a_config");
        let body = |method| {
            let response = status_response(method, persist.path());
            (response.code, String::from_utf8(response.body.into_owned()).unwrap())
        };
        assert_eq!(body("GET"), ("200 OK",
            r#"{"configured":false,"reason":"missing","https_serving":false}"#.into()));
        std::fs::create_dir(&config).unwrap();
        std::fs::write(config.join(CERT_NAME), CERT).unwrap();
        std::fs::write(config.join(KEY_NAME), KEY).unwrap();
        std::fs::set_permissions(config.join(KEY_NAME), std::fs::Permissions::from_mode(0o600)).unwrap();
        assert_eq!(body("GET"), ("200 OK",
            r#"{"configured":true,"reason":"ready","https_serving":false}"#.into()));
        assert_eq!(body("PUT").0, "405 Method Not Allowed");
    }
}
