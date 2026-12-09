#!/usr/bin/env python3
"""Offline compiled diagnostic pair checks; not an execution/entry proof."""
from pathlib import Path
import hashlib
import json
import struct
import verify_proper_ram_only as proper

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'build/issue176-private'
SPL=OUT/'fel-helper'
RECORD=(0x40f00000,0x40f00080)

def spl_payload_start(elf, binary, off, phys, filesz, memsz, align):
    """Exclude ELF-only header padding, never bytes loaded from eGON."""
    entry = 0x28060
    if phys == entry:
        return phys
    # Newer GNU ld may map the ELF headers in its first PT_LOAD.
    # The ROM loads the raw eGON image, not the ELF file.
    if (off != 0 or not 0 < align <= 0x10000 or align & (align-1) or
            phys != entry & ~(align-1) or phys >= entry or
            filesz != memsz or filesz <= entry-phys):
        raise ValueError('unexpected SPL header-aligned LOAD')
    shoff = struct.unpack_from('<I', elf, 32)[0]
    entsize, count = struct.unpack_from('<HH', elf, 46)
    if entsize != 40 or not 0 < count < 4096 or shoff+entsize*count > len(elf):
        raise ValueError('invalid SPL section headers')
    text_entry = False
    for i in range(count):
        _, typ, flags, addr, sec_off, size, _, _, _, _ = struct.unpack_from(
            '<10I', elf, shoff+i*entsize)
        if not flags & 2 or not size:  # SHF_ALLOC
            continue
        if typ == 8:  # SHT_NOBITS: only allowed in bounded DDR BSS
            if not 0x43e00000 <= addr < addr+size <= 0x43e80000:
                raise ValueError('unexpected SPL NOBITS section')
            continue
        if (not entry <= addr < addr+size <= phys+filesz or
                sec_off != addr-phys or sec_off+size > len(elf)):
            raise ValueError('unexpected SPL allocated section')
        if addr == entry and flags & 4:
            text_entry = True
    start = entry-phys
    payload = elf[start:filesz]
    if not text_entry or binary[96:96+len(payload)] != payload:
        raise ValueError('SPL executable bytes differ from eGON payload')
    return entry

def check_spl(config,elf,binary):
    for flag in ('CONFIG_SPL=y','CONFIG_SPL_TEXT_BASE=0x28060',
                 'CONFIG_SPL_SUNXI_FORCE_BOOT_DEVICE_BOARD=y',
                 '# CONFIG_SUNXI_FEL_RECOVERY is not set',
                 'CONFIG_SUNXI_DRAM_MAX_SIZE=0x04000000'):
        if flag not in config.splitlines():raise ValueError('missing resolved helper option '+flag)
    if len(elf)<52 or elf[:6]!=b'\x7fELF\x01\x01' or struct.unpack_from('<HH',elf,16)!=(2,40):
        raise ValueError('not ARM executable')
    if struct.unpack_from('<I',elf,24)[0]!=0x28060:
        raise ValueError('unexpected SPL entry')
    if len(binary)<96 or len(binary)%512 or binary[4:12]!=b'eGON.BT0':
        raise ValueError('invalid eGON image')
    checksum,length=struct.unpack_from('<II',binary,12)
    if length!=len(binary) or 0x28000+length>0x40000:
        raise ValueError('eGON extent invalid')
    words=list(struct.unpack('<'+'I'*(len(binary)//4),binary))
    words[3]=0x5f0a6c39
    if sum(words)&0xffffffff!=checksum:
        raise ValueError('eGON checksum mismatch')
    phoff=struct.unpack_from('<I',elf,28)[0]
    entsize,count=struct.unpack_from('<HH',elf,42)
    if entsize!=32 or not 0<count<32 or phoff+entsize*count>len(elf):
        raise ValueError('invalid program headers')
    ranges=[]
    for i in range(count):
        typ,off,virt,phys,filesz,memsz,flags,align=struct.unpack_from('<8I',elf,phoff+i*entsize)
        if typ!=1:continue
        end=phys+memsz
        if virt!=phys or filesz>memsz or off+filesz>len(elf):
            raise ValueError('invalid SPL LOAD')
        start=phys
        if phys<0x40000:
            start=spl_payload_start(elf,binary,off,phys,filesz,memsz,align)
        if not (
            0x28060<=start<end<=0x40000 or 0x43e00000<=start<end<=0x43e80000):
            raise ValueError('unexpected SPL LOAD range')
        ranges.append([hex(start),hex(end)])
    if len(ranges)!=2:raise ValueError('expected SRAM executable and DDR BSS')
    return {'spl_bytes':len(binary),'spl_sha256':hashlib.sha256(binary).hexdigest(),
            'spl_elf_sha256':hashlib.sha256(elf).hexdigest(),
            'spl_config_sha256':hashlib.sha256(config.encode()).hexdigest(),
            'spl_entry':'0x28060','spl_load_ranges':ranges,'egon_checksum_verified':True}

def main():
    result=check_spl((SPL/'.config').read_text(),(SPL/'spl/u-boot-spl').read_bytes(),(SPL/'spl/sunxi-spl.bin').read_bytes())
    result.update(proper.check((proper.OUT/'.config').read_text(),(proper.OUT/'u-boot').read_bytes(),(proper.OUT/'u-boot.bin').read_bytes()))
    report=json.loads((OUT/'proof.json').read_text())
    for name,values in report['modeled_ranges'].items():
        lo,hi=map(lambda s:int(s,16),values)
        if max(lo,RECORD[0])<min(hi,RECORD[1]):raise ValueError('handoff overlaps '+name)
    if not 0x40e00378<=RECORD[0]<RECORD[1]<=0x41000000:
        raise ValueError('handoff overlaps candidate relocation/FIT')
    result.update({'handoff_record':[hex(x) for x in RECORD],
                   'handoff_record_is_not_fel_authentication':True,
                   'actual_spl_return_verified':False,
                   'actual_dram_record_retention_verified':False,
                   'status':'COMPILED_PAIR_HOST_ONLY_NOT_TARGET_EXECUTED'})
    (OUT/'pair-proof.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    print(json.dumps(result,indent=2,sort_keys=True))
if __name__=='__main__':main()
