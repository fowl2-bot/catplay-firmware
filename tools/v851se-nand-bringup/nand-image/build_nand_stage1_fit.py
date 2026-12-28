#!/usr/bin/env python3
"""Build Stage-N1 FITs offline from pinned Image and BusyBox inputs."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import struct

from generate_stage_n1_dtbs import generate
from verify_nand_layout import (BOOT, BUSYBOX_HASH, DIAG, FLASHER_VARIANT, IMAGE_HASH, KERNEL, MKIMAGE,
                                OUT, ROOT, VARIANTS, pinned, reference, run, verify_artifacts)

def artifact_names(variants):
    return ("Image", "nand_init", "initramfs.cpio", "initramfs.cpio.gz",
            *(f"board-{variant}.dtb" for variant in variants),
            *(f"stage-n1-{variant}.fit" for variant in variants))


ARTIFACTS = artifact_names(VARIANTS)
INIT_MARKERS = (b"COM4", b"/dev/ttyGS0", b"acm.usb0", b"ncm.usb0", b"PING", b"STATUS",
                b"MEM", b"BUS", b"DMESG", b"SH ", b"REBOOT_FEL", b"WDT", b"zero_nand=",
                b"/dev/mtd0", b"/dev/ubi_ctrl", b"/mnt/rootfs", b"/mnt/persist",
                b"/etc/l3b-start.sh")


def verify_init_elf(path, *, flasher=False):
    """Equivalent to the L3b ELF check, allowing intentional MTD presence probes."""
    data = path.read_bytes()
    if len(data) < 52 or data[:7] != b"\x7fELF\x01\x01\x01" or (
            struct.unpack_from("<HH", data, 16) != (2, 40)):
        raise ValueError("PID 1 must be an ARM ELF32 LE executable")
    phoff = struct.unpack_from("<I", data, 28)[0]
    entsize, count = struct.unpack_from("<HH", data, 42)
    if entsize != 32 or not 1 <= count <= 64 or phoff + count * entsize > len(data):
        raise ValueError("invalid ARM ELF program headers")
    headers = list(struct.iter_unpack("<8I", data[phoff:phoff + count * entsize]))
    if any(header[0] in (2, 3) for header in headers) or not any(
            header[0] == 1 and header[6] & 1 for header in headers):
        raise ValueError("PID 1 must have an executable load segment and no dynamic loader")
    nand_mount_markers = (b"/dev/ubi_ctrl", b"/mnt/rootfs", b"/mnt/persist")
    if flasher and b"Stage-N1: UBI attached" in data:
        raise ValueError("RAM flasher must not contain automatic NAND mounts")
    for marker in INIT_MARKERS:
        if flasher and marker in nand_mount_markers:
            continue
        if marker not in data:
            raise ValueError(f"PID 1 is missing {marker!r}")


def fit_source(variant):
    return f"""/dts-v1/;
/ {{
    description = "V851SE Stage-N1 {variant} (unsigned)";
    #address-cells = <1>;
    images {{
        kernel-1 {{
            description = "V851SE 7.2.13-c2a Linux Image";
            data = /incbin/("Image");
            type = "kernel"; arch = "arm"; os = "linux";
            compression = "none"; load = <0x40008000>; entry = <0x40008000>;
            hash-1 {{ algo = "crc32"; }};
        }};
        fdt-1 {{
            description = "V851SE Stage-N1 {variant} board";
            data = /incbin/("board-{variant}.dtb");
            type = "flat_dt"; arch = "arm"; compression = "none";
            load = <0x40c00000>;
            hash-1 {{ algo = "crc32"; }};
        }};
        ramdisk-1 {{
            description = "Stage-N1 PID 1 and BusyBox (gzip newc initramfs)";
            data = /incbin/("initramfs.cpio.gz");
            type = "ramdisk"; arch = "arm"; os = "linux"; compression = "none";
            load = <0x40d00000>;
            hash-1 {{ algo = "crc32"; }};
        }};
    }};
    configurations {{
        default = "conf-1";
        conf-1 {{
            description = "catplay,v851se-yunlian Stage-N1 {variant}";
            kernel = "kernel-1"; fdt = "fdt-1"; ramdisk = "ramdisk-1";
        }};
    }};
}};
"""


def build(out=OUT, *, flasher=False):
    out = Path(out).resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    l3b = reference()
    l3b.HANDOFF.check_sources()
    config = (KERNEL / ".config").read_text().splitlines()
    for option in (*l3b.L3A.REQUIRED_KERNEL_CONFIG, "CONFIG_USB_CONFIGFS_NCM=y",
                   "CONFIG_MTD=y", "CONFIG_MTD_SPI_NAND=y", "CONFIG_MTD_OF_PARTS=y",
                   "CONFIG_MTD_UBI=y", "CONFIG_UBIFS_FS=y", "CONFIG_EROFS_FS=y",
                   "CONFIG_EROFS_FS_BACKED_BY_FILE=y", "CONFIG_OVERLAY_FS=y"):
        if option not in config:
            raise ValueError(f"pinned kernel is missing {option}")

    image = pinned(DIAG / "Image", 8381348, IMAGE_HASH)
    pinned(KERNEL / "arch/arm/boot/Image", len(image), IMAGE_HASH)
    busybox = pinned(DIAG / "busybox", 271840, BUSYBOX_HASH)
    (out / "Image").write_bytes(image)
    script = ROOT / "l3b-start.sh"
    # Shell syntax check only. No gadget, listener or mount is started here.
    run("sh", "-n", script, cwd=out)
    init = out / "nand_init"
    init_flags = ["-DCATPLAY_RAM_FLASHER=1"] if flasher else []
    run(BOOT / "bin/arm-linux-gnueabihf-gcc", "-Os", "-std=gnu11", "-Wall", "-Wextra",
        "-march=armv7-a", "-marm", "-mfloat-abi=soft", "-ffreestanding", "-fomit-frame-pointer",
        "-fno-builtin", "-fno-stack-protector", "-nostdlib", "-nostartfiles",
        "-static", "-no-pie", "-Wl,--build-id=none", "-Wl,-e,_start",
        *init_flags, ROOT / "nand_init.c", "-o", init, cwd=out)
    verify_init_elf(init, flasher=flasher)

    cpio = l3b.build_stage1_cpio(init.read_bytes(), busybox, script.read_bytes())
    (out / "initramfs.cpio").write_bytes(cpio)
    with (out / "initramfs.cpio.gz").open("wb") as binary:
        with gzip.GzipFile(filename="", mode="wb", fileobj=binary, mtime=0, compresslevel=9) as archive:
            archive.write(cpio)

    variants = (FLASHER_VARIANT,) if flasher else VARIANTS
    generate(out, variants=variants)
    for variant in variants:
        its = f"stage-n1-{variant}.its"
        (out / its).write_text(fit_source(variant))
        run(MKIMAGE, "-E", "-f", its, f"stage-n1-{variant}.fit", cwd=out)

    proof = verify_artifacts(out, variants=variants)
    (out / "layout-proof.json").write_text(json.dumps(proof, indent=2) + "\n")
    checksums = []
    for name in artifact_names(variants):
        data = (out / name).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        print(f"{out / name}  {len(data):,} bytes  SHA-256 {digest}")
        checksums.append(f"{digest}  {name}\n")
    (out / "SHA256SUMS").write_text("".join(checksums))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ram-flasher", action="store_true")
    args = parser.parse_args()
    build(ROOT / "out-flasher" if args.ram_flasher else OUT, flasher=args.ram_flasher)
