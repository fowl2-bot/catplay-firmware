#!/usr/bin/env python3
"""ISSUE176: real external-data FIT and exact native U-Boot initrd fixup test.

Only host files are accessed. The ARM proper bootm implementation is inspected,
not executed. The host harness executes the original fdt_initrd function and
checks it against an actual FIT-selected DTB and ramdisk.
"""
import ctypes as C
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
PROPER=BOOT/'build/v851-main'
SOURCE=PROPER/'source'
OLD=ROOT/'build/issue173-private'
OUT=ROOT/'build/issue176-private'
LIB=BOOT/'extract/usr/lib/x86_64-linux-gnu'
FIT_BASE=0x41000000
KERNEL_END=0x40856b14
RAM_END=0x44000000
FIT_END=0x42000000
FDT_LOAD=0x40c00000
RD_LOAD=0x40d00000
HOST_RELOC=0x40e00000
PIN={
    'boot/image-board.c':'47e07ccef3eca419d4deac8b125ca1038cb6df109246b8ee01c0a2c55228f62a',
    'boot/bootm.c':'93dbf92fe81eee54f662812e659a5a1cc07e0c23482123ce49f0c792d8f42a7f',
    'boot/image-fdt.c':'42b95b6b3005e71908a9cc73a5b41cfe63c8c05d1f7db96097a9d7a658ec5d37',
    'boot/fdt_support.c':'5464031d729647c1fa2028f8a9464bbdffe4318f2b7653cc1fcc5f74e3555bc7',
}
def sha(b):return hashlib.sha256(b).hexdigest()
def load(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    mod=importlib.util.module_from_spec(spec)
    sys.modules[name]=mod
    spec.loader.exec_module(mod)
    return mod
F=load('proper_fitcheck',ROOT/'.ci/boot/check-v851se-fit.py')
def run(cmd,cwd=OUT):
    env=dict(os.environ,PATH=str(BOOT/'bin')+':'+str(BOOT/'extract/usr/bin')+':'+os.environ.get('PATH',''),
             LD_LIBRARY_PATH=str(LIB),SOURCE_DATE_EPOCH='0',TZ='UTC',LC_ALL='C')
    p=subprocess.run([str(x) for x in cmd],cwd=cwd,env=env,
                     capture_output=True,text=True,timeout=40)
    if p.returncode:
        raise RuntimeError(p.stderr[-2000:])
    return p.stdout

def extract(src,pattern):
    m=re.search(pattern,src,re.M)
    if not m:raise ValueError('missing exact source function')
    start=m.start()
    brace=src.index('{',m.end())
    depth=1
    pos=brace+1
    while depth:
        if src[pos]=='{':depth+=1
        elif src[pos]=='}':depth-=1
        pos+=1
    return src[start:pos]

def check_sources():
    sources={}
    for rel,digest in PIN.items():
        raw=(SOURCE/rel).read_bytes()
        if sha(raw)!=digest:raise ValueError('unreviewed U-Boot source drift: '+rel)
        sources[rel]=raw.decode()
    config=(PROPER/'.config').read_text()
    if sha(config.encode())!='28d0f4e718a062ecce5208f6c78fef55c4f0d6e8dba2d399f4a32c36322c2947':
        raise ValueError('resolved proper config changed')
    for flag in ('CONFIG_CMD_BOOTM=y','CONFIG_BOOTM_LINUX=y','CONFIG_FIT=y',
                 'CONFIG_LMB=y','CONFIG_OF_LIBFDT=y','CONFIG_SYS_BOOT_RAMDISK_HIGH=y',
                 'CONFIG_ENV_IS_NOWHERE=y','CONFIG_BOOTCOMMAND="bootm 0x41000000"'):
        if flag not in config.splitlines():raise ValueError('missing '+flag)
    for rel,digest in (('tools/mkimage','e05016b66dd8c61ba5075ef822dfa2ee59f252fb19bf97ea641da7a54ff1e07e'),
                       ('u-boot','e883f5afcc4d022da44eade4b906125c79fde58e8ec2b3a593862e7112f51083'),
                       ('u-boot.bin','4bade3e2903f627c8715e77de1dd00d561ea9d7679e8957080a7dbf51d4a3920')):
        if sha((PROPER/rel).read_bytes())!=digest:raise ValueError('proper binary changed')
    for rel,markers in {
        'boot/image-board.c':('FIT_RAMDISK_PROP','FIT_LOAD_OPTIONAL_NON_ZERO','*rd_end = rd_data + rd_len;', 'boot_ramdisk_high'),
        'boot/bootm.c':('boot_get_ramdisk(', 'boot_ramdisk_high(', '&images->initrd_end'),
        'boot/image-fdt.c':('fdt_initrd(blob, *initrd_start, *initrd_end)',),
        'boot/fdt_support.c':('return env_get("bootargs");', 'linux,initrd-start','linux,initrd-end'),
    }.items():
        if any(m not in sources[rel] for m in markers):raise ValueError('source call path changed')
    return sources,config

def compile_fixup(sources):
    # Verbatim three original U-Boot functions, with system libfdt on host.
    # No substitute implementation of fdt_initrd.
    src=sources['boot/fdt_support.c']
    functions=[extract(src,r'^int fdt_find_or_add_subnode\('),
               extract(src,r'^static inline int fdt_setprop_uxx\('),
               extract(src,r'^int fdt_initrd\(')]
    c='#include <stdint.h>\n#include <stdio.h>\n#include <libfdt.h>\ntypedef unsigned long ulong;\n'+'\n\n'.join(functions)+'\n'
    # Execute the unmodified relocation function with a deliberately small
    # *host model* of U-Boot environment/LMB/addressable memory. These shims
    # prove copy and handoff semantics, not target allocator correctness.
    shim = r"""
#include <stdlib.h>
#include <string.h>
typedef unsigned long phys_addr_t;
typedef unsigned long phys_size_t;
typedef unsigned long long u64;
enum lmb_mem_type { LMB_MEM_ALLOC_ADDR, LMB_MEM_ALLOC_MAX, LMB_MEM_ALLOC_ANY };
#define LMB_NONE 0
#define CHUNKSZ 65536
#define CONFIG_MP 0
#define IS_ENABLED(x) (x)
#define ALIGN(n,a) (((n)+(a)-1)&~((a)-1))
#define ARCH_DMA_MINALIGN 64
#define BOOTSTAGE_ID_COPY_RAMDISK 0
#define debug(...) ((void)0)
static unsigned char src_bytes[4096], dst_bytes[4096];
static size_t expected_len;
static int fail_alloc, copied;
static char *env_get(const char *key) {
    return !strcmp(key,"initrd_high") ? "41000000" : NULL;
}
static ulong hextoul(const char *s, char **end) { return strtoul(s,end,16); }
static phys_size_t env_get_bootm_mapsize(void) { return 0x02000000; }
static phys_addr_t env_get_bootm_low(void) { return 0x40000000; }
static void bootstage_mark(int x) { (void)x; }
static void flush_cache(ulong start, ulong len) { (void)start; (void)len; }
static int lmb_alloc_mem(enum lmb_mem_type type, ulong align, phys_addr_t *addr,
                         ulong len, int flags) {
    (void)flags;
    if (fail_alloc || type!=LMB_MEM_ALLOC_MAX || align!=0x1000 ||
        *addr!=0x41000000 || len!=expected_len || len>sizeof(dst_bytes))
        return -1;
    *addr=0x40e00000;
    return 0;
}
static void memmove_wd(void *to, void *from, size_t len, ulong chunk) {
    (void)chunk;
    if ((uintptr_t)to!=0x40e00000 || (uintptr_t)from!=0x40d00000 ||
        len!=expected_len || len>sizeof(dst_bytes))
        return;
    memmove(dst_bytes,src_bytes,len);
    copied=1;
}
"""
    relocation = extract(sources['boot/image-board.c'],r'^int boot_ramdisk_high\(')
    wrapper = r"""
int test_relocate(const unsigned char *data, size_t len, int inject_failure,
                  unsigned char *out, ulong *start, ulong *end) {
    if (!len || len>sizeof(src_bytes)) return -2;
    expected_len=len; fail_alloc=inject_failure; copied=0;
    memcpy(src_bytes,data,len); memset(dst_bytes,0,sizeof(dst_bytes));
    int rc=boot_ramdisk_high(0x40d00000,len,start,end);
    if (rc) return rc;
    if (!copied) return -3;
    memcpy(out,dst_bytes,len);
    return 0;
}
"""
    (OUT/'original_fixup.c').write_text(c+shim+relocation+'\n'+wrapper)
    run([BOOT/'bin/cc','-shared','-fPIC','-O2','-o',OUT/'fixup.so',
         OUT/'original_fixup.c','-L'+str(LIB),'-Wl,-rpath,'+str(LIB),'-lfdt'])

def overlaps(a,b):
    return max(a[0],b[0])<min(a[1],b[1])

def checked_span(start,size,limit=RAM_END):
    if start<0x40000000 or size<=0 or start>=limit or size>limit-start:
        raise ValueError('empty/overflow/out-of-DRAM range')
    return start,start+size

def selected_payload(raw,config):
    proof=F.verify_fit(raw,config,str(LIB/'libfdt.so.1'))
    t=F.Fdt(raw,str(LIB/'libfdt.so.1'))
    if t.total>=0x100000:raise ValueError('header exceeds SPL simple malloc')
    c=t.path('/configurations/conf-1')
    if F.textprop(t.prop(t.path('/configurations'),'default'),'default')!='conf-1':
        raise ValueError('unexpected default config')
    spans={'kernel_and_bss':(0x40008000,KERNEL_END),
           'fit_input':checked_span(FIT_BASE,len(raw),FIT_END)}
    payloads={}
    for role,node,addr in [('kernel','kernel-1',0x40008000),
                           ('fdt','fdt-1',FDT_LOAD),('ramdisk','ramdisk-1',RD_LOAD)]:
        if F.textprop(t.prop(c,role),role)!=node:raise ValueError('absent/wrong '+role)
        n=t.path('/images/'+node)
        if t.prop(n,'data') is not None:raise ValueError('expected external FIT data')
        data=F.image_bytes(t,n)
        load_addr=F.u32(t.prop(n,'load'),'load')
        if load_addr!=addr:raise ValueError('unexpected explicit '+role+' load')
        if role!='kernel':spans[role]=checked_span(load_addr,len(data))
        payloads[role]=data
    for i,(a,span) in enumerate(spans.items()):
        for b,other in list(spans.items())[i+1:]:
            if overlaps(span,other):raise ValueError('memory conflict '+a+' '+b)
    return proof,payloads,spans

def relocate_host(rd,fail=False):
    """Original native relocation/copy function using explicitly mocked LMB."""
    if not rd or len(rd)>4096:raise ValueError('host relocation fixture size')
    so=C.CDLL(str(OUT/'fixup.so'))
    fn=so.test_relocate
    fn.argtypes=[C.c_void_p,C.c_size_t,C.c_int,C.c_void_p,
                 C.POINTER(C.c_ulong),C.POINTER(C.c_ulong)]
    fn.restype=C.c_int
    src=C.create_string_buffer(rd);dst=C.create_string_buffer(len(rd))
    start=C.c_ulong();end=C.c_ulong()
    rc=fn(src,len(rd),int(fail),dst,C.byref(start),C.byref(end))
    if rc:raise ValueError('native boot_ramdisk_high relocation failed')
    if (start.value,end.value)!=(HOST_RELOC,HOST_RELOC+len(rd)) or dst.raw!=rd:
        raise ValueError('native relocation did not preserve exact ramdisk')
    return start.value,end.value,dst.raw

def handoff(dt,rd_start,rd_len):
    lo,hi=checked_span(rd_start,rd_len)
    # Guard against unsigned arithmetic/truncation BEFORE calling original C.
    if overlaps((lo,hi),(0x40008000,KERNEL_END)) or overlaps((lo,hi),(FIT_BASE,FIT_END)):
        raise ValueError('initrd destination conflicts with kernel or FIT staging')
    lib=C.CDLL(str(LIB/'libfdt.so.1'))
    so=C.CDLL(str(OUT/'fixup.so'))
    buf=C.create_string_buffer(len(dt)+4096)
    original=C.create_string_buffer(dt)
    lib.fdt_open_into.argtypes=[C.c_void_p,C.c_void_p,C.c_int]
    lib.fdt_open_into.restype=C.c_int
    if lib.fdt_open_into(original,buf,len(buf))!=0:raise ValueError('FDT expansion failed')
    so.fdt_initrd.argtypes=[C.c_void_p,C.c_ulong,C.c_ulong]
    so.fdt_initrd.restype=C.c_int
    if so.fdt_initrd(buf,lo,hi)!=0:raise ValueError('original fdt_initrd rejected bounds')
    raw=buf.raw
    t=F.Fdt(raw,str(LIB/'libfdt.so.1'))
    chosen=t.path('/chosen')
    if (F.u32(t.prop(chosen,'linux,initrd-start'),'start'),
        F.u32(t.prop(chosen,'linux,initrd-end'),'end'))!=(lo,hi):
        raise ValueError('original FDT initrd fixup mismatch')
    lib.fdt_num_mem_rsv.argtypes=[C.c_void_p]
    lib.fdt_get_mem_rsv.argtypes=[C.c_void_p,C.c_int,C.POINTER(C.c_uint64),C.POINTER(C.c_uint64)]
    res=[]
    for i in range(lib.fdt_num_mem_rsv(buf)):
        a=C.c_uint64();s=C.c_uint64()
        if lib.fdt_get_mem_rsv(buf,i,C.byref(a),C.byref(s))!=0:raise ValueError('bad reservation')
        res.append((a.value,s.value))
    if (lo,hi-lo) not in res:raise ValueError('missing original FDT initrd reservation')
    if F.textprop(t.prop(chosen,'bootargs'),'bootargs')!='rdinit=/init':
        raise ValueError('diagnostic bootargs lost in native initrd fixup')
    return raw

def build():
    if not OUT.is_dir() or OUT.stat().st_mode&0o077:raise ValueError('private scratch must be 0700')
    sources,config=check_sources()
    sym=(ROOT/'build/issue87-private/kernel/System.map').read_text()
    def symbol(name):
        hits=re.findall(r'^([a-f0-9]+) [A-Za-z] '+re.escape(name)+r'$',sym,re.M)
        if len(hits)!=1:raise ValueError('missing/ambiguous actual kernel symbol '+name)
        return int(hits[0],16)
    if symbol('_text')!=0xc0008000 or symbol('_end')-0x80000000!=KERNEL_END:
        raise ValueError('source-matched kernel BSS footprint changed')
    if sha((OLD/'diag.fit').read_bytes())!='dcf0339a83f0ebf4f0337e76b10af13a3726279c1cf05b32bc44e23145785cff':
        raise ValueError('original ISSUE173 FIT changed')
    for name in ('Image','board-ram-only.dtb','initramfs.cpio.gz'):
        shutil.copyfile(OLD/name,OUT/name)
    its=(OLD/'diag.its').read_text().replace('0x43000000','0x40c00000').replace('0x42a00000','0x40d00000')
    (OUT/'external.its').write_text(its)
    run([PROPER/'tools/mkimage','-E','-f','external.its','external.fit'])
    raw=(OUT/'external.fit').read_bytes()
    proof,payloads,spans=selected_payload(raw,config)
    for role,name in [('kernel','Image'),('fdt','board-ram-only.dtb'),('ramdisk','initramfs.cpio.gz')]:
        if payloads[role]!=(OLD/name).read_bytes():raise ValueError('changed original payload '+role)
    compile_fixup(sources)
    start,end,copied=relocate_host(payloads['ramdisk'])
    if copied!=payloads['ramdisk']:raise ValueError('native relocation bytes changed')
    fixed=handoff(payloads['fdt'],start,end-start)
    (OUT/'host-fixed.dtb').write_bytes(fixed)
    footprint=sum(p.stat().st_size for p in OUT.iterdir() if p.is_file())
    if footprint>512*1024*1024:raise ValueError('private scratch ceiling')
    report={'status':'HOST_NATIVE_FIXUP_PASS_TARGET_PROPER_ENTRY_UNVERIFIED',
            'fit_sha256':sha(raw),'fit_bytes':len(raw),'fit_header_bytes':proof['fdt_bytes'],
            'ramdisk_bytes':len(payloads['ramdisk']),'native_original_fdt_initrd_executed':True,
            'native_original_boot_ramdisk_high_executed_with_mock_lmb':True,
            'host_modeled_relocated_initrd_bounds':[hex(start),hex(end)],
            'modeled_ranges':{k:[hex(x) for x in v] for k,v in spans.items()},
            'private_bytes':footprint,'bootargs_environment_required':'rdinit=/init',
            'proposed_environment_not_applied':{'bootargs':'rdinit=/init',
              'bootm_low':'40000000','bootm_size':'02000000','bootm_mapsize':'02000000',
              'initrd_high':'41000000','fdt_high':'41000000'},
            'candidate_environment_verified_on_target':False,
            'size_forced_spl_fallback_required':False,
            'spl_header_allocation_lifetime_verified':False,
            'proper_linked_entry':'0x42000000','proper_actual_entry_verified':False,
            'proper_actual_relocation_verified':False,'proper_full_arm_bootm_executed':False,
            'actual_lmb_allocation_verified':False,'actual_cma_placement_verified':False,
            'direct_spl_ramdisk_handoff_verified':False,'hardware_trial_authorized':False}
    (OUT/'proof.json').write_text(json.dumps(report,indent=2,sort_keys=True))
    return report

if __name__=='__main__':print(json.dumps(build(),indent=2,sort_keys=True))
