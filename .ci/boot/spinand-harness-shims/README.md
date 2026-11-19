Minimal host-only C compatibility shim for compiling **the pinned upstream**
`drivers/mtd/nand/spi/spl.c` as an ordinary native C object. Not a replacement
NAND reader, does not include any private images or stock firmware; fake SPI-NAND
commands and memory cells are supplied by the sibling test C file. The `gcc`
runner requires `V851SE_UBOOT_TREE` and a host compiler.
