#!/usr/bin/env python3
"""Build and host-verify an L3 RAM-only USB CDC-ACM observable diagnostic FIT.

Produces a freestanding static ARM32 PID 1 (`usb_diag_init.c`) that mounts
proc/sysfs/devtmpfs/configfs and binds a ConfigFS CDC-ACM serial gadget
(`/dev/ttyGS0`) for host-side USB observability, paired with the compiled
Linux 7.2.13-c2a Image and a derived DTB with SPI0 (`spi@4025000`) disabled so
Linux `spinand_init()` cannot alter SPI-NAND block protection.

Host-only offline build/validation; never touches hardware or peer worktrees.
"""
from __future__ import annotations

import argparse
import ctypes as C
import gzip
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
TOOLS_DIR = Path(__file__).resolve().parent
BOOT = Path('/data/workspace/v851se-boot-local-toolchain')
LIB = BOOT / 'extract/usr/lib/x86_64-linux-gnu'
LIBFDT = LIB / 'libfdt.so.1'
DEFAULT_OUT = ROOT / 'build/issue-usb-diag-private'
PROPER_SOURCE = BOOT / 'build/v851-main/source'

FORBIDDEN_INIT_TOKENS = (
    b'/dev/mtd',
    b'/dev/spidev',
    b'/dev/mem',
    b'sunxi_dump',
    b'07090108',
    b'5aa5a55a',
)

REQUIRED_KERNEL_CONFIG = (
    'CONFIG_BLK_DEV_INITRD=y',
    'CONFIG_RD_GZIP=y',
    'CONFIG_BINFMT_ELF=y',
    'CONFIG_DEVTMPFS=y',
    'CONFIG_DEVTMPFS_MOUNT=y',
    'CONFIG_PROC_FS=y',
    'CONFIG_SYSFS=y',
    'CONFIG_CONFIGFS_FS=y',
    'CONFIG_USB_GADGET=y',
    'CONFIG_USB_MUSB_SUNXI=y',
    'CONFIG_USB_CONFIGFS=y',
    'CONFIG_USB_CONFIGFS_ACM=y',
    'CONFIG_USB_F_ACM=y',
)

HANDOFF_RECORD = (0x40F00000, 0x40F00080)
MAX_INITRAMFS_FIXUP_BYTES = 65536


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'unable to load {path}')
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


BASE_BUILD = _load_module('v851se_ram_diag_build', TOOLS_DIR / 'build.py')
PROPER_HANDOFF = _load_module('v851se_ram_diag_proper_handoff', TOOLS_DIR / 'proper_handoff.py')
FIT_CHECK = _load_module('v851se_ram_diag_fitcheck', ROOT / '.ci/boot/check-v851se-fit.py')


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_usb_diag_elf(path: Path) -> dict[str, object]:
    """Verify static ARM32 EABI executable and forbid storage/MMIO tokens."""
    elf_info = BASE_BUILD.verify_static_arm_elf(path)
    raw = path.read_bytes()
    for token in FORBIDDEN_INIT_TOKENS:
        if token in raw:
            raise ValueError(f'forbidden storage/MMIO token in /init: {token!r}')
    for expected in (b'CATPLAY_USB_DIAG', b'acm.usb0', b'/dev/ttyGS0'):
        if expected not in raw:
            raise ValueError(f'missing expected USB diag marker in /init: {expected!r}')
    return {
        **elf_info,
        'forbidden_tokens_absent': True,
        'usb_diag_markers_present': True,
    }


def patch_dts_for_usb_diag(dts: str) -> str:
    """Inject rdinit=/init and disable spi@4025000 so Linux cannot unlock NAND."""
    if re.search(r'\bchosen\s*\{', dts) or 'bootargs =' in dts:
        raise ValueError('unexpected existing chosen/bootargs, refusing override')
    if dts.count('/ {') != 1:
        raise ValueError('unexpected board dts root')
    marker = '\n\tdcxo-clk {'
    if dts.count(marker) != 1:
        raise ValueError('unexpected source DTB root child layout')
    patched = dts.replace(marker, '\n\tchosen {\n\t\tbootargs = "rdinit=/init";\n\t};' + marker, 1)

    spi_anchor = '\t\tspi@4025000 {'
    idx = patched.find(spi_anchor)
    if idx < 0 or patched.find(spi_anchor, idx + 1) >= 0:
        raise ValueError('expected unique spi@4025000 node in decompiled DTS')
    depth = 0
    end_idx = None
    first_child_idx = None
    pos = idx
    while pos < len(patched):
        ch = patched[pos]
        if ch == '{':
            depth += 1
            if depth == 2 and first_child_idx is None:
                first_child_idx = pos
        elif ch == '}':
            depth -= 1
            if depth == 0:
                end_idx = pos + 1
                break
        pos += 1
    if end_idx is None:
        raise ValueError('unterminated spi@4025000 node in DTS')

    head_end = first_child_idx if first_child_idx is not None else end_idx
    spi_head = patched[idx:head_end]
    if spi_head.count('status = "okay";') != 1:
        raise ValueError('expected single status = "okay"; in spi@4025000 header')
    spi_head = spi_head.replace('status = "okay";', 'status = "disabled";', 1)
    return patched[:idx] + spi_head + patched[head_end:]


def verify_usb_diag_dtb(dtb_path: Path) -> dict[str, object]:
    raw = dtb_path.read_bytes()
    fdt = FIT_CHECK.Fdt(raw, str(LIBFDT))
    bootargs = FIT_CHECK.textprop(fdt.prop(fdt.path('/chosen'), 'bootargs'), 'bootargs')
    if bootargs != 'rdinit=/init':
        raise ValueError(f'unexpected bootargs: {bootargs!r}')
    spi0_status = FIT_CHECK.textprop(fdt.prop(fdt.path('/soc/spi@4025000'), 'status'), 'spi0 status')
    if spi0_status != 'disabled':
        raise ValueError(f'spi@4025000 must be disabled, got {spi0_status!r}')
    otg_node = fdt.path('/soc/usb@4100000')
    otg_status = FIT_CHECK.textprop(fdt.prop(otg_node, 'status'), 'usb_otg status')
    otg_mode = FIT_CHECK.textprop(fdt.prop(otg_node, 'dr_mode'), 'usb_otg dr_mode')
    if otg_status != 'okay' or otg_mode != 'peripheral':
        raise ValueError(f'unexpected usb_otg state: status={otg_status!r} mode={otg_mode!r}')
    board = fdt.prop(fdt.path('/'), 'compatible') or b''
    if b'catplay,v851se-yunlian\x00' not in board:
        raise ValueError('wrong board identity in DTB')
    reg = fdt.prop(fdt.path('/memory@40000000'), 'reg')
    if reg != struct.pack('>II', 0x40000000, 0x04000000):
        raise ValueError('wrong 64MiB DRAM range in DTB')
    return {
        'dtb_bytes': len(raw),
        'dtb_sha256': sha256_bytes(raw),
        'bootargs': bootargs,
        'spi0_status': spi0_status,
        'usb_otg_status': otg_status,
        'usb_otg_dr_mode': otg_mode,
        'dram_bytes': 0x04000000,
    }


def compile_64k_proper_fixup(out: Path) -> Path:
    """Compile verbatim U-Boot boot_ramdisk_high/fdt_initrd with 64KiB buffer."""
    sources, _ = PROPER_HANDOFF.check_sources()
    fdt_src = sources['boot/fdt_support.c']
    functions = [
        PROPER_HANDOFF.extract(fdt_src, r'^int fdt_find_or_add_subnode\('),
        PROPER_HANDOFF.extract(fdt_src, r'^static inline int fdt_setprop_uxx\('),
        PROPER_HANDOFF.extract(fdt_src, r'^int fdt_initrd\('),
    ]
    c_head = (
        '#include <stdint.h>\n#include <stdio.h>\n#include <libfdt.h>\n'
        'typedef unsigned long ulong;\n' + '\n\n'.join(functions) + '\n'
    )
    shim = f"""
#include <stdlib.h>
#include <string.h>
typedef unsigned long phys_addr_t;
typedef unsigned long phys_size_t;
typedef unsigned long long u64;
enum lmb_mem_type {{ LMB_MEM_ALLOC_ADDR, LMB_MEM_ALLOC_MAX, LMB_MEM_ALLOC_ANY }};
#define LMB_NONE 0
#define CHUNKSZ 65536
#define CONFIG_MP 0
#define IS_ENABLED(x) (x)
#define ALIGN(n,a) (((n)+(a)-1)&~((a)-1))
#define ARCH_DMA_MINALIGN 64
#define BOOTSTAGE_ID_COPY_RAMDISK 0
#define debug(...) ((void)0)
static unsigned char src_bytes[{MAX_INITRAMFS_FIXUP_BYTES}], dst_bytes[{MAX_INITRAMFS_FIXUP_BYTES}];
static size_t expected_len;
static int fail_alloc, copied;
static char *env_get(const char *key) {{
    return !strcmp(key, "initrd_high") ? "41000000" : NULL;
}}
static ulong hextoul(const char *s, char **end) {{ return strtoul(s, end, 16); }}
static phys_size_t env_get_bootm_mapsize(void) {{ return 0x02000000; }}
static phys_addr_t env_get_bootm_low(void) {{ return 0x40000000; }}
static void bootstage_mark(int x) {{ (void)x; }}
static void flush_cache(ulong start, ulong len) {{ (void)start; (void)len; }}
static int lmb_alloc_mem(enum lmb_mem_type type, ulong align, phys_addr_t *addr,
                         ulong len, int flags) {{
    (void)flags;
    if (fail_alloc || type != LMB_MEM_ALLOC_MAX || align != 0x1000 ||
        *addr != 0x41000000 || len != expected_len || len > sizeof(dst_bytes))
        return -1;
    *addr = 0x40e00000;
    return 0;
}}
static void memmove_wd(void *to, void *from, size_t len, ulong chunk) {{
    (void)chunk;
    if ((uintptr_t)to != 0x40e00000 || (uintptr_t)from != 0x40d00000 ||
        len != expected_len || len > sizeof(dst_bytes))
        return;
    memmove(dst_bytes, src_bytes, len);
    copied = 1;
}}
"""
    relocation = PROPER_HANDOFF.extract(sources['boot/image-board.c'], r'^int boot_ramdisk_high\(')
    wrapper = """
int test_relocate(const unsigned char *data, size_t len, int inject_failure,
                  unsigned char *out, ulong *start, ulong *end) {
    if (!len || len > sizeof(src_bytes)) return -2;
    expected_len = len;
    fail_alloc = inject_failure;
    copied = 0;
    memcpy(src_bytes, data, len);
    memset(dst_bytes, 0, sizeof(dst_bytes));
    int rc = boot_ramdisk_high(0x40d00000, len, start, end);
    if (rc) return rc;
    if (!copied) return -3;
    memcpy(out, dst_bytes, len);
    return 0;
}
"""
    c_path = out / 'usb_diag_fixup.c'
    so_path = out / 'usb_diag_fixup.so'
    c_path.write_text(c_head + shim + relocation + '\n' + wrapper)
    env = dict(
        os.environ,
        PATH=str(BOOT / 'bin') + ':' + str(BOOT / 'extract/usr/bin') + ':' + os.environ.get('PATH', ''),
        LD_LIBRARY_PATH=str(LIB),
        SOURCE_DATE_EPOCH='0',
        TZ='UTC',
        LC_ALL='C',
    )
    subprocess.run(
        [
            str(BOOT / 'bin/cc'),
            '-shared',
            '-fPIC',
            '-O2',
            '-o',
            str(so_path),
            str(c_path),
            '-L' + str(LIB),
            '-Wl,-rpath,' + str(LIB),
            '-lfdt',
        ],
        check=True,
        env=env,
        cwd=out,
        capture_output=True,
        text=True,
        timeout=40,
    )
    return so_path


def verify_native_handoff(so_path: Path, dt_bytes: bytes, rd_bytes: bytes) -> dict[str, object]:
    if not 0 < len(rd_bytes) <= MAX_INITRAMFS_FIXUP_BYTES:
        raise ValueError(f'ramdisk size {len(rd_bytes)} outside 1..{MAX_INITRAMFS_FIXUP_BYTES}')
    so = C.CDLL(str(so_path))
    fn = so.test_relocate
    fn.argtypes = [
        C.c_void_p,
        C.c_size_t,
        C.c_int,
        C.c_void_p,
        C.POINTER(C.c_ulong),
        C.POINTER(C.c_ulong),
    ]
    fn.restype = C.c_int
    src = C.create_string_buffer(rd_bytes)
    dst = C.create_string_buffer(len(rd_bytes))
    start = C.c_ulong()
    end = C.c_ulong()
    rc = fn(src, len(rd_bytes), 0, dst, C.byref(start), C.byref(end))
    if rc != 0:
        raise ValueError(f'native boot_ramdisk_high failed with {rc}')
    if (start.value, end.value) != (PROPER_HANDOFF.HOST_RELOC, PROPER_HANDOFF.HOST_RELOC + len(rd_bytes)):
        raise ValueError('native relocation bounds mismatch')
    if dst.raw != rd_bytes:
        raise ValueError('native relocation corrupted ramdisk bytes')
    if fn(src, len(rd_bytes), 1, dst, C.byref(start), C.byref(end)) == 0:
        raise ValueError('injected LMB allocation failure was not rejected')

    lo, hi = start.value, end.value
    if PROPER_HANDOFF.overlaps((lo, hi), HANDOFF_RECORD):
        raise ValueError('relocated ramdisk overlaps ISSUE-176 handoff record')

    lib = C.CDLL(str(LIBFDT))
    buf = C.create_string_buffer(len(dt_bytes) + 4096)
    original = C.create_string_buffer(dt_bytes)
    lib.fdt_open_into.argtypes = [C.c_void_p, C.c_void_p, C.c_int]
    lib.fdt_open_into.restype = C.c_int
    if lib.fdt_open_into(original, buf, len(buf)) != 0:
        raise ValueError('fdt_open_into failed')
    so.fdt_initrd.argtypes = [C.c_void_p, C.c_ulong, C.c_ulong]
    so.fdt_initrd.restype = C.c_int
    if so.fdt_initrd(buf, lo, hi) != 0:
        raise ValueError('fdt_initrd failed')
    fixed_dt = buf.raw
    fdt = FIT_CHECK.Fdt(fixed_dt, str(LIBFDT))
    chosen = fdt.path('/chosen')
    if (
        FIT_CHECK.u32(fdt.prop(chosen, 'linux,initrd-start'), 'start'),
        FIT_CHECK.u32(fdt.prop(chosen, 'linux,initrd-end'), 'end'),
    ) != (lo, hi):
        raise ValueError('FDT initrd bounds mismatch after fdt_initrd')
    if FIT_CHECK.textprop(fdt.prop(chosen, 'bootargs'), 'bootargs') != 'rdinit=/init':
        raise ValueError('bootargs lost after fdt_initrd')
    if FIT_CHECK.textprop(fdt.prop(fdt.path('/soc/spi@4025000'), 'status'), 'spi0') != 'disabled':
        raise ValueError('spi@4025000 disabled property lost after fdt_initrd')
    return {
        'relocated_initrd_bounds': [hex(lo), hex(hi)],
        'native_boot_ramdisk_high_verified': True,
        'native_fdt_initrd_verified': True,
        'lmb_alloc_failure_negative_verified': True,
    }


def build(out: Path) -> dict[str, object]:
    if out.resolve() != DEFAULT_OUT.resolve():
        raise ValueError(f'private output must remain at {DEFAULT_OUT}')
    if not out.is_dir():
        out.mkdir(mode=0o700, parents=True)
    os.chmod(out, 0o700)

    for tool, expected in (
        (BASE_BUILD.MKIMAGE, BASE_BUILD.REQUIRED_MKIMAGE_HASH),
        (BASE_BUILD.DT_COMPILER, BASE_BUILD.REQUIRED_DTC_HASH),
        (BOOT / 'extract/usr/bin/arm-linux-gnueabihf-gcc-12', BASE_BUILD.REQUIRED_GCC12_HASH),
        (BOOT / 'extract/usr/lib/gcc-cross/arm-linux-gnueabihf/12/cc1', BASE_BUILD.REQUIRED_CC1_HASH),
    ):
        if not tool.is_file() or sha256_bytes(tool.read_bytes()) != expected:
            raise ValueError(f'pinned build tool hash mismatch: {tool}')

    if BASE_BUILD.IMAGE.stat().st_size != 8381348 or sha256_bytes(BASE_BUILD.IMAGE.read_bytes()) != BASE_BUILD.REQUIRED_IMAGE_HASH:
        raise ValueError('compiled kernel Image hash mismatch')
    if BASE_BUILD.SOURCE_DTB.stat().st_size != 32367 or sha256_bytes(BASE_BUILD.SOURCE_DTB.read_bytes()) != BASE_BUILD.REQUIRED_DTB_HASH:
        raise ValueError('compiled DTB hash mismatch')

    kernel_cfg = (BASE_BUILD.KERNEL / '.config').read_text().splitlines()
    for flag in REQUIRED_KERNEL_CONFIG:
        if flag not in kernel_cfg:
            raise ValueError(f'compiled Linux 7.2.13-c2a kernel missing {flag}')
    if (BASE_BUILD.KERNEL / 'include/config/kernel.release').read_text().strip() != '7.2.13-c2a':
        raise ValueError('unexpected Linux kernel.release')

    env = dict(
        os.environ,
        SOURCE_DATE_EPOCH='0',
        TZ='UTC',
        LC_ALL='C',
        LD_LIBRARY_PATH=str(LIB),
        PATH=str(BOOT / 'bin') + ':' + os.environ.get('PATH', ''),
    )

    init_out = out / 'init'
    subprocess.run(
        [
            str(BASE_BUILD.GCC),
            '-Os',
            '-std=gnu11',
            '-march=armv7-a',
            '-marm',
            '-mfloat-abi=soft',
            '-ffreestanding',
            '-fomit-frame-pointer',
            '-fno-builtin',
            '-fno-stack-protector',
            '-nostdlib',
            '-nostartfiles',
            '-static',
            '-no-pie',
            '-Wl,--build-id=none',
            '-Wl,-e,_start',
            str(TOOLS_DIR / 'usb_diag_init.c'),
            '-o',
            str(init_out),
        ],
        check=True,
        env=env,
        timeout=45,
    )
    elf_info = verify_usb_diag_elf(init_out)

    raw_cpio = BASE_BUILD.archive(init_out.read_bytes())
    unpacked = BASE_BUILD.inspect_cpio(raw_cpio)
    if unpacked['init_payload'] != init_out.read_bytes():
        raise ValueError('cpio /init payload mismatch')
    (out / 'initramfs.cpio').write_bytes(raw_cpio)
    gz_path = out / 'initramfs.cpio.gz'
    with gz_path.open('wb') as f:
        with gzip.GzipFile(filename='', mode='wb', fileobj=f, mtime=0, compresslevel=9) as z:
            z.write(raw_cpio)
    rd_bytes = gz_path.read_bytes()
    if gzip.decompress(rd_bytes) != raw_cpio or len(rd_bytes) > MAX_INITRAMFS_FIXUP_BYTES:
        raise ValueError('compressed initramfs invalid or exceeds 64KiB ceiling')

    dts_src = subprocess.run(
        [str(BASE_BUILD.DT_COMPILER), '-I', 'dtb', '-O', 'dts', str(BASE_BUILD.SOURCE_DTB)],
        check=True,
        capture_output=True,
        text=True,
        timeout=25,
    ).stdout
    patched_dts = patch_dts_for_usb_diag(dts_src)
    (out / 'board-ram-only-usb-diag.dts').write_text(patched_dts)
    dtb_path = out / 'board-ram-only-usb-diag.dtb'
    subprocess.run(
        [str(BASE_BUILD.DT_COMPILER), '-I', 'dts', '-O', 'dtb', '-o', str(dtb_path), str(out / 'board-ram-only-usb-diag.dts')],
        check=True,
        env=env,
        capture_output=True,
        timeout=25,
    )
    dtb_info = verify_usb_diag_dtb(dtb_path)

    shutil.copyfile(BASE_BUILD.IMAGE, out / 'Image')
    (out / 'usb-diag.its').write_text(
        """/dts-v1/;
/ {
    description = "V851SE L3 RAM-only USB CDC-ACM diagnostic FIT (UNSIGNED, ZERO-NAND)";
    #address-cells = <1>;
    images {
        kernel-1 {
            description = "source-matched Linux 7.2.13-c2a Image";
            data = /incbin/("Image");
            type = "kernel"; arch = "arm"; os = "linux";
            compression = "none"; load = <0x40008000>; entry = <0x40008000>;
            hash-1 { algo = "crc32"; };
        };
        fdt-1 {
            description = "V851SE board DTB with rdinit=/init and spi0 disabled";
            data = /incbin/("board-ram-only-usb-diag.dtb");
            type = "flat_dt"; arch = "arm"; compression = "none";
            load = <0x40c00000>;
            hash-1 { algo = "crc32"; };
        };
        ramdisk-1 {
            description = "deterministic gzip newc static ARM USB-diag /init";
            data = /incbin/("initramfs.cpio.gz");
            type = "ramdisk"; arch = "arm"; os = "linux"; compression = "none";
            load = <0x40d00000>;
            hash-1 { algo = "crc32"; };
        };
    };
    configurations {
        default = "conf-1";
        conf-1 {
            description = "catplay,v851se-yunlian L3 RAM-only USB diag (spi0 disabled)";
            kernel = "kernel-1"; fdt = "fdt-1"; ramdisk = "ramdisk-1";
        };
    };
};
"""
    )

    fit_path = out / 'usb-diag.fit'
    subprocess.run(
        [str(BOOT / 'build/v851-main/tools/mkimage'), '-E', '-f', 'usb-diag.its', 'usb-diag.fit'],
        check=True,
        env=env,
        cwd=out,
        capture_output=True,
        timeout=30,
    )
    fit_raw = fit_path.read_bytes()
    _, proper_config = PROPER_HANDOFF.check_sources()
    fit_proof, payloads, spans = PROPER_HANDOFF.selected_payload(fit_raw, proper_config)
    for role, fname in (('kernel', 'Image'), ('fdt', 'board-ram-only-usb-diag.dtb'), ('ramdisk', 'initramfs.cpio.gz')):
        if payloads[role] != (out / fname).read_bytes():
            raise ValueError(f'FIT payload mismatch for {role}')

    for name, span in spans.items():
        if PROPER_HANDOFF.overlaps(span, HANDOFF_RECORD):
            raise ValueError(f'FIT span {name} overlaps ISSUE-176 DRAM handoff record')

    so_path = compile_64k_proper_fixup(out)
    handoff_info = verify_native_handoff(so_path, payloads['fdt'], payloads['ramdisk'])

    footprint = sum(p.stat().st_size for p in out.iterdir() if p.is_file())
    if footprint > BASE_BUILD.MAX_NEW_OUTPUT:
        raise ValueError('private scratch exceeds 512MiB cap')

    report = {
        'status': 'PASS_OFFLINE_HOST_BUILT_NOT_TARGET_EXECUTED',
        'kernel_release': '7.2.13-c2a',
        'kernel_sha256': BASE_BUILD.REQUIRED_IMAGE_HASH,
        'initramfs_cpio_bytes': len(raw_cpio),
        'initramfs_gzip_bytes': len(rd_bytes),
        'initramfs_gzip_sha256': sha256_bytes(rd_bytes),
        'fit_bytes': len(fit_raw),
        'fit_sha256': sha256_bytes(fit_raw),
        'fit_header_bytes': fit_proof['fdt_bytes'],
        'modeled_ranges': {k: [hex(x) for x in v] for k, v in spans.items()},
        'handoff_record_range': [hex(x) for x in HANDOFF_RECORD],
        'private_output_bytes': footprint,
        'usb_configfs_acm_configured': True,
        'zero_spi_nand_dt_disabled': True,
        'ram_boot_verified': False,
        'hardware_trial_authorized': False,
        **elf_info,
        **dtb_info,
        **handoff_info,
    }
    (out / 'proof.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private-output', type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    print(json.dumps(build(args.private_output), indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
