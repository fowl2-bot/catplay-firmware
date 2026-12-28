/* SPDX-License-Identifier: GPL-2.0+ */
/*
 * Flat ARM payload for V851SE BootROM FEL exec at 0x28000.
 * Keep the caller's stack, LR, r4-r11, and CPU control state intact
 * in the default variant. There is no SPL or DRAM setup here.
 */
.syntax unified
.arch armv7-a
.arm
.text
.global probe_entry
.type probe_entry, %function

probe_entry:
	ldr	r0, =0x0709010c		@ RTC GP3
	ldr	r1, =0x43504635		@ CPF5
	movw	r2, #1000

check_rtc:
	str	r1, [r0]
	dsb	sy
	isb	sy
	ldr	r3, [r0]
	cmp	r3, r1
	beq	arm_wdt
	subs	r2, r2, #1
	bne	check_rtc
	bx	lr			@ GP3 failed: leave WDT untouched

arm_wdt:
	ldr	r0, =0x020500a0
	movw	r2, #0
	movt	r2, #0x16aa
	ldr	r1, [r0, #0x14]
	bic	r1, r1, #3
	orr	r1, r1, r2
	orr	r1, r1, #1
	dmb	sy
	str	r1, [r0, #0x14]		@ WDT_CFG: system reset

	ldr	r1, [r0, #0x18]
	bic	r1, r1, #0xf0
	orr	r1, r1, r2
	orr	r1, r1, #0x61
	dmb	sy
	str	r1, [r0, #0x18]		@ WDT_MODE: six seconds, enable

	movw	r1, #0x14af
	dmb	sy
	str	r1, [r0, #0x10]		@ WDT_CTRL: reload
	dsb	sy

#ifdef PROBE_ENTRY_0X20
	/* Fresh ROM entry from the ROM's own execution environment. */
	mov	r0, #0
	mcr	p15, 0, r0, c12, c0, 0	@ VBAR = 0
	isb	sy
	mov	r0, #0x20
	bx	r0
#else
	bx	lr			@ Resume the current FEL command handler
#endif
.size probe_entry, .-probe_entry
.ltorg
