/* Test the inherited scanout before chaining to the stock Aries zImage. */
#include "aries_display_mark.inc"
        .syntax unified
        .arm
        .section .text.aries_display_probe,"ax",%progbits
        .balign 4
        .if STOCK_ENTRY - KERNEL_LOAD != 4096
        .error "Stock entry must follow the 4 KiB prefix"
        .endif
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm

start:
        .rept 8
        mov     r0, r0                  @ Legacy ARM zImage header slots.
        .endr
        b       probe_entry
        .word   0x016f2818
        .word   0
        .word   ZIMAGE_TOTAL_SIZE

probe_entry:
        mrs     r3, cpsr
        and     r4, r3, #0x1f
        cmp     r4, #0x13               @ Linux SVC handoff.
        bne     chain_stock
        tst     r3, #0x200              @ Require little-endian data accesses.
        bne     chain_stock
        mrc     p15, 0, r3, c1, c0, 0
        tst     r3, #5                  @ Require MMU and D-cache off.
        bne     chain_stock
        adr     r3, start
        load32  r4, KERNEL_LOAD
        cmp     r3, r4
        bne     chain_stock
        load32  r3, TAGS_ADDRESS
        cmp     r2, r3
        bne     chain_stock
        ldmia   r2, {r3, r4}            @ Inspect ATAG_CORE without changing r2.
        load32  r5, 0x54410001
        cmp     r4, r5
        bne     chain_stock
        cmp     r3, #2                  @ Full or empty ATAG_CORE.
        cmpne   r3, #5
        bne     chain_stock

paint_marker:
        cpsid   if
        load32  r4, FB_MARK_ADDRESS
        mov     r10, #9                 @ White upper left and lower right.
        aries_display_mark

        @ Leave the marker visible briefly before Linux takes over. The loop is
        @ bounded, not calibrated; it needs no timer registers, stack, or MMIO.
        mov     r3, #0x10000000
hold_marker:
        subs    r3, r3, #1
        bne     hold_marker

chain_stock:
        adr     r3, start              @ Stay relative if the prefix address guard failed.
        add     r3, r3, #4096
        bx      r3                     @ r0-r2 still hold the stock boot arguments.

        .org    4096
