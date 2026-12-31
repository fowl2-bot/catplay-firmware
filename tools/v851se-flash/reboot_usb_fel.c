static const char mode[] = "usb";
void _start(void) {
    register long r7 asm("r7") = 88; /* __NR_reboot */
    register long r0 asm("r0") = 0xfee1dead;
    register long r1 asm("r1") = 672274793;
    register long r2 asm("r2") = 0xa1b2c3d4; /* LINUX_REBOOT_CMD_RESTART2 */
    register long r3 asm("r3") = (long)mode;
    asm volatile("svc #0" : : "r"(r0), "r"(r1), "r"(r2), "r"(r3), "r"(r7) : "memory");
    register long e7 asm("r7") = 1; /* __NR_exit */
    register long e0 asm("r0") = 1;
    asm volatile("svc #0" : : "r"(e0), "r"(e7));
    for (;;) {}
}
