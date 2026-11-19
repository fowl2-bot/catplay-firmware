#!/usr/bin/env python3
"""Read-only stock V851SE kernel/rootfs USB capability inventory.

Never executes target-side commands. Reads private inputs, emits only allowlisted
USB config symbols and a safe rootfs filename/keyword summary. No blobs or
factory identifiers are copied to stdout or the repository.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

MAX_IMAGE = 128 * 1024 * 1024
MAX_UNCOMPRESSED = 96 * 1024 * 1024
IKSTART = b"IKCFG_ST"
# Public inventory SHA-256s in firmware-inventory.json; fingerprints, not private bytes.
STOCK_SWU_SHA256 = "f85bf6c8630376fe52619d6de5dc9a31c7b1a046dd8873bb60c6837e3b085c60"
STOCK_KERNEL_SHA256 = "d25a9b16ce32c67cb0d94488bbd5739a8d548baa1f09806d6f9a14f9e81239c7"
STOCK_ROOTFS_SHA256 = "fd551910bee12595ac5fd9d85f7cc38c200fdafb4b970e807af1fb592a4733bd"
SYMBOLS = (
    "CONFIG_IKCONFIG", "CONFIG_IKCONFIG_PROC", "CONFIG_USB", "CONFIG_USB_GADGET",
    "CONFIG_USB_GADGET_DEBUG", "CONFIG_USB_LIBCOMPOSITE", "CONFIG_USB_CONFIGFS",
    "CONFIG_USB_CONFIGFS_ACM", "CONFIG_USB_CONFIGFS_ECM",
    "CONFIG_USB_CONFIGFS_ECM_SUBSET", "CONFIG_USB_CONFIGFS_NCM",
    "CONFIG_USB_CONFIGFS_RNDIS", "CONFIG_USB_CONFIGFS_F_FS",
    "CONFIG_USB_F_ACM", "CONFIG_USB_F_ECM", "CONFIG_USB_F_NCM",
    "CONFIG_USB_F_RNDIS", "CONFIG_USB_F_FS", "CONFIG_USB_F_HID",
    "CONFIG_USB_G_SERIAL", "CONFIG_USB_ETH", "CONFIG_USB_G_MULTI",
    "CONFIG_USB_G_ANDROID", "CONFIG_USB_G_ADB", "CONFIG_USB_G_HID",
    "CONFIG_USB_MUSB_HDRC", "CONFIG_USB_MUSB_GADGET", "CONFIG_USB_MUSB_DUAL_ROLE",
    "CONFIG_USB_MUSB_HOST", "CONFIG_USB_MUSB_SUNXI", "CONFIG_USB_SUNXI_UDC",
    "CONFIG_USB_SUNXI_USB", "CONFIG_USB_SUNXI_USB_MANAGER",
    "CONFIG_USB_DWC2", "CONFIG_USB_DWC2_PERIPHERAL", "CONFIG_USB_DWC2_DUAL_ROLE",
    "CONFIG_CONFIGFS_FS", "CONFIG_FUNCTIONFS", "CONFIG_USB_F_UAC1",
    "CONFIG_USB_F_UAC2", "CONFIG_USB_F_MASS_STORAGE",
)
# These are literal kernel-string markers, NOT replacements for an exact .config.
# Negative marker checks never imply CONFIG_* is disabled. `cdc_ncm` can refer
# to a USB *host* driver and must not be reported as a gadget function.
KERNEL_MARKERS = {
    "gadget_configfs_source": b"drivers/usb/gadget/configfs.c",
    "gadget_composite_source": b"drivers/usb/gadget/composite.c",
    "gadget_ffs_source": b"drivers/usb/gadget/function/f_fs.c",
    "gadget_accessory_source": b"drivers/usb/gadget/function/f_accessory.c",
    "sunxi_udc_source": b"sunxi_udc",
    "vendor_ptp_function": b"ptp_sd",
    "vendor_hid_function": b"hid_sd",
    "vendor_audio_function": b"audio_sd",
    "vendor_mux_function": b"mux_sd",
    "vendor_vsc_function": b"vsc_sd",
    "gadget_acm_source": b"drivers/usb/gadget/function/f_acm.c",
    "gadget_ecm_source": b"drivers/usb/gadget/function/f_ecm.c",
    "gadget_ncm_source": b"drivers/usb/gadget/function/f_ncm.c",
    "gadget_rndis_source": b"drivers/usb/gadget/function/f_rndis.c",
    "host_cdc_ncm_marker": b"cdc_ncm_bind_common",
}
KEYWORDS = ("g_iphone", "g_serial", "g_ether", "g_multi", "libcomposite", "configfs",
            "usb_gadget", "android_usb", "ffs.adb", "functionfs", "adbd", "ttygs", "usb0",
            "rndis", "cdc_ether", "ecm", "ncm", "musb", "udc", "insmod", "modprobe")
RELEVANT_NAMES = ("adbd", "insmod", "rmmod", "modprobe", "getty", "mdev", "ifconfig", "ip",
                  "udhcpd", "udhcpc", "start_apple_dev.sh", "start_auto_dev.sh",
                  "start_accessory.sh", "S11carplay_init")
CONFIG_LINE = re.compile(r"^(CONFIG_[A-Z0-9_]+)=(.*)$")
UNSET_LINE = re.compile(r"^# (CONFIG_[A-Z0-9_]+) is not set$")
RELEASE = re.compile(rb"Linux version (\d+\.\d+\.\d+)[^\x00\r\n]{0,180}")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def parse_newc(blob):
    """Return SWUpdate cpio newc entries, without writing extracted files."""
    pos, entries = 0, {}
    while pos + 110 <= len(blob):
        if blob[pos:pos+6] not in (b"070701", b"070702"):
            raise ValueError("not an uncompressed cpio newc/SWU archive at offset %d" % pos)
        fields = [int(blob[pos+6+i*8:pos+14+i*8], 16) for i in range(13)]
        size, namesize = fields[6], fields[11]
        if not (0 < namesize < 4096) or size > MAX_IMAGE:
            raise ValueError("implausible SWU entry length")
        name_start = pos + 110
        name_end = name_start + namesize
        if name_end > len(blob) or blob[name_end-1] != 0:
            raise ValueError("invalid SWU entry name")
        name = blob[name_start:name_end-1].decode("utf-8", "replace")
        data_start = (name_end + 3) & ~3
        data_end = data_start + size
        if data_end > len(blob):
            raise ValueError("truncated SWU entry")
        if blob[pos:pos+6] == b"070702" and (sum(blob[data_start:data_end]) & 0xffffffff) != fields[12]:
            raise ValueError("SWU cpio CRC mismatch for entry")
        if name == "TRAILER!!!":
            return entries
        if name.rsplit("/", 1)[-1] in ("kernel", "rootfs"):
            key = name.rsplit("/", 1)[-1]
            if key in entries:
                raise ValueError("duplicate SWU component: " + key)
            entries[key] = blob[data_start:data_end]
        pos = (data_end + 3) & ~3
    raise ValueError("SWU missing cpio TRAILER!!!")


def android_kernel(blob):
    if not blob.startswith(b"ANDROID!"):
        return None
    if len(blob) < 44:
        raise ValueError("truncated Android boot header")
    size, page_size = struct.unpack_from("<I", blob, 8)[0], struct.unpack_from("<I", blob, 36)[0]
    if not 1024 <= page_size <= 65536 or page_size & (page_size-1):
        raise ValueError("invalid Android boot page size")
    if size == 0 or page_size + size > len(blob):
        raise ValueError("Android boot kernel bounds invalid")
    return blob[page_size:page_size+size]


def gzip_layers(blob):
    """Bounded search for a zImage's compressed inner Linux Image."""
    layers = []
    pos, seen = 0, 0
    while seen < 40:
        idx = blob.find(b"\x1f\x8b\x08", pos)
        if idx < 0:
            break
        pos, seen = idx + 3, seen + 1
        try:
            decompressor = zlib.decompressobj(31)
            out = decompressor.decompress(blob[idx:], MAX_UNCOMPRESSED+1)
            if decompressor.eof and len(out) <= MAX_UNCOMPRESSED and len(out) > 512:
                layers.append(("gzip-inner-image", out))
        except zlib.error:
            continue
    return layers


def ikconfig_from_layer(blob):
    pos = 0
    while True:
        pos = blob.find(IKSTART, pos)
        if pos < 0:
            return None
        payload = blob[pos + len(IKSTART):]
        if payload.startswith(b"\x1f\x8b\x08"):
            try:
                obj = zlib.decompressobj(31)
                text = obj.decompress(payload, 2 * 1024 * 1024)
                if obj.eof and b"CONFIG_" in text:
                    return text
            except zlib.error:
                pass
        pos += len(IKSTART)


def parse_config(text):
    result = {}
    for line in text.decode("utf-8", "replace").splitlines():
        match = CONFIG_LINE.match(line)
        if match:
            result[match.group(1)] = match.group(2)
        match = UNSET_LINE.match(line)
        if match:
            result[match.group(1)] = "n"
    return result


def inspect_kernel(blob, expected="4.9.191"):
    if len(blob) > MAX_IMAGE:
        raise ValueError("kernel input too large")
    payload = android_kernel(blob)
    layers = [("raw-input", blob)]
    if payload is not None:
        layers.append(("android-boot-kernel", payload))
    for _, data in list(layers):
        layers.extend(gzip_layers(data))
    version = sorted({m.group(1).decode() for _, data in layers for m in RELEASE.finditer(data)})
    hit = None
    for name, data in layers:
        config_data = ikconfig_from_layer(data)
        if config_data is not None:
            hit = (name, config_data)
            break
    config = parse_config(hit[1]) if hit else {}
    confirmed = expected in version
    stock_hash = sha256(blob) == STOCK_KERNEL_SHA256
    return {
        "source_format": "android-boot" if payload is not None else "raw-kernel",
        "sha256": sha256(blob), "exact_stock_kernel_sha256_match": stock_hash,
        "expected_kernel_release": expected,
        "kernel_release_strings": version, "expected_release_confirmed": confirmed,
        "ikconfig_found": bool(hit), "ikconfig_layer": hit[0] if hit else None,
        "ikconfig_sha256": sha256(hit[1]) if hit else None,
        "ikconfig_symbol_count": len(config),
        "static_kernel_markers": {name: any(marker in data for _, data in layers)
                                  for name, marker in KERNEL_MARKERS.items()},
        "marker_limit": "positive in-image strings are supporting evidence only; false does not prove disabled",
        "usb_config": {key: config.get(key, "unknown") if (confirmed or stock_hash) else "unverified"
                       for key in SYMBOLS},
        "interpretation": ("exact stock kernel digest: embedded IKCONFIG" if hit and stock_hash
                           else "kernel version matches but input is NOT SHA-256 matched to this stock device"
                           if hit and confirmed else "CONFIG NOT VERIFIED: do not infer built-in/module/absence"),
    }


def inspect_rootfs_usb_evidence(root):
    """Return only allowlisted facts; never expose script or executable contents."""
    root = Path(root)

    def probe(relative, needles):
        path = root / relative
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
            return False
        try:
            data = path.read_bytes()
            return all(needle in data for needle in needles)
        except OSError:
            return False

    apple = "etc/start_apple_dev.sh"
    adb_init = "etc/init.d/adbd"
    executable = "bin/adbd"
    return {
        "apple_script_uses_configfs_sunxi": probe(apple, (
            b"mount -t configfs", b"/sys/kernel/config/usb_gadget/", b"mkdir -p sunxi")),
        "apple_script_binds_4100000_udc": probe(apple, (
            b"4100000.udc-controller", b"/sys/kernel/config/usb_gadget/sunxi/UDC")),
        "apple_script_vendor_ptp_audio_hid_mux_vsc": probe(apple, (
            b"ptp_sd.usb0", b"audio_sd.usb0", b"hid_sd.usb0", b"mux_sd.usb0", b"vsc_sd.usb0")),
        "auto_script_uses_same_sunxi_udc": probe("etc/start_auto_dev.sh", (
            b"4100000.udc-controller", b"/sys/kernel/config/usb_gadget/sunxi/UDC")),
        "init_adbd_creates_ffs_g1": probe(adb_init, (
            b"functions/ffs.adb", b"/sys/kernel/config/usb_gadget/g1/", b"-t functionfs adb")),
        "init_adbd_parent_guard_not_g1_guard": probe(adb_init, (
            b"[ -d /sys/kernel/config/usb_gadget ] ||", b"mkdir /sys/kernel/config/usb_gadget/g1")),
        "adbd_binary_has_ffs_endpoint_paths": probe(executable, (
            b"/dev/usb-ffs/adb/ep0", b"/dev/usb-ffs/adb/ep1", b"/dev/usb-ffs/adb/ep2")),
        "adbd_binary_contains_udc_bind_path": probe(executable, (
            b"/sys/class/udc", b"/sys/kernel/config/usb_gadget/g1/UDC")),
        "apple_cleanup_targets_rockchip_not_sunxi": probe("etc/destory_apple.sh", (
            b"usb_gadget/rockchip", b"rmdir rockchip")),
        "adbd_init_boot_symlink_present": (root / "etc/rc.d/S80adbd").is_symlink(),
        "setusbconfig_binary_present": (root / "bin/setusbconfig").is_file(),
    }


def inspect_rootfs_dir(root):
    root = Path(root)
    scripts, modules, tools = [], [], []
    for parent, subdirs, filenames in os.walk(root, followlinks=False):
        subdirs[:] = sorted(s for s in subdirs if not (Path(parent)/s).is_symlink())
        for name in sorted(filenames):
            path = Path(parent) / name
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            lower = name.lower()
            if lower.endswith(".ko"):
                modules.append(relative)
            if name in RELEVANT_NAMES or lower.startswith(("g_", "f_")):
                tools.append(relative)
            if path.stat().st_size > 196608:
                continue
            if not (path.suffix in (".sh", ".rc", ".conf") or "init.d/" in relative
                    or relative.startswith(("etc/modules", "etc/init", "etc/rc"))):
                continue
            try:
                content = path.read_bytes()
                if b"\x00" in content[:4096]:
                    continue
                matches = [word for word in KEYWORDS if word.encode() in content.lower()]
                if matches:
                    scripts.append({"file": relative, "matched_keywords": matches})
            except (OSError, ValueError):
                pass
    return {"module_files": modules, "tool_files": tools, "script_keyword_hits": scripts,
            "usb_evidence": inspect_rootfs_usb_evidence(root),
            "notes": "Exact on-disk evidence only; does not establish startup ordering, UDC binding or transports at runtime"}


def inspect_rootfs_blob(blob):
    if shutil.which("unsquashfs") is None:
        return {"error": "unsquashfs not installed: supply an already extracted --rootfs directory"}
    with tempfile.TemporaryDirectory(prefix="stock-usb-rootfs-") as temp:
        img = Path(temp) / "input.squashfs"
        img.write_bytes(blob)
        dest = Path(temp) / "tree"
        p = subprocess.run(["unsquashfs", "-no-progress", "-d", str(dest), str(img)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=90)
        errlines = p.stderr.decode("utf-8", "replace").splitlines()
        only_unprivileged_special_nodes = bool(errlines) and all(
            "could not create character device" in line and "not superuser" in line
            for line in errlines)
        if p.returncode != 0 and not (p.returncode == 2 and only_unprivileged_special_nodes):
            return {"error": "unsquashfs failed (non-allowlisted extraction errors)"}
        result = inspect_rootfs_dir(dest)
        if only_unprivileged_special_nodes:
            result["extraction_warning"] = "unprivileged extraction omitted character device nodes only"
        return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--swu", type=Path, help="private stock firmware.swu (cpio newc)")
    ap.add_argument("--kernel", type=Path, help="private kernel or Android boot image")
    ap.add_argument("--rootfs", type=Path, help="private SquashFS image OR extracted directory")
    ap.add_argument("--expected-release", default="4.9.191")
    ap.add_argument("--report", type=Path, help="optional JSON report location outside Git")
    args = ap.parse_args(argv)
    if not any((args.swu, args.kernel, args.rootfs)):
        ap.error("provide --swu and/or --kernel/--rootfs")
    report = {"scope": "OFFLINE_ONLY", "stock_release_required": args.expected_release,
              "device_access": False, "firmware_modified": False}
    try:
        swu_bytes = args.swu.read_bytes() if args.swu else None
        package = parse_newc(swu_bytes) if swu_bytes else {}
        if swu_bytes is not None:
            report["exact_stock_swu_sha256_match"] = sha256(swu_bytes) == STOCK_SWU_SHA256
        kernel = args.kernel.read_bytes() if args.kernel else package.get("kernel")
        if kernel is not None:
            report["kernel"] = inspect_kernel(kernel, args.expected_release)
        else:
            report["kernel"] = {"error": "no stock kernel bytes provided"}
        if args.rootfs:
            if args.rootfs.is_dir():
                report["rootfs"] = inspect_rootfs_dir(args.rootfs)
                report["exact_stock_rootfs_sha256_match"] = None
            else:
                rootfs_bytes = args.rootfs.read_bytes()
                report["exact_stock_rootfs_sha256_match"] = sha256(rootfs_bytes) == STOCK_ROOTFS_SHA256
                report["rootfs"] = inspect_rootfs_blob(rootfs_bytes)
        elif "rootfs" in package:
            report["rootfs"] = inspect_rootfs_blob(package["rootfs"])
            report["exact_stock_rootfs_sha256_match"] = sha256(package["rootfs"]) == STOCK_ROOTFS_SHA256
        else:
            report["rootfs"] = {"error": "no stock rootfs bytes provided"}
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print("Offline inventory failed: " + str(exc), file=sys.stderr)
        return 2
    output = json.dumps(report, sort_keys=True, indent=2) + "\n"
    if args.report:
        # Caller chooses a private path. Never write into input firmware or auto-commit.
        args.report.write_text(output, encoding="utf-8")
    print(output, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
