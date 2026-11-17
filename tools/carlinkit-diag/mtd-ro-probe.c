/*
 * V851SE read-only SPI-NAND MTD geometry and badblock diagnostic.
 *
 * Deliberately restricted to /dev/mtd[0-3]ro and O_RDONLY.
 * NO flash erase/write/OTP/OOB/raw-mode ioctls. OOB is deliberately
 * disabled after vendor-driver EINVAL, segmentation fault and timeouts.
 * Copyright (c) 2026. SPDX-License-Identifier: MIT
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <mtd/mtd-abi.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

static const uint32_t part_size[4] = {
    0x00100000u, 0x00300000u, 0x00100000u, 0x07b00000u
};
static void usage(const char *name) {
    fprintf(stderr,
       "Usage: %s --info /dev/mtdNro\n"
       "       %s --badblocks /dev/mtdNro\n"
       "       %s --selftest\n"
       "N=0..3. Only MTD metadata and badblock checks are enabled.\n",
       name, name, name);
}
static int partition_no(const char *path) {
    for (int i = 0; i != 4; ++i) {
        char expected[32];
        snprintf(expected, sizeof(expected), "/dev/mtd%dro", i);
        if (!strcmp(path, expected)) return i;
    }
    return -1;
}
static int check_info(struct mtd_info_user *i, int part) {
    if (i->size != part_size[part] ||
        i->erasesize != 262144u ||
        i->writesize != 4096u || i->oobsize != 128u) {
        fprintf(stderr,
         "REFUSED: unexpected NAND geometry/partition size: "
         "size=%"PRIu32" erase=%"PRIu32" page=%"PRIu32" oob=%"PRIu32"\n",
         i->size, i->erasesize, i->writesize, i->oobsize);
        return -1;
    }
    if (i->type != MTD_NANDFLASH && i->type != MTD_MLCNANDFLASH) {
        fprintf(stderr, "REFUSED: not NAND flash (type=%u)\n",i->type);
        return -1;
    }
    return 0;
}
static int do_info(int fd, const struct mtd_info_user *m, int part) {
    struct mtd_ecc_stats ecc={0};
    printf("partition=mtd%d size=%"PRIu32" type=%u flags=0x%"PRIx32"\n",
            part, m->size, m->type, m->flags);
    printf("pagesize=%"PRIu32" oobsize=%"PRIu32" eraseblock=%"PRIu32" blocks=%"PRIu32"\n",
        m->writesize,m->oobsize,m->erasesize,m->size/m->erasesize);
    if (ioctl(fd, ECCGETSTATS, &ecc)) {
        printf("ECCGETSTATS=unavailable errno=%d\n",errno);
    } else {
        printf("ecc_corrected=%"PRIu32" ecc_failed=%"PRIu32
            " badblocks=%"PRIu32" bbtblocks=%"PRIu32"\n",
            ecc.corrected,ecc.failed,ecc.badblocks,ecc.bbtblocks);
    }
    return 0;
}
static int do_badblocks(int fd, const struct mtd_info_user *m) {
    uint32_t bad=0, checked=0, unsupported=0;
    for (uint32_t i=0; i<m->size/m->erasesize; ++i) {
        int64_t off = (int64_t)i*m->erasesize;
        int ret=ioctl(fd, MEMGETBADBLOCK, &off);
        if (ret < 0) {
            printf("MEMGETBADBLOCK=error block=%"PRIu32" errno=%d\n",i,errno);
            unsupported++;
            break;
        }
        checked++;
        if (ret > 0) {
            printf("badblock=%"PRIu32" offset=%"PRIu64"\n",i,(uint64_t)off);
            bad++;
        }
    }
    printf("blocks_checked=%"PRIu32" bad=%"PRIu32" errors=%"PRIu32"\n",checked,bad,unsupported);
    return unsupported ? 2:0;
}
int main(int argc,char **argv) {
    if(argc==2 && !strcmp(argv[1],"--selftest")) {
        struct mtd_info_user m={0};
        m.size=part_size[3];m.erasesize=262144;m.writesize=4096;
        m.oobsize=128;m.type=MTD_NANDFLASH;
        if(partition_no("/dev/mtd3ro")!=3 ||
           partition_no("/dev/mtd3")!=-1 ||
           partition_no("/dev/mtd4ro")!=-1 ||
           check_info(&m,3)!=0) return 1;
        fprintf(stdout,"read-only MTD probe self-test PASS\n");
        return 0;
    }
    if (argc!=3 || (strcmp(argv[1],"--info") && strcmp(argv[1],"--badblocks"))) {
        usage(argv[0]); return 2;
    }
    int part=partition_no(argv[2]);
    if(part<0) {fprintf(stderr,"REFUSED: only /dev/mtd[0-3]ro supported\n");return 2;}
    int fd=open(argv[2],O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if(fd<0){perror("read-only open");return 2;}
    struct mtd_info_user m={0};
    if(ioctl(fd,MEMGETINFO,&m)) {perror("MEMGETINFO");close(fd);return 2;}
    if(check_info(&m,part)){close(fd);return 2;}
    int rc=2;
    if(!strcmp(argv[1],"--info")) rc=do_info(fd,&m,part);
    else if(!strcmp(argv[1],"--badblocks")) rc=do_badblocks(fd,&m);
    else usage(argv[0]);
    close(fd);
    return rc;
}
