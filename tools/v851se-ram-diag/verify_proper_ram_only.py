#!/usr/bin/env python3
"""Check actual compiled proper-only U-Boot, not a source-only config claim."""
from pathlib import Path
import hashlib
import json
import struct

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'build/issue176-private/proper-ram-only'
BOOTCMD=('setenv bootm_low 40000000; setenv bootm_size 02000000; '
         'setenv bootm_mapsize 02000000; setenv initrd_high 41000000; '
         'setenv fdt_high 41000000; bootm 41000000#conf-1')

def check(config,elf,binary):
    lines=config.splitlines()
    for flag in ('SPL','SUNXI_FEL_RECOVERY','MTD','SPI','MMC','WDT','WATCHDOG','SYSRESET_WATCHDOG'):
        if '# CONFIG_'+flag+' is not set' not in lines or 'CONFIG_'+flag+'=y' in lines:
            raise ValueError('unsafe resolved option '+flag)
    for flag in ('CONFIG_BOOTARGS="rdinit=/init"','CONFIG_BOOTCOMMAND="'+BOOTCMD+'"',
                 'CONFIG_BOOTDELAY=-2','CONFIG_ENV_IS_NOWHERE=y',
                 'CONFIG_SUNXI_DRAM_MAX_SIZE=0x04000000',
                 'CONFIG_CMD_BOOTM=y','CONFIG_FIT=y','CONFIG_BOOTM_LINUX=y',
                 'CONFIG_OF_LIBFDT=y','CONFIG_LMB=y','CONFIG_SYS_BOOT_RAMDISK_HIGH=y'):
        if flag not in lines:raise ValueError('missing resolved diagnostic option '+flag)
    if len(elf)<52 or elf[:6]!=b'\x7fELF\x01\x01' or struct.unpack_from('<HH',elf,16)!=(2,40):
        raise ValueError('not executable ARM ELF32')
    if struct.unpack_from('<I',elf,24)[0]!=0x42000000:
        raise ValueError('incorrect linked entry')
    if not 0<len(binary)<0x100000:
        raise ValueError('candidate binary exceeds modelled initial 1 MiB range')
    for token in (b'bootargs=rdinit=/init\x00',b'bootcmd='+BOOTCMD.encode()+b'\x00',
                  b'bootdelay=-2\x00',b'linux,initrd-start',b'linux,initrd-end',
                  b'RAM diagnostic: invalid SPL metadata; refusing boot'):
        if token not in binary:raise ValueError('missing compiled environment/handoff marker')
    for token in (b'FEL: RTC',b'mtd read'):
        if token in binary:raise ValueError('unexpected compiled recovery/NAND marker')
    return {'status':'COMPILED_PROPER_ONLY_CANDIDATE_NOT_RUNTIME_VERIFIED',
            'proper_binary_bytes':len(binary),'proper_binary_sha256':hashlib.sha256(binary).hexdigest(),
            'proper_elf_sha256':hashlib.sha256(elf).hexdigest(),
            'resolved_config_sha256':hashlib.sha256(config.encode()).hexdigest(),
            'linked_entry':'0x42000000',
            'initial_binary_end_exclusive':hex(0x42000000+len(binary)),
            'bootcmd_compiled':BOOTCMD,'bootargs_compiled':'rdinit=/init',
            'rtc_recovery_and_storage_drivers_disabled_in_resolved_config':True,
            'strict_64m_metadata_gate_compiled':True,
            'board_mode_is_compile_time_selection_not_physical_fel_proof':True,
            'actual_fel_entry_verified':False,'actual_board_relocation_verified':False,
            'actual_target_lmb_verified':False,'actual_target_bootargs_verified':False,
            'actual_target_boot_verified':False,'hardware_trial_authorized':False}

def main():
    result=check((OUT/'.config').read_text(),(OUT/'u-boot').read_bytes(),(OUT/'u-boot.bin').read_bytes())
    (OUT/'candidate-proof.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    print(json.dumps(result,indent=2,sort_keys=True))

if __name__=='__main__':main()
