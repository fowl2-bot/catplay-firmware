//! Serial protocol framing, response parsers, FEL header checks, and
//! RUNBOOK pass-criteria evaluators for #991 app-smoke rev2.

use std::fmt;

use sha2::{Digest, Sha256};

use crate::pins::{
    expected_handoff_record, EXPECTED_DIAG7_BUILD_NEEDLE, EXPECTED_DIAG7_VERSION_NEEDLE,
    EXPECTED_GADGET_NAME, EXPECTED_STAGE_N1_VERSION_NEEDLE, FEL_HEADER_LEN, PIN_HANDOFF_SHA256,
    WATCHDOG_KILL_MEM_AVAILABLE_KB,
};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProtocolError(pub String);

impl fmt::Display for ProtocolError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for ProtocolError {}

/// Parsed `STATUS` line emitted by Stage-N1 or diag #7 `l3b_init.c`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StatusInfo {
    pub raw_line: String,
    pub udc: String,
    pub udc_state: String,
    pub ncm: Option<u32>,
    pub zero_nand: u32,
    pub uptime: String,
    pub version: String,
}

impl StatusInfo {
    /// Preflight requirement (RUNBOOK step 0): Stage-N1, `zero_nand=0`, `udc_state=configured`.
    pub fn is_stage_n1_preflight(&self) -> bool {
        !self.udc.is_empty()
            && self.udc_state == "configured"
            && self.zero_nand == 0
            && self.version.contains(EXPECTED_STAGE_N1_VERSION_NEEDLE)
    }

    /// Post-boot requirement (RUNBOOK step 0 / `op-11163`): diag #7, `zero_nand=1`.
    pub fn is_diag7_booted(&self) -> bool {
        !self.udc.is_empty()
            && self.zero_nand == 1
            && self.version.contains(EXPECTED_DIAG7_VERSION_NEEDLE)
            && self.version.contains(EXPECTED_DIAG7_BUILD_NEEDLE)
    }

    /// Step 6 status check: still diag #7 with `zero_nand=1`.
    pub fn is_still_zero_nand(&self) -> bool {
        self.zero_nand == 1 && !self.udc.is_empty()
    }

    /// Step 7 recovery requirement (`recover-stage-n1.sh`): Stage-N1 with `zero_nand=0`.
    pub fn is_stage_n1_recovered(&self) -> bool {
        !self.udc.is_empty()
            && self.zero_nand == 0
            && self.version.contains(EXPECTED_STAGE_N1_VERSION_NEEDLE)
    }
}

/// Extract a key=value token (optionally double-quoted) from a `STATUS` line.
fn extract_kv(line: &str, key: &str) -> Option<String> {
    let prefix = format!("{key}=");
    let mut rest = line;
    loop {
        let pos = rest.find(&prefix)?;
        let boundary_ok = pos == 0
            || rest
                .as_bytes()
                .get(pos.saturating_sub(1))
                .is_some_and(|b| *b == b' ' || *b == b'\t');
        let after = rest.get(pos + prefix.len()..)?;
        if boundary_ok {
            if let Some(quoted) = after.strip_prefix('"') {
                let end = quoted.find('"')?;
                return quoted.get(..end).map(ToOwned::to_owned);
            }
            let end = after.find([' ', '\t']).unwrap_or(after.len());
            return after.get(..end).map(ToOwned::to_owned);
        }
        rest = after;
    }
}

/// Parse the last `STATUS udc=...` line in a serial capture buffer.
pub fn parse_status_line(raw: &[u8]) -> Result<StatusInfo, ProtocolError> {
    let text = String::from_utf8_lossy(raw);
    let line = text
        .lines()
        .map(|l| l.trim_end_matches('\r'))
        .rfind(|l| l.starts_with("STATUS udc="))
        .ok_or_else(|| ProtocolError("missing 'STATUS udc=' line".to_owned()))?;

    let udc = extract_kv(line, "udc")
        .filter(|s| !s.is_empty())
        .ok_or_else(|| ProtocolError(format!("missing udc field in STATUS line: {line}")))?;
    let udc_state = extract_kv(line, "udc_state")
        .ok_or_else(|| ProtocolError(format!("missing udc_state field in STATUS line: {line}")))?;
    let ncm = extract_kv(line, "ncm").and_then(|s| s.parse::<u32>().ok());
    let zero_nand_str = extract_kv(line, "zero_nand")
        .ok_or_else(|| ProtocolError(format!("missing zero_nand field in STATUS line: {line}")))?;
    let zero_nand = zero_nand_str
        .parse::<u32>()
        .map_err(|e| ProtocolError(format!("invalid zero_nand={zero_nand_str:?}: {e}")))?;
    let uptime = extract_kv(line, "uptime").unwrap_or_default();
    let version = extract_kv(line, "version")
        .ok_or_else(|| ProtocolError(format!("missing version field in STATUS line: {line}")))?;

    Ok(StatusInfo {
        raw_line: line.to_owned(),
        udc,
        udc_state,
        ncm,
        zero_nand,
        uptime,
        version,
    })
}

/// Check whether a raw serial buffer contains a complete `STATUS` line matching `version_needle`.
pub fn has_complete_status_line(raw: &[u8], version_needle: &str) -> bool {
    let text = String::from_utf8_lossy(raw);
    for segment in text.split_inclusive('\n') {
        if segment.ends_with('\n') {
            let line = segment.trim_end_matches(['\r', '\n']);
            if line.starts_with("STATUS udc=") && line.contains(version_needle) {
                return true;
            }
        }
    }
    false
}

/// Check whether a raw serial buffer contains a complete `OK rebooting to fel` ack line.
pub fn has_reboot_fel_ack(raw: &[u8]) -> bool {
    let text = String::from_utf8_lossy(raw);
    text.split_inclusive('\n').any(|seg| {
        seg.ends_with('\n') && seg.trim_end_matches(['\r', '\n']).contains("OK rebooting to fel")
    })
}

/// Check whether a raw serial buffer contains a complete `SH_BEGIN` .. `SH_END rc=<n>` frame.
pub fn has_complete_sh_frame(raw: &[u8]) -> bool {
    let text = String::from_utf8_lossy(raw);
    let mut saw_begin = false;
    for seg in text.split_inclusive('\n') {
        if !seg.ends_with('\n') {
            break;
        }
        let line = seg.trim_end_matches(['\r', '\n']);
        if !saw_begin {
            if line == "SH_BEGIN" {
                saw_begin = true;
            }
        } else if let Some(rc_str) = line.strip_prefix("SH_END rc=") {
            if rc_str.parse::<i32>().is_ok() {
                return true;
            }
        }
    }
    false
}

/// Parsed response to a `SH <cmd>` serial command.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ShResponse {
    pub body: String,
    pub rc: i32,
    pub truncated: bool,
    pub timed_out: bool,
}

/// Parse `SH_BEGIN` .. `SH_END rc=<n>` from a serial capture buffer.
pub fn parse_sh_response(raw: &[u8]) -> Result<ShResponse, ProtocolError> {
    let text = String::from_utf8_lossy(raw);
    let mut saw_begin = false;
    let mut body_lines = Vec::new();
    let mut truncated = false;
    let mut timed_out = false;

    for raw_line in text.lines() {
        let line = raw_line.trim_end_matches('\r');
        if !saw_begin {
            if line == "SH_BEGIN" {
                saw_begin = true;
            }
            continue;
        }
        if let Some(rc_str) = line.strip_prefix("SH_END rc=") {
            let rc = rc_str
                .parse::<i32>()
                .map_err(|e| ProtocolError(format!("invalid SH_END rc={rc_str:?}: {e}")))?;
            return Ok(ShResponse {
                body: body_lines.join("\n"),
                rc,
                truncated,
                timed_out,
            });
        }
        if line == "[TRUNCATED 256KiB]" {
            truncated = true;
        } else if line == "[TIMEOUT 30s]" || line == "[TIMEOUT 300s]" {
            timed_out = true;
        } else {
            body_lines.push(line);
        }
    }

    if !saw_begin {
        Err(ProtocolError("missing SH_BEGIN marker".to_owned()))
    } else {
        Err(ProtocolError("missing SH_END rc= marker".to_owned()))
    }
}

/// Validate the 96-byte SRAM header read from `0x20000` (exact `op-11163`/`op-17234` rules).
pub fn validate_sram_header(bytes: &[u8]) -> Result<(), ProtocolError> {
    if bytes.len() != FEL_HEADER_LEN {
        return Err(ProtocolError(format!(
            "SRAM header length {} != {}",
            bytes.len(),
            FEL_HEADER_LEN
        )));
    }
    let magic = bytes
        .get(4..12)
        .ok_or_else(|| ProtocolError("SRAM header missing magic slice".to_owned()))?;
    if magic == b"TOC0.GLH" {
        return Err(ProtocolError(
            "SRAM header indicates secure TOC0.GLH boot; aborting".to_owned(),
        ));
    }
    if magic == b"eGON.BT0" {
        let boot_media = bytes
            .get(0x28)
            .copied()
            .ok_or_else(|| ProtocolError("SRAM header missing offset 0x28".to_owned()))?;
        if !matches!(boot_media, 0 | 1 | 2 | 3 | 4 | 16 | 18) {
            return Err(ProtocolError(format!(
                "unexpected eGON.BT0 media byte 0x{boot_media:02x} at offset 0x28"
            )));
        }
    }
    Ok(())
}

/// Validate the 96-byte CPRAMv01 64 MiB handoff record read from `0x40f00000`.
pub fn validate_handoff_record(bytes: &[u8]) -> Result<(), ProtocolError> {
    if bytes.len() != FEL_HEADER_LEN {
        return Err(ProtocolError(format!(
            "handoff record length {} != {}",
            bytes.len(),
            FEL_HEADER_LEN
        )));
    }
    let expected = expected_handoff_record();
    if bytes != expected.as_slice() {
        return Err(ProtocolError(format!(
            "handoff record mismatch: got {}",
            to_hex(bytes)
        )));
    }
    let digest = sha256_hex(bytes);
    if digest != PIN_HANDOFF_SHA256.as_str() {
        return Err(ProtocolError(format!(
            "handoff sha256 mismatch: got {digest}, expected {}",
            PIN_HANDOFF_SHA256.as_str()
        )));
    }
    Ok(())
}

/// Compute lowercase hex SHA-256 of an in-memory byte slice.
pub fn sha256_hex(bytes: &[u8]) -> String {
    let digest = Sha256::digest(bytes);
    to_hex(&digest)
}

/// Encode bytes as lowercase hex.
pub fn to_hex(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for &b in bytes {
        out.push(HEX[(b >> 4) as usize] as char);
        out.push(HEX[(b & 0x0f) as usize] as char);
    }
    out
}

/// Report from step 4 (`smoke-run.sh gate`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GateReport {
    pub mem_available_kb: u64,
    pub i2c0_ok: bool,
    pub raw_body: String,
}

/// Validate step 4 (`gate`) output against RUNBOOK rules.
pub fn evaluate_gate(sh: &ShResponse) -> Result<GateReport, ProtocolError> {
    if sh.timed_out {
        return Err(ProtocolError("gate command timed out".to_owned()));
    }
    if sh.truncated {
        return Err(ProtocolError("gate output truncated".to_owned()));
    }
    if sh.rc != 0 {
        return Err(ProtocolError(format!("gate exited with rc={}", sh.rc)));
    }
    if sh.body.contains("SMOKE_FAIL") {
        return Err(ProtocolError("gate reported SMOKE_FAIL".to_owned()));
    }
    for marker in [
        "GATE dt_compat=ok",
        "GATE mtd=absent",
        "GATE urandom=ok",
        "GATE_DONE",
    ] {
        if !sh.body.lines().any(|l| l.trim() == marker) {
            return Err(ProtocolError(format!("gate missing marker '{marker}'")));
        }
    }
    let mem_available_kb = sh
        .body
        .lines()
        .find_map(|l| l.trim().strip_prefix("GATE mem_available_kb="))
        .ok_or_else(|| ProtocolError("gate missing GATE mem_available_kb=".to_owned()))?
        .parse::<u64>()
        .map_err(|e| ProtocolError(format!("invalid GATE mem_available_kb: {e}")))?;
    let i2c0_ok = sh.body.lines().any(|l| l.trim() == "GATE i2c0=ok");
    Ok(GateReport {
        mem_available_kb,
        i2c0_ok,
        raw_body: sh.body.clone(),
    })
}

/// Report from step 5 (`smoke-run.sh run A`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PhaseAReport {
    pub passed: bool,
    pub smoke_rc: Option<i32>,
    pub killed: Option<String>,
    pub alive_full_window: bool,
    pub min_mem_kb: Option<u64>,
    pub max_vm_rss_kb: Option<u64>,
    pub max_vm_hwm_kb: Option<u64>,
    pub max_threads: Option<u64>,
    pub failures: Vec<String>,
    pub raw_body: String,
}

fn parse_first_u64_after(line: &str, key: &str) -> Option<u64> {
    let idx = line.find(key)?;
    let rest = line.get(idx + key.len()..)?.trim_start();
    let digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
    if digits.is_empty() {
        None
    } else {
        digits.parse::<u64>().ok()
    }
}

fn is_top_level_run_section(line: &str) -> bool {
    matches!(
        line,
        "--- samples"
            | "--- proof-5s"
            | "--- app.log head"
            | "--- app.log tail"
            | "--- state"
            | "--- dmesg tail"
            | "RUN_DONE"
    )
}

fn section_lines<'a>(body: &'a str, header: &str) -> Vec<&'a str> {
    let mut in_section = false;
    let mut out = Vec::new();
    for line in body.lines() {
        if line == header {
            in_section = true;
            continue;
        }
        if in_section {
            if is_top_level_run_section(line) {
                break;
            }
            out.push(line);
        }
    }
    out
}

/// Extract lines strictly inside `--- maps(5s)` within a `--- proof-5s` section.
fn proof_maps_lines<'a>(proof_lines: &[&'a str]) -> Vec<&'a str> {
    let mut in_maps = false;
    let mut out = Vec::new();
    for &line in proof_lines {
        if line == "--- maps(5s)" {
            in_maps = true;
            continue;
        }
        if in_maps {
            if line.starts_with("--- ") || line.starts_with("i2c_fds=") {
                break;
            }
            out.push(line);
        }
    }
    out
}

/// Strip ANSI CSI color sequences (`ESC [ ... m`) and trim surrounding whitespace.
fn strip_ansi_and_trim(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut chars = s.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '\x1b' && chars.peek() == Some(&'[') {
            let _ = chars.next();
            for next in chars.by_ref() {
                if next.is_ascii_alphabetic() {
                    break;
                }
            }
        } else {
            out.push(ch);
        }
    }
    out.trim().to_owned()
}

/// Slice a UTF-8 string to the last `max_bytes` bytes without splitting a code point.
pub fn utf8_tail(s: &str, max_bytes: usize) -> &str {
    let mut start = s.len().saturating_sub(max_bytes);
    while start < s.len() && !s.is_char_boundary(start) {
        start += 1;
    }
    s.get(start..).unwrap_or("")
}

fn app_log_has_booting(lines: &[String]) -> bool {
    lines.iter().any(|l| l == "Booting!!")
}

fn app_log_has_exact_msg(lines: &[String], msg: &str) -> bool {
    let suffix = format!("] {msg}");
    lines
        .iter()
        .any(|l| l.contains("catplay_c2a") && l.ends_with(&suffix))
}

/// Evaluate all RUNBOOK Phase A pass criteria against step 5 output.
pub fn evaluate_phase_a(sh: &ShResponse) -> PhaseAReport {
    let mut failures = Vec::new();
    if sh.timed_out {
        failures.push("SH command hit 30s device timeout".to_owned());
    }
    if sh.truncated {
        failures.push("SH output truncated at 256 KiB".to_owned());
    }
    if sh.rc != 0 {
        failures.push(format!("step 5 shell exited with rc={}", sh.rc));
    }
    if sh.body.contains("SMOKE_FAIL") {
        failures.push("output contains SMOKE_FAIL".to_owned());
    }
    if !sh.body.lines().any(|l| l.trim() == "RUN_DONE") {
        failures.push("missing RUN_DONE marker".to_owned());
    }
    if !sh.body.lines().any(|l| l.trim() == "RUN stage_hash=ok phase=A") {
        failures.push("missing 'RUN stage_hash=ok phase=A'".to_owned());
    }

    let smoke_line = sh.body.lines().find(|l| l.starts_with("SMOKE_RC="));
    let mut smoke_rc = None;
    let mut killed = None;
    let mut alive_full_window = false;
    if let Some(line) = smoke_line {
        smoke_rc = extract_kv(line, "SMOKE_RC").and_then(|v| v.parse::<i32>().ok());
        killed = extract_kv(line, "killed");
        alive_full_window = extract_kv(line, "alive_full_window").as_deref() == Some("yes");
        if !matches!(smoke_rc, Some(124 | 143)) {
            failures.push(format!("unexpected SMOKE_RC={smoke_rc:?} (expected 124 or 143)"));
        }
        if killed.as_deref() != Some("none") {
            failures.push(format!("watchdog killed={killed:?} (expected none)"));
        }
        if !alive_full_window {
            failures.push("alive_full_window is not 'yes'".to_owned());
        }
    } else {
        failures.push("missing SMOKE_RC= line".to_owned());
    }

    if !sh.body.lines().any(|l| l.trim() == "RUN app_gone=ok") {
        failures.push("missing 'RUN app_gone=ok'".to_owned());
    }
    if !sh.body.lines().any(|l| l.starts_with("RUN gadgets_unchanged=ok")) {
        failures.push("missing 'RUN gadgets_unchanged=ok'".to_owned());
    }
    if !sh.body.lines().any(|l| l.trim() == "RUN nets_unchanged=ok") {
        failures.push("missing 'RUN nets_unchanged=ok'".to_owned());
    }

    let mem_start_kb = sh
        .body
        .lines()
        .find(|l| l.starts_with("RUN mem_start_kb="))
        .and_then(|l| extract_kv(l, "mem_start_kb"))
        .and_then(|v| v.parse::<u64>().ok());
    let mem_end_kb = sh
        .body
        .lines()
        .find(|l| l.starts_with("RUN mem_end_kb="))
        .and_then(|l| extract_kv(l, "mem_end_kb"))
        .and_then(|v| v.parse::<u64>().ok());

    let sample_lines = section_lines(&sh.body, "--- samples");
    let mut min_mem_kb: Option<u64> = None;
    let mut max_vm_rss_kb: Option<u64> = None;
    let mut max_vm_hwm_kb: Option<u64> = None;
    let mut max_threads: Option<u64> = None;
    let mut saw_rss_hwm_threads = false;

    for line in &sample_lines {
        if let Some(m) = extract_kv(line, "mem_kb").and_then(|v| v.parse::<u64>().ok()) {
            min_mem_kb = Some(min_mem_kb.map_or(m, |cur| cur.min(m)));
        }
        let rss = parse_first_u64_after(line, "VmRSS:");
        let hwm = parse_first_u64_after(line, "VmHWM:");
        let thr = parse_first_u64_after(line, "Threads:");
        if rss.is_some() && hwm.is_some() && thr.is_some() {
            saw_rss_hwm_threads = true;
        }
        if let Some(v) = rss {
            max_vm_rss_kb = Some(max_vm_rss_kb.map_or(v, |cur| cur.max(v)));
        }
        if let Some(v) = hwm {
            max_vm_hwm_kb = Some(max_vm_hwm_kb.map_or(v, |cur| cur.max(v)));
        }
        if let Some(v) = thr {
            max_threads = Some(max_threads.map_or(v, |cur| cur.max(v)));
        }
    }
    if let Some(start_kb) = mem_start_kb {
        min_mem_kb = Some(min_mem_kb.map_or(start_kb, |cur| cur.min(start_kb)));
    }
    if let Some(end_kb) = mem_end_kb {
        min_mem_kb = Some(min_mem_kb.map_or(end_kb, |cur| cur.min(end_kb)));
    }
    if !saw_rss_hwm_threads {
        failures.push("samples missing VmRSS/VmHWM/Threads record".to_owned());
    }
    match min_mem_kb {
        Some(m) if m >= WATCHDOG_KILL_MEM_AVAILABLE_KB => {}
        Some(m) => failures.push(format!(
            "MemAvailable dropped to {m} KiB (< {WATCHDOG_KILL_MEM_AVAILABLE_KB} KiB floor)"
        )),
        None => failures.push("no MemAvailable samples recorded".to_owned()),
    }

    let proof_lines = section_lines(&sh.body, "--- proof-5s");
    let maps_lines = proof_maps_lines(&proof_lines);
    let maps_text = maps_lines.join("\n");
    for lib in [
        "catplay_c2a",
        "libc.so",
        "libdbus-1.so.3",
        "libopus.so.0",
        "libunwind.so.1",
    ] {
        if !maps_text.contains(lib) {
            failures.push(format!("proof-5s maps(5s) missing '{lib}'"));
        }
    }
    if !proof_lines.iter().any(|l| l.trim() == "i2c_fds=0") {
        failures.push("proof-5s missing 'i2c_fds=0'".to_owned());
    }

    let mut app_log_lines: Vec<String> = section_lines(&sh.body, "--- app.log head")
        .into_iter()
        .map(strip_ansi_and_trim)
        .collect();
    app_log_lines.extend(
        section_lines(&sh.body, "--- app.log tail")
            .into_iter()
            .map(strip_ansi_and_trim),
    );
    if !app_log_has_booting(&app_log_lines) {
        failures.push("app.log missing 'Booting!!'".to_owned());
    }
    for expected in ["Calling start()", "Gadget manager is disabled", "Started"] {
        if !app_log_has_exact_msg(&app_log_lines, expected) {
            failures.push(format!("app.log missing '{expected}'"));
        }
    }

    PhaseAReport {
        passed: failures.is_empty(),
        smoke_rc,
        killed,
        alive_full_window,
        min_mem_kb,
        max_vm_rss_kb,
        max_vm_hwm_kb,
        max_threads,
        failures,
        raw_body: sh.body.clone(),
    }
}

/// Report from step 6 (`smoke-run.sh clean`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CleanReport {
    pub gadgets: String,
    pub mem_available_kb: Option<u64>,
}

/// Validate step 6 (`clean`) output against RUNBOOK rules.
pub fn evaluate_clean(sh: &ShResponse) -> Result<CleanReport, ProtocolError> {
    if sh.timed_out {
        return Err(ProtocolError("clean command timed out".to_owned()));
    }
    if sh.truncated {
        return Err(ProtocolError("clean output truncated".to_owned()));
    }
    if sh.rc != 0 {
        return Err(ProtocolError(format!("clean exited with rc={}", sh.rc)));
    }
    if sh.body.contains("SMOKE_FAIL") {
        return Err(ProtocolError("clean reported SMOKE_FAIL".to_owned()));
    }
    if !sh.body.lines().any(|l| l.trim() == "CLEAN mount_gone=ok") {
        return Err(ProtocolError("clean missing 'CLEAN mount_gone=ok'".to_owned()));
    }
    if !sh.body.lines().any(|l| l.trim() == "CLEAN_DONE") {
        return Err(ProtocolError("clean missing 'CLEAN_DONE'".to_owned()));
    }
    let gadgets = sh
        .body
        .lines()
        .find_map(|l| l.trim().strip_prefix("CLEAN gadgets="))
        .map(|s| s.trim().to_owned())
        .unwrap_or_default();
    if gadgets != EXPECTED_GADGET_NAME {
        return Err(ProtocolError(format!(
            "unexpected gadgets after clean: {gadgets:?} (expected {EXPECTED_GADGET_NAME:?})"
        )));
    }
    let mem_available_kb = sh
        .body
        .lines()
        .find_map(|l| l.trim().strip_prefix("CLEAN mem_available_kb="))
        .and_then(|s| s.parse::<u64>().ok());
    Ok(CleanReport {
        gadgets,
        mem_available_kb,
    })
}
