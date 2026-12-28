#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::cell::RefCell;
use std::collections::HashMap;
use std::ffi::OsString;
use std::io::Read;
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

use v851se_bench::pins::{
    expected_handoff_record, DeviceCommand, DEVICE_LINE_MAX_BYTES, NCM_HOST_ADDR_CIDR, NCM_IFACE,
    PIN_FIT, PIN_HANDOFF_SHA256, PIN_PROPER, PIN_SPL, PIN_STAGE_ARCHIVE, PIN_XFEL, PROC_BOOT_ID,
    STAGE_N1_SERIAL_PATH, SYSFS_AC_ONLINE, SYSFS_MEM_SLEEP, SYSFS_WAKEALARM,
};
use v851se_bench::protocol::{
    evaluate_phase_a, parse_sh_response, parse_status_line, sha256_hex, utf8_tail,
    validate_handoff_record, validate_sram_header,
};
use v851se_bench::runner::{
    execute_smoke, format_dry_run, BenchTransports, RunConfig, EXIT_RECOVERY_FAILED,
};
use v851se_bench::transport::{
    run_command_bounded, send_stage_archive_to, FelOutput, FelTransport, HostOps, IfaceSnapshot,
    SerialExchange, SerialRequest, SerialTransport, StageSender, TransportError, XfelCommand,
};

static COUNTER: AtomicU64 = AtomicU64::new(0);

fn unique_out_dir(name: &str) -> PathBuf {
    let id = COUNTER.fetch_add(1, Ordering::SeqCst);
    std::env::temp_dir().join(format!(
        "v851se-bench-test-{}-{name}-{id}",
        std::process::id()
    ))
}

fn default_cfg(name: &str) -> RunConfig {
    RunConfig {
        xfel_path: PathBuf::from("/fake/xfel"),
        boot_dir: PathBuf::from("/fake/boot"),
        stage_archive: PathBuf::from("/fake/c2a-app-smoke-stage.tgz"),
        out_dir: unique_out_dir(name),
        stage_post_send_settle: Duration::ZERO,
    }
}

const PRE_STATUS_OK: &str = "ERR invalid_line\nSTATUS udc=musb-hdrc.2.auto udc_state=configured ncm=1 zero_nand=0 uptime=\"115.78 111.59\" version=\"Linux version 7.2.13-c2a (oe-user@oe-host) (clang version 22.1.3, LLD 22.1.3) #1 Mon Oct 26 15:01:14 UTC 2026\"\n";
const POST_STATUS_OK: &str = "ERR unknown_cmd; commands: PING STATUS MEM BUS DMESG SH REBOOT_FEL\nSTATUS udc=musb-hdrc.2.auto udc_state=configured ncm=1 zero_nand=1 uptime=\"13.86 3.34\" version=\"Linux version 7.2.13-c2a-cedrus-diag (root@jLap) (arm-linux-gnueabihf-gcc (Ubuntu 15.2.0-16ubuntu1) 15.2.0, GNU ld (GNU Binutils for Ubuntu) 2.46) #7 Fri Dec 11 18:08:30 AEDT 2026\"\n";
const RECOVERED_STATUS_OK: &str = "STATUS udc=musb-hdrc.2.auto udc_state=configured ncm=1 zero_nand=0 uptime=\"3.96 1.98\" version=\"Linux version 7.2.13-c2a (oe-user@oe-host) (clang version 22.1.3, LLD 22.1.3) #1 Mon Oct 26 15:01:14 UTC 2026\"\n";

const SAMPLE_GATE_OK: &str = "SH_BEGIN\n\
GATE uname=7.2.13-c2a-cedrus-diag #7 Fri Dec 11 18:08:30 AEDT 2026\n\
GATE mem_available_kb=48852\n\
GATE dt_compat=ok\n\
GATE mtd=absent\n\
GATE urandom=ok\n\
GATE i2c0=ok\n\
GATE gadgets=catplay_diag\n\
GATE_DONE\n\
SH_END rc=0\n";

const SAMPLE_PHASE_A_OK: &str = "SH_BEGIN\n\
RUN stage_hash=ok phase=A\n\
RUN mem_start_kb=40000\n\
RUN uptime_start_s=20\n\
RUN app_pid=123\n\
RUN uptime_end_s=35\n\
SMOKE_RC=143 killed=none samples=14 alive_full_window=yes\n\
RUN app_gone=ok\n\
RUN mem_end_kb=39000 mem_start_kb=40000\n\
RUN gadgets_unchanged=ok [catplay_diag ]\n\
RUN nets_unchanged=ok\n\
RUN bt_after=\n\
--- samples\n\
t=0 mem_kb=39500 log_bytes=440 State: S (sleeping) VmHWM:    15468 kB VmRSS:    15468 kB Threads: 3\n\
t=1 mem_kb=38000 log_bytes=440 State: S (sleeping) VmHWM:    15468 kB VmRSS:    15100 kB Threads: 3\n\
--- proof-5s\n\
--- maps(5s)\n\
00400000-0047c000 r--p 00000000 00:3f 1 /mnt/c2a/lib/libc.so\n\
40802000-409aa000 r--p 00000000 00:3f 2 /mnt/c2a/bin/catplay_c2a\n\
40fe3000-41002000 r--p 00000000 00:3f 3 /mnt/c2a/lib/libdbus-1.so.3\n\
4103f000-41062000 r--p 00000000 00:3f 4 /mnt/c2a/lib/libopus.so.0\n\
410cf000-410e4000 r--p 00000000 00:3f 5 /mnt/c2a/lib/libunwind.so.1\n\
i2c_fds=0\n\
--- app.log head\n\
Booting!!\n\
[0.027s INFO catplay_c2a] Calling start()\n\
[0.060s INFO catplay_c2a::cp_output_manager] Gadget manager is disabled\n\
[0.060s INFO catplay_c2a] Started\n\
--- app.log tail\n\
Started\n\
--- state\n\
--- dmesg tail\n\
RUN_DONE\n\
SH_END rc=0\n";

const SAMPLE_CLEAN_OK: &str = "SH_BEGIN\n\
CLEAN mount_gone=ok\n\
CLEAN mem_available_kb=48000\n\
CLEAN gadgets=catplay_diag\n\
CLEAN_DONE\n\
SH_END rc=0\n";

#[derive(Default)]
struct SharedLog {
    events: Vec<String>,
    mode: DeviceMode,
    iface_exists: bool,
    iface_up: bool,
    iface_ipv4: Option<String>,
    iface_sticky_ipv4: bool,
    boot_id_before: String,
    boot_id_after: String,
    rtcwake_called: bool,
    file_hashes: HashMap<String, (String, u64)>,
    file_bytes: HashMap<String, Vec<u8>>,
    pin_mismatch: bool,
    mount_fail: bool,
    gate_fail: bool,
    phase_a_override: Option<String>,
    gate_interrupted: bool,
    phase_a_interrupted: bool,
    phase_a_truncated_frame: bool,
    recovery_bad_zero_nand: bool,
    proper_exec_timeout: bool,
    stage_send_fail: bool,
    stage_send_panic: bool,
    spl_readback_corrupt: bool,
    handoff_corrupt: bool,
    xfel_commands: Vec<String>,
    serial_commands: Vec<DeviceCommand>,
}

#[derive(Default, Clone, Copy, PartialEq, Eq)]
enum DeviceMode {
    #[default]
    StageN1Pre,
    Fel,
    Diag7,
    StageN1Recovered,
}

fn new_shared_ok() -> Rc<RefCell<SharedLog>> {
    let mut file_hashes = HashMap::new();
    file_hashes.insert(
        "/fake/xfel".to_owned(),
        (PIN_XFEL.sha256.as_str().to_owned(), 1_231_320),
    );
    file_hashes.insert(
        "/fake/boot/spl.readback".to_owned(),
        (PIN_SPL.sha256.as_str().to_owned(), PIN_SPL.exact_len.unwrap()),
    );
    file_hashes.insert(
        "/fake/boot/proper.readback".to_owned(),
        (
            PIN_PROPER.sha256.as_str().to_owned(),
            PIN_PROPER.exact_len.unwrap(),
        ),
    );
    file_hashes.insert(
        "/fake/boot/fit.readback".to_owned(),
        (PIN_FIT.sha256.as_str().to_owned(), PIN_FIT.exact_len.unwrap()),
    );
    file_hashes.insert(
        "/fake/c2a-app-smoke-stage.tgz".to_owned(),
        (
            PIN_STAGE_ARCHIVE.sha256.as_str().to_owned(),
            PIN_STAGE_ARCHIVE.exact_len.unwrap(),
        ),
    );

    Rc::new(RefCell::new(SharedLog {
        mode: DeviceMode::StageN1Pre,
        iface_exists: true,
        iface_up: true,
        iface_ipv4: None,
        boot_id_before: "boot-id-123".to_owned(),
        boot_id_after: "boot-id-123".to_owned(),
        file_hashes,
        ..SharedLog::default()
    }))
}

struct FakeSerial(Rc<RefCell<SharedLog>>);
impl SerialTransport for FakeSerial {
    fn send_command(&mut self, req: SerialRequest<'_>) -> Result<SerialExchange, TransportError> {
        let cmd = req.cmd;
        let mut s = self.0.borrow_mut();
        s.events.push(format!("serial:{}", cmd.label()));
        s.serial_commands.push(cmd);

        if cmd == DeviceCommand::Step4Gate && s.gate_interrupted {
            return Err(TransportError::Interrupted);
        }
        if cmd == DeviceCommand::Step5PhaseA && s.phase_a_interrupted {
            return Err(TransportError::Interrupted);
        }
        if cmd == DeviceCommand::Step5PhaseA && s.phase_a_truncated_frame {
            return Ok(SerialExchange {
                raw: b"SH_BEGIN\npartial output without SH_END\n".to_vec(),
            });
        }

        let body = match cmd {
            DeviceCommand::Status => match s.mode {
                DeviceMode::StageN1Pre => PRE_STATUS_OK,
                DeviceMode::Diag7 => POST_STATUS_OK,
                DeviceMode::StageN1Recovered => {
                    if s.recovery_bad_zero_nand {
                        POST_STATUS_OK
                    } else {
                        RECOVERED_STATUS_OK
                    }
                }
                DeviceMode::Fel => return Err(TransportError::Io("no serial in FEL".to_owned())),
            }
            .to_owned(),
            DeviceCommand::RebootFel => {
                s.mode = DeviceMode::Fel;
                "OK rebooting to fel\n".to_owned()
            }
            DeviceCommand::Step1Mount => {
                if s.mount_fail {
                    "SH_BEGIN\nSH_END rc=1\n".to_owned()
                } else {
                    "SH_BEGIN\nMOUNT_OK\nSH_END rc=0\n".to_owned()
                }
            }
            DeviceCommand::Step2StartReceiver => "SH_BEGIN\nSH_END rc=0\n".to_owned(),
            DeviceCommand::Step3PinAndCopy => {
                if s.pin_mismatch {
                    "SH_BEGIN\nSH_END rc=1\n".to_owned()
                } else {
                    "SH_BEGIN\nSTAGE_PINNED\nSH_END rc=0\n".to_owned()
                }
            }
            DeviceCommand::Step3MismatchClean => "SH_BEGIN\nSH_END rc=0\n".to_owned(),
            DeviceCommand::Step4Gate => {
                if s.gate_fail {
                    "SH_BEGIN\nSMOKE_FAIL dt_compat\nSH_END rc=1\n".to_owned()
                } else {
                    SAMPLE_GATE_OK.to_owned()
                }
            }
            DeviceCommand::Step5PhaseA => s
                .phase_a_override
                .clone()
                .unwrap_or_else(|| SAMPLE_PHASE_A_OK.to_owned()),
            DeviceCommand::Step6Clean => SAMPLE_CLEAN_OK.to_owned(),
        };
        Ok(SerialExchange {
            raw: body.into_bytes(),
        })
    }
}

struct FakeFel(Rc<RefCell<SharedLog>>);
impl FelTransport for FakeFel {
    fn run_fel(
        &mut self,
        _xfel_path: &Path,
        cmd: XfelCommand<'_>,
        _timeout: Duration,
    ) -> Result<FelOutput, TransportError> {
        let mut s = self.0.borrow_mut();
        let summary = cmd.display_summary();
        s.events.push(format!("fel:{summary}"));
        s.xfel_commands.push(summary);

        match cmd {
            XfelCommand::Version => Ok(FelOutput {
                stdout: b"AWUSBFEX ID=0x00188600(V851/V853) dflag=0x44\n".to_vec(),
                stderr: Vec::new(),
                timed_out: false,
            }),
            XfelCommand::ReadSramHeader { out_path } => {
                let mut hdr = vec![0u8; 0x60];
                hdr[4..12].copy_from_slice(b"eGON.BT0");
                hdr[0x28] = 0x03;
                s.file_bytes
                    .insert(out_path.to_string_lossy().into_owned(), hdr);
                Ok(FelOutput {
                    stdout: Vec::new(),
                    stderr: Vec::new(),
                    timed_out: false,
                })
            }
            XfelCommand::ReadSpl { out_path, .. } => {
                let sha = if s.spl_readback_corrupt {
                    "0".repeat(64)
                } else {
                    PIN_SPL.sha256.as_str().to_owned()
                };
                s.file_hashes.insert(
                    out_path.to_string_lossy().into_owned(),
                    (sha, PIN_SPL.exact_len.unwrap()),
                );
                Ok(FelOutput {
                    stdout: Vec::new(),
                    stderr: Vec::new(),
                    timed_out: false,
                })
            }
            XfelCommand::ReadHandoff { out_path } => {
                let mut h = expected_handoff_record().to_vec();
                if s.handoff_corrupt {
                    h[36] = 0x20;
                }
                s.file_bytes
                    .insert(out_path.to_string_lossy().into_owned(), h);
                Ok(FelOutput {
                    stdout: Vec::new(),
                    stderr: Vec::new(),
                    timed_out: false,
                })
            }
            XfelCommand::ReadFit { out_path, .. } => {
                s.file_hashes.insert(
                    out_path.to_string_lossy().into_owned(),
                    (PIN_FIT.sha256.as_str().to_owned(), PIN_FIT.exact_len.unwrap()),
                );
                Ok(FelOutput {
                    stdout: Vec::new(),
                    stderr: Vec::new(),
                    timed_out: false,
                })
            }
            XfelCommand::ReadProper { out_path, .. } => {
                s.file_hashes.insert(
                    out_path.to_string_lossy().into_owned(),
                    (
                        PIN_PROPER.sha256.as_str().to_owned(),
                        PIN_PROPER.exact_len.unwrap(),
                    ),
                );
                Ok(FelOutput {
                    stdout: Vec::new(),
                    stderr: Vec::new(),
                    timed_out: false,
                })
            }
            XfelCommand::ExecProper => {
                s.mode = DeviceMode::Diag7;
                Ok(FelOutput {
                    stdout: Vec::new(),
                    stderr: Vec::new(),
                    timed_out: s.proper_exec_timeout,
                })
            }
            XfelCommand::WriteSpl { .. }
            | XfelCommand::ExecSpl
            | XfelCommand::WriteFit { .. }
            | XfelCommand::WriteProper { .. } => Ok(FelOutput {
                stdout: Vec::new(),
                stderr: Vec::new(),
                timed_out: false,
            }),
        }
    }
}

struct FakeStageSender(Rc<RefCell<SharedLog>>);
impl StageSender for FakeStageSender {
    fn send_stage_archive(
        &mut self,
        _archive_path: &Path,
        _iface_name: &str,
        _host: &dyn HostOps,
    ) -> Result<u64, TransportError> {
        let mut s = self.0.borrow_mut();
        s.events.push("stage_send".to_owned());
        if s.stage_send_panic {
            panic!("simulated panic during stage send");
        }
        if s.stage_send_fail {
            return Err(TransportError::Precondition(
                "enx0256851e0001 vanished".to_owned(),
            ));
        }
        Ok(PIN_STAGE_ARCHIVE.exact_len.unwrap())
    }
}

struct FakeHost(Rc<RefCell<SharedLog>>);
impl HostOps for FakeHost {
    fn read_sys_trimmed(&self, path: &Path) -> Result<String, TransportError> {
        let s = self.0.borrow();
        let p = path.to_string_lossy();
        if p == SYSFS_MEM_SLEEP {
            Ok("s2idle [deep]".to_owned())
        } else if p == SYSFS_AC_ONLINE {
            Ok("1".to_owned())
        } else if p == SYSFS_WAKEALARM {
            Ok(String::new())
        } else if p == PROC_BOOT_ID {
            if s.rtcwake_called {
                Ok(s.boot_id_after.clone())
            } else {
                Ok(s.boot_id_before.clone())
            }
        } else {
            Err(TransportError::Io(format!("unexpected sys path {p}")))
        }
    }

    fn lsusb_count(&self, vid_pid: &str) -> Result<usize, TransportError> {
        let s = self.0.borrow();
        let count = match (vid_pid, s.mode) {
            ("1d6b:0104", DeviceMode::StageN1Pre | DeviceMode::Diag7 | DeviceMode::StageN1Recovered) => 1,
            ("1f3a:efe8", DeviceMode::Fel) => 1,
            _ => 0,
        };
        Ok(count)
    }

    fn path_exists(&self, path: &Path) -> bool {
        let s = self.0.borrow();
        if path == Path::new(STAGE_N1_SERIAL_PATH) {
            matches!(s.mode, DeviceMode::StageN1Pre | DeviceMode::StageN1Recovered)
        } else {
            false
        }
    }

    fn find_serial_by_needle(
        &self,
        _dir: &Path,
        _needle: &str,
    ) -> Result<Vec<PathBuf>, TransportError> {
        let s = self.0.borrow();
        if s.mode == DeviceMode::Diag7 {
            Ok(vec![PathBuf::from(STAGE_N1_SERIAL_PATH)])
        } else {
            Ok(Vec::new())
        }
    }

    fn file_sha256_and_len(&self, path: &Path) -> Result<(String, u64), TransportError> {
        let s = self.0.borrow();
        s.file_hashes
            .get(path.to_string_lossy().as_ref())
            .cloned()
            .ok_or_else(|| TransportError::Io(format!("missing fake file {}", path.display())))
    }

    fn read_file(&self, path: &Path) -> Result<Vec<u8>, TransportError> {
        let s = self.0.borrow();
        s.file_bytes
            .get(path.to_string_lossy().as_ref())
            .cloned()
            .ok_or_else(|| TransportError::Io(format!("missing fake bytes {}", path.display())))
    }

    fn inspect_iface(&self, _iface: &str) -> Result<IfaceSnapshot, TransportError> {
        let s = self.0.borrow();
        let ipv4_output = match &s.iface_ipv4 {
            Some(cidr) => format!("    inet {cidr} scope global {NCM_IFACE}\n"),
            None => String::new(),
        };
        Ok(IfaceSnapshot {
            exists: s.iface_exists,
            is_up: s.iface_up,
            ipv4_output,
        })
    }

    fn iface_set_link_up(&mut self, iface: &str) -> Result<(), TransportError> {
        let mut s = self.0.borrow_mut();
        s.events.push(format!("iface_up:{iface}"));
        s.iface_up = true;
        Ok(())
    }

    fn iface_set_link_down(&mut self, iface: &str) -> Result<(), TransportError> {
        let mut s = self.0.borrow_mut();
        s.events.push(format!("iface_down:{iface}"));
        s.iface_up = false;
        Ok(())
    }

    fn iface_add_ipv4(&mut self, iface: &str, cidr: &str) -> Result<(), TransportError> {
        let mut s = self.0.borrow_mut();
        s.events.push(format!("iface_add:{iface}:{cidr}"));
        s.iface_ipv4 = Some(cidr.to_owned());
        Ok(())
    }

    fn iface_del_ipv4(&mut self, iface: &str, cidr: &str) -> Result<(), TransportError> {
        let mut s = self.0.borrow_mut();
        s.events.push(format!("iface_del:{iface}:{cidr}"));
        if !s.iface_sticky_ipv4 {
            s.iface_ipv4 = None;
        }
        Ok(())
    }

    fn iface_route_get(&self, ip: &str) -> Result<String, TransportError> {
        Ok(format!("{ip} dev {NCM_IFACE} src 10.42.0.1 uid 0\n"))
    }

    fn rtcwake_s3(&mut self, _rtc_dev: &str, _secs: u64) -> Result<String, TransportError> {
        let mut s = self.0.borrow_mut();
        s.events.push("rtcwake".to_owned());
        s.rtcwake_called = true;
        s.mode = DeviceMode::StageN1Recovered;
        Ok("rtcwake: wakeup from \"mem\" using /dev/rtc0\n".to_owned())
    }

    fn sleep(&self, _dur: Duration, _ignore_stop: bool) -> Result<(), TransportError> {
        Ok(())
    }

    fn now(&self) -> Instant {
        Instant::now()
    }

    fn unix_ms(&self) -> u64 {
        1_700_000_000_000
    }
}

fn run_with(shared: &Rc<RefCell<SharedLog>>, cfg: &RunConfig) -> v851se_bench::runner::RunOutcome {
    let mut serial = FakeSerial(Rc::clone(shared));
    let mut fel = FakeFel(Rc::clone(shared));
    let mut host = FakeHost(Rc::clone(shared));
    let mut sender = FakeStageSender(Rc::clone(shared));
    let mut transports = BenchTransports {
        serial: &mut serial,
        fel: &mut fel,
        host: &mut host,
        stage_sender: &mut sender,
    };
    execute_smoke(cfg, &mut transports)
}

#[test]
fn protocol_limits_and_closed_xfel_commands() {
    for cmd in DeviceCommand::ALL {
        let line = cmd.wire_line();
        assert!(line.len() <= DEVICE_LINE_MAX_BYTES, "too long: {line}");
        assert!(!line.contains("run B"), "phase B must never appear");
    }

    let xfel_variants = [
        XfelCommand::Version,
        XfelCommand::ReadSramHeader {
            out_path: Path::new("/tmp/s"),
        },
        XfelCommand::WriteSpl {
            src_path: Path::new("/tmp/s"),
        },
        XfelCommand::ReadSpl {
            len: 49152,
            out_path: Path::new("/tmp/s"),
        },
        XfelCommand::ExecSpl,
        XfelCommand::ReadHandoff {
            out_path: Path::new("/tmp/h"),
        },
        XfelCommand::WriteFit {
            src_path: Path::new("/tmp/f"),
        },
        XfelCommand::ReadFit {
            len: 7990660,
            out_path: Path::new("/tmp/f"),
        },
        XfelCommand::WriteProper {
            src_path: Path::new("/tmp/p"),
        },
        XfelCommand::ReadProper {
            len: 139192,
            out_path: Path::new("/tmp/p"),
        },
        XfelCommand::ExecProper,
    ];
    for c in xfel_variants {
        let args = c.display_summary();
        for forbidden in ["spinand", "spinor", "write32", "reset", "extra", "jtag", "sign"] {
            assert!(!args.contains(forbidden), "forbidden xfel token {forbidden} in {args}");
        }
    }
}

#[test]
fn handoff_and_header_and_parsers() {
    let h = expected_handoff_record();
    assert_eq!(sha256_hex(&h), PIN_HANDOFF_SHA256.as_str());
    assert!(validate_handoff_record(&h).is_ok());

    let mut toc0 = [0u8; 0x60];
    toc0[4..12].copy_from_slice(b"TOC0.GLH");
    assert!(validate_sram_header(&toc0).is_err());

    let mut bad_egon = [0u8; 0x60];
    bad_egon[4..12].copy_from_slice(b"eGON.BT0");
    bad_egon[0x28] = 99;
    assert!(validate_sram_header(&bad_egon).is_err());

    let mut good_egon = [0u8; 0x60];
    good_egon[4..12].copy_from_slice(b"eGON.BT0");
    good_egon[0x28] = 3;
    assert!(validate_sram_header(&good_egon).is_ok());

    let pre = parse_status_line(PRE_STATUS_OK.as_bytes()).unwrap();
    assert!(pre.is_stage_n1_preflight());
    assert!(!pre.is_diag7_booted());

    let post = parse_status_line(POST_STATUS_OK.as_bytes()).unwrap();
    assert!(post.is_diag7_booted());
    assert!(!post.is_stage_n1_recovered());

    let sh = parse_sh_response(b"HEARTBEAT uptime=\"1.0\"\r\nSH_BEGIN\r\nhello\r\n[TRUNCATED 256KiB]\r\n[TIMEOUT 30s]\r\nSH_END rc=137\r\n").unwrap();
    assert_eq!(sh.rc, 137);
    assert!(sh.truncated);
    assert!(sh.timed_out);
    assert_eq!(sh.body, "hello");
}

#[test]
fn phase_a_criteria_evaluator() {
    let ok = parse_sh_response(SAMPLE_PHASE_A_OK.as_bytes()).unwrap();
    let r = evaluate_phase_a(&ok);
    assert!(r.passed, "expected pass, got {:?}", r.failures);
    assert_eq!(r.smoke_rc, Some(143));
    assert_eq!(r.min_mem_kb, Some(38000));
    assert_eq!(r.max_vm_rss_kb, Some(15468));

    let bad_i2c = SAMPLE_PHASE_A_OK.replace("i2c_fds=0", "i2c_fds=1");
    assert!(!evaluate_phase_a(&parse_sh_response(bad_i2c.as_bytes()).unwrap()).passed);

    let bad_mem = SAMPLE_PHASE_A_OK.replace("mem_kb=38000", "mem_kb=12000");
    assert!(!evaluate_phase_a(&parse_sh_response(bad_mem.as_bytes()).unwrap()).passed);

    let bad_rc = SAMPLE_PHASE_A_OK.replace("SMOKE_RC=143", "SMOKE_RC=1");
    assert!(!evaluate_phase_a(&parse_sh_response(bad_rc.as_bytes()).unwrap()).passed);

    let bad_lib = SAMPLE_PHASE_A_OK.replace("libopus.so.0", "libother.so");
    assert!(!evaluate_phase_a(&parse_sh_response(bad_lib.as_bytes()).unwrap()).passed);

    // Library present only under `--- fds` (outside `--- maps(5s)`) must FAIL.
    let lib_in_fds_only = SAMPLE_PHASE_A_OK.replace(
        "4103f000-41062000 r--p 00000000 00:3f 4 /mnt/c2a/lib/libopus.so.0\n",
        "",
    ).replace(
        "i2c_fds=0\n",
        "--- fds\nlrwx 1 0 3 -> /mnt/c2a/lib/libopus.so.0\ni2c_fds=0\n",
    );
    assert!(!evaluate_phase_a(&parse_sh_response(lib_in_fds_only.as_bytes()).unwrap()).passed);

    // "Not Started" must NOT satisfy "Started".
    let not_started = SAMPLE_PHASE_A_OK.replace("] Started", "] Not Started");
    assert!(!evaluate_phase_a(&parse_sh_response(not_started.as_bytes()).unwrap()).passed);

    // "Started" present only in `--- app.log tail` (truncated head) must PASS.
    let started_in_tail = SAMPLE_PHASE_A_OK.replace("[0.060s INFO catplay_c2a] Started\n", "")
        .replace(
            "--- app.log tail\nStarted\n",
            "--- app.log tail\n[0.060s INFO catplay_c2a] Started\n",
        );
    let r_tail = evaluate_phase_a(&parse_sh_response(started_in_tail.as_bytes()).unwrap());
    assert!(r_tail.passed, "expected tail Started to pass, got {:?}", r_tail.failures);

    // Real ANSI-colored log lines from qemu-rev2.log must PASS.
    let ansi = SAMPLE_PHASE_A_OK
        .replace(
            "[0.027s INFO catplay_c2a] Calling start()",
            "\x1b[0m\x1b[32m[      0.027s INFO  catplay_c2a] Calling start()\x1b[0m",
        )
        .replace(
            "[0.060s INFO catplay_c2a::cp_output_manager] Gadget manager is disabled",
            "\x1b[0m\x1b[32m[      0.060s INFO  catplay_c2a::cp_output_manager] Gadget manager is disabled\x1b[0m",
        )
        .replace(
            "[0.060s INFO catplay_c2a] Started",
            "\x1b[0m\x1b[32m[      0.060s INFO  catplay_c2a] Started\x1b[0m",
        );
    let r_ansi = evaluate_phase_a(&parse_sh_response(ansi.as_bytes()).unwrap());
    assert!(r_ansi.passed, "expected ANSI log to pass, got {:?}", r_ansi.failures);

    // Low mem_start_kb must FAIL.
    let low_start = SAMPLE_PHASE_A_OK.replace("RUN mem_start_kb=40000", "RUN mem_start_kb=10000");
    assert!(!evaluate_phase_a(&parse_sh_response(low_start.as_bytes()).unwrap()).passed);
}

#[test]
fn utf8_tail_respects_char_boundaries() {
    let s = "a".repeat(999) + "é" + &"b".repeat(5);
    let tail = utf8_tail(&s, 1000);
    assert!(tail.len() <= 1000);
    assert!(tail.ends_with("bbbbb"));
    assert!(std::str::from_utf8(tail.as_bytes()).is_ok());

    let cjk = "漢".repeat(400); // 1200 bytes
    let cjk_tail = utf8_tail(&cjk, 1000);
    assert!(cjk_tail.len() <= 1000);
    assert_eq!(cjk_tail.len() % 3, 0);
}

#[test]
fn happy_path_verifies_order_ncm_cleanup_and_recovery() {
    let shared = new_shared_ok();
    let cfg = default_cfg("happy");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 0, "outcome={out:?}");
    assert!(out.recovery_verified);
    assert_eq!(out.step6_clean_ok, Some(true));
    assert_eq!(out.ncm_cleaned_ok, Some(true));
    assert!(!cfg.out_dir.join("recovery-required").exists());
    assert!(cfg.out_dir.join("recovery-verified.txt").exists());
    assert!(cfg.out_dir.join("step-5-phase-a.transcript").exists());
    assert!(cfg.out_dir.join("step-6-clean.transcript").exists());
    assert!(cfg.out_dir.join("step-7-recovery.log").exists());
    assert!(cfg.out_dir.join("events.jsonl").exists());

    let s = shared.borrow();
    assert!(s.iface_ipv4.is_none());
    let expected_xfel = vec![
        "version".to_owned(),
        format!("read 0x20000 0x60 {}", cfg.out_dir.join("sram-header.bin").display()),
        "write 0x28000 /fake/boot/spl.readback".to_owned(),
        format!("read 0x28000 0xc000 {}", cfg.out_dir.join("spl.readback").display()),
        "exec 0x28000".to_owned(),
        "version".to_owned(),
        format!("read 0x40f00000 0x60 {}", cfg.out_dir.join("handoff.bin").display()),
        "write 0x41000000 /fake/boot/fit.readback".to_owned(),
        format!("read 0x41000000 0x79ed84 {}", cfg.out_dir.join("fit.readback").display()),
        "write 0x42000000 /fake/boot/proper.readback".to_owned(),
        format!("read 0x42000000 0x21fb8 {}", cfg.out_dir.join("proper.readback").display()),
        "exec 0x42000000".to_owned(),
    ];
    assert_eq!(s.xfel_commands, expected_xfel, "xfel order/addr/len mismatch");
    let del_pos = s
        .events
        .iter()
        .position(|e| e == &format!("iface_del:{NCM_IFACE}:{NCM_HOST_ADDR_CIDR}"))
        .unwrap();
    let rtc_pos = s.events.iter().position(|e| e == "rtcwake").unwrap();
    assert!(del_pos < rtc_pos, "NCM addr must be removed before rtcwake");
}

#[test]
fn proper_exec_timeout_is_observe_only() {
    let shared = new_shared_ok();
    shared.borrow_mut().proper_exec_timeout = true;
    let cfg = default_cfg("exec-timeout");
    let out = run_with(&shared, &cfg);
    assert_eq!(out.exit_code(), 0);
    assert!(out.recovery_verified);
}

#[test]
fn preflight_hash_mismatch_does_not_leave_stage_n1() {
    let shared = new_shared_ok();
    shared
        .borrow_mut()
        .file_hashes
        .insert("/fake/boot/fit.readback".to_owned(), ("f".repeat(64), 7_990_660));
    let cfg = default_cfg("preflight-hash");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 1);
    assert!(!out.recovery_attempted);
    assert!(!shared.borrow().rtcwake_called);
    assert!(!shared.borrow().serial_commands.contains(&DeviceCommand::RebootFel));
}

#[test]
fn preflight_existing_ipv4_fails_closed() {
    let shared = new_shared_ok();
    shared.borrow_mut().iface_ipv4 = Some("10.42.0.99/24".to_owned());
    let cfg = default_cfg("preflight-ipv4");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 1);
    assert!(!out.recovery_attempted);
    assert!(!shared.borrow().rtcwake_called);
}

#[test]
fn spl_readback_mismatch_recovers_without_step6() {
    let shared = new_shared_ok();
    shared.borrow_mut().spl_readback_corrupt = true;
    let cfg = default_cfg("spl-mismatch");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 1);
    assert!(out.recovery_attempted);
    assert!(out.recovery_verified);
    assert!(out.step6_clean_ok.is_none());
    assert!(!shared.borrow().serial_commands.contains(&DeviceCommand::Step6Clean));
}

#[test]
fn handoff_mismatch_recovers_without_step6() {
    let shared = new_shared_ok();
    shared.borrow_mut().handoff_corrupt = true;
    let cfg = default_cfg("handoff-mismatch");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 1);
    assert!(out.recovery_verified);
    assert!(!shared.borrow().serial_commands.contains(&DeviceCommand::Step6Clean));
}

#[test]
fn mount_failure_skips_ncm_and_step6_and_recovers() {
    let shared = new_shared_ok();
    shared.borrow_mut().mount_fail = true;
    let cfg = default_cfg("mount-fail");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 1);
    assert!(out.recovery_verified);
    assert!(out.ncm_cleaned_ok.is_none());
    assert!(out.step6_clean_ok.is_none());
}

#[test]
fn stage_send_failure_cleans_ncm_and_restores_link_down_before_recovery() {
    let shared = new_shared_ok();
    {
        let mut s = shared.borrow_mut();
        s.iface_up = false;
        s.stage_send_fail = true;
    }
    let cfg = default_cfg("stage-send-fail");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 1);
    assert_eq!(out.ncm_cleaned_ok, Some(true));
    assert!(out.recovery_verified);
    let s = shared.borrow();
    assert!(!s.iface_up, "link must be restored down");
    assert!(s.iface_ipv4.is_none(), "ipv4 must be removed");
    let down_pos = s
        .events
        .iter()
        .position(|e| e == &format!("iface_down:{NCM_IFACE}"))
        .unwrap();
    let rtc_pos = s.events.iter().position(|e| e == "rtcwake").unwrap();
    assert!(down_pos < rtc_pos);
}

#[test]
fn step3_pin_mismatch_cleans_mnt_c2a_skips_step6_and_recovers() {
    let shared = new_shared_ok();
    shared.borrow_mut().pin_mismatch = true;
    let cfg = default_cfg("pin-mismatch");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 1);
    assert!(out.recovery_verified);
    assert_eq!(out.ncm_cleaned_ok, Some(true));
    let s = shared.borrow();
    assert!(s
        .serial_commands
        .contains(&DeviceCommand::Step3MismatchClean));
    assert!(!s.serial_commands.contains(&DeviceCommand::Step6Clean));
}

#[test]
fn gate_failure_runs_step6_ncm_cleanup_and_recovery() {
    let shared = new_shared_ok();
    shared.borrow_mut().gate_fail = true;
    let cfg = default_cfg("gate-fail");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 1);
    assert_eq!(out.step6_clean_ok, Some(true));
    assert_eq!(out.ncm_cleaned_ok, Some(true));
    assert!(out.recovery_verified);
}

#[test]
fn phase_a_early_exit_returns_2_and_recovers() {
    let shared = new_shared_ok();
    shared.borrow_mut().phase_a_override = Some(SAMPLE_PHASE_A_OK.replace("SMOKE_RC=143", "SMOKE_RC=1"));
    let cfg = default_cfg("phase-a-early-exit");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 2);
    assert!(!out.phase_a.unwrap().passed);
    assert_eq!(out.step6_clean_ok, Some(true));
    assert_eq!(out.ncm_cleaned_ok, Some(true));
    assert!(out.recovery_verified);
}

#[test]
fn panic_during_stage_send_still_cleans_ncm_and_recovers() {
    let shared = new_shared_ok();
    shared.borrow_mut().stage_send_panic = true;
    let cfg = default_cfg("panic");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 1);
    assert_eq!(out.ncm_cleaned_ok, Some(true));
    assert!(out.recovery_verified);
    assert!(shared.borrow().iface_ipv4.is_none());
    assert!(out.error.unwrap().message.contains("panicked"));
}

#[test]
fn interrupt_signal_during_gate_skips_step6_and_recovers() {
    let shared = new_shared_ok();
    shared.borrow_mut().gate_interrupted = true;
    let cfg = default_cfg("interrupt-gate");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 1);
    assert!(out.error.unwrap().interrupted);
    assert!(out.step6_clean_ok.is_none(), "must skip step 6 when serial desynced");
    assert!(!shared.borrow().serial_commands.contains(&DeviceCommand::Step6Clean));
    assert_eq!(out.ncm_cleaned_ok, Some(true));
    assert!(out.recovery_verified);
}

#[test]
fn interrupt_signal_during_phase_a_skips_step6_and_recovers() {
    let shared = new_shared_ok();
    shared.borrow_mut().phase_a_interrupted = true;
    let cfg = default_cfg("interrupt-phase-a");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 1);
    assert!(out.error.unwrap().interrupted);
    assert!(out.step6_clean_ok.is_none(), "must not let step 6 consume step 5 frame");
    assert!(!shared.borrow().serial_commands.contains(&DeviceCommand::Step6Clean));
    assert_eq!(out.ncm_cleaned_ok, Some(true));
    assert!(out.recovery_verified);
}

#[test]
fn malformed_sh_frame_skips_step6_and_recovers() {
    let shared = new_shared_ok();
    shared.borrow_mut().phase_a_truncated_frame = true;
    let cfg = default_cfg("malformed-sh");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), 1);
    assert!(out.step6_clean_ok.is_none());
    assert!(!shared.borrow().serial_commands.contains(&DeviceCommand::Step6Clean));
    assert_eq!(out.ncm_cleaned_ok, Some(true));
    assert!(out.recovery_verified);
}

#[test]
fn real_subprocess_timeout_kills_process_group() {
    let start = Instant::now();
    let out = run_command_bounded(
        Path::new("/bin/sh"),
        &[
            OsString::from("-c"),
            OsString::from("sleep 30 & pid=$!; echo $pid; wait"),
        ],
        Duration::from_millis(300),
        true,
    )
    .unwrap();
    assert!(out.timed_out, "expected timeout");
    assert!(
        start.elapsed() < Duration::from_secs(3),
        "timeout kill took too long: {:?}",
        start.elapsed()
    );
    let grandchild_str = String::from_utf8_lossy(&out.stdout).trim().to_owned();
    let grandchild_pid: i32 = grandchild_str.parse().unwrap();
    // Wait briefly for kernel process teardown after SIGKILL.
    std::thread::sleep(Duration::from_millis(100));
    let alive = unsafe { libc::kill(grandchild_pid, 0) } == 0;
    assert!(!alive, "grandchild pid {grandchild_pid} survived process-group kill");
}

#[test]
fn real_subprocess_discards_output_past_capture_cap() {
    let out = run_command_bounded(
        Path::new("/bin/sh"),
        &[
            OsString::from("-c"),
            OsString::from("head -c 350000 /dev/zero | tr '\\0' 'A'"),
        ],
        Duration::from_secs(5),
        true,
    )
    .unwrap();
    assert!(!out.timed_out, "child must not deadlock on full pipe");
    assert_eq!(out.stdout.len(), 256 * 1024);
}

#[test]
fn real_stage_sender_waits_for_peer_eof_and_times_out() {
    let tmp_dir = unique_out_dir("tcp-stage");
    std::fs::create_dir_all(&tmp_dir).unwrap();
    let payload_path = tmp_dir.join("payload.bin");
    let payload = vec![0x5au8; 40_000];
    std::fs::write(&payload_path, &payload).unwrap();
    let shared = new_shared_ok();
    let host = FakeHost(shared);

    // (a) Peer reads all bytes and closes cleanly -> returns exact byte count.
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = listener.local_addr().unwrap();
    let handle = std::thread::spawn(move || {
        let (mut sock, _) = listener.accept().unwrap();
        let mut received = Vec::new();
        sock.read_to_end(&mut received).unwrap();
        std::thread::sleep(Duration::from_millis(80));
        received
    });
    let sent = send_stage_archive_to(
        addr,
        &payload_path,
        NCM_IFACE,
        &host,
        Duration::from_secs(2),
        Duration::from_secs(5),
        Duration::from_secs(2),
    )
    .unwrap();
    let received = handle.join().unwrap();
    assert_eq!(sent, payload.len() as u64);
    assert_eq!(received, payload);

    // (b) Peer reads all bytes but never closes -> returns Timeout.
    let listener2 = TcpListener::bind("127.0.0.1:0").unwrap();
    let addr2 = listener2.local_addr().unwrap();
    let (done_tx, done_rx) = std::sync::mpsc::channel();
    let handle2 = std::thread::spawn(move || {
        let (mut sock, _) = listener2.accept().unwrap();
        let mut sink = Vec::new();
        let _ = sock.read_to_end(&mut sink);
        let _ = done_rx.recv_timeout(Duration::from_secs(2));
        drop(sock);
    });
    let err = send_stage_archive_to(
        addr2,
        &payload_path,
        NCM_IFACE,
        &host,
        Duration::from_secs(2),
        Duration::from_secs(5),
        Duration::from_millis(300),
    )
    .unwrap_err();
    let _ = done_tx.send(());
    handle2.join().unwrap();
    assert!(matches!(err, TransportError::Timeout(_)), "expected Timeout, got {err:?}");
}

#[test]
fn recovery_failure_zero_nand_1_returns_90_and_keeps_marker() {
    let shared = new_shared_ok();
    shared.borrow_mut().recovery_bad_zero_nand = true;
    let cfg = default_cfg("rec-bad-nand");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), EXIT_RECOVERY_FAILED);
    assert!(out.recovery_attempted);
    assert!(!out.recovery_verified);
    assert!(cfg.out_dir.join("recovery-required").exists());
}

#[test]
fn recovery_failure_boot_id_change_returns_90() {
    let shared = new_shared_ok();
    shared.borrow_mut().boot_id_after = "different-boot-id".to_owned();
    let cfg = default_cfg("rec-boot-id");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), EXIT_RECOVERY_FAILED);
    assert!(!out.recovery_verified);
    assert!(cfg.out_dir.join("recovery-required").exists());
}

#[test]
fn recovery_failure_sticky_ncm_ipv4_returns_90() {
    let shared = new_shared_ok();
    shared.borrow_mut().iface_sticky_ipv4 = true;
    let cfg = default_cfg("rec-sticky-ip");
    let out = run_with(&shared, &cfg);

    assert_eq!(out.exit_code(), EXIT_RECOVERY_FAILED);
    assert_eq!(out.ncm_cleaned_ok, Some(false));
    assert!(!out.recovery_verified);
    assert!(cfg.out_dir.join("recovery-required").exists());
}

#[test]
fn dry_run_lists_pins_commands_and_disables_phase_b() {
    let cfg = default_cfg("dry-run");
    let text = format_dry_run(&cfg);
    assert!(text.contains(PIN_SPL.sha256.as_str()));
    assert!(text.contains(PIN_PROPER.sha256.as_str()));
    assert!(text.contains(PIN_FIT.sha256.as_str()));
    assert!(text.contains(PIN_STAGE_ARCHIVE.sha256.as_str()));
    assert!(text.contains("phase_b_supported: false"));
    assert!(text.contains("rtcwake -m mem -s 40 -d /dev/rtc0"));
    assert!(text.contains(NCM_HOST_ADDR_CIDR));
    assert!(!text.contains("run B"));
}
