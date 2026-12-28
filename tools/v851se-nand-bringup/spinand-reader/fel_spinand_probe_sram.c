#define SRAM_PROBE
#include "v851se_spi0_ro.h"

static int interrupted(void) { return 0; }

static void cs_high_delay(void) { arm_cs_delay(); }

__attribute__((used, noinline)) static void probe_main(void)
{
    volatile struct probe_result *out = (void *)PROBE_RESULT_ADDRESS;
    struct probe_result result = {0};
    struct spi0 bus = {.spi = SPI0_BASE, .ccu = CCU_BASE, .pio = PIO_BASE};

    out->magic = 0;
    int rc = spi0_init(&bus);
    if (!rc)
        rc = read_probe(&bus, &result);
    spi0_restore(&bus);

    out->pc_cfg0_init = bus.pc_cfg0_init;
    out->spi0_clk_init = bus.spi0_clk_init;
    out->spi_bgr_init = bus.spi_bgr_init;
    for (u32 i = 0; i < 4; ++i) {
        out->rdid_no_dummy[i] = result.rdid_no_dummy[i];
        out->rdid_dummy0[i] = result.rdid_dummy0[i];
        out->features[i] = result.features[i];
    }
    out->status = rc;
    __asm__ volatile("dsb sy" : : : "memory");
    out->magic = PROBE_MAGIC;
    __asm__ volatile("dsb sy" : : : "memory");
}

__attribute__((naked, section(".text.entry"))) void _start(void)
{
    __asm__ volatile("mov ip, sp\n bic sp, sp, #7\n push {ip, lr}\n"
                     "bl probe_main\n pop {ip, lr}\n mov sp, ip\n bx lr");
}
