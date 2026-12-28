//! Safe userspace-on-running-Stage-N1 runner for #991.
//!
//! This runner does not enter FEL, does not initiate a normal reboot, does not touch
//! NAND/MTD/UBI, does not mount `/persist`, does not load modules and never
//! writes the USB gadget/UDC/role-switch. It stages the pinned base image
//! rootfs archive into a tmpfs, checks pinned image bytes, streams the
//! current-pin (`8fba0bf4`) compiled `catplay_c2a` and `g_iphone` kernel
//! modules over the same NCM TCP path as a verified overlay, creates a minimal
//! chroot (`/proc` and `/sys` mounted read-only, safe `/dev` nodes only), and
//! starts only the image's `/etc/init.d/catplay` service with a generated
//! no-gadget/no-radio/no-MFi-selftest config. The image's normal
//! `c2a-overlay-init`, `carlinkit-init`/`carlinkit_otalib`, D-Bus identity,
//! Dropbear, Bluetooth and radio/hostapd services are intentionally excluded.
//! Cleanup kills chrooted processes, unmounts the tmpfs, restores the host NCM
//! interface and verifies Stage-N1 USB/gadget/network state is unchanged.

use std::fmt;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::pins::{
    DeviceCommand, NCM_DEVICE_IP, NCM_HOST_ADDR_CIDR, NCM_IFACE, SERIAL_MAX_RESPONSE_BYTES,
    SERIAL_SHORT_MAX_BYTES, STAGE_N1_SERIAL_PATH, USB_COMPOSITE_VID_PID, USB_FEL_VID_PID,
    WATCHDOG_KILL_MEM_AVAILABLE_KB, WATCHDOG_MAX_LOG_BYTES,
};
use crate::protocol::{parse_sh_response, parse_status_line, ShResponse, StatusInfo};
use crate::runner::TranscriptWriter;
use crate::transport::{
    HostOps, LineRequest, SerialRequest, SerialTransport, StageSender, TransportError,
};

/// Exit code when cleanup or post-cleanup Stage-N1 verification failed.
pub const EXIT_CLEANUP_FAILED: i32 = 90;

/// Tmpfs mountpoint holding the extracted image rootfs (and then chroot root).
pub const ROOTFS_MOUNT: &str = "/mnt/c2a-root";

/// Deployed base image archive (built at pin c81b0c84, build 20261228063311).
/// A full image/FIT/rootfs has not been rebuilt for pin 8fba0bf4 yet, so the
/// runner stages this archive and overlays the current-pin compiled files.
pub const ROOTFS_ARCHIVE_NAME: &str = "c2a-initrd-image-v851se-yunlian-20261228063311.tar.gz";
pub const ROOTFS_ARCHIVE_DEFAULT_PATH: &str =
    "/home/fowl/v851se-991-build/tmp/deploy/images/v851se-yunlian/c2a-initrd-image-v851se-yunlian-20261228063311.tar.gz";
pub const ROOTFS_ARCHIVE_SHA256: &str =
    "b13c99850f59d86877f980cd8e9ad7812d01f55618e567e232cd4a2a24cada3a";
pub const ROOTFS_ARCHIVE_SIZE: u64 = 6_687_015;

/// Current reviewed catplay runtime pin after PR #944 merged.
pub const CATPLAY_PIN_COMMIT: &str = "8fba0bf4fdeec8123d3a071b30026959649e1fc6";

const CATPLAY_SOURCE_PATH: &str = "/home/fowl/v851se-991-build/tmp/work/cortexa7t2hf-neon-oe-linux-musleabi/catplay/git/build/target/armv7-oe-linux-musleabihf/release/catplay_c2a";

/// One current-pin compiled file staged into the extracted base rootfs.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct OverlayFile {
    pub name: &'static str,
    pub default_source: &'static str,
    pub rootfs_path: &'static str,
    pub sha256: &'static str,
    pub size: u64,
    pub mode: &'static str,
}

/// Current-pin (`8fba0bf4`) compiled runtime and module overlay, in receive
/// order. Sizes/hashes measured from the jLap #944 compile outputs.
pub const OVERLAY_FILES: &[OverlayFile] = &[
    OverlayFile {
        name: "catplay_c2a",
        default_source: CATPLAY_SOURCE_PATH,
        rootfs_path: "usr/bin/catplay_c2a",
        sha256: "4fb3d8afa3b8c81a5ae58a5983ab369327889930fbdbf9db0b087b3e881b4b53",
        size: 6_481_800,
        mode: "0755",
    },
    OverlayFile {
        name: "g_iphone.ko",
        default_source: "/home/fowl/v851se-991-build/tmp/work/v851se_yunlian-oe-linux-musleabi/catplay-g-iphone/git/sources/usb/catplay_iap2_usb_host/g_iphone/g_iphone.ko",
        rootfs_path: "lib/modules/7.2.13-c2a/updates/g_iphone.ko",
        sha256: "8eea16f3fa0bfab4c3de82a3292a5880e6ef005b960e8fc2a644d53ead3fbbc9",
        size: 97_536,
        mode: "0644",
    },
    OverlayFile {
        name: "iap2_char.ko",
        default_source: "/home/fowl/v851se-991-build/tmp/work/v851se_yunlian-oe-linux-musleabi/catplay-g-iphone/git/sources/usb/catplay_iap2_usb_host/g_iphone/iap2_char.ko",
        rootfs_path: "lib/modules/7.2.13-c2a/updates/iap2_char.ko",
        sha256: "1fc26707ceec9740cc491b471d4f2990f064ed3da021f8af23756d6ccd998e93",
        size: 14_972,
        mode: "0644",
    },
    OverlayFile {
        name: "iap2_hid.ko",
        default_source: "/home/fowl/v851se-991-build/tmp/work/v851se_yunlian-oe-linux-musleabi/catplay-g-iphone/git/sources/usb/catplay_iap2_usb_host/g_iphone/iap2_hid.ko",
        rootfs_path: "lib/modules/7.2.13-c2a/updates/iap2_hid.ko",
        sha256: "acb1a6e48a0c7deafa419ee3eb741bbfc3ddbac8173e3de97f722656c25eb657",
        size: 16_000,
        mode: "0644",
    },
    OverlayFile {
        name: "iap2_scan.ko",
        default_source: "/home/fowl/v851se-991-build/tmp/work/v851se_yunlian-oe-linux-musleabi/catplay-g-iphone/git/sources/usb/catplay_iap2_usb_host/g_iphone/iap2_scan.ko",
        rootfs_path: "lib/modules/7.2.13-c2a/updates/iap2_scan.ko",
        sha256: "5c441f3962933ee33951a1fc7802c642029409a95df740c5577c4af2fc0b3696",
        size: 22_820,
        mode: "0644",
    },
    OverlayFile {
        name: "iap2_usb_bulk.ko",
        default_source: "/home/fowl/v851se-991-build/tmp/work/v851se_yunlian-oe-linux-musleabi/catplay-g-iphone/git/sources/usb/catplay_iap2_usb_host/g_iphone/iap2_usb_bulk.ko",
        rootfs_path: "lib/modules/7.2.13-c2a/updates/iap2_usb_bulk.ko",
        sha256: "022da067b6e3ff1fa0997d4d106d64eddc132c222eb55471ce2ef52a996c367b",
        size: 14_168,
        mode: "0644",
    },
];

pub const EXPECTED_KERNEL_RELEASE: &str = "7.2.13-c2a";
/// SHA-256 of the decompressed Stage-N1 `/proc/config.gz` (jLap build `.config`).
pub const EXPECTED_CONFIG_SHA256: &str =
    "10f39d0d1d1c16775042d23fab2960338ec3b7599bd9493498532d96c12baa10";
pub const EXPECTED_GADGET_NAME: &str = "catplay_diag";

/// Require at least 24 MiB MemAvailable after staging before starting CatPlay.
pub const MIN_PREAPP_MEM_AVAILABLE_KB: u64 = 24_576;
pub const DEFAULT_WINDOW_SECS: u64 = 12;
pub const MIN_WINDOW_SECS: u64 = 5;
pub const MAX_WINDOW_SECS: u64 = 25;
pub const SAMPLE_INTERVAL: Duration = Duration::from_secs(1);
pub const SERIAL_LINE_DRAIN: Duration = Duration::from_millis(200);
pub const CLEANUP_CMD_TIMEOUT: Duration = Duration::from_secs(10);

const PREAPP_MARKER: &str = "PREAPP_DONE";
const GATE_BEGIN: &str = "US_GATE_BEGIN";
const GATE_END: &str = "US_GATE_END";
const SAMPLE_DONE: &str = "SAMPLE_DONE";
const PROOF_DONE: &str = "PROOF_DONE";
const LOG_DONE: &str = "LOG_DONE";
const DEADMAN_ARMED: &str = "DEADMAN_ARMED";
const DEADMAN_RENEWED: &str = "DEADMAN_RENEWED";
const DEADMAN_CANCELLED: &str = "DEADMAN_CANCELLED";
const DEADMAN_TIMEOUT_SECS: u64 = 75;
const CONFIG_SHA256: &str = "d438e0297adc140fcfee0460716dd05f22e53ff9c7ac4f2717564362618daab3";

/// Pinned rootfs file hashes checked on device after extraction.
pub const VERIFY_FILES_A: &[(&str, &str)] = &[
    (
        "bin/busybox",
        "39d33f0a4ef6aa8228014f31cdc5880efec1c785ac1d5afb89d23074cd48a978",
    ),
    (
        "usr/lib/libc.so",
        "fa3f951dd9a3055e447d517b2ac2609101dab8fcb5459f1b68b2027d93caca64",
    ),
    (
        "usr/bin/carlinkit_otalib",
        "51c62f79ef1c11219603bd86034eb7cd1e31be3b38b1c3379b0f3fdfae7bf18f",
    ),
];
pub const VERIFY_FILES_B: &[(&str, &str)] = &[
    (
        "usr/libexec/bluetooth/bluetoothd",
        "b24266808976220450e5a847928f964c93466a158d20ed6ccee5a0d680a75327",
    ),
    (
        "lib/modules/7.2.13-c2a/kernel/drivers/bluetooth/hci_uart.ko",
        "bdacfeba42a6e8aa85a2957d4f49bbbb286f7cac26d883eabce63f5f02ad7fd8",
    ),
    (
        "lib/modules/7.2.13-c2a/updates/aic8800_fdrv/aic8800_fdrv.ko",
        "64d8b5a20f1dabffde2548029c8b3c4f9c0f820700352830246d9b327e3153fa",
    ),
];

/// Init scripts and libraries actually read/executed inside the chroot.
pub const VERIFY_FILES_C: &[(&str, &str)] = &[
    (
        "etc/init.d/catplay",
        "4cf4f83f68806997570904bff3ff32c048db9a01a9c0379574c90f9f07ade760",
    ),
    (
        "etc/init.d/functions",
        "4e26d6877f072bb225c46dd8359554b4c3c6d2b6a1251b12b029b16d96ea4b73",
    ),
    (
        "usr/lib/libdbus-1.so.3",
        "43664d51b21eb2398ff91c6f05931c822119130191424387722afc2aa83a5db7",
    ),
    (
        "usr/lib/libunwind.so.1",
        "735dda091631960c650d30277138f403ec563aa45d271931a36166c8cc071edf",
    ),
];

/// Pinned final hashes checked on device after the current-pin overlay.
pub const VERIFY_OVERLAY_FILES_A: &[(&str, &str)] = &[(
    "usr/bin/catplay_c2a",
    "4fb3d8afa3b8c81a5ae58a5983ab369327889930fbdbf9db0b087b3e881b4b53",
)];
pub const VERIFY_OVERLAY_FILES_B: &[(&str, &str)] = &[
    (
        "lib/modules/7.2.13-c2a/updates/g_iphone.ko",
        "8eea16f3fa0bfab4c3de82a3292a5880e6ef005b960e8fc2a644d53ead3fbbc9",
    ),
    (
        "lib/modules/7.2.13-c2a/updates/iap2_char.ko",
        "1fc26707ceec9740cc491b471d4f2990f064ed3da021f8af23756d6ccd998e93",
    ),
    (
        "lib/modules/7.2.13-c2a/updates/iap2_hid.ko",
        "acb1a6e48a0c7deafa419ee3eb741bbfc3ddbac8173e3de97f722656c25eb657",
    ),
    (
        "lib/modules/7.2.13-c2a/updates/iap2_scan.ko",
        "5c441f3962933ee33951a1fc7802c642029409a95df740c5577c4af2fc0b3696",
    ),
    (
        "lib/modules/7.2.13-c2a/updates/iap2_usb_bulk.ko",
        "022da067b6e3ff1fa0997d4d106d64eddc132c222eb55471ce2ef52a996c367b",
    ),
];

/// Trusted-code, chroot-only execution model. This is deliberately NOT a
/// sandbox or containment boundary: the payload runs as root in the initial
/// user namespace with full capabilities. Only run our own reviewed/pinned code.
pub const TRUST_MODEL_NOTICE: &str = "trust_model=trusted-code-chroot-NOT-containment (root payload, full caps; own pinned code only; no sandbox)";

macro_rules! pid_resolve {
    () => {
        r#"P=; for q in /proc/[0-9]*; do [ "$(readlink $q/root 2>/dev/null)" = /mnt/c2a-root ] && [ "$(tr "\0" "\n" 2>/dev/null < $q/cmdline | head -n 1)" = /usr/bin/catplay_c2a ] && P=${q#/proc/}; done"#
    };
}

/// Exact PID-resolution shell snippet (also exercised directly by tests).
pub const PID_RESOLVE_SHELL: &str = pid_resolve!();

macro_rules! recv_status_tail {
    () => {
        r#"R=0; for f in nc gz tar; do x=$(cat $B.$f.rc 2>/dev/null); [ "$x" = 0 ] || R=1; done; echo $R > $B.done"#
    };
}

/// Exact per-stage receiver rc aggregation tail (tested directly).
pub const RECEIVER_STATUS_TAIL: &str = recv_status_tail!();

macro_rules! deadman_script {
    () => {
        r#"M=${C2A_DM_M:-75}; B=${C2A_DM_DIR:-/tmp}; R=${C2A_DM_ROOT:-/mnt/c2a-root}; F=$B/c2a-d; echo $$ > $F.pid; read T < $F.tok; L=; while [ ! -f $F.stop ]; do sleep 1; read N < $F.tok; if [ "$N" != "$T" ]; then T=$N; L=; else L="$L."; fi; [ ${#L} -ge $M ] && break; done; [ -f $F.stop ] && exit 0; echo FIRE >> $F.log; for i in 1 2 3 4 5 6 7 8 9 10; do for p in /proc/[0-9]*; do tr "\0" "\n" 2>/dev/null < $p/environ | grep -q "^C2A_RECV=" && kill -9 ${p#/proc/} 2>/dev/null; [ "$(readlink $p/root 2>/dev/null)" = "$R" ] && kill -9 ${p#/proc/} 2>/dev/null; done; umount $R/proc 2>/dev/null; umount $R/sys 2>/dev/null; umount $R/dev 2>/dev/null; umount $R 2>/dev/null; grep -q " $R" /proc/mounts || break; sleep 1; done; if grep -q " $R" /proc/mounts; then echo REMAINS >> $F.log; ${C2A_DM_REBOOT:-busybox reboot}; else echo GONE >> $F.log; fi"#
    };
}

/// Exact device-side deadman body (tested directly with shortened timeout).
pub const DEADMAN_SCRIPT_BODY: &str = deadman_script!();

macro_rules! arm_deadman_line {
    () => {
        concat!(
            r#"SH B=${C2A_DM_DIR:-/tmp}; rm -f $B/c2a-d.stop $B/c2a-d.log $B/c2a-d.pid; echo a > $B/c2a-d.tok; busybox setsid busybox sh -c '"#,
            deadman_script!(),
            r#"' </dev/null >/dev/null 2>&1 & echo DEADMAN_ARMED"#
        )
    };
}

/// Closed set of device commands for the safe userspace runner.
///
/// All lines are checked at compile time for the l3b_init line protocol and
/// for forbidden NAND/MTD/UBI/persist/gadget-rebind/service strings.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum UserCommand {
    Gate,
    ArmDeadman,
    MountRootfs,
    StartReceiver,
    WaitReceiver,
    RenewDeadman,
    VerifyRootfsA,
    VerifyRootfsB,
    VerifyRootfsC,
    StartOverlayReceiver,
    WaitOverlayReceiver,
    VerifyOverlayA,
    VerifyOverlayB,
    SetupVirtual,
    MknodDevices,
    WriteConfig,
    VerifyConfig,
    ChrootProbe,
    PreAppMem,
    StartCatplay,
    SampleCatplay,
    ProofCatplay,
    ReadLog,
    StopCatplay,
    KillReceivers,
    KillChroot,
    CheckChrootGone,
    CheckProcessesGone,
    UnmountRootfs,
    DisarmDeadman,
}

impl UserCommand {
    pub const fn wire_line(self) -> &'static str {
        match self {
            Self::Gate => {
                r#"SH echo US_GATE_BEGIN; echo "UNAME=$(uname -r)"; echo "CMDLINE=$(cat /proc/cmdline)"; echo "COMPAT=$(tr '\0' ';' < /proc/device-tree/compatible)"; set -- $(grep '^MemAvailable:' /proc/meminfo); echo "MEMAVAIL=$2"; echo "CFG=$(gunzip -c /proc/config.gz 2>/dev/null | sha256sum | cut -d' ' -f1)"; echo "GADGETS=$(ls /sys/kernel/config/usb_gadget 2>/dev/null | tr '\n' ',')"; echo "UDC=$(cat /sys/class/udc/*/state 2>/dev/null)"; echo "ROLE=$(cat /sys/class/usb_role/*/role 2>/dev/null)"; echo "NETS=$(ls /sys/class/net 2>/dev/null | tr '\n' ',')"; echo "I2C=$(ls /sys/bus/i2c/devices 2>/dev/null | tr '\n' ',')"; echo "SDIO=$(ls /sys/bus/sdio/devices 2>/dev/null | tr '\n' ',')"; echo "BT=$(ls /sys/class/bluetooth 2>/dev/null | tr '\n' ',')"; echo "ROOTMOUNTS=$(grep -c ' /mnt/c2a-root' /proc/mounts 2>/dev/null)"; echo US_GATE_END"#
            }
            Self::ArmDeadman => arm_deadman_line!(),
            Self::MountRootfs => {
                r#"SH mkdir -p /mnt/c2a-root && mount -t tmpfs -o size=20m,mode=0755 tmpfs /mnt/c2a-root && echo MOUNT_OK"#
            }
            Self::StartReceiver => concat!(
                r#"SH B=/tmp/c2a-rootfs; rm -f $B.done $B.nc.rc $B.gz.rc $B.tar.rc $B.log; (export C2A_RECV=rootfs; (busybox timeout -s TERM -k 5 60 busybox nc -l -s 10.42.0.2 -p 9002 </dev/null; echo $? > $B.nc.rc) | (gunzip; echo $? > $B.gz.rc) | (tar -x -C /mnt/c2a-root; echo $? > $B.tar.rc); "#,
                recv_status_tail!(),
                r#") >$B.log 2>&1 & echo RECV_STARTED"#
            ),
            Self::WaitReceiver => {
                r#"SH if busybox timeout 20 busybox sh -c 'while [ ! -f /tmp/c2a-rootfs.done ]; do sleep 1; done'; then echo "RECV_NC=$(cat /tmp/c2a-rootfs.nc.rc 2>/dev/null) RECV_GZ=$(cat /tmp/c2a-rootfs.gz.rc 2>/dev/null) RECV_TAR=$(cat /tmp/c2a-rootfs.tar.rc 2>/dev/null)"; echo "RECV_DONE=$(cat /tmp/c2a-rootfs.done)"; else echo RECV_TIMEOUT; fi"#
            }
            Self::RenewDeadman => {
                r#"SH B=${C2A_DM_DIR:-/tmp}; read T 2>/dev/null < $B/c2a-d.tok; echo "${T}a" > $B/c2a-d.tok; echo DEADMAN_RENEWED"#
            }
            Self::VerifyRootfsA => {
                r#"SH cd /mnt/c2a-root && [ "$(sha256sum bin/busybox)" = "39d33f0a4ef6aa8228014f31cdc5880efec1c785ac1d5afb89d23074cd48a978  bin/busybox" ] && [ "$(sha256sum usr/lib/libc.so)" = "fa3f951dd9a3055e447d517b2ac2609101dab8fcb5459f1b68b2027d93caca64  usr/lib/libc.so" ] && [ "$(sha256sum usr/bin/carlinkit_otalib)" = "51c62f79ef1c11219603bd86034eb7cd1e31be3b38b1c3379b0f3fdfae7bf18f  usr/bin/carlinkit_otalib" ] && echo ROOTFS_A_OK"#
            }
            Self::VerifyRootfsB => {
                r#"SH cd /mnt/c2a-root && [ "$(sha256sum usr/libexec/bluetooth/bluetoothd)" = "b24266808976220450e5a847928f964c93466a158d20ed6ccee5a0d680a75327  usr/libexec/bluetooth/bluetoothd" ] && [ "$(sha256sum lib/modules/7.2.13-c2a/kernel/drivers/bluetooth/hci_uart.ko)" = "bdacfeba42a6e8aa85a2957d4f49bbbb286f7cac26d883eabce63f5f02ad7fd8  lib/modules/7.2.13-c2a/kernel/drivers/bluetooth/hci_uart.ko" ] && [ "$(sha256sum lib/modules/7.2.13-c2a/updates/aic8800_fdrv/aic8800_fdrv.ko)" = "64d8b5a20f1dabffde2548029c8b3c4f9c0f820700352830246d9b327e3153fa  lib/modules/7.2.13-c2a/updates/aic8800_fdrv/aic8800_fdrv.ko" ] && echo ROOTFS_B_OK"#
            }
            Self::VerifyRootfsC => {
                r#"SH cd /mnt/c2a-root && [ "$(sha256sum etc/init.d/catplay)" = "4cf4f83f68806997570904bff3ff32c048db9a01a9c0379574c90f9f07ade760  etc/init.d/catplay" ] && [ "$(sha256sum etc/init.d/functions)" = "4e26d6877f072bb225c46dd8359554b4c3c6d2b6a1251b12b029b16d96ea4b73  etc/init.d/functions" ] && [ "$(sha256sum usr/lib/libdbus-1.so.3)" = "43664d51b21eb2398ff91c6f05931c822119130191424387722afc2aa83a5db7  usr/lib/libdbus-1.so.3" ] && [ "$(sha256sum usr/lib/libunwind.so.1)" = "735dda091631960c650d30277138f403ec563aa45d271931a36166c8cc071edf  usr/lib/libunwind.so.1" ] && [ "$(readlink lib/ld-musl-armhf.so.1)" = "../usr/lib/libc.so" ] && echo ROOTFS_C_OK"#
            }
            Self::StartOverlayReceiver => {
                r#"SH B=/tmp/c2a-ov; rm -f $B.done $B.log; (export C2A_RECV=overlay; for f in usr/bin/catplay_c2a lib/modules/7.2.13-c2a/updates/g_iphone.ko lib/modules/7.2.13-c2a/updates/iap2_char.ko lib/modules/7.2.13-c2a/updates/iap2_hid.ko lib/modules/7.2.13-c2a/updates/iap2_scan.ko lib/modules/7.2.13-c2a/updates/iap2_usb_bulk.ko; do busybox timeout -s TERM -k 5 30 busybox nc -l -s 10.42.0.2 -p 9002 </dev/null > /mnt/c2a-root/$f; RC=$?; [ $RC = 0 ] || { echo $RC > $B.done; exit 1; }; done; chmod 0755 /mnt/c2a-root/usr/bin/catplay_c2a; echo 0 > $B.done) >$B.log 2>&1 & echo OV_STARTED"#
            }
            Self::WaitOverlayReceiver => {
                r#"SH if busybox timeout 20 busybox sh -c 'while [ ! -f /tmp/c2a-ov.done ]; do sleep 1; done'; then echo "OV_DONE=$(cat /tmp/c2a-ov.done)"; else echo OV_TIMEOUT; fi"#
            }
            Self::VerifyOverlayA => {
                r#"SH cd /mnt/c2a-root && [ "$(sha256sum usr/bin/catplay_c2a)" = "4fb3d8afa3b8c81a5ae58a5983ab369327889930fbdbf9db0b087b3e881b4b53  usr/bin/catplay_c2a" ] && echo OVERLAY_A_OK"#
            }
            Self::VerifyOverlayB => {
                r#"SH cd /mnt/c2a-root && [ "$(sha256sum lib/modules/7.2.13-c2a/updates/g_iphone.ko)" = "8eea16f3fa0bfab4c3de82a3292a5880e6ef005b960e8fc2a644d53ead3fbbc9  lib/modules/7.2.13-c2a/updates/g_iphone.ko" ] && [ "$(sha256sum lib/modules/7.2.13-c2a/updates/iap2_char.ko)" = "1fc26707ceec9740cc491b471d4f2990f064ed3da021f8af23756d6ccd998e93  lib/modules/7.2.13-c2a/updates/iap2_char.ko" ] && [ "$(sha256sum lib/modules/7.2.13-c2a/updates/iap2_hid.ko)" = "acb1a6e48a0c7deafa419ee3eb741bbfc3ddbac8173e3de97f722656c25eb657  lib/modules/7.2.13-c2a/updates/iap2_hid.ko" ] && [ "$(sha256sum lib/modules/7.2.13-c2a/updates/iap2_scan.ko)" = "5c441f3962933ee33951a1fc7802c642029409a95df740c5577c4af2fc0b3696  lib/modules/7.2.13-c2a/updates/iap2_scan.ko" ] && [ "$(sha256sum lib/modules/7.2.13-c2a/updates/iap2_usb_bulk.ko)" = "022da067b6e3ff1fa0997d4d106d64eddc132c222eb55471ce2ef52a996c367b  lib/modules/7.2.13-c2a/updates/iap2_usb_bulk.ko" ] && echo OVERLAY_B_OK"#
            }
            Self::SetupVirtual => {
                r#"SH mkdir -p /mnt/c2a-root/proc /mnt/c2a-root/sys /mnt/c2a-root/dev /mnt/c2a-root/run/catplay /mnt/c2a-root/run/catplay-state /mnt/c2a-root/var/volatile/log /mnt/c2a-root/var/volatile/tmp /mnt/c2a-root/etc/catplay && : > /mnt/c2a-root/var/volatile/log/catplay.log && mount -t proc -o ro proc /mnt/c2a-root/proc && mount -t sysfs -o ro sysfs /mnt/c2a-root/sys && mount -t tmpfs -o size=1m,mode=0755 tmpfs /mnt/c2a-root/dev && echo VIRTUAL_OK"#
            }
            Self::MknodDevices => {
                r#"SH mknod -m 666 /mnt/c2a-root/dev/null c 1 3 && mknod -m 666 /mnt/c2a-root/dev/zero c 1 5 && mknod -m 666 /mnt/c2a-root/dev/full c 1 7 && mknod -m 666 /mnt/c2a-root/dev/random c 1 8 && mknod -m 666 /mnt/c2a-root/dev/urandom c 1 9 && mknod -m 666 /mnt/c2a-root/dev/tty c 5 0 && mknod -m 666 /mnt/c2a-root/dev/console c 5 1 && mknod -m 666 /mnt/c2a-root/dev/ptmx c 5 2 && echo DEV_OK"#
            }
            Self::WriteConfig => {
                r#"SH printf 'debug = true\npersist_dir = "/run/catplay-state"\n\n[bluetooth]\nenabled = false\ndevice = "hci0"\nname = "CatPlay-userspace-ram"\n\n[gadget]\nenabled = false\npinned = false\nudc_car = "musb-hdrc.2.auto"\n\n[mfi]\nselftest = false\n\n[mfi.client]\nremote = "127.0.0.1:1"\n\n[mfi.server]\nenabled = false\nbind = "127.0.0.1:9000"\n\n[wifi]\nenabled = false\ndevice = "wlan0"\n\n[wifi_network]\nssid = "CatPlay-userspace-ram"\npassword = ""\nwpa = true\n' > /mnt/c2a-root/etc/catplay/catplay.conf && echo CONFIG_OK"#
            }
            Self::VerifyConfig => {
                r#"SH C=/mnt/c2a-root/etc/catplay/catplay.conf; [ "$(sha256sum "$C" | cut -d" " -f1)" = "d438e0297adc140fcfee0460716dd05f22e53ff9c7ac4f2717564362618daab3" ] && [ "$(sed -n '/^\[gadget\]$/{n;p;}' "$C")" = "enabled = false" ] && [ "$(sed -n '/^\[mfi\]$/{n;p;}' "$C")" = "selftest = false" ] && [ "$(sed -n '/^\[mfi.client\]$/{n;p;}' "$C")" = "remote = \"127.0.0.1:1\"" ] && grep -qx 'remote = "127.0.0.1:1"' "$C" && grep -qx 'selftest = false' "$C" && grep -qx 'persist_dir = "/run/catplay-state"' "$C" && ! ls /mnt/c2a-root/dev/i2c* >/dev/null 2>&1 && echo CONFIG_VERIFIED"#
            }
            Self::ChrootProbe => {
                r#"SH LD_LIBRARY_PATH=/mnt/c2a-root/usr/lib /mnt/c2a-root/usr/lib/libc.so /mnt/c2a-root/bin/busybox chroot /mnt/c2a-root /bin/uname -r && echo CHROOT_OK"#
            }
            Self::PreAppMem => {
                r#"SH set -- $(grep '^MemAvailable:' /proc/meminfo); echo "MEMAVAIL=$2"; echo "GADGETS=$(ls /sys/kernel/config/usb_gadget 2>/dev/null | tr '\n' ',')"; echo "UDC=$(cat /sys/class/udc/*/state 2>/dev/null)"; echo PREAPP_DONE"#
            }
            Self::StartCatplay => {
                r#"SH LD_LIBRARY_PATH=/mnt/c2a-root/usr/lib /mnt/c2a-root/usr/lib/libc.so /mnt/c2a-root/bin/busybox chroot /mnt/c2a-root /etc/init.d/catplay start; RC=$?; echo "INIT_RC=$RC"; echo START_DONE"#
            }
            Self::SampleCatplay => concat!(
                r#"SH W=$(cat /mnt/c2a-root/run/catplay.pid 2>/dev/null); "#,
                pid_resolve!(),
                r#"; echo "WRAPPER=$W"; echo "PID=$P"; grep -E '^(State|VmRSS|VmHWM|Threads):' /proc/$P/status 2>/dev/null | tr '\n' ' '; echo; set -- $(grep '^MemAvailable:' /proc/meminfo); echo "MEMAVAIL=$2"; echo "LOG_BYTES=$(wc -c < /mnt/c2a-root/var/volatile/log/catplay.log 2>/dev/null)"; echo "ALIVE=$([ -n "$P" ] && [ -d /proc/$P ] && echo yes || echo no)"; echo SAMPLE_DONE"#
            ),
            Self::ProofCatplay => concat!(
                r#"SH W=$(cat /mnt/c2a-root/run/catplay.pid 2>/dev/null); "#,
                pid_resolve!(),
                r#"; echo "WRAPPER=$W"; echo "PID=$P"; grep -E 'catplay_c2a|libc.so|libdbus|libunwind' /proc/$P/maps 2>/dev/null | cut -c1-200; ls -l /proc/$P/fd 2>/dev/null | grep -E ' /dev/|i2c' | head -n 20; echo "I2C_FDS=$(ls -l /proc/$P/fd 2>/dev/null | grep -c /dev/i2c)"; echo PROOF_DONE"#
            ),
            Self::ReadLog => {
                r#"SH cat /mnt/c2a-root/var/volatile/log/catplay.log 2>/dev/null; echo LOG_DONE"#
            }
            Self::StopCatplay => concat!(
                r#"SH LD_LIBRARY_PATH=/mnt/c2a-root/usr/lib /mnt/c2a-root/usr/lib/libc.so /mnt/c2a-root/bin/busybox chroot /mnt/c2a-root /etc/init.d/catplay stop; W=$(cat /mnt/c2a-root/run/catplay.pid 2>/dev/null); "#,
                pid_resolve!(),
                r#"; [ -n "$P" ] && kill -TERM $P 2>/dev/null; [ -n "$W" ] && kill -TERM $W 2>/dev/null; sleep 1; [ -n "$P" ] && kill -KILL $P 2>/dev/null; [ -n "$W" ] && kill -KILL $W 2>/dev/null; echo STOP_DONE"#
            ),
            Self::KillReceivers => {
                r#"SH for p in /proc/[0-9]*; do tr "\0" "\n" 2>/dev/null < $p/environ | grep -q "^C2A_RECV=" && kill -9 ${p#/proc/} 2>/dev/null; done; echo KILL_RECEIVERS_DONE"#
            }
            Self::KillChroot => {
                r#"SH for p in /proc/[0-9]*; do [ "$(readlink $p/root 2>/dev/null)" = "/mnt/c2a-root" ] && kill -9 ${p#/proc/} 2>/dev/null; done; echo KILL_CHROOT_DONE"#
            }
            Self::CheckChrootGone => {
                r#"SH for p in /proc/[0-9]*; do [ "$(readlink $p/root 2>/dev/null)" = "/mnt/c2a-root" ] && echo "ALIVE=${p#/proc/}"; done; echo CHROOT_GONE_CHECK"#
            }
            Self::CheckProcessesGone => {
                r#"SH C=; R=; for p in /proc/[0-9]*; do [ "$(readlink $p/root 2>/dev/null)" = "/mnt/c2a-root" ] && C="$C ${p#/proc/}"; tr "\0" "\n" 2>/dev/null < $p/environ | grep -q "^C2A_RECV=" && R="$R ${p#/proc/}"; done; [ -n "$C" ] && echo "CHROOT_ALIVE=$C"; [ -n "$R" ] && echo "RECV_ALIVE=$R"; [ -z "$C$R" ] && echo PROCS_GONE; echo PROCS_CHECK_DONE"#
            }
            Self::UnmountRootfs => {
                r#"SH for i in 1 2 3 4 5; do umount /mnt/c2a-root/proc 2>/dev/null; umount /mnt/c2a-root/sys 2>/dev/null; umount /mnt/c2a-root/dev 2>/dev/null; umount /mnt/c2a-root 2>/dev/null; grep -q ' /mnt/c2a-root' /proc/mounts || break; sleep 1; done; if grep -q ' /mnt/c2a-root' /proc/mounts; then echo MOUNT_REMAINS; else echo CLEAN_MOUNT_GONE; fi"#
            }
            Self::DisarmDeadman => {
                r#"SH B=${C2A_DM_DIR:-/tmp}; echo stop > $B/c2a-d.stop; P=$(cat $B/c2a-d.pid 2>/dev/null); [ -n "$P" ] && kill -TERM $P 2>/dev/null; echo DEADMAN_CANCELLED"#
            }
        }
    }

    pub const fn label(self) -> &'static str {
        match self {
            Self::Gate => "gate",
            Self::ArmDeadman => "arm-deadman",
            Self::MountRootfs => "mount-rootfs",
            Self::StartReceiver => "start-receiver",
            Self::WaitReceiver => "wait-receiver",
            Self::RenewDeadman => "renew-deadman",
            Self::VerifyRootfsA => "verify-rootfs-a",
            Self::VerifyRootfsB => "verify-rootfs-b",
            Self::VerifyRootfsC => "verify-rootfs-c",
            Self::StartOverlayReceiver => "start-overlay-receiver",
            Self::WaitOverlayReceiver => "wait-overlay-receiver",
            Self::VerifyOverlayA => "verify-overlay-a",
            Self::VerifyOverlayB => "verify-overlay-b",
            Self::SetupVirtual => "setup-virtual",
            Self::MknodDevices => "mknod-devices",
            Self::WriteConfig => "write-config",
            Self::VerifyConfig => "verify-config",
            Self::ChrootProbe => "chroot-probe",
            Self::PreAppMem => "preapp-mem",
            Self::StartCatplay => "start-catplay",
            Self::SampleCatplay => "sample-catplay",
            Self::ProofCatplay => "proof-catplay",
            Self::ReadLog => "read-log",
            Self::StopCatplay => "stop-catplay",
            Self::KillReceivers => "kill-receivers",
            Self::KillChroot => "kill-chroot",
            Self::CheckChrootGone => "check-chroot-gone",
            Self::CheckProcessesGone => "check-processes-gone",
            Self::UnmountRootfs => "unmount-rootfs",
            Self::DisarmDeadman => "disarm-deadman",
        }
    }

    pub const ALL: &'static [Self] = &[
        Self::Gate,
        Self::ArmDeadman,
        Self::MountRootfs,
        Self::RenewDeadman,
        Self::StartReceiver,
        Self::WaitReceiver,
        Self::VerifyRootfsA,
        Self::VerifyRootfsB,
        Self::VerifyRootfsC,
        Self::StartOverlayReceiver,
        Self::WaitOverlayReceiver,
        Self::VerifyOverlayA,
        Self::VerifyOverlayB,
        Self::SetupVirtual,
        Self::MknodDevices,
        Self::WriteConfig,
        Self::VerifyConfig,
        Self::ChrootProbe,
        Self::PreAppMem,
        Self::StartCatplay,
        Self::SampleCatplay,
        Self::ProofCatplay,
        Self::ReadLog,
        Self::StopCatplay,
        Self::KillReceivers,
        Self::KillChroot,
        Self::CheckChrootGone,
        Self::CheckProcessesGone,
        Self::UnmountRootfs,
        Self::DisarmDeadman,
    ];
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

const FORBIDDEN_TOKENS: &[&[u8]] = &[
    b"REBOOT_FEL",
    b"/proc/mtd",
    b"/dev/mtd",
    b"/dev/ubi",
    b"/dev/watchdog",
    b"/persist",
    b"> /sys/kernel/config",
    b"rm -rf /sys/kernel/config",
    b"c2a-overlay-init",
    b"carlinkit-init",
    b"/etc/init.d/dbus-1",
    b"/etc/init.d/bluetooth",
    b"/etc/init.d/hostapd",
    b"/etc/init.d/dropbear",
    b"hostapd",
    b"wpa_supplicant",
    b"modprobe",
    b"insmod",
    b"rmmod",
];

const _: () = {
    let mut i = 0;
    while i < UserCommand::ALL.len() {
        let cmd = UserCommand::ALL[i];
        let line = cmd.wire_line();
        assert!(
            crate::pins::is_valid_device_line(line),
            "userspace command violates l3b_init 1023-byte ASCII/tab line limit"
        );
        assert!(
            starts_with_bytes(line.as_bytes(), b"SH "),
            "userspace command must start with 'SH '"
        );
        let mut j = 0;
        while j < FORBIDDEN_TOKENS.len() {
            assert!(
                !bytes_contains(line.as_bytes(), FORBIDDEN_TOKENS[j]),
                "userspace command contains forbidden token"
            );
            j += 1;
        }
        if let UserCommand::ArmDeadman = cmd {
            assert!(
                bytes_contains(line.as_bytes(), b"${C2A_DM_REBOOT:-busybox reboot}"),
                "deadman last-resort reboot fallback must be present"
            );
        } else {
            assert!(
                !bytes_contains(line.as_bytes(), b"reboot")
                    && !bytes_contains(line.as_bytes(), b"REBOOT"),
                "reboot only allowed inside ArmDeadman last-resort fallback"
            );
        }
        i += 1;
    }
    assert!(bytes_contains(
        UserCommand::ArmDeadman.wire_line().as_bytes(),
        b"setsid"
    ));
    assert!(bytes_contains(
        UserCommand::ArmDeadman.wire_line().as_bytes(),
        b"C2A_RECV="
    ));
    assert!(bytes_contains(
        UserCommand::ArmDeadman.wire_line().as_bytes(),
        b"readlink $p/root"
    ));
    assert!(bytes_contains(
        UserCommand::ArmDeadman.wire_line().as_bytes(),
        b"GONE >> $F.log"
    ));
    assert!(bytes_contains(
        UserCommand::StartReceiver.wire_line().as_bytes(),
        b"C2A_RECV=rootfs"
    ));
    assert!(bytes_contains(
        UserCommand::StartReceiver.wire_line().as_bytes(),
        b"$B.gz.rc"
    ));
    assert!(bytes_contains(
        UserCommand::StartReceiver.wire_line().as_bytes(),
        b"for f in nc gz tar"
    ));
    assert!(bytes_contains(
        UserCommand::VerifyConfig.wire_line().as_bytes(),
        b"/dev/i2c*"
    ));
    assert!(bytes_contains(
        UserCommand::VerifyConfig.wire_line().as_bytes(),
        b"127.0.0.1:1"
    ));
    assert!(bytes_contains(
        UserCommand::VerifyConfig.wire_line().as_bytes(),
        b"selftest = false"
    ));
    assert!(bytes_contains(
        UserCommand::VerifyConfig.wire_line().as_bytes(),
        b"enabled = false"
    ));
    assert!(bytes_contains(
        UserCommand::SampleCatplay.wire_line().as_bytes(),
        b"/usr/bin/catplay_c2a"
    ));
    assert!(bytes_contains(
        UserCommand::ProofCatplay.wire_line().as_bytes(),
        b"/usr/bin/catplay_c2a"
    ));
    assert!(bytes_contains(
        UserCommand::StopCatplay.wire_line().as_bytes(),
        b"/usr/bin/catplay_c2a"
    ));
    assert!(bytes_contains(
        UserCommand::VerifyConfig.wire_line().as_bytes(),
        CONFIG_SHA256.as_bytes()
    ));
    // The only image init script executed inside the chroot is catplay.
    assert!(bytes_contains(
        UserCommand::StartCatplay.wire_line().as_bytes(),
        b"/etc/init.d/catplay start"
    ));
    assert!(bytes_contains(
        UserCommand::StopCatplay.wire_line().as_bytes(),
        b"/etc/init.d/catplay stop"
    ));
};

/// Gate snapshot parsed from the device (all fields are read-only observations).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GateSnapshot {
    pub uname: String,
    pub cmdline: String,
    pub compat: String,
    pub mem_available_kb: u64,
    pub config_sha256: String,
    pub gadgets: String,
    pub udc: String,
    pub role: String,
    pub nets: String,
    pub i2c: String,
    pub sdio: String,
    pub bt: String,
    pub root_mounts: u64,
}

fn normalized_list(raw: &str) -> String {
    let mut items: Vec<String> = raw
        .split(',')
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(ToOwned::to_owned)
        .collect();
    items.sort();
    items.dedup();
    items.join(",")
}

fn extract_field(body: &str, key: &str) -> Option<String> {
    let prefix = format!("{key}=");
    body.lines().find_map(|line| {
        line.trim_end_matches('\r')
            .strip_prefix(&prefix)
            .map(ToOwned::to_owned)
    })
}

impl GateSnapshot {
    pub fn parse(sh: &ShResponse) -> Result<Self, String> {
        if sh.timed_out {
            return Err("gate command timed out".to_owned());
        }
        if sh.truncated {
            return Err("gate output truncated".to_owned());
        }
        if sh.rc != 0 {
            return Err(format!("gate command exited with rc={}", sh.rc));
        }
        if !sh.body.lines().any(|l| l.trim() == GATE_BEGIN)
            || !sh.body.lines().any(|l| l.trim() == GATE_END)
        {
            return Err("gate output missing US_GATE markers".to_owned());
        }
        let get = |key: &str| {
            extract_field(&sh.body, key).ok_or_else(|| format!("gate output missing {key}="))
        };
        let mem_available_kb = get("MEMAVAIL")?
            .trim()
            .parse::<u64>()
            .map_err(|e| format!("invalid MEMAVAIL: {e}"))?;
        let root_mounts = get("ROOTMOUNTS")?
            .trim()
            .parse::<u64>()
            .map_err(|e| format!("invalid ROOTMOUNTS: {e}"))?;
        Ok(Self {
            uname: get("UNAME")?.trim().to_owned(),
            cmdline: get("CMDLINE")?.trim().to_owned(),
            compat: get("COMPAT")?.trim().to_owned(),
            mem_available_kb,
            config_sha256: get("CFG")?.trim().to_owned(),
            gadgets: get("GADGETS")?.trim().to_owned(),
            udc: get("UDC")?.trim().to_owned(),
            role: get("ROLE")?.trim().to_owned(),
            nets: get("NETS")?.trim().to_owned(),
            i2c: get("I2C")?.trim().to_owned(),
            sdio: get("SDIO")?.trim().to_owned(),
            bt: get("BT")?.trim().to_owned(),
            root_mounts,
        })
    }

    pub fn validate(&self, expected_root_mounts: u64) -> Result<(), String> {
        if self.uname != EXPECTED_KERNEL_RELEASE {
            return Err(format!(
                "unexpected kernel release {:?} (expected {:?})",
                self.uname, EXPECTED_KERNEL_RELEASE
            ));
        }
        if !self
            .compat
            .split(';')
            .any(|s| s.trim() == "catplay,v851se-yunlian")
        {
            return Err(format!(
                "unexpected device-tree compatible list: {:?}",
                self.compat
            ));
        }
        if self.config_sha256 != EXPECTED_CONFIG_SHA256 {
            return Err(format!(
                "Stage-N1 config SHA-256 mismatch: got {:?}, expected {:?}",
                self.config_sha256, EXPECTED_CONFIG_SHA256
            ));
        }
        if normalized_list(&self.gadgets) != EXPECTED_GADGET_NAME {
            return Err(format!(
                "expected only {EXPECTED_GADGET_NAME} gadget, got {:?}",
                self.gadgets
            ));
        }
        if !self.udc.split(',').any(|s| s.trim() == "configured") {
            return Err(format!("Stage-N1 UDC is not configured: {:?}", self.udc));
        }
        if self.role.trim() != "device" {
            return Err(format!("unexpected USB role: {:?}", self.role));
        }
        if self.root_mounts != expected_root_mounts {
            return Err(format!(
                "expected {expected_root_mounts} mounts under {ROOTFS_MOUNT}, got {}",
                self.root_mounts
            ));
        }
        if self.mem_available_kb == 0 {
            return Err("gate reported MemAvailable=0".to_owned());
        }
        Ok(())
    }

    pub fn same_management_state(&self, other: &GateSnapshot) -> Result<(), String> {
        let pairs = [
            ("kernel", self.uname.as_str(), other.uname.as_str()),
            (
                "config",
                self.config_sha256.as_str(),
                other.config_sha256.as_str(),
            ),
            ("gadget", self.gadgets.as_str(), other.gadgets.as_str()),
            ("udc", self.udc.as_str(), other.udc.as_str()),
            ("role", self.role.as_str(), other.role.as_str()),
            ("nets", self.nets.as_str(), other.nets.as_str()),
            ("i2c", self.i2c.as_str(), other.i2c.as_str()),
            ("sdio", self.sdio.as_str(), other.sdio.as_str()),
            ("bt", self.bt.as_str(), other.bt.as_str()),
        ];
        for (name, before, after) in pairs {
            let before_n = normalized_list(before);
            let after_n = normalized_list(after);
            if before_n != after_n {
                return Err(format!(
                    "Stage-N1 {name} changed: before={before:?}, after={after:?}"
                ));
            }
        }
        Ok(())
    }
}

#[derive(Debug, Clone)]
pub struct PreAppReport {
    pub mem_available_kb: u64,
    pub gadgets: String,
    pub udc: String,
}

impl PreAppReport {
    pub fn parse(sh: &ShResponse) -> Result<Self, String> {
        if sh.timed_out {
            return Err("preapp gate timed out".to_owned());
        }
        if sh.truncated {
            return Err("preapp gate output truncated".to_owned());
        }
        if sh.rc != 0 {
            return Err(format!("preapp gate exited with rc={}", sh.rc));
        }
        if !sh.body.lines().any(|l| l.trim() == PREAPP_MARKER) {
            return Err("preapp gate missing PREAPP_DONE".to_owned());
        }
        let mem = extract_field(&sh.body, "MEMAVAIL")
            .ok_or_else(|| "preapp gate missing MEMAVAIL".to_owned())?
            .trim()
            .parse::<u64>()
            .map_err(|e| format!("invalid preapp MEMAVAIL: {e}"))?;
        Ok(Self {
            mem_available_kb: mem,
            gadgets: extract_field(&sh.body, "GADGETS").unwrap_or_default(),
            udc: extract_field(&sh.body, "UDC").unwrap_or_default(),
        })
    }
}

#[derive(Debug, Clone)]
pub struct SampleReport {
    pub pid: Option<u32>,
    pub mem_available_kb: u64,
    pub log_bytes: u64,
    pub alive: bool,
    pub state: String,
    pub vm_rss_kb: Option<u64>,
    pub vm_hwm_kb: Option<u64>,
    pub threads: Option<u64>,
    pub raw: String,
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

impl SampleReport {
    pub fn parse(sh: &ShResponse) -> Result<Self, String> {
        if sh.timed_out {
            return Err("sample command timed out".to_owned());
        }
        if sh.truncated {
            return Err("sample output truncated".to_owned());
        }
        if sh.rc != 0 {
            return Err(format!("sample command exited with rc={}", sh.rc));
        }
        if !sh.body.lines().any(|l| l.trim() == SAMPLE_DONE) {
            return Err("sample output missing SAMPLE_DONE".to_owned());
        }
        let pid = extract_field(&sh.body, "PID")
            .map(|s| s.trim().to_owned())
            .filter(|s| !s.is_empty())
            .and_then(|s| s.parse::<u32>().ok());
        let mem_available_kb = extract_field(&sh.body, "MEMAVAIL")
            .ok_or_else(|| "sample missing MEMAVAIL".to_owned())?
            .trim()
            .parse::<u64>()
            .map_err(|e| format!("invalid sample MEMAVAIL: {e}"))?;
        let log_bytes = extract_field(&sh.body, "LOG_BYTES")
            .ok_or_else(|| "sample missing LOG_BYTES".to_owned())?
            .trim()
            .parse::<u64>()
            .map_err(|e| format!("invalid sample LOG_BYTES: {e}"))?;
        let alive = match extract_field(&sh.body, "ALIVE").as_deref() {
            Some("yes") => true,
            Some("no") => false,
            other => return Err(format!("invalid sample ALIVE={other:?}")),
        };
        let status_line = sh
            .body
            .lines()
            .find(|l| l.contains("State:") && l.contains("VmRSS:"))
            .unwrap_or("")
            .to_owned();
        let state = status_line
            .split_whitespace()
            .skip_while(|w| *w != "State:")
            .nth(1)
            .unwrap_or("")
            .to_owned();
        Ok(Self {
            pid,
            mem_available_kb,
            log_bytes,
            alive,
            state,
            vm_rss_kb: parse_first_u64_after(&status_line, "VmRSS:"),
            vm_hwm_kb: parse_first_u64_after(&status_line, "VmHWM:"),
            threads: parse_first_u64_after(&status_line, "Threads:"),
            raw: sh.body.clone(),
        })
    }
}

#[derive(Debug, Clone)]
pub struct ProofReport {
    pub raw: String,
    pub pid: Option<u32>,
    pub i2c_fds: u64,
    pub has_catplay: bool,
    pub has_libc: bool,
    pub has_libdbus: bool,
    pub has_libunwind: bool,
}

impl ProofReport {
    pub fn parse(sh: &ShResponse) -> Result<Self, String> {
        if sh.timed_out {
            return Err("proof command timed out".to_owned());
        }
        if sh.truncated {
            return Err("proof output truncated".to_owned());
        }
        if sh.rc != 0 {
            return Err(format!("proof command exited with rc={}", sh.rc));
        }
        if !sh.body.lines().any(|l| l.trim() == PROOF_DONE) {
            return Err("proof output missing PROOF_DONE".to_owned());
        }
        let i2c_fds = extract_field(&sh.body, "I2C_FDS")
            .ok_or_else(|| "proof output missing I2C_FDS".to_owned())?
            .trim()
            .parse::<u64>()
            .map_err(|e| format!("invalid I2C_FDS: {e}"))?;
        let pid = extract_field(&sh.body, "PID")
            .map(|s| s.trim().to_owned())
            .filter(|s| !s.is_empty())
            .and_then(|s| s.parse::<u32>().ok());
        Ok(Self {
            raw: sh.body.clone(),
            pid,
            i2c_fds,
            has_catplay: sh.body.contains("catplay_c2a"),
            has_libc: sh.body.contains("libc.so"),
            has_libdbus: sh.body.contains("libdbus-1.so.3"),
            has_libunwind: sh.body.contains("libunwind.so.1"),
        })
    }
}

#[derive(Debug, Clone)]
pub struct UserspaceConfig {
    pub rootfs_archive: PathBuf,
    pub overlay_dir: Option<PathBuf>,
    pub out_dir: PathBuf,
    pub window_secs: u64,
}

impl UserspaceConfig {
    pub fn validate(&self) -> Result<(), String> {
        if self.window_secs < MIN_WINDOW_SECS || self.window_secs > MAX_WINDOW_SECS {
            return Err(format!(
                "window must be between {MIN_WINDOW_SECS} and {MAX_WINDOW_SECS} seconds"
            ));
        }
        Ok(())
    }

    /// Local path of a current-pin overlay source: `<overlay_dir>/<basename>`
    /// when `--overlay-dir` is given, otherwise the read-only jLap build path.
    pub fn overlay_source(&self, file: &OverlayFile) -> PathBuf {
        match &self.overlay_dir {
            Some(dir) => dir.join(file.name),
            None => PathBuf::from(file.default_source),
        }
    }
}

#[derive(Debug, Clone)]
pub struct UserspaceError {
    pub step: &'static str,
    pub message: String,
    pub interrupted: bool,
}

impl UserspaceError {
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

impl fmt::Display for UserspaceError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "[{}] {}", self.step, self.message)
    }
}

impl std::error::Error for UserspaceError {}

#[derive(Debug, Clone)]
pub struct UserspaceReport {
    pub passed: bool,
    pub init_rc: Option<i32>,
    pub app_alive_full_window: bool,
    pub killed: String,
    pub min_mem_kb: Option<u64>,
    pub max_vm_rss_kb: Option<u64>,
    pub max_vm_hwm_kb: Option<u64>,
    pub max_threads: Option<u64>,
    pub max_log_bytes: Option<u64>,
    pub preapp_mem_kb: Option<u64>,
    pub app_gone: Option<bool>,
    pub failures: Vec<String>,
    pub raw_log: String,
}

#[derive(Debug, Clone)]
pub struct UserspaceOutcome {
    pub report: Option<UserspaceReport>,
    pub error: Option<UserspaceError>,
    pub cleanup_attempted: bool,
    pub cleanup_verified: bool,
    pub cleanup_error: Option<String>,
    pub ncm_cleaned_ok: Option<bool>,
    pub gate_before: Option<GateSnapshot>,
    pub gate_after: Option<GateSnapshot>,
    pub status_unchanged: Option<bool>,
    pub deadman_armed_after: bool,
}

impl UserspaceOutcome {
    pub fn exit_code(&self) -> i32 {
        if self.cleanup_attempted && !self.cleanup_verified {
            return EXIT_CLEANUP_FAILED;
        }
        if self.error.is_some() {
            return 1;
        }
        match &self.report {
            Some(r) if r.passed => 0,
            Some(_) => 2,
            None => 1,
        }
    }
}

pub struct UserspaceTransports<'a> {
    pub serial: &'a mut dyn SerialTransport,
    pub host: &'a mut dyn HostOps,
    pub stage_sender: &'a mut dyn StageSender,
}

#[derive(Debug, Default)]
struct UserspaceState {
    mount_attempted: bool,
    virtual_mounts_attempted: bool,
    chroot_procs_started: bool,
    deadman_armed: bool,
    ncm_addr_added: bool,
    ncm_brought_up: bool,
    cleanup_attempted: bool,
    cleanup_verified: bool,
    cleanup_error: Option<String>,
    ncm_cleaned_ok: Option<bool>,
    gate_before: Option<GateSnapshot>,
    gate_after: Option<GateSnapshot>,
    status_unchanged: Option<bool>,
}

pub struct UserspaceGuard<'a, 't> {
    state: UserspaceState,
    transcripts: &'a TranscriptWriter,
    transports: &'a mut UserspaceTransports<'t>,
    finished: bool,
}

fn map_transport_err(step: &'static str, err: TransportError) -> UserspaceError {
    match err {
        TransportError::Interrupted => UserspaceError::interrupted(step),
        other => UserspaceError::new(step, other.to_string()),
    }
}

fn send_line(
    transports: &mut UserspaceTransports<'_>,
    transcripts: &TranscriptWriter,
    cmd: UserCommand,
    transcript_name: &str,
    drain: Duration,
    timeout: Duration,
    ignore_stop: bool,
) -> Result<ShResponse, UserspaceError> {
    let step = cmd.label();
    transcripts.log_event(transports.host.unix_ms(), step, cmd.wire_line());
    let exchange = match transports.serial.send_line(LineRequest {
        path: Path::new(STAGE_N1_SERIAL_PATH),
        line: cmd.wire_line(),
        drain,
        timeout,
        max_bytes: SERIAL_MAX_RESPONSE_BYTES,
        ignore_stop,
    }) {
        Ok(ex) => ex,
        Err(TransportError::Interrupted) => return Err(UserspaceError::interrupted(step)),
        Err(e) => return Err(UserspaceError::new(step, e.to_string())),
    };
    transcripts
        .write_bytes(transcript_name, &exchange.raw)
        .map_err(|e| UserspaceError::new(step, e.to_string()))?;
    parse_sh_response(&exchange.raw).map_err(|e| UserspaceError::new(step, e.to_string()))
}

fn send_fast_command(
    transports: &mut UserspaceTransports<'_>,
    transcripts: &TranscriptWriter,
    cmd: UserCommand,
    transcript_name: &str,
    ignore_stop: bool,
) -> Result<ShResponse, UserspaceError> {
    send_line(
        transports,
        transcripts,
        cmd,
        transcript_name,
        SERIAL_LINE_DRAIN,
        Duration::from_secs(10),
        ignore_stop,
    )
}

fn send_status(
    transports: &mut UserspaceTransports<'_>,
    transcripts: &TranscriptWriter,
    transcript_name: &str,
    ignore_stop: bool,
) -> Result<(StatusInfo, Vec<u8>), UserspaceError> {
    let exchange = match transports.serial.send_command(SerialRequest {
        path: Path::new(STAGE_N1_SERIAL_PATH),
        cmd: DeviceCommand::Status,
        drain: Duration::from_millis(if ignore_stop { 1500 } else { 2000 }),
        timeout: Duration::from_secs(5),
        max_bytes: SERIAL_SHORT_MAX_BYTES,
        status_version_needle: Some("7.2.13"),
        ignore_stop,
    }) {
        Ok(ex) => ex,
        Err(TransportError::Interrupted) => return Err(UserspaceError::interrupted("status")),
        Err(e) => return Err(UserspaceError::new("status", e.to_string())),
    };
    transcripts
        .write_bytes(transcript_name, &exchange.raw)
        .map_err(|e| UserspaceError::new("status", e.to_string()))?;
    let st = parse_status_line(&exchange.raw)
        .map_err(|e| UserspaceError::new("status", e.to_string()))?;
    Ok((st, exchange.raw))
}

fn send_receiver_done_check(
    transports: &mut UserspaceTransports<'_>,
    transcripts: &TranscriptWriter,
) -> Result<ShResponse, UserspaceError> {
    send_line(
        transports,
        transcripts,
        UserCommand::WaitReceiver,
        "wait-receiver.transcript",
        SERIAL_LINE_DRAIN,
        Duration::from_secs(35),
        false,
    )
}

impl<'a, 't> UserspaceGuard<'a, 't> {
    fn new(transcripts: &'a TranscriptWriter, transports: &'a mut UserspaceTransports<'t>) -> Self {
        Self {
            state: UserspaceState::default(),
            transcripts,
            transports,
            finished: false,
        }
    }

    fn run_cmd(
        &mut self,
        cmd: UserCommand,
        transcript_name: &str,
    ) -> Result<ShResponse, UserspaceError> {
        send_fast_command(
            self.transports,
            self.transcripts,
            cmd,
            transcript_name,
            false,
        )
    }

    fn renew_deadman(&mut self, transcript_name: &str) -> Result<(), UserspaceError> {
        if !self.state.deadman_armed {
            return Ok(());
        }
        let sh = send_fast_command(
            self.transports,
            self.transcripts,
            UserCommand::RenewDeadman,
            transcript_name,
            false,
        )?;
        if sh.rc != 0
            || sh.timed_out
            || sh.truncated
            || !sh.body.lines().any(|l| l.trim() == DEADMAN_RENEWED)
        {
            return Err(UserspaceError::new(
                "renew-deadman",
                format!(
                    "deadman renew failed: rc={} timed_out={} body={:?}",
                    sh.rc, sh.timed_out, sh.body
                ),
            ));
        }
        self.transcripts.log_event(
            self.transports.host.unix_ms(),
            "deadman-renew",
            DEADMAN_RENEWED,
        );
        Ok(())
    }

    fn finish(&mut self) {
        if self.finished {
            return;
        }
        self.finished = true;

        let mut cleanup_errors: Vec<String> = Vec::new();
        let needs_device_cleanup = self.state.mount_attempted
            || self.state.virtual_mounts_attempted
            || self.state.chroot_procs_started
            || self.state.deadman_armed;
        let mut unmount_ok = false;

        if needs_device_cleanup {
            self.state.cleanup_attempted = true;

            // Best-effort lease extension so the deadman does not race cleanup.
            if self.state.deadman_armed {
                let _ = send_line(
                    self.transports,
                    self.transcripts,
                    UserCommand::RenewDeadman,
                    "cleanup-deadman-renew.transcript",
                    SERIAL_LINE_DRAIN,
                    Duration::from_secs(5),
                    true,
                );
            }

            // Kill receivers (nc/gunzip/tar) and chroot processes, poll until
            // gone, retry unmount with rechecks; leave the deadman armed until
            // mount gone is confirmed by the post-cleanup gate.
            let mut last_cycle_errors: Vec<String> = Vec::new();
            for cycle in 0..2 {
                let mut cycle_errors: Vec<String> = Vec::new();

                match send_line(
                    self.transports,
                    self.transcripts,
                    UserCommand::KillReceivers,
                    &format!("cleanup-kill-receivers-{cycle}.transcript"),
                    SERIAL_LINE_DRAIN,
                    CLEANUP_CMD_TIMEOUT,
                    true,
                ) {
                    Ok(sh)
                        if !sh.timed_out
                            && !sh.truncated
                            && sh.body.contains("KILL_RECEIVERS_DONE") => {}
                    Ok(sh) => cycle_errors.push(format!(
                        "kill-receivers cycle {cycle} unexpected response rc={} timed_out={}",
                        sh.rc, sh.timed_out
                    )),
                    Err(e) => cycle_errors.push(format!("kill-receivers cycle {cycle} failed: {e}")),
                }

                match send_line(
                    self.transports,
                    self.transcripts,
                    UserCommand::KillChroot,
                    &format!("cleanup-kill-chroot-{cycle}.transcript"),
                    SERIAL_LINE_DRAIN,
                    CLEANUP_CMD_TIMEOUT,
                    true,
                ) {
                    Ok(sh)
                        if !sh.timed_out
                            && !sh.truncated
                            && sh.body.contains("KILL_CHROOT_DONE") => {}
                    Ok(sh) => cycle_errors.push(format!(
                        "kill-chroot cycle {cycle} unexpected response rc={} timed_out={}",
                        sh.rc, sh.timed_out
                    )),
                    Err(e) => cycle_errors.push(format!("kill-chroot cycle {cycle} failed: {e}")),
                }

                let mut procs_gone = false;
                let mut last_proc_body = String::new();
                for poll in 0..5 {
                    match send_line(
                        self.transports,
                        self.transcripts,
                        UserCommand::CheckProcessesGone,
                        "cleanup-check-processes.transcript",
                        SERIAL_LINE_DRAIN,
                        Duration::from_secs(5),
                        true,
                    ) {
                        Ok(sh) if !sh.timed_out && !sh.truncated && sh.rc == 0 => {
                            let alive = sh.body.lines().any(|l| {
                                let t = l.trim();
                                t.starts_with("CHROOT_ALIVE=") || t.starts_with("RECV_ALIVE=")
                            });
                            last_proc_body = sh.body.clone();
                            if !alive && sh.body.lines().any(|l| l.trim() == "PROCS_GONE") {
                                procs_gone = true;
                                break;
                            }
                        }
                        Ok(sh) => {
                            last_proc_body = sh.body.clone();
                            if poll == 4 {
                                cycle_errors.push(format!(
                                    "check-processes-gone unexpected rc={} timed_out={}",
                                    sh.rc, sh.timed_out
                                ));
                            }
                        }
                        Err(e) => {
                            cycle_errors.push(format!("check-processes-gone failed: {e}"));
                            break;
                        }
                    }
                    if poll < 4 {
                        let _ = self
                            .transports
                            .host
                            .sleep(Duration::from_millis(200), true);
                    }
                }
                if !procs_gone {
                    cycle_errors.push(format!(
                        "processes remain after kill/poll cycle {cycle}: {:?}",
                        last_proc_body.trim()
                    ));
                }

                let mut cycle_unmounted = false;
                match send_line(
                    self.transports,
                    self.transcripts,
                    UserCommand::UnmountRootfs,
                    "cleanup-unmount.transcript",
                    SERIAL_LINE_DRAIN,
                    CLEANUP_CMD_TIMEOUT,
                    true,
                ) {
                    Ok(sh) => {
                        let gone = !sh.timed_out
                            && !sh.truncated
                            && sh.rc == 0
                            && sh.body.lines().any(|l| l.trim() == "CLEAN_MOUNT_GONE")
                            && !sh.body.lines().any(|l| l.trim() == "MOUNT_REMAINS");
                        if gone {
                            cycle_unmounted = true;
                        } else {
                            cycle_errors.push(format!(
                                "unmount left {ROOTFS_MOUNT} mounted or malformed cycle {cycle} (rc={} timed_out={} body={:?})",
                                sh.rc, sh.timed_out, sh.body
                            ));
                        }
                    }
                    Err(e) => cycle_errors.push(format!("unmount cycle {cycle} failed: {e}")),
                }

                if procs_gone && cycle_unmounted {
                    unmount_ok = true;
                    last_cycle_errors.clear();
                    self.transcripts.log_event(
                        self.transports.host.unix_ms(),
                        "cleanup-unmount",
                        "CLEAN_MOUNT_GONE",
                    );
                    break;
                }
                last_cycle_errors = cycle_errors;
                if cycle == 0 {
                    let _ = self
                        .transports
                        .host
                        .sleep(Duration::from_millis(500), true);
                }
            }
            if !unmount_ok {
                if last_cycle_errors.is_empty() {
                    cleanup_errors.push(format!("cleanup did not confirm {ROOTFS_MOUNT} gone"));
                } else {
                    cleanup_errors.extend(last_cycle_errors);
                }
                cleanup_errors.push(
                    "deadman remains armed because mount-gone was not confirmed".to_owned(),
                );
            }
        }

        if (self.state.ncm_addr_added || self.state.ncm_brought_up)
            && self.state.ncm_cleaned_ok.is_none()
        {
            self.run_ncm_cleanup();
            if self.state.ncm_cleaned_ok != Some(true) {
                cleanup_errors.push("host NCM cleanup failed".to_owned());
            }
        }

        if let Some(before) = self.state.gate_before.clone() {
            self.state.cleanup_attempted = true;
            match send_line(
                self.transports,
                self.transcripts,
                UserCommand::Gate,
                "gate-after.transcript",
                SERIAL_LINE_DRAIN,
                CLEANUP_CMD_TIMEOUT,
                true,
            ) {
                Ok(sh) => match GateSnapshot::parse(&sh) {
                    Ok(after) => {
                        self.transcripts
                            .write_text(
                                "gate-after.txt",
                                &format!(
                                    "uname={}\nconfig={}\ngadgets={}\nudc={}\nrole={}\nnets={}\ni2c={}\nsdio={}\nbt={}\nmem_available_kb={}\nroot_mounts={}\n",
                                    after.uname,
                                    after.config_sha256,
                                    after.gadgets,
                                    after.udc,
                                    after.role,
                                    after.nets,
                                    after.i2c,
                                    after.sdio,
                                    after.bt,
                                    after.mem_available_kb,
                                    after.root_mounts
                                ),
                            )
                            .ok();
                        if let Err(e) = after.validate(0) {
                            cleanup_errors.push(format!("post-cleanup gate invalid: {e}"));
                        }
                        if let Err(e) = before.same_management_state(&after) {
                            cleanup_errors.push(e);
                        }
                        self.state.gate_after = Some(after);
                    }
                    Err(e) => cleanup_errors.push(format!("post-cleanup gate parse failed: {e}")),
                },
                Err(e) => cleanup_errors.push(format!("post-cleanup gate failed: {e}")),
            }

            match send_status(
                self.transports,
                self.transcripts,
                "status-after.transcript",
                true,
            ) {
                Ok((st, _)) => {
                    let intact = st.is_stage_n1_preflight();
                    self.state.status_unchanged = Some(intact);
                    if !intact {
                        cleanup_errors.push(format!(
                            "post-cleanup STATUS is not Stage-N1: {}",
                            st.raw_line
                        ));
                    }
                }
                Err(e) => {
                    self.state.status_unchanged = Some(false);
                    cleanup_errors.push(format!("post-cleanup STATUS failed: {e}"));
                }
            }

            let mount_gone_confirmed = unmount_ok
                && self
                    .state
                    .gate_after
                    .as_ref()
                    .is_some_and(|after| after.root_mounts == 0);
            if self.state.deadman_armed && mount_gone_confirmed {
                match send_line(
                    self.transports,
                    self.transcripts,
                    UserCommand::DisarmDeadman,
                    "cleanup-disarm-deadman.transcript",
                    SERIAL_LINE_DRAIN,
                    CLEANUP_CMD_TIMEOUT,
                    true,
                ) {
                    Ok(sh)
                        if !sh.timed_out
                            && !sh.truncated
                            && sh.body.lines().any(|l| l.trim() == DEADMAN_CANCELLED) =>
                    {
                        self.state.deadman_armed = false;
                        self.transcripts.log_event(
                            self.transports.host.unix_ms(),
                            "cleanup-deadman",
                            DEADMAN_CANCELLED,
                        );
                    }
                    Ok(sh) => cleanup_errors.push(format!(
                        "disarm-deadman unexpected response rc={} timed_out={} body={:?}",
                        sh.rc, sh.timed_out, sh.body
                    )),
                    Err(e) => cleanup_errors.push(format!("disarm-deadman failed: {e}")),
                }
            }
        }

        if needs_device_cleanup || self.state.gate_before.is_some() {
            if cleanup_errors.is_empty() {
                self.state.cleanup_verified = true;
                self.state.cleanup_error = None;
                self.transcripts.log_event(
                    self.transports.host.unix_ms(),
                    "cleanup",
                    "CLEANUP_VERIFIED",
                );
            } else {
                self.state.cleanup_verified = false;
                let msg = cleanup_errors.join("; ");
                self.state.cleanup_error = Some(msg.clone());
                let _ = self
                    .transcripts
                    .write_text("cleanup-failed.txt", &format!("{msg}\n"));
                self.transcripts.log_event(
                    self.transports.host.unix_ms(),
                    "cleanup",
                    &format!("CLEANUP_FAILED: {msg}"),
                );
            }
        }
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
                        &format!(
                            "FAILED: {NCM_IFACE} still has IPv4 address: {:?}",
                            snap.ipv4_output
                        ),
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
}

impl Drop for UserspaceGuard<'_, '_> {
    fn drop(&mut self) {
        self.finish();
    }
}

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

fn app_log_has_booting(lines: &[String]) -> bool {
    lines.iter().any(|l| l == "Booting!!")
}

fn app_log_has_exact_msg(lines: &[String], msg: &str) -> bool {
    let suffix = format!("] {msg}");
    lines
        .iter()
        .any(|l| l.contains("catplay_c2a") && l.ends_with(&suffix))
}

fn read_log_body(sh: &ShResponse) -> Result<String, String> {
    if sh.timed_out {
        return Err("log read timed out".to_owned());
    }
    if sh.truncated {
        return Err("log read truncated".to_owned());
    }
    if sh.rc != 0 {
        return Err(format!("log read exited with rc={}", sh.rc));
    }
    let mut lines: Vec<&str> = sh.body.lines().collect();
    match lines.last() {
        Some(last) if last.trim() == LOG_DONE => {
            lines.pop();
        }
        _ => return Err("log output missing LOG_DONE".to_owned()),
    }
    Ok(lines.join("\n"))
}

fn run_flow(
    cfg: &UserspaceConfig,
    guard: &mut UserspaceGuard<'_, '_>,
) -> Result<UserspaceReport, UserspaceError> {
    cfg.validate()
        .map_err(|e| UserspaceError::new("config", e))?;

    // Preflight pinned local input.
    let (sha, len) = guard
        .transports
        .host
        .file_sha256_and_len(&cfg.rootfs_archive)
        .map_err(|e| {
            UserspaceError::new(
                "preflight",
                format!("hash {}: {e}", cfg.rootfs_archive.display()),
            )
        })?;
    if len != ROOTFS_ARCHIVE_SIZE || sha != ROOTFS_ARCHIVE_SHA256 {
        return Err(UserspaceError::new(
            "preflight",
            format!(
                "rootfs archive mismatch: len={len} (expected {ROOTFS_ARCHIVE_SIZE}), sha256={sha} (expected {ROOTFS_ARCHIVE_SHA256})"
            ),
        ));
    }
    guard.transcripts.log_event(
        guard.transports.host.unix_ms(),
        "preflight",
        &format!("pinned rootfs len={len} sha256={sha}"),
    );

    // Preflight every current-pin overlay source before touching the device.
    let mut overlay_manifest = format!(
        "pin={CATPLAY_PIN_COMMIT}\nbase_archive={} len={ROOTFS_ARCHIVE_SIZE} sha256={ROOTFS_ARCHIVE_SHA256}\n",
        cfg.rootfs_archive.display()
    );
    for file in OVERLAY_FILES {
        let src = cfg.overlay_source(file);
        let (sha, len) = guard
            .transports
            .host
            .file_sha256_and_len(&src)
            .map_err(|e| {
                UserspaceError::new("preflight-overlay", format!("hash {}: {e}", src.display()))
            })?;
        if len != file.size || sha != file.sha256 {
            return Err(UserspaceError::new(
                "preflight-overlay",
                format!(
                    "overlay {} mismatch at {}: len={len} (expected {}), sha256={sha} (expected {})",
                    file.name,
                    src.display(),
                    file.size,
                    file.sha256
                ),
            ));
        }
        guard.transcripts.log_event(
            guard.transports.host.unix_ms(),
            "preflight-overlay",
            &format!(
                "{} <- {} len={len} sha256={sha}",
                file.rootfs_path,
                src.display()
            ),
        );
        overlay_manifest.push_str(&format!(
            "{} source={} len={len} sha256={sha} mode={}\n",
            file.rootfs_path,
            src.display(),
            file.mode
        ));
    }
    guard
        .transcripts
        .write_text("overlay-manifest.txt", &overlay_manifest)
        .map_err(|e| UserspaceError::new("preflight-overlay", e.to_string()))?;

    // Host preconditions: Stage-N1 serial and untouched NCM interface.
    let snap = guard
        .transports
        .host
        .inspect_iface(NCM_IFACE)
        .map_err(|e| UserspaceError::new("preflight", format!("inspect {NCM_IFACE}: {e}")))?;
    guard
        .transcripts
        .write_text(
            "iface-before.txt",
            &format!(
                "exists={} is_up={} ipv4={:?}\n",
                snap.exists, snap.is_up, snap.ipv4_output
            ),
        )
        .map_err(|e| UserspaceError::new("preflight", e.to_string()))?;
    if !snap.exists {
        return Err(UserspaceError::new(
            "preflight",
            format!("host NCM interface {NCM_IFACE} does not exist"),
        ));
    }
    if snap.has_ipv4_addr() {
        return Err(UserspaceError::new(
            "preflight",
            format!(
                "{NCM_IFACE} already has IPv4 before run: {:?}",
                snap.ipv4_output
            ),
        ));
    }
    let comp = guard
        .transports
        .host
        .lsusb_count(USB_COMPOSITE_VID_PID)
        .map_err(|e| UserspaceError::new("preflight", format!("lsusb composite: {e}")))?;
    let fel = guard
        .transports
        .host
        .lsusb_count(USB_FEL_VID_PID)
        .map_err(|e| UserspaceError::new("preflight", format!("lsusb fel: {e}")))?;
    let serial_path = Path::new(STAGE_N1_SERIAL_PATH);
    if comp != 1 || fel != 0 || !guard.transports.host.path_exists(serial_path) {
        return Err(UserspaceError::new(
            "preflight",
            format!(
                "Stage-N1 not ready: composite={comp} fel={fel} serial_exists={}",
                guard.transports.host.path_exists(serial_path)
            ),
        ));
    }

    // STATUS preflight (up to 3 attempts).
    let mut pre_ok = false;
    let mut last_error = String::new();
    for attempt in 1..=3 {
        match send_status(guard.transports, guard.transcripts, "pre-status.txt", false) {
            Ok((st, _)) => {
                if st.is_stage_n1_preflight() {
                    guard.transcripts.log_event(
                        guard.transports.host.unix_ms(),
                        "preflight",
                        &format!("ok: {}", st.raw_line),
                    );
                    pre_ok = true;
                    break;
                }
                last_error = format!("unexpected STATUS: {}", st.raw_line);
            }
            Err(e) => {
                last_error = e.to_string();
                guard.transcripts.log_event(
                    guard.transports.host.unix_ms(),
                    "preflight",
                    &format!("STATUS retry {attempt}: {e}"),
                );
            }
        }
        if attempt < 3 {
            guard
                .transports
                .host
                .sleep(Duration::from_secs(1), false)
                .map_err(|e| map_transport_err("preflight", e))?;
        }
    }
    if !pre_ok {
        return Err(UserspaceError::new(
            "preflight",
            format!(
                "Stage-N1 STATUS did not confirm zero_nand=0, udc_state=configured, 7.2.13-c2a: {last_error}"
            ),
        ));
    }

    // First read-only device gate + snapshot baseline.
    let gate_sh = guard.run_cmd(UserCommand::Gate, "gate-before.transcript")?;
    let gate_before =
        GateSnapshot::parse(&gate_sh).map_err(|e| UserspaceError::new("gate-before", e))?;
    gate_before
        .validate(0)
        .map_err(|e| UserspaceError::new("gate-before", e))?;
    guard.transcripts.log_event(
        guard.transports.host.unix_ms(),
        "gate-before",
        &format!(
            "PASS uname={} mem_available_kb={} gadgets={} udc={} role={} nets={} i2c={} sdio={} bt={}",
            gate_before.uname,
            gate_before.mem_available_kb,
            gate_before.gadgets,
            gate_before.udc,
            gate_before.role,
            gate_before.nets,
            gate_before.i2c,
            gate_before.sdio,
            gate_before.bt
        ),
    );
    guard.state.gate_before = Some(gate_before.clone());
    guard
        .transcripts
        .write_text(
            "gate-before.txt",
            &format!(
                "uname={}\ncmdline={}\ncompat={}\nconfig={}\nmem_available_kb={}\ngadgets={}\nudc={}\nrole={}\nnets={}\ni2c={}\nsdio={}\nbt={}\nroot_mounts={}\n",
                gate_before.uname,
                gate_before.cmdline,
                gate_before.compat,
                gate_before.config_sha256,
                gate_before.mem_available_kb,
                gate_before.gadgets,
                gate_before.udc,
                gate_before.role,
                gate_before.nets,
                gate_before.i2c,
                gate_before.sdio,
                gate_before.bt,
                gate_before.root_mounts
            ),
        )
        .map_err(|e| UserspaceError::new("gate-before", e.to_string()))?;

    // Arm the device-side deadman BEFORE mounting/staging anything. It stays
    // armed (setsid/detached, ~75s unchanged-lease timeout) until mount-gone is
    // confirmed by cleanup and the post-cleanup gate.
    guard.state.deadman_armed = true;
    let arm_sh = guard.run_cmd(UserCommand::ArmDeadman, "deadman-arm.transcript")?;
    if arm_sh.rc != 0
        || arm_sh.timed_out
        || arm_sh.truncated
        || !arm_sh.body.lines().any(|l| l.trim() == DEADMAN_ARMED)
    {
        return Err(UserspaceError::new(
            "arm-deadman",
            format!(
                "device deadman did not arm: rc={} timed_out={} body={:?}",
                arm_sh.rc, arm_sh.timed_out, arm_sh.body
            ),
        ));
    }
    guard.transcripts.log_event(
        guard.transports.host.unix_ms(),
        "arm-deadman",
        &format!("{DEADMAN_ARMED} timeout={DEADMAN_TIMEOUT_SECS}s setsid"),
    );

    // Mount tmpfs rootfs directory.
    guard.state.mount_attempted = true;
    let mount_sh = guard.run_cmd(UserCommand::MountRootfs, "mount-rootfs.transcript")?;
    if mount_sh.rc != 0
        || mount_sh.timed_out
        || mount_sh.truncated
        || !mount_sh.body.lines().any(|l| l.trim() == "MOUNT_OK")
    {
        return Err(UserspaceError::new(
            "mount-rootfs",
            format!(
                "mount failed: rc={} timed_out={} body={:?}",
                mount_sh.rc, mount_sh.timed_out, mount_sh.body
            ),
        ));
    }
    guard.transcripts.log_event(
        guard.transports.host.unix_ms(),
        "mount-rootfs",
        &format!("MOUNT_OK at {ROOTFS_MOUNT}"),
    );
    guard.renew_deadman("deadman-renew-mount.transcript")?;

    // Configure host NCM transiently, mirroring the proven app-smoke staging path.
    if !snap.is_up {
        guard.state.ncm_brought_up = true;
        guard
            .transports
            .host
            .iface_set_link_up(NCM_IFACE)
            .map_err(|e| UserspaceError::new("ncm-setup", format!("set link up: {e}")))?;
    }
    guard.state.ncm_addr_added = true;
    guard
        .transports
        .host
        .iface_add_ipv4(NCM_IFACE, NCM_HOST_ADDR_CIDR)
        .map_err(|e| UserspaceError::new("ncm-setup", format!("add {NCM_HOST_ADDR_CIDR}: {e}")))?;
    let route = guard
        .transports
        .host
        .iface_route_get(NCM_DEVICE_IP)
        .map_err(|e| UserspaceError::new("ncm-setup", format!("route get {NCM_DEVICE_IP}: {e}")))?;
    if !route.contains(NCM_IFACE) {
        return Err(UserspaceError::new(
            "ncm-setup",
            format!("route to {NCM_DEVICE_IP} does not use {NCM_IFACE}: {route:?}"),
        ));
    }
    guard.transcripts.log_event(
        guard.transports.host.unix_ms(),
        "ncm-setup",
        &format!(
            "configured {NCM_HOST_ADDR_CIDR} on {NCM_IFACE}; route={}",
            route.trim()
        ),
    );
    guard.renew_deadman("deadman-renew-recv.transcript")?;

    // Start receiver, stream pinned rootfs archive, wait for extraction marker.
    let recv_sh = guard.run_cmd(UserCommand::StartReceiver, "start-receiver.transcript")?;
    if recv_sh.rc != 0
        || recv_sh.timed_out
        || recv_sh.truncated
        || !recv_sh.body.lines().any(|l| l.trim() == "RECV_STARTED")
    {
        return Err(UserspaceError::new(
            "start-receiver",
            format!(
                "failed to start receiver: rc={} body={:?}",
                recv_sh.rc, recv_sh.body
            ),
        ));
    }
    let bytes_sent = guard
        .transports
        .stage_sender
        .send_stage_archive(&cfg.rootfs_archive, NCM_IFACE, guard.transports.host)
        .map_err(|e| map_transport_err("send-rootfs", e))?;
    if bytes_sent != ROOTFS_ARCHIVE_SIZE {
        return Err(UserspaceError::new(
            "send-rootfs",
            format!("sent {bytes_sent} bytes != expected {ROOTFS_ARCHIVE_SIZE}"),
        ));
    }
    guard.transcripts.log_event(
        guard.transports.host.unix_ms(),
        "send-rootfs",
        &format!("sent {bytes_sent} bytes to {NCM_DEVICE_IP}:9002"),
    );
    guard.renew_deadman("deadman-renew-rootfs-sent.transcript")?;
    let wait_sh = send_receiver_done_check(guard.transports, guard.transcripts)?;
    let wait_done = wait_sh
        .body
        .lines()
        .find_map(|l| l.trim().strip_prefix("RECV_DONE="));
    if wait_sh.rc != 0
        || wait_sh.timed_out
        || wait_sh.truncated
        || wait_done != Some("0")
        || !wait_sh.body.contains("RECV_DONE=0")
    {
        return Err(UserspaceError::new(
            "wait-receiver",
            format!(
                "rootfs extraction did not complete cleanly: rc={} body={:?}",
                wait_sh.rc, wait_sh.body
            ),
        ));
    }
    guard.transcripts.log_event(
        guard.transports.host.unix_ms(),
        "wait-receiver",
        "RECV_DONE=0",
    );
    guard.renew_deadman("deadman-renew-rootfs-done.transcript")?;

    // Verify pinned base image bytes before overlaying or executing anything.
    for (cmd, transcript, marker) in [
        (
            UserCommand::VerifyRootfsA,
            "verify-rootfs-a.transcript",
            "ROOTFS_A_OK",
        ),
        (
            UserCommand::VerifyRootfsB,
            "verify-rootfs-b.transcript",
            "ROOTFS_B_OK",
        ),
        (
            UserCommand::VerifyRootfsC,
            "verify-rootfs-c.transcript",
            "ROOTFS_C_OK",
        ),
    ] {
        let sh = guard.run_cmd(cmd, transcript)?;
        if sh.rc != 0
            || sh.timed_out
            || sh.truncated
            || !sh.body.lines().any(|l| l.trim() == marker)
        {
            return Err(UserspaceError::new(
                cmd.label(),
                format!(
                    "base rootfs verification failed: rc={} body={:?}",
                    sh.rc, sh.body
                ),
            ));
        }
        guard
            .transcripts
            .log_event(guard.transports.host.unix_ms(), cmd.label(), marker);
    }

    guard.renew_deadman("deadman-renew-overlay-pre.transcript")?;

    // Stream the current-pin compiled runtime/module overlay over NCM.
    let ov_recv_sh = guard.run_cmd(
        UserCommand::StartOverlayReceiver,
        "start-overlay-receiver.transcript",
    )?;
    if ov_recv_sh.rc != 0
        || ov_recv_sh.timed_out
        || ov_recv_sh.truncated
        || !ov_recv_sh.body.lines().any(|l| l.trim() == "OV_STARTED")
    {
        return Err(UserspaceError::new(
            "start-overlay-receiver",
            format!(
                "failed to start overlay receiver: rc={} body={:?}",
                ov_recv_sh.rc, ov_recv_sh.body
            ),
        ));
    }
    for file in OVERLAY_FILES {
        let src = cfg.overlay_source(file);
        let bytes_sent = guard
            .transports
            .stage_sender
            .send_stage_archive(&src, NCM_IFACE, guard.transports.host)
            .map_err(|e| map_transport_err("send-overlay", e))?;
        if bytes_sent != file.size {
            return Err(UserspaceError::new(
                "send-overlay",
                format!(
                    "overlay {} sent {bytes_sent} bytes != expected {}",
                    file.rootfs_path, file.size
                ),
            ));
        }
        guard.transcripts.log_event(
            guard.transports.host.unix_ms(),
            "send-overlay",
            &format!(
                "sent {} bytes for {} from {}",
                bytes_sent,
                file.rootfs_path,
                src.display()
            ),
        );
    }
    guard.renew_deadman("deadman-renew-overlay-sent.transcript")?;
    let ov_wait_sh = send_line(
        guard.transports,
        guard.transcripts,
        UserCommand::WaitOverlayReceiver,
        "wait-overlay-receiver.transcript",
        SERIAL_LINE_DRAIN,
        Duration::from_secs(35),
        false,
    )?;
    if ov_wait_sh.rc != 0
        || ov_wait_sh.timed_out
        || ov_wait_sh.truncated
        || !ov_wait_sh.body.lines().any(|l| l.trim() == "OV_DONE=0")
    {
        return Err(UserspaceError::new(
            "wait-overlay-receiver",
            format!(
                "overlay receive did not complete cleanly: rc={} body={:?}",
                ov_wait_sh.rc, ov_wait_sh.body
            ),
        ));
    }
    guard.transcripts.log_event(
        guard.transports.host.unix_ms(),
        "wait-overlay-receiver",
        "OV_DONE=0",
    );
    guard.renew_deadman("deadman-renew-overlay-done.transcript")?;
    for (cmd, transcript, marker) in [
        (
            UserCommand::VerifyOverlayA,
            "verify-overlay-a.transcript",
            "OVERLAY_A_OK",
        ),
        (
            UserCommand::VerifyOverlayB,
            "verify-overlay-b.transcript",
            "OVERLAY_B_OK",
        ),
    ] {
        let sh = guard.run_cmd(cmd, transcript)?;
        if sh.rc != 0
            || sh.timed_out
            || sh.truncated
            || !sh.body.lines().any(|l| l.trim() == marker)
        {
            return Err(UserspaceError::new(
                cmd.label(),
                format!(
                    "overlay verification failed: rc={} body={:?}",
                    sh.rc, sh.body
                ),
            ));
        }
        guard
            .transcripts
            .log_event(guard.transports.host.unix_ms(), cmd.label(), marker);
    }

    // Safe chroot mounts and device nodes.
    guard.state.virtual_mounts_attempted = true;
    let virt_sh = guard.run_cmd(UserCommand::SetupVirtual, "setup-virtual.transcript")?;
    if virt_sh.rc != 0
        || virt_sh.timed_out
        || virt_sh.truncated
        || !virt_sh.body.lines().any(|l| l.trim() == "VIRTUAL_OK")
    {
        return Err(UserspaceError::new(
            "setup-virtual",
            format!(
                "chroot virtual setup failed: rc={} body={:?}",
                virt_sh.rc, virt_sh.body
            ),
        ));
    }
    let dev_sh = guard.run_cmd(UserCommand::MknodDevices, "mknod-devices.transcript")?;
    if dev_sh.rc != 0
        || dev_sh.timed_out
        || dev_sh.truncated
        || !dev_sh.body.lines().any(|l| l.trim() == "DEV_OK")
    {
        return Err(UserspaceError::new(
            "mknod-devices",
            format!(
                "chroot /dev creation failed: rc={} body={:?}",
                dev_sh.rc, dev_sh.body
            ),
        ));
    }
    let cfg_sh = guard.run_cmd(UserCommand::WriteConfig, "write-config.transcript")?;
    if cfg_sh.rc != 0
        || cfg_sh.timed_out
        || cfg_sh.truncated
        || !cfg_sh.body.lines().any(|l| l.trim() == "CONFIG_OK")
    {
        return Err(UserspaceError::new(
            "write-config",
            format!(
                "safe catplay config write failed: rc={} body={:?}",
                cfg_sh.rc, cfg_sh.body
            ),
        ));
    }
    guard.renew_deadman("deadman-renew-verify-config.transcript")?;
    let cfg_verify_sh = guard.run_cmd(UserCommand::VerifyConfig, "verify-config.transcript")?;
    if cfg_verify_sh.rc != 0
        || cfg_verify_sh.timed_out
        || cfg_verify_sh.truncated
        || !cfg_verify_sh
            .body
            .lines()
            .any(|l| l.trim() == "CONFIG_VERIFIED")
    {
        return Err(UserspaceError::new(
            "verify-config",
            format!(
                "on-device config/i2c-node check failed closed: rc={} body={:?}",
                cfg_verify_sh.rc, cfg_verify_sh.body
            ),
        ));
    }
    guard.transcripts.log_event(
        guard.transports.host.unix_ms(),
        "verify-config",
        "CONFIG_VERIFIED (loopback MFi, selftest off, gadget disabled, no /dev/i2c*)",
    );
    let probe_sh = guard.run_cmd(UserCommand::ChrootProbe, "chroot-probe.transcript")?;
    if probe_sh.rc != 0
        || probe_sh.timed_out
        || probe_sh.truncated
        || !probe_sh.body.contains(EXPECTED_KERNEL_RELEASE)
        || !probe_sh.body.lines().any(|l| l.trim() == "CHROOT_OK")
    {
        return Err(UserspaceError::new(
            "chroot-probe",
            format!(
                "chroot probe failed: rc={} body={:?}",
                probe_sh.rc, probe_sh.body
            ),
        ));
    }

    guard.renew_deadman("deadman-renew-preapp.transcript")?;

    // Memory gate after staging/setup, before starting CatPlay.
    let preapp_sh = guard.run_cmd(UserCommand::PreAppMem, "preapp-mem.transcript")?;
    let preapp =
        PreAppReport::parse(&preapp_sh).map_err(|e| UserspaceError::new("preapp-mem", e))?;
    if preapp.mem_available_kb < MIN_PREAPP_MEM_AVAILABLE_KB {
        return Err(UserspaceError::new(
            "preapp-mem",
            format!(
                "MemAvailable {} KiB < start floor {} KiB after staging full rootfs",
                preapp.mem_available_kb, MIN_PREAPP_MEM_AVAILABLE_KB
            ),
        ));
    }
    if normalized_list(&preapp.gadgets) != normalized_list(&gate_before.gadgets)
        || !preapp.udc.split(',').any(|s| s.trim() == "configured")
    {
        return Err(UserspaceError::new(
            "preapp-mem",
            format!(
                "management USB changed before app start: gadgets={:?} udc={:?}",
                preapp.gadgets, preapp.udc
            ),
        ));
    }
    guard.transcripts.log_event(
        guard.transports.host.unix_ms(),
        "preapp-mem",
        &format!(
            "MemAvailable={} KiB (>= {}); gadgets unchanged",
            preapp.mem_available_kb, MIN_PREAPP_MEM_AVAILABLE_KB
        ),
    );

    // Start only the CatPlay service inside the chroot.
    guard.state.chroot_procs_started = true;
    let start_sh = guard.run_cmd(UserCommand::StartCatplay, "start-catplay.transcript")?;
    if start_sh.rc != 0 || start_sh.timed_out || start_sh.truncated {
        return Err(UserspaceError::new(
            "start-catplay",
            format!(
                "catplay init start failed: rc={} timed_out={} body={:?}",
                start_sh.rc, start_sh.timed_out, start_sh.body
            ),
        ));
    }
    let init_rc = extract_field(&start_sh.body, "INIT_RC")
        .and_then(|v| v.trim().parse::<i32>().ok())
        .ok_or_else(|| {
            UserspaceError::new(
                "start-catplay",
                format!("missing INIT_RC in start output: {:?}", start_sh.body),
            )
        })?;
    if init_rc != 0 || !start_sh.body.lines().any(|l| l.trim() == "START_DONE") {
        return Err(UserspaceError::new(
            "start-catplay",
            format!(
                "catplay init returned INIT_RC={init_rc}: {:?}",
                start_sh.body
            ),
        ));
    }

    guard.renew_deadman("deadman-renew-start.transcript")?;

    // Observe the app for the bounded window with per-second samples.
    let mut failures: Vec<String> = Vec::new();
    let mut samples_text = String::new();
    let mut min_mem_kb: Option<u64> = None;
    let mut max_vm_rss_kb: Option<u64> = None;
    let mut max_vm_hwm_kb: Option<u64> = None;
    let mut max_threads: Option<u64> = None;
    let mut max_log_bytes: Option<u64> = None;
    let mut saw_status = false;
    let mut proof: Option<Result<ProofReport, String>> = None;
    let mut killed = "none".to_owned();
    let mut alive_full_window = false;

    guard
        .transports
        .host
        .sleep(Duration::from_millis(500), false)
        .map_err(|e| map_transport_err("start-wait", e))?;

    let mut index = 0u64;
    while index < cfg.window_secs {
        if index.is_multiple_of(5) {
            guard.renew_deadman(&format!("deadman-renew-sample-{index}.transcript"))?;
        }
        let transcript = format!("sample-{index}.transcript");
        let sh = send_fast_command(
            guard.transports,
            guard.transcripts,
            UserCommand::SampleCatplay,
            &transcript,
            false,
        )?;
        let sample =
            SampleReport::parse(&sh).map_err(|e| UserspaceError::new("sample-catplay", e))?;
        if let Some(pid) = sample.pid {
            // Only record pid; process liveness is checked below via ALIVE.
            let _ = pid;
        }
        samples_text.push_str(&format!(
            "t={index} pid={:?} mem_kb={} log_bytes={} alive={} state={} VmRSS_kb={:?} VmHWM_kb={:?} Threads={:?}\n",
            sample.pid,
            sample.mem_available_kb,
            sample.log_bytes,
            sample.alive,
            sample.state,
            sample.vm_rss_kb,
            sample.vm_hwm_kb,
            sample.threads
        ));
        min_mem_kb = Some(min_mem_kb.map_or(sample.mem_available_kb, |cur| {
            cur.min(sample.mem_available_kb)
        }));
        max_log_bytes =
            Some(max_log_bytes.map_or(sample.log_bytes, |cur| cur.max(sample.log_bytes)));
        if let Some(v) = sample.vm_rss_kb {
            max_vm_rss_kb = Some(max_vm_rss_kb.map_or(v, |cur| cur.max(v)));
        }
        if let Some(v) = sample.vm_hwm_kb {
            max_vm_hwm_kb = Some(max_vm_hwm_kb.map_or(v, |cur| cur.max(v)));
        }
        if let Some(v) = sample.threads {
            max_threads = Some(max_threads.map_or(v, |cur| cur.max(v)));
        }
        if sample.vm_rss_kb.is_some() && sample.vm_hwm_kb.is_some() && sample.threads.is_some() {
            saw_status = true;
        }
        if sample.mem_available_kb < WATCHDOG_KILL_MEM_AVAILABLE_KB {
            killed = "mem".to_owned();
            break;
        }
        if sample.log_bytes > WATCHDOG_MAX_LOG_BYTES {
            killed = "log".to_owned();
            break;
        }
        if !sample.alive {
            killed = "exit".to_owned();
            break;
        }
        if index == 4 && proof.is_none() {
            match send_fast_command(
                guard.transports,
                guard.transcripts,
                UserCommand::ProofCatplay,
                "proof-5s.transcript",
                false,
            ) {
                Ok(p_sh) => match ProofReport::parse(&p_sh) {
                    Ok(p) => {
                        guard.transcripts.write_text("proof-5s.txt", &p.raw).ok();
                        proof = Some(Ok(p));
                    }
                    Err(e) => proof = Some(Err(e)),
                },
                Err(e) => proof = Some(Err(e.to_string())),
            }
        }
        index += 1;
        if index < cfg.window_secs {
            guard
                .transports
                .host
                .sleep(SAMPLE_INTERVAL, false)
                .map_err(|e| map_transport_err("sample-sleep", e))?;
        }
    }
    if killed == "none" && index >= cfg.window_secs {
        alive_full_window = true;
    }

    // Stop the app cleanly, then kill any remaining chrooted processes.
    guard.renew_deadman("deadman-renew-stop.transcript")?;
    if let Err(e) = guard.run_cmd(UserCommand::StopCatplay, "stop-catplay.transcript") {
        failures.push(format!("catplay stop command failed: {e}"));
    }
    let mut app_gone = false;
    for attempt in 0..2 {
        match guard.run_cmd(UserCommand::KillChroot, "kill-chroot.transcript") {
            Ok(sh) if sh.rc == 0 && sh.body.contains("KILL_CHROOT_DONE") => {}
            Ok(sh) => failures.push(format!(
                "kill-chroot attempt {attempt} unexpected rc={}",
                sh.rc
            )),
            Err(e) => {
                failures.push(format!("kill-chroot attempt {attempt} failed: {e}"));
                break;
            }
        }
        match guard.run_cmd(UserCommand::CheckChrootGone, "check-chroot-gone.transcript") {
            Ok(sh) if sh.rc == 0 && sh.body.contains("CHROOT_GONE_CHECK") => {
                let has_alive = sh.body.lines().any(|l| l.trim().starts_with("ALIVE="));
                app_gone = !has_alive;
                if app_gone {
                    break;
                }
            }
            Ok(sh) => failures.push(format!(
                "check-chroot-gone unexpected rc={} body={:?}",
                sh.rc, sh.body
            )),
            Err(e) => {
                failures.push(format!("check-chroot-gone failed: {e}"));
                break;
            }
        }
    }
    if !app_gone {
        failures.push("chrooted CatPlay process still alive after kill".to_owned());
    }

    // Read app log before cleanup unmounts the tmpfs.
    let log_sh = guard.run_cmd(UserCommand::ReadLog, "catplay-log.transcript")?;
    let raw_log = read_log_body(&log_sh).map_err(|e| UserspaceError::new("read-log", e))?;
    guard
        .transcripts
        .write_text("catplay.log", &raw_log)
        .map_err(|e| UserspaceError::new("read-log", e.to_string()))?;
    guard
        .transcripts
        .write_text("samples.txt", &samples_text)
        .map_err(|e| UserspaceError::new("samples", e.to_string()))?;

    // Phase A-equivalent pass criteria.
    if killed != "none" {
        failures.push(format!("app watchdog/early exit: killed={killed}"));
    }
    if !alive_full_window {
        failures.push("app did not stay alive for the full window".to_owned());
    }
    if !saw_status {
        failures.push("samples missing VmRSS/VmHWM/Threads record".to_owned());
    }
    if let Some(min_kb) = min_mem_kb {
        if min_kb < WATCHDOG_KILL_MEM_AVAILABLE_KB {
            failures.push(format!(
                "MemAvailable dropped to {min_kb} KiB (< {WATCHDOG_KILL_MEM_AVAILABLE_KB} KiB floor)"
            ));
        }
    } else {
        failures.push("no MemAvailable samples recorded".to_owned());
    }
    match &proof {
        Some(Ok(p)) => {
            if !p.has_catplay {
                failures.push("proof maps missing catplay_c2a".to_owned());
            }
            if !p.has_libc {
                failures.push("proof maps missing libc.so".to_owned());
            }
            if !p.has_libdbus {
                failures.push("proof maps missing libdbus-1.so.3".to_owned());
            }
            if !p.has_libunwind {
                failures.push("proof maps missing libunwind.so.1".to_owned());
            }
            if p.i2c_fds != 0 {
                failures.push(format!("proof i2c_fds={} (expected 0)", p.i2c_fds));
            }
        }
        Some(Err(e)) => failures.push(format!("proof-5s failed: {e}")),
        None => failures.push("proof-5s was not sampled".to_owned()),
    }
    let log_lines: Vec<String> = raw_log.lines().map(strip_ansi_and_trim).collect();
    if !app_log_has_booting(&log_lines) {
        failures.push("catplay.log missing 'Booting!!'".to_owned());
    }
    for expected in ["Calling start()", "Gadget manager is disabled", "Started"] {
        if !app_log_has_exact_msg(&log_lines, expected) {
            failures.push(format!("catplay.log missing '{expected}'"));
        }
    }

    Ok(UserspaceReport {
        passed: failures.is_empty(),
        init_rc: Some(init_rc),
        app_alive_full_window: alive_full_window,
        killed,
        min_mem_kb,
        max_vm_rss_kb,
        max_vm_hwm_kb,
        max_threads,
        max_log_bytes,
        preapp_mem_kb: Some(preapp.mem_available_kb),
        app_gone: Some(app_gone),
        failures,
        raw_log,
    })
}

pub fn execute_userspace(
    cfg: &UserspaceConfig,
    transports: &mut UserspaceTransports<'_>,
) -> UserspaceOutcome {
    let transcripts = match TranscriptWriter::create_new(&cfg.out_dir) {
        Ok(t) => t,
        Err(e) => {
            return UserspaceOutcome {
                report: None,
                error: Some(UserspaceError {
                    step: e.step,
                    message: e.message,
                    interrupted: false,
                }),
                cleanup_attempted: false,
                cleanup_verified: false,
                cleanup_error: None,
                ncm_cleaned_ok: None,
                gate_before: None,
                gate_after: None,
                status_unchanged: None,
                deadman_armed_after: false,
            };
        }
    };

    let mut guard = UserspaceGuard::new(&transcripts, transports);
    let flow_res = catch_unwind(AssertUnwindSafe(|| run_flow(cfg, &mut guard)));

    guard.finish();

    let (report, error) = match flow_res {
        Ok(Ok(report)) => (Some(report), None),
        Ok(Err(e)) => (None, Some(e)),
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
                &format!("caught panic; cleanup executed: {msg}"),
            );
            (
                None,
                Some(UserspaceError::new(
                    "panic",
                    format!("runner panicked: {msg}"),
                )),
            )
        }
    };

    let outcome = UserspaceOutcome {
        report,
        error,
        cleanup_attempted: guard.state.cleanup_attempted,
        cleanup_verified: guard.state.cleanup_verified,
        cleanup_error: guard.state.cleanup_error.clone(),
        ncm_cleaned_ok: guard.state.ncm_cleaned_ok,
        gate_before: guard.state.gate_before.clone(),
        gate_after: guard.state.gate_after.clone(),
        status_unchanged: guard.state.status_unchanged,
        deadman_armed_after: guard.state.deadman_armed,
    };

    let summary = format!("{TRUST_MODEL_NOTICE}\n{}", format_summary(&outcome));
    let _ = transcripts.write_text("summary.txt", &summary);
    outcome
}

fn format_summary(outcome: &UserspaceOutcome) -> String {
    let mut s = String::new();
    s.push_str(&format!("exit_code={}\n", outcome.exit_code()));
    if let Some(ref g) = outcome.gate_before {
        s.push_str(&format!(
            "gate_uname={} gate_config_sha256={} gate_mem_available_kb={} gate_gadgets={} gate_udc={} gate_role={} gate_nets={} gate_i2c={} gate_sdio={} gate_bt={}\n",
            g.uname,
            g.config_sha256,
            g.mem_available_kb,
            g.gadgets,
            g.udc,
            g.role,
            g.nets,
            g.i2c,
            g.sdio,
            g.bt
        ));
    }
    if let Some(ref r) = outcome.report {
        s.push_str(&format!(
            "phase_passed={} init_rc={:?} alive_full_window={} killed={} min_mem_kb={:?} max_vm_rss_kb={:?} max_vm_hwm_kb={:?} max_threads={:?} max_log_bytes={:?} preapp_mem_kb={:?} app_gone={:?}\n",
            r.passed,
            r.init_rc,
            r.app_alive_full_window,
            r.killed,
            r.min_mem_kb,
            r.max_vm_rss_kb,
            r.max_vm_hwm_kb,
            r.max_threads,
            r.max_log_bytes,
            r.preapp_mem_kb,
            r.app_gone
        ));
        for f in &r.failures {
            s.push_str(&format!("phase_failure={f}\n"));
        }
    }
    if let Some(ref e) = outcome.error {
        s.push_str(&format!("error={e}\n"));
    }
    s.push_str(&format!(
        "cleanup_attempted={}\ncleanup_verified={}\nncm_cleaned_ok={:?}\nstatus_unchanged={:?}\ndeadman_armed_after={}\n",
        outcome.cleanup_attempted,
        outcome.cleanup_verified,
        outcome.ncm_cleaned_ok,
        outcome.status_unchanged,
        outcome.deadman_armed_after
    ));
    if let Some(ref ce) = outcome.cleanup_error {
        s.push_str(&format!("cleanup_error={ce}\n"));
    }
    s
}

/// Exact human-readable `--dry-run` plan; no device, USB, NCM or filesystem actions.
pub fn format_dry_run(cfg: &UserspaceConfig) -> String {
    let mut out = String::new();
    out.push_str(
        "# v851se-userspace-bench --dry-run (NO device, serial, network, USB or RTC actions)\n",
    );
    out.push_str(&format!(
        "{TRUST_MODEL_NOTICE}\nprotocol_limits: max_line_bytes={} sh_timeout_s={} sh_output_cap_bytes={}\n",
        crate::pins::DEVICE_LINE_MAX_BYTES,
        crate::pins::DEVICE_SH_TIMEOUT_SECS,
        crate::pins::DEVICE_SH_OUTPUT_CAP_BYTES
    ));
    out.push_str("\n## Pinned base rootfs input\n");
    out.push_str(&format!(
        "- {ROOTFS_ARCHIVE_NAME}: {} sha256={ROOTFS_ARCHIVE_SHA256} exact_len={ROOTFS_ARCHIVE_SIZE}\n",
        cfg.rootfs_archive.display()
    ));
    out.push_str(&format!(
        "\n## Current-pin overlay (catplay {CATPLAY_PIN_COMMIT}; no full image rebuild exists yet)\n"
    ));
    for file in OVERLAY_FILES {
        let src = cfg.overlay_source(file);
        out.push_str(&format!(
            "- {} <- {} sha256={} exact_len={} mode={}\n",
            file.rootfs_path,
            src.display(),
            file.sha256,
            file.size,
            file.mode
        ));
    }
    out.push_str(&format!(
        "- expected kernel: {EXPECTED_KERNEL_RELEASE}; config sha256={EXPECTED_CONFIG_SHA256}; only gadget {EXPECTED_GADGET_NAME}\n"
    ));
    out.push_str(&format!(
        "- pre-app MemAvailable floor: {MIN_PREAPP_MEM_AVAILABLE_KB} KiB; watchdog floor: {WATCHDOG_KILL_MEM_AVAILABLE_KB} KiB; log cap: {WATCHDOG_MAX_LOG_BYTES} B\n"
    ));
    out.push_str(&format!(
        "\n## Output directory\n- {}\n",
        cfg.out_dir.display()
    ));
    out.push_str("\n## Ordered actions\n");
    out.push_str(
        "0. Host preflight: verify rootfs SHA-256/size; require host NCM interface with no IPv4; require USB composite 1d6b:0104 x1, no FEL, Stage-N1 serial path; serial STATUS must confirm Stage-N1 zero_nand=0, UDC configured, Linux 7.2.13-c2a.\n\
1. Device read-only gate: kernel release, /proc/cmdline, DT compatible catplay,v851se-yunlian, decompressed /proc/config.gz SHA-256, MemAvailable, only catplay_diag gadget, UDC configured, role=device, nets/I2C/SDIO/BT snapshot, no existing /mnt/c2a-root mounts. Arm the setsid-detached device deadman (~75s unchanged lease; renewed between stages) BEFORE mounting/staging.\n\
2. Mount tmpfs (size=20m) at /mnt/c2a-root, add 10.42.0.1/24 on enx0256851e0001, stream pinned base rootfs archive over NCM TCP 10.42.0.2:9002 with per-stage nc/gunzip/tar status capture (no masked gzip errors); verify pinned base hashes incl. /etc/init.d/catplay, /etc/init.d/functions and runtime libs before any execution; then stream the 6 current-pin overlay files in order (catplay_c2a + g_iphone/iap2 modules), wait rc=0, and verify final current-pin hashes.\n\
3. Prepare chroot: /proc ro, /sys ro, private tmpfs /dev with null/zero/full/random/urandom/tty/console/ptmx only; write safe catplay.conf (no gadget, no radio, no MFi selftest/server, persist_dir=/run/catplay-state); on-device verify exact config hash/fields (loopback MFi, selftest=false, gadget disabled) and no /dev/i2c* node in the chroot (fail closed); probe chroot with image /bin/uname; re-check MemAvailable >= floor and management USB unchanged.\n\
4. Start only /etc/init.d/catplay inside the chroot; resolve the real catplay_c2a process (not the /bin/sh pidfile wrapper) for samples/proof/stop; sample status/MemAvailable/log size each second; capture proof maps/fds at 5s; stop/kill chroot processes; read log.\n\
5. Always cleanup on every exit path: kill background nc/gunzip/tar receivers by C2A_RECV env marker AND kill chrooted processes, poll until gone, retry/poll unmount of /mnt/c2a-root/proc,/sys,/dev and /mnt/c2a-root (device retries + host recheck cycles), restore host NCM interface, re-run read-only gate and serial STATUS; disarm the deadman only after mount-gone is confirmed; require Stage-N1 state unchanged or exit 90. If host/serial dies, the device deadman kills receivers/chroot processes, unmounts with retries, and only as a last resort after failed unmount retries reboots to NAND Stage-N1.\n\
6. Trust model: TRUSTED-CODE execution in a chroot, NOT containment/sandbox. catplay runs as root in the initial user namespace with full capabilities; /proc/1/root and mknod/mount syscalls are not blocked. Run only our own pinned review code.\n\
7. Never performed: REBOOT_FEL/FEL/xfel, normal reboot, RTC S3, NAND/MTD/UBI access, /persist mount/use, module load, gadget/UDC/role-switch writes, c2a-overlay-init, carlinkit-init/carlinkit_otalib, dbus-1 identity, Bluetooth/hostapd/wpa_supplicant, Dropbear.\n"
    );
    out.push_str("\n## Exact device commands (full wire lines incl. required l3b_init 'SH ' prefix; all <=1023 bytes)\n");
    for (idx, cmd) in UserCommand::ALL.iter().enumerate() {
        let line = cmd.wire_line();
        out.push_str(&format!("{:02}. [{} B] {}\n", idx + 1, line.len(), line));
    }
    out.push_str(&format!(
        "\nwindow_secs: {}\nsample_interval_s: 1\npinned_catplay_config_sha256: {CONFIG_SHA256}\nchecksum_note: base rootfs archive and all 6 current-pin overlay source files are SHA-256/size verified locally before sending; base (incl. init scripts/libs), config and final overlay file hashes are re-checked on device before start. Wire commands are sent WITH their 'SH ' prefix as shown above.\n",
        cfg.window_secs
    ));
    out
}
