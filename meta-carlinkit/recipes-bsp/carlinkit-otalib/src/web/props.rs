extern crate alloc;

use alloc::{
    format,
    string::{String, ToString},
    vec,
    vec::Vec,
};
use core::{fmt::Write, mem::MaybeUninit};

pub const PROP_DEFS_PATH: &str = "/etc/carlinkit/props.tsv";
// Persisted on verified /persist (created 0700 by boot persist setup) so the
// WebUI SSH toggle survives reboot. The private parent must be mode 0700,
// owned by this process's UID; until provisioning, defaults load and writes
// fail closed.
pub const PROP_VALUES_PATH: &str = "/persist/c2a_config/props.tsv";

const BUILTIN_PROP_DEFS: &str = include_str!("../../props.tsv");

// Defensive limits for property files on the open-access local WebUI path.
// Never allocate from an untrusted st_size unchecked.
const MAX_PROPS_FILE_BYTES: usize = 32 * 1024;
const MAX_PROPS: usize = 64;
const MAX_NAME_BYTES: usize = 64;
const MAX_VALUE_BYTES: usize = 256;
const MAX_ENUM_VALUES: usize = 32;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum PropType {
    Enum { values: Vec<String> },
    Bool,
    Int { min: i32, max: i32 },
    String { min_len: usize, max_len: usize },
}

#[derive(Clone, Debug)]
pub struct Prop {
    pub name: String,
    pub ty: PropType,
    pub value: String,
    /// Validated value from the device definitions; persisted overrides
    /// never change it. Reported on GET /props so clients can show "default".
    pub default: String,
}

pub struct PropStore {
    props: Vec<Prop>,
    persist_path: &'static str,
}

impl PropStore {
    pub fn load() -> Self {
        Self::load_with_paths(PROP_DEFS_PATH, PROP_VALUES_PATH)
    }

    pub(super) fn load_with_paths(def_path: &str, persist_path: &'static str) -> Self {
        let defs_text = read_file_text(def_path).unwrap_or_else(|_| BUILTIN_PROP_DEFS.to_string());
        let mut props = parse_props_file(&defs_text).unwrap_or_else(|_| parse_props_file(BUILTIN_PROP_DEFS).unwrap_or_else(|_| vec![]));

        if let Ok(values_text) = read_private_props_file(persist_path)
            && let Ok(overrides) = parse_props_file(&values_text)
        {
            apply_overrides(&mut props, &overrides);
        }

        Self { props, persist_path }
    }

    pub fn all(&self) -> &[Prop] {
        &self.props
    }

    pub fn get(&self, name: &str) -> Option<&str> {
        self.props.iter().find(|prop| prop.name == name).map(|prop| prop.value.as_str())
    }

    pub fn set(&mut self, name: &str, value: &str) -> Result<&str, String> {
        let Some(idx) = self.props.iter().position(|prop| prop.name == name) else {
            return Err("unknown prop".to_string());
        };
        if is_local_provision_only(name) {
            return Err("property is provisioned locally only".to_string());
        }

        let normalized = validate_value(&self.props[idx].ty, value).map_err(ToString::to_string)?;
        let old = self.props[idx].value.clone();
        self.props[idx].value = normalized;

        if let Err((err, committed)) = write_props_file(self.persist_path, &self.props) {
            // A directory fsync can fail *after* rename succeeds; in that case
            // disk already contains the new value, so never roll memory back.
            if !committed { self.props[idx].value = old; }
            return Err(format!("persist failed: {err}"));
        }

        Ok(self.props[idx].value.as_str())
    }
}

/// Capability properties that must be provisioned locally in the device
/// configuration, never enabled through the open local HTTP props API.
pub fn is_local_provision_only(name: &str) -> bool {
    matches!(name, "ota_write_enabled")
}

pub fn props_to_json(props: &[Prop]) -> String {
    let mut out = String::with_capacity(1024);
    out.push('[');

    for (idx, prop) in props.iter().enumerate() {
        if idx > 0 {
            out.push(',');
        }

        out.push('{');
        out.push_str("\"name\":\"");
        push_json_escaped(&mut out, &prop.name);
        out.push_str("\",\"value\":\"");
        push_json_escaped(&mut out, &prop.value);
        out.push_str("\",\"default\":\"");
        push_json_escaped(&mut out, &prop.default);
        out.push('"');

        match &prop.ty {
            PropType::Enum { values } => {
                out.push_str(",\"type\":\"enum\",\"values\":[");
                for (v_idx, value) in values.iter().enumerate() {
                    if v_idx > 0 {
                        out.push(',');
                    }
                    out.push('"');
                    push_json_escaped(&mut out, value);
                    out.push('"');
                }
                out.push(']');
            }
            PropType::Bool => {
                out.push_str(",\"type\":\"bool\"");
            }
            PropType::Int { min, max } => {
                let _ = write!(&mut out, ",\"type\":\"int\",\"min\":{},\"max\":{}", min, max);
            }
            PropType::String { min_len, max_len } => {
                let _ = write!(&mut out, ",\"type\":\"string\",\"min_len\":{},\"max_len\":{}", min_len, max_len);
            }
        }

        out.push('}');
    }

    out.push(']');
    out
}

fn apply_overrides(props: &mut [Prop], overrides: &[Prop]) {
    for override_prop in overrides {
        let Some(target) = props.iter_mut().find(|x| x.name == override_prop.name) else {
            continue;
        };

        if !same_type(&target.ty, &override_prop.ty) {
            continue;
        }

        if let Ok(normalized) = validate_value(&target.ty, &override_prop.value) {
            target.value = normalized;
        }
    }
}

fn same_type(a: &PropType, b: &PropType) -> bool {
    match (a, b) {
        (PropType::Bool, PropType::Bool) => true,
        (PropType::Int { min: amin, max: amax }, PropType::Int { min: bmin, max: bmax }) => amin == bmin && amax == bmax,
        (
            PropType::String {
                min_len: amin,
                max_len: amax,
            },
            PropType::String {
                min_len: bmin,
                max_len: bmax,
            },
        ) => amin == bmin && amax == bmax,
        (PropType::Enum { values: a }, PropType::Enum { values: b }) => a == b,
        _ => false,
    }
}

fn parse_props_file(input: &str) -> Result<Vec<Prop>, &'static str> {
    if input.len() > MAX_PROPS_FILE_BYTES { return Err("oversized property file"); }
    let mut out: Vec<Prop> = Vec::new();

    for raw_line in input.lines() {
        let line = raw_line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }

        let prop = parse_line(line)?;
        if out.len() >= MAX_PROPS { return Err("too many properties"); }
        if out.iter().any(|known| known.name == prop.name) {
            return Err("duplicate property name");
        }
        out.push(prop);
    }

    Ok(out)
}

fn parse_line(line: &str) -> Result<Prop, &'static str> {
    let mut parts = line.splitn(4, '\t');

    let name = parts.next().ok_or("missing name")?;
    let ty = parts.next().ok_or("missing type")?;
    let spec = parts.next().ok_or("missing spec")?;
    let value = parts.next().ok_or("missing value")?;

    validate_name(name)?;
    let parsed_type = parse_type(ty, spec)?;
    let normalized = validate_value(&parsed_type, value)?;

    Ok(Prop {
        name: name.to_string(),
        ty: parsed_type,
        default: normalized.clone(),
        value: normalized,
    })
}

fn parse_type(ty: &str, spec: &str) -> Result<PropType, &'static str> {
    match ty {
        "enum" => {
            let mut values = Vec::new();
            for item in spec.split(',') {
                if item.is_empty() {
                    continue;
                }
                validate_token(item)?;
                if item.len() > MAX_NAME_BYTES || values.len() >= MAX_ENUM_VALUES {
                    return Err("invalid enum definition");
                }
                values.push(item.to_string());
            }
            if values.is_empty() {
                return Err("enum requires at least one value");
            }
            Ok(PropType::Enum { values })
        }
        "bool" => {
            if spec != "-" {
                return Err("bool spec must be '-'");
            }
            Ok(PropType::Bool)
        }
        "int" => {
            let (min, max) = parse_range_i32(spec)?;
            Ok(PropType::Int { min, max })
        }
        "string" => {
            let (min_len, max_len) = parse_range_usize(spec)?;
            Ok(PropType::String { min_len, max_len })
        }
        _ => Err("unknown type"),
    }
}

fn parse_range_i32(spec: &str) -> Result<(i32, i32), &'static str> {
    let (min_s, max_s) = parse_range_parts(spec)?;
    let min = min_s.parse::<i32>().map_err(|_| "invalid int range")?;
    let max = max_s.parse::<i32>().map_err(|_| "invalid int range")?;
    if min > max {
        return Err("invalid int range");
    }
    Ok((min, max))
}

fn parse_range_usize(spec: &str) -> Result<(usize, usize), &'static str> {
    let (min_s, max_s) = parse_range_parts(spec)?;
    let min = min_s.parse::<usize>().map_err(|_| "invalid string range")?;
    let max = max_s.parse::<usize>().map_err(|_| "invalid string range")?;
    if min > max || max > MAX_VALUE_BYTES {
        return Err("invalid string range");
    }
    Ok((min, max))
}

fn parse_range_parts(spec: &str) -> Result<(&str, &str), &'static str> {
    let mut parts = spec.splitn(2, ':');
    let a = parts.next().ok_or("missing range")?;
    let b = parts.next().ok_or("missing range")?;
    Ok((a, b))
}

fn validate_value(ty: &PropType, value: &str) -> Result<String, &'static str> {
    if value.len() > MAX_VALUE_BYTES || value.chars().any(char::is_control) {
        return Err("invalid property value");
    }
    match ty {
        PropType::Enum { values } => {
            if values.iter().any(|x| x == value) {
                Ok(value.to_string())
            } else {
                Err("enum value is not allowed")
            }
        }
        PropType::Bool => match value {
            "true" | "1" => Ok("true".to_string()),
            "false" | "0" => Ok("false".to_string()),
            _ => Err("bool accepts only true/false/1/0"),
        },
        PropType::Int { min, max } => {
            let parsed = value.parse::<i32>().map_err(|_| "invalid int")?;
            if parsed < *min || parsed > *max {
                return Err("int out of range");
            }
            Ok(parsed.to_string())
        }
        PropType::String { min_len, max_len } => {
            validate_token(value)?;
            let len = value.len();
            if len < *min_len || len > *max_len {
                return Err("string length out of range");
            }
            Ok(value.to_string())
        }
    }
}

fn validate_name(name: &str) -> Result<(), &'static str> {
    if name.is_empty() || name.len() > MAX_NAME_BYTES
        || !name.as_bytes()[0].is_ascii_alphanumeric()
        || !name.bytes().all(|c| c.is_ascii_alphanumeric() || b"._-".contains(&c)) {
        return Err("invalid property name");
    }
    Ok(())
}

fn validate_token(value: &str) -> Result<(), &'static str> {
    if value.chars().any(|c| c == '\t' || c == '\r' || c == '\n') {
        return Err("value contains forbidden control char");
    }
    Ok(())
}

fn serialize_props_file(props: &[Prop]) -> String {
    let mut out = String::with_capacity(1024);
    out.push_str("# name\ttype\tspec\tvalue\n");

    for prop in props {
        let (ty_str, spec) = type_to_fields(&prop.ty);
        out.push_str(&prop.name);
        out.push('\t');
        out.push_str(ty_str);
        out.push('\t');
        out.push_str(&spec);
        out.push('\t');
        out.push_str(&prop.value);
        out.push('\n');
    }

    out
}

fn type_to_fields(ty: &PropType) -> (&'static str, String) {
    match ty {
        PropType::Enum { values } => ("enum", values.join(",")),
        PropType::Bool => ("bool", "-".to_string()),
        PropType::Int { min, max } => ("int", format!("{}:{}", min, max)),
        PropType::String { min_len, max_len } => ("string", format!("{}:{}", min_len, max_len)),
    }
}

/// Close every owned descriptor, including all early rejection paths.
struct OwnedFd(libc::c_int);

impl Drop for OwnedFd {
    fn drop(&mut self) { unsafe { libc::close(self.0); } }
}

fn private_path(path: &str) -> Result<(&str, &str), &'static str> {
    let (parent, name) = path.rsplit_once('/').ok_or("invalid property path")?;
    if !parent.starts_with('/') || parent.contains('\0') || name.is_empty()
        || name.len() > MAX_NAME_BYTES || !name.bytes().all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
        || name == "." || name == ".." {
        return Err("invalid property path");
    }
    Ok((parent, name))
}

/// Open a private directory, never following its final symlink. No mkdir here:
/// if an administrator has not provisioned a secure directory, writes fail.
fn private_dir(path: &str) -> Result<(OwnedFd, &str), &'static str> {
    let (parent, name) = private_path(path)?;
    let c_parent = format!("{parent}\0");
    let fd = unsafe { libc::open(c_parent.as_ptr().cast(), libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC) };
    if fd < 0 { return Err("private directory unavailable"); }
    let fd = OwnedFd(fd);
    let mut st = MaybeUninit::<libc::stat>::uninit();
    if unsafe { libc::fstat(fd.0, st.as_mut_ptr()) } != 0 { return Err("private directory stat failed"); }
    let st = unsafe { st.assume_init() };
    if (st.st_mode & libc::S_IFMT) != libc::S_IFDIR
        || (st.st_mode & 0o7777) != 0o700
        || st.st_uid != unsafe { libc::geteuid() } {
        return Err("private directory permissions invalid");
    }
    Ok((fd, name))
}

fn validate_private_file(fd: libc::c_int) -> Result<usize, &'static str> {
    let mut st = MaybeUninit::<libc::stat>::uninit();
    if unsafe { libc::fstat(fd, st.as_mut_ptr()) } != 0 { return Err("private file stat failed"); }
    let st = unsafe { st.assume_init() };
    if (st.st_mode & libc::S_IFMT) != libc::S_IFREG
        || (st.st_mode & 0o7777) != 0o600 || st.st_nlink != 1
        || st.st_uid != unsafe { libc::geteuid() } {
        return Err("private file permissions invalid");
    }
    let size = usize::try_from(st.st_size).map_err(|_| "invalid property file size")?;
    if size > MAX_PROPS_FILE_BYTES { return Err("oversized property file"); }
    Ok(size)
}

fn read_private_props_file(path: &str) -> Result<String, &'static str> {
    let (dir, name) = private_dir(path)?;
    let c_name = format!("{name}\0");
    let fd = unsafe { libc::openat(dir.0, c_name.as_ptr().cast(),
        libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_CLOEXEC | libc::O_NONBLOCK) };
    if fd < 0 { return Err("private file unavailable"); }
    let fd = OwnedFd(fd);
    let size = validate_private_file(fd.0)?;
    let mut buf = vec![0u8; size];
    let mut off = 0usize;
    while off < size {
        let n = unsafe { libc::read(fd.0, buf[off..].as_mut_ptr().cast(), size - off) };
        if n <= 0 { return Err("short private property read"); }
        off += n as usize;
    }
    String::from_utf8(buf).map_err(|_| "invalid private property text")
}

/// Commit a complete, validated settings snapshot via same-directory atomic
/// rename. Old contents survive a failed create/write/fsync. The containing
/// directory must be explicitly provisioned and 0700; file stays 0600.
fn write_props_file(path: &str, props: &[Prop]) -> Result<(), (&'static str, bool)> {
    let body = serialize_props_file(props);
    if body.len() > MAX_PROPS_FILE_BYTES { return Err(("oversized serialized properties", false)); }
    let (dir, name) = private_dir(path).map_err(|e| (e, false))?;
    let c_name = format!("{name}\0");
    let old = unsafe { libc::openat(dir.0, c_name.as_ptr().cast(), libc::O_RDONLY | libc::O_CLOEXEC | libc::O_NOFOLLOW | libc::O_NONBLOCK) };
    if old >= 0 {
        let old = OwnedFd(old);
        validate_private_file(old.0).map_err(|e| (e, false))?;
    } else if unsafe { *libc::__errno_location() } != libc::ENOENT {
        return Err(("invalid existing private property file", false));
    }
    // O_EXCL within a private parent prevents temp collision/race clobbers.
    // A stale file causes a safe error, not truncation or overwrite.
    let tmp = format!(".{name}.{}.tmp\0", unsafe { libc::getpid() });
    let raw = unsafe { libc::openat(dir.0, tmp.as_ptr().cast(),
        libc::O_WRONLY | libc::O_CREAT | libc::O_EXCL | libc::O_NOFOLLOW | libc::O_CLOEXEC, 0o600) };
    if raw < 0 { return Err(("private temporary property file unavailable", false)); }
    let tmp_fd = OwnedFd(raw);
    let mut committed = false;
    let result: Result<(), &'static str> = (|| {
        let mut off = 0usize;
        let bytes = body.as_bytes();
        while off < bytes.len() {
            let n = unsafe { libc::write(tmp_fd.0, bytes[off..].as_ptr().cast(), bytes.len() - off) };
            if n <= 0 { return Err("private property write failed"); }
            off += n as usize;
        }
        if unsafe { libc::fsync(tmp_fd.0) } != 0 { return Err("private property sync failed"); }
        if unsafe { libc::renameat(dir.0, tmp.as_ptr().cast(), dir.0, c_name.as_ptr().cast()) } != 0 {
            return Err("private property rename failed");
        }
        committed = true;
        if unsafe { libc::fsync(dir.0) } != 0 { return Err("private directory sync failed"); }
        Ok(())
    })();
    if result.is_err() {
        unsafe { libc::unlinkat(dir.0, tmp.as_ptr().cast(), 0); }
    }
    result.map_err(|err| (err, committed))
}

/// Property definitions need not be private, but must be a bounded,
/// non-symlink, non-writable-by-others regular file. Do not block on FIFOs.
fn read_file_text(path: &str) -> Result<String, &'static str> {
    private_path(path)?; // absolute path, bounded simple final name
    let c_path = format!("{path}\0");
    let raw = unsafe { libc::open(c_path.as_ptr().cast(), libc::O_RDONLY | libc::O_NOFOLLOW
        | libc::O_NONBLOCK | libc::O_CLOEXEC) };
    if raw < 0 { return Err("property definitions unavailable"); }
    let fd = OwnedFd(raw);
    let mut st = MaybeUninit::<libc::stat>::uninit();
    if unsafe { libc::fstat(fd.0, st.as_mut_ptr()) } != 0 { return Err("definition stat failed"); }
    let st = unsafe { st.assume_init() };
    if (st.st_mode & libc::S_IFMT) != libc::S_IFREG || st.st_nlink != 1
        || (st.st_mode & 0o022) != 0
        || (st.st_uid != 0 && st.st_uid != unsafe { libc::geteuid() }) {
        return Err("unsafe property definitions");
    }
    let size = usize::try_from(st.st_size).map_err(|_| "invalid property file size")?;
    if size > MAX_PROPS_FILE_BYTES { return Err("oversized property file"); }
    let mut buf = vec![0u8; size];
    let mut off = 0usize;
    while off < size {
        let n = unsafe { libc::read(fd.0, buf[off..].as_mut_ptr().cast(), size - off) };
        if n <= 0 { return Err("short property definition read"); }
        off += n as usize;
    }
    String::from_utf8(buf).map_err(|_| "property definitions not utf8")
}

fn push_json_escaped(out: &mut String, input: &str) {
    for ch in input.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c.is_control() => out.push('?'),
            c => out.push(c),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{PropType, parse_props_file, props_to_json, serialize_props_file, validate_value};

    #[test]
    fn get_props_reports_definition_default_beside_persisted_value() {
        let (dir, file) = private_fixture();
        let defs = dir.join("definitions.tsv");
        std::fs::write(&defs, "native_dashboard\tbool\t-\tfalse\nallow_log_export\tbool\t-\ttrue\n").unwrap();
        let values: &'static str = std::boxed::Box::leak(file.to_string_lossy().into_owned().into_boxed_str());
        let mut store = super::PropStore::load_with_paths(defs.to_str().unwrap(), values);
        assert_eq!(props_to_json(store.all()),
            r#"[{"name":"native_dashboard","value":"false","default":"false","type":"bool"},{"name":"allow_log_export","value":"true","default":"true","type":"bool"}]"#);
        store.set("native_dashboard", "true").unwrap();
        store.set("allow_log_export", "false").unwrap();
        // Saved value differs from default, survives reload, default stays from definitions.
        let reloaded = super::PropStore::load_with_paths(defs.to_str().unwrap(), values);
        for store in [&store, &reloaded] {
            let p = &store.all()[0];
            assert_eq!((p.value.as_str(), p.default.as_str()), ("true", "false"));
            let p = &store.all()[1];
            assert_eq!((p.value.as_str(), p.default.as_str()), ("false", "true"));
        }
        assert!(props_to_json(reloaded.all()).contains(r#""name":"allow_log_export","value":"false","default":"true""#));
        // The persisted file keeps its existing four-column format.
        let saved = std::fs::read_to_string(&file).unwrap();
        assert!(saved.contains("native_dashboard\tbool\t-\ttrue\n"), "{saved}");
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn parse_file_and_normalize() {
        let text = "wifi.enabled\tbool\t-\t1\n";
        let props = parse_props_file(text).unwrap();
        assert_eq!(props.len(), 1);
        assert_eq!(props[0].value, "true");
    }

    #[test]
    fn validate_int_range() {
        let ty = PropType::Int { min: 0, max: 10 };
        assert!(validate_value(&ty, "-1").is_err());
        assert_eq!(validate_value(&ty, "7").unwrap(), "7");
    }

    #[test]
    fn property_definitions_fail_closed_on_duplicates_and_limits() {
        assert!(parse_props_file("a\tbool\t-\ttrue\na\tbool\t-\tfalse\n").is_err());
        assert!(parse_props_file(".hidden\tbool\t-\ttrue\n").is_err());
        assert!(parse_props_file("a/b\tbool\t-\ttrue\n").is_err());
        assert!(parse_props_file("a\tstring\t0:257\tval\n").is_err());
        assert!(parse_props_file(&"#".repeat(super::MAX_PROPS_FILE_BYTES + 1)).is_err());
        assert!(parse_props_file(&(0..=super::MAX_PROPS).map(|i| std::format!("p{i}\tbool\t-\ttrue\n")).collect::<String>()).is_err());
        let too_many_enum = (0..=super::MAX_ENUM_VALUES).map(|i| std::format!("v{i}")).collect::<Vec<_>>().join(",");
        assert!(parse_props_file(&std::format!("mode\tenum\t{too_many_enum}\tv0\n")).is_err());
        assert!(parse_props_file(&std::format!("note\tstring\t0:256\t{}\n", "x".repeat(257))).is_err());
        assert!(parse_props_file("bad\tstring\t0:256\tab\0cd\n").is_err());
    }

    fn private_fixture() -> (std::path::PathBuf, std::path::PathBuf) {
        use std::os::unix::fs::PermissionsExt;
        let id = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
        let dir = std::env::temp_dir().join(std::format!("catplay-atomic-props-{}-{id}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        let file = dir.join("props.tsv");
        (dir, file)
    }

    #[test]
    fn property_definition_reader_rejects_symlinks_fifos_and_writable_files() {
        use std::os::unix::fs::{PermissionsExt, symlink};
        let (dir, file) = private_fixture();
        std::fs::write(&file, "flag\tbool\t-\ttrue\n").unwrap();
        assert!(super::read_file_text(file.to_str().unwrap()).is_ok());
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o666)).unwrap();
        assert!(super::read_file_text(file.to_str().unwrap()).is_err());
        std::fs::remove_file(&file).unwrap();
        let victim = dir.join("victim");
        std::fs::write(&victim, "secret").unwrap();
        symlink(&victim, &file).unwrap();
        assert!(super::read_file_text(file.to_str().unwrap()).is_err());
        std::fs::remove_file(&file).unwrap();
        let c_path = std::ffi::CString::new(file.to_str().unwrap()).unwrap();
        assert_eq!(unsafe { libc::mkfifo(c_path.as_ptr(), 0o600) }, 0);
        assert!(super::read_file_text(file.to_str().unwrap()).is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn private_props_roundtrip_and_atomic_failure_preserves_old_value() {
        let (dir, file) = private_fixture();
        let path = file.to_str().unwrap();
        let old = parse_props_file("mode\tenum\tauto,manual\tauto\n").unwrap();
        super::write_props_file(path, &old).unwrap();
        assert_eq!(super::read_private_props_file(path).unwrap(), serialize_props_file(&old));
        let newer = parse_props_file("mode\tenum\tauto,manual\tmanual\n").unwrap();
        // Simulate a half-completed prior writer: O_EXCL must not overwrite it.
        let tmp = dir.join(std::format!(".props.tsv.{}.tmp", std::process::id()));
        std::fs::write(&tmp, "partial").unwrap();
        assert!(super::write_props_file(path, &newer).is_err());
        assert_eq!(super::read_private_props_file(path).unwrap(), serialize_props_file(&old));
        assert_eq!(std::fs::read(&tmp).unwrap(), b"partial");
        std::fs::remove_file(tmp).unwrap();
        super::write_props_file(path, &newer).unwrap();
        assert_eq!(super::read_private_props_file(path).unwrap(), serialize_props_file(&newer));
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(std::fs::metadata(&file).unwrap().permissions().mode() & 0o777, 0o600);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn private_props_deny_symlinks_hardlinks_and_bad_permissions() {
        use std::os::unix::fs::{PermissionsExt, symlink};
        let (dir, file) = private_fixture();
        let path = file.to_str().unwrap();
        let values = parse_props_file("flag\tbool\t-\ttrue\n").unwrap();
        let target = dir.join("victim");
        std::fs::write(&target, "unchanged").unwrap();
        symlink(&target, &file).unwrap();
        assert!(super::write_props_file(path, &values).is_err());
        assert!(super::read_private_props_file(path).is_err());
        assert_eq!(std::fs::read_to_string(&target).unwrap(), "unchanged");
        std::fs::remove_file(&file).unwrap();
        super::write_props_file(path, &values).unwrap();
        let hard = dir.join("hardlink");
        std::fs::hard_link(&file, &hard).unwrap();
        assert!(super::read_private_props_file(path).is_err());
        assert!(super::write_props_file(path, &values).is_err());
        std::fs::remove_file(hard).unwrap();
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o644)).unwrap();
        assert!(super::read_private_props_file(path).is_err());
        assert!(super::write_props_file(path, &values).is_err());
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o600)).unwrap();
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o750)).unwrap();
        assert!(super::read_private_props_file(path).is_err());
        assert!(super::write_props_file(path, &values).is_err());
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn private_props_require_provisioned_non_symlink_directory() {
        use std::os::unix::fs::symlink;
        let (dir, file) = private_fixture();
        let root = dir.parent().unwrap();
        let link = root.join(std::format!("catplay-props-dirlink-{}-{}", std::process::id(),
            std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
        symlink(&dir, &link).unwrap();
        let linked = link.join("props.tsv");
        let values = parse_props_file("flag\tbool\t-\ttrue\n").unwrap();
        assert!(super::write_props_file(linked.to_str().unwrap(), &values).is_err());
        assert!(super::read_private_props_file(linked.to_str().unwrap()).is_err());
        std::fs::remove_file(link).unwrap();
        assert!(super::write_props_file(file.to_str().unwrap(), &values).is_ok());
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn oversized_property_file_is_rejected_before_allocation() {
        let path = std::env::temp_dir().join(std::format!("catplay-props-oversize-{}", std::process::id()));
        std::fs::write(&path, vec![b'x'; super::MAX_PROPS_FILE_BYTES + 1]).unwrap();
        let result = super::read_file_text(path.to_str().unwrap());
        std::fs::remove_file(&path).unwrap();
        assert_eq!(result.unwrap_err(), "oversized property file");
    }

    #[test]
    fn ssh_enabled_defaults_on_when_config_missing_corrupt_or_unknown() {
        let (dir, file) = private_fixture();
        let missing = super::PropStore::load_with_paths("/nonexistent-defs", "/nonexistent-values");
        assert_eq!(missing.get("ssh_enabled"), Some("true"));
        let path: &'static str = std::boxed::Box::leak(
            file.to_string_lossy().into_owned().into_boxed_str(),
        );
        std::fs::write(&file, "corrupt\n").unwrap();
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o600)).unwrap();
        let corrupt = super::PropStore::load_with_paths("/nonexistent-defs", path);
        assert_eq!(corrupt.get("ssh_enabled"), Some("true"));
        std::fs::write(&file, "ssh_enabled\tbool\t-\tfalse\n").unwrap();
        std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o600)).unwrap();
        let disabled = super::PropStore::load_with_paths("/nonexistent-defs", path);
        assert_eq!(disabled.get("ssh_enabled"), Some("false"));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn serialize_roundtrip() {
        let text = "wifi.band\tenum\t2.4g,5g,auto\tauto\n";
        let props = parse_props_file(text).unwrap();
        let out = serialize_props_file(&props);
        assert!(out.contains("wifi.band\tenum\t2.4g,5g,auto\tauto"));
    }

    #[test]
    fn shipped_audio_switches_have_defaults_and_bounds() {
        let props = parse_props_file(super::BUILTIN_PROP_DEFS).unwrap();
        let find = |name: &str| props.iter().find(|p| p.name == name).unwrap();
        for (name, default, good, bad) in [
            ("audio_codec_profile", "auto", &["auto", "pcm_only", "aac_eld"][..], &["opus", "AUTO", ""][..]),
            ("audio_fallback", "true", &["true", "false"][..], &["yes", ""][..]),
            ("audio_buffer_ms", "32", &["20", "75", "250"][..], &["19", "251", "-1", "32ms", ""][..]),
            ("music_low_latency", "false", &["true", "false", "1", "0"][..], &["on", "TRUE", ""][..]),
            ("music_low_latency_target_ms", "150", &["20", "150", "2000"][..], &["19", "2001", "-1", "150ms", ""][..]),
            ("music_adaptive_queue", "false", &["true", "false", "1", "0"][..], &["on", "TRUE", ""][..]),
        ] {
            let prop = find(name);
            assert_eq!(prop.value, default, "{name}");
            for value in good {
                assert!(validate_value(&prop.ty, value).is_ok(), "{name}={value}");
            }
            for value in bad {
                assert!(validate_value(&prop.ty, value).is_err(), "{name}={value}");
            }
        }
    }
}
