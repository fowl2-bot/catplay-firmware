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
    execute_userspace, format_dry_run, GateSnapshot, SampleReport, UserCommand, UserspaceConfig,
    UserspaceTransports, CATPLAY_PIN_COMMIT, EXPECTED_CONFIG_SHA256, EXPECTED_KERNEL_RELEASE,
    OVERLAY_FILES, ROOTFS_ARCHIVE_SHA256, ROOTFS_ARCHIVE_SIZE, VERIFY_FILES_A, VERIFY_FILES_B,
    VERIFY_OVERLAY_FILES_A, VERIFY_OVERLAY_FILES_B,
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
    sample_index: usize,
    status_calls: usize,

    // configurable outcomes
    bad_gate_before: bool,
    gate_after_bad: bool,
    mount_fail: bool,
    receiver_fail: bool,
    overlay_receiver_fail: bool,
    verify_fail: bool,
    overlay_verify_fail: bool,
    preapp_mem_kb: u64,
    init_rc: i32,
    app_exits_after: Option<usize>,
    sample_mem_kb: u64,
    log_text: String,
    proof_i2c: u64,
    cleanup_unmount_bad: bool,
    status_after_bad: bool,
}

impl FakeDevice {
    fn new() -> Self {
        Self {
            gate_calls: 0,
            mount_mounted: false,
            virtual_mounted: false,
            chroot_alive: false,
            sample_index: 0,
            status_calls: 0,
            bad_gate_before: false,
            gate_after_bad: false,
            mount_fail: false,
            receiver_fail: false,
            overlay_receiver_fail: false,
            verify_fail: false,
            overlay_verify_fail: false,
            preapp_mem_kb: 32_000,
            init_rc: 0,
            app_exits_after: None,
            sample_mem_kb: 31_000,
            log_text: GOOD_LOG.to_owned(),
            proof_i2c: 0,
            cleanup_unmount_bad: false,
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
            UserCommand::MountRootfs => {
                if self.mount_fail {
                    "SH_BEGIN\nSH_END rc=1\n".to_owned()
                } else {
                    self.mount_mounted = true;
                    "SH_BEGIN\nMOUNT_OK\nSH_END rc=0\n".to_owned()
                }
            }
            UserCommand::StartReceiver => "SH_BEGIN\nRECV_STARTED\nSH_END rc=0\n".to_owned(),
            UserCommand::WaitReceiver => {
                if self.receiver_fail {
                    "SH_BEGIN\nRECV_TIMEOUT\nSH_END rc=1\n".to_owned()
                } else {
                    "SH_BEGIN\nRECV_DONE=0\nSH_END rc=0\n".to_owned()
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
            UserCommand::StartOverlayReceiver => {
                "SH_BEGIN\nOV_STARTED\nSH_END rc=0\n".to_owned()
            }
            UserCommand::WaitOverlayReceiver => {
                if self.receiver_fail || self.overlay_receiver_fail {
                    "SH_BEGIN\nOV_DONE=1\nSH_END rc=0\n".to_owned()
                } else {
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
                    "SH_BEGIN\nPID={pid}\n{status}\nMEMAVAIL={}\nLOG_BYTES={}\nALIVE={}\nSAMPLE_DONE\nSH_END rc=0\n",
                    self.sample_mem_kb,
                    self.log_text.len(),
                    if alive { "yes" } else { "no" }
                )
            }
            UserCommand::ProofCatplay => {
                format!(
                    "SH_BEGIN\nPID=123\n00400000-0047c000 r--p 00000000 00:3f 1 /usr/bin/catplay_c2a\n00480000-00500000 r--p 00000000 00:3f 2 /usr/lib/libc.so\n00500000-00520000 r--p 00000000 00:3f 3 /usr/lib/libdbus-1.so.3\n00530000-00550000 r--p 00000000 00:3f 4 /usr/lib/libunwind.so.1\nI2C_FDS={}\nPROOF_DONE\nSH_END rc=0\n",
                    self.proof_i2c
                )
            }
            UserCommand::ReadLog => format!(
                "SH_BEGIN\n{}\nLOG_DONE\nSH_END rc=0\n",
                self.log_text.trim_end_matches('\n')
            ),
            UserCommand::StopCatplay => "SH_BEGIN\nSTOP_DONE\nSH_END rc=0\n".to_owned(),
            UserCommand::KillChroot => {
                self.chroot_alive = false;
                "SH_BEGIN\nKILL_CHROOT_DONE\nSH_END rc=0\n".to_owned()
            }
            UserCommand::CheckChrootGone => {
                if self.chroot_alive {
                    "SH_BEGIN\nALIVE=123\nCHROOT_GONE_CHECK\nSH_END rc=0\n".to_owned()
                } else {
                    "SH_BEGIN\nCHROOT_GONE_CHECK\nSH_END rc=0\n".to_owned()
                }
            }
            UserCommand::UnmountRootfs => {
                if self.cleanup_unmount_bad {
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
