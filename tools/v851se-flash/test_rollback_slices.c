/* Runs the 12 persist slices of rollback.sh through the real MTD tool on the mock
 * flash. argv: bad blocks (mtd5-local). stdin: 12 lines of persist_slice output.
 * Driven by test_rollback_slices.sh. */
#define main tool_tests_main
#include "../v851se-nand-bringup/target-mtd-tool/test_v851se_mtd_ubi_tool.c"
#undef main

#define PERSIST_BASE 0x02500000u
#define PERSIST_BYTES 95420416u

static uint8_t image_byte(uint32_t i)
{
    return (uint8_t)(i * 7u + i / MOCK_BLOCK_BYTES);
}

int main(int argc, char **argv)
{
    setup();
    mock_reset();
    part_set(5, "persist", PERSIST_BASE, PERSIST_BYTES, 1, 1, MOCK_BLOCK_BYTES,
             MOCK_PAGE_BYTES);
    sysfs_sync_part(5);
    for (int i = 1; i < argc; i++)
        g_bad[PERSIST_BASE / MOCK_BLOCK_BYTES + (uint32_t)atoi(argv[i])] = 1;

    FILE *lines = fdopen(dup(0), "r");
    unsigned off, len, start, blocks, written, bad;
    int slices = 0;
    while (lines && fscanf(lines, "%u %u %u %u %u %u", &off, &len, &start,
                           &blocks, &written, &bad) == 6) {
        FILE *f = fopen(g_dir_slice, "wb");
        CHECK(f != NULL);
        if (!f)
            break;
        for (uint32_t i = 0; i < len; i++)
            fputc(image_byte(off + i), f);
        fclose(f);
        int fd = open(g_dir_slice, O_RDONLY);
        CHECK(fd >= 0 && dup2(fd, 0) == 0);
        if (fd > 0)
            close(fd);

        char off_s[16], len_s[16], want_written[40], want_bad[40];
        snprintf(off_s, sizeof off_s, "%u", off);
        snprintf(len_s, sizeof len_s, "%u", len);
        snprintf(want_written, sizeof want_written, "\"blocks_written\":%u,", written);
        snprintf(want_bad, sizeof want_bad, "\"bad_skipped\":%u,", bad);
        const char *const args[] = {
            "--write-mtd", "--dev", "/dev/mtd5", "--expect-name", "persist",
            "--expect-size", "95420416", "--mode", "preserve", "--input", "-",
            "--input-offset", off_s, "--input-size", len_s, NULL
        };
        g_out_len = 0;
        memset(g_out, 0, sizeof g_out);
        CHECK(run_tool(args) == EXIT_OK);
        if (!out_contains(want_written) || !out_contains(want_bad))
            printf("slice %d: want %s %s got %s", slices, want_written, want_bad, g_out);
        CHECK(out_contains(want_written));
        CHECK(out_contains(want_bad));
        slices++;
    }
    CHECK(slices == 12);

    /* every good block holds its own image bytes; bad blocks stay untouched */
    uint32_t wrong = 0;
    for (uint32_t i = 0; i < PERSIST_BYTES; i++) {
        uint8_t want = g_bad[(PERSIST_BASE + i) / MOCK_BLOCK_BYTES] ? 0xFF : image_byte(i);
        if (g_flash[PERSIST_BASE + i] != want)
            wrong++;
    }
    CHECK(wrong == 0);
    CHECK(g_sacred_hit == 0);
    if (lines)
        fclose(lines);
    teardown();
    if (g_fail) {
        printf("FAILED: %d of %d checks\n", g_fail, g_checks);
        return 1;
    }
    return 0;
}
