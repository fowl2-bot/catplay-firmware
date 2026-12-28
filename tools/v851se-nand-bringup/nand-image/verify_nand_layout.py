#!/usr/bin/env python3
"""Verify Stage-N1 fixed NAND partitions and measured offline 64 MiB boot ranges."""
import argparse
import functools
import gzip
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import struct
import subprocess
import sys

from verify_proper_handoff import compile_fixture, verify_handoff

M = 1024 * 1024
ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
WORKSPACE = ROOT.parents[1]
DIAG = WORKSPACE / "catplay-diag-boot.Lxl8Ip/out"
BOOT = WORKSPACE / "v851se-boot-local-toolchain"
PROPER = BOOT / "build/v851-main"
KERNEL = WORKSPACE / "v851se-integration-20261121-reviewed/build/issue87-private/kernel"
L3B = WORKSPACE / "v851se-stock-usb-offline/tools/carlinkit-diag/l3b"
DTC = BOOT / "bin/dtc"
LIB = BOOT / "extract/usr/lib/x86_64-linux-gnu"
MKIMAGE = PROPER / "tools/mkimage"
IMAGE_HASH = "03c4c638a12b8cc629a5fdb6fb933e957816facd67fbc6f451437af6a2f99668"
BUSYBOX_HASH = "b5b26c9016e30f340b28acae4a28dba9dadeddf07bd10dca299fd25c7f1b782c"
BASE_DTB_HASH = "bded8c7442bfbad7e8c54ecf22518e3b448575eadc70a2b0e60fb276ca354e64"
VARIANTS = ("ram-preview", "nand-mtd")
SPI = "/soc/spi@4025000"
NAND = SPI + "/spi-nand@0"
PARTITIONS = [
    ("boot0", 0, M, True), ("uboot", M, 4 * M, True),
    ("secure_storage", 4 * M, 5 * M, True), ("fit_a", 5 * M, 21 * M, False),
    ("fit_b", 21 * M, 37 * M, False), ("ubi", 37 * M, 128 * M, False),
]
FLASHER_VARIANT = "ram-flasher"
# The RAM flasher is the execution environment for both first-install Yocto
# writes (mtd5 "persist") and raw restore. Label mtd5 "persist" in the
# flasher DTB so v851se_mtd_ubi_tool --expect-name persist matches the live
# sysfs name during install; Stage-N1's own boot DTB keeps "ubi".
FLASHER_PARTITIONS = [
    ("persist" if name == "ubi" else name, start, end,
     readonly and name not in ("boot0", "uboot"))
    for name, start, end, readonly in PARTITIONS
]
RAM_BASE, RAM_END = 0x40000000, 0x44000000
FIT_BASE, FIT_END = 0x41000000, 0x42000000
KERNEL_LOAD = 0x40008000
PAGE = 4096


def run(*argv, cwd=OUT):
    env = dict(os.environ, LD_LIBRARY_PATH=str(LIB), SOURCE_DATE_EPOCH="0", TZ="UTC",
               TMPDIR=str(cwd), LC_ALL="C", PATH=f"{BOOT / 'bin'}:{BOOT / 'extract/usr/bin'}:{os.environ['PATH']}")
    result = subprocess.run([str(arg) for arg in argv], cwd=cwd, env=env, text=True,
                            capture_output=True, timeout=90)
    if result.returncode:
        raise ValueError(f"{argv[0]} exited {result.returncode}: {result.stderr or result.stdout}")
    return result.stdout


@functools.cache
def reference():
    # L3b's builder imports its sibling L3a tools and never writes when imported.
    spec = importlib.util.spec_from_file_location("stage_n1_l3b", L3B / "build_l3b_fit.py")
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def pinned(path, size, digest):
    data = path.read_bytes()
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"input size or SHA-256 mismatch for {path}")
    return data


def check_ranges(ranges, start, end, alignment=1):
    previous = start
    for name, lo, hi, *_ in sorted(ranges, key=lambda x: x[1]):
        if lo < start or hi > end or lo >= hi or lo % alignment or hi % alignment:
            raise ValueError(f"{name}: out of bounds, empty, or unaligned")
        if lo < previous:
            raise ValueError(f"{name}: overlaps previous range")
        previous = hi


def check_nand(parts=PARTITIONS, block_size=128 * 1024, total=128 * M, *, expected_parts=PARTITIONS):
    if total != 128 * M or block_size <= 0 or total % block_size:
        raise ValueError("unsupported geometry")
    check_ranges(parts, 0, total, block_size)
    expected = {n: (a, b, ro) for n, a, b, ro in expected_parts}
    if len(parts) != len(expected) or {n: (a, b, ro) for n, a, b, ro in parts} != expected:
        raise ValueError("partition map or read-only protection differs from Stage-N1 map")


def check_ram(ranges):
    check_ranges(ranges, RAM_BASE, RAM_END)


def verify_dtb(path, variant, block_size=128 * 1024):
    decompiled = run(DTC, "-I", "dtb", "-O", "dts", path, cwd=path.parent)
    l3b = reference()
    tree = l3b.HANDOFF.F.Fdt(path.read_bytes(), str(l3b.LIBFDT))
    prop = lambda node, name: tree.prop(tree.path(node), name)
    if prop("/chosen", "bootargs") != b"rdinit=/init\0":
        raise ValueError("incorrect /chosen/bootargs")
    if (prop("/memory@40000000", "reg") != struct.pack(">II", RAM_BASE, RAM_END - RAM_BASE) or
            prop("/memory@40000000", "device_type") != b"memory\0"):
        raise ValueError("board does not declare 64 MiB of memory")
    usb = "/soc/usb@4100000"
    if prop(usb, "status") != b"okay\0" or prop(usb, "dr_mode") != b"peripheral\0":
        raise ValueError("USB gadget controller is not enabled for peripheral mode")
    if variant == "ram-preview":
        if prop(SPI, "status") != b"disabled\0":
            raise ValueError("RAM preview SPI0 must be disabled")
        return decompiled
    if variant not in ("nand-mtd", FLASHER_VARIANT):
        raise ValueError(f"unknown Stage-N1 variant {variant}")
    if prop(SPI, "status") != b"okay\0":
        raise ValueError("NAND SPI0 must be enabled")
    if prop(NAND, "compatible") != b"spi-nand\0" or prop(NAND, "reg") != bytes(4):
        raise ValueError("unexpected SPI NAND device")
    node = NAND + "/partitions"
    if prop(node, "compatible") != b"fixed-partitions\0" or any(
            prop(node, f"#{key}-cells") != struct.pack(">I", 1) for key in ("address", "size")):
        raise ValueError("invalid fixed-partitions table")
    parts = []
    for child in tree.children(tree.path(node)):
        name = l3b.HANDOFF.F.textprop(tree.prop(child, "label"), "label")
        reg = tree.prop(child, "reg")
        if reg is None or len(reg) != 8:
            raise ValueError(f"{name}: invalid partition reg")
        lo, size = struct.unpack(">II", reg)
        if tree.name(child) != f"{name}@{lo:x}":
            raise ValueError(f"{name}: mismatched partition node name")
        ro = tree.prop(child, "read-only")
        if ro not in (None, b""):
            raise ValueError(f"{name}: read-only is not a boolean")
        parts.append((name, lo, lo + size, ro is not None))
    expected_parts = FLASHER_PARTITIONS if variant == FLASHER_VARIANT else PARTITIONS
    check_nand(parts, block_size=block_size, expected_parts=expected_parts)
    return decompiled


def verify_fit(out, variant, config):
    fit = out / f"stage-n1-{variant}.fit"
    raw = fit.read_bytes()
    if not 0 < len(raw) < 16 * M:
        raise ValueError("FIT must be smaller than its 16 MiB slot and staging window")
    listing = run(MKIMAGE, "-l", fit, cwd=out)
    if "Default Configuration: 'conf-1'" not in listing:
        raise ValueError("mkimage did not recognize the expected FIT configuration")
    proof, payloads, spans = reference().HANDOFF.selected_payload(raw, config)
    if proof["image_count"] != 3 or proof["hash_count"] != 3 or proof["algorithms"] != ["crc32"]:
        raise ValueError("expected one CRC32 hash for each of the three FIT payloads")
    for role, path in (("kernel", "Image"), ("ramdisk", "initramfs.cpio.gz"),
                       ("fdt", f"board-{variant}.dtb")):
        if payloads[role] != (out / path).read_bytes():
            raise ValueError(f"{role} bytes differ from the build artifact")
    return proof, payloads, spans


def align_up(value, alignment):
    return (value + alignment - 1) & -alignment


def linked_symbols(path, names):
    result = {}
    for line in path.read_text().splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[2] in names:
            result[fields[2]] = int(fields[0], 16)
    return result


def bootloader_ranges(config, out):
    settings = dict(line.split("=", 1) for line in config.splitlines() if line.startswith("CONFIG_"))
    cfg = lambda key: int(settings["CONFIG_" + key], 0)
    text_base = cfg("TEXT_BASE")
    proper_size = (PROPER / "u-boot.bin").stat().st_size
    proper_nm = run(BOOT / "extract/usr/bin/arm-linux-gnueabihf-nm", "-n", PROPER / "u-boot", cwd=out)
    proper_bss = re.search(r"^([0-9a-f]+) . __bss_end$", proper_nm, re.M)
    if proper_bss is None:
        raise ValueError("U-Boot proper ELF has no BSS end symbol")
    proper_end = max(text_base + proper_size, int(proper_bss[1], 16))
    proper_image = ("u-boot-proper-file-and-bss", text_base, proper_end)
    proper_window_end = text_base + M
    if text_base != FIT_END or proper_end >= proper_window_end:
        raise ValueError("U-Boot proper binary or BSS exceeds its linked window")
    spl_stack = cfg("SPL_STACK_R_ADDR")
    spl_bss_end = cfg("SPL_BSS_START_ADDR") + cfg("SPL_BSS_MAX_SIZE")
    if not spl_stack < cfg("SPL_BSS_START_ADDR") < spl_bss_end:
        raise ValueError("invalid SPL stack or BSS address")
    # Budget 1 MiB for the downward-growing stack below the measured SPL heap.
    # Keep the requested entire window from the stack pointer through BSS.
    spl_ranges = [
        ("spl-initial-fit-header-probe", text_base - PAGE, text_base),
        ("spl-downward-stack-and-simple-heap", spl_stack - cfg("SPL_STACK_R_MALLOC_SIMPLE_LEN") - M,
         spl_stack),
        ("spl-stack-pointer-through-bss-ceiling", spl_stack, spl_bss_end),
        proper_image,
    ]
    # board_f reserves the monitor, stack, heap and smaller bookkeeping below
    # top of RAM. One MiB covers page rounding, MMU tables, FDT, GD and BD.
    top_size = align_up(cfg("STACK_SIZE") + cfg("SYS_MALLOC_LEN") +
                        proper_end - text_base + M, M)
    top = ("u-boot-relocated-monitor-heap-stack", RAM_END - top_size, RAM_END)
    proper = [proper_image, ("u-boot-proper-linked-window-remainder", proper_end, proper_window_end)]
    return spl_ranges, proper, top


def verify_artifacts(out=OUT, block_size=128 * 1024, *, variants=VARIANTS):
    pinned(out / "Image", 8381348, IMAGE_HASH)
    l3b = reference()
    sources, config = l3b.HANDOFF.check_sources()
    fixture, pad = compile_fixture(l3b, sources, config, out, run)
    sym = linked_symbols(KERNEL / "System.map", {"_text", "__bss_stop"})
    kernel_size = (out / "Image").stat().st_size
    image_end = KERNEL_LOAD + kernel_size
    bss_end = KERNEL_LOAD + sym["__bss_stop"] - sym["_text"]
    if bss_end < image_end:
        raise ValueError("kernel BSS bound precedes the end of Image")
    raw = (out / "initramfs.cpio").read_bytes()
    initrd = (out / "initramfs.cpio.gz").read_bytes()
    if gzip.decompress(initrd) != raw or not 0 < len(initrd) <= l3b.MAX_RAMDISK_BYTES:
        raise ValueError("invalid or oversized initramfs")
    spl, proper, top = bootloader_ranges(config, out)
    kernel = [("kernel-arm-startup-page-tables", RAM_BASE, KERNEL_LOAD),
              ("kernel-Image", KERNEL_LOAD, image_end), ("kernel-tail-through-bss", image_end, bss_end)]
    reports = {}

    for variant in variants:
        verify_dtb(out / f"board-{variant}.dtb", variant, block_size)
        proof, payloads, spans = verify_fit(out, variant, config)
        if spans["kernel_and_bss"] != (KERNEL_LOAD, bss_end):
            raise ValueError("reference and measured kernel/BSS layout differ")
        fit_span = ("fit-input", FIT_BASE, spans["fit_input"][1])
        fit_page_rounded = ("fit-input-read-through-page", FIT_BASE,
                            align_up(spans["fit_input"][1], PAGE))
        if fit_page_rounded[2] > FIT_END:
            raise ValueError("page-aligned NAND read exceeds the FIT staging slot")
        fdt = ("fit-fdt-load", *spans["fdt"])
        rd = ("fit-initrd-load", *spans["ramdisk"])
        copying = kernel + proper + [fit_page_rounded, top, fdt, rd]
        check_ram(copying)
        relocated = verify_handoff(l3b, fixture, pad, payloads["fdt"], payloads["ramdisk"],
                                   rd[1], copying)
        if any(end > FIT_BASE for _, _, end in relocated):
            raise ValueError("bootm high bounds violated")
        phases = {
            "SPL loading firmware FIT": spl,
            "U-Boot proper relocation": proper + [top],
            "bootm loading FIT and copying handoff": copying + relocated,
            "Linux entry and initramfs consumption": kernel + relocated,
            "Linux with illustrative top 16 MiB CMA": kernel + relocated +
                [("cma-if-placed-at-top", 0x43000000, RAM_END)],
        }
        for ranges in phases.values():
            check_ram(ranges)
        reports[variant] = {"phases": phases, "fit": fit_span, "hashes": proof["hash_count"]}
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--block-size", type=lambda value: int(value, 0), default=128 * 1024)
    args = parser.parse_args()
    check_nand(block_size=args.block_size)
    for name, start, end, ro in PARTITIONS:
        print(f"{name:16} 0x{start:08x}..0x{end:08x} {(end-start)//1024:6} KiB "
              f"blocks {start//args.block_size}..{end//args.block_size-1} "
              f"{'read-only' if ro else 'writable'}")
    report = verify_artifacts(block_size=args.block_size)
    print("PASS NAND fixed-partitions and SPI0 DTB checks (exclusive ends)")
    for variant, results in report.items():
        print(f"{variant} (FIT {results['fit'][2] - FIT_BASE} bytes, {results['hashes']} hashes)")
        for phase, ranges in results["phases"].items():
            print(f"  {phase}")
            for name, start, end in sorted(ranges, key=lambda item: item[1]):
                print(f"    0x{start:08x}..0x{end:08x}  {name}")
    print("PASS 64 MiB DRAM with measured artifacts and native host bootm handoff (zero overlaps)")


if __name__ == "__main__":
    main()
