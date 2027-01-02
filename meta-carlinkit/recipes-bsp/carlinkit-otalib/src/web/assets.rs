//! Embedded, precompressed, immutable mobile dashboard. No filesystem reads,
//! Node/Vite/Brotli/gzip encoder, runtime compression or client-controlled path.
//!
//! SOURCE PIN: catplay main@a48963fe9f843bb760bb5839b96c3d920e381a32 (album art + A/B firmware update panel)
//! SHA-256/size for all variants: assets/asset-manifest.json, checked offline.

struct Source {
    mime: &'static str,
    identity: &'static [u8],
    br: &'static [u8],
    gzip: &'static [u8],
}

pub(super) struct Selected {
    pub(super) mime: &'static str,
    pub(super) bytes: &'static [u8],
    pub(super) encoding: Option<&'static str>,
    pub(super) is_html: bool,
}

const HTML: Source = Source {
    mime: "text/html; charset=utf-8",
    identity: include_bytes!("assets/admin.html"),
    br: include_bytes!("assets/admin.html.br"),
    gzip: include_bytes!("assets/admin.html.gz"),
};
const JS: Source = Source {
    mime: "text/javascript; charset=utf-8",
    identity: include_bytes!("assets/assets/admin-jIGHGFKW.js"),
    br: include_bytes!("assets/assets/admin-jIGHGFKW.js.br"),
    gzip: include_bytes!("assets/assets/admin-jIGHGFKW.js.gz"),
};

// Use a fixed two-entry lookup: no directory traversal, wildcard filenames,
// extension MIME guessing or user-supplied filesystem operations.
fn source(path: &str) -> Option<(&'static Source, bool)> {
    match path {
        "/" | "/admin.html" => Some((&HTML, true)),
        "/assets/admin-jIGHGFKW.js" => Some((&JS, false)),
        _ => None,
    }
}

// RFC 9110 quality values are integers from 0 to 1000 in thousandths. Reject
// malformed/overprecision values rather than accidentally treating q=0 as yes.
fn qvalue(raw: &str) -> Option<u16> {
    let v = raw.trim();
    if v == "0" {
        return Some(0);
    }
    if v == "1" {
        return Some(1000);
    }
    let (whole, fraction) = v.split_once('.')?;
    if fraction.len() > 3 || !fraction.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    if whole == "1" {
        return if fraction.bytes().all(|b| b == b'0') {
            Some(1000)
        } else {
            None
        };
    }
    if whole != "0" {
        return None;
    }
    let mut result = 0u16;
    for b in fraction.bytes() {
        result = result * 10 + (b - b'0') as u16;
    }
    for _ in fraction.len()..3 {
        result *= 10;
    }
    Some(result)
}

#[derive(Default)]
struct Accept {
    br: Option<u16>,
    gzip: Option<u16>,
    identity: Option<u16>,
    wildcard: Option<u16>,
}

impl Accept {
    fn parse(header: Option<&str>) -> Result<Self, ()> {
        let mut result = Self::default();
        let Some(raw) = header else {
            return Ok(result);
        };
        if raw.len() > 512 || !raw.is_ascii() {
            return Err(());
        }
        if raw.is_empty() {
            return Ok(result);
        }
        for item in raw.split(',') {
            let mut parts = item.split(';');
            let name = parts.next().ok_or(())?.trim();
            if name.is_empty()
                || !name
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'*')
            {
                return Err(());
            }
            let quality = match parts.next() {
                None => 1000,
                Some(param) => {
                    let (key, value) = param.trim().split_once('=').ok_or(())?;
                    if !key.trim().eq_ignore_ascii_case("q") {
                        return Err(());
                    }
                    qvalue(value).ok_or(())?
                }
            };
            if parts.next().is_some() {
                return Err(());
            }
            let slot = if name.eq_ignore_ascii_case("br") {
                &mut result.br
            } else if name.eq_ignore_ascii_case("gzip") {
                &mut result.gzip
            } else if name.eq_ignore_ascii_case("identity") {
                &mut result.identity
            } else if name == "*" {
                &mut result.wildcard
            } else {
                continue;
            }; // e.g. deflate is unsupported, but legal
            if slot.replace(quality).is_some() {
                return Err(());
            }
        }
        Ok(result)
    }
}

/// `None` path => 404. `Some(Err(()))` => 406 Not Acceptable. The absence of
/// Accept-Encoding means *identity*, not Brotli: plain HTTP Safari/clients may
/// not advertise br. Among accepted compression methods, respect quality,
/// choosing Brotli on a tie. No dynamic compression or heap copy.
pub(super) fn select(path: &str, header: Option<&str>) -> Option<Result<Selected, ()>> {
    let (src, is_html) = source(path)?;
    let qualities = match Accept::parse(header) {
        Ok(q) => q,
        Err(_) => return Some(Err(())),
    };
    let permitted = header.is_some();
    let wildcard = qualities.wildcard.unwrap_or(0);
    let br = if permitted {
        qualities.br.unwrap_or(wildcard)
    } else {
        0
    };
    let gzip = if permitted {
        qualities.gzip.unwrap_or(wildcard)
    } else {
        0
    };
    let identity = qualities
        .identity
        .unwrap_or(if qualities.wildcard == Some(0) {
            0
        } else {
            1000
        });
    let (bytes, encoding) = if br > 0 && br >= gzip {
        (src.br, Some("br"))
    } else if gzip > 0 {
        (src.gzip, Some("gzip"))
    } else if identity > 0 {
        (src.identity, None)
    } else {
        return Some(Err(()));
    };
    Some(Ok(Selected {
        mime: src.mime,
        bytes,
        encoding,
        is_html,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn immutable_paths_and_sizes_match_built_bundle() {
        assert_eq!(HTML.identity.len(), 59495);
        assert_eq!(HTML.br.len(), 12630);
        assert_eq!(HTML.gzip.len(), 14846);
        assert_eq!(JS.identity.len(), 181650);
        assert_eq!(JS.br.len(), 46101);
        assert_eq!(JS.gzip.len(), 54620);
        let html = core::str::from_utf8(HTML.identity).unwrap();
        assert!(html.contains("./assets/admin-jIGHGFKW.js"));
        assert!(html.contains("img-src blob:"));
        assert!(!html.contains("img-src data:"));
        assert!(!html.contains("img-src *"));
        assert!(select("/favicon.ico", None).is_none());
        assert!(select("/assets/../admin.html", None).is_none());
        assert!(select("/assets/admin-evil.js", None).is_none());
        assert!(
            select("/assets/admin-jIGHGFKW.js", None)
                .unwrap()
                .unwrap()
                .mime
                .starts_with("text/javascript")
        );
    }

    #[test]
    fn negotiate_brotli_gzip_identity_and_quality() {
        assert!(select("/", None).unwrap().unwrap().encoding.is_none());
        assert_eq!(
            select("/", Some("br,gzip")).unwrap().unwrap().encoding,
            Some("br")
        );
        assert_eq!(
            select("/", Some("gzip, deflate"))
                .unwrap()
                .unwrap()
                .encoding,
            Some("gzip")
        );
        assert_eq!(
            select("/admin.html", Some("br;q=0.4,gzip;q=0.8"))
                .unwrap()
                .unwrap()
                .encoding,
            Some("gzip")
        );
        assert_eq!(
            select("/", Some("br;q=0.8,gzip;q=0.8"))
                .unwrap()
                .unwrap()
                .encoding,
            Some("br")
        );
        assert_eq!(
            select("/", Some("*;q=0,gzip;q=0.5"))
                .unwrap()
                .unwrap()
                .encoding,
            Some("gzip")
        );
        assert!(
            select("/", Some("br;q=0,gzip;q=0"))
                .unwrap()
                .unwrap()
                .encoding
                .is_none()
        );
        assert!(
            select("/", Some("br;q=0,gzip;q=0,identity;q=0"))
                .unwrap()
                .is_err()
        );
        assert!(select("/", Some("*;q=0")).unwrap().is_err());
    }

    #[test]
    fn reject_malformed_and_ambiguous_encoding_quality() {
        for raw in [
            "br;q=1.2",
            "br;q=0.1234",
            "br;q=no",
            "br;q=-1",
            "br;q=0.5;foo=1",
            "br,br",
            "gzip,",
            ",gzip",
            "br;q=0.5,gzip;q=0.8,gzip;q=0.1",
        ] {
            assert!(select("/", Some(raw)).unwrap().is_err(), "{raw}");
        }
    }
}
