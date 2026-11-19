/* Host mock timer does not actually delay. */
#ifndef V851SE_SPINAND_HOST_DELAY
#define V851SE_SPINAND_HOST_DELAY
void udelay(unsigned long microseconds);
#endif
