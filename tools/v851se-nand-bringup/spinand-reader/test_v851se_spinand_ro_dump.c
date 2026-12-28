/* Host-only register model. No physical addresses are dereferenced. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "v851se_spinand_ro_dump.c"

struct event {
    address_t addr;
    u32 value;
    unsigned byte;
};

static struct {
    u32 pc, clock, gate, gcr, tcr, isr, fcr;
    u32 mbc, mtc, bcc, tx_count, rx_count, rx_offset;
    u8 tx[64], rx[64];
    u32 page, plane, next_column, remaining, chunks, busy_polls, delays, fail_cache_at;
    unsigned stuck_reset, stuck_fifo, stuck_exchange, short_rx, cancelled, cancel_exchange;
    struct event log[16000];
    u32 writes;
} mock;

static void log_write(address_t addr, u32 value, unsigned byte)
{
    assert(mock.writes < sizeof(mock.log) / sizeof(mock.log[0]));
    mock.log[mock.writes++] = (struct event){addr, value, byte};
}

static void expect(u32 index, address_t addr, u32 value, unsigned byte)
{
    assert(index < mock.writes);
    assert(mock.log[index].addr == addr);
    assert(mock.log[index].value == value);
    assert(mock.log[index].byte == byte);
}

static int interrupted(void) { return mock.cancelled; }

static void cs_high_delay(void)
{
    assert(mock.tcr == (CS_MODE | CS_LEVEL));
    if (mock.writes)
        assert(mock.log[mock.writes - 1].value == (CS_MODE | CS_LEVEL) ||
               mock.log[mock.writes - 1].addr == PIO_BASE + PC_CFG0);
    ++mock.delays;
}

static u32 readl(address_t addr)
{
    switch (addr) {
    case PIO_BASE + PC_CFG0: return mock.pc;
    case CCU_BASE + SPI0_CLK: return mock.clock;
    case CCU_BASE + SPI_BGR: return mock.gate;
    case SPI0_BASE + GCR: return mock.gcr;
    case SPI0_BASE + TCR: return mock.tcr;
    case SPI0_BASE + ISR: return mock.isr;
    case SPI0_BASE + FCR: return mock.fcr;
    case SPI0_BASE + FIFO_STA: return mock.rx_count | (3u << 16);
    default: assert(0); return 0;
    }
}

static u8 flash_byte(u32 column)
{
    return (u8)(column ^ (column >> 8));
}

static void exchange(void)
{
    assert(mock.tcr == CS_MODE && mock.gcr == (GCR_MASTER_ENABLE | GCR_TP));
    assert(mock.clock == BIT(31) && (mock.gate & BUS_ENABLE) == BUS_ENABLE);
    assert((mock.pc & 0x00ffffffu) == 0x00444444u);
    assert(!mock.isr && !mock.fcr && !mock.rx_count);
    assert(mock.mbc >= mock.mtc && mock.mbc <= 64 && mock.mtc == mock.bcc);
    assert(mock.tx_count == mock.mtc && mock.delays > 0);
    u32 head = mock.writes - (7 + mock.mtc);
    expect(head++, SPI0_BASE + ISR, RF_OVF, 0);
    expect(head++, SPI0_BASE + FCR, FIFO_RESET, 0);
    expect(head++, SPI0_BASE + MBC, mock.mbc, 0);
    expect(head++, SPI0_BASE + MTC, mock.mtc, 0);
    expect(head++, SPI0_BASE + BCC, mock.mtc, 0);
    for (u32 i = 0; i < mock.mtc; ++i)
        expect(head++, SPI0_BASE + TXD, mock.tx[i], 1);
    expect(head++, SPI0_BASE + TCR, CS_MODE, 0);
    expect(head, SPI0_BASE + TCR, CS_MODE | XCH, 0);

    memset(mock.rx, 0xe7, mock.mtc);
    mock.rx_offset = 0;
    mock.rx_count = mock.mbc;
    u8 *data = mock.rx + mock.mtc;
    u32 len = mock.mbc - mock.mtc;
    switch (mock.tx[0]) {
    case OP_RDID:
        assert(mock.mtc == 1 || (mock.mtc == 2 && mock.tx[1] == 0));
        assert(len == 4);
        for (u32 i = 0; i < len; ++i)
            data[i] = (u8)(0xa0 + i + mock.mtc);
        break;
    case OP_FEATURE:
        assert(mock.mtc == 2 && len == 1);
        if (mock.tx[1] == 0xc0u) {
            data[0] = mock.busy_polls ? 0x11 : 0x10;
            if (mock.busy_polls)
                --mock.busy_polls;
        } else {
            assert(mock.tx[1] == 0xa0u || mock.tx[1] == 0xb0u || mock.tx[1] == 0xd0u);
            data[0] = mock.tx[1] >> 4;
        }
        break;
    case OP_PAGE:
        assert(mock.mtc == 4 && len == 0);
        assert(((u32)mock.tx[1] << 16 | (u32)mock.tx[2] << 8 | mock.tx[3]) == mock.page);
        break;
    case OP_CACHE: {
        assert(mock.mtc == 4 && !mock.tx[3]);
        const u32 col = (u32)mock.tx[1] << 8 | mock.tx[2];
        assert(col == (mock.next_column | mock.plane));
        assert(len == (mock.remaining > 60 ? 60 : mock.remaining) && len);
        for (u32 i = 0; i < len; ++i)
            data[i] = flash_byte(mock.next_column + i);
        mock.next_column += len;
        mock.remaining -= len;
        ++mock.chunks;
        if (mock.chunks == mock.fail_cache_at)
            mock.isr |= RF_OVF;
        break;
    }
    default: assert(0);
    }

    if (mock.short_rx)
        --mock.rx_count;
    if (mock.cancel_exchange)
        mock.cancelled = 1;
}

static void writel(address_t addr, u32 value)
{
    log_write(addr, value, 0);
    switch (addr) {
    case PIO_BASE + PC_CFG0: mock.pc = value; break;
    case CCU_BASE + SPI0_CLK: mock.clock = value; break;
    case CCU_BASE + SPI_BGR: mock.gate = value; break;
    case SPI0_BASE + GCR:
        mock.gcr = mock.stuck_reset ? value : value & ~GCR_SRST;
        break;
    case SPI0_BASE + TCR:
        if (value & XCH)
            exchange();
        mock.tcr = mock.stuck_exchange ? value : value & ~XCH;
        break;
    case SPI0_BASE + ISR: mock.isr &= ~value; break;
    case SPI0_BASE + FCR:
        assert(value == FIFO_RESET);
        mock.tx_count = mock.rx_count = 0;
        mock.fcr = mock.stuck_fifo ? value : 0;
        break;
    case SPI0_BASE + MBC: mock.mbc = value; break;
    case SPI0_BASE + MTC: mock.mtc = value; break;
    case SPI0_BASE + BCC: mock.bcc = value; break;
    default: assert(0);
    }
}

static u8 readb(address_t addr)
{
    assert(addr == SPI0_BASE + RXD && mock.rx_count && (mock.tcr & CS_LEVEL));
    --mock.rx_count;
    return mock.rx[mock.rx_offset++];
}

static void writeb(address_t addr, u8 val)
{
    assert(addr == SPI0_BASE + TXD && mock.tx_count < 64);
    assert(mock.tcr & CS_LEVEL);
    log_write(addr, val, 1);
    mock.tx[mock.tx_count++] = val;
}

static struct spi0 make_bus(unsigned enabled)
{
    memset(&mock, 0, sizeof(mock));
    mock.pc = 0xb3123456u;
    mock.clock = 0xa1030003u;
    mock.gate = 0x00402000u | enabled;
    return (struct spi0){.spi = SPI0_BASE, .ccu = CCU_BASE, .pio = PIO_BASE};
}

static void check_init(struct spi0 *bus)
{
    assert(spi0_init(bus) == SPI_OK);
    assert(bus->pc_cfg0_init == 0xb3123456u && bus->spi0_clk_init == 0xa1030003u);
    assert(mock.writes == 6);
    expect(0, CCU_BASE + SPI0_CLK, BIT(31), 0);
    expect(1, CCU_BASE + SPI_BGR, bus->spi_bgr_init | BUS_ENABLE, 0);
    expect(2, SPI0_BASE + GCR, GCR_MASTER_ENABLE | GCR_SRST, 0);
    expect(3, SPI0_BASE + GCR, GCR_MASTER_ENABLE | GCR_TP, 0);
    expect(4, SPI0_BASE + TCR, CS_MODE | CS_LEVEL, 0);
    expect(5, PIO_BASE + PC_CFG0, 0xb3444444u, 0);
}

static void check_restore(const struct spi0 *bus)
{
    u32 next = mock.writes;
    spi0_restore(bus);
    expect(next++, SPI0_BASE + TCR, CS_MODE | CS_LEVEL, 0);
    if ((bus->spi_bgr_init & BUS_ENABLE) != BUS_ENABLE)
        expect(next++, SPI0_BASE + GCR, 0, 0);
    expect(next++, CCU_BASE + SPI0_CLK, bus->spi0_clk_init, 0);
    expect(next++, CCU_BASE + SPI_BGR, bus->spi_bgr_init, 0);
    expect(next++, PIO_BASE + PC_CFG0, bus->pc_cfg0_init, 0);
    assert(mock.writes == next);
    assert(mock.pc == bus->pc_cfg0_init && mock.clock == bus->spi0_clk_init &&
           mock.gate == bus->spi_bgr_init && mock.tcr == (CS_MODE | CS_LEVEL));
}

static void test_chunk_size(u32 bytes, u32 plane)
{
    struct spi0 bus = make_bus(0);
    check_init(&bus);
    mock.page = 0x012345u;
    mock.busy_polls = 2;
    mock.remaining = bytes;
    mock.plane = plane;
    u8 page[4224], status;
    assert(read_page(&bus, mock.page, bytes, plane, page, &status) == SPI_OK);
    assert(status == 0x10 && mock.busy_polls == 0 && mock.remaining == 0);
    assert(mock.chunks == (bytes + 59) / 60);
    assert(mock.delays == 1 + 1 + 3 + mock.chunks);
    assert(mock.rx_count == 0);
    for (u32 i = 0; i < bytes; ++i)
        assert(page[i] == flash_byte(i));
    check_restore(&bus);
}

static void test_allowlist(void)
{
    struct spi0 bus = make_bus(BUS_ENABLE);
    check_init(&bus);
    u32 start = mock.writes;
    for (unsigned op = 0; op <= 255; ++op) {
        if (op == OP_RDID || op == OP_FEATURE || op == OP_PAGE || op == OP_CACHE)
            continue;
        u8 command = (u8)op;
        assert(spi0_xfer(&bus, &command, 1, 0, 0) == SPI_REJECTED);
    }
    const u8 cache[] = {OP_CACHE, 0, 0, 0};
    assert(spi0_xfer(&bus, 0, 0, 0, 0) == SPI_REJECTED);
    assert(spi0_xfer(&bus, cache, 4, 0, 61) == SPI_BAD_COUNT);
    assert(spi0_xfer(&bus, cache, 3, 0, 1) == SPI_BAD_COUNT);
    assert(mock.writes == start);
    check_restore(&bus);
}

static void test_probe(void)
{
    struct spi0 bus = make_bus(BIT(0));
    check_init(&bus);
    struct probe_result result;
    assert(read_probe(&bus, &result) == SPI_OK);
    assert(!memcmp(result.rdid_no_dummy, "\xa1\xa2\xa3\xa4", 4));
    assert(!memcmp(result.rdid_dummy0, "\xa2\xa3\xa4\xa5", 4));
    assert(!memcmp(result.features, "\x0a\x0b\x10\x0d", 4));
    check_restore(&bus);
}

static void test_error(int expected)
{
    struct spi0 bus = make_bus(0);
    if (expected == SPI_RESET_TIMEOUT) {
        mock.stuck_reset = 1;
        assert(spi0_init(&bus) == expected);
        check_restore(&bus);
        return;
    }
    check_init(&bus);
    u8 data[180], status;
    mock.page = 7;
    mock.remaining = sizeof(data);
    mock.stuck_fifo = expected == SPI_FIFO_TIMEOUT;
    mock.stuck_exchange = expected == SPI_EXCHANGE_TIMEOUT;
    mock.fail_cache_at = expected == SPI_OVERFLOW ? 2 : 0;
    mock.short_rx = expected == SPI_BAD_COUNT;
    mock.cancel_exchange = expected == SPI_INTERRUPTED;
    mock.busy_polls = expected == SPI_NAND_BUSY ? 1000 : 0;
    assert(read_page(&bus, mock.page, sizeof(data), 0, data, &status) == expected);
    assert(mock.tcr == (CS_MODE | CS_LEVEL));
    if (expected == SPI_OVERFLOW)
        assert(mock.chunks == 2 && data[0] == flash_byte(0) && data[59] == flash_byte(59));
    check_restore(&bus);
}

int main(void)
{
    test_chunk_size(2112, 0);
    test_chunk_size(2176, PLANE_COLUMN);
    test_chunk_size(4224, 0);
    test_allowlist();
    test_probe();
    for (int error = SPI_RESET_TIMEOUT; error <= SPI_NAND_BUSY; ++error)
        if (error != SPI_REJECTED)
            test_error(error);
    puts("12 host MMIO scenarios passed");
    return 0;
}
