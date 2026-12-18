/* SPDX-License-Identifier: MIT */
/* Emit the exact raw NV12 synthetic fixture used by x264-smoke.c. Host-only. */
#define _POSIX_C_SOURCE 200809L
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <unistd.h>
#include "fixture.h"

int main(int argc, char **argv)
{
    (void)argv;
    if (argc != 1 || isatty(STDOUT_FILENO)) {
        fprintf(stderr, "usage: fixture-dump > fixture.nv12\n");
        return 2;
    }
    if (signal(SIGPIPE, SIG_IGN) == SIG_ERR) return 1;
    static uint8_t y[FIXTURE_W * FIXTURE_H];
    static uint8_t uv[FIXTURE_W * (FIXTURE_H / 2)];
    for (unsigned f = 0; f < FIXTURE_FRAMES; ++f) {
        fixture_fill_nv12(y, FIXTURE_W, uv, FIXTURE_W, f);
        if (fwrite(y, 1, sizeof(y), stdout) != sizeof(y) ||
            fwrite(uv, 1, sizeof(uv), stdout) != sizeof(uv))
            return 1;
    }
    if (fflush(stdout)) return 1;
    return 0;
}
