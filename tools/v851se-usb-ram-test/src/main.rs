//! CLI harness for V851SE Stage-N1 CDC-ACM serial commands and read-only
//! live inspection. Uses only `std` with zero `unsafe`.

use std::env;
use std::fs;
use std::fs::OpenOptions;
use std::io::{Read, Write};
use std::path::Path;
use std::process::{Command, ExitCode};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError};
use std::sync::Arc;
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use v851se_usb_ram_test::{
    check_vermagic, cpramv01_expected_word, validate_command_line, CommandKind, CommandOutcome,
    ReplyAccumulator, PINNED_SPL_SHA256, PINNED_STAGE_N1_FIT_SHA256, PINNED_UBOOT_SHA256,
};

const DEFAULT_TIMEOUT_SECS: u64 = 15;

fn configure_tty(tty: &str) -> Result<(), String> {
    let status = Command::new("stty")
        .args([
            "-F", tty, "115200", "raw", "-echo", "-echoe", "-echok", "-onlcr", "-ixon", "-ixoff",
            "-crtscts", "min", "0", "time", "2",
        ])
        .status()
        .map_err(|e| format!("failed to run stty on {tty}: {e}"))?;
    if !status.success() {
        return Err(format!("stty on {tty} exited with {status}"));
    }
    Ok(())
}

struct SerialSession {
    tty: String,
    writer: std::fs::File,
    rx: Receiver<Result<Vec<u8>, String>>,
    pending: Vec<u8>,
    stop: Arc<AtomicBool>,
    reader_thread: Option<JoinHandle<()>>,
}

impl SerialSession {
    fn open(tty: &str) -> Result<Self, String> {
        configure_tty(tty)?;
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .open(tty)
            .map_err(|e| format!("failed to open {tty}: {e}"))?;
        let mut reader = file
            .try_clone()
            .map_err(|e| format!("failed to clone {tty} fd: {e}"))?;
        let stop = Arc::new(AtomicBool::new(false));
        let stop_clone = Arc::clone(&stop);
        let (tx, rx) = mpsc::channel::<Result<Vec<u8>, String>>();
        let reader_thread = thread::spawn(move || {
            let mut buf = [0u8; 512];
            while !stop_clone.load(Ordering::Relaxed) {
                match reader.read(&mut buf) {
                    Ok(0) => {
                        // With stty min=0 time=2, 0 means a 200ms read timeout.
                        continue;
                    }
                    Ok(n) => {
                        if tx.send(Ok(buf[..n].to_vec())).is_err() {
                            break;
                        }
                    }
                    Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
                    Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => continue,
                    Err(e) => {
                        let _ = tx.send(Err(format!("read error: {e}")));
                        break;
                    }
                }
            }
        });
        Ok(Self {
            tty: tty.to_string(),
            writer: file,
            rx,
            pending: Vec::new(),
            stop,
            reader_thread: Some(reader_thread),
        })
    }

    fn drain(&mut self) {
        self.pending.clear();
        while self.rx.try_recv().is_ok() {}
    }

    fn send_command(&mut self, line: &str, timeout: Duration) -> Result<CommandOutcome, String> {
        validate_command_line(line)?;
        let kind = CommandKind::classify(line)
            .ok_or_else(|| format!("unrecognized Stage-N1 command: {line:?}"))?;
        self.drain();

        let payload = format!("{line}\n");
        self.writer
            .write_all(payload.as_bytes())
            .and_then(|()| self.writer.flush())
            .map_err(|e| format!("failed to write command to {}: {e}", self.tty))?;

        let deadline = Instant::now() + timeout;
        let mut acc = ReplyAccumulator::new(kind);

        loop {
            let now = Instant::now();
            if now >= deadline {
                return Err(format!("timed out after {timeout:?} waiting for {line:?}"));
            }
            let wait = (deadline - now).min(Duration::from_millis(500));
            match self.rx.recv_timeout(wait) {
                Ok(Ok(chunk)) => {
                    self.pending.extend_from_slice(&chunk);
                    while let Some(pos) = self.pending.iter().position(|&b| b == b'\n') {
                        let line_bytes: Vec<u8> = self.pending.drain(..=pos).collect();
                        let text = String::from_utf8_lossy(&line_bytes[..line_bytes.len() - 1]);
                        if acc.push_line(&text) {
                            return Ok(acc.finish());
                        }
                    }
                }
                Ok(Err(e)) => return Err(e),
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => {
                    return Err("serial reader thread disconnected".to_string());
                }
            }
        }
    }
}

impl Drop for SerialSession {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
        if let Some(handle) = self.reader_thread.take() {
            let _ = handle.join();
        }
    }
}

fn send_command(tty: &str, line: &str, timeout: Duration) -> Result<CommandOutcome, String> {
    let mut session = SerialSession::open(tty)?;
    session.send_command(line, timeout)
}

fn print_outcome(outcome: &CommandOutcome) {
    for line in &outcome.lines {
        println!("{line}");
    }
    if outcome.truncated {
        eprintln!("[harness] warning: output truncated at 256KiB");
    }
    if outcome.timed_out {
        eprintln!("[harness] warning: command timed out at 30s on target");
    }
    if let Some(err) = &outcome.error {
        eprintln!("[harness] target error: {err}");
    }
    let _ = std::io::stdout().flush();
}

fn run_section(
    session: &mut SerialSession,
    title: &str,
    cmd: &str,
    timeout: Duration,
) -> Result<bool, String> {
    println!("=== {title} ===");
    let _ = std::io::stdout().flush();
    let out = session.send_command(cmd, timeout)?;
    print_outcome(&out);
    if let Some(rc) = out.exit_code {
        println!("--- rc={rc} ---");
        let _ = std::io::stdout().flush();
        Ok(rc == 0 && out.error.is_none())
    } else {
        Ok(out.error.is_none())
    }
}

fn run_probe(tty: &str, timeout: Duration) -> Result<(), String> {
    let mut session = SerialSession::open(tty)?;
    // Send one newline to clear any partial line left in PID 1's buffer.
    let _ = session.writer.write_all(b"\n");
    let _ = session.writer.flush();
    thread::sleep(Duration::from_millis(200));
    session.drain();
    let probes = [
        ("PING", "PING"),
        ("STATUS", "STATUS"),
        ("WDT", "WDT"),
        ("MEM", "MEM"),
        ("BUS", "BUS"),
        ("UNAME_CMDLINE", "SH uname -a; cat /proc/cmdline; cat /proc/consoles 2>/dev/null || true"),
        ("MOUNTS_MTD", "SH cat /proc/mounts; echo ---; cat /proc/mtd 2>/dev/null || echo NO_PROC_MTD"),
        ("MODULES", "SH cat /proc/modules; echo ---; ls -la /lib/modules /lib/modules/* 2>/dev/null || true"),
        ("USB_SYSFS", "SH ls -la /sys/class/udc /sys/class/usb_role /sys/class/typec 2>&1; echo ---; for p in /sys/class/udc/*/state /sys/class/usb_role/*/role; do [ -e \"$p\" ] && echo \"$p=$(cat $p)\"; done"),
        ("CONFIGFS", "SH find /sys/kernel/config/usb_gadget -maxdepth 4 -ls 2>&1; echo ---; for f in /sys/kernel/config/usb_gadget/*/UDC /sys/kernel/config/usb_gadget/*/idVendor /sys/kernel/config/usb_gadget/*/idProduct; do [ -e \"$f\" ] && echo \"$f=$(cat $f)\"; done"),
        ("NET_LINKS", "SH ip addr show 2>&1; echo ---; ip link show 2>&1"),
        ("WATCHDOGS", "SH ls -la /dev/watchdog* /sys/class/watchdog/* 2>&1"),
        ("BINARIES", "SH for b in reboot poweroff insmod rmmod modprobe ip udhcpd busybox stty timeout setsid nohup telnetd; do echo \"$b=$(command -v $b 2>/dev/null || echo missing)\"; done; echo ---; busybox --list | tr '\\n' ' '; echo"),
        ("PS", "SH ps 2>&1"),
        ("L3B_START", "SH cat /etc/l3b-start.sh 2>&1"),
        ("IPHONE_FILES", "SH find / /mnt/rootfs /mnt/runtime -maxdepth 5 \\( -name '*iphone*.ko' -o -name 'carlinkit*' -o -name 'catplay_c2a' \\) 2>/dev/null | head -n 40"),
    ];
    for (title, cmd) in probes {
        if let Err(e) = run_section(&mut session, title, cmd, timeout) {
            eprintln!("[harness] section {title} failed: {e}");
        }
    }
    Ok(())
}

fn wait_acm(tty: &str, timeout: Duration) -> Result<(), String> {
    let deadline = Instant::now() + timeout;
    let path = Path::new(tty);
    loop {
        if Instant::now() >= deadline {
            return Err(format!("timed out waiting for {tty} to respond to PING"));
        }
        if path.exists() {
            if let Ok(out) = send_command(tty, "PING", Duration::from_secs(3)) {
                if out.error.is_none() && out.lines.iter().any(|l| l.starts_with("PONG ")) {
                    print_outcome(&out);
                    return Ok(());
                }
            }
        }
        thread::sleep(Duration::from_millis(500));
    }
}

fn parse_timeout(args: &[String]) -> Result<(Duration, Vec<String>), String> {
    let mut timeout = DEFAULT_TIMEOUT_SECS;
    let mut rest = Vec::new();
    let mut i = 0;
    while i < args.len() {
        if args[i] == "--timeout" {
            let val = args
                .get(i + 1)
                .ok_or_else(|| "--timeout requires a value in seconds".to_string())?;
            timeout = val
                .parse::<u64>()
                .map_err(|e| format!("invalid --timeout {val:?}: {e}"))?;
            i += 2;
        } else {
            rest.push(args[i].clone());
            i += 1;
        }
    }
    Ok((Duration::from_secs(timeout), rest))
}

fn run_checked_output(program: &str, args: &[&str]) -> Result<String, String> {
    let out = Command::new(program)
        .args(args)
        .output()
        .map_err(|e| format!("failed to run {program}: {e}"))?;
    let stdout = String::from_utf8_lossy(&out.stdout).to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    if !out.status.success() {
        return Err(format!(
            "{program} {:?} exited {}: {}{}",
            args, out.status, stdout, stderr
        ));
    }
    Ok(stdout)
}

fn verify_sha256(path: &Path, expected: &str) -> Result<(), String> {
    let path_str = path
        .to_str()
        .ok_or_else(|| format!("non-UTF-8 path: {}", path.display()))?;
    let out = run_checked_output("sha256sum", &["--", path_str])?;
    let actual = out
        .split_whitespace()
        .next()
        .ok_or_else(|| format!("unexpected sha256sum output for {path_str}: {out:?}"))?;
    if !actual.eq_ignore_ascii_case(expected) {
        return Err(format!(
            "SHA-256 mismatch for {path_str}: got {actual}, expected {expected}"
        ));
    }
    Ok(())
}

fn wait_usb(vidpid: &str, timeout: Duration) -> Result<(), String> {
    let target = vidpid.to_ascii_lowercase();
    let deadline = Instant::now() + timeout;
    loop {
        let out = run_checked_output("lsusb", &[])?;
        for line in out.lines() {
            if line.to_ascii_lowercase().contains(&target) {
                println!("{line}");
                let _ = std::io::stdout().flush();
                return Ok(());
            }
        }
        if Instant::now() >= deadline {
            return Err(format!("timed out waiting for USB {vidpid}"));
        }
        thread::sleep(Duration::from_millis(250));
    }
}

fn wait_acm_gone(tty: &str, timeout: Duration) -> Result<(), String> {
    let path = Path::new(tty);
    let deadline = Instant::now() + timeout;
    loop {
        if !path.exists() {
            println!("GONE {tty}");
            let _ = std::io::stdout().flush();
            return Ok(());
        }
        if Instant::now() >= deadline {
            return Err(format!("timed out waiting for {tty} to disappear"));
        }
        thread::sleep(Duration::from_millis(200));
    }
}

fn xfel_read32(xfel: &str, addr: u32) -> Result<u32, String> {
    let addr_str = format!("0x{addr:08x}");
    let out = run_checked_output(xfel, &["read32", &addr_str])?;
    let token = out.trim().to_ascii_lowercase();
    let hex = token.strip_prefix("0x").unwrap_or(&token);
    u32::from_str_radix(hex, 16)
        .map_err(|e| format!("failed to parse xfel read32 {addr_str} output {out:?}: {e}"))
}

fn xfel_check_version(xfel: &str) -> Result<String, String> {
    let ver = run_checked_output(xfel, &["version"])?.trim().to_string();
    if !ver.starts_with("AWUSBFEX ID=0x00188600(") {
        return Err(format!("unexpected FEL ROM version: {ver:?}"));
    }
    Ok(ver)
}

fn fel_reload(xfel: &str, pinned_dir: &str) -> Result<(), String> {
    let dir = Path::new(pinned_dir);
    let spl = dir.join("sunxi-spl.bin");
    let uboot = dir.join("u-boot.bin");
    let fit = dir.join("stage-n1-ram-preview.fit");

    verify_sha256(&spl, PINNED_SPL_SHA256)?;
    verify_sha256(&uboot, PINNED_UBOOT_SHA256)?;
    verify_sha256(&fit, PINNED_STAGE_N1_FIT_SHA256)?;
    println!("FEL_ARTIFACTS_OK spl={PINNED_SPL_SHA256} uboot={PINNED_UBOOT_SHA256} fit={PINNED_STAGE_N1_FIT_SHA256}");

    wait_usb("1f3a:efe8", Duration::from_secs(20))?;
    let ver1 = xfel_check_version(xfel)?;
    println!("FEL_VERSION_1 {ver1}");

    let w4 = xfel_read32(xfel, 0x0002_0004)?;
    let w8 = xfel_read32(xfel, 0x0002_0008)?;
    let w28 = xfel_read32(xfel, 0x0002_0028)?;
    println!("FEL_SRAM w4=0x{w4:08x} w8=0x{w8:08x} w28=0x{w28:08x}");
    if w4 == 0x3043_4f54 && w8 == 0x484c_472e {
        return Err("unexpected TOC0 SRAM boot media".to_string());
    }
    if w4 == 0x4e4f_4765 && w8 == 0x3054_422e {
        let media = w28 & 0xff;
        if !matches!(media, 0 | 1 | 2 | 3 | 4 | 16 | 18) {
            return Err(format!("unexpected eGON boot media: {media}"));
        }
    }

    let spl_str = spl
        .to_str()
        .ok_or_else(|| "non-UTF-8 spl path".to_string())?;
    let uboot_str = uboot
        .to_str()
        .ok_or_else(|| "non-UTF-8 uboot path".to_string())?;
    let fit_str = fit
        .to_str()
        .ok_or_else(|| "non-UTF-8 fit path".to_string())?;

    let _ = run_checked_output(xfel, &["write", "0x28000", spl_str])?;
    let _ = run_checked_output(xfel, &["exec", "0x28000"])?;
    thread::sleep(Duration::from_secs(1));

    let ver2 = xfel_check_version(xfel)?;
    println!("FEL_SPL_RETURNED {ver2}");

    for offset in (0u32..0x60).step_by(4) {
        let addr = 0x40f0_0000u32 + offset;
        let expected = cpramv01_expected_word(offset);
        let actual = xfel_read32(xfel, addr)?;
        if actual != expected {
            return Err(format!(
                "CPRAMv01 handoff mismatch at 0x{addr:08x}: got 0x{actual:08x}, expected 0x{expected:08x}"
            ));
        }
    }
    println!("FEL_HANDOFF_OK CPRAMv01");

    let _ = run_checked_output(xfel, &["write", "0x41000000", fit_str])?;
    let _ = run_checked_output(xfel, &["write", "0x42000000", uboot_str])?;
    let _ = run_checked_output(xfel, &["exec", "0x42000000"])?;
    println!("FEL_BOOT_DISPATCHED");
    Ok(())
}

const PINNED_XFEL_SHA256: &str =
    "bfd0b9ba29dff879695223dd38a19afec0cb5ad0c051d67efc5f9db23669bd12";
const PINNED_FLASHER_HELPER_SHA256: &str =
    "7555b3b7a1204218d4146ae15a4ee400ebf4adabfc488360e0e431110f7cae0d";
const PINNED_FLASHER_UBOOT_SHA256: &str =
    "7cde14ea4d130cc5d16669bd3d9feae473710665121c8a6c188f064cdc7263f1";
const PINNED_FLASHER_UBOOT_BYTES: u64 = 221_432;
const PINNED_FLASHER_FIT_SHA256: &str =
    "944b31efe954a2490fd6115d14210ca33d40a95c1fb0bcbec178bb46fe92def4";

fn sha256_of(path: &Path) -> Result<String, String> {
    let path_str = path
        .to_str()
        .ok_or_else(|| format!("non-UTF-8 path: {}", path.display()))?;
    let out = run_checked_output("sha256sum", &["--", path_str])?;
    out.split_whitespace()
        .next()
        .map(ToString::to_string)
        .ok_or_else(|| format!("unexpected sha256sum output for {path_str}: {out:?}"))
}

fn flasher_boot(
    xfel: &str,
    helper: &str,
    proper: &str,
    fit: &str,
    out_dir: &str,
) -> Result<(), String> {
    use std::os::unix::fs::PermissionsExt;

    verify_sha256(Path::new(xfel), PINNED_XFEL_SHA256)?;
    verify_sha256(Path::new(helper), PINNED_FLASHER_HELPER_SHA256)?;
    verify_sha256(Path::new(proper), PINNED_FLASHER_UBOOT_SHA256)?;
    verify_sha256(Path::new(fit), PINNED_FLASHER_FIT_SHA256)?;

    let out = Path::new(out_dir);
    std::fs::create_dir_all(out).map_err(|e| format!("cannot create {out_dir}: {e}"))?;
    let _ = std::fs::set_permissions(out, std::fs::Permissions::from_mode(0o700));

    // Volatile FEL uEnv import: override bootcmd so U-Boot boots the flasher
    // FIT from RAM and never executes catplay_ab_boot / reads NAND.
    let uenv_bytes = b"bootcmd=setenv bootargs rdinit=/init; setenv bootdelay 0; setenv bootm_low 40000000; setenv bootm_size 02000000; setenv bootm_mapsize 02000000; setenv initrd_high 42000000; setenv fdt_high 42000000; setenv verify yes; bootm 0x41000000";
    let uenv_path = out.join("uEnv.txt");
    std::fs::write(&uenv_path, uenv_bytes)
        .map_err(|e| format!("cannot write {}: {e}", uenv_path.display()))?;

    let mut header = [0u8; 96];
    header[0x14..0x18].copy_from_slice(b"SPL\x03");
    header[0x18..0x1c].copy_from_slice(&0x40e0_0000u32.to_le_bytes());
    header[0x1c..0x20].copy_from_slice(&(uenv_bytes.len() as u32).to_le_bytes());
    header[0x24..0x28].copy_from_slice(&64u32.to_le_bytes());
    let header_path = out.join("fel-header.bin");
    std::fs::write(&header_path, header)
        .map_err(|e| format!("cannot write {}: {e}", header_path.display()))?;

    let helper_size = std::fs::metadata(helper)
        .map_err(|e| format!("cannot stat {helper}: {e}"))?
        .len();
    let fit_size = std::fs::metadata(fit)
        .map_err(|e| format!("cannot stat {fit}: {e}"))?
        .len();
    let proper_size = std::fs::metadata(proper)
        .map_err(|e| format!("cannot stat {proper}: {e}"))?
        .len();
    if helper_size != 0xc000 {
        return Err(format!("helper SPL must be 0xc000 bytes, got {helper_size}"));
    }

    let uenv_sha = sha256_of(&uenv_path)?;
    let header_sha = sha256_of(&header_path)?;
    println!(
        "FLASHER_ARTIFACTS_OK helper={PINNED_FLASHER_HELPER_SHA256} proper={PINNED_FLASHER_UBOOT_SHA256} fit={PINNED_FLASHER_FIT_SHA256} uenv_sha={uenv_sha} header_sha={header_sha}"
    );

    let helper_str = helper.to_string();
    let proper_str = proper.to_string();
    let fit_str = fit.to_string();
    let helper_rb = out.join("rb-helper.bin");
    let handoff_rb = out.join("rb-handoff.bin");
    let uenv_rb = out.join("rb-uEnv.bin");
    let header_rb = out.join("rb-header.bin");
    let fit_rb = out.join("rb-fit.bin");
    let proper_rb = out.join("rb-proper.bin");
    for p in [&helper_rb, &handoff_rb, &uenv_rb, &header_rb, &fit_rb, &proper_rb] {
        let _ = std::fs::remove_file(p);
    }

    wait_usb("1f3a:efe8", Duration::from_secs(20))?;
    let ver1 = xfel_check_version(xfel)?;
    println!("FEL_VERSION_1 {ver1}");

    let _ = run_checked_output(xfel, &["write", "0x28000", &helper_str])?;
    let helper_rb_str = helper_rb.to_string_lossy().into_owned();
    let _ = run_checked_output(xfel, &["read", "0x28000", "0xc000", &helper_rb_str])?;
    verify_sha256(&helper_rb, PINNED_FLASHER_HELPER_SHA256)?;
    println!("READBACK_OK helper={PINNED_FLASHER_HELPER_SHA256}");
    let _ = run_checked_output(xfel, &["exec", "0x28000"])?;
    thread::sleep(Duration::from_secs(1));
    let ver2 = xfel_check_version(xfel)?;
    println!("FEL_SPL_RETURNED {ver2}");
    for offset in (0u32..0x60).step_by(4) {
        let addr = 0x40f0_0000u32 + offset;
        let expected = cpramv01_expected_word(offset);
        let actual = xfel_read32(xfel, addr)?;
        if actual != expected {
            return Err(format!(
                "CPRAMv01 handoff mismatch at 0x{addr:08x}: got 0x{actual:08x}, expected 0x{expected:08x}"
            ));
        }
    }
    println!("FEL_HANDOFF_OK CPRAMv01");

    let uenv_str = uenv_path.to_string_lossy().into_owned();
    let header_str = header_path.to_string_lossy().into_owned();
    let uenv_len_hex = format!("0x{:x}", uenv_bytes.len());
    let _ = run_checked_output(xfel, &["write", "0x40e00000", &uenv_str])?;
    let uenv_rb_str = uenv_rb.to_string_lossy().into_owned();
    let _ = run_checked_output(xfel, &["read", "0x40e00000", &uenv_len_hex, &uenv_rb_str])?;
    if sha256_of(&uenv_rb)? != uenv_sha {
        return Err("uEnv readback hash mismatch".to_string());
    }
    println!("READBACK_OK uEnv sha256={uenv_sha} len={}", uenv_bytes.len());
    let _ = run_checked_output(xfel, &["write", "0x20000", &header_str])?;
    let header_rb_str = header_rb.to_string_lossy().into_owned();
    let _ = run_checked_output(xfel, &["read", "0x20000", "0x60", &header_rb_str])?;
    verify_sha256(&header_rb, &header_sha)?;
    println!("READBACK_OK header sha256={header_sha} len=96");

    let _ = run_checked_output(xfel, &["write", "0x41000000", &fit_str])?;
    let fit_len_hex = format!("0x{fit_size:x}");
    let fit_rb_str = fit_rb.to_string_lossy().into_owned();
    let _ = run_checked_output(xfel, &["read", "0x41000000", &fit_len_hex, &fit_rb_str])?;
    verify_sha256(&fit_rb, PINNED_FLASHER_FIT_SHA256)?;
    println!("READBACK_OK flasher_fit={PINNED_FLASHER_FIT_SHA256} len={fit_size}");

    let _ = run_checked_output(xfel, &["write", "0x42000000", &proper_str])?;
    let proper_len_hex = format!("0x{proper_size:x}");
    let proper_rb_str = proper_rb.to_string_lossy().into_owned();
    let _ = run_checked_output(
        xfel,
        &["read", "0x42000000", &proper_len_hex, &proper_rb_str],
    )?;
    verify_sha256(&proper_rb, PINNED_FLASHER_UBOOT_SHA256)?;
    println!("READBACK_OK proper={PINNED_FLASHER_UBOOT_SHA256} len={proper_size}");

    let _ = run_checked_output(xfel, &["exec", "0x42000000"])?;
    println!("FLASHER_BOOT_DISPATCHED proper=0x42000000 fit=0x41000000");
    Ok(())
}

// The ARM zImage decompresses to physical 0x40008000..~0x40859000 (including
// BSS) and then self-relocates its compressed image, stack and 64 KiB malloc
// area to ~0x40859400..~0x40bf4000. PHRAM therefore starts above that
// footprint. The test DTB/uEnv live between PHRAM and the FIT. U-Boot proper
// is built with CONFIG_PRE_CONSOLE_BUFFER=y and
// CONFIG_PRE_CON_BUF_ADDR=0x4f000000; on 64 MiB DRAM that address aliases to
// 0x43000000, so early pre-console writes corrupt any FIT spanning that
// address. Keep the 12.6 MiB rev/4 FIT at 0x42100000 (ending ~0x42d0d4f3,
// ~3 MiB below the alias, and above the ~0x42049a18 end of U-Boot proper+BSS).
// The test FIT's embedded FDT image uses 0x43200000 (above the alias and the
// FIT; the production FDT load 0x43000000 would overlap), while the external
// test DTB stays at 0x41900000. Initrd/FDT relocate above the FIT just below
// the relocated U-Boot reserve at ~0x43c84000.
const PHRAM_REGION_START: u32 = 0x40c4_0000;
const PHRAM_REGION_SIZE: usize = 0xbc_0000; // 11.75 MiB = 94 x 128 KiB PEBs
const PHRAM_ERASE_SIZE: u32 = 0x2_0000;
const PHRAM_FIT_ADDR: u32 = 0x4210_0000;
const PHRAM_PRECON_ALIAS_START: u32 = 0x4300_0000;
const PHRAM_FIT_FDT_ADDR: u32 = 0x4320_0000;
const PHRAM_DTB_ADDR: u32 = 0x4190_0000;
const PHRAM_UENV_ADDR: u32 = 0x41a0_0000;
const PHRAM_PROPER_ADDR: u32 = 0x4200_0000;
const PHRAM_FIT_MAX: usize = 0x0100_0000;
const PHRAM_UENV_MAX: usize = 0x10_0000;
const PHRAM_DTB_MAX: usize = 0x10_0000;
const PHRAM_CMDLINE: &str =
    "console=ttyS0,115200 root=/dev/initrd rootfstype=erofs ro phram.phram=persist,0x40c40000,0xbc0000,0x20000";
const PHRAM_UBOOT_LOW: u32 = 0x43c8_4000;

fn find_matching_brace(text: &str, open: usize) -> Result<usize, String> {
    let bytes = text.as_bytes();
    if bytes.get(open) != Some(&b'{') {
        return Err(format!("expected '{{' at byte {open}"));
    }
    let mut depth = 0usize;
    let mut in_string = false;
    let mut escaped = false;
    for (idx, &b) in bytes.iter().enumerate().skip(open) {
        if in_string {
            if escaped {
                escaped = false;
            } else if b == b'\\' {
                escaped = true;
            } else if b == b'"' {
                in_string = false;
            }
            continue;
        }
        if b == b'"' {
            in_string = true;
        } else if b == b'{' {
            depth += 1;
        } else if b == b'}' {
            depth -= 1;
            if depth == 0 {
                return Ok(idx);
            }
        }
    }
    Err("unbalanced braces in DTS".to_string())
}

fn find_node_block(text: &str, node_name: &str) -> Result<(usize, usize), String> {
    let needle = format!("{node_name} {{");
    let start = text
        .find(&needle)
        .ok_or_else(|| format!("DTS node {node_name:?} not found"))?;
    if text[..start].contains(needle.as_str()) {
        return Err(format!("DTS node {node_name:?} appears multiple times"));
    }
    let open = start + needle.len() - 1;
    let end = find_matching_brace(text, open)?;
    Ok((start, end))
}

/// Transform a decompiled product DTS into the RAM-only test variant: disable
/// the SPI0 NAND controller, add the PHRAM reserved-memory region, and carry
/// the normal-path test cmdline in /chosen/bootargs.
fn transform_phram_dts(dts: &str) -> Result<String, String> {
    let mut out = dts.to_string();

    let (spi_start, spi_end) = find_node_block(&out, "spi@4025000")?;
    let spi_block = &out[spi_start..=spi_end];
    let status_ok = "status = \"okay\";";
    let rel = spi_block
        .find(status_ok)
        .ok_or_else(|| "spi@4025000 status property missing".to_string())?;
    let abs = spi_start + rel;
    out.replace_range(abs..abs + status_ok.len(), "status = \"disabled\";");

    let (chosen_start, chosen_end) = find_node_block(&out, "chosen")?;
    let chosen_block = &out[chosen_start..=chosen_end];
    let bootargs_prefix = "bootargs = \"";
    let rel = chosen_block
        .find(bootargs_prefix)
        .ok_or_else(|| "chosen bootargs property missing".to_string())?;
    let value_start = chosen_start + rel + bootargs_prefix.len();
    let value_end_rel = out[value_start..=chosen_end]
        .find("\";")
        .ok_or_else(|| "chosen bootargs terminator missing".to_string())?;
    let value_end = value_start + value_end_rel;
    out.replace_range(value_start..value_end, PHRAM_CMDLINE);

    let root_close = out
        .rfind("\n};")
        .ok_or_else(|| "root node terminator not found".to_string())?;
    let reserved = format!(
        "\n\treserved-memory {{\n\t\t#address-cells = <0x01>;\n\t\t#size-cells = <0x01>;\n\t\tranges;\n\n\t\tphram-persist@{start:08x} {{\n\t\t\treg = <0x{start:08x} 0x{size:08x}>;\n\t\t\tno-map;\n\t\t}};\n\t}};\n",
        start = PHRAM_REGION_START,
        size = PHRAM_REGION_SIZE
    );
    out.insert_str(root_close, &reserved);
    Ok(out)
}

fn make_phram_dtb(dtc: &str, product_dtb: &str, out_dtb: &str) -> Result<(), String> {
    let out_path = Path::new(out_dtb);
    let dts_path = out_path.with_extension("dts");
    let product_path = Path::new(product_dtb);
    let dts_str = dts_path
        .to_str()
        .ok_or_else(|| "non-UTF-8 DTS output path".to_string())?;
    let product_str = product_dtb.to_string();
    let out_str = out_dtb.to_string();

    run_checked_output(dtc, &["-I", "dtb", "-O", "dts", "-o", dts_str, &product_str])?;
    let decompiled = fs::read_to_string(&dts_path)
        .map_err(|e| format!("cannot read {}: {e}", dts_path.display()))?;
    let transformed = transform_phram_dts(&decompiled)?;
    fs::write(&dts_path, transformed)
        .map_err(|e| format!("cannot write {}: {e}", dts_path.display()))?;
    run_checked_output(dtc, &["-I", "dts", "-O", "dtb", "-o", &out_str, dts_str])?;

    let product_sha = sha256_of(product_path)?;
    let out_sha = sha256_of(out_path)?;
    let out_len = fs::metadata(out_path)
        .map_err(|e| format!("cannot stat {out_dtb}: {e}"))?
        .len();
    if out_len == 0 || out_len as usize > PHRAM_DTB_MAX {
        return Err(format!("test DTB size {out_len} outside 1..={PHRAM_DTB_MAX}"));
    }
    if product_sha == out_sha {
        return Err("test DTB did not change from product DTB".to_string());
    }
    println!(
        "PHRAM_DTB_OK product_dtb={product_sha} test_dtb={out_sha} dts={} len={out_len}",
        dts_path.display()
    );
    Ok(())
}

fn validate_fit_layout(fit_addr: u32, fit_size: usize) -> Result<(), String> {
    let fit_end = fit_addr as usize + fit_size;
    if fit_end > PHRAM_PRECON_ALIAS_START as usize {
        return Err(format!(
            "FIT 0x{fit_addr:08x}..0x{fit_end:08x} spans pre-console alias 0x{PHRAM_PRECON_ALIAS_START:08x} (CONFIG_PRE_CON_BUF_ADDR=0x4f000000 on 64 MiB DRAM)"
        ));
    }
    Ok(())
}

fn phram_boot(
    xfel: &str,
    helper: &str,
    proper: &str,
    fit: &str,
    persist_ubi: &str,
    test_dtb: &str,
    out_dir: &str,
) -> Result<(), String> {
    use std::os::unix::fs::PermissionsExt;

    verify_sha256(Path::new(xfel), PINNED_XFEL_SHA256)?;
    verify_sha256(Path::new(helper), PINNED_FLASHER_HELPER_SHA256)?;

    let out = Path::new(out_dir);
    fs::create_dir_all(out).map_err(|e| format!("cannot create {out_dir}: {e}"))?;
    let _ = fs::set_permissions(out, fs::Permissions::from_mode(0o700));

    let helper_sha = PINNED_FLASHER_HELPER_SHA256.to_string();
    let proper_sha = sha256_of(Path::new(proper))?;
    let fit_sha = sha256_of(Path::new(fit))?;
    let persist_sha = sha256_of(Path::new(persist_ubi))?;
    let dtb_sha = sha256_of(Path::new(test_dtb))?;

    verify_sha256(Path::new(proper), PINNED_FLASHER_UBOOT_SHA256)?;
    let helper_size = fs::metadata(helper)
        .map_err(|e| format!("cannot stat {helper}: {e}"))?
        .len();
    let proper_size = fs::metadata(proper)
        .map_err(|e| format!("cannot stat {proper}: {e}"))?
        .len();
    let fit_size = fs::metadata(fit)
        .map_err(|e| format!("cannot stat {fit}: {e}"))?
        .len() as usize;
    let dtb_size = fs::metadata(test_dtb)
        .map_err(|e| format!("cannot stat {test_dtb}: {e}"))?
        .len() as usize;
    if helper_size != 0xc000 {
        return Err(format!("helper SPL must be 0xc000 bytes, got {helper_size}"));
    }
    if proper_size != PINNED_FLASHER_UBOOT_BYTES {
        return Err(format!(
            "proper U-Boot must be {PINNED_FLASHER_UBOOT_BYTES} bytes, got {proper_size}"
        ));
    }
    if fit_size == 0 || fit_size > PHRAM_FIT_MAX {
        return Err(format!("FIT size {fit_size} outside 1..={PHRAM_FIT_MAX}"));
    }
    validate_fit_layout(PHRAM_FIT_ADDR, fit_size)?;
    if PHRAM_FIT_ADDR as usize + fit_size > PHRAM_FIT_FDT_ADDR as usize {
        return Err("FIT would collide with test FIT embedded FDT load address".to_string());
    }
    // Note: the pre-console alias guard above is checked first; FIT_FDT_ADDR
    // (0x43200000) sits beyond that alias boundary on purpose.
    if PHRAM_FIT_ADDR as usize + fit_size > PHRAM_UBOOT_LOW as usize {
        return Err("FIT would collide with relocated U-Boot".to_string());
    }
    if dtb_size == 0 || dtb_size > PHRAM_DTB_MAX {
        return Err(format!("test DTB size {dtb_size} outside 1..={PHRAM_DTB_MAX}"));
    }

    let persist = fs::read(persist_ubi).map_err(|e| format!("cannot read {persist_ubi}: {e}"))?;
    if persist.is_empty() || persist.len() > PHRAM_REGION_SIZE {
        return Err(format!(
            "persist.ubi size {} outside 1..={PHRAM_REGION_SIZE}",
            persist.len()
        ));
    }
    if persist.len() % PHRAM_ERASE_SIZE as usize != 0 {
        return Err(format!(
            "persist.ubi size {} is not a multiple of PEB size {PHRAM_ERASE_SIZE}",
            persist.len()
        ));
    }
    let mut padded = vec![0xffu8; PHRAM_REGION_SIZE];
    padded[..persist.len()].copy_from_slice(&persist);
    let persist_padded_path = out.join("persist-phram-94peb.bin");
    fs::write(&persist_padded_path, &padded)
        .map_err(|e| format!("cannot write {}: {e}", persist_padded_path.display()))?;
    let persist_padded_sha = sha256_of(&persist_padded_path)?;
    println!(
        "PHRAM_PERSIST padded_sha={persist_padded_sha} raw_sha={persist_sha} raw_len={} pad_len={PHRAM_REGION_SIZE}",
        persist.len()
    );

    let uenv_string = format!(
        "bootcmd=setenv bootargs {PHRAM_CMDLINE}; setenv bootdelay 0; setenv bootm_low 40000000; setenv bootm_size 02000000; setenv bootm_mapsize 02000000; setenv initrd_high 43c00000; setenv fdt_high 43c00000; setenv verify yes; bootm 0x{PHRAM_FIT_ADDR:08x}:kernel-1 0x{PHRAM_FIT_ADDR:08x}:ramdisk-1 0x{PHRAM_DTB_ADDR:08x}"
    );
    let uenv_bytes = uenv_string.as_bytes();
    if uenv_bytes.len() > PHRAM_UENV_MAX {
        return Err(format!("uEnv size {} exceeds {PHRAM_UENV_MAX}", uenv_bytes.len()));
    }
    let uenv_path = out.join("uEnv.txt");
    fs::write(&uenv_path, uenv_bytes)
        .map_err(|e| format!("cannot write {}: {e}", uenv_path.display()))?;

    let mut header = [0u8; 96];
    header[0x14..0x18].copy_from_slice(b"SPL\x03");
    header[0x18..0x1c].copy_from_slice(&PHRAM_UENV_ADDR.to_le_bytes());
    header[0x1c..0x20].copy_from_slice(&(uenv_bytes.len() as u32).to_le_bytes());
    header[0x24..0x28].copy_from_slice(&64u32.to_le_bytes());
    let header_path = out.join("fel-header.bin");
    fs::write(&header_path, header)
        .map_err(|e| format!("cannot write {}: {e}", header_path.display()))?;

    let uenv_sha = sha256_of(&uenv_path)?;
    let header_sha = sha256_of(&header_path)?;
    println!(
        "PHRAM_ARTIFACTS_OK helper={helper_sha} proper={proper_sha} fit={fit_sha} persist_raw={persist_sha} persist_padded={persist_padded_sha} dtb={dtb_sha} uenv_sha={uenv_sha} header_sha={header_sha}"
    );
    println!(
        "PHRAM_LAYOUT region=0x{PHRAM_REGION_START:08x}..0x{:08x} pebs={} erasesize=0x{PHRAM_ERASE_SIZE:x} fit=0x{PHRAM_FIT_ADDR:08x}..0x{:08x} dtb=0x{PHRAM_DTB_ADDR:08x} uenv=0x{PHRAM_UENV_ADDR:08x} proper=0x{PHRAM_PROPER_ADDR:08x}..0x{:08x}",
        PHRAM_REGION_START as usize + PHRAM_REGION_SIZE,
        PHRAM_REGION_SIZE / PHRAM_ERASE_SIZE as usize,
        PHRAM_FIT_ADDR as usize + fit_size,
        PHRAM_PROPER_ADDR as usize + proper_size as usize,
    );

    let helper_str = helper.to_string();
    let proper_str = proper.to_string();
    let fit_str = fit.to_string();
    let dtb_str = test_dtb.to_string();
    let persist_str = persist_padded_path.to_string_lossy().into_owned();
    let uenv_str = uenv_path.to_string_lossy().into_owned();
    let header_str = header_path.to_string_lossy().into_owned();
    let rb_helper = out.join("rb-helper.bin");
    let rb_handoff = out.join("rb-handoff.bin");
    let rb_uenv = out.join("rb-uEnv.bin");
    let rb_header = out.join("rb-header.bin");
    let rb_dtb = out.join("rb-dtb.bin");
    let rb_fit = out.join("rb-fit.bin");
    let rb_persist = out.join("rb-persist-phram.bin");
    let rb_proper = out.join("rb-proper.bin");
    for path in [
        &rb_helper,
        &rb_handoff,
        &rb_uenv,
        &rb_header,
        &rb_dtb,
        &rb_fit,
        &rb_persist,
        &rb_proper,
    ] {
        let _ = fs::remove_file(path);
    }

    wait_usb("1f3a:efe8", Duration::from_secs(20))?;
    let ver1 = xfel_check_version(xfel)?;
    println!("FEL_VERSION_1 {ver1}");

    let _ = run_checked_output(xfel, &["write", "0x28000", &helper_str])?;
    let rb_helper_str = rb_helper.to_string_lossy().into_owned();
    let _ = run_checked_output(xfel, &["read", "0x28000", "0xc000", &rb_helper_str])?;
    verify_sha256(&rb_helper, &helper_sha)?;
    println!("READBACK_OK helper={helper_sha}");
    let _ = run_checked_output(xfel, &["exec", "0x28000"])?;
    thread::sleep(Duration::from_secs(1));
    let ver2 = xfel_check_version(xfel)?;
    println!("FEL_SPL_RETURNED {ver2}");
    for offset in (0u32..0x60).step_by(4) {
        let addr = 0x40f0_0000u32 + offset;
        let expected = cpramv01_expected_word(offset);
        let actual = xfel_read32(xfel, addr)?;
        if actual != expected {
            return Err(format!(
                "CPRAMv01 handoff mismatch at 0x{addr:08x}: got 0x{actual:08x}, expected 0x{expected:08x}"
            ));
        }
    }
    let rb_handoff_str = rb_handoff.to_string_lossy().into_owned();
    let _ = run_checked_output(xfel, &["read", "0x40f00000", "0x60", &rb_handoff_str])?;
    println!("FEL_HANDOFF_OK CPRAMv01");

    let uenv_len_hex = format!("0x{:x}", uenv_bytes.len());
    let _ = run_checked_output(xfel, &["write", &format!("0x{PHRAM_UENV_ADDR:x}"), &uenv_str])?;
    let rb_uenv_str = rb_uenv.to_string_lossy().into_owned();
    let _ = run_checked_output(
        xfel,
        &["read", &format!("0x{PHRAM_UENV_ADDR:x}"), &uenv_len_hex, &rb_uenv_str],
    )?;
    verify_sha256(&rb_uenv, &uenv_sha)?;
    println!("READBACK_OK uEnV sha256={uenv_sha} len={}", uenv_bytes.len());

    let dtb_len_hex = format!("0x{dtb_size:x}");
    let _ = run_checked_output(xfel, &["write", &format!("0x{PHRAM_DTB_ADDR:x}"), &dtb_str])?;
    let rb_dtb_str = rb_dtb.to_string_lossy().into_owned();
    let _ = run_checked_output(
        xfel,
        &["read", &format!("0x{PHRAM_DTB_ADDR:x}"), &dtb_len_hex, &rb_dtb_str],
    )?;
    verify_sha256(&rb_dtb, &dtb_sha)?;
    println!("READBACK_OK test_dtb={dtb_sha} len={dtb_size}");

    let _ = run_checked_output(xfel, &["write", "0x20000", &header_str])?;
    let rb_header_str = rb_header.to_string_lossy().into_owned();
    let _ = run_checked_output(xfel, &["read", "0x20000", "0x60", &rb_header_str])?;
    verify_sha256(&rb_header, &header_sha)?;
    println!("READBACK_OK header sha256={header_sha} len=96");

    let fit_len_hex = format!("0x{fit_size:x}");
    let _ = run_checked_output(xfel, &["write", &format!("0x{PHRAM_FIT_ADDR:x}"), &fit_str])?;
    let rb_fit_str = rb_fit.to_string_lossy().into_owned();
    let _ = run_checked_output(
        xfel,
        &["read", &format!("0x{PHRAM_FIT_ADDR:x}"), &fit_len_hex, &rb_fit_str],
    )?;
    verify_sha256(&rb_fit, &fit_sha)?;
    println!("READBACK_OK fit={fit_sha} len={fit_size}");

    let persist_len_hex = format!("0x{PHRAM_REGION_SIZE:x}");
    let _ = run_checked_output(
        xfel,
        &["write", &format!("0x{PHRAM_REGION_START:x}"), &persist_str],
    )?;
    let rb_persist_str = rb_persist.to_string_lossy().into_owned();
    let _ = run_checked_output(
        xfel,
        &[
            "read",
            &format!("0x{PHRAM_REGION_START:x}"),
            &persist_len_hex,
            &rb_persist_str,
        ],
    )?;
    verify_sha256(&rb_persist, &persist_padded_sha)?;
    println!(
        "READBACK_OK persist_phram={persist_padded_sha} len={PHRAM_REGION_SIZE}"
    );

    let proper_len_hex = format!("0x{proper_size:x}");
    let _ = run_checked_output(
        xfel,
        &["write", &format!("0x{PHRAM_PROPER_ADDR:x}"), &proper_str],
    )?;
    let rb_proper_str = rb_proper.to_string_lossy().into_owned();
    let _ = run_checked_output(
        xfel,
        &[
            "read",
            &format!("0x{PHRAM_PROPER_ADDR:x}"),
            &proper_len_hex,
            &rb_proper_str,
        ],
    )?;
    verify_sha256(&rb_proper, &proper_sha)?;
    println!("READBACK_OK proper={proper_sha} len={proper_size}");

    let _ = run_checked_output(xfel, &["exec", &format!("0x{PHRAM_PROPER_ADDR:x}")])?;
    println!("PHRAM_BOOT_DISPATCHED proper=0x{PHRAM_PROPER_ADDR:x} fit=0x{PHRAM_FIT_ADDR:x}");
    Ok(())
}

fn make_phram_fit(
    mkimage: &str,
    test_kernel: &str,
    product_dtb: &str,
    product_erofs: &str,
    out_fit: &str,
) -> Result<(), String> {
    for (label, value) in [
        ("test kernel", test_kernel),
        ("product DTB", product_dtb),
        ("product EROFS", product_erofs),
        ("output FIT", out_fit),
    ] {
        if value.contains('"') || value.contains('\n') || value.contains('\r') {
            return Err(format!("{label} path contains unsupported characters"));
        }
    }
    let kernel_size = fs::metadata(test_kernel)
        .map_err(|e| format!("cannot stat {test_kernel}: {e}"))?
        .len();
    let dtb_size = fs::metadata(product_dtb)
        .map_err(|e| format!("cannot stat {product_dtb}: {e}"))?
        .len();
    let erofs_size = fs::metadata(product_erofs)
        .map_err(|e| format!("cannot stat {product_erofs}: {e}"))?
        .len();
    if kernel_size == 0 || dtb_size == 0 || erofs_size == 0 {
        return Err("test FIT input must be non-empty".to_string());
    }
    let its_path = Path::new(out_fit).with_extension("its");
    let its = format!(
        r#"/dts-v1/;

/ {{
        description = "V851SE PHRAM normal-path test FIT";
        #address-cells = <1>;
        images {{
                kernel-1 {{
                        description = "Linux kernel PHRAM test variant";
                        type = "kernel";
                        compression = "none";
                        data = /incbin/("{test_kernel}");
                        arch = "arm";
                        os = "linux";
                        load = <0x40008000>;
                        entry = <0x40008000>;
                        hash-1 {{
                                algo = "crc32";
                        }};
                }};
                fdt-v851se-yunlian.dtb {{
                        description = "Flattened Device Tree blob";
                        type = "flat_dt";
                        compression = "none";
                        data = /incbin/("{product_dtb}");
                        arch = "arm";
                        load = <0x43200000>;
                        hash-1 {{
                                algo = "crc32";
                        }};
                }};
                ramdisk-1 {{
                        description = "c2a-initrd-image";
                        type = "ramdisk";
                        compression = "none";
                        data = /incbin/("{product_erofs}");
                        arch = "arm";
                        os = "linux";
                        hash-1 {{
                                algo = "crc32";
                        }};
                }};
        }};
        configurations {{
                default = "conf-v851se-yunlian.dtb";
                conf-v851se-yunlian.dtb {{
                        description = "1 Linux kernel, FDT blob, ramdisk";
                        kernel = "kernel-1";
                        fdt = "fdt-v851se-yunlian.dtb";
                        compatible = "catplay,v851se-yunlian", "allwinner,v851se", "allwinner,sun8i-v853";
                        ramdisk = "ramdisk-1";
                        hash-1 {{
                                algo = "crc32";
                        }};
                }};
        }};
}};
"#
    );
    fs::write(&its_path, its)
        .map_err(|e| format!("cannot write {}: {e}", its_path.display()))?;
    let its_str = its_path
        .to_str()
        .ok_or_else(|| "non-UTF-8 FIT its path".to_string())?;
    let _ = run_checked_output(mkimage, &["-f", its_str, out_fit])?;
    let fit_sha = sha256_of(Path::new(out_fit))?;
    let fit_len = fs::metadata(out_fit)
        .map_err(|e| format!("cannot stat {out_fit}: {e}"))?
        .len();
    println!(
        "PHRAM_FIT_OK fit={fit_sha} len={fit_len} kernel={} dtb={} erofs={} its={}",
        sha256_of(Path::new(test_kernel))?,
        sha256_of(Path::new(product_dtb))?,
        sha256_of(Path::new(product_erofs))?,
        its_path.display()
    );
    Ok(())
}

fn usage() -> &'static str {
    "usage:
  v851se-usb-ram-test cmd <tty> [--timeout SECS] <CMD...>
  v851se-usb-ram-test sh <tty> [--timeout SECS] <SHELL_CMD>
  v851se-usb-ram-test probe <tty> [--timeout SECS]
  v851se-usb-ram-test wait-acm <tty> [--timeout SECS]
  v851se-usb-ram-test wait-acm-gone <tty> [--timeout SECS]
  v851se-usb-ram-test wait-usb <vid:pid> [--timeout SECS]
  v851se-usb-ram-test fel-reload <xfel-bin> <pinned-dir>
  v851se-usb-ram-test flasher-boot <xfel-bin> <helper-spl> <proper> <flasher-fit> <out-dir>
  v851se-usb-ram-test phram-dtb <dtc-bin> <product-dtb> <out-dtb>
  v851se-usb-ram-test phram-fit <mkimage-bin> <test-kernel> <product-dtb> <product-erofs> <out-fit>
  v851se-usb-ram-test phram-boot <xfel-bin> <helper-spl> <proper> <fit> <persist-ubi> <test-dtb> <out-dir>
  v851se-usb-ram-test check-vermagic <vermagic> <running-release>"
}

fn run() -> Result<ExitCode, String> {
    let args: Vec<String> = env::args().skip(1).collect();
    let Some(sub) = args.first() else {
        return Err(usage().to_string());
    };
    if sub == "check-vermagic" {
        if args.len() != 3 {
            return Err(usage().to_string());
        }
        check_vermagic(&args[1], &args[2])?;
        println!("OK vermagic matches {}", args[2].trim());
        return Ok(ExitCode::SUCCESS);
    }
    if sub == "fel-reload" {
        if args.len() != 3 {
            return Err(usage().to_string());
        }
        fel_reload(&args[1], &args[2])?;
        return Ok(ExitCode::SUCCESS);
    }
    if sub == "flasher-boot" {
        if args.len() != 6 {
            return Err(usage().to_string());
        }
        flasher_boot(&args[1], &args[2], &args[3], &args[4], &args[5])?;
        return Ok(ExitCode::SUCCESS);
    }
    if sub == "phram-dtb" {
        if args.len() != 4 {
            return Err(usage().to_string());
        }
        make_phram_dtb(&args[1], &args[2], &args[3])?;
        return Ok(ExitCode::SUCCESS);
    }
    if sub == "phram-fit" {
        if args.len() != 6 {
            return Err(usage().to_string());
        }
        make_phram_fit(&args[1], &args[2], &args[3], &args[4], &args[5])?;
        return Ok(ExitCode::SUCCESS);
    }
    if sub == "phram-boot" {
        if args.len() != 8 {
            return Err(usage().to_string());
        }
        phram_boot(&args[1], &args[2], &args[3], &args[4], &args[5], &args[6], &args[7])?;
        return Ok(ExitCode::SUCCESS);
    }
    let Some(target) = args.get(1) else {
        return Err(usage().to_string());
    };
    let (timeout, rest) = parse_timeout(&args[2..])?;

    if sub == "wait-usb" {
        wait_usb(target, timeout)?;
        return Ok(ExitCode::SUCCESS);
    }
    let tty = target;

    match sub.as_str() {
        "cmd" => {
            if rest.is_empty() {
                return Err(usage().to_string());
            }
            let line = rest.join(" ");
            let out = send_command(tty, &line, timeout)?;
            print_outcome(&out);
            if out.error.is_some() || out.timed_out {
                return Ok(ExitCode::from(1));
            }
            if let Some(rc) = out.exit_code {
                let code = u8::try_from(rc.clamp(0, 255)).unwrap_or(1);
                return Ok(ExitCode::from(code));
            }
            Ok(ExitCode::SUCCESS)
        }
        "sh" => {
            if rest.is_empty() {
                return Err(usage().to_string());
            }
            let line = format!("SH {}", rest.join(" "));
            let out = send_command(tty, &line, timeout)?;
            print_outcome(&out);
            if out.error.is_some() || out.timed_out {
                return Ok(ExitCode::from(1));
            }
            let rc = out.exit_code.unwrap_or(1);
            let code = u8::try_from(rc.clamp(0, 255)).unwrap_or(1);
            Ok(ExitCode::from(code))
        }
        "probe" => {
            run_probe(tty, timeout)?;
            Ok(ExitCode::SUCCESS)
        }
        "wait-acm" => {
            wait_acm(tty, timeout)?;
            Ok(ExitCode::SUCCESS)
        }
        "wait-acm-gone" => {
            wait_acm_gone(tty, timeout)?;
            Ok(ExitCode::SUCCESS)
        }
        _ => Err(usage().to_string()),
    }
}

fn main() -> ExitCode {
    match run() {
        Ok(code) => code,
        Err(err) => {
            eprintln!("error: {err}");
            ExitCode::from(2)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{
        PHRAM_CMDLINE, PHRAM_FIT_ADDR, PHRAM_PRECON_ALIAS_START, transform_phram_dts,
        validate_fit_layout,
    };

    const SAMPLE: &str = "/dts-v1/;
/ {
\tchosen {
\t\tbootargs = \"console=ttyS0 root=/dev/initrd ro\";
\t};

\tsoc {
\t\tspi@4025000 {
\t\t\tstatus = \"okay\";
\t\t\tflash@0 {
\t\t\t\tstatus = \"okay\";
\t\t\t};
\t\t};
\t};
};
";

    #[test]
    fn test_dtb_transform_disables_spi0_adds_reserved_memory_and_cmdline() {
        let Ok(out) = transform_phram_dts(SAMPLE) else {
            assert!(false, "transform failed");
            return;
        };
        assert!(out.contains("spi@4025000 {\n\t\t\tstatus = \"disabled\";"));
        assert!(out.contains("flash@0 {\n\t\t\t\tstatus = \"okay\";"));
        assert!(out.contains(&format!("bootargs = \"{PHRAM_CMDLINE}\";")));
        assert!(out.contains("reserved-memory {"));
        assert!(out.contains("reg = <0x40c40000 0x00bc0000>;"));
        assert!(out.contains("no-map;"));
    }

    #[test]
    fn test_dtb_transform_rejects_missing_spi_node() {
        assert!(transform_phram_dts("/dts-v1/;\n/ {\n\tchosen {\n\t\tbootargs = \"x\";\n\t};\n};\n").is_err());
    }

    #[test]
    fn test_fit_layout_rejects_preconsole_alias_overlap() {
        let max_fit = (PHRAM_PRECON_ALIAS_START - PHRAM_FIT_ADDR) as usize;
        assert!(validate_fit_layout(PHRAM_FIT_ADDR, max_fit).is_ok());
        assert!(validate_fit_layout(PHRAM_FIT_ADDR, max_fit + 1).is_err());
        assert!(validate_fit_layout(0x4240_0000, 12_637_427).is_err());
        assert!(validate_fit_layout(PHRAM_FIT_ADDR, 12_637_427).is_ok());
    }
}
