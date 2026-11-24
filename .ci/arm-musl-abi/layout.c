#include <sys/stat.h>
#include <sys/time.h>
#include <time.h>
#include <poll.h>
#include <netinet/in.h>
#include <stddef.h>
#include <stdint.h>
#include "time32.h"
__attribute__((section(".abi217"),used)) const uint32_t abi_layout[] = {offsetof(struct stat,st_atim),_Alignof(struct stat),offsetof(struct stat,st_dev),offsetof(struct stat,st_ino),offsetof(struct stat,st_mode),offsetof(struct stat,st_nlink),offsetof(struct stat,st_uid),offsetof(struct stat,st_gid),offsetof(struct stat,st_size),offsetof(struct stat,__st_mtim32.tv_sec),offsetof(struct stat,__st_mtim32.tv_nsec),sizeof(time32_t),sizeof(struct timespec32),_Alignof(struct timespec32),offsetof(struct timespec32,tv_sec),offsetof(struct timespec32,tv_nsec),sizeof(struct timeval32),offsetof(struct timeval32,tv_usec),sizeof(struct pollfd),sizeof(struct sockaddr_in),sizeof(off_t)};
