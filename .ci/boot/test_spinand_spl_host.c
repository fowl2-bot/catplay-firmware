/* SPDX-License-Identifier: GPL-2.0+
 * Native test of the REAL pinned U-Boot drivers/mtd/nand/spi/spl.c.
 * No access to any device or stock NAND; all SPI commands hit this mock.
 */
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <linux/mtd/spinand_spl.h>

#define PAGE_SIZE 32
#define PAGES_PER_BLOCK 2
#define BLOCKS 6
#define ALL_PAGES (BLOCKS * PAGES_PER_BLOCK)
#define ECC_ENABLED 0x10
#define ECC_FATAL 0x20
#define CHECK(test) do { if (!(test)) { \
    fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #test); return 1; \
  } } while (0)

struct mock {
    u8 cfg;
    u32 page;
    u32 badmask;
    u32 ecc_bad_page;
    int fault_opcode;
    int transfers;
    int marker_reads;
    int payload_reads;
    int marker_with_ecc;
    int payload_without_ecc;
    int set_calls;
    int page_loads;
    int max_page;
    int last_return;
};

static struct mock sim;

void udelay(unsigned long us) { (void)us; }
unsigned long timer_get_us(void) { static ulong tick; return ++tick; }

static int fake_transfer(void *private, const u8 *cmd, unsigned int cmd_len,
                         void *data, unsigned int data_len)
{
    struct mock *s = private;
    u32 col, block;
    unsigned int i;
    if (!cmd || !cmd_len) return -EINVAL;
    s->transfers++;
    if (s->fault_opcode == cmd[0]) return -EIO;
    switch (cmd[0]) {
    case 0x0f:  /* GET FEATURE */
        if (cmd_len != 2 || data_len != 1) return -EINVAL;
        *(u8 *)data = cmd[1] == 0xb0 ? s->cfg :
                      cmd[1] == 0xc0 && s->page == s->ecc_bad_page &&
                      (s->cfg & ECC_ENABLED) ? ECC_FATAL : 0;
        return 0;
    case 0x1f: /* SET FEATURE */
        if (cmd_len != 3 || data_len) return -EINVAL;
        if (cmd[1] != 0xb0) return -EINVAL;
        s->cfg = cmd[2];
        s->set_calls++;
        return 0;
    case 0x13: /* PAGE READ */
        if (cmd_len != 4 || data_len) return -EINVAL;
        s->page = ((u32)cmd[1] << 16) | ((u32)cmd[2] << 8) | cmd[3];
        if (s->page >= ALL_PAGES) return -ERANGE;
        if ((int)s->page > s->max_page) s->max_page = s->page;
        s->page_loads++;
        return 0;
    case 0x03: /* READ CACHE */
        if (cmd_len != 4 || !data || !data_len) return -EINVAL;
        col = ((u32)cmd[1] << 8) | cmd[2];
        if (col + data_len > PAGE_SIZE + 2) return -ERANGE;
        if (col >= PAGE_SIZE) {
            s->marker_reads++;
            s->marker_with_ecc += !!(s->cfg & ECC_ENABLED);
            block = s->page / PAGES_PER_BLOCK;
            for (i = 0; i < data_len; i++)
                ((u8 *)data)[i] = s->badmask & (1U << block) ? 0x00 : 0xff;
        } else {
            s->payload_reads++;
            s->payload_without_ecc += !(s->cfg & ECC_ENABLED);
            for (i = 0; i < data_len; i++)
                ((u8 *)data)[i] = (u8)(s->page + 1);
        }
        return 0;
    default:
        return -EOPNOTSUPP;
    }
}

static struct spinand_spl nand = {
    .transfer = fake_transfer,
    .priv = &sim,
    .page_size = PAGE_SIZE,
    .page_count = ALL_PAGES,
    .pages_per_block = PAGES_PER_BLOCK,
    .first_block = 0,
    .block_count = BLOCKS,
    .oob_size = 8,
    .cache_read_opcode = 0x03,
    .io_chunk = 16,
    .column_addr_bytes = 2,
    .dummy_bytes = 1,
    .ecc_mask = 0x30,
    .ecc_uncorrectable = ECC_FATAL,
};

static void reset(void)
{
    memset(&sim, 0, sizeof(sim));
    sim.cfg = ECC_ENABLED;
    sim.ecc_bad_page = 0xffffffff;
}

static int test_bad_blocks_and_ecc_state(void)
{
    u8 output[3 * PAGE_SIZE * PAGES_PER_BLOCK];
    u8 physical_pages[] = {0, 1, 4, 5, 6, 7};
    size_t i;
    reset();
    sim.badmask = 1U << 1; /* eraseblock #1 is bad; logical next is block #2 */
    memset(output, 0xee, sizeof(output));
    CHECK(spinand_spl_read(&nand, 0, sizeof(output), output) == 0);
    for (i = 0; i < sizeof(output); i++)
        CHECK(output[i] == physical_pages[i / PAGE_SIZE] + 1);
    CHECK(sim.cfg == ECC_ENABLED);
    CHECK(sim.marker_with_ecc == 0 && sim.payload_without_ecc == 0);
    CHECK(sim.marker_reads >= 4 && sim.payload_reads >= 6);
    CHECK(sim.max_page <= 7);
    return 0;
}

static int test_uncorrectable_ecc_and_restore(void)
{
    u8 output[PAGE_SIZE] = {};
    reset();
    sim.ecc_bad_page = 0;
    CHECK(spinand_spl_read(&nand, 0, sizeof(output), output) == -EBADMSG);
    CHECK(sim.cfg == ECC_ENABLED && sim.payload_reads == 0);
    return 0;
}

static int test_all_blocks_bad_fail_closed(void)
{
    u8 output[PAGE_SIZE] = {};
    reset();
    sim.badmask = (1U << BLOCKS) - 1;
    CHECK(spinand_spl_read(&nand, 0, sizeof(output), output) == -ENOSPC);
    CHECK(sim.cfg == ECC_ENABLED && sim.payload_reads == 0);
    CHECK(sim.max_page < ALL_PAGES);
    return 0;
}

static int test_out_of_range_without_reads(void)
{
    u8 output[PAGE_SIZE] = {};
    reset();
    CHECK(spinand_spl_read(&nand, (u64)PAGE_SIZE * ALL_PAGES - 1,
                           2, output) == -ERANGE);
    CHECK(sim.transfers == 0);
    return 0;
}

static int test_payload_transport_failure(void)
{
    u8 output[PAGE_SIZE] = {};
    reset();
    sim.fault_opcode = 0x03;
    CHECK(spinand_spl_read(&nand, 0, sizeof(output), output) == -EIO);
    CHECK(sim.cfg == ECC_ENABLED && sim.payload_reads == 0);
    return 0;
}

static int test_initial_ecc_off_restored(void)
{
    u8 output[PAGE_SIZE] = {};
    reset();
    sim.cfg = 0;
    CHECK(spinand_spl_read(&nand, 0, sizeof(output), output) == 0);
    CHECK(sim.cfg == 0);
    CHECK(sim.set_calls >= 2);
    CHECK(sim.marker_with_ecc == 0 && sim.payload_without_ecc == 0);
    return 0;
}

static int test_misaligned_partial_page_across_bad_block(void)
{
    u8 output[70];
    size_t i;
    reset();
    sim.badmask = 1U << 1;
    memset(output, 0xee, sizeof(output));
    CHECK(spinand_spl_read(&nand, PAGE_SIZE - 1, sizeof(output), output) == 0);
    CHECK(output[0] == 1);
    for (i = 1; i < 33; i++) CHECK(output[i] == 2);
    for (i = 33; i < 65; i++) CHECK(output[i] == 5);
    for (i = 65; i < sizeof(output); i++) CHECK(output[i] == 6);
    CHECK(sim.cfg == ECC_ENABLED);
    CHECK(sim.marker_with_ecc == 0 && sim.payload_without_ecc == 0);
    return 0;
}

static int test_nominal_capacity_not_proof_of_good_blocks(void)
{
    u8 output[PAGE_SIZE] = {};
    reset();
    sim.badmask = 0x1e; /* four bad blocks, logical block #3 unavailable */
    CHECK(spinand_spl_read(&nand, 3 * PAGE_SIZE * PAGES_PER_BLOCK,
                           sizeof(output), output) == -ENOSPC);
    CHECK(sim.cfg == ECC_ENABLED && sim.payload_reads == 0);
    return 0;
}

static int test_page_read_transport_failure_restores_state(void)
{
    u8 output[PAGE_SIZE] = {};
    reset();
    sim.fault_opcode = 0x13;
    CHECK(spinand_spl_read(&nand, 0, sizeof(output), output) == -EIO);
    CHECK(sim.cfg == ECC_ENABLED && sim.payload_reads == 0);
    return 0;
}

static int test_null_buffer_rejected_before_transfer(void)
{
    reset();
    CHECK(spinand_spl_read(&nand, 0, PAGE_SIZE, NULL) == -EINVAL);
    CHECK(sim.transfers == 0);
    return 0;
}

static int test_empty_read_has_no_io(void)
{
    reset();
    CHECK(spinand_spl_read(&nand, 0, 0, NULL) == 0);
    CHECK(sim.transfers == 0);
    return 0;
}

static int test_outside_reserved_block_region(void)
{
    u8 output[PAGE_SIZE] = {};
    reset();
    nand.first_block = 2;
    nand.block_count = 2;
    CHECK(spinand_spl_read(&nand, 0, PAGE_SIZE, output) == 0);
    CHECK(output[0] == 5); /* first page of physical block #2 */
    CHECK(sim.max_page == 4);
    CHECK(sim.cfg == ECC_ENABLED);
    nand.first_block = 0;
    nand.block_count = BLOCKS;
    return 0;
}

static int test_timer_benchmark_only_observes(void)
{
    u8 output[PAGE_SIZE] = {};
    struct spinand_spl_bench timing = {};
    reset();
    nand.bench = &timing;
    CHECK(spinand_spl_read(&nand, 0, sizeof(output), output) == 0);
    CHECK(timing.read_us > 0 && timing.page_us > 0);
    CHECK(sim.cfg == ECC_ENABLED);
    nand.bench = NULL;
    return 0;
}

static int test_unaddressable_physical_geometry_fails_before_io(void)
{
    u8 output[PAGE_SIZE] = {};
    reset();
    nand.page_count = 0x1000001;
    CHECK(spinand_spl_read(&nand, 0, sizeof(output), output) == -EINVAL);
    CHECK(sim.transfers == 0);
    nand.page_count = ALL_PAGES;
    return 0;
}

int main(void)
{
    CHECK(test_bad_blocks_and_ecc_state() == 0);
    CHECK(test_uncorrectable_ecc_and_restore() == 0);
    CHECK(test_all_blocks_bad_fail_closed() == 0);
    CHECK(test_out_of_range_without_reads() == 0);
    CHECK(test_payload_transport_failure() == 0);
    CHECK(test_initial_ecc_off_restored() == 0);
    CHECK(test_misaligned_partial_page_across_bad_block() == 0);
    CHECK(test_nominal_capacity_not_proof_of_good_blocks() == 0);
    CHECK(test_page_read_transport_failure_restores_state() == 0);
    CHECK(test_null_buffer_rejected_before_transfer() == 0);
    CHECK(test_empty_read_has_no_io() == 0);
    CHECK(test_outside_reserved_block_region() == 0);
    CHECK(test_timer_benchmark_only_observes() == 0);
    CHECK(test_unaddressable_physical_geometry_fails_before_io() == 0);
    puts("PASS 14 native tests against pinned U-Boot spinand SPL reader");
    return 0;
}
