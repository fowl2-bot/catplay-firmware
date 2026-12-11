#!/usr/bin/env python3
"""Host-only exercise of the exact candidate #7 legacy ARM bitmap functions.

Stubs model bitmap reservation and locking; this is not a hardware page-table
or kernel concurrency test. Use the patched diagnostic Linux source tree.
"""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

source = Path(sys.argv[1]) / "arch/arm/mm/dma-mapping.c"
blob = source.read_bytes()
assert hashlib.sha256(blob).hexdigest() == (
    "2c5101177b5fb58ecac08d09d46a5539f209e2e88555528c5728206ee9d1558f"
), "not exact candidate #7 allocator"
code = blob.decode()
functions = code[code.index("static inline dma_addr_t __alloc_iova("):
                 code.index("/* We'll try 2M, 1M, 64K, and finally 4K;")]
preamble = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t dma_addr_t;
typedef uint32_t u32;
#define PAGE_SHIFT 12
#define PAGE_SIZE (1UL << PAGE_SHIFT)
#define DMA_MAPPING_ERROR UINT32_MAX
#define CONFIG_ARM_DMA_IOMMU_ALIGNMENT 8
#define IS_ALIGNED(x,a) (((x)&((a)-1))==0)
#define BUG_ON(x) assert(!(x))
#define spin_lock_irqsave(lock,flags) ((void)(lock),(flags)=0)
#define spin_unlock_irqrestore(lock,flags) ((void)(lock),(void)(flags))
struct dma_iommu_mapping {
    unsigned int bits;
    int nr_bitmaps, extensions;
    dma_addr_t base;
    unsigned long *bitmaps[3];
    int lock;
};
static unsigned long storage[3];
static int extension_limit;
static int extend_iommu_mapping(struct dma_iommu_mapping *m) {
    if (m->nr_bitmaps >= extension_limit) return -1;
    m->bitmaps[m->nr_bitmaps] = &storage[m->nr_bitmaps];
    storage[m->nr_bitmaps++] = 0;
    return 0;
}
static unsigned get_order(size_t n) {
    unsigned order=0;
    if (!n) return 32-PAGE_SHIFT;
    while ((PAGE_SIZE<<order)<n) ++order;
    return order;
}
static unsigned bitmap_find_next_zero_area(unsigned long *bits, unsigned n,
        unsigned start, unsigned count, unsigned align) {
    for (unsigned i=start; i<n; ++i) {
        if (i & align) continue;
        if (count > n-i) return n+count;
        bool free=true;
        for (unsigned j=i; j<i+count; ++j)
            if (*bits & (1UL<<j)) {free=false;break;}
        if (free) return i;
    }
    return n+count;
}
static void bitmap_set(unsigned long *bits,unsigned start,unsigned count) {
    for (unsigned i=start;i<start+count;++i) {
        assert(!(*bits & (1UL<<i))); *bits|=1UL<<i;
    }
}
static void bitmap_clear(unsigned long *bits,unsigned start,unsigned count) {
    for (unsigned i=start;i<start+count;++i) {
        assert(*bits & (1UL<<i)); *bits &= ~(1UL<<i);
    }
}
"""
tests = r"""
int main(void) {
    struct dma_iommu_mapping m={.bits=32,.nr_bitmaps=1,.extensions=2,
        .bitmaps={&storage[0]}};
    extension_limit=1;
    assert(__alloc_iova(&m,0)==DMA_MAPPING_ERROR);
    assert(__alloc_iova(&m,PAGE_SIZE-1)==DMA_MAPPING_ERROR);
    assert(__alloc_iova(&m,32*PAGE_SIZE)==DMA_MAPPING_ERROR);
    for (unsigned cycle=0;cycle<1000;++cycle) {
        dma_addr_t a=__alloc_iova(&m,PAGE_SIZE);
        dma_addr_t b=__alloc_iova(&m,2*PAGE_SIZE);
        assert(a==0 && b==2*PAGE_SIZE);
        assert(storage[0]==31); /* 1+guard, 2+guard */
        __free_iova(&m,a,PAGE_SIZE);
        assert(storage[0]==28);
        __free_iova(&m,b,2*PAGE_SIZE);
        assert(storage[0]==0);
    }
    dma_addr_t a[16];
    for (unsigned i=0;i<16;++i) {
        a[i]=__alloc_iova(&m,PAGE_SIZE);
        assert(a[i]==i*2*PAGE_SIZE);
    }
    assert(__alloc_iova(&m,PAGE_SIZE)==DMA_MAPPING_ERROR);
    assert(storage[0]==0xffffffffUL);
    extension_limit=2;
    dma_addr_t b=__alloc_iova(&m,PAGE_SIZE);
    assert(b==32*PAGE_SIZE && storage[1]==3);
    __free_iova(&m,b,PAGE_SIZE);
    assert(storage[1]==0);
    for(unsigned i=0;i<16;++i) __free_iova(&m,a[i],PAGE_SIZE);
    assert(storage[0]==0);
    /* Same allocation and release on a nonzero aperture. */
    m.base=0x10000000;
    b=__alloc_iova(&m,3*PAGE_SIZE);
    assert(b==m.base && storage[0]==15);
    __free_iova(&m,b,3*PAGE_SIZE);
    assert(storage[0]==0);
    puts("PASS: guard reserve/free, alignment, exhaustion, extension, 1000 reuse cycles");
}
"""
with tempfile.TemporaryDirectory() as d:
    p = Path(d)
    (p / "guard.c").write_text(preamble + functions + tests)
    subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-Wall",
                    "-Wextra", "-Werror", "-Wno-sign-compare", "-Wno-maybe-uninitialized", "-O2",
                    str(p / "guard.c"), "-o", str(p / "guard")], check=True)
    subprocess.run([str(p / "guard")], check=True)
