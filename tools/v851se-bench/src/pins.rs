//! Pinned hashes, sizes, paths, protocol bounds, and compile-time-verified
//! device command constants for #991 app-smoke rev2.

/// Maximum command line length accepted by `l3b_init.c` (`char line[1024]`,
/// rejected when `line_len + 1 >= sizeof(line)`).
pub const DEVICE_LINE_MAX_BYTES: usize = 1023;

/// Per-command `SH` kill timeout enforced by `l3b_init.c`.
pub const DEVICE_SH_TIMEOUT_SECS: u64 = 30;

/// Maximum `SH` stdout/stderr bytes emitted by `l3b_init.c` before truncation.
pub const DEVICE_SH_OUTPUT_CAP_BYTES: usize = 262_144;

/// Minimum `MemAvailable` (KiB) required to start Phase A (`smoke-run.sh`).
pub const MIN_START_MEM_AVAILABLE_KB: u64 = 32_768;

/// Watchdog `MemAvailable` floor (KiB) during Phase A.
pub const WATCHDOG_KILL_MEM_AVAILABLE_KB: u64 = 12_288;

/// Watchdog `app.log` cap (bytes) during Phase A.
pub const WATCHDOG_MAX_LOG_BYTES: u64 = 3_145_728;

/// Host USB NCM interface name for the V851SE gadget on jlap-build.
pub const NCM_IFACE: &str = "enx0256851e0001";

/// Host IPv4 CIDR added transiently for step 2 NCM staging and removed before recovery.
pub const NCM_HOST_ADDR_CIDR: &str = "10.42.0.1/24";

/// Host IPv4 address without prefix length.
pub const NCM_HOST_IP: &str = "10.42.0.1";

/// Device IPv4 address on `usb0`.
pub const NCM_DEVICE_IP: &str = "10.42.0.2";

/// TCP port on `usb0` used by step 2's `busybox nc -l`.
pub const NCM_STAGE_PORT: u16 = 9002;

/// USB VID:PID for installed Stage-N1 and diag #7 CDC-ACM+NCM composite gadget.
pub const USB_COMPOSITE_VID_PID: &str = "1d6b:0104";

/// USB VID:PID for Allwinner FEL mode.
pub const USB_FEL_VID_PID: &str = "1f3a:efe8";

/// Directory containing persistent USB serial symlinks.
pub const SERIAL_BY_ID_DIR: &str = "/dev/serial/by-id";

/// Exact serial symlink for installed Stage-N1 (from `recover-stage-n1.sh` / `op-17234-ex9eh8`).
pub const STAGE_N1_SERIAL_PATH: &str =
    "/dev/serial/by-id/usb-CatPlay_V851SE_Stage-N1_Composite_7.2.13-c2a_RAM-ONLY-L3B-if00";

/// Substring matched in `/dev/serial/by-id` when waiting for diag #7 composite serial.
pub const COMPOSITE_SERIAL_NEEDLE: &str = "RAM-ONLY-L3B";

/// Default pinned `xfel` binary path on jlap-build.
pub const DEFAULT_XFEL_PATH: &str = "/home/fowl/cedrus-835-compile/xfel-pinned/xfel";

/// Default boot artifact directory on jlap-build (`op-11163-v5v636`).
pub const DEFAULT_BOOT_DIR: &str =
    "/home/fowl/cedrus-835-compile/live-guard-iova-889-chatgpt-6b19417b-boot";

/// Stage archive filename.
pub const STAGE_ARCHIVE_NAME: &str = "c2a-app-smoke-stage.tgz";

/// Host sysfs preconditions checked by `recover-stage-n1.sh`.
pub const SYSFS_MEM_SLEEP: &str = "/sys/power/mem_sleep";
pub const SYSFS_AC_ONLINE: &str = "/sys/class/power_supply/AC/online";
pub const SYSFS_WAKEALARM: &str = "/sys/class/rtc/rtc0/wakealarm";
pub const PROC_BOOT_ID: &str = "/proc/sys/kernel/random/boot_id";
pub const RTC_DEV: &str = "/dev/rtc0";
pub const RTCWAKE_SLEEP_SECS: u64 = 40;

pub const EXPECTED_MEM_SLEEP: &str = "s2idle [deep]";
pub const EXPECTED_AC_ONLINE: &str = "1";

pub const EXPECTED_FEL_VERSION_NEEDLE: &str = "AWUSBFEX ID=0x00188600(V851/V853)";
pub const EXPECTED_STAGE_N1_VERSION_NEEDLE: &str = "Linux version 7.2.13-c2a ";
pub const EXPECTED_DIAG7_VERSION_NEEDLE: &str = "Linux version 7.2.13-c2a-cedrus-diag ";
pub const EXPECTED_DIAG7_BUILD_NEEDLE: &str = "#7 Fri Dec 11 18:08:30 AEDT 2026";
pub const EXPECTED_GADGET_NAME: &str = "catplay_diag";

/// Fixed FEL RAM addresses used in `op-11163-v5v636` and `op-17234-ex9eh8`.
pub const FEL_ADDR_SRAM_HEADER: u32 = 0x0002_0000;
pub const FEL_ADDR_SPL: u32 = 0x0002_8000;
pub const FEL_ADDR_HANDOFF: u32 = 0x40f0_0000;
pub const FEL_ADDR_FIT: u32 = 0x4100_0000;
pub const FEL_ADDR_PROPER: u32 = 0x4200_0000;
pub const FEL_HEADER_LEN: usize = 0x60;

/// Bounded timeouts used throughout host execution.
pub const SERIAL_PREFLIGHT_DRAIN_MS: u64 = 2_000;
pub const SERIAL_RECOVERY_DRAIN_MS: u64 = 1_500;
pub const SERIAL_SHORT_CMD_TIMEOUT_SECS: u64 = 5;
pub const SERIAL_SH_HOST_TIMEOUT_SECS: u64 = 35;
pub const SERIAL_MAX_RESPONSE_BYTES: usize = 512 * 1024;
pub const SERIAL_SHORT_MAX_BYTES: usize = 64 * 1024;
pub const FEL_ENUM_WAIT_SECS: u64 = 25;
pub const FEL_DEFAULT_TIMEOUT_SECS: u64 = 15;
pub const FEL_TRANSFER_TIMEOUT_SECS: u64 = 75;
pub const FEL_SPL_EXEC_TIMEOUT_SECS: u64 = 25;
pub const FEL_SPL_SETTLE_MS: u64 = 2_000;
pub const FEL_PROPER_EXEC_TIMEOUT_SECS: u64 = 12;
pub const DIAG7_BOOT_WAIT_SECS: u64 = 55;
pub const STAGE_CONNECT_WAIT_SECS: u64 = 10;
pub const STAGE_CONNECT_TIMEOUT_SECS: u64 = 2;
pub const STAGE_SEND_TIMEOUT_SECS: u64 = 60;
pub const STAGE_EOF_WAIT_SECS: u64 = 15;
pub const STAGE_POST_SEND_SETTLE_SECS: u64 = 5;
pub const SUBPROC_TERM_GRACE_MS: u64 = 500;
pub const RECOVERY_ENUM_WAIT_SECS: u64 = 30;
pub const RECOVERY_RTCWAKE_TIMEOUT_SECS: u64 = 100;
pub const HOST_CMD_TIMEOUT_SECS: u64 = 5;
pub const LSUSB_TIMEOUT_SECS: u64 = 3;

/// Validated lowercase 64-character SHA-256 hex digest.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Sha256Hex(&'static str);

impl Sha256Hex {
    /// Construct and validate a SHA-256 hex constant at compile time.
    pub const fn new(hex: &'static str) -> Self {
        let bytes = hex.as_bytes();
        assert!(bytes.len() == 64, "SHA-256 hex must be 64 ASCII characters");
        let mut i = 0;
        while i < bytes.len() {
            let b = bytes[i];
            let valid = (b >= b'0' && b <= b'9') || (b >= b'a' && b <= b'f');
            assert!(valid, "SHA-256 hex must contain only lowercase hex digits");
            i += 1;
        }
        Self(hex)
    }

    pub const fn as_str(self) -> &'static str {
        self.0
    }
}

/// Pinned host input file with SHA-256 digest and optional exact byte length.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PinnedFile {
    pub label: &'static str,
    pub filename: &'static str,
    pub sha256: Sha256Hex,
    pub exact_len: Option<u64>,
}

pub const PIN_XFEL: PinnedFile = PinnedFile {
    label: "xfel",
    filename: "xfel",
    sha256: Sha256Hex::new("bfd0b9ba29dff879695223dd38a19afec0cb5ad0c051d67efc5f9db23669bd12"),
    exact_len: None,
};

pub const PIN_SPL: PinnedFile = PinnedFile {
    label: "spl",
    filename: "spl.readback",
    sha256: Sha256Hex::new("7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d"),
    exact_len: Some(49_152),
};

pub const PIN_PROPER: PinnedFile = PinnedFile {
    label: "proper",
    filename: "proper.readback",
    sha256: Sha256Hex::new("c96ff38f2542a35c3a9a16244ddd79abd25c19501e7c841f5005bdce8e4907ec"),
    exact_len: Some(139_192),
};

pub const PIN_FIT: PinnedFile = PinnedFile {
    label: "fit",
    filename: "fit.readback",
    sha256: Sha256Hex::new("07c94fffd377e458de4d7ac9f20924f10e4afd4130c3b3c1b3a4412363f91d15"),
    exact_len: Some(7_990_660),
};

pub const PIN_STAGE_ARCHIVE: PinnedFile = PinnedFile {
    label: "stage-archive",
    filename: STAGE_ARCHIVE_NAME,
    sha256: Sha256Hex::new("212ed6686b9411bf4d1bed27e92838bf10f3dc55729a877fbc12f9a7a3feae09"),
    exact_len: Some(5_219_406),
};

pub const PIN_STAGE_SHA256SUMS: Sha256Hex =
    Sha256Hex::new("34c9b4d7b8699c83c1da38551083521f78af8c32b9ce8ec8c736eb7c8737e833");

pub const PIN_STAGE_SMOKE_RUN: Sha256Hex =
    Sha256Hex::new("eba904b484a0e91cca4550d61763eb3c8e89fafedde32a690d29fc6819e8ea4f");

pub const PIN_HANDOFF_SHA256: Sha256Hex =
    Sha256Hex::new("dc8cd4843ece820f1266bf1d05d7a59b2cfb3d2d0a145ddd870bf38bdb532049");

/// Construct the exact expected 96-byte CPRAMv01 64 MiB SPL handoff record.
pub const fn expected_handoff_record() -> [u8; FEL_HEADER_LEN] {
    let mut b = [0u8; FEL_HEADER_LEN];
    let fields: [(usize, u32); 4] = [
        (4, 0x4152_5043),  // "CPRA"
        (8, 0x3130_764d),  // "Mv01"
        (20, 0x034c_5053), // "SPL\x03"
        (36, 0x40),        // 64 MiB DRAM
    ];
    let mut i = 0;
    while i < fields.len() {
        let (off, val) = fields[i];
        let le = val.to_le_bytes();
        b[off] = le[0];
        b[off + 1] = le[1];
        b[off + 2] = le[2];
        b[off + 3] = le[3];
        i += 1;
    }
    b
}

/// Closed set of device serial commands allowed by this runner.
///
/// Phase B (`run B`) is intentionally NOT representable.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DeviceCommand {
    Status,
    RebootFel,
    Step1Mount,
    Step2StartReceiver,
    Step3PinAndCopy,
    Step3MismatchClean,
    Step4Gate,
    Step5PhaseA,
    Step6Clean,
}

impl DeviceCommand {
    /// Exact wire line sent to `/dev/ttyGS0` (without framing newlines).
    pub const fn wire_line(self) -> &'static str {
        match self {
            Self::Status => "STATUS",
            Self::RebootFel => "REBOOT_FEL",
            Self::Step1Mount => {
                "SH ip addr show dev usb0 | grep -q '10.42.0.2/24' && mkdir -p /mnt/c2a && mount -t tmpfs -o size=12m,mode=0700 tmpfs /mnt/c2a && echo MOUNT_OK"
            }
            Self::Step2StartReceiver => {
                "SH (busybox timeout -s TERM -k 5 60 busybox nc -l -s 10.42.0.2 -p 9002 </dev/null | gunzip | tar -x -C /mnt/c2a) >/tmp/stage.log 2>&1 &"
            }
            Self::Step3PinAndCopy => {
                "SH cd /mnt/c2a && [ \"$(sha256sum SHA256SUMS)\" = \"34c9b4d7b8699c83c1da38551083521f78af8c32b9ce8ec8c736eb7c8737e833  SHA256SUMS\" ] && [ \"$(sha256sum smoke-run.sh)\" = \"eba904b484a0e91cca4550d61763eb3c8e89fafedde32a690d29fc6819e8ea4f  smoke-run.sh\" ] && cp smoke-run.sh /tmp/smoke-run.sh && echo STAGE_PINNED"
            }
            Self::Step3MismatchClean => "SH rm -rf /mnt/c2a/*",
            Self::Step4Gate => "SH sh /mnt/c2a/smoke-run.sh gate",
            Self::Step5PhaseA => "SH sh /mnt/c2a/smoke-run.sh run A",
            Self::Step6Clean => "SH sh /tmp/smoke-run.sh clean",
        }
    }

    pub const fn is_sh(self) -> bool {
        matches!(
            self,
            Self::Step1Mount
                | Self::Step2StartReceiver
                | Self::Step3PinAndCopy
                | Self::Step3MismatchClean
                | Self::Step4Gate
                | Self::Step5PhaseA
                | Self::Step6Clean
        )
    }

    pub const fn label(self) -> &'static str {
        match self {
            Self::Status => "STATUS",
            Self::RebootFel => "REBOOT_FEL",
            Self::Step1Mount => "step-1-mount",
            Self::Step2StartReceiver => "step-2-recv",
            Self::Step3PinAndCopy => "step-3-pin",
            Self::Step3MismatchClean => "step-3-mismatch-clean",
            Self::Step4Gate => "step-4-gate",
            Self::Step5PhaseA => "step-5-phase-a",
            Self::Step6Clean => "step-6-clean",
        }
    }

    pub const ALL: &'static [Self] = &[
        Self::Status,
        Self::RebootFel,
        Self::Step1Mount,
        Self::Step2StartReceiver,
        Self::Step3PinAndCopy,
        Self::Step3MismatchClean,
        Self::Step4Gate,
        Self::Step5PhaseA,
        Self::Step6Clean,
    ];
}

/// Exact `l3b_init.c` line acceptance check: non-empty, `<= 1023` bytes,
/// printable ASCII (`0x20..=0x7e`) or tab (`0x09`).
pub const fn is_valid_device_line(line: &str) -> bool {
    let bytes = line.as_bytes();
    if bytes.is_empty() || bytes.len() > DEVICE_LINE_MAX_BYTES {
        return false;
    }
    let mut i = 0;
    while i < bytes.len() {
        let b = bytes[i];
        let ok = (b >= 0x20 && b <= 0x7e) || b == b'\t';
        if !ok {
            return false;
        }
        i += 1;
    }
    true
}

const fn bytes_contains(haystack: &[u8], needle: &[u8]) -> bool {
    if needle.is_empty() {
        return true;
    }
    if needle.len() > haystack.len() {
        return false;
    }
    let mut i = 0;
    while i + needle.len() <= haystack.len() {
        let mut j = 0;
        let mut eq = true;
        while j < needle.len() {
            if haystack[i + j] != needle[j] {
                eq = false;
                break;
            }
            j += 1;
        }
        if eq {
            return true;
        }
        i += 1;
    }
    false
}

const fn starts_with_bytes(haystack: &[u8], prefix: &[u8]) -> bool {
    if prefix.len() > haystack.len() {
        return false;
    }
    let mut i = 0;
    while i < prefix.len() {
        if haystack[i] != prefix[i] {
            return false;
        }
        i += 1;
    }
    true
}

// Compile-time assertions over every device command constant.
const _: () = {
    let mut i = 0;
    while i < DeviceCommand::ALL.len() {
        let cmd = DeviceCommand::ALL[i];
        let line = cmd.wire_line();
        assert!(
            is_valid_device_line(line),
            "Device command violates l3b_init.c 1023-byte ASCII/tab line limit"
        );
        if cmd.is_sh() {
            assert!(
                starts_with_bytes(line.as_bytes(), b"SH "),
                "SH command must start with 'SH '"
            );
        }
        assert!(
            !bytes_contains(line.as_bytes(), b"run B"),
            "Phase B ('run B') must never be encoded"
        );
        i += 1;
    }

    // Verify step 3 command embeds the exact pinned SHA256SUMS and smoke-run.sh hashes.
    let s3 = DeviceCommand::Step3PinAndCopy.wire_line().as_bytes();
    assert!(
        bytes_contains(s3, PIN_STAGE_SHA256SUMS.as_str().as_bytes()),
        "Step 3 must pin SHA256SUMS"
    );
    assert!(
        bytes_contains(s3, PIN_STAGE_SMOKE_RUN.as_str().as_bytes()),
        "Step 3 must pin smoke-run.sh"
    );

    // Verify step 5 runs Phase A strictly.
    let s5 = DeviceCommand::Step5PhaseA.wire_line().as_bytes();
    assert!(
        bytes_contains(s5, b"run A"),
        "Step 5 must invoke Phase A"
    );

    // Verify handoff record length and magic bytes.
    let h = expected_handoff_record();
    assert!(h.len() == 0x60);
    assert!(h[4] == b'C' && h[5] == b'P' && h[6] == b'R' && h[7] == b'A');
    assert!(h[8] == b'M' && h[9] == b'v' && h[10] == b'0' && h[11] == b'1');
    assert!(h[20] == b'S' && h[21] == b'P' && h[22] == b'L' && h[23] == 0x03);
    assert!(h[36] == 0x40);
};
