//! Protocol parser, safety validators, and device-side Rust helpers for the
//! V851SE Stage-N1 CDC-ACM serial diagnostic interface (`nand_init.c`).

pub mod device;

/// Maximum command line length accepted by `nand_init.c` (`char line[1024]`).
pub const MAX_CMD_BYTES: usize = 1023;

/// Returns `true` for asynchronous noise lines emitted by Stage-N1 PID 1
/// (`HEARTBEAT uptime="..."`, `CATPLAY_L3B_DIAG ...`).
#[must_use]
pub fn is_async_noise(line: &str) -> bool {
    let trimmed = line.trim_end_matches('\r');
    trimmed.is_empty()
        || trimmed.starts_with("HEARTBEAT ")
        || trimmed == "HEARTBEAT"
        || trimmed.starts_with("CATPLAY_L3B_DIAG ")
        || trimmed == "CATPLAY_L3B_DIAG"
}

/// Validates a command line against `nand_init.c`'s parser rules:
/// printable ASCII (or tab), no CR/LF, and length within `MAX_CMD_BYTES`.
pub fn validate_command_line(line: &str) -> Result<(), String> {
    if line.is_empty() {
        return Err("command must not be empty".to_string());
    }
    if line.len() > MAX_CMD_BYTES {
        return Err(format!(
            "command length {} exceeds Stage-N1 limit {}",
            line.len(),
            MAX_CMD_BYTES
        ));
    }
    for (idx, b) in line.bytes().enumerate() {
        if (b < 32 && b != b'\t') || b > 126 {
            return Err(format!(
                "invalid byte 0x{b:02x} at offset {idx}; Stage-N1 accepts printable ASCII and tab"
            ));
        }
    }
    Ok(())
}

/// Known Stage-N1 serial command kinds.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CommandKind {
    /// `PING` -> single line `PONG ...`
    Ping,
    /// `STATUS` -> single line `STATUS ...`
    Status,
    /// `WDT` -> multi-line ending in `WDT_END`
    Wdt,
    /// `MEM` -> `MEM_BEGIN` .. `MEM_END`
    Mem,
    /// `BUS` -> `BUS_BEGIN` .. `BUS_END`
    Bus,
    /// `DMESG` -> `DMESG_BEGIN` .. `DMESG_END`
    Dmesg,
    /// `SH <cmd>` -> `SH_BEGIN` .. `SH_END rc=<n>`
    Sh,
    /// `REBOOT_FEL` -> single line `OK rebooting to fel`
    RebootFel,
}

impl CommandKind {
    /// Classify a validated Stage-N1 command line.
    #[must_use]
    pub fn classify(line: &str) -> Option<Self> {
        let trimmed = line.trim();
        match trimmed {
            "PING" => Some(Self::Ping),
            "STATUS" => Some(Self::Status),
            "WDT" => Some(Self::Wdt),
            "MEM" => Some(Self::Mem),
            "BUS" => Some(Self::Bus),
            "DMESG" => Some(Self::Dmesg),
            "REBOOT_FEL" => Some(Self::RebootFel),
            _ if trimmed.starts_with("SH ") => Some(Self::Sh),
            _ => None,
        }
    }
}

/// Parsed outcome of a single Stage-N1 serial command.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CommandOutcome {
    /// Filtered payload lines (without async noise or framing markers for `SH`).
    pub lines: Vec<String>,
    /// Exit code reported by `SH_END rc=<code>`, if this was an `SH` command.
    pub exit_code: Option<i32>,
    /// Error line reported by PID 1 (`ERR ...`).
    pub error: Option<String>,
    /// Whether PID 1 emitted `[TRUNCATED 256KiB]`.
    pub truncated: bool,
    /// Whether PID 1 emitted `[TIMEOUT 30s]` or the RAM flasher `[TIMEOUT 300s]`.
    pub timed_out: bool,
}

/// Incremental line parser for a single Stage-N1 command response.
#[derive(Debug, Clone)]
pub struct ReplyAccumulator {
    kind: CommandKind,
    in_block: bool,
    lines: Vec<String>,
    exit_code: Option<i32>,
    error: Option<String>,
    truncated: bool,
    timed_out: bool,
    done: bool,
}

impl ReplyAccumulator {
    /// Create a new accumulator for the given command kind.
    #[must_use]
    pub fn new(kind: CommandKind) -> Self {
        Self {
            kind,
            in_block: false,
            lines: Vec::new(),
            exit_code: None,
            error: None,
            truncated: false,
            timed_out: false,
            done: false,
        }
    }

    /// Feed one decoded line (with trailing `\n` removed). Returns `true` when
    /// the command response is complete.
    pub fn push_line(&mut self, raw: &str) -> bool {
        if self.done {
            return true;
        }
        let line = raw.trim_end_matches('\r');
        if is_async_noise(line) {
            return false;
        }
        if !self.in_block && line.starts_with("ERR ") {
            self.error = Some(line.to_string());
            self.done = true;
            return true;
        }

        match self.kind {
            CommandKind::Ping => {
                if line.starts_with("PONG ") {
                    self.lines.push(line.to_string());
                    self.done = true;
                }
            }
            CommandKind::Status => {
                if line.starts_with("STATUS ") {
                    self.lines.push(line.to_string());
                    self.done = true;
                }
            }
            CommandKind::RebootFel => {
                if line == "OK rebooting to fel" {
                    self.lines.push(line.to_string());
                    self.done = true;
                }
            }
            CommandKind::Wdt => {
                if line.starts_with("WDT ") {
                    self.in_block = true;
                    self.lines.push(line.to_string());
                } else if line == "WDT_END" {
                    self.done = true;
                }
            }
            CommandKind::Mem => self.push_framed(line, "MEM_BEGIN", "MEM_END"),
            CommandKind::Bus => self.push_framed(line, "BUS_BEGIN", "BUS_END"),
            CommandKind::Dmesg => self.push_framed(line, "DMESG_BEGIN", "DMESG_END"),
            CommandKind::Sh => {
                if !self.in_block {
                    if line == "SH_BEGIN" {
                        self.in_block = true;
                    }
                } else if let Some(rc_str) = line.strip_prefix("SH_END rc=") {
                    self.exit_code = rc_str.trim().parse::<i32>().ok();
                    self.done = true;
                } else if line == "[TRUNCATED 256KiB]" {
                    self.truncated = true;
                } else if line == "[TIMEOUT 30s]" || line == "[TIMEOUT 300s]" {
                    self.timed_out = true;
                } else {
                    self.lines.push(line.to_string());
                }
            }
        }
        self.done
    }

    fn push_framed(&mut self, line: &str, begin: &str, end: &str) {
        if !self.in_block {
            if line == begin {
                self.in_block = true;
            }
        } else if line == end {
            self.done = true;
        } else {
            self.lines.push(line.to_string());
        }
    }

    /// Returns `true` if a complete response has been received.
    #[must_use]
    pub fn is_done(&self) -> bool {
        self.done
    }

    /// Consume the accumulator into a [`CommandOutcome`].
    #[must_use]
    pub fn finish(self) -> CommandOutcome {
        CommandOutcome {
            lines: self.lines,
            exit_code: self.exit_code,
            error: self.error,
            truncated: self.truncated,
            timed_out: self.timed_out,
        }
    }
}

/// Verifies a module `vermagic` string starts with the running kernel release
/// followed by a space (e.g. `"7.2.13-c2a preempt mod_unload ARMv7 p2v8 "`).
pub fn check_vermagic(vermagic: &str, running_release: &str) -> Result<(), String> {
    let vm = vermagic.trim();
    let rel = running_release.trim();
    if rel.is_empty() {
        return Err("running kernel release is empty".to_string());
    }
    let prefix = format!("{rel} ");
    if vm.starts_with(&prefix) {
        Ok(())
    } else {
        Err(format!(
            "vermagic mismatch: module has {vm:?}, running kernel release is {rel:?}"
        ))
    }
}

/// Expected 32-bit word at `offset` inside the 24-word `CPRAMv01` handoff
/// record written by the pinned V851SE RAM helper SPL at `0x40f00000`.
#[must_use]
pub const fn cpramv01_expected_word(offset: u32) -> u32 {
    match offset {
        4 => 0x4152_5043,
        8 => 0x3130_764d,
        20 => 0x034c_5053,
        36 => 0x0000_0040,
        _ => 0x0000_0000,
    }
}

/// Pinned SHA-256 digests from `phase2c-wsl.sh` for RAM-only Stage-N1 reload over FEL.
pub const PINNED_SPL_SHA256: &str =
    "7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d";
/// Pinned SHA-256 digest of the RAM-flow U-Boot proper loaded at `0x42000000`.
pub const PINNED_UBOOT_SHA256: &str =
    "c96ff38f2542a35c3a9a16244ddd79abd25c19501e7c841f5005bdce8e4907ec";
/// Pinned SHA-256 digest of `stage-n1-ram-preview.fit` loaded at `0x41000000`.
pub const PINNED_STAGE_N1_FIT_SHA256: &str =
    "4fa237fc82250c793231d8adadb0880e2e861f351f7fd03eb9d41669e6cff197";

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cpramv01_magic_words_match_phase2c() {
        assert_eq!(cpramv01_expected_word(0), 0);
        assert_eq!(cpramv01_expected_word(4), 0x4152_5043);
        assert_eq!(cpramv01_expected_word(8), 0x3130_764d);
        assert_eq!(cpramv01_expected_word(20), 0x034c_5053);
        assert_eq!(cpramv01_expected_word(36), 0x0000_0040);
        assert_eq!(cpramv01_expected_word(0x5c), 0);
    }

    #[test]
    fn filters_heartbeat_and_ready_noise() {
        let mut acc = ReplyAccumulator::new(CommandKind::Ping);
        assert!(!acc.push_line(""));
        assert!(!acc.push_line("HEARTBEAT uptime=\"12.34 24.68\"\r"));
        assert!(!acc.push_line("CATPLAY_L3B_DIAG reattached"));
        assert!(acc.push_line("PONG catplay-v851se-ram-diag ncm=1\r"));
        let out = acc.finish();
        assert_eq!(out.lines, vec!["PONG catplay-v851se-ram-diag ncm=1"]);
        assert_eq!(out.error, None);
    }

    #[test]
    fn parses_sh_output_and_ignores_embedded_heartbeat() {
        let mut acc = ReplyAccumulator::new(CommandKind::Sh);
        assert!(!acc.push_line("HEARTBEAT uptime=\"1.00 1.00\""));
        assert!(!acc.push_line("SH_BEGIN"));
        assert!(!acc.push_line("musb-hdrc.2.auto"));
        assert!(!acc.push_line("HEARTBEAT uptime=\"2.00 2.00\""));
        assert!(!acc.push_line("[TRUNCATED 256KiB]"));
        assert!(acc.push_line("SH_END rc=0"));
        let out = acc.finish();
        assert_eq!(out.lines, vec!["musb-hdrc.2.auto"]);
        assert_eq!(out.exit_code, Some(0));
        assert!(out.truncated);
        assert!(!out.timed_out);
    }

    #[test]
    fn parses_ram_flasher_long_sh_timeout_marker() {
        for marker in ["[TIMEOUT 30s]", "[TIMEOUT 300s]"] {
            let mut acc = ReplyAccumulator::new(CommandKind::Sh);
            assert!(!acc.push_line("SH_BEGIN"));
            assert!(!acc.push_line(marker));
            assert!(acc.push_line("SH_END rc=137"));
            let out = acc.finish();
            assert!(out.timed_out, "{marker}");
            assert_eq!(out.exit_code, Some(137));
        }
    }

    #[test]
    fn parses_sh_err_inside_output_without_aborting() {
        let mut acc = ReplyAccumulator::new(CommandKind::Sh);
        assert!(!acc.push_line("SH_BEGIN"));
        assert!(!acc.push_line("ERR this is stdout from a shell command"));
        assert!(acc.push_line("SH_END rc=1"));
        let out = acc.finish();
        assert_eq!(out.error, None);
        assert_eq!(out.lines, vec!["ERR this is stdout from a shell command"]);
        assert_eq!(out.exit_code, Some(1));
    }

    #[test]
    fn parses_wdt_and_framed_blocks() {
        let mut wdt = ReplyAccumulator::new(CommandKind::Wdt);
        assert!(!wdt.push_line("WDT handle_boot_enabled=1"));
        assert!(!wdt.push_line("WDT /dev/watchdog=1"));
        assert!(wdt.push_line("WDT_END"));
        assert_eq!(wdt.finish().lines.len(), 2);

        let mut bus = ReplyAccumulator::new(CommandKind::Bus);
        assert!(!bus.push_line("BUS_BEGIN"));
        assert!(!bus.push_line("/sys/class/udc: musb-hdrc.2.auto"));
        assert!(bus.push_line("BUS_END"));
        assert_eq!(bus.finish().lines, vec!["/sys/class/udc: musb-hdrc.2.auto"]);
    }

    #[test]
    fn parses_reboot_fel_ack_and_pid1_error() {
        let mut ok = ReplyAccumulator::new(CommandKind::RebootFel);
        assert!(ok.push_line("OK rebooting to fel"));
        assert_eq!(ok.finish().lines, vec!["OK rebooting to fel"]);

        let mut err = ReplyAccumulator::new(CommandKind::Sh);
        assert!(err.push_line("ERR empty_sh_cmd"));
        assert_eq!(err.finish().error.as_deref(), Some("ERR empty_sh_cmd"));
    }

    #[test]
    fn validates_command_lines() {
        assert!(validate_command_line("PING").is_ok());
        assert!(validate_command_line("SH echo\thi").is_ok());
        assert!(validate_command_line("").is_err());
        assert!(validate_command_line("SH echo\nwhoami").is_err());
        assert!(validate_command_line(&"a".repeat(MAX_CMD_BYTES + 1)).is_err());
    }

    #[test]
    fn checks_vermagic_prefix_strictly() {
        assert!(check_vermagic("7.2.13-c2a preempt mod_unload ARMv7 p2v8 ", "7.2.13-c2a").is_ok());
        assert!(check_vermagic("7.2.13-c2a-dirty preempt mod_unload ARMv7 ", "7.2.13-c2a").is_err());
        assert!(check_vermagic("6.12.1 preempt mod_unload ARMv7 ", "7.2.13-c2a").is_err());
        assert!(check_vermagic("7.2.13-c2a", "").is_err());
    }
}
