#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::cell::RefCell;
use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::rc::Rc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

use v851se_bench::pins::{
    DeviceCommand, NCM_DEVICE_IP, NCM_HOST_ADDR_CIDR, NCM_IFACE, STAGE_N1_SERIAL_PATH,
};
use v851se_bench::transport::{
    HostOps, IfaceSnapshot, LineRequest, SerialExchange, SerialRequest, SerialTransport,
    StageSender, TransportError,
};
use v851se_bench::userspace::{
    execute_userspace, format_dry_run, GateSnapshot, ProofReport, SampleReport, UserCommand,
    UserspaceConfig, UserspaceTransports, CATPLAY_PIN_COMMIT, DEADMAN_SCRIPT_BODY,
    EXPECTED_CONFIG_SHA256, EXPECTED_KERNEL_RELEASE, OVERLAY_FILES, PID_RESOLVE_SHELL,
    RECEIVER_STATUS_TAIL, ROOTFS_ARCHIVE_SHA256, ROOTFS_ARCHIVE_SIZE, TRUST_MODEL_NOTICE,
    VERIFY_FILES_A, VERIFY_FILES_B, VERIFY_FILES_C, VERIFY_OVERLAY_FILES_A,
    VERIFY_OVERLAY_FILES_B,
};

static COUNTER: AtomicU64 = AtomicU64::new(0);

fn unique_out_dir(name: &str) -> PathBuf {
    let id = COUNTER.fetch_add(1, Ordering::SeqCst);
    std::env::temp_dir().join(format!(
        "v851se-userspace-test-{}-{name}-{id}",
        std::process::id()
    ))
}

const PRE_STATUS_OK: &str = "STATUS udc=musb-hdrc.2.auto udc_state=configured ncm=1 zero_nand=0 uptime=\"115.78 111.59\" version=\"Linux version 7.2.13-c2a (oe-user@oe-host) (clang version 22.1.3, LLD 22.1.3) #1 Mon Oct 26 15:01:14 UTC 2026\"\n";
const BAD_STATUS: &str = "STATUS udc=musb-hdrc.2.auto udc_state=not attached ncm=1 zero_nand=1 uptime=\"2.00 1.00\" version=\"Linux version 7.2.13-c2a (bad)\"\n";
const GOOD_LOG: &str = "Booting!!\n[0.027s INFO catplay_c2a] Calling start()\n[0.060s INFO catplay_c2a::cp_output_manager] Gadget manager is disabled\n[0.061s INFO catplay_c2a] Started\n";

struct FakeDevice {
    gate_calls: usize,
    mount_mounted: bool,
    virtual_mounted: bool,
    chroot_alive: bool,
    receivers_alive: bool,
    deadman_armed: bool,
    sample_index: usize,
    status_calls: usize,

    // configurable outcomes
    bad_gate_before: bool,
    gate_after_bad: bool,
    mount_fail: bool,
    receiver_fail: bool,
    overlay_receiver_fail: bool,
    verify_fail: bool,
    config_verify_bad: bool,
    overlay_verify_fail: bool,
    preapp_mem_kb: u64,
    init_rc: i32,
    app_exits_after: Option<usize>,
    sample_mem_kb: u64,
    log_text: String,
    proof_i2c: u64,
    cleanup_unmount_bad: bool,
    unmount_transient_fail: usize,
    process_kill_fail: bool,
    status_after_bad: bool,
}

impl FakeDevice {
    fn new() -> Self {
        Self {
            gate_calls: 0,
            mount_mounted: false,
            virtual_mounted: false,
            chroot_alive: false,
            receivers_alive: false,
            deadman_armed: false,
            sample_index: 0,
            status_calls: 0,
            bad_gate_before: false,
            gate_after_bad: false,
            mount_fail: false,
            receiver_fail: false,
            overlay_receiver_fail: false,
            verify_fail: false,
            config_verify_bad: false,
            overlay_verify_fail: false,
            preapp_mem_kb: 32_000,
            init_rc: 0,
            app_exits_after: None,
            sample_mem_kb: 31_000,
            log_text: GOOD_LOG.to_owned(),
            proof_i2c: 0,
            cleanup_unmount_bad: false,
            unmount_transient_fail: 0,
            process_kill_fail: false,
            status_after_bad: false,
        }
    }

    fn gate_body(&mut self) -> String {
        let is_after = self.gate_calls >= 1;
        self.gate_calls += 1;
        let gadgets = if (self.bad_gate_before && !is_after) || (self.gate_after_bad && is_after) {
            "ncm_gadget,"
        } else {
            "catplay_diag,"
        };
        let root_mounts = if self.mount_mounted || self.virtual_mounted {
            1
        } else {
            0
        };
        let config = if self.bad_gate_before && !is_after {
            "0000000000000000000000000000000000000000000000000000000000000000"
        } else {
            EXPECTED_CONFIG_SHA256
        };
        format!(
            "SH_BEGIN\nUS_GATE_BEGIN\nUNAME={EXPECTED_KERNEL_RELEASE}\nCMDLINE=rdinit=/init console=ttyGS0,115200\nCOMPAT=catplay,v851se-yunlian;allwinner,v851se;allwinner,sun8i-v853\nMEMAVAIL=42000\nCFG={config}\nGADGETS={gadgets}\nUDC=configured\nROLE=device\nNETS=lo,usb0,\nI2C=i2c-0,i2c-3,\nSDIO=\nBT=\nROOTMOUNTS={root_mounts}\nUS_GATE_END\nSH_END rc=0\n"
        )
    }

    fn handle_line(&mut self, cmd: UserCommand) -> Result<String, TransportError> {
        Ok(match cmd {
            UserCommand::Gate => self.gate_body(),
            UserCommand::ArmDeadman => {
                self.deadman_armed = true;
                "SH_BEGIN\nDEADMAN_ARMED\nSH_END rc=0\n".to_owned()
            }
            UserCommand::RenewDeadman => {
                "SH_BEGIN\nDEADMAN_RENEWED\nSH_END rc=0\n".to_owned()
            }
            UserCommand::DisarmDeadman => {
                self.deadman_armed = false;
                "SH_BEGIN\nDEADMAN_CANCELLED\nSH_END rc=0\n".to_owned()
            }
            UserCommand::MountRootfs => {
                if self.mount_fail {
                    "SH_BEGIN\nSH_END rc=1\n".to_owned()
                } else {
                    self.mount_mounted = true;
                    "SH_BEGIN\nMOUNT_OK\nSH_END rc=0\n".to_owned()
                }
            }
            UserCommand::StartReceiver => {
                self.receivers_alive = true;
                "SH_BEGIN\nRECV_STARTED\nSH_END rc=0\n".to_owned()
            }
            UserCommand::WaitReceiver => {
                if self.receiver_fail {
                    "SH_BEGIN\nRECV_TIMEOUT\nSH_END rc=1\n".to_owned()
                } else {
                    self.receivers_alive = false;
                    "SH_BEGIN\nRECV_NC=0 RECV_GZ=0 RECV_TAR=0\nRECV_DONE=0\nSH_END rc=0\n".to_owned()
                }
            }
            UserCommand::VerifyRootfsA => {
                if self.verify_fail {
                    "SH_BEGIN\nSH_END rc=1\n".to_owned()
                } else {
                    "SH_BEGIN\nROOTFS_A_OK\nSH_END rc=0\n".to_owned()
                }
            }
            UserCommand::VerifyRootfsB => {
                if self.verify_fail {
                    "SH_BEGIN\nSH_END rc=1\n".to_owned()
                } else {
                    "SH_BEGIN\nROOTFS_B_OK\nSH_END rc=0\n".to_owned()
                }
            }
            UserCommand::VerifyRootfsC => {
                if self.verify_fail {
                    "SH_BEGIN\nSH_END rc=1\n".to_owned()
                } else {
                    "SH_BEGIN\nROOTFS_C_OK\nSH_END rc=0\n".to_owned()
                }
            }
            UserCommand::StartOverlayReceiver => {
                self.receivers_alive = true;
                "SH_BEGIN\nOV_STARTED\nSH_END rc=0\n".to_owned()
            }
            UserCommand::WaitOverlayReceiver => {
                if self.receiver_fail || self.overlay_receiver_fail {
                    "SH_BEGIN\nOV_DONE=1\nSH_END rc=0\n".to_owned()
                } else {
                    self.receivers_alive = false;
                    "SH_BEGIN\nOV_DONE=0\nSH_END rc=0\n".to_owned()
                }
            }
            UserCommand::VerifyOverlayA => {
                if self.verify_fail || self.overlay_verify_fail {
                    "SH_BEGIN\nSH_END rc=1\n".to_owned()
                } else {
                    "SH_BEGIN\nOVERLAY_A_OK\nSH_END rc=0\n".to_owned()
                }
            }
            UserCommand::VerifyOverlayB => {
                if self.verify_fail || self.overlay_verify_fail {
                    "SH_BEGIN\nSH_END rc=1\n".to_owned()
                } else {
                    "SH_BEGIN\nOVERLAY_B_OK\nSH_END rc=0\n".to_owned()
                }
            }
            UserCommand::SetupVirtual => {
                self.virtual_mounted = true;
                "SH_BEGIN\nVIRTUAL_OK\nSH_END rc=0\n".to_owned()
            }
            UserCommand::MknodDevices => "SH_BEGIN\nDEV_OK\nSH_END rc=0\n".to_owned(),
            UserCommand::WriteConfig => "SH_BEGIN\nCONFIG_OK\nSH_END rc=0\n".to_owned(),
            UserCommand::VerifyConfig => {
                if self.config_verify_bad {
                    "SH_BEGIN\nSH_END rc=1\n".to_owned()
                } else {
                    "SH_BEGIN\nCONFIG_VERIFIED\nSH_END rc=0\n".to_owned()
                }
            }
            UserCommand::ChrootProbe => {
                format!("SH_BEGIN\n{EXPECTED_KERNEL_RELEASE}\nCHROOT_OK\nSH_END rc=0\n")
            }
            UserCommand::PreAppMem => format!(
                "SH_BEGIN\nMEMAVAIL={}\nGADGETS=catplay_diag,\nUDC=configured\nPREAPP_DONE\nSH_END rc=0\n",
                self.preapp_mem_kb
            ),
            UserCommand::StartCatplay => {
                self.chroot_alive = self.init_rc == 0;
                format!(
                    "SH_BEGIN\nStarting catplay: .\nINIT_RC={}\nSTART_DONE\nSH_END rc=0\n",
                    self.init_rc
                )
            }
            UserCommand::SampleCatplay => {
                let idx = self.sample_index;
                self.sample_index += 1;
                let alive = match self.app_exits_after {
                    Some(exit_at) => idx < exit_at,
                    None => self.chroot_alive,
                };
                self.chroot_alive = alive;
                let pid = if alive { "123" } else { "" };
                let status = if alive {
                    "State: S (sleeping) VmHWM: 4492 kB VmRSS: 4492 kB Threads: 2 "
                } else {
                    ""
                };
                format!(
                    "SH_BEGIN\nWRAPPER=456\nPID={pid}\n{status}\nMEMAVAIL={}\nLOG_BYTES={}\nALIVE={}\nSAMPLE_DONE\nSH_END rc=0\n",
                    self.sample_mem_kb,
                    self.log_text.len(),
                    if alive { "yes" } else { "no" }
                )
            }
            UserCommand::ProofCatplay => {
                format!(
                    "SH_BEGIN\nWRAPPER=456\nPID=123\n00400000-0047c000 r--p 00000000 00:3f 1 /usr/bin/catplay_c2a\n00480000-00500000 r--p 00000000 00:3f 2 /usr/lib/libc.so\n00500000-00520000 r--p 00000000 00:3f 3 /usr/lib/libdbus-1.so.3\n00530000-00550000 r--p 00000000 00:3f 4 /usr/lib/libunwind.so.1\nI2C_FDS={}\nPROOF_DONE\nSH_END rc=0\n",
                    self.proof_i2c
                )
            }
            UserCommand::ReadLog => format!(
                "SH_BEGIN\n{}\nLOG_DONE\nSH_END rc=0\n",
                self.log_text.trim_end_matches('\n')
            ),
            UserCommand::StopCatplay => {
                self.chroot_alive = false;
                "SH_BEGIN\nSTOP_DONE\nSH_END rc=0\n".to_owned()
            }
            UserCommand::KillReceivers => {
                if !self.process_kill_fail {
                    self.receivers_alive = false;
                }
                "SH_BEGIN\nKILL_RECEIVERS_DONE\nSH_END rc=0\n".to_owned()
            }
            UserCommand::KillChroot => {
                if !self.process_kill_fail {
                    self.chroot_alive = false;
                }
                "SH_BEGIN\nKILL_CHROOT_DONE\nSH_END rc=0\n".to_owned()
            }
            UserCommand::CheckChrootGone => {
                if self.chroot_alive {
                    "SH_BEGIN\nALIVE=123\nCHROOT_GONE_CHECK\nSH_END rc=0\n".to_owned()
                } else {
                    "SH_BEGIN\nCHROOT_GONE_CHECK\nSH_END rc=0\n".to_owned()
                }
            }
            UserCommand::CheckProcessesGone => {
                let mut body = String::from("SH_BEGIN\n");
                if self.chroot_alive {
                    body.push_str("CHROOT_ALIVE= 123\n");
                }
                if self.receivers_alive {
                    body.push_str("RECV_ALIVE= 789\n");
                }
                if !self.chroot_alive && !self.receivers_alive {
                    body.push_str("PROCS_GONE\n");
                }
                body.push_str("PROCS_CHECK_DONE\nSH_END rc=0\n");
                body
            }
            UserCommand::UnmountRootfs => {
                if self.cleanup_unmount_bad {
                    "SH_BEGIN\nMOUNT_REMAINS\nSH_END rc=0\n".to_owned()
                } else if self.unmount_transient_fail > 0 {
                    self.unmount_transient_fail -= 1;
                    "SH_BEGIN\nMOUNT_REMAINS\nSH_END rc=0\n".to_owned()
                } else {
                    self.mount_mounted = false;
                    self.virtual_mounted = false;
                    "SH_BEGIN\nCLEAN_MOUNT_GONE\nSH_END rc=0\n".to_owned()
                }
            }
        })
    }
}

#[derive(Default)]
struct HostState {
    iface_exists: bool,
    iface_up: bool,
    iface_ipv4: bool,
    sticky_ipv4: bool,
    overlay_preflight_bad: bool,
    rtcwake_called: bool,
    sleep_calls: usize,
    unix_ms: u64,
}

struct FakeHost(Rc<RefCell<HostState>>);

impl HostOps for FakeHost {
    fn read_sys_trimmed(&self, _path: &Path) -> Result<String, TransportError> {
        Ok(String::new())
    }

    fn lsusb_count(&self, vid_pid: &str) -> Result<usize, TransportError> {
        Ok(match vid_pid {
            "1d6b:0104" => 1,
            "1f3a:efe8" => 0,
            _ => 0,
        })
    }

    fn path_exists(&self, _path: &Path) -> bool {
        true
    }

    fn find_serial_by_needle(
        &self,
        _dir: &Path,
        _needle: &str,
    ) -> Result<Vec<PathBuf>, TransportError> {
        Ok(vec![PathBuf::from(STAGE_N1_SERIAL_PATH)])
    }

    fn file_sha256_and_len(&self, path: &Path) -> Result<(String, u64), TransportError> {
        let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
        if let Some(file) = OVERLAY_FILES.iter().find(|f| f.name == name) {
            if self.0.borrow().overlay_preflight_bad {
                return Ok((format!("{:0>64}", "bad"), file.size));
            }
            return Ok((file.sha256.to_owned(), file.size));
        }
        Ok((ROOTFS_ARCHIVE_SHA256.to_owned(), ROOTFS_ARCHIVE_SIZE))
    }

    fn read_file(&self, _path: &Path) -> Result<Vec<u8>, TransportError> {
        Ok(Vec::new())
    }

    fn inspect_iface(&self, iface: &str) -> Result<IfaceSnapshot, TransportError> {
        let s = self.0.borrow();
        if iface != NCM_IFACE || !s.iface_exists {
            return Ok(IfaceSnapshot {
                exists: false,
                is_up: false,
                ipv4_output: String::new(),
            });
        }
        Ok(IfaceSnapshot {
            exists: true,
            is_up: s.iface_up,
            ipv4_output: if s.iface_ipv4 {
                format!("inet 10.42.0.1/24 scope global {iface}\n")
            } else {
                String::new()
            },
        })
    }

    fn iface_set_link_up(&mut self, iface: &str) -> Result<(), TransportError> {
        assert_eq!(iface, NCM_IFACE);
        self.0.borrow_mut().iface_up = true;
        Ok(())
    }

    fn iface_set_link_down(&mut self, iface: &str) -> Result<(), TransportError> {
        assert_eq!(iface, NCM_IFACE);
        self.0.borrow_mut().iface_up = false;
        Ok(())
    }

    fn iface_add_ipv4(&mut self, iface: &str, cidr: &str) -> Result<(), TransportError> {
        assert_eq!(iface, NCM_IFACE);
        assert_eq!(cidr, NCM_HOST_ADDR_CIDR);
        self.0.borrow_mut().iface_ipv4 = true;
        Ok(())
    }

    fn iface_del_ipv4(&mut self, iface: &str, cidr: &str) -> Result<(), TransportError> {
        assert_eq!(iface, NCM_IFACE);
        assert_eq!(cidr, NCM_HOST_ADDR_CIDR);
        let mut s = self.0.borrow_mut();
        if !s.sticky_ipv4 {
            s.iface_ipv4 = false;
        }
        Ok(())
    }

    fn iface_route_get(&self, ip: &str) -> Result<String, TransportError> {
        assert_eq!(ip, NCM_DEVICE_IP);
        Ok(format!("{NCM_DEVICE_IP} dev {NCM_IFACE} src 10.42.0.1\n"))
    }

    fn rtcwake_s3(&mut self, _rtc_dev: &str, _secs: u64) -> Result<String, TransportError> {
        self.0.borrow_mut().rtcwake_called = true;
        Err(TransportError::Precondition(
            "rtcwake must never run in userspace-on-Stage-N1 mode".to_owned(),
        ))
    }

    fn sleep(&self, _dur: Duration, _ignore_stop: bool) -> Result<(), TransportError> {
        self.0.borrow_mut().sleep_calls += 1;
        Ok(())
    }

    fn now(&self) -> Instant {
        Instant::now()
    }

    fn unix_ms(&self) -> u64 {
        let mut s = self.0.borrow_mut();
        s.unix_ms += 1;
        s.unix_ms
    }
}

struct FakeSerial {
    device: Rc<RefCell<FakeDevice>>,
    commands: Rc<RefCell<Vec<String>>>,
    forbidden_serial: Rc<RefCell<Vec<String>>>,
}

impl SerialTransport for FakeSerial {
    fn send_command(&mut self, req: SerialRequest<'_>) -> Result<SerialExchange, TransportError> {
        if req.cmd != DeviceCommand::Status {
            self.forbidden_serial
                .borrow_mut()
                .push(format!("{:?}", req.cmd));
            return Err(TransportError::Precondition(
                "unexpected non-STATUS command".to_owned(),
            ));
        }
        let mut d = self.device.borrow_mut();
        d.status_calls += 1;
        let raw = if d.status_calls == 1 || !d.status_after_bad {
            PRE_STATUS_OK
        } else {
            BAD_STATUS
        };
        self.commands
            .borrow_mut()
            .push(format!("command:{:?}", req.cmd));
        Ok(SerialExchange {
            raw: raw.as_bytes().to_vec(),
        })
    }

    fn send_line(&mut self, req: LineRequest<'_>) -> Result<SerialExchange, TransportError> {
        let found = UserCommand::ALL
            .iter()
            .copied()
            .find(|c| c.wire_line() == req.line);
        let Some(cmd) = found else {
            self.forbidden_serial.borrow_mut().push(req.line.to_owned());
            return Err(TransportError::Precondition(
                "unrecognized device line".to_owned(),
            ));
        };
        self.commands
            .borrow_mut()
            .push(format!("line:{}", cmd.label()));
        let body = self.device.borrow_mut().handle_line(cmd)?;
        Ok(SerialExchange {
            raw: body.into_bytes(),
        })
    }
}

struct FakeStageSender {
    fail: bool,
    calls: Rc<RefCell<Vec<PathBuf>>>,
}

impl StageSender for FakeStageSender {
    fn send_stage_archive(
        &mut self,
        archive_path: &Path,
        _iface_name: &str,
        _host: &dyn HostOps,
    ) -> Result<u64, TransportError> {
        self.calls.borrow_mut().push(archive_path.to_path_buf());
        if self.fail {
            return Err(TransportError::Io("fake stage send failure".to_owned()));
        }
        let name = archive_path
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("");
        if let Some(file) = OVERLAY_FILES.iter().find(|f| f.name == name) {
            Ok(file.size)
        } else {
            Ok(ROOTFS_ARCHIVE_SIZE)
        }
    }
}

struct Harness {
    device: Rc<RefCell<FakeDevice>>,
    host_state: Rc<RefCell<HostState>>,
    commands: Rc<RefCell<Vec<String>>>,
    forbidden_serial: Rc<RefCell<Vec<String>>>,
    stage_calls: Rc<RefCell<Vec<PathBuf>>>,
}

impl Harness {
    fn new(device: FakeDevice) -> Self {
        Self {
            device: Rc::new(RefCell::new(device)),
            host_state: Rc::new(RefCell::new(HostState {
                iface_exists: true,
                iface_up: true,
                iface_ipv4: false,
                sticky_ipv4: false,
                overlay_preflight_bad: false,
                rtcwake_called: false,
                sleep_calls: 0,
                unix_ms: 0,
            })),
            commands: Rc::new(RefCell::new(Vec::new())),
            forbidden_serial: Rc::new(RefCell::new(Vec::new())),
            stage_calls: Rc::new(RefCell::new(Vec::new())),
        }
    }

    fn run(&self, name: &str, window_secs: u64) -> v851se_bench::userspace::UserspaceOutcome {
        let cfg = UserspaceConfig {
            rootfs_archive: PathBuf::from("/fake/rootfs.tar.gz"),
            overlay_dir: None,
            out_dir: unique_out_dir(name),
            window_secs,
        };
        let mut serial = FakeSerial {
            device: Rc::clone(&self.device),
            commands: Rc::clone(&self.commands),
            forbidden_serial: Rc::clone(&self.forbidden_serial),
        };
        let mut host = FakeHost(Rc::clone(&self.host_state));
        let mut stage_sender = FakeStageSender {
            fail: false,
            calls: Rc::clone(&self.stage_calls),
        };
        let mut transports = UserspaceTransports {
            serial: &mut serial,
            host: &mut host,
            stage_sender: &mut stage_sender,
        };
        execute_userspace(&cfg, &mut transports)
    }
}

#[test]
fn happy_path_runs_safe_chroot_userspace_and_cleans_up() {
    let h = Harness::new(FakeDevice::new());
    let outcome = h.run("happy", 5);
    assert_eq!(outcome.exit_code(), 0, "{outcome:?}");
    let report = outcome.report.as_ref().expect("report");
    assert!(report.passed, "failures={:?}", report.failures);
    assert_eq!(report.init_rc, Some(0));
    assert!(report.app_alive_full_window);
    assert_eq!(report.killed, "none");
    assert_eq!(report.preapp_mem_kb, Some(32_000));
    assert!(report.failures.is_empty());
    assert!(outcome.cleanup_attempted);
    assert!(outcome.cleanup_verified, "{:?}", outcome.cleanup_error);
    assert_eq!(outcome.ncm_cleaned_ok, Some(true));
    assert_eq!(outcome.status_unchanged, Some(true));
    assert!(outcome.gate_before.is_some());
    assert!(outcome.gate_after.is_some());
    assert!(h.forbidden_serial.borrow().is_empty());
    assert!(!h.host_state.borrow().rtcwake_called);
    assert!(!h.host_state.borrow().iface_ipv4);
    let sent = h.stage_calls.borrow();
    assert_eq!(sent.len(), 1 + OVERLAY_FILES.len());
    assert_eq!(sent[0], PathBuf::from("/fake/rootfs.tar.gz"));
    for (sent_path, expected) in sent[1..].iter().zip(OVERLAY_FILES) {
        assert_eq!(
            sent_path.file_name().and_then(|n| n.to_str()),
            Some(expected.name)
        );
    }
    drop(sent);

    let commands = h.commands.borrow();
    let order: Vec<&str> = commands.iter().map(String::as_str).collect();
    let first_gate = order.iter().position(|c| *c == "line:gate").unwrap();
    let mount = order
        .iter()
        .position(|c| *c == "line:mount-rootfs")
        .unwrap();
    let base_verify = order
        .iter()
        .position(|c| *c == "line:verify-rootfs-b")
        .unwrap();
    let overlay_start = order
        .iter()
        .position(|c| *c == "line:start-overlay-receiver")
        .unwrap();
    let overlay_wait = order
        .iter()
        .position(|c| *c == "line:wait-overlay-receiver")
        .unwrap();
    let overlay_verify = order
        .iter()
        .position(|c| *c == "line:verify-overlay-b")
        .unwrap();
    let setup_virtual = order
        .iter()
        .position(|c| *c == "line:setup-virtual")
        .unwrap();
    let start_app = order
        .iter()
        .position(|c| *c == "line:start-catplay")
        .unwrap();
    let stop_app = order
        .iter()
        .position(|c| *c == "line:stop-catplay")
        .unwrap();
    let last_gate = order.iter().rposition(|c| *c == "line:gate").unwrap();
    let last_unmount = order
        .iter()
        .rposition(|c| *c == "line:unmount-rootfs")
        .unwrap();
    assert!(
        first_gate < mount
            && mount < base_verify
            && base_verify < overlay_start
            && overlay_start < overlay_wait
            && overlay_wait < overlay_verify
            && overlay_verify < setup_virtual
            && setup_virtual < start_app
            && start_app < stop_app
    );
    assert!(stop_app < last_unmount && last_unmount < last_gate);
    // Safety: no forbidden image services or gadget writes appear in any line.
    let lines: HashSet<String> = UserCommand::ALL
        .iter()
        .map(|c| c.wire_line().to_owned())
        .collect();
    assert_eq!(lines.len(), UserCommand::ALL.len());
}

#[test]
fn gate_mismatch_fails_without_mounting_or_touching_ncm() {
    let mut d = FakeDevice::new();
    d.bad_gate_before = true;
    let h = Harness::new(d);
    let outcome = h.run("gate-bad", 5);
    assert_eq!(outcome.exit_code(), 1);
    assert!(outcome.error.is_some());
    assert!(!outcome.cleanup_attempted);
    assert!(h.stage_calls.borrow().is_empty());
    assert!(!h.host_state.borrow().iface_ipv4);
    assert!(!h.device.borrow().mount_mounted);
    let commands = h.commands.borrow();
    assert!(!commands.iter().any(|c| c == "line:mount-rootfs"));
}

#[test]
fn mount_failure_still_runs_cleanup_gate_and_status() {
    let mut d = FakeDevice::new();
    d.mount_fail = true;
    let h = Harness::new(d);
    let outcome = h.run("mount-fail", 5);
    assert_eq!(outcome.exit_code(), 1);
    assert!(outcome.error.is_some());
    assert!(outcome.cleanup_attempted);
    assert!(outcome.cleanup_verified, "{:?}", outcome.cleanup_error);
    assert_eq!(outcome.status_unchanged, Some(true));
    let commands = h.commands.borrow();
    assert!(commands.iter().any(|c| c == "line:unmount-rootfs"));
    assert_eq!(commands.iter().filter(|c| *c == "line:gate").count(), 2);
    assert!(h.stage_calls.borrow().is_empty());
}

#[test]
fn receiver_failure_fails_before_chroot_setup_and_cleans_up() {
    let mut d = FakeDevice::new();
    d.receiver_fail = true;
    let h = Harness::new(d);
    let outcome = h.run("receiver-fail", 5);
    assert_eq!(outcome.exit_code(), 1);
    assert!(outcome.cleanup_verified, "{:?}", outcome.cleanup_error);
    let commands = h.commands.borrow();
    assert!(!commands.iter().any(|c| c == "line:setup-virtual"));
    assert!(!commands.iter().any(|c| c == "line:start-catplay"));
    assert!(commands.iter().any(|c| c == "line:unmount-rootfs"));
}

#[test]
fn rootfs_hash_mismatch_fails_before_setup_and_cleans_up() {
    let mut d = FakeDevice::new();
    d.verify_fail = true;
    let h = Harness::new(d);
    let outcome = h.run("verify-fail", 5);
    assert_eq!(outcome.exit_code(), 1);
    assert!(outcome.cleanup_verified, "{:?}", outcome.cleanup_error);
    let commands = h.commands.borrow();
    assert!(!commands.iter().any(|c| c == "line:setup-virtual"));
    assert!(commands.iter().any(|c| c == "line:unmount-rootfs"));
}

#[test]
fn overlay_preflight_mismatch_fails_before_touching_device() {
    let h = Harness::new(FakeDevice::new());
    h.host_state.borrow_mut().overlay_preflight_bad = true;
    let outcome = h.run("overlay-preflight-bad", 5);
    assert_eq!(outcome.exit_code(), 1);
    let err = outcome.error.as_ref().expect("error");
    assert_eq!(err.step, "preflight-overlay");
    assert!(
        err.message.contains("overlay catplay_c2a mismatch"),
        "{err}"
    );
    assert!(h.stage_calls.borrow().is_empty());
    assert!(h.commands.borrow().is_empty());
    assert!(!h.device.borrow().mount_mounted);
    assert!(!outcome.cleanup_attempted);
}

#[test]
fn overlay_receiver_failure_fails_before_chroot_setup_and_cleans_up() {
    let mut d = FakeDevice::new();
    d.overlay_receiver_fail = true;
    let h = Harness::new(d);
    let outcome = h.run("overlay-receiver-fail", 5);
    assert_eq!(outcome.exit_code(), 1);
    assert!(outcome.error.as_ref().unwrap().step == "wait-overlay-receiver");
    assert!(outcome.cleanup_verified, "{:?}", outcome.cleanup_error);
    let commands = h.commands.borrow();
    assert!(!commands.iter().any(|c| c == "line:setup-virtual"));
    assert!(!commands.iter().any(|c| c == "line:verify-overlay-a"));
    assert!(commands.iter().any(|c| c == "line:unmount-rootfs"));
}

#[test]
fn overlay_hash_mismatch_fails_before_setup_and_cleans_up() {
    let mut d = FakeDevice::new();
    d.overlay_verify_fail = true;
    let h = Harness::new(d);
    let outcome = h.run("overlay-verify-fail", 5);
    assert_eq!(outcome.exit_code(), 1);
    assert_eq!(outcome.error.as_ref().unwrap().step, "verify-overlay-a");
    assert!(outcome.cleanup_verified, "{:?}", outcome.cleanup_error);
    let commands = h.commands.borrow();
    assert!(!commands.iter().any(|c| c == "line:setup-virtual"));
    assert!(!commands.iter().any(|c| c == "line:start-catplay"));
    assert!(commands.iter().any(|c| c == "line:unmount-rootfs"));
}

#[test]
fn preapp_memory_below_floor_fails_closed_and_cleans_up() {
    let mut d = FakeDevice::new();
    d.preapp_mem_kb = 16_000;
    let h = Harness::new(d);
    let outcome = h.run("preapp-low-mem", 5);
    assert_eq!(outcome.exit_code(), 1);
    assert!(outcome.error.is_some());
    assert!(outcome.cleanup_verified, "{:?}", outcome.cleanup_error);
    assert!(outcome.status_unchanged == Some(true));
    assert_eq!(h.device.borrow().sample_index, 0);
    let commands = h.commands.borrow();
    assert!(commands.iter().any(|c| c == "line:unmount-rootfs"));
}

#[test]
fn early_app_exit_fails_phase_but_cleans_up() {
    let mut d = FakeDevice::new();
    d.app_exits_after = Some(2);
    let h = Harness::new(d);
    let outcome = h.run("early-exit", 5);
    assert_eq!(outcome.exit_code(), 2);
    let report = outcome.report.as_ref().expect("report");
    assert!(!report.passed);
    assert!(!report.app_alive_full_window);
    assert_eq!(report.killed, "exit");
    assert!(outcome.cleanup_verified, "{:?}", outcome.cleanup_error);
    assert!(outcome
        .report
        .as_ref()
        .unwrap()
        .failures
        .iter()
        .any(|f| f.contains("alive")));
}

#[test]
fn watchdog_low_memory_stops_sampling_and_fails_phase() {
    let mut d = FakeDevice::new();
    d.sample_mem_kb = 10_000;
    let h = Harness::new(d);
    let outcome = h.run("low-sample-mem", 5);
    assert_eq!(outcome.exit_code(), 2);
    let report = outcome.report.as_ref().expect("report");
    assert_eq!(report.killed, "mem");
    assert_eq!(report.min_mem_kb, Some(10_000));
    assert!(!report.passed);
    assert_eq!(h.device.borrow().sample_index, 1);
    assert!(outcome.cleanup_verified, "{:?}", outcome.cleanup_error);
}

#[test]
fn i2c_fd_in_proof_fails_phase() {
    let mut d = FakeDevice::new();
    d.proof_i2c = 1;
    let h = Harness::new(d);
    let outcome = h.run("proof-i2c", 5);
    assert_eq!(outcome.exit_code(), 2);
    let report = outcome.report.as_ref().expect("report");
    assert!(report.failures.iter().any(|f| f.contains("i2c_fds=1")));
}

#[test]
fn missing_log_markers_fail_phase() {
    let mut d = FakeDevice::new();
    d.log_text = "Booting!!\n".to_owned();
    let h = Harness::new(d);
    let outcome = h.run("log-missing", 5);
    assert_eq!(outcome.exit_code(), 2);
    let report = outcome.report.as_ref().expect("report");
    for marker in ["Calling start()", "Gadget manager is disabled", "Started"] {
        assert!(
            report.failures.iter().any(|f| f.contains(marker)),
            "missing failure for {marker}: {:?}",
            report.failures
        );
    }
}

#[test]
fn unmount_failure_returns_cleanup_exit_90() {
    let mut d = FakeDevice::new();
    d.cleanup_unmount_bad = true;
    let h = Harness::new(d);
    let outcome = h.run("unmount-fail", 5);
    assert_eq!(outcome.exit_code(), 90);
    assert!(!outcome.cleanup_verified);
    assert!(outcome
        .cleanup_error
        .as_deref()
        .unwrap_or("")
        .contains("unmount"));
    assert!(outcome
        .cleanup_error
        .as_deref()
        .unwrap_or("")
        .contains("mounts"));
    assert_eq!(
        outcome.gate_after.as_ref().map(|g| g.root_mounts),
        Some(1),
        "gate-after should still observe the remaining mount"
    );
}

#[test]
fn post_cleanup_gadget_change_returns_90() {
    let mut d = FakeDevice::new();
    d.gate_after_bad = true;
    let h = Harness::new(d);
    let outcome = h.run("gate-after-bad", 5);
    assert_eq!(outcome.exit_code(), 90);
    assert!(!outcome.cleanup_verified);
    assert!(outcome
        .cleanup_error
        .as_deref()
        .unwrap_or("")
        .contains("gadget"));
}

#[test]
fn post_cleanup_status_change_returns_90() {
    let mut d = FakeDevice::new();
    d.status_after_bad = true;
    let h = Harness::new(d);
    let outcome = h.run("status-after-bad", 5);
    assert_eq!(outcome.exit_code(), 90);
    assert_eq!(outcome.status_unchanged, Some(false));
    assert!(!outcome.cleanup_verified);
}

#[test]
fn sticky_host_ncm_ipv4_returns_90() {
    let mut d = FakeDevice::new();
    d.init_rc = 0;
    let h = Harness::new(d);
    h.host_state.borrow_mut().sticky_ipv4 = true;
    let outcome = h.run("sticky-ncm", 5);
    assert_eq!(outcome.exit_code(), 90);
    assert_eq!(outcome.ncm_cleaned_ok, Some(false));
    assert!(!outcome.cleanup_verified);
    assert!(h.host_state.borrow().iface_ipv4);
}

#[test]
fn non_zero_init_rc_fails_before_sampling_and_cleans_up() {
    let mut d = FakeDevice::new();
    d.init_rc = 1;
    let h = Harness::new(d);
    let outcome = h.run("init-fail", 5);
    assert_eq!(outcome.exit_code(), 1);
    assert!(outcome.error.is_some());
    assert_eq!(h.device.borrow().sample_index, 0);
    assert!(outcome.cleanup_verified, "{:?}", outcome.cleanup_error);
}

#[test]
fn pinned_files_and_commands_cover_evidence_and_dry_run_is_safe() {
    let verify_a = UserCommand::VerifyRootfsA.wire_line();
    for (path, hash) in VERIFY_FILES_A {
        assert!(verify_a.contains(path), "missing {path}");
        assert!(verify_a.contains(hash), "missing {hash}");
    }
    let verify_b = UserCommand::VerifyRootfsB.wire_line();
    for (path, hash) in VERIFY_FILES_B {
        assert!(verify_b.contains(path), "missing {path}");
        assert!(verify_b.contains(hash), "missing {hash}");
    }
    let verify_c = UserCommand::VerifyRootfsC.wire_line();
    for (path, hash) in VERIFY_FILES_C {
        assert!(verify_c.contains(path), "missing {path}");
        assert!(verify_c.contains(hash), "missing {hash}");
    }
    let overlay_a = UserCommand::VerifyOverlayA.wire_line();
    for (path, hash) in VERIFY_OVERLAY_FILES_A {
        assert!(overlay_a.contains(path), "missing {path}");
        assert!(overlay_a.contains(hash), "missing {hash}");
    }
    let overlay_b = UserCommand::VerifyOverlayB.wire_line();
    for (path, hash) in VERIFY_OVERLAY_FILES_B {
        assert!(overlay_b.contains(path), "missing {path}");
        assert!(overlay_b.contains(hash), "missing {hash}");
    }
    let start_overlay = UserCommand::StartOverlayReceiver.wire_line();
    for file in OVERLAY_FILES {
        assert!(
            start_overlay.contains(file.rootfs_path),
            "missing {}",
            file.rootfs_path
        );
    }
    let expected_verify: Vec<(&str, &str)> = VERIFY_OVERLAY_FILES_A
        .iter()
        .chain(VERIFY_OVERLAY_FILES_B.iter())
        .copied()
        .collect();
    let overlay_pairs: Vec<(&str, &str)> = OVERLAY_FILES
        .iter()
        .map(|f| (f.rootfs_path, f.sha256))
        .collect();
    assert_eq!(expected_verify, overlay_pairs);
    let cfg_cmd = UserCommand::WriteConfig.wire_line();
    for expected in [
        "persist_dir = \"/run/catplay-state\"",
        "enabled = false",
        "selftest = false",
        "bind = \"127.0.0.1:9000\"",
        "persist_dir",
    ] {
        assert!(cfg_cmd.contains(expected), "config missing {expected}");
    }
    assert!(!cfg_cmd.contains("/persist"));

    let cfg = UserspaceConfig {
        rootfs_archive: PathBuf::from("/fake/rootfs.tar.gz"),
        overlay_dir: Some(PathBuf::from("/fake/overlay")),
        out_dir: PathBuf::from("/fake/out"),
        window_secs: 12,
    };
    let plan = format_dry_run(&cfg);
    assert!(plan.contains(TRUST_MODEL_NOTICE));
    assert!(plan.contains("NOT containment"));
    assert!(plan.contains("incl. required l3b_init 'SH ' prefix"));
    assert!(plan.contains("Arm the setsid-detached"));
    assert!(plan.contains(ROOTFS_ARCHIVE_SHA256));
    assert!(plan.contains(&ROOTFS_ARCHIVE_SIZE.to_string()));
    assert!(plan.contains(CATPLAY_PIN_COMMIT));
    assert!(plan.contains(EXPECTED_KERNEL_RELEASE));
    assert!(plan.contains(EXPECTED_CONFIG_SHA256));
    for file in OVERLAY_FILES {
        assert!(plan.contains(file.sha256), "plan missing {}", file.sha256);
        assert!(
            plan.contains(&format!("/fake/overlay/{}", file.name)),
            "plan missing overlay dir path for {}",
            file.name
        );
    }
    for cmd in UserCommand::ALL {
        assert!(plan.contains(cmd.wire_line()));
        assert!(cmd.wire_line().len() <= 1023);
        assert!(cmd.wire_line().starts_with("SH "));
    }
    let arm = UserCommand::ArmDeadman.wire_line();
    assert!(arm.contains("setsid"));
    assert!(arm.contains("DEADMAN_ARMED"));
    assert!(UserCommand::RenewDeadman
        .wire_line()
        .contains("DEADMAN_RENEWED"));
    assert!(UserCommand::DisarmDeadman
        .wire_line()
        .contains("DEADMAN_CANCELLED"));
    let recv = UserCommand::StartReceiver.wire_line();
    assert!(recv.contains("C2A_RECV=rootfs"));
    assert!(recv.contains("echo $? > $B.nc.rc"));
    assert!(recv.contains("echo $? > $B.gz.rc"));
    assert!(recv.contains("echo $? > $B.tar.rc"));
    assert!(recv.contains("for f in nc gz tar"));
    assert!(recv.contains("x=$(cat $B.$f.rc 2>/dev/null)"));
    let cfgv = UserCommand::VerifyConfig.wire_line();
    assert!(cfgv.contains("127.0.0.1:1"));
    assert!(cfgv.contains("selftest = false"));
    assert!(cfgv.contains("enabled = false"));
    assert!(cfgv.contains("/dev/i2c*"));
    let sample = UserCommand::SampleCatplay.wire_line();
    let proof = UserCommand::ProofCatplay.wire_line();
    let stop = UserCommand::StopCatplay.wire_line();
    for line in [sample, proof, stop] {
        assert!(line.contains("/usr/bin/catplay_c2a"));
        assert!(line.contains("readlink $q/root"));
        assert!(line.contains("head -n 1"));
    }
    assert!(stop.contains("kill -TERM $P"));
    assert!(stop.contains("kill -KILL $P"));
    assert!(UserCommand::KillReceivers
        .wire_line()
        .contains("C2A_RECV="));
    assert!(UserCommand::UnmountRootfs
        .wire_line()
        .contains("for i in 1 2 3 4 5"));

    let forbidden = [
        "REBOOT_FEL",
        "/proc/mtd",
        "/dev/mtd",
        "/dev/ubi",
        "/dev/watchdog",
        "/persist",
        "> /sys/kernel/config",
        "c2a-overlay-init",
        "carlinkit-init",
        "/etc/init.d/dbus-1",
        "/etc/init.d/bluetooth",
        "/etc/init.d/hostapd",
        "/etc/init.d/dropbear",
        "hostapd",
        "wpa_supplicant",
        "modprobe",
        "insmod",
        "rmmod",
    ];
    for cmd in UserCommand::ALL {
        for token in forbidden {
            assert!(
                !cmd.wire_line().contains(token),
                "{} contains forbidden token {token}",
                cmd.label()
            );
        }
    }
}

#[test]
fn gate_and_sample_parsers_reject_bad_input() {
    let gate_ok = "SH_BEGIN\nUS_GATE_BEGIN\nUNAME=7.2.13-c2a\nCMDLINE=x\nCOMPAT=catplay,v851se-yunlian\nMEMAVAIL=40000\nCFG=10f39d0d1d1c16775042d23fab2960338ec3b7599bd9493498532d96c12baa10\nGADGETS=catplay_diag,\nUDC=configured\nROLE=device\nNETS=lo,\nI2C=i2c-0,\nSDIO=\nBT=\nROOTMOUNTS=0\nUS_GATE_END\nSH_END rc=0\n";
    let sh = v851se_bench::protocol::parse_sh_response(gate_ok.as_bytes()).unwrap();
    let snap = GateSnapshot::parse(&sh).unwrap();
    snap.validate(0).unwrap();

    let mut bad = "SH_BEGIN\nPID=123\nState: S (sleeping) VmHWM: 100 kB VmRSS: 90 kB Threads: 2 \nMEMAVAIL=30000\nLOG_BYTES=12\nALIVE=yes\nSAMPLE_DONE\nSH_END rc=0\n";
    let sh = v851se_bench::protocol::parse_sh_response(bad.as_bytes()).unwrap();
    let sample = SampleReport::parse(&sh).unwrap();
    assert_eq!(sample.pid, Some(123));
    assert_eq!(sample.vm_rss_kb, Some(90));
    assert_eq!(sample.vm_hwm_kb, Some(100));
    assert_eq!(sample.threads, Some(2));
    bad = "SH_BEGIN\nPID=123\nState: S (sleeping) VmHWM: 100 kB VmRSS: 90 kB Threads: 2 \nMEMAVAIL=30000\nLOG_BYTES=12\nALIVE=maybe\nSAMPLE_DONE\nSH_END rc=0\n";
    let sh = v851se_bench::protocol::parse_sh_response(bad.as_bytes()).unwrap();
    assert!(SampleReport::parse(&sh).is_err());
}

#[test]
fn deadman_armed_before_mount_and_disarmed_only_after_mount_gone_gate() {
    let h = Harness::new(FakeDevice::new());
    let outcome = h.run("deadman-order", 5);
    assert_eq!(outcome.exit_code(), 0, "{outcome:?}");
    assert!(outcome.cleanup_verified);
    assert!(!outcome.deadman_armed_after);
    assert!(!h.device.borrow().deadman_armed);
    let commands = h.commands.borrow();
    let arm = commands
        .iter()
        .position(|c| c == "line:arm-deadman")
        .unwrap();
    let mount = commands
        .iter()
        .position(|c| c == "line:mount-rootfs")
        .unwrap();
    let receiver = commands
        .iter()
        .position(|c| c == "line:start-receiver")
        .unwrap();
    let renew = commands
        .iter()
        .position(|c| c == "line:renew-deadman")
        .unwrap();
    let last_gate = commands.iter().rposition(|c| c == "line:gate").unwrap();
    let last_unmount = commands
        .iter()
        .rposition(|c| c == "line:unmount-rootfs")
        .unwrap();
    let disarm = commands
        .iter()
        .position(|c| c == "line:disarm-deadman")
        .unwrap();
    assert!(arm < mount && mount < renew && renew < receiver);
    assert!(last_gate < disarm && last_unmount < disarm);
    assert!(commands
        .iter()
        .any(|c| c == "line:kill-receivers"));
    assert!(commands
        .iter()
        .any(|c| c == "line:check-processes-gone"));
    assert!(commands.iter().any(|c| c == "line:verify-config"));
    let verify_c = commands
        .iter()
        .position(|c| c == "line:verify-rootfs-c")
        .unwrap();
    let setup = commands
        .iter()
        .position(|c| c == "line:setup-virtual")
        .unwrap();
    let start = commands
        .iter()
        .position(|c| c == "line:start-catplay")
        .unwrap();
    let verify_cfg = commands
        .iter()
        .position(|c| c == "line:verify-config")
        .unwrap();
    assert!(verify_c < setup && setup < verify_cfg && verify_cfg < start);
}

#[test]
fn config_verify_failure_fails_closed_before_start_and_cleans_up() {
    let mut d = FakeDevice::new();
    d.config_verify_bad = true;
    let h = Harness::new(d);
    let outcome = h.run("verify-config-bad", 5);
    assert_eq!(outcome.exit_code(), 1);
    let err = outcome.error.as_ref().expect("error");
    assert_eq!(err.step, "verify-config");
    assert_eq!(h.device.borrow().sample_index, 0);
    assert!(outcome.cleanup_verified, "{:?}", outcome.cleanup_error);
    assert!(!outcome.deadman_armed_after);
    let commands = h.commands.borrow();
    assert!(commands.iter().any(|c| c == "line:verify-config"));
    assert!(!commands.iter().any(|c| c == "line:start-catplay"));
    assert!(commands.iter().any(|c| c == "line:disarm-deadman"));
}

#[test]
fn receiver_failure_kills_receivers_polls_unmount_and_disarms() {
    let mut d = FakeDevice::new();
    d.receiver_fail = true;
    let h = Harness::new(d);
    let outcome = h.run("receiver-cleanup", 5);
    assert_eq!(outcome.exit_code(), 1);
    assert!(outcome.cleanup_verified, "{:?}", outcome.cleanup_error);
    assert!(!outcome.deadman_armed_after);
    assert!(!h.device.borrow().receivers_alive);
    let commands = h.commands.borrow();
    assert!(commands.iter().any(|c| c == "line:kill-receivers"));
    assert!(commands.iter().any(|c| c == "line:kill-chroot"));
    assert!(commands.iter().any(|c| c == "line:check-processes-gone"));
    assert!(commands.iter().any(|c| c == "line:unmount-rootfs"));
    assert!(commands.iter().any(|c| c == "line:disarm-deadman"));
}

#[test]
fn unmount_failure_keeps_deadman_armed_and_retries_poll_before_exit_90() {
    let mut d = FakeDevice::new();
    d.cleanup_unmount_bad = true;
    let h = Harness::new(d);
    let outcome = h.run("deadman-armed-fail", 5);
    assert_eq!(outcome.exit_code(), 90);
    assert!(!outcome.cleanup_verified);
    assert!(outcome.deadman_armed_after);
    assert!(h.device.borrow().deadman_armed);
    let commands = h.commands.borrow();
    assert!(!commands.iter().any(|c| c == "line:disarm-deadman"));
    assert!(
        commands
            .iter()
            .filter(|c| *c == "line:unmount-rootfs")
            .count()
            >= 2
    );
    assert!(
        commands
            .iter()
            .filter(|c| *c == "line:check-processes-gone")
            .count()
            >= 2
    );
    assert!(outcome
        .cleanup_error
        .as_deref()
        .unwrap_or("")
        .contains("deadman remains armed"));
}

#[test]
fn transient_unmount_failure_is_rechecked_and_then_verified() {
    let mut d = FakeDevice::new();
    d.unmount_transient_fail = 1;
    let h = Harness::new(d);
    let outcome = h.run("unmount-retry-ok", 5);
    assert_eq!(outcome.exit_code(), 0, "{outcome:?}");
    assert!(outcome.cleanup_verified, "{:?}", outcome.cleanup_error);
    assert!(!outcome.deadman_armed_after);
    let commands = h.commands.borrow();
    assert!(
        commands
            .iter()
            .filter(|c| *c == "line:unmount-rootfs")
            .count()
            >= 2
    );
    assert!(commands.iter().any(|c| c == "line:disarm-deadman"));
}

#[test]
fn persistent_process_left_fails_cleanup_closed_and_keeps_deadman_armed() {
    let mut d = FakeDevice::new();
    d.receiver_fail = true;
    d.process_kill_fail = true;
    let h = Harness::new(d);
    let outcome = h.run("proc-left", 5);
    assert_eq!(outcome.exit_code(), 90);
    assert!(!outcome.cleanup_verified);
    assert!(outcome.deadman_armed_after);
    assert!(outcome
        .cleanup_error
        .as_deref()
        .unwrap_or("")
        .contains("processes remain"));
    let commands = h.commands.borrow();
    assert!(!commands.iter().any(|c| c == "line:disarm-deadman"));
}

#[test]
fn proof_and_sample_reports_use_resolved_catplay_pid_not_wrapper() {
    let sample = "SH_BEGIN\nWRAPPER=456\nPID=123\nState: S (sleeping) VmHWM: 100 kB VmRSS: 90 kB Threads: 2 \nMEMAVAIL=30000\nLOG_BYTES=12\nALIVE=yes\nSAMPLE_DONE\nSH_END rc=0\n";
    let sh = v851se_bench::protocol::parse_sh_response(sample.as_bytes()).unwrap();
    let report = SampleReport::parse(&sh).unwrap();
    assert_eq!(report.pid, Some(123));
    let proof = "SH_BEGIN\nWRAPPER=456\nPID=123\n00400000-0047c000 r--p 00000000 00:3f 1 /usr/bin/catplay_c2a\n00480000-00500000 r--p 00000000 00:3f 2 /usr/lib/libc.so\n00500000-00520000 r--p 00000000 00:3f 3 /usr/lib/libdbus-1.so.3\n00530000-00550000 r--p 00000000 00:3f 4 /usr/lib/libunwind.so.1\nI2C_FDS=0\nPROOF_DONE\nSH_END rc=0\n";
    let sh = v851se_bench::protocol::parse_sh_response(proof.as_bytes()).unwrap();
    let p = ProofReport::parse(&sh).unwrap();
    assert_eq!(p.pid, Some(123));
    assert!(p.has_catplay && p.has_libc && p.has_libdbus && p.has_libunwind);
    let stop = UserCommand::StopCatplay.wire_line();
    assert!(stop.contains("/etc/init.d/catplay stop"));
    assert!(stop.contains("P=${q#/proc/}"));
    assert!(stop.contains("kill -TERM $P"));
    assert!(stop.contains("kill -KILL $P"));
}

#[test]
fn deadman_script_fires_on_host_loss_kills_receiver_and_survives_hangup() {
    use std::os::unix::process::CommandExt;
    use std::process::{Command, Stdio};

    let dir = unique_out_dir("deadman-shell");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("c2a-d.tok"), "a").unwrap();
    let fake_root = dir.join("no-mounts-here");

    let mut dummy = Command::new("sleep")
        .arg("30")
        .env("C2A_RECV", "deadman-test")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .unwrap();
    let dummy_pid = dummy.id();

    let script = DEADMAN_SCRIPT_BODY.to_owned();
    let mut launcher = Command::new("sh");
    launcher
        .arg("-c")
        .arg("setsid sh -c \"$1\" </dev/null >/dev/null 2>&1 & wait")
        .arg("sh")
        .arg(&script)
        .env("C2A_DM_DIR", &dir)
        .env("C2A_DM_M", "2")
        .env("C2A_DM_ROOT", &fake_root)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    // SAFETY: setpgid is async-signal-safe; isolate the launcher's process group
    // so we can deliver SIGHUP to it without touching the test runner or the
    // setsid-detached deadman.
    unsafe {
        launcher.pre_exec(|| {
            if libc::setpgid(0, 0) != 0 {
                return Err(std::io::Error::last_os_error());
            }
            Ok(())
        });
    }
    let mut launcher = launcher.spawn().unwrap();
    let launcher_pgid = launcher.id() as libc::pid_t;
    std::thread::sleep(Duration::from_millis(700));
    // Simulate hangup/loss of the control session.
    // SAFETY: kill has no memory preconditions; negative pid targets our launcher pgroup.
    unsafe {
        libc::kill(-launcher_pgid, libc::SIGHUP);
    }
    let _ = launcher.kill();
    let _ = launcher.wait();

    let log = dir.join("c2a-d.log");
    let deadline = Instant::now() + Duration::from_secs(8);
    let mut contents = String::new();
    while Instant::now() < deadline {
        if let Ok(text) = std::fs::read_to_string(&log) {
            contents = text;
            if contents.contains("GONE") {
                break;
            }
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    assert!(contents.contains("FIRE"), "deadman log={contents:?}");
    assert!(contents.contains("GONE"), "deadman log={contents:?}");
    assert!(!contents.contains("REMAINS"), "deadman log={contents:?}");

    let mut dummy_dead = false;
    for _ in 0..30 {
        if let Ok(Some(_)) = dummy.try_wait() {
            dummy_dead = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    if !dummy_dead {
        let _ = dummy.kill();
    }
    let _ = dummy.wait();
    assert!(
        dummy_dead,
        "marked receiver pid {dummy_pid} was not killed by detached deadman"
    );

    // A cancel token before the timeout must keep it from firing.
    let dir2 = unique_out_dir("deadman-cancel");
    std::fs::create_dir_all(&dir2).unwrap();
    std::fs::write(dir2.join("c2a-d.tok"), "a").unwrap();
    let script2 = DEADMAN_SCRIPT_BODY.to_owned();
    let mut cancelled = Command::new("sh")
        .arg("-c")
        .arg(&script2)
        .env("C2A_DM_DIR", &dir2)
        .env("C2A_DM_M", "2")
        .env("C2A_DM_ROOT", &fake_root)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .unwrap();
    std::thread::sleep(Duration::from_millis(300));
    std::fs::write(dir2.join("c2a-d.stop"), "stop").unwrap();
    let deadline = Instant::now() + Duration::from_secs(5);
    let mut exited = false;
    while Instant::now() < deadline {
        if let Ok(Some(_)) = cancelled.try_wait() {
            exited = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    if !exited {
        let _ = cancelled.kill();
    }
    let _ = cancelled.wait();
    assert!(exited, "cancelled deadman did not exit");
    let log2 = std::fs::read_to_string(dir2.join("c2a-d.log")).unwrap_or_default();
    assert!(!log2.contains("FIRE"), "cancelled deadman fired: {log2:?}");
}


#[test]
fn pid_resolver_selects_real_catplay_descendant_not_shell_wrapper() {
    use std::process::Command;
    let dir = unique_out_dir("pid-resolve");
    let proc_dir = dir.join("proc");
    std::fs::create_dir_all(&proc_dir).unwrap();
    let make_proc = |name: &str, root_target: &str, cmdline: &[u8]| {
        let p = proc_dir.join(name);
        std::fs::create_dir_all(&p).unwrap();
        std::os::unix::fs::symlink(root_target, p.join("root")).unwrap();
        std::fs::write(p.join("cmdline"), cmdline).unwrap();
    };
    // Wrapper shell holds the pidfile PID but its argv[0] is /bin/sh.
    make_proc(
        "456",
        "/mnt/c2a-root",
        b"/bin/sh\0-c\0/usr/bin/catplay_c2a >> /var/log/catplay.log 2>&1\0",
    );
    // Real catplay process inside the chroot.
    make_proc("123", "/mnt/c2a-root", b"/usr/bin/catplay_c2a\0");
    // Same cmdline outside the chroot must not match.
    make_proc("999", "/", b"/usr/bin/catplay_c2a\0");
    let snippet = PID_RESOLVE_SHELL.replace("/proc", proc_dir.to_str().unwrap());
    let out = Command::new("sh")
        .arg("-c")
        .arg(format!("{snippet}; echo PID=$P"))
        .output()
        .unwrap();
    assert!(out.status.success(), "stderr={:?}", out.stderr);
    let stdout = String::from_utf8_lossy(&out.stdout);
    assert!(stdout.contains("PID=123"), "stdout={stdout:?}");
    assert_eq!(PID_RESOLVE_SHELL.matches("/proc").count(), 2);
}

#[test]
fn receiver_status_tail_does_not_mask_gzip_failure() {
    use std::process::Command;
    let dir = unique_out_dir("recv-tail");
    std::fs::create_dir_all(&dir).unwrap();
    let set = |nc: &str, gz: &str, tar: &str| {
        std::fs::write(dir.join("c2a-rootfs.nc.rc"), nc).unwrap();
        std::fs::write(dir.join("c2a-rootfs.gz.rc"), gz).unwrap();
        std::fs::write(dir.join("c2a-rootfs.tar.rc"), tar).unwrap();
    };
    let run = || {
        let script = format!("B={}; {RECEIVER_STATUS_TAIL}", dir.join("c2a-rootfs").display());
        let out = Command::new("sh").arg("-c").arg(script).output().unwrap();
        assert!(out.status.success(), "stderr={:?}", out.stderr);
        std::fs::read_to_string(dir.join("c2a-rootfs.done"))
            .unwrap()
            .trim()
            .to_owned()
    };
    set("0", "1", "0");
    assert_eq!(run(), "1", "gzip failure must not be masked by tar rc=0");
    set("0", "0", "0");
    assert_eq!(run(), "0");
    set("124", "0", "0");
    assert_eq!(run(), "1", "nc timeout must not be masked");
    set("0", "0", "2");
    assert_eq!(run(), "1", "tar failure must be reported");
}

/// Stage-N1 BusyBox 1.37.0 rejects the obsolete `head -1` / `tail -1` form.
#[test]
fn device_scripts_avoid_obsolete_numeric_head_and_tail_flags() {
    for cmd in UserCommand::ALL {
        let line = cmd.wire_line();
        let words: Vec<&str> = line.split_whitespace().collect();
        for pair in words.windows(2) {
            let obsolete = matches!(pair[0], "head" | "tail")
                && pair[1].starts_with('-')
                && pair[1][1..].starts_with(|c: char| c.is_ascii_digit());
            assert!(!obsolete, "{} {} in {line}", pair[0], pair[1]);
        }
    }
}

/// Runs the PID resolver under the real Stage-N1 BusyBox. Set
/// `V851SE_STAGE_N1_BUSYBOX` to an executable for it (for example a qemu-arm
/// wrapper). PATH holds only wrappers for BusyBox applets, so host tools
/// cannot run.
#[test]
#[ignore = "needs V851SE_STAGE_N1_BUSYBOX"]
fn pid_resolver_works_under_stage_n1_busybox() {
    use std::os::unix::fs::PermissionsExt;
    use std::process::Command;
    let busybox = std::env::var("V851SE_STAGE_N1_BUSYBOX").expect("V851SE_STAGE_N1_BUSYBOX");
    let dir = unique_out_dir("pid-resolve-n1");
    let proc_dir = dir.join("proc");
    let p = proc_dir.join("123");
    std::fs::create_dir_all(&p).unwrap();
    std::os::unix::fs::symlink("/mnt/c2a-root", p.join("root")).unwrap();
    std::fs::write(p.join("cmdline"), b"/usr/bin/catplay_c2a\0").unwrap();
    let bin = dir.join("bin");
    std::fs::create_dir_all(&bin).unwrap();
    for applet in ["head", "readlink", "tr"] {
        let path = bin.join(applet);
        std::fs::write(&path, format!("#!/bin/sh\nexec {busybox} {applet} \"$@\"\n")).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
    }
    let snippet = PID_RESOLVE_SHELL.replace("/proc", proc_dir.to_str().unwrap());
    let out = Command::new(&busybox)
        .args(["ash", "-c", &format!("{snippet}; echo PID=$P")])
        .env("PATH", &bin)
        .output()
        .unwrap();
    assert!(out.status.success(), "stderr={:?}", out.stderr);
    assert_eq!(String::from_utf8_lossy(&out.stdout).trim(), "PID=123");
    assert!(out.stderr.is_empty(), "stderr={:?}", out.stderr);
}
