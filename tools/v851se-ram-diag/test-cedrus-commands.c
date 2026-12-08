// SPDX-License-Identifier: MIT
/* Host-only tests of the actual command implementation. */
#include <assert.h>
#include <setjmp.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#define O_RDONLY 0
static char out[1024];
static size_t used;
static unsigned forks, opens, waits, kills;
static int finish=1, status, eof;
static long offset;
static size_t read_size=256;
static const char *path;
static jmp_buf stopped;
static int c_streq(const char *a,const char *b) {return !strcmp(a,b);}
static void write_all(int fd,const char *b,size_t n) {
    assert(fd==1 && used+n<sizeof(out));
    memcpy(out+used,b,n); used+=n; out[used]=0;
}
static void write_text(int fd,const char *s) {write_all(fd,s,strlen(s));}
static size_t append_str(char *d,size_t p,size_t cap,const char *s) {
    size_t n=strlen(s); assert(p+n<cap); memcpy(d+p,s,n+1); return p+n;
}
static long syscall1(long n,long a) {assert(n==2 && !a); ++forks; return 42;}
static long syscall3(long n,long a,long b,long c) {
    if (n==37) {
        assert(a==(kills ? 42 : -42) && b==9 && !c); ++kills; return 0;
    }
    assert(n==19 && a==3 && b==offset && !c); return b;
}
static long syscall5(long n,long a,long b,long c,long d,long e) {
    assert(n==114 && (a==42 || (a==-1 && kills==2)) && c==1 && !d && !e);
    ++waits;
    if (!finish) return 0;
    *(int *)b=status; return 42;
}
static void sys_sleep_ms(unsigned ms) {
    assert(ms==100);
    if(kills==2) longjmp(stopped,1);
}
static long sys_open(const char *p,int f,int m) {
    assert(path && !strcmp(p,path) && !f && !m); ++opens; return 3;
}
static long sys_read(int fd,void *p,size_t n) {
    assert(fd==3 && n==read_size); if (eof) return 0;
    ((unsigned char *)p)[0]=0; ((unsigned char *)p)[1]=255; return 2;
}
static void sys_close(int fd) {assert(fd==3);}
#include "cedrus_diag_commands.h"
static void command(const char *s,const char *want) {
    used=0; out[0]=0; assert(cedrus_command(1,s)==1); assert(!strcmp(out,want));
}
int main(void) {
    assert(!cedrus_command(1,"ENCODE /dev/video0"));
    command("R C 0","ERR read\n");
    command("ENCODE","ENCODE_BEGIN\nENCODE_END unverified\n");
    command("ENCODE","ERR one_shot\n"); assert(forks==1);
    path="/capture.h264"; command("R C 0","DATA 00ff\n");
    path="/metrics.txt"; offset=256; command("R M 256","DATA 00ff\n");
    path="/trace.txt"; offset=65534; read_size=2; command("R T 65534","DATA 00ff\n");
    command("R T 65536","EOF\n");
    command("R T 65537","ERR read\n");
    command("R C 1048576","EOF\n");
    command("R C 1048577","ERR read\n");
    command("R T 9999999999999999","ERR read\n");
    command("R X 0","ERR read\n");
    command("R C 0 /dev/mtd","ERR read\n"); assert(opens==3);
    cedrus_started=cedrus_done=0; status=256;
    command("ENCODE","ENCODE_BEGIN\nENCODE_END failed_no_retry\n");
    cedrus_started=cedrus_done=0; status=9;
    command("ENCODE","ENCODE_BEGIN\nENCODE_END failed_no_retry\n");
    cedrus_started=cedrus_done=0; finish=0; waits=0; used=0;
    if(!setjmp(stopped)) {
        cedrus_command(1,"ENCODE");
        assert(0 && "timeout must never return");
    }
    assert(!strcmp(out,"ENCODE_BEGIN\nENCODE_END recovery_required\n"));
    assert(waits==201 && kills==2 && !cedrus_done);
    puts("PASS: one shot, exit status, bounded retrieval, timeout kill and fail-stop");
    return 0;
}
