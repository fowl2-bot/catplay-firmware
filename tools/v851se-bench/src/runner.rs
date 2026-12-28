//! Typestate smoke runner, transcript recorder, mandatory NCM cleanup +
//! Stage-N1 RTC S3 recovery guard, and `--dry-run` action plan printer.

use std::fmt;
use std::fs::{self, File, OpenOptions};
use std::io::Write;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::pins::{
    DeviceCommand, PinnedFile, COMPOSITE_SERIAL_NEEDLE, DEVICE_LINE_MAX_BYTES,
    DEVICE_SH_OUTPUT_CAP_BYTES, DEVICE_SH_TIMEOUT_SECS, DIAG7_BOOT_WAIT_SECS,
    EXPECTED_AC_ONLINE, EXPECTED_FEL_VERSION_NEEDLE, EXPECTED_MEM_SLEEP, FEL_DEFAULT_TIMEOUT_SECS,
    FEL_ENUM_WAIT_SECS, FEL_PROPER_EXEC_TIMEOUT_SECS, FEL_SPL_EXEC_TIMEOUT_SECS,
    FEL_SPL_SETTLE_MS, FEL_TRANSFER_TIMEOUT_SECS, NCM_DEVICE_IP, NCM_HOST_ADDR_CIDR, NCM_IFACE,
    NCM_STAGE_PORT, PIN_FIT, PIN_HANDOFF_SHA256, PIN_PROPER, PIN_SPL, PIN_STAGE_ARCHIVE,
    PIN_STAGE_SHA256SUMS, PIN_STAGE_SMOKE_RUN, PIN_XFEL, PROC_BOOT_ID, RECOVERY_ENUM_WAIT_SECS,
    RTCWAKE_SLEEP_SECS, RTC_DEV, SERIAL_BY_ID_DIR, SERIAL_MAX_RESPONSE_BYTES,
    SERIAL_PREFLIGHT_DRAIN_MS, SERIAL_RECOVERY_DRAIN_MS, SERIAL_SHORT_CMD_TIMEOUT_SECS,
    SERIAL_SHORT_MAX_BYTES, SERIAL_SH_HOST_TIMEOUT_SECS, STAGE_N1_SERIAL_PATH, SYSFS_AC_ONLINE,
    SYSFS_MEM_SLEEP, SYSFS_WAKEALARM, USB_COMPOSITE_VID_PID, USB_FEL_VID_PID,
};
use crate::protocol::{
    evaluate_clean, evaluate_gate, evaluate_phase_a, parse_sh_response, parse_status_line,
    utf8_tail, validate_handoff_record, validate_sram_header, GateReport, PhaseAReport, ShResponse,
    StatusInfo,
};
use crate::transport::{
    FelTransport, HostOps, SerialRequest, SerialTransport, StageSender, XfelCommand,
};

/// Exit code matching `op-17234-ex9eh8`'s `exit 90` on failed recovery.
pub const EXIT_RECOVERY_FAILED: i32 = 90;

/// Runtime configuration for a smoke test invocation.
#[derive(Debug, Clone)]
pub struct RunConfig {
    pub xfel_path: PathBuf,
    pub boot_dir: PathBuf,
    pub stage_archive: PathBuf,
    pub out_dir: PathBuf,
    pub stage_post_send_settle: Duration,
}

impl RunConfig {
    pub fn spl_path(&self) -> PathBuf {
        self.boot_dir.join(PIN_SPL.filename)
    }
    pub fn proper_path(&self) -> PathBuf {
        self.boot_dir.join(PIN_PROPER.filename)
    }
    pub fn fit_path(&self) -> PathBuf {
        self.boot_dir.join(PIN_FIT.filename)
    }
}

/// Errors raised during smoke test execution.
#[derive(Debug, Clone)]
pub struct RunError {
    pub step: &'static str,
    pub message: String,
    pub interrupted: bool,
}

impl RunError {
    fn new(step: &'static str, message: impl Into<String>) -> Self {
        Self {
            step,
            message: message.into(),
            interrupted: false,
        }
    }

    fn interrupted(step: &'static str) -> Self {
        Self {
            step,
            message: "interrupted by signal".to_owned(),
            interrupted: true,
        }
    }
}

impl fmt::Display for RunError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "[{}] {}", self.step, self.message)
    }
}

impl std::error::Error for RunError {}

/// Final outcome returned by [`execute_smoke`].
#[derive(Debug, Clone)]
pub struct RunOutcome {
    pub phase_a: Option<PhaseAReport>,
    pub gate: Option<GateReport>,
    pub error: Option<RunError>,
    pub step6_clean_ok: Option<bool>,
    pub ncm_cleaned_ok: Option<bool>,
    pub recovery_attempted: bool,
    pub recovery_verified: bool,
    pub recovery_error: Option<String>,
}

impl RunOutcome {
    /// Exit code:
    /// - `0`: Phase A passed AND recovery verified (if device left Stage-N1)
    /// - `90`: Recovery failed after leaving Stage-N1 (hold leases!)
    /// - `2`: Phase A ran cleanly but failed one or more pass criteria (recovery verified)
    /// - `1`: Preflight/boot/stage/gate/transport error (recovery verified if armed)
    pub fn exit_code(&self) -> i32 {
        if self.recovery_attempted && !self.recovery_verified {
            return EXIT_RECOVERY_FAILED;
        }
        if self.error.is_some() {
            return 1;
        }
        match &self.phase_a {
            Some(r) if r.passed => 0,
            Some(_) => 2,
            None => 1,
        }
    }
}

// Typestate markers making illegal step ordering a compile error.
pub struct Preflight;
pub struct BootedDiag7 {
    pub post_status: StatusInfo,
    pub diag_serial: PathBuf,
}
pub struct Staged {
    pub post_status: StatusInfo,
    pub diag_serial: PathBuf,
    pub bytes_sent: u64,
}
pub struct StagePinned {
    pub post_status: StatusInfo,
    pub diag_serial: PathBuf,
}
pub struct GatePassed {
    pub post_status: StatusInfo,
    pub diag_serial: PathBuf,
    pub gate: GateReport,
}

/// Durable transcript and event logger writing to `out_dir`.
pub struct TranscriptWriter {
    pub out_dir: PathBuf,
    events_path: PathBuf,
}

impl TranscriptWriter {
    pub fn create_new(out_dir: &Path) -> Result<Self, RunError> {
        if out_dir.exists() {
            return Err(RunError::new(
                "init",
                format!(
                    "output directory already exists (refusing to overwrite): {}",
                    out_dir.display()
                ),
            ));
        }
        fs::create_dir_all(out_dir)
            .map_err(|e| RunError::new("init", format!("create {}: {e}", out_dir.display())))?;
        let events_path = out_dir.join("events.jsonl");
        let _ = File::create(&events_path)
            .map_err(|e| RunError::new("init", format!("create events.jsonl: {e}")))?;
        Ok(Self {
            out_dir: out_dir.to_path_buf(),
            events_path,
        })
    }

    pub fn write_bytes(&self, filename: &str, bytes: &[u8]) -> Result<(), RunError> {
        let path = self.out_dir.join(filename);
        let mut f = File::create(&path)
            .map_err(|e| RunError::new("transcript", format!("create {}: {e}", path.display())))?;
        f.write_all(bytes)
            .map_err(|e| RunError::new("transcript", format!("write {}: {e}", path.display())))?;
        let _ = f.sync_all();
        Ok(())
    }

    pub fn write_text(&self, filename: &str, text: &str) -> Result<(), RunError> {
        self.write_bytes(filename, text.as_bytes())
    }

    pub fn log_event(&self, unix_ms: u64, step: &str, detail: &str) {
        let escaped = json_escape(detail);
        let line = format!("{{\"ts_ms\":{unix_ms},\"step\":\"{step}\",\"detail\":\"{escaped}\"}}\n");
        if let Ok(mut f) = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&self.events_path)
        {
            let _ = f.write_all(line.as_bytes());
        }
    }

    pub fn marker_path(&self) -> PathBuf {
        self.out_dir.join("recovery-required")
    }

    pub fn arm_recovery_marker(&self) -> Result<(), RunError> {
        let path = self.marker_path();
        let mut f = OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&path)
            .map_err(|e| RunError::new("boot", format!("create recovery-required marker: {e}")))?;
        f.write_all(b"armed\n")
            .and_then(|()| f.sync_all())
            .map_err(|e| RunError::new("boot", format!("sync recovery-required marker: {e}")))?;
        Ok(())
    }

    pub fn clear_recovery_marker(&self) {
        let _ = fs::remove_file(self.marker_path());
    }
}

fn json_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c.is_control() => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out
}

/// Mutable state tracked by [`RecoveryGuard`] across the entire run.
#[derive(Debug, Default)]
pub struct RecoveryState {
    pub left_stage_n1: bool,
    pub stage_copied_to_tmp: bool,
    pub serial_desynced: bool,
    pub ncm_addr_added: bool,
    pub ncm_brought_up: bool,
    pub diag_serial: Option<PathBuf>,
    pub step6_done: bool,
    pub step6_ok: Option<bool>,
    pub ncm_cleaned: bool,
    pub ncm_cleaned_ok: Option<bool>,
    pub recovery_attempted: bool,
    pub recovery_verified: bool,
    pub recovery_error: Option<String>,
}

/// Bundle of injectable transports.
pub struct BenchTransports<'a> {
    pub serial: &'a mut dyn SerialTransport,
    pub fel: &'a mut dyn FelTransport,
    pub host: &'a mut dyn HostOps,
    pub stage_sender: &'a mut dyn StageSender,
}

/// Guard ensuring step 6 cleanup, host NCM address removal, and step 7 RTC S3
/// recovery execute on every exit path (success, error, signal, or panic).
pub struct RecoveryGuard<'a, 't> {
    pub state: RecoveryState,
    pub transcripts: &'a TranscriptWriter,
    pub transports: &'a mut BenchTransports<'t>,
    finished: bool,
}

impl<'a, 't> RecoveryGuard<'a, 't> {
    pub fn new(transcripts: &'a TranscriptWriter, transports: &'a mut BenchTransports<'t>) -> Self {
        Self {
            state: RecoveryState::default(),
            transcripts,
            transports,
            finished: false,
        }
    }

    /// Execute idempotent step 6 clean (if copied), host NCM cleanup, and
    /// step 7 RTC S3 recovery (if device left Stage-N1).
    pub fn finish(&mut self) {
        if self.finished {
            return;
        }
        self.finished = true;

        // Step 6: best-effort clean on diag #7 ONLY if step 3 copied /tmp/smoke-run.sh
        // AND the serial stream is still synchronized. If an earlier SH step was
        // interrupted, timed out, or returned a malformed frame, skip straight to
        // NCM cleanup + RTC S3 recovery so we cannot consume a stale SH_BEGIN..SH_END.
        if self.state.left_stage_n1 && self.state.stage_copied_to_tmp && !self.state.step6_done {
            self.state.step6_done = true;
            if self.state.serial_desynced {
                self.state.step6_ok = None;
                self.transcripts.log_event(
                    self.transports.host.unix_ms(),
                    "step-6-clean",
                    "skipped: serial stream desynced by prior interrupt/timeout/malformed SH; proceeding directly to NCM cleanup and RTC S3 recovery",
                );
            } else {
                self.run_step6_clean();
            }
        }

        // Always remove any IPv4 address / link state we added to enx0256851e0001
        // BEFORE running recover-stage-n1.sh preconditions.
        if (self.state.ncm_addr_added || self.state.ncm_brought_up) && !self.state.ncm_cleaned {
            self.state.ncm_cleaned = true;
            self.run_ncm_cleanup();
        }

        // Step 7: mandatory RTC S3 recovery if we ever issued REBOOT_FEL.
        if self.state.left_stage_n1 && !self.state.recovery_verified {
            self.state.recovery_attempted = true;
            match self.run_step7_recovery() {
                Ok(log) => {
                    self.state.recovery_verified = true;
                    let _ = self.transcripts.write_text("step-7-recovery.log", &log);
                    let _ = self
                        .transcripts
                        .write_text("recovery-verified.txt", "STAGE_N1_RECOVERY_VERIFIED\n");
                    self.transcripts.clear_recovery_marker();
                    self.transcripts.log_event(
                        self.transports.host.unix_ms(),
                        "step-7-recovery",
                        "STAGE_N1_RECOVERY_VERIFIED",
                    );
                }
                Err(msg) => {
                    self.state.recovery_verified = false;
                    self.state.recovery_error = Some(msg.clone());
                    let _ = self
                        .transcripts
                        .write_text("step-7-recovery.log", &format!("RECOVERY_FAILED: {msg}\n"));
                    self.transcripts.log_event(
                        self.transports.host.unix_ms(),
                        "step-7-recovery",
                        &format!("RECOVERY_FAILED: {msg}"),
                    );
                }
            }
        }
    }

    fn run_step6_clean(&mut self) {
        let Some(serial_path) = self.state.diag_serial.clone() else {
            self.state.step6_ok = Some(false);
            self.transcripts.log_event(
                self.transports.host.unix_ms(),
                "step-6-clean",
                "skipped: diag serial path unknown",
            );
            return;
        };

        // Ignore stop signal during cleanup so a single Ctrl-C still cleans cleanly.
        let clean_res = self.transports.serial.send_command(SerialRequest {
            path: &serial_path,
            cmd: DeviceCommand::Step6Clean,
            drain: Duration::from_millis(500),
            timeout: Duration::from_secs(SERIAL_SH_HOST_TIMEOUT_SECS),
            max_bytes: SERIAL_MAX_RESPONSE_BYTES,
            status_version_needle: None,
            ignore_stop: true,
        });
        let mut ok = false;
        match clean_res {
            Ok(ex) => {
                let _ = self.transcripts.write_bytes("step-6-clean.transcript", &ex.raw);
                match parse_sh_response(&ex.raw).and_then(|sh| evaluate_clean(&sh)) {
                    Ok(report) => {
                        self.transcripts.log_event(
                            self.transports.host.unix_ms(),
                            "step-6-clean",
                            &format!("CLEAN_DONE gadgets={}", report.gadgets),
                        );
                        ok = true;
                    }
                    Err(e) => {
                        self.transcripts.log_event(
                            self.transports.host.unix_ms(),
                            "step-6-clean",
                            &format!("clean verification failed: {e}"),
                        );
                    }
                }
            }
            Err(e) => {
                self.transcripts.log_event(
                    self.transports.host.unix_ms(),
                    "step-6-clean",
                    &format!("clean serial error: {e}"),
                );
            }
        }

        // Also record post-clean STATUS zero_nand=1.
        match self.transports.serial.send_command(SerialRequest {
            path: &serial_path,
            cmd: DeviceCommand::Status,
            drain: Duration::from_millis(500),
            timeout: Duration::from_secs(SERIAL_SHORT_CMD_TIMEOUT_SECS),
            max_bytes: SERIAL_SHORT_MAX_BYTES,
            status_version_needle: Some("7.2.13"),
            ignore_stop: true,
        }) {
            Ok(ex) => {
                let _ = self.transcripts.write_bytes("step-6-status.transcript", &ex.raw);
                match parse_status_line(&ex.raw) {
                    Ok(st) if st.is_still_zero_nand() => {
                        self.transcripts.log_event(
                            self.transports.host.unix_ms(),
                            "step-6-status",
                            &format!("ok: {}", st.raw_line),
                        );
                    }
                    Ok(st) => {
                        ok = false;
                        self.transcripts.log_event(
                            self.transports.host.unix_ms(),
                            "step-6-status",
                            &format!("unexpected status after clean: {}", st.raw_line),
                        );
                    }
                    Err(e) => {
                        ok = false;
                        self.transcripts.log_event(
                            self.transports.host.unix_ms(),
                            "step-6-status",
                            &format!("status parse error: {e}"),
                        );
                    }
                }
            }
            Err(e) => {
                ok = false;
                self.transcripts.log_event(
                    self.transports.host.unix_ms(),
                    "step-6-status",
                    &format!("status error: {e}"),
                );
            }
        }

        self.state.step6_ok = Some(ok);
    }

    fn run_ncm_cleanup(&mut self) {
        let mut notes = Vec::new();
        let mut ok = true;

        if self.state.ncm_addr_added {
            match self
                .transports
                .host
                .iface_del_ipv4(NCM_IFACE, NCM_HOST_ADDR_CIDR)
            {
                Ok(()) => notes.push(format!("removed {NCM_HOST_ADDR_CIDR} from {NCM_IFACE}")),
                Err(e) => notes.push(format!("ip addr del warning: {e}")),
            }
        }
        if self.state.ncm_brought_up {
            match self.transports.host.iface_set_link_down(NCM_IFACE) {
                Ok(()) => notes.push(format!("restored {NCM_IFACE} link down")),
                Err(e) => notes.push(format!("ip link down warning: {e}")),
            }
        }

        match self.transports.host.inspect_iface(NCM_IFACE) {
            Ok(snap) => {
                let summary = format!(
                    "exists={} is_up={} ipv4={:?}\nnotes={}\n",
                    snap.exists,
                    snap.is_up,
                    snap.ipv4_output,
                    notes.join("; ")
                );
                let _ = self.transcripts.write_text("iface-after.txt", &summary);
                if snap.exists && snap.has_ipv4_addr() {
                    ok = false;
                    self.transcripts.log_event(
                        self.transports.host.unix_ms(),
                        "ncm-cleanup",
                        &format!("FAILED: {NCM_IFACE} still has IPv4 address: {:?}", snap.ipv4_output),
                    );
                } else {
                    self.transcripts.log_event(
                        self.transports.host.unix_ms(),
                        "ncm-cleanup",
                        &format!(
                            "ok: exists={} has_ipv4=false ({})",
                            snap.exists,
                            notes.join("; ")
                        ),
                    );
                }
            }
            Err(e) => {
                ok = false;
                self.transcripts.log_event(
                    self.transports.host.unix_ms(),
                    "ncm-cleanup",
                    &format!("FAILED to verify {NCM_IFACE}: {e}"),
                );
            }
        }
        self.state.ncm_cleaned_ok = Some(ok);
    }

    /// Exact Rust reimplementation of `recover-stage-n1.sh`.
    fn run_step7_recovery(&mut self) -> Result<String, String> {
        let mut log = String::new();
        let host = &mut *self.transports.host;

        let check_preconditions = |h: &dyn HostOps, label: &str| -> Result<(), String> {
            let wakealarm = h
                .read_sys_trimmed(Path::new(SYSFS_WAKEALARM))
                .map_err(|e| format!("{label}: read wakealarm: {e}"))?;
            if !wakealarm.is_empty() {
                return Err(format!("{label}: rtc0 wakealarm is not empty: {wakealarm:?}"));
            }
            let snap = h
                .inspect_iface(NCM_IFACE)
                .map_err(|e| format!("{label}: inspect {NCM_IFACE}: {e}"))?;
            if snap.exists && snap.has_ipv4_addr() {
                return Err(format!(
                    "{label}: {NCM_IFACE} still has IPv4 address: {:?}",
                    snap.ipv4_output
                ));
            }
            Ok(())
        };

        let mem_sleep = host
            .read_sys_trimmed(Path::new(SYSFS_MEM_SLEEP))
            .map_err(|e| format!("read mem_sleep: {e}"))?;
        if mem_sleep != EXPECTED_MEM_SLEEP {
            return Err(format!(
                "mem_sleep={mem_sleep:?} (expected {EXPECTED_MEM_SLEEP:?})"
            ));
        }
        let ac_online = host
            .read_sys_trimmed(Path::new(SYSFS_AC_ONLINE))
            .map_err(|e| format!("read AC/online: {e}"))?;
        if ac_online != EXPECTED_AC_ONLINE {
            return Err(format!(
                "AC/online={ac_online:?} (expected {EXPECTED_AC_ONLINE:?})"
            ));
        }
        check_preconditions(host, "pre-rtcwake")?;

        let before_id = host
            .read_sys_trimmed(Path::new(PROC_BOOT_ID))
            .map_err(|e| format!("read before boot_id: {e}"))?;
        log.push_str(&format!("before_boot_id={before_id}\n"));

        let rtc_out = host
            .rtcwake_s3(RTC_DEV, RTCWAKE_SLEEP_SECS)
            .map_err(|e| format!("rtcwake failed: {e}"))?;
        log.push_str(&rtc_out);
        if !log.ends_with('\n') {
            log.push('\n');
        }

        let after_id = host
            .read_sys_trimmed(Path::new(PROC_BOOT_ID))
            .map_err(|e| format!("read after boot_id: {e}"))?;
        log.push_str(&format!("after_boot_id={after_id}\n"));
        if before_id != after_id {
            return Err(format!("boot_id changed across rtcwake: {before_id} -> {after_id}"));
        }
        check_preconditions(host, "post-rtcwake")?;

        // Wait up to 30 s for Stage-N1 USB composite re-enumeration.
        let serial_path = Path::new(STAGE_N1_SERIAL_PATH);
        let enum_deadline = host.now() + Duration::from_secs(RECOVERY_ENUM_WAIT_SECS);
        loop {
            let comp = host
                .lsusb_count(USB_COMPOSITE_VID_PID)
                .map_err(|e| format!("lsusb composite: {e}"))?;
            let fel = host
                .lsusb_count(USB_FEL_VID_PID)
                .map_err(|e| format!("lsusb fel: {e}"))?;
            if comp == 1 && fel == 0 && host.path_exists(serial_path) {
                break;
            }
            if host.now() >= enum_deadline {
                return Err(format!(
                    "Stage-N1 USB composite device did not re-enumerate within {RECOVERY_ENUM_WAIT_SECS}s (comp={comp}, fel={fel})"
                ));
            }
            host.sleep(Duration::from_millis(500), true)
                .map_err(|e| format!("sleep during recovery enum: {e}"))?;
        }

        // Query STATUS up to 3 attempts (exact `recover-stage-n1.sh` logic).
        let mut last_raw = Vec::new();
        let mut verified = false;
        for attempt in 1..=3 {
            match self.transports.serial.send_command(SerialRequest {
                path: serial_path,
                cmd: DeviceCommand::Status,
                drain: Duration::from_millis(SERIAL_RECOVERY_DRAIN_MS),
                timeout: Duration::from_secs(SERIAL_SHORT_CMD_TIMEOUT_SECS),
                max_bytes: SERIAL_SHORT_MAX_BYTES,
                status_version_needle: Some("7.2.13-c2a"),
                ignore_stop: true,
            }) {
                Ok(ex) => {
                    last_raw = ex.raw;
                    if let Ok(st) = parse_status_line(&last_raw) {
                        if st.is_stage_n1_recovered() {
                            log.push_str(&format!("attempt {attempt}: {}\n", st.raw_line));
                            verified = true;
                            break;
                        }
                        log.push_str(&format!("attempt {attempt}: rejected {}\n", st.raw_line));
                    } else {
                        log.push_str(&format!("attempt {attempt}: unparseable STATUS\n"));
                    }
                }
                Err(e) => {
                    log.push_str(&format!("attempt {attempt}: serial error: {e}\n"));
                }
            }
            if attempt < 3 {
                let _ = self.transports.host.sleep(Duration::from_secs(1), true);
            }
        }

        let tail = String::from_utf8_lossy(&last_raw);
        log.push_str(utf8_tail(&tail, 1000));
        if !log.ends_with('\n') {
            log.push('\n');
        }

        if !verified {
            return Err(
                "recovery STATUS did not confirm Linux version 7.2.13-c2a, STATUS udc=, and zero_nand=0"
                    .to_owned(),
            );
        }
        log.push_str("STAGE_N1_RECOVERY_VERIFIED\n");
        Ok(log)
    }
}

impl Drop for RecoveryGuard<'_, '_> {
    fn drop(&mut self) {
        self.finish();
    }
}

/// Typestate session wrapper guaranteeing compile-time step ordering.
pub struct BenchSession<S> {
    state: S,
}

impl BenchSession<Preflight> {
    pub fn start() -> Self {
        Self { state: Preflight }
    }

    /// Verify all pinned inputs, host preconditions, preflight Stage-N1 STATUS,
    /// then arm recovery, enter FEL, boot diag #7 with exact readbacks, and
    /// verify diag #7 `STATUS zero_nand=1`.
    pub fn boot_diag7(
        self,
        cfg: &RunConfig,
        guard: &mut RecoveryGuard<'_, '_>,
    ) -> Result<BenchSession<BootedDiag7>, RunError> {
        let _ = self.state;
        verify_pinned_input(guard, &cfg.xfel_path, PIN_XFEL, "preflight")?;
        let (_, spl_len) = verify_pinned_input(guard, &cfg.spl_path(), PIN_SPL, "preflight")?;
        let (_, proper_len) =
            verify_pinned_input(guard, &cfg.proper_path(), PIN_PROPER, "preflight")?;
        let (_, fit_len) = verify_pinned_input(guard, &cfg.fit_path(), PIN_FIT, "preflight")?;
        verify_pinned_input(guard, &cfg.stage_archive, PIN_STAGE_ARCHIVE, "preflight")?;

        // Host preconditions matching `recover-stage-n1.sh`.
        let mem_sleep = guard
            .transports
            .host
            .read_sys_trimmed(Path::new(SYSFS_MEM_SLEEP))
            .map_err(|e| RunError::new("preflight", format!("read mem_sleep: {e}")))?;
        if mem_sleep != EXPECTED_MEM_SLEEP {
            return Err(RunError::new(
                "preflight",
                format!("mem_sleep={mem_sleep:?} != {EXPECTED_MEM_SLEEP:?}"),
            ));
        }
        let ac = guard
            .transports
            .host
            .read_sys_trimmed(Path::new(SYSFS_AC_ONLINE))
            .map_err(|e| RunError::new("preflight", format!("read AC/online: {e}")))?;
        if ac != EXPECTED_AC_ONLINE {
            return Err(RunError::new(
                "preflight",
                format!("AC/online={ac:?} != {EXPECTED_AC_ONLINE:?}"),
            ));
        }
        let wakealarm = guard
            .transports
            .host
            .read_sys_trimmed(Path::new(SYSFS_WAKEALARM))
            .map_err(|e| RunError::new("preflight", format!("read wakealarm: {e}")))?;
        if !wakealarm.is_empty() {
            return Err(RunError::new(
                "preflight",
                format!("rtc0 wakealarm not empty: {wakealarm:?}"),
            ));
        }

        // Record NCM interface state before touching anything; fail closed if IPv4 exists.
        let iface_before = guard
            .transports
            .host
            .inspect_iface(NCM_IFACE)
            .map_err(|e| RunError::new("preflight", format!("inspect {NCM_IFACE}: {e}")))?;
        guard.transcripts.write_text(
            "iface-before.txt",
            &format!(
                "exists={} is_up={} ipv4={:?}\n",
                iface_before.exists, iface_before.is_up, iface_before.ipv4_output
            ),
        )?;
        if iface_before.exists && iface_before.has_ipv4_addr() {
            return Err(RunError::new(
                "preflight",
                format!(
                    "{NCM_IFACE} already has an IPv4 address before run: {:?}",
                    iface_before.ipv4_output
                ),
            ));
        }

        // Stage-N1 USB check.
        let comp = guard
            .transports
            .host
            .lsusb_count(USB_COMPOSITE_VID_PID)
            .map_err(|e| RunError::new("preflight", format!("lsusb composite: {e}")))?;
        let fel = guard
            .transports
            .host
            .lsusb_count(USB_FEL_VID_PID)
            .map_err(|e| RunError::new("preflight", format!("lsusb fel: {e}")))?;
        let serial_path = Path::new(STAGE_N1_SERIAL_PATH);
        if comp != 1 || fel != 0 || !guard.transports.host.path_exists(serial_path) {
            return Err(RunError::new(
                "preflight",
                format!("Stage-N1 not ready: composite={comp} fel={fel} serial_exists={}", guard.transports.host.path_exists(serial_path)),
            ));
        }

        // Preflight STATUS (up to 3 attempts, 1s sleep).
        let mut pre_raw = Vec::new();
        let mut pre_status = None;
        for attempt in 1..=3 {
            match guard.transports.serial.send_command(SerialRequest {
                path: serial_path,
                cmd: DeviceCommand::Status,
                drain: Duration::from_millis(SERIAL_PREFLIGHT_DRAIN_MS),
                timeout: Duration::from_secs(SERIAL_SHORT_CMD_TIMEOUT_SECS),
                max_bytes: SERIAL_SHORT_MAX_BYTES,
                status_version_needle: Some("7.2.13"),
                ignore_stop: false,
            }) {
                Ok(ex) => {
                    pre_raw = ex.raw;
                    if let Ok(st) = parse_status_line(&pre_raw) {
                        if st.is_stage_n1_preflight() {
                            pre_status = Some(st);
                            break;
                        }
                    }
                }
                Err(crate::transport::TransportError::Interrupted) => {
                    return Err(RunError::interrupted("preflight"));
                }
                Err(e) => {
                    guard.transcripts.log_event(
                        guard.transports.host.unix_ms(),
                        "preflight",
                        &format!("STATUS retry {attempt}: {e}"),
                    );
                }
            }
            if attempt < 3 {
                map_sleep(guard, Duration::from_secs(1), "preflight")?;
            }
        }
        guard.transcripts.write_bytes("pre-status.txt", &pre_raw)?;
        let Some(pre_status) = pre_status else {
            return Err(RunError::new(
                "preflight",
                "Stage-N1 STATUS did not confirm zero_nand=0, udc_state=configured, 7.2.13-c2a",
            ));
        };
        guard.transcripts.log_event(
            guard.transports.host.unix_ms(),
            "preflight",
            &format!("ok: {}", pre_status.raw_line),
        );

        // ARM RECOVERY immediately before sending REBOOT_FEL.
        guard.transcripts.arm_recovery_marker()?;
        guard.state.left_stage_n1 = true;

        guard.transcripts.log_event(
            guard.transports.host.unix_ms(),
            "boot",
            "entering FEL once via REBOOT_FEL",
        );
        let ack = guard
            .transports
            .serial
            .send_command(SerialRequest {
                path: serial_path,
                cmd: DeviceCommand::RebootFel,
                drain: Duration::from_millis(SERIAL_PREFLIGHT_DRAIN_MS),
                timeout: Duration::from_secs(SERIAL_SHORT_CMD_TIMEOUT_SECS),
                max_bytes: SERIAL_SHORT_MAX_BYTES,
                status_version_needle: None,
                ignore_stop: false,
            })
            .map_err(|e| map_transport_err("boot-reboot-fel", e))?;
        guard.transcripts.write_bytes("reboot-fel.txt", &ack.raw)?;

        // Wait for FEL enumeration (25 s).
        wait_for_fel(guard, Duration::from_secs(FEL_ENUM_WAIT_SECS), "boot-fel-wait")?;
        check_fel_version(guard, &cfg.xfel_path, "boot-fel-version-1")?;

        // Read and validate SRAM header (0x20000, 0x60).
        let sram_path = guard.transcripts.out_dir.join("sram-header.bin");
        run_fel_checked(
            guard,
            &cfg.xfel_path,
            XfelCommand::ReadSramHeader { out_path: &sram_path },
            Duration::from_secs(FEL_DEFAULT_TIMEOUT_SECS),
            "boot-sram-header",
        )?;
        let sram_bytes = guard
            .transports
            .host
            .read_file(&sram_path)
            .map_err(|e| RunError::new("boot-sram-header", e.to_string()))?;
        validate_sram_header(&sram_bytes)
            .map_err(|e| RunError::new("boot-sram-header", e.to_string()))?;

        // Write and exact-SHA-256-readback SPL.
        let spl_src = cfg.spl_path();
        let spl_rb = guard.transcripts.out_dir.join("spl.readback");
        transfer_and_verify(
            guard,
            &cfg.xfel_path,
            XfelCommand::WriteSpl { src_path: &spl_src },
            XfelCommand::ReadSpl {
                len: spl_len as usize,
                out_path: &spl_rb,
            },
            &spl_rb,
            PIN_SPL,
            "boot-spl-transfer",
        )?;

        // Execute SPL helper (timeout 25s), settle 2s, verify FEL version again.
        run_fel_checked(
            guard,
            &cfg.xfel_path,
            XfelCommand::ExecSpl,
            Duration::from_secs(FEL_SPL_EXEC_TIMEOUT_SECS),
            "boot-spl-exec",
        )?;
        map_sleep(guard, Duration::from_millis(FEL_SPL_SETTLE_MS), "boot-spl-settle")?;
        check_fel_version(guard, &cfg.xfel_path, "boot-fel-version-2")?;

        // Read and verify 96-byte CPRAMv01 64 MiB handoff record.
        let handoff_path = guard.transcripts.out_dir.join("handoff.bin");
        run_fel_checked(
            guard,
            &cfg.xfel_path,
            XfelCommand::ReadHandoff {
                out_path: &handoff_path,
            },
            Duration::from_secs(FEL_DEFAULT_TIMEOUT_SECS),
            "boot-handoff",
        )?;
        let handoff_bytes = guard
            .transports
            .host
            .read_file(&handoff_path)
            .map_err(|e| RunError::new("boot-handoff", e.to_string()))?;
        validate_handoff_record(&handoff_bytes)
            .map_err(|e| RunError::new("boot-handoff", e.to_string()))?;
        guard.transcripts.log_event(
            guard.transports.host.unix_ms(),
            "boot-handoff",
            "CPRAMv01 64MiB handoff verified",
        );

        // Write and exact-SHA-256-readback FIT and proper.
        let fit_src = cfg.fit_path();
        let fit_rb = guard.transcripts.out_dir.join("fit.readback");
        transfer_and_verify(
            guard,
            &cfg.xfel_path,
            XfelCommand::WriteFit { src_path: &fit_src },
            XfelCommand::ReadFit {
                len: fit_len as usize,
                out_path: &fit_rb,
            },
            &fit_rb,
            PIN_FIT,
            "boot-fit-transfer",
        )?;

        let proper_src = cfg.proper_path();
        let proper_rb = guard.transcripts.out_dir.join("proper.readback");
        transfer_and_verify(
            guard,
            &cfg.xfel_path,
            XfelCommand::WriteProper {
                src_path: &proper_src,
            },
            XfelCommand::ReadProper {
                len: proper_len as usize,
                out_path: &proper_rb,
            },
            &proper_rb,
            PIN_PROPER,
            "boot-proper-transfer",
        )?;

        // Execute RAM-only proper once; timeout is observe-only (no retry).
        guard.transcripts.log_event(
            guard.transports.host.unix_ms(),
            "boot-proper-exec",
            "exec 0x42000000 once",
        );
        match guard.transports.fel.run_fel(
            &cfg.xfel_path,
            XfelCommand::ExecProper,
            Duration::from_secs(FEL_PROPER_EXEC_TIMEOUT_SECS),
        ) {
            Ok(out) if out.timed_out => {
                guard.transcripts.log_event(
                    guard.transports.host.unix_ms(),
                    "boot-proper-exec",
                    "FEL exec timed out; observe only, no retry",
                );
            }
            Ok(_) => {
                guard.transcripts.log_event(
                    guard.transports.host.unix_ms(),
                    "boot-proper-exec",
                    "FEL exec returned successfully",
                );
            }
            Err(crate::transport::TransportError::Timeout(_)) => {
                guard.transcripts.log_event(
                    guard.transports.host.unix_ms(),
                    "boot-proper-exec",
                    "FEL exec timed out; observe only, no retry",
                );
            }
            Err(e) => return Err(map_transport_err("boot-proper-exec", e)),
        }

        // Wait up to 55 s for diag #7 composite serial + STATUS zero_nand=1, version "#7".
        let deadline = guard.transports.host.now() + Duration::from_secs(DIAG7_BOOT_WAIT_SECS);
        loop {
            let paths = guard
                .transports
                .host
                .find_serial_by_needle(Path::new(SERIAL_BY_ID_DIR), COMPOSITE_SERIAL_NEEDLE)
                .map_err(|e| RunError::new("boot-diag7-wait", e.to_string()))?;
            let comp = guard
                .transports
                .host
                .lsusb_count(USB_COMPOSITE_VID_PID)
                .unwrap_or(0);
            if paths.len() == 1 && comp == 1 {
                if let Some(diag_serial) = paths.first().cloned() {
                    match guard.transports.serial.send_command(SerialRequest {
                        path: &diag_serial,
                        cmd: DeviceCommand::Status,
                        drain: Duration::from_millis(SERIAL_PREFLIGHT_DRAIN_MS),
                        timeout: Duration::from_secs(SERIAL_SHORT_CMD_TIMEOUT_SECS),
                        max_bytes: SERIAL_SHORT_MAX_BYTES,
                        status_version_needle: Some("7.2.13"),
                        ignore_stop: false,
                    }) {
                        Ok(ex) => {
                            guard.transcripts.write_bytes("post-status.txt", &ex.raw)?;
                            if let Ok(st) = parse_status_line(&ex.raw) {
                                if st.is_diag7_booted() {
                                    guard.state.diag_serial = Some(diag_serial.clone());
                                    guard.transcripts.log_event(
                                        guard.transports.host.unix_ms(),
                                        "boot-diag7",
                                        &format!("PASS diag #7 booted: {}", st.raw_line),
                                    );
                                    return Ok(BenchSession {
                                        state: BootedDiag7 {
                                            post_status: st,
                                            diag_serial,
                                        },
                                    });
                                }
                            }
                        }
                        Err(crate::transport::TransportError::Interrupted) => {
                            return Err(RunError::interrupted("boot-diag7-wait"));
                        }
                        Err(_) => {}
                    }
                }
            }
            if guard.transports.host.now() >= deadline {
                return Err(RunError::new(
                    "boot-diag7-wait",
                    format!("diag #7 STATUS zero_nand=1 not confirmed within {DIAG7_BOOT_WAIT_SECS}s"),
                ));
            }
            map_sleep(guard, Duration::from_secs(1), "boot-diag7-wait")?;
        }
    }
}

impl BenchSession<BootedDiag7> {
    /// Steps 1-2: mount tmpfs on `/mnt/c2a`, configure host `enx0256851e0001`
    /// transiently to `10.42.0.1/24`, start device `nc` receiver, and stream
    /// the pinned stage archive over TCP.
    pub fn mount_and_stage(
        self,
        cfg: &RunConfig,
        guard: &mut RecoveryGuard<'_, '_>,
    ) -> Result<BenchSession<Staged>, RunError> {
        let diag_serial = self.state.diag_serial;
        let post_status = self.state.post_status;

        // Step 1: mount tmpfs.
        let mount_sh = run_sh_step(
            guard,
            &diag_serial,
            DeviceCommand::Step1Mount,
            "step-1-mount.transcript",
        )?;
        if mount_sh.timed_out
            || mount_sh.truncated
            || mount_sh.rc != 0
            || !mount_sh.body.lines().any(|l| l.trim() == "MOUNT_OK")
        {
            return Err(RunError::new(
                "step-1-mount",
                format!("mount failed: rc={} body={:?}", mount_sh.rc, mount_sh.body),
            ));
        }

        // Configure host NCM interface transiently (must have no IPv4 beforehand).
        let snap = guard
            .transports
            .host
            .inspect_iface(NCM_IFACE)
            .map_err(|e| RunError::new("step-2-ncm", format!("inspect {NCM_IFACE}: {e}")))?;
        if !snap.exists {
            return Err(RunError::new(
                "step-2-ncm",
                format!("host NCM interface {NCM_IFACE} does not exist"),
            ));
        }
        if snap.has_ipv4_addr() {
            return Err(RunError::new(
                "step-2-ncm",
                format!("{NCM_IFACE} unexpectedly has IPv4 address: {:?}", snap.ipv4_output),
            ));
        }
        if !snap.is_up {
            // Mark guard BEFORE mutating so Drop cleans up on partial failure or signal.
            guard.state.ncm_brought_up = true;
            guard
                .transports
                .host
                .iface_set_link_up(NCM_IFACE)
                .map_err(|e| RunError::new("step-2-ncm", format!("set link up: {e}")))?;
        }
        // Mark guard BEFORE adding IPv4 so Drop always attempts removal.
        guard.state.ncm_addr_added = true;
        guard
            .transports
            .host
            .iface_add_ipv4(NCM_IFACE, NCM_HOST_ADDR_CIDR)
            .map_err(|e| RunError::new("step-2-ncm", format!("add {NCM_HOST_ADDR_CIDR}: {e}")))?;

        let route = guard
            .transports
            .host
            .iface_route_get(NCM_DEVICE_IP)
            .map_err(|e| RunError::new("step-2-ncm", format!("route get {NCM_DEVICE_IP}: {e}")))?;
        if !route.contains(NCM_IFACE) {
            return Err(RunError::new(
                "step-2-ncm",
                format!("route to {NCM_DEVICE_IP} does not use {NCM_IFACE}: {route:?}"),
            ));
        }
        guard.transcripts.log_event(
            guard.transports.host.unix_ms(),
            "step-2-ncm",
            &format!("configured {NCM_HOST_ADDR_CIDR} on {NCM_IFACE}; route={}", route.trim()),
        );

        // Step 2: start background nc|gunzip|tar receiver on device.
        let recv_sh = run_sh_step(
            guard,
            &diag_serial,
            DeviceCommand::Step2StartReceiver,
            "step-2-recv.transcript",
        )?;
        if recv_sh.timed_out || recv_sh.truncated || recv_sh.rc != 0 {
            return Err(RunError::new(
                "step-2-recv",
                format!("failed to start receiver: rc={} body={:?}", recv_sh.rc, recv_sh.body),
            ));
        }

        // Stream pinned stage archive over NCM TCP 10.42.0.2:9002.
        let bytes_sent = guard
            .transports
            .stage_sender
            .send_stage_archive(&cfg.stage_archive, NCM_IFACE, guard.transports.host)
            .map_err(|e| map_transport_err("step-2-send", e))?;
        if let Some(expected_len) = PIN_STAGE_ARCHIVE.exact_len {
            if bytes_sent != expected_len {
                return Err(RunError::new(
                    "step-2-send",
                    format!("sent {bytes_sent} bytes != expected {expected_len}"),
                ));
            }
        }
        guard.transcripts.log_event(
            guard.transports.host.unix_ms(),
            "step-2-send",
            &format!("sent {bytes_sent} bytes to {NCM_DEVICE_IP}:{NCM_STAGE_PORT}"),
        );

        // Bounded settle delay for backgrounded `gunzip | tar -x` (RUNBOOK step 2 has no completion marker).
        map_sleep(guard, cfg.stage_post_send_settle, "step-2-settle")?;

        Ok(BenchSession {
            state: Staged {
                post_status,
                diag_serial,
                bytes_sent,
            },
        })
    }
}

impl BenchSession<Staged> {
    /// Step 3: verify pinned `SHA256SUMS` and `smoke-run.sh` on device and copy
    /// `smoke-run.sh` to `/tmp/smoke-run.sh`. On mismatch, runs `rm -rf /mnt/c2a/*`.
    pub fn pin_stage(
        self,
        guard: &mut RecoveryGuard<'_, '_>,
    ) -> Result<BenchSession<StagePinned>, RunError> {
        let diag_serial = self.state.diag_serial;
        let post_status = self.state.post_status;

        let pin_sh = run_sh_step(
            guard,
            &diag_serial,
            DeviceCommand::Step3PinAndCopy,
            "step-3-pin.transcript",
        )?;
        let pinned_ok = !pin_sh.timed_out
            && !pin_sh.truncated
            && pin_sh.rc == 0
            && pin_sh.body.lines().any(|l| l.trim() == "STAGE_PINNED");

        if !pinned_ok {
            // RUNBOOK step 3: on mismatch run `rm -rf /mnt/c2a/*`, then steps 6-7.
            let _ = run_sh_step(
                guard,
                &diag_serial,
                DeviceCommand::Step3MismatchClean,
                "step-3-mismatch-clean.transcript",
            );
            return Err(RunError::new(
                "step-3-pin",
                format!("stage pin check failed: rc={} body={:?}", pin_sh.rc, pin_sh.body),
            ));
        }

        // Only now is `/tmp/smoke-run.sh` guaranteed present for step 6.
        guard.state.stage_copied_to_tmp = true;
        guard.transcripts.log_event(
            guard.transports.host.unix_ms(),
            "step-3-pin",
            "STAGE_PINNED",
        );

        Ok(BenchSession {
            state: StagePinned {
                post_status,
                diag_serial,
            },
        })
    }
}

impl BenchSession<StagePinned> {
    /// Step 4: run `smoke-run.sh gate` and require `GATE_DONE`, no `SMOKE_FAIL`.
    pub fn run_gate(
        self,
        guard: &mut RecoveryGuard<'_, '_>,
    ) -> Result<BenchSession<GatePassed>, RunError> {
        let diag_serial = self.state.diag_serial;
        let post_status = self.state.post_status;

        let gate_sh = run_sh_step(
            guard,
            &diag_serial,
            DeviceCommand::Step4Gate,
            "step-4-gate.transcript",
        )?;
        let gate = evaluate_gate(&gate_sh)
            .map_err(|e| RunError::new("step-4-gate", e.to_string()))?;
        guard.transcripts.log_event(
            guard.transports.host.unix_ms(),
            "step-4-gate",
            &format!(
                "GATE_DONE mem_available_kb={} i2c0_ok={}",
                gate.mem_available_kb, gate.i2c0_ok
            ),
        );

        Ok(BenchSession {
            state: GatePassed {
                post_status,
                diag_serial,
                gate,
            },
        })
    }
}

impl BenchSession<GatePassed> {
    /// Step 5: run Phase A (`smoke-run.sh run A`) and evaluate all RUNBOOK pass criteria.
    pub fn run_phase_a(
        self,
        guard: &mut RecoveryGuard<'_, '_>,
    ) -> Result<(GateReport, PhaseAReport), RunError> {
        let diag_serial = self.state.diag_serial;
        let gate = self.state.gate;

        let run_sh = run_sh_step(
            guard,
            &diag_serial,
            DeviceCommand::Step5PhaseA,
            "step-5-phase-a.transcript",
        )?;
        let report = evaluate_phase_a(&run_sh);
        guard.transcripts.log_event(
            guard.transports.host.unix_ms(),
            "step-5-phase-a",
            &format!(
                "passed={} smoke_rc={:?} alive_full_window={} failures={:?}",
                report.passed, report.smoke_rc, report.alive_full_window, report.failures
            ),
        );
        Ok((gate, report))
    }
}

/// Execute the full #991 app-smoke rev2 sequence with panic, signal, and error
/// recovery guarantees.
pub fn execute_smoke(cfg: &RunConfig, transports: &mut BenchTransports<'_>) -> RunOutcome {
    let transcripts = match TranscriptWriter::create_new(&cfg.out_dir) {
        Ok(t) => t,
        Err(e) => {
            return RunOutcome {
                phase_a: None,
                gate: None,
                error: Some(e),
                step6_clean_ok: None,
                ncm_cleaned_ok: None,
                recovery_attempted: false,
                recovery_verified: false,
                recovery_error: None,
            };
        }
    };

    let mut guard = RecoveryGuard::new(&transcripts, transports);

    let flow_res = catch_unwind(AssertUnwindSafe(|| {
        let booted = BenchSession::<Preflight>::start().boot_diag7(cfg, &mut guard)?;
        let staged = booted.mount_and_stage(cfg, &mut guard)?;
        let pinned = staged.pin_stage(&mut guard)?;
        let gated = pinned.run_gate(&mut guard)?;
        gated.run_phase_a(&mut guard)
    }));

    // Explicit cleanup + NCM removal + RTC S3 recovery before constructing outcome.
    guard.finish();

    let (gate, phase_a, error) = match flow_res {
        Ok(Ok((g, p))) => (Some(g), Some(p), None),
        Ok(Err(e)) => (None, None, Some(e)),
        Err(panic_payload) => {
            let msg = if let Some(s) = panic_payload.downcast_ref::<&str>() {
                (*s).to_owned()
            } else if let Some(s) = panic_payload.downcast_ref::<String>() {
                s.clone()
            } else {
                "non-string panic payload".to_owned()
            };
            transcripts.log_event(
                guard.transports.host.unix_ms(),
                "panic",
                &format!("caught panic; recovery executed: {msg}"),
            );
            (
                None,
                None,
                Some(RunError::new("panic", format!("runner panicked: {msg}"))),
            )
        }
    };

    let outcome = RunOutcome {
        phase_a,
        gate,
        error,
        step6_clean_ok: guard.state.step6_ok,
        ncm_cleaned_ok: guard.state.ncm_cleaned_ok,
        recovery_attempted: guard.state.recovery_attempted,
        recovery_verified: guard.state.recovery_verified,
        recovery_error: guard.state.recovery_error.clone(),
    };

    let summary = format_summary(&outcome);
    let _ = transcripts.write_text("summary.txt", &summary);
    outcome
}

fn format_summary(outcome: &RunOutcome) -> String {
    let mut s = String::new();
    s.push_str(&format!("exit_code={}\n", outcome.exit_code()));
    if let Some(ref g) = outcome.gate {
        s.push_str(&format!(
            "gate_mem_available_kb={} gate_i2c0_ok={}\n",
            g.mem_available_kb, g.i2c0_ok
        ));
    }
    if let Some(ref p) = outcome.phase_a {
        s.push_str(&format!(
            "phase_a_passed={} smoke_rc={:?} killed={:?} alive_full_window={} min_mem_kb={:?} max_vm_rss_kb={:?} max_vm_hwm_kb={:?} max_threads={:?}\n",
            p.passed, p.smoke_rc, p.killed, p.alive_full_window, p.min_mem_kb, p.max_vm_rss_kb, p.max_vm_hwm_kb, p.max_threads
        ));
        for f in &p.failures {
            s.push_str(&format!("phase_a_failure={f}\n"));
        }
    }
    if let Some(ref e) = outcome.error {
        s.push_str(&format!("error={e}\n"));
    }
    s.push_str(&format!(
        "step6_clean_ok={:?}\nncm_cleaned_ok={:?}\nrecovery_attempted={}\nrecovery_verified={}\n",
        outcome.step6_clean_ok,
        outcome.ncm_cleaned_ok,
        outcome.recovery_attempted,
        outcome.recovery_verified
    ));
    if let Some(ref re) = outcome.recovery_error {
        s.push_str(&format!("recovery_error={re}\n"));
    }
    s
}

/// Produce the exact human-readable `--dry-run` action list without touching any device.
pub fn format_dry_run(cfg: &RunConfig) -> String {
    let mut out = String::new();
    out.push_str("# v851se-bench --dry-run (NO device, USB, serial, network, or RTC actions)\n");
    out.push_str(&format!(
        "protocol_limits: max_line_bytes={DEVICE_LINE_MAX_BYTES} sh_timeout_s={DEVICE_SH_TIMEOUT_SECS} sh_output_cap_bytes={DEVICE_SH_OUTPUT_CAP_BYTES}\n"
    ));
    out.push_str("\n## Pinned inputs\n");
    for (pin, path) in [
        (PIN_XFEL, cfg.xfel_path.clone()),
        (PIN_SPL, cfg.spl_path()),
        (PIN_PROPER, cfg.proper_path()),
        (PIN_FIT, cfg.fit_path()),
        (PIN_STAGE_ARCHIVE, cfg.stage_archive.clone()),
    ] {
        out.push_str(&format!(
            "- {}: {} sha256={} exact_len={:?}\n",
            pin.label,
            path.display(),
            pin.sha256.as_str(),
            pin.exact_len
        ));
    }
    out.push_str(&format!(
        "- handoff.bin (96 B @ 0x40f00000): sha256={}\n",
        PIN_HANDOFF_SHA256.as_str()
    ));
    out.push_str(&format!(
        "- inner SHA256SUMS: {}\n- inner smoke-run.sh: {}\n",
        PIN_STAGE_SHA256SUMS.as_str(),
        PIN_STAGE_SMOKE_RUN.as_str()
    ));
    out.push_str(&format!("\n## Output directory\n- {}\n", cfg.out_dir.display()));

    out.push_str("\n## Ordered actions\n");
    out.push_str(&format!(
        "0a. Verify pinned SHA-256 and exact lengths of all 5 input files.\n\
0b. Verify host preconditions: {SYSFS_MEM_SLEEP}=={EXPECTED_MEM_SLEEP:?}, {SYSFS_AC_ONLINE}=={EXPECTED_AC_ONLINE:?}, {SYSFS_WAKEALARM} empty, {NCM_IFACE} has no IPv4 (save iface-before.txt).\n\
0c. Verify USB: lsusb {USB_COMPOSITE_VID_PID}==1, {USB_FEL_VID_PID}==0, serial {STAGE_N1_SERIAL_PATH} exists.\n\
0d. Serial STATUS (up to 3 attempts): require Linux version 7.2.13-c2a, udc_state=configured, zero_nand=0 (save pre-status.txt).\n\
0e. ARM RecoveryGuard (create recovery-required marker with fsync).\n\
0f. Serial REBOOT_FEL once -> wait <= {FEL_ENUM_WAIT_SECS}s for FEL ({USB_FEL_VID_PID}==1, {USB_COMPOSITE_VID_PID}==0).\n\
0g. Closed RAM-only xfel sequence (no spinand/spinor/write32/reset/extra expressible):\n\
    - xfel version (expect {EXPECTED_FEL_VERSION_NEEDLE})\n\
    - xfel read 0x20000 0x60 sram-header.bin (reject TOC0.GLH; validate eGON.BT0[0x28])\n\
    - xfel write 0x28000 spl.readback / readback SHA-256 match\n\
    - xfel exec 0x28000 (timeout {FEL_SPL_EXEC_TIMEOUT_SECS}s) -> sleep {FEL_SPL_SETTLE_MS}ms -> xfel version\n\
    - xfel read 0x40f00000 0x60 handoff.bin (exact CPRAMv01 64 MiB match)\n\
    - xfel write 0x41000000 fit.readback / readback SHA-256 match\n\
    - xfel write 0x42000000 proper.readback / readback SHA-256 match\n\
    - xfel exec 0x42000000 (timeout {FEL_PROPER_EXEC_TIMEOUT_SECS}s; timeout is observe-only, no retry)\n\
0h. Wait <= {DIAG7_BOOT_WAIT_SECS}s for composite serial ({COMPOSITE_SERIAL_NEEDLE}) -> STATUS zero_nand=1, version '#7 Fri Dec 11 18:08:30 AEDT 2026' (save post-status.txt).\n"
    ));

    for (num, cmd, note) in [
        ("1", DeviceCommand::Step1Mount, "require SH rc=0 and MOUNT_OK"),
        (
            "2",
            DeviceCommand::Step2StartReceiver,
            "add 10.42.0.1/24 to enx0256851e0001 (route verified), start nc receiver, stream archive over TCP 10.42.0.2:9002, wait bounded peer EOF + settle",
        ),
        (
            "3",
            DeviceCommand::Step3PinAndCopy,
            "require STAGE_PINNED; on mismatch send rm -rf /mnt/c2a/* and jump to step 6/7",
        ),
        ("4", DeviceCommand::Step4Gate, "require GATE_DONE, dt_compat=ok, mtd=absent, urandom=ok, no SMOKE_FAIL"),
        ("5", DeviceCommand::Step5PhaseA, "Phase A only (no Phase B); evaluate all RUNBOOK pass criteria"),
        ("6", DeviceCommand::Step6Clean, "only if step 3 copied /tmp/smoke-run.sh; require CLEAN mount_gone=ok, gadgets=catplay_diag, STATUS zero_nand=1"),
    ] {
        let line = cmd.wire_line();
        out.push_str(&format!(
            "{num}. [{len} B <= {DEVICE_LINE_MAX_BYTES}] {line}\n   note: {note}\n",
            len = line.len()
        ));
    }

    out.push_str(&format!(
        "6b. Host NCM cleanup (ALWAYS before recovery if modified): ip addr del {NCM_HOST_ADDR_CIDR} dev {NCM_IFACE} (+ link down if we brought it up); verify no IPv4 remains (save iface-after.txt).\n\
7. Host recovery (ALWAYS on success, error, panic, or signal after REBOOT_FEL; runs directly as root):\n\
   - Verify {SYSFS_MEM_SLEEP}=={EXPECTED_MEM_SLEEP:?}, {SYSFS_AC_ONLINE}=={EXPECTED_AC_ONLINE:?}, {SYSFS_WAKEALARM} empty, {NCM_IFACE} has no IPv4.\n\
   - Save {PROC_BOOT_ID} -> rtcwake -m mem -s {RTCWAKE_SLEEP_SECS} -d {RTC_DEV} -> verify {PROC_BOOT_ID} unchanged, wakealarm empty, {NCM_IFACE} has no IPv4.\n\
   - Wait <= {RECOVERY_ENUM_WAIT_SECS}s for {USB_COMPOSITE_VID_PID}==1, {USB_FEL_VID_PID}==0, {STAGE_N1_SERIAL_PATH}.\n\
   - Serial STATUS (up to 3 attempts): require Linux version 7.2.13-c2a, STATUS udc=, zero_nand=0 -> STAGE_N1_RECOVERY_VERIFIED.\n\
   - On recovery failure: exit {EXIT_RECOVERY_FAILED} and retain recovery-required marker.\n"
    ));

    out.push_str(&format!(
        "\nphase_b_supported: false\nstage_post_send_settle_s: {}\n",
        cfg.stage_post_send_settle.as_secs()
    ));
    out
}

// --- internal helpers ---

fn map_transport_err(step: &'static str, err: crate::transport::TransportError) -> RunError {
    match err {
        crate::transport::TransportError::Interrupted => RunError::interrupted(step),
        other => RunError::new(step, other.to_string()),
    }
}

fn map_sleep(
    guard: &mut RecoveryGuard<'_, '_>,
    dur: Duration,
    step: &'static str,
) -> Result<(), RunError> {
    guard
        .transports
        .host
        .sleep(dur, false)
        .map_err(|e| map_transport_err(step, e))
}

fn verify_pinned_input(
    guard: &mut RecoveryGuard<'_, '_>,
    path: &Path,
    pin: PinnedFile,
    step: &'static str,
) -> Result<(String, u64), RunError> {
    let (sha, len) = guard
        .transports
        .host
        .file_sha256_and_len(path)
        .map_err(|e| RunError::new(step, format!("hash {} ({}): {e}", pin.label, path.display())))?;
    if let Some(expected_len) = pin.exact_len {
        if len != expected_len {
            return Err(RunError::new(
                step,
                format!("{} length mismatch: got {len}, expected {expected_len}", pin.label),
            ));
        }
    }
    if sha != pin.sha256.as_str() {
        return Err(RunError::new(
            step,
            format!(
                "{} sha256 mismatch: got {sha}, expected {}",
                pin.label,
                pin.sha256.as_str()
            ),
        ));
    }
    guard.transcripts.log_event(
        guard.transports.host.unix_ms(),
        step,
        &format!("pinned {} len={len} sha256={sha}", pin.label),
    );
    Ok((sha, len))
}

fn wait_for_fel(
    guard: &mut RecoveryGuard<'_, '_>,
    timeout: Duration,
    step: &'static str,
) -> Result<(), RunError> {
    let deadline = guard.transports.host.now() + timeout;
    loop {
        let fel = guard
            .transports
            .host
            .lsusb_count(USB_FEL_VID_PID)
            .map_err(|e| RunError::new(step, format!("lsusb fel: {e}")))?;
        let comp = guard
            .transports
            .host
            .lsusb_count(USB_COMPOSITE_VID_PID)
            .map_err(|e| RunError::new(step, format!("lsusb composite: {e}")))?;
        if fel == 1 && comp == 0 {
            return Ok(());
        }
        if guard.transports.host.now() >= deadline {
            return Err(RunError::new(
                step,
                format!("FEL device did not enumerate within {}s (fel={fel} comp={comp})", timeout.as_secs()),
            ));
        }
        map_sleep(guard, Duration::from_millis(500), step)?;
    }
}

fn run_fel_checked(
    guard: &mut RecoveryGuard<'_, '_>,
    xfel_path: &Path,
    cmd: XfelCommand<'_>,
    timeout: Duration,
    step: &'static str,
) -> Result<Vec<u8>, RunError> {
    let summary = cmd.display_summary();
    guard.transcripts.log_event(
        guard.transports.host.unix_ms(),
        step,
        &format!("xfel {summary}"),
    );
    let out = guard
        .transports
        .fel
        .run_fel(xfel_path, cmd, timeout)
        .map_err(|e| map_transport_err(step, e))?;
    if out.timed_out {
        return Err(RunError::new(step, format!("xfel timed out: {summary}")));
    }
    Ok(out.stdout)
}

fn check_fel_version(
    guard: &mut RecoveryGuard<'_, '_>,
    xfel_path: &Path,
    step: &'static str,
) -> Result<(), RunError> {
    let stdout = run_fel_checked(
        guard,
        xfel_path,
        XfelCommand::Version,
        Duration::from_secs(FEL_DEFAULT_TIMEOUT_SECS),
        step,
    )?;
    let text = String::from_utf8_lossy(&stdout);
    if !text.contains(EXPECTED_FEL_VERSION_NEEDLE) {
        return Err(RunError::new(
            step,
            format!("unexpected FEL version output: {:?}", text.trim()),
        ));
    }
    guard
        .transcripts
        .log_event(guard.transports.host.unix_ms(), step, text.trim());
    Ok(())
}

fn transfer_and_verify(
    guard: &mut RecoveryGuard<'_, '_>,
    xfel_path: &Path,
    write_cmd: XfelCommand<'_>,
    read_cmd: XfelCommand<'_>,
    readback_path: &Path,
    pin: PinnedFile,
    step: &'static str,
) -> Result<(), RunError> {
    let timeout = Duration::from_secs(FEL_TRANSFER_TIMEOUT_SECS);
    run_fel_checked(guard, xfel_path, write_cmd, timeout, step)?;
    run_fel_checked(guard, xfel_path, read_cmd, timeout, step)?;
    let (rb_sha, rb_len) = guard
        .transports
        .host
        .file_sha256_and_len(readback_path)
        .map_err(|e| RunError::new(step, format!("hash readback {}: {e}", pin.label)))?;
    if let Some(expected_len) = pin.exact_len {
        if rb_len != expected_len {
            return Err(RunError::new(
                step,
                format!("{} readback len {rb_len} != {expected_len}", pin.label),
            ));
        }
    }
    if rb_sha != pin.sha256.as_str() {
        return Err(RunError::new(
            step,
            format!(
                "{} readback sha256 {rb_sha} != {}",
                pin.label,
                pin.sha256.as_str()
            ),
        ));
    }
    guard.transcripts.log_event(
        guard.transports.host.unix_ms(),
        step,
        &format!("{} exact RAM readback verified ({rb_len} B)", pin.label),
    );
    Ok(())
}

fn run_sh_step(
    guard: &mut RecoveryGuard<'_, '_>,
    serial_path: &Path,
    cmd: DeviceCommand,
    transcript_name: &str,
) -> Result<ShResponse, RunError> {
    let step = cmd.label();
    guard
        .transcripts
        .log_event(guard.transports.host.unix_ms(), step, cmd.wire_line());
    let ex = match guard.transports.serial.send_command(SerialRequest {
        path: serial_path,
        cmd,
        drain: Duration::from_millis(500),
        timeout: Duration::from_secs(SERIAL_SH_HOST_TIMEOUT_SECS),
        max_bytes: SERIAL_MAX_RESPONSE_BYTES,
        status_version_needle: None,
        ignore_stop: false,
    }) {
        Ok(ex) => ex,
        Err(e) => {
            if matches!(
                e,
                crate::transport::TransportError::Interrupted
                    | crate::transport::TransportError::Timeout(_)
            ) {
                guard.state.serial_desynced = true;
            }
            return Err(map_transport_err(step, e));
        }
    };
    guard.transcripts.write_bytes(transcript_name, &ex.raw)?;
    parse_sh_response(&ex.raw).map_err(|e| {
        guard.state.serial_desynced = true;
        RunError::new(step, e.to_string())
    })
}
