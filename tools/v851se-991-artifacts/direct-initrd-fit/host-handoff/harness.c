
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <libfdt.h>
typedef unsigned long ulong; typedef unsigned long phys_addr_t; typedef unsigned long phys_size_t; typedef unsigned long long u64;
enum lmb_mem_type {LMB_MEM_ALLOC_ADDR,LMB_MEM_ALLOC_MAX,LMB_MEM_ALLOC_ANY};
#define LMB_NONE 0
#define CHUNKSZ 65536
#define CONFIG_MP 0
#define IS_ENABLED(x) (x)
#define ALIGN(n,a) (((n)+(a)-1)&~((a)-1))
#define ARCH_DMA_MINALIGN 64
#define BOOTSTAGE_ID_COPY_RAMDISK 0
#define debug(...) ((void)0)
#define puts(x) fputs(x,stderr)
static char *env_initrd_high; static int memmove_calls, alloc_calls; static ulong last_alloc_addr,last_alloc_len; static int last_type;
static ulong reserved[8][2]; static int nres;
static char *env_get(const char*k){return strcmp(k,"initrd_high")?NULL:env_initrd_high;}
static ulong hextoul(const char*s,char**e){ulong v=strtoul(s,e,16);return v==0xffffffffUL?~0UL:v;} /* emulate 32-bit ARM ulong: ~0UL==0xffffffff */
static phys_size_t env_get_bootm_mapsize(void){return 0x02000000;}
static phys_addr_t env_get_bootm_low(void){return 0x40000000;}
static void bootstage_mark(int x){}
static void flush_cache(ulong a,ulong b){}
static void memmove_wd(void*t,void*f,size_t l,ulong c){memmove_calls++;}
static int lmb_alloc_mem(enum lmb_mem_type t,ulong align,phys_addr_t*addr,ulong len,int fl){
  alloc_calls++; last_type=t; last_alloc_addr=*addr; last_alloc_len=len;
  if(t!=LMB_MEM_ALLOC_ADDR) return -1;
  for(int i=0;i<nres;i++) if(*addr<reserved[i][1] && *addr+len>reserved[i][0]) return -1;
  if(*addr<0x40000000||*addr+len>0x44000000) return -1;
  reserved[nres][0]=*addr; reserved[nres][1]=*addr+len; nres++; return 0;}
int fdt_find_or_add_subnode(void *fdt, int parentoffset, const char *name)
{
	int offset;

	offset = fdt_subnode_offset(fdt, parentoffset, name);

	if (offset == -FDT_ERR_NOTFOUND)
		offset = fdt_add_subnode(fdt, parentoffset, name);

	if (offset < 0)
		printf("%s: %s: %s\n", __func__, name, fdt_strerror(offset));

	return offset;
}

static inline int fdt_setprop_uxx(void *fdt, int nodeoffset, const char *name,
				  uint64_t val, int is_u64)
{
	if (is_u64)
		return fdt_setprop_u64(fdt, nodeoffset, name, val);
	else
		return fdt_setprop_u32(fdt, nodeoffset, name, (uint32_t)val);
}

int fdt_initrd(void *fdt, ulong initrd_start, ulong initrd_end)
{
	int   nodeoffset;
	int   err, j, total;
	int is_u64;
	uint64_t addr, size;

	/* just return if the size of initrd is zero */
	if (initrd_start == initrd_end)
		return 0;

	/* find or create "/chosen" node. */
	nodeoffset = fdt_find_or_add_subnode(fdt, 0, "chosen");
	if (nodeoffset < 0)
		return nodeoffset;

	total = fdt_num_mem_rsv(fdt);

	/*
	 * Look for an existing entry and update it.  If we don't find
	 * the entry, we will j be the next available slot.
	 */
	for (j = 0; j < total; j++) {
		err = fdt_get_mem_rsv(fdt, j, &addr, &size);
		if (addr == initrd_start) {
			fdt_del_mem_rsv(fdt, j);
			break;
		}
	}

	err = fdt_add_mem_rsv(fdt, initrd_start, initrd_end - initrd_start);
	if (err < 0) {
		printf("fdt_initrd: %s\n", fdt_strerror(err));
		return err;
	}

	is_u64 = (fdt_address_cells(fdt, 0) == 2);

	err = fdt_setprop_uxx(fdt, nodeoffset, "linux,initrd-start",
			      (uint64_t)initrd_start, is_u64);

	if (err < 0) {
		printf("WARNING: could not set linux,initrd-start %s.\n",
		       fdt_strerror(err));
		return err;
	}

	err = fdt_setprop_uxx(fdt, nodeoffset, "linux,initrd-end",
			      (uint64_t)initrd_end, is_u64);

	if (err < 0) {
		printf("WARNING: could not set linux,initrd-end %s.\n",
		       fdt_strerror(err));

		return err;
	}

	return 0;
}

int boot_ramdisk_high(ulong rd_data, ulong rd_len, ulong *initrd_start,
		      ulong *initrd_end)
{
	int err;
	char	*s;
	phys_addr_t initrd_high;
	int	initrd_copy_to_ram = 1;

	s = env_get("initrd_high");
	if (s) {
		/* a value of "no" or a similar string will act like 0,
		 * turning the "load high" feature off. This is intentional.
		 */
		initrd_high = hextoul(s, NULL);
		if (initrd_high == ~0UL)
			initrd_copy_to_ram = 0;
	} else {
		initrd_high = env_get_bootm_mapsize() + env_get_bootm_low();
	}

	debug("## initrd_high = 0x%llx, copy_to_ram = %d\n",
	      (u64)initrd_high, initrd_copy_to_ram);

	if (rd_data) {
		if (!initrd_copy_to_ram) {	/* zero-copy ramdisk support */
			phys_addr_t initrd_addr;

			debug("   in-place initrd\n");
			*initrd_start = rd_data;
			*initrd_end = rd_data + rd_len;
			initrd_addr = (phys_addr_t)rd_data;
			err = lmb_alloc_mem(LMB_MEM_ALLOC_ADDR, 0, &initrd_addr,
					    rd_len, LMB_NONE);
			if (err) {
				puts("in-place initrd alloc failed\n");
				goto error;
			}
		} else {
			enum lmb_mem_type type = initrd_high ?
				LMB_MEM_ALLOC_MAX : LMB_MEM_ALLOC_ANY;

			err = lmb_alloc_mem(type, 0x1000, &initrd_high, rd_len,
					    LMB_NONE);
			if (err) {
				puts("ramdisk - allocation error\n");
				goto error;
			}

			*initrd_start = (ulong)initrd_high;
			bootstage_mark(BOOTSTAGE_ID_COPY_RAMDISK);

			*initrd_end = *initrd_start + rd_len;
			printf("   Loading Ramdisk to %08lx, end %08lx ... ",
			       *initrd_start, *initrd_end);

			memmove_wd((void *)*initrd_start,
				   (void *)rd_data, rd_len, CHUNKSZ);

			/*
			 * Ensure the image is flushed to memory to handle
			 * AMP boot scenarios in which we might not be
			 * HW cache coherent
			 */
			if (IS_ENABLED(CONFIG_MP)) {
				flush_cache((unsigned long)*initrd_start,
					    ALIGN(rd_len, ARCH_DMA_MINALIGN));
			}
			puts("OK\n");
		}
	} else {
		*initrd_start = 0;
		*initrd_end = 0;
	}
	debug("   ramdisk load start = 0x%08lx, ramdisk load end = 0x%08lx\n",
	      *initrd_start, *initrd_end);

	return 0;

error:
	return -1;
}
void setup(const char*ih){env_initrd_high=(char*)ih;memmove_calls=alloc_calls=nres=0;}
void reserve(ulong a,ulong b){reserved[nres][0]=a;reserved[nres][1]=b;nres++;}
int run_rd(ulong d,ulong l,ulong*s,ulong*e,ulong*stats){int r=boot_ramdisk_high(d,l,s,e);stats[0]=memmove_calls;stats[1]=alloc_calls;stats[2]=last_type;stats[3]=last_alloc_addr;stats[4]=last_alloc_len;return r;}
int run_initrd(void*fdt,ulong s,ulong e){return fdt_initrd(fdt,s,e);}
