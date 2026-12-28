#ifndef V851SE_SPI0_RO_H
#define V851SE_SPI0_RO_H

typedef unsigned char u8;
typedef unsigned int u32;
typedef unsigned long address_t;

#define PIO_BASE 0x02000000u
#define CCU_BASE 0x02001000u
#define SPI0_BASE 0x04025000u
#define PC_CFG0 0x60u
#define SPI0_CLK 0x940u
#define SPI_BGR 0x96cu

#define GCR 0x04u
#define TCR 0x08u
#define ISR 0x14u
#define FCR 0x18u
#define FIFO_STA 0x1cu
#define MBC 0x30u
#define MTC 0x34u
#define BCC 0x38u
#define TXD 0x200u
#define RXD 0x300u

#define BIT(n) (1u << (n))
#define BUS_ENABLE (BIT(16) | BIT(0))
#define GCR_SRST BIT(31)
#define GCR_MASTER_ENABLE (BIT(1) | BIT(0))
#define GCR_TP BIT(7)
#define CS_LEVEL BIT(7)
#define CS_MODE (BIT(6) | BIT(2) | BIT(13))
#define XCH BIT(31)
#define RF_OVF BIT(8)
#define FIFO_RESET (BIT(15) | BIT(31))
#define FIFO_DEPTH 64u
#define CACHE_CHUNK (FIFO_DEPTH - 4u)
#define POLL_LIMIT 100000u

#define OP_RDID 0x9fu
#define OP_FEATURE 0x0fu
#define OP_PAGE 0x13u
#define OP_CACHE 0x03u

enum spi_error {
    SPI_OK, SPI_RESET_TIMEOUT, SPI_FIFO_TIMEOUT, SPI_EXCHANGE_TIMEOUT,
    SPI_OVERFLOW, SPI_BAD_COUNT, SPI_REJECTED, SPI_INTERRUPTED, SPI_NAND_BUSY,
    SPI_OUTPUT_ERROR
};

struct spi0 {
    address_t spi, ccu, pio;
    u32 pc_cfg0_init, spi0_clk_init, spi_bgr_init;
};

struct probe_result {
    u32 magic, pc_cfg0_init, spi0_clk_init, spi_bgr_init;
    u8 rdid_no_dummy[4], rdid_dummy0[4], features[4];
    u32 status;
};

#define PROBE_MAGIC 0x31504e53u /* SNP1 */
#define PROBE_RESULT_ADDRESS 0x00028800u
_Static_assert(sizeof(struct probe_result) == 32, "probe wire layout");

#ifdef HOST_TEST
static u32 readl(address_t addr);
static void writel(address_t addr, u32 value);
static u8 readb(address_t addr);
static void writeb(address_t addr, u8 value);
#else
static inline u32 readl(address_t addr) { return *(volatile u32 *)addr; }
static inline void writel(address_t addr, u32 value) { *(volatile u32 *)addr = value; }
static inline u8 readb(address_t addr) { return *(volatile u8 *)addr; }
static inline void writeb(address_t addr, u8 value) { *(volatile u8 *)addr = value; }
/* GCC may lower aggregate initialization to this in freestanding builds. */
void *memset(void *dst, int value, __SIZE_TYPE__ len)
{
    u8 *bytes = dst;
    while (len--)
        *bytes++ = (u8)value;
    return dst;
}

static inline void arm_cs_delay(void)
{
    /* At least 4096 core cycles, comfortably over 1 us on the Cortex-A7. */
    u32 cycles = 4096;
    __asm__ volatile("dsb sy\n1: subs %0, %0, #1\n bne 1b"
                     : "+r"(cycles) : : "cc", "memory");
}
#endif

static int interrupted(void);
static void cs_high_delay(void);

static int wait_clear(address_t addr, u32 mask)
{
    for (u32 i = 0; i < POLL_LIMIT; ++i) {
        if (!(readl(addr) & mask))
            return SPI_OK;
    }
    return SPI_EXCHANGE_TIMEOUT;
}

/* Once called, the caller must restore even if controller reset times out. */
static int spi0_init(struct spi0 *bus)
{
    bus->pc_cfg0_init = readl(bus->pio + PC_CFG0);
    bus->spi0_clk_init = readl(bus->ccu + SPI0_CLK);
    bus->spi_bgr_init = readl(bus->ccu + SPI_BGR);
    writel(bus->ccu + SPI0_CLK, BIT(31)); /* 24 MHz OSC24M */
    writel(bus->ccu + SPI_BGR, bus->spi_bgr_init | BUS_ENABLE);
    (void)readl(bus->ccu + SPI_BGR);
    writel(bus->spi + GCR, GCR_MASTER_ENABLE | GCR_SRST);
    int rc = wait_clear(bus->spi + GCR, GCR_SRST);
    if (rc)
        return SPI_RESET_TIMEOUT;
    writel(bus->spi + GCR, GCR_MASTER_ENABLE | GCR_TP);
    writel(bus->spi + TCR, CS_MODE | CS_LEVEL);
    (void)readl(bus->spi + TCR);
    if (interrupted())
        return SPI_INTERRUPTED;
    writel(bus->pio + PC_CFG0, (bus->pc_cfg0_init & 0xff000000u) | 0x00444444u);
    cs_high_delay();
    return SPI_OK;
}

static void spi0_restore(const struct spi0 *bus)
{
    writel(bus->spi + TCR, CS_MODE | CS_LEVEL);
    (void)readl(bus->spi + TCR);
    cs_high_delay();
    if ((bus->spi_bgr_init & BUS_ENABLE) != BUS_ENABLE) {
        writel(bus->spi + GCR, 0);
        (void)readl(bus->spi + GCR);
    }
    writel(bus->ccu + SPI0_CLK, bus->spi0_clk_init);
    writel(bus->ccu + SPI_BGR, bus->spi_bgr_init);
    writel(bus->pio + PC_CFG0, bus->pc_cfg0_init);
    (void)readl(bus->pio + PC_CFG0);
}

/* Keep the opcode check at the MMIO boundary even for constant callers. */
__attribute__((noipa))
static int spi0_xfer(const struct spi0 *bus, const u8 *tx, u32 tx_len, u8 *rx, u32 rx_len)
{
    if (!tx_len)
        return SPI_REJECTED;
    const u8 op = tx[0];
    if (op != OP_RDID && op != OP_FEATURE
#ifndef SRAM_PROBE
        && op != OP_PAGE && op != OP_CACHE
#endif
       )
        return SPI_REJECTED;
    if (tx_len > FIFO_DEPTH || rx_len > FIFO_DEPTH - tx_len ||
        (op == OP_CACHE && (tx_len != 4 || tx[3])))
        return SPI_BAD_COUNT;
    if (interrupted())
        return SPI_INTERRUPTED;

    const address_t spi = bus->spi;
    writel(spi + ISR, RF_OVF);
    writel(spi + FCR, FIFO_RESET);
    int rc = wait_clear(spi + FCR, FIFO_RESET);
    if (rc)
        return SPI_FIFO_TIMEOUT;

    const u32 total = tx_len + rx_len;
    writel(spi + MBC, total);
    writel(spi + MTC, tx_len);
    writel(spi + BCC, tx_len);
    for (u32 i = 0; i < tx_len; ++i)
        writeb(spi + TXD, tx[i]);

    writel(spi + TCR, CS_MODE);
    writel(spi + TCR, CS_MODE | XCH);
    rc = wait_clear(spi + TCR, XCH);
    writel(spi + TCR, CS_MODE | CS_LEVEL);
    (void)readl(spi + TCR);
    cs_high_delay();
    if (readl(spi + ISR) & RF_OVF)
        return SPI_OVERFLOW;
    if (rc)
        return rc;
    if (interrupted())
        return SPI_INTERRUPTED;
    if ((readl(spi + FIFO_STA) & 0xffu) != total)
        return SPI_BAD_COUNT;

    for (u32 i = 0; i < tx_len; ++i)
        (void)readb(spi + RXD);
    for (u32 i = 0; i < rx_len; ++i)
        rx[i] = readb(spi + RXD);
    return SPI_OK;
}

static int get_feature(const struct spi0 *bus, u8 reg, u8 *value)
{
    const u8 tx[] = {OP_FEATURE, reg};
    return spi0_xfer(bus, tx, sizeof(tx), value, 1);
}

static int read_probe(const struct spi0 *bus, struct probe_result *result)
{
    const u8 id[] = {OP_RDID, 0};
    int rc = spi0_xfer(bus, id, 1, result->rdid_no_dummy, 4);
    if (!rc)
        rc = spi0_xfer(bus, id, 2, result->rdid_dummy0, 4);
    for (u32 i = 0; !rc && i < 4; ++i)
        rc = get_feature(bus, 0xa0u + (i << 4), result->features + i);
    return rc;
}

#endif
