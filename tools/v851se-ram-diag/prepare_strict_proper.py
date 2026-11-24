#!/usr/bin/env python3
"""Copy pinned U-Boot source privately, harden only the diagnostic proper."""
from pathlib import Path
import hashlib
import shutil

ROOT=Path(__file__).resolve().parents[2]
SOURCE=Path('/data/workspace/v851se-boot-local-toolchain/build/v851-main/source').resolve()
PRIVATE=ROOT/'build/issue176-private'
DEST=PRIVATE/'strict-source'
PIN={
    'board/sunxi/board.c':'e4fa36154a05f65f388227ead7383060182da272c5462e99fe04fa31df0e47f4',
    'arch/arm/mach-sunxi/Kconfig':'8bcba6aee4c19238179f7ea73bbe8e19f068eb9badb3e7467e773480d9c2d4b4',
    'include/sunxi_image.h':'e89c680807757e23cae25c9c9bd7ca756a053b75d94a862e0ad6a779d6ebcb30',
}
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def patch_board(s):
    start=s.index('int dram_init(void)\n{')
    end=s.index('\n}\n',start)+3
    s=s[:start]+'''/* ISSUE176 private diagnostic only: no RAM probing or inherited env. */
int dram_init(void)
{
	struct boot_file_head *spl = get_spl_header(SPL_DRAM_HEADER_VERSION);

	if (spl == INVALID_SPL_HEADER ||
	    spl->dram_size != 64 ||
	    spl->fel_script_address || spl->fel_uEnv_length) {
		puts("RAM diagnostic: invalid SPL metadata; refusing boot\\n");
		return -EINVAL;
	}
	if (sunxi_get_boot_device() != BOOT_DEVICE_BOARD) {
		puts("RAM diagnostic: not FEL boot context; refusing boot\\n");
		return -EINVAL;
	}
	gd->ram_size = 64UL << 20;
	return 0;
}'''+s[end:]
    assert s.count('parse_spl_header(SPL_ADDR);')==1
    s=s.replace('parse_spl_header(SPL_ADDR);','/* Private diagnostic: never import host environment. */')
    assert s.count('spl_dt_name = get_spl_dt_name();')==1
    s=s.replace('spl_dt_name = get_spl_dt_name();','spl_dt_name = NULL; /* no untrusted SRAM offset */')
    return s

def main():
    for rel,h in PIN.items():
        if sha(SOURCE/rel)!=h:raise ValueError('source drift: '+rel)
    if not DEST.exists():
        # Source is about 368 MiB allocated, retained artifacts ~59 MiB.
        # No link to peer source; no shared Git metadata.
        shutil.copytree(SOURCE,DEST,symlinks=True,ignore=shutil.ignore_patterns('.git'))
    for rel,h in PIN.items():
        # Restore just the private files before reproducibly applying changes.
        shutil.copyfile(SOURCE/rel,DEST/rel)
    p=DEST/'board/sunxi/board.c';p.write_text(patch_board(p.read_text()))
    p=DEST/'arch/arm/mach-sunxi/Kconfig'
    s=p.read_text()
    old='default 0x08000000 if MACH_SUN8I_V851S'
    if s.count(old)!=1:raise ValueError('unexpected DRAM cap')
    p.write_text(s.replace(old,'default 0x04000000 if MACH_SUN8I_V851S'))
    print(DEST)
if __name__=='__main__':main()
