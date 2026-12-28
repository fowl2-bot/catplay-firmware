//! CLI harness for V851SE Stage-N1 CDC-ACM serial commands and read-only
//! live inspection. Uses only `std` with zero `unsafe`.

use std::env;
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
    "93b0b6d974fcd3c9cb870a62cf6666522538b9ea7b9a3ad07b129d32377e58ce";
const PINNED_FLASHER_FIT_SHA256: &str =
    "4b28ee9d5f7f6262cb5c1a26e2f0ee8a494b2cf47d9a64ecf641bec916e0d7c6";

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
