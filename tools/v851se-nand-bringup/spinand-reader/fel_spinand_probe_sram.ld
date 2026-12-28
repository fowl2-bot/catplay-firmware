ENTRY(_start)
SECTIONS
{
    . = 0x00028000;
    .text : { KEEP(*(.text.entry)) *(.text .text.*) *(.rodata .rodata.*) }
    ASSERT(_start == 0x28000, "SRAM entry must be at the payload base")
    ASSERT(. <= 0x28800, "SRAM payload would overlap its result")
    .data : { *(.data .data.*) *(.got .got.*) *(.bss .bss.*) *(COMMON) }
    ASSERT(SIZEOF(.data) == 0, "SRAM payload must not require writable globals")
    /DISCARD/ : { *(.ARM.exidx* .ARM.extab* .comment .note* .eh_frame*) }
}
