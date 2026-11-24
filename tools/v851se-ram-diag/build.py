#!/usr/bin/env python3
"""ISSUE-173: tiny genuine ARM init + cpio.gz + FIT, host-only, private outputs.

Never writes target hardware, peer build roots, MTD or public artifacts.
FIT hashes are unsigned, payload ranges host-modelled, not proof of bootability.
"""
from __future__ import annotations

import argparse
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

ROOT=Path(__file__).resolve().parents[2]
BOOT=Path('/data/workspace/v851se-boot-local-toolchain')
KERNEL=ROOT/'build/issue87-private/kernel'
SOURCE_DTB=Path('/data/workspace/v851se-kernel-target-trial-20261120/build/tmp/work/v851se_yunlian-oe-linux-musleabi/v851s3-dtb/git/build/v851se-yunlian.dtb')
IMAGE=KERNEL/'arch/arm/boot/Image'
MAIN_CONFIG=BOOT/'build/v851-main/.config'
DT_COMPILER=BOOT/'bin/dtc'
GCC=BOOT/'bin/arm-linux-gnueabihf-gcc'
MKIMAGE=BOOT/'build/v851-main/tools/mkimage'
LIBFDT=BOOT/'extract/usr/lib/x86_64-linux-gnu/libfdt.so.1'
REQUIRED_IMAGE_HASH='03c4c638a12b8cc629a5fdb6fb933e957816facd67fbc6f451437af6a2f99668'
REQUIRED_DTB_HASH='454801f9ae4bb5eee6e2166cca2aa134d2c9339589b867f488770bf1dd45b544'
REQUIRED_MKIMAGE_HASH='e05016b66dd8c61ba5075ef822dfa2ee59f252fb19bf97ea641da7a54ff1e07e'
REQUIRED_DTC_HASH='44152d87674bcb0bdc4a5c6a2c8352566e9d6619f26e37a13b71885e7f470612'
REQUIRED_GCC12_HASH='94867963d5411459c440e014da7332425c99b3572e01559aab6a0361a473fa0d'
REQUIRED_CC1_HASH='c54d361d146b5d9dda4b7bc4b586a0be2330a7219fd082c2cca9b15ceb777208'
MAIN_SOURCE=MAIN_CONFIG.parent/'source'
HANDOFF_SOURCE_SHA256={
    'common/spl/spl_fit.c':'1c840e36914a97e32f5e82aa535a38716f449d39ace95616d7932dcc30abaec9',
    'common/spl/spl.c':'566b2f38a13c38bf0dc31782d1c9866b853b82dabee14c134a1f458a7fc71e84',
    'arch/arm/lib/spl.c':'812ea2b1f61cdd1b3faef6a42fa54974028dcdcba50265bfc829b61ec2866f49',
}
MAX_NEW_OUTPUT=512*1024*1024
DRAM=64*1024*1024

def sha(path:Path)->str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

def run(argv:list[str], *, env=None, cwd=None):
    subprocess.run(argv,env=env,cwd=cwd,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=45)

def cpio_record(path:str,mode:int,data:bytes=b'',rdevmajor:int=0,rdevminor:int=0,ino:int=1)->bytes:
    assert path and '\x00' not in path
    name=path.encode()+b'\x00'
    fields=(ino,mode,0,0,2 if (mode&0o170000)==0o040000 else 1,0,len(data),
            0,0,rdevmajor,rdevminor,len(name),0)
    h=b'070701'+b''.join(f'{f:08x}'.encode('ascii') for f in fields)
    assert len(h)==110
    b=h+name
    b+=b'\x00'*(-len(b)%4)
    b+=data
    b+=b'\x00'*(-len(data)%4)
    return b

def archive(init:bytes)->bytes:
    entries=(
        ('.',0o040755,b'',0,0),
        ('dev',0o040755,b'',0,0),
        ('proc',0o040755,b'',0,0),
        ('sys',0o040755,b'',0,0),
        ('dev/console',0o020600,b'',5,1),
        ('init',0o100755,init,0,0),
        ('TRAILER!!!',0,b'',0,0),
    )
    raw=b''.join(cpio_record(name,mode,data,maj,minr,i+1) for i,(name,mode,data,maj,minr) in enumerate(entries))
    return raw

def inspect_cpio(raw:bytes)->dict:
    """Independent deterministic newc reader, reject hidden persistent payloads."""
    offset=0
    found={}
    names=('.', 'dev', 'proc', 'sys', 'dev/console', 'init', 'TRAILER!!!')
    while offset < len(raw):
        if raw[offset:offset+6]!=b'070701' or len(raw)-offset<110:
            raise ValueError('invalid newc header')
        try:
            vals=[int(raw[offset+6+i*8:offset+14+i*8],16) for i in range(13)]
        except ValueError as exc:
            raise ValueError('invalid newc hex field') from exc
        ino,mode,uid,gid,nlink,mtime,size,devmajor,devminor,rmaj,rmin,name_size,check=vals
        if not 2<=name_size<=256 or check!=0 or uid!=0 or gid!=0 or mtime!=0:
            raise ValueError('non-deterministic/untrusted newc metadata')
        name_start=offset+110
        name_end=name_start+name_size
        if name_end>len(raw) or raw[name_end-1]!=0:
            raise ValueError('truncated newc filename')
        try:name=raw[name_start:name_end-1].decode('ascii')
        except UnicodeDecodeError as exc:raise ValueError('unexpected cpio path encoding') from exc
        if name not in names or name in found:
            raise ValueError('unexpected or duplicate initramfs path')
        data_start=(name_end+3)&~3
        data_end=data_start+size
        if data_end>len(raw):
            raise ValueError('truncated initramfs data')
        data=raw[data_start:data_end]
        if name in ('dev','proc','sys','.') and (mode&0o170000)!=0o040000:
            raise ValueError('required virtual directory has wrong mode')
        if name=='dev/console' and ((mode&0o170000)!=0o020000 or (rmaj,rmin)!=(5,1)):
            raise ValueError('console must be virtual character device 5:1')
        if name=='init' and ((mode&0o170000)!=0o100000 or not mode&0o111):
            raise ValueError('init must be executable regular file')
        if name=='TRAILER!!!' and (size!=0 or mode!=0):
            raise ValueError('trailer is malformed')
        found[name]=(mode,data)
        offset=(data_end+3)&~3
        if name=='TRAILER!!!':
            break
    if tuple(found)!=names or any(raw[offset:]):
        raise ValueError('missing/trailing cpio payload')
    return {'newc_entry_count':len(found)-1,
            'newc_has_real_executable_init':True,
            'virtual_console_char_node':True,
            'newc_static_init_bytes':len(found['init'][1]),
            'init_payload':found['init'][1]}


def verify_static_arm_elf(path:Path):
    b=path.read_bytes()
    if len(b)<52 or b[:6]!=b'\x7fELF\x01\x01' or struct.unpack_from('<H',b,16)[0]!=2 \
       or struct.unpack_from('<H',b,18)[0]!=40:
        raise ValueError('init must be native ARM ELF32 LE executable, not host ELF/script/PIE')
    phoff=struct.unpack_from('<I',b,28)[0]
    phentsize,phnum=struct.unpack_from('<HH',b,42)
    if phentsize<32 or phnum<1 or phnum>64 or phoff+phentsize*phnum>len(b):
        raise ValueError('invalid ARM ELF program headers')
    ph=[struct.unpack_from('<IIIIIIII',b,phoff+i*phentsize) for i in range(phnum)]
    if any(x[0]==3 for x in ph):
        raise ValueError('dynamic interpreter is forbidden')
    if any(x[0]==2 for x in ph):
        raise ValueError('dynamic loading is forbidden')
    if not any(x[0]==1 and (x[6]&1) for x in ph):
        raise ValueError('no executable LOAD region')
    if b'/dev/mtd' in b or b'/dev/spidev' in b:
        raise ValueError('persistent-storage actuator forbidden')
    return {'init_elf32_arm_static':True,'init_elf_bytes':len(b),'init_sha256':hashlib.sha256(b).hexdigest()}

def audit_direct_spl_handoff(config:str, sources:dict[str,bytes],
                             tree, fdt, fitmod)->dict:
    """Prove the known absent initrd handoff, never infer it from FIT metadata.

    This is deliberately pinned to the actual built SPL source, not a generic
    claim about all U-Boot versions. Any drift requires re-review.
    """
    flags=config.splitlines()
    for required in ('CONFIG_SPL_LOAD_FIT=y','CONFIG_SPL_OS_BOOT=y',
                     '# CONFIG_SPL_LOAD_FIT_FULL is not set',
                     '# CONFIG_SPL_OS_BOOT_ARGS is not set'):
        if required not in flags:
            raise ValueError('SPL configuration drift: re-review initrd handoff')
    if set(sources)!=set(HANDOFF_SOURCE_SHA256):
        raise ValueError('missing SPL handoff source')
    for name,expected in HANDOFF_SOURCE_SHA256.items():
        if hashlib.sha256(sources[name]).hexdigest()!=expected:
            raise ValueError('SPL source drift: re-review initrd handoff: '+name)
    fit_src=sources['common/spl/spl_fit.c'].decode()
    spl_src=sources['common/spl/spl.c'].decode()
    arm_src=sources['arch/arm/lib/spl.c'].decode()
    for marker in ('FIT_KERNEL_PROP','FIT_FDT_PROP','FIT_LOADABLE_PROP'):
        if marker not in fit_src:
            raise ValueError('missing expected simple FIT path')
    if any(marker in fit_src for marker in ('FIT_RAMDISK_PROP','linux,initrd-start','linux,initrd-end')):
        raise ValueError('unexpected initrd loader: re-review source')
    if 'spl_fixup_fdt(fdt);' not in spl_src or 'spl_image.arg = fdt;' not in spl_src:
        raise ValueError('unexpected Linux SPL handoff')
    if 'image_entry(0, machid, spl_image->arg);' not in arm_src:
        raise ValueError('unexpected ARM32 handoff')
    conf=tree.path('/configurations/conf-1')
    if fitmod.textprop(tree.prop(conf,'ramdisk'),'ramdisk')!='ramdisk-1':
        raise ValueError('FIT ramdisk reference changed')
    if tree.prop(conf,'firmware') is not None or tree.prop(conf,'loadables') is not None:
        raise ValueError('different FIT path requires re-review')
    chosen=fdt.path('/chosen')
    if fitmod.textprop(fdt.prop(chosen,'bootargs'),'bootargs')!='rdinit=/init':
        raise ValueError('unexpected diagnostic bootargs')
    for key in ('linux,initrd-start','linux,initrd-end'):
        if fdt.prop(chosen,key) is not None:
            raise ValueError('unexpected initrd address property: re-review actual load')
    return {
        'status':'BLOCKED_DIRECT_SPL_INITRD_HANDOFF_ABSENT',
        'fit_ramdisk_reference_present':True,
        'spl_simple_fit_selected':True,
        'spl_ramdisk_lookup_present':False,
        'chosen_initrd_bounds_present':False,
        'direct_spl_external_initramfs_delivered':False,
        'uboot_proper_bootm_handoff_verified':False,
        'ram_boot_verified':False,
        'source_sha256':HANDOFF_SOURCE_SHA256.copy(),
    }

def audit_existing_handoff(out:Path)->dict:
    """Read-only audit of the retained genuine FIT; does not rebuild anything."""
    spec=importlib.util.spec_from_file_location('handoff_fitcheck',ROOT/'.ci/boot/check-v851se-fit.py')
    mod=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=mod
    spec.loader.exec_module(mod)
    raw=(out/'diag.fit').read_bytes()
    tree=mod.Fdt(raw,str(LIBFDT))
    fdt=mod.Fdt(mod.image_bytes(tree,tree.path('/images/fdt-1')),str(LIBFDT))
    sources={name:(MAIN_SOURCE/name).read_bytes() for name in HANDOFF_SOURCE_SHA256}
    return audit_direct_spl_handoff(MAIN_CONFIG.read_text(),sources,tree,fdt,mod)

def build(out:Path)->dict:
    if out.resolve() != (ROOT/'build/issue173-private').resolve():
        raise ValueError('private scratch must remain in ignored integration build/issue173-private')
    if not out.is_dir():
        out.mkdir(mode=0o700)
    if out.stat().st_mode&0o077:
        raise ValueError('private scratch must be mode 0700')
    for tool,expected in (
        (MKIMAGE,REQUIRED_MKIMAGE_HASH),
        (DT_COMPILER,REQUIRED_DTC_HASH),
        (BOOT/'extract/usr/bin/arm-linux-gnueabihf-gcc-12',REQUIRED_GCC12_HASH),
        (BOOT/'extract/usr/lib/gcc-cross/arm-linux-gnueabihf/12/cc1',REQUIRED_CC1_HASH),
    ):
        if not tool.is_file() or sha(tool)!=expected:
            raise ValueError('pinned original local native/cross build tool changed')
    if IMAGE.stat().st_size!=8381348 or sha(IMAGE)!=REQUIRED_IMAGE_HASH:
        raise ValueError('source-matched compiled kernel Image changed')
    if SOURCE_DTB.stat().st_size!=32367 or sha(SOURCE_DTB)!=REQUIRED_DTB_HASH:
        raise ValueError('source-matched compiled V851SE board DTB changed')
    config=(KERNEL/'.config').read_text()
    for flag in ('CONFIG_BLK_DEV_INITRD=y','CONFIG_RD_GZIP=y','CONFIG_BINFMT_ELF=y',
                 'CONFIG_DEVTMPFS=y','CONFIG_PROC_FS=y','CONFIG_SYSFS=y'):
        if flag not in config.splitlines():
            raise ValueError('actual Linux config lacks '+flag)
    if (KERNEL/'include/config/kernel.release').read_text().strip()!='7.2.13-c2a':
        raise ValueError('wrong Linux release')
    output=out/'init'
    env=dict(os.environ,SOURCE_DATE_EPOCH='0',TZ='UTC',LC_ALL='C',
             LD_LIBRARY_PATH=str(BOOT/'extract/usr/lib/x86_64-linux-gnu'),
             PATH=str(BOOT/'bin')+':'+os.environ.get('PATH',''))
    cmd=[str(GCC),'-Os','-std=gnu11','-march=armv7-a','-marm','-mfloat-abi=soft',
         '-ffreestanding','-fomit-frame-pointer','-fno-builtin','-fno-stack-protector',
         '-nostdlib','-nostartfiles','-static','-no-pie','-Wl,--build-id=none',
         '-Wl,-e,_start',str(ROOT/'tools/v851se-ram-diag/init.c'),'-o',str(output)]
    run(cmd,env=env)
    elf=verify_static_arm_elf(output)
    raw_cpio=archive(output.read_bytes())
    unpacked=inspect_cpio(raw_cpio)
    if unpacked['init_payload'] != output.read_bytes():
        raise ValueError('cpio /init bytes differ from real compiled ARM ELF')
    (out/'initramfs.cpio').write_bytes(raw_cpio)
    with (out/'initramfs.cpio.gz').open('wb') as f:
        with gzip.GzipFile(filename='',mode='wb',fileobj=f,mtime=0,compresslevel=9) as z:
            z.write(raw_cpio)
    # Pinned U-Boot's own dtc compiler, not a fake FDT generated fixture.
    dts=subprocess.run([str(DT_COMPILER),'-I','dtb','-O','dts',str(SOURCE_DTB)],
                       check=True,capture_output=True,text=True,timeout=25).stdout
    if re.search(r'\bchosen\s*\{',dts) or 'bootargs =' in dts:
        raise ValueError('unexpected existing chosen/bootargs, refuse to override')
    if dts.count('/ {')!=1:
        raise ValueError('unexpected board dts root')
    # dtc requires root properties before subnodes.
    marker='\n\tdcxo-clk {'
    if dts.count(marker)!=1:
        raise ValueError('unexpected source DTB root child layout')
    dts=dts.replace(marker,'\n\tchosen {\n\t\tbootargs = "rdinit=/init";\n\t};'+marker,1)
    (out/'board-ram-only.dts').write_text(dts)
    run([str(DT_COMPILER),'-I','dts','-O','dtb','-o',str(out/'board-ram-only.dtb'),
         str(out/'board-ram-only.dts')],env=env)
    shutil.copyfile(IMAGE,out/'Image')
    # Ramdisk starts above 8 MiB U-Boot address and 16 MiB FIT staging window;
    # FDT uses currently configured 0x43000000, within hypothetical top16 CMA.
    # An exact Linux CMA/stack runtime placement is NOT proven by this fit.
    (out/'diag.its').write_text(r'''/dts-v1/;
/ {
    description = "V851SE RAM-only diagnostic (UNSIGNED, NOT BOOT-VERIFIED)";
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
            description = "V851SE board DTB with rdinit=/init";
            data = /incbin/("board-ram-only.dtb");
            type = "flat_dt"; arch = "arm"; compression = "none";
            load = <0x43000000>;
            hash-1 { algo = "crc32"; };
        };
        ramdisk-1 {
            description = "deterministic gzip newc static ARM /init";
            data = /incbin/("initramfs.cpio.gz");
            type = "ramdisk"; arch = "arm"; os = "linux"; compression = "none";
            load = <0x42a00000>;
            hash-1 { algo = "crc32"; };
        };
    };
    configurations {
        default = "conf-1";
        conf-1 {
            description = "catplay,v851se-yunlian RAM-only diag";
            kernel = "kernel-1"; fdt = "fdt-1"; ramdisk = "ramdisk-1";
        };
    };
};
''')
    run([str(MKIMAGE),'-f',str(out/'diag.its'),str(out/'diag.fit')],
        env=env,cwd=out)
    spec=importlib.util.spec_from_file_location('actualfit',ROOT/'.ci/boot/check-v851se-fit.py')
    mod=importlib.util.module_from_spec(spec)
    sys.modules[spec.name]=mod
    spec.loader.exec_module(mod)
    proof=mod.verify_fit((out/'diag.fit').read_bytes(),MAIN_CONFIG.read_text(),str(LIBFDT))
    if proof['image_count']!=3 or proof['hash_count']!=3:
        raise ValueError('real private FIT lacks 3 checked payload hashes')
    if proof['memory']['explicit_load_ranges_checked']!=3:
        raise ValueError('FIT lacks explicit memory placements')
    # Validate the actual root/ramdisk selection, not just any three image nodes.
    tree=mod.Fdt((out/'diag.fit').read_bytes(),str(LIBFDT))
    conf=tree.path('/configurations/conf-1')
    for key,expected in [('kernel','kernel-1'),('fdt','fdt-1'),('ramdisk','ramdisk-1')]:
        if mod.textprop(tree.prop(conf,key),key)!=expected:
            raise ValueError('wrong default RAM-FIT payload '+key)
    # Verify genuine FIT content equivalence, not merely string references.
    for name,filename in (('kernel-1','Image'), ('fdt-1','board-ram-only.dtb'),
                          ('ramdisk-1','initramfs.cpio.gz')):
        if mod.image_bytes(tree,tree.path('/images/'+name))!=(out/filename).read_bytes():
            raise ValueError('real FIT payload differs from input '+name)
    fdt=mod.Fdt((out/'board-ram-only.dtb').read_bytes(),str(LIBFDT))
    if mod.textprop(fdt.prop(fdt.path('/chosen'),'bootargs'),'bootargs')!='rdinit=/init':
        raise ValueError('compiled DTB lacks RAM-only rdinit=/init')
    board=fdt.prop(fdt.path('/'),'compatible') or b''
    if b'catplay,v851se-yunlian\x00' not in board:
        raise ValueError('wrong board identity in real DTB')
    reg=fdt.prop(fdt.path('/memory@40000000'),'reg')
    if reg!=struct.pack('>II',0x40000000,0x04000000):
        raise ValueError('wrong physical 64MiB DRAM range in real DTB')
    if gzip.decompress((out/'initramfs.cpio.gz').read_bytes())!=raw_cpio:
        raise ValueError('gzip initramfs data corrupt')
    if (out/'initramfs.cpio.gz').stat().st_size>2**20:
        raise ValueError('diagnostic initrd unexpectedly large')
    out_bytes=sum(p.stat().st_size for p in out.iterdir() if p.is_file())
    if out_bytes>MAX_NEW_OUTPUT:
        raise ValueError('ISSUE173 private scratch unexpectedly exceeds 512MiB')
    # Preserve bounds for separate SPL, U-Boot and Linux phases. The FIT
    # validator checks hard nonoverlaps, but cannot prove heap use, placement
    # of 16MiB CMA or runtime U-Boot address transitions.
    stage_start=0x41000000
    stage_end=stage_start+(out/'diag.fit').stat().st_size
    if stage_end>0x42000000:
        raise ValueError('FIT staging exceeds its actual 16MiB DRAM window')
    phase_model={
        'fit_input_staging': {'start':hex(stage_start),'end_exclusive':hex(stage_end)},
        'spl_fit_header_fallback_candidate': {
            'start':'0x42000000',
            'end_exclusive':hex(0x42000000+proof['memory']['fit_header_bytes']),
            'overlaps_main_u_boot_text_base':True,
            'runtime_allocation_verified':False},
        'kernel_image_expanded':{'start':'0x40008000','end_exclusive':hex(0x40008000+IMAGE.stat().st_size)},
        'initrd_gzip_pre_linux':{'start':'0x42a00000',
                                'end_exclusive':hex(0x42a00000+(out/'initramfs.cpio.gz').stat().st_size)},
        'initrd_newc_expanded_bytes':len(raw_cpio),
        'board_fdt':{'start':'0x43000000',
                     'end_exclusive':hex(0x43000000+(out/'board-ram-only.dtb').stat().st_size),
                     'overlaps_hypothetical_top_16m_cma':True},
        'spl_malloc_candidate':{'start':'0x43b00000','end_exclusive':'0x43c00000'},
        'spl_bss_candidate':{'start':'0x43e00000','end_exclusive':'0x43e80000'},
        'physical_dram':{'start':'0x40000000','end_exclusive':'0x44000000'},
        'cma_requested_mib':16,'cma_real_placement_known':False,
        'kernel_initrd_relocation_verified':False,
        'runtime_phase_transition_verified':False,
    }
    report={'result':'PASS_HOST_REAL_ARTIFACTS_NOT_BOOT_VERIFIED',
            'kernel_release':'7.2.13-c2a','kernel_bytes':IMAGE.stat().st_size,
            'kernel_sha256':REQUIRED_IMAGE_HASH,
            'original_dtb_bytes':SOURCE_DTB.stat().st_size,
            'original_dtb_sha256':REQUIRED_DTB_HASH,
            **elf,'cpio_entry_count':unpacked['newc_entry_count'], 'ramdisk_cpio_bytes':len(raw_cpio),
            'ramdisk_gzip_bytes':(out/'initramfs.cpio.gz').stat().st_size,
            'fit_bytes':(out/'diag.fit').stat().st_size,
            'fit_sha256':sha(out/'diag.fit'),
            'private_new_output_bytes':out_bytes,
            'private_scratch_limit_bytes':MAX_NEW_OUTPUT,
            'kernel_uncompressed_bytes':IMAGE.stat().st_size,
            'ramdisk_expanded_cpio_bytes':len(raw_cpio),
            'fit_proof':proof,'phase_model':phase_model,
            'direct_spl_handoff':audit_existing_handoff(out),
            'pinned_mkimage_sha256':REQUIRED_MKIMAGE_HASH,
            'pinned_dtc_sha256':REQUIRED_DTC_HASH,
            'pinned_gcc_sha256':REQUIRED_GCC12_HASH,
            'pinned_cc1_sha256':REQUIRED_CC1_HASH,
            'root_bootargs':'rdinit=/init',
            'dram_bytes':DRAM,
            'requested_cma_mib':16,
            'actual_cma_placement_verified':False,
            'spl_u_boot_runtime_relocation_verified':False,
            'ram_boot_verified':False,'rom_fel_verified':False,
            'persistent_storage_used':False,'flashed':False,
            'public_firmware_artifact':False}
    (out/'proof.json').write_text(json.dumps(report,indent=2,sort_keys=True))
    return report

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--private-output',type=Path,default=ROOT/'build/issue173-private')
    ap.add_argument('--audit-handoff',action='store_true',help='read-only audit of existing FIT and exact SPL source; no build')
    args=ap.parse_args()
    report=audit_existing_handoff(args.private_output) if args.audit_handoff else build(args.private_output)
    print(json.dumps({k:v for k,v in report.items() if k!='fit_proof'},indent=2,sort_keys=True))

if __name__=='__main__':main()
