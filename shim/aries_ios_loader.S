/* Diagnostic only: execute the iOS A32 entry and return to stock Android. */
        .syntax unified
        .arm
        .section .text.aries_ios_loader,"ax",%progbits
        .balign 4
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm
start:
        .rept 8
        mov     r0, r0
        .endr
        b       probe_entry
        .word   0x016f2818
        .word   0
        .word   ZIMAGE_TOTAL_SIZE

probe_entry:
        cpsid   if
        mrs     r4, cpsr
        and     r4, r4, #0x1f
        cmp     r4, #0x13               @ Require the Linux SVC handoff.
        bne     chain_stock
        mrc     p15, 0, r11, c1, c0, 0
        tst     r11, #5                 @ Require both MMU and D-cache disabled.
        bne     chain_stock
        load32  r4, TAGS_ADDRESS
        cmp     r2, r4
        bne     chain_stock

        mov     r5, r2
        add     r6, r5, #4096
        ldr     r4, [r5, #4]
        load32  r7, 0x54410001          @ ATAG_CORE must be first.
        cmp     r4, r7
        bne     chain_stock
        load32  r7, 0x54410009          @ ATAG_CMDLINE.
find_atag:
        sub     r4, r6, r5
        cmp     r4, #8
        blo     chain_stock
        ldr     r8, [r5]
        cmp     r8, #2
        blo     chain_stock
        cmp     r8, r4, lsr #2
        bhi     chain_stock
        ldr     r4, [r5, #4]
        cmp     r4, #0                  @ ATAG_NONE ends the list.
        beq     chain_stock
        mov     r9, r5
        add     r5, r5, r8, lsl #2
        cmp     r4, r7
        bne     find_atag

        add     r9, r9, #8
        mov     r8, r9
        sub     r6, r5, #14             @ Require a terminator after the 13-byte token.
        adr     r7, source_token
        mov     r10, #0
find_token:
        cmp     r9, r6
        bhi     token_scan_done
        ldrb    r4, [r9]
        cmp     r4, #0
        beq     token_scan_done
        cmp     r9, r8
        beq     compare_token
        ldrb    r4, [r9, #-1]
        cmp     r4, #32
        bne     next_token
compare_token:
        mov     r12, #0
compare_byte:
        ldrb    r4, [r9, r12]
        ldrb    r5, [r7, r12]
        cmp     r4, r5
        bne     next_token
        add     r12, r12, #1
        cmp     r12, #13
        bne     compare_byte
        ldrb    r4, [r9, #13]
        cmp     r4, #32
        cmpne   r4, #0
        bne     next_token
        cmp     r10, #0
        bne     chain_stock
        mov     r10, r9
next_token:
        add     r9, r9, #1
        b       find_token
token_scan_done:
        cmp     r10, #0
        beq     chain_stock

        adr     r4, start
        load32  r5, PHYS_BASE
        mov     r6, #1024
copy_shim:
        ldr     r7, [r4], #4
        str     r7, [r5], #4
        subs    r6, r6, #1
        bne     copy_shim
        sub     r5, r5, #4096
        add     r5, r5, #STATE_OFFSET
        stmia   r5!, {r0-r2}
        str     r10, [r5, #16]          @ ATAG marker destination saved at state+28.
        mrc     p15, 0, r7, c2, c0, 0  @ TTBR0
        mrc     p15, 0, r8, c2, c0, 1  @ TTBR1
        mrc     p15, 0, r9, c2, c0, 2  @ TTBCR
        mrc     p15, 0, r10, c1, c0, 0 @ Stock SCTLR for the Android fallback.
        stmia   r5, {r7-r10}

        load32  r4, PAYLOAD_ADDRESS
        load32  r5, PHYS_BASE + 4096
        load32  r6, KERNEL_WORD_COUNT
copy_kernel:
        ldr     r7, [r4], #4
        str     r7, [r5], #4
        subs    r6, r6, #1
        bne     copy_kernel
        dsb     sy
        mcr     p15, 0, r0, c7, c5, 0
        mcr     p15, 0, r0, c7, c5, 6
        isb     sy
        load32  r0, PHYS_BASE + BOOT_ARGS_OFFSET
        mov     r1, #0
        mov     r2, #0
        load32  r4, IOS_ENTRY_PHYS
        bx      r4

chain_stock:
        load32  r4, STOCK_ENTRY
        bx      r4
source_token:
        .ascii  "user_debug=31"
        .balign 4

        .org TABLES_CALLBACK_OFFSET
tables_checkpoint:
        @ The patched XNU branch arrives here after writing the initial tables,
        @ before cache maintenance, Apple CPU setup, or enabling the MMU.
        adr     r4, marker_checkpoint
        adr     lr, after_checkpoint_marker
        b       write_marker
after_checkpoint_marker:
        load32  r5, TABLE_BASE
        add     r4, r5, #0x1000
        ldr     r6, [r4, #0xffc]        @ VA 0x7ff00000 stays unmapped.
        cmp     r6, #0
        bne     fail_e01
        add     r5, r5, #0x2000
        ldr     r6, [r5]
        load32  r7, PHYS_BASE + 0x10402
        cmp     r6, r7
        bne     fail_e02
        ldr     r6, [r5, #((MEM_SIZE >> 18) - 4)]
        load32  r7, PHYS_BASE + MEM_SIZE - 0x100000 + 0x10402
        cmp     r6, r7
        bne     fail_e03
        ldr     r6, [r5, #((PHYS_BASE - VIRT_BASE) >> 18)]
        load32  r7, PHYS_BASE + 0x10402
        cmp     r6, r7
        bne     fail_e04
        add     r5, r5, #0x1000
        ldr     r6, [r5, #0xffc]
        load32  r7, TABLE_BASE + 0x9001
        cmp     r6, r7
        bne     fail_e05
        load32  r5, TABLE_BASE + HIGH_VECTOR_PTE_OFFSET
        ldr     r6, [r5]
        load32  r7, PHYS_BASE + 0x4412
        cmp     r6, r7
        bne     fail_e06
        adr     r4, marker_pass
        adr     lr, restore_stock
        b       write_marker
fail_e01:
        adr     r4, marker_e01
        b       fail_report
fail_e02:
        adr     r4, marker_e02
        b       fail_report
fail_e03:
        adr     r4, marker_e03
        b       fail_report
fail_e04:
        adr     r4, marker_e04
        b       fail_report
fail_e05:
        adr     r4, marker_e05
        b       fail_report
fail_e06:
        adr     r4, marker_e06
fail_report:
        adr     lr, restore_stock
        b       write_marker
write_marker:
        load32  r5, PHYS_BASE + STATE_OFFSET + 28
        ldr     r5, [r5]
        mov     r6, #13
write_marker_loop:
        ldrb    r7, [r4], #1
        strb    r7, [r5], #1
        subs    r6, r6, #1
        bne     write_marker_loop
        bx      lr
restore_stock:
        load32  r5, PHYS_BASE + STATE_OFFSET
        ldmia   r5!, {r0-r2}
        ldmia   r5, {r7-r10}
        dsb     sy
        mcr     p15, 0, r9, c2, c0, 2
        mcr     p15, 0, r7, c2, c0, 0
        mcr     p15, 0, r8, c2, c0, 1
        mcr     p15, 0, r10, c1, c0, 0
        mcr     p15, 0, r0, c8, c7, 0
        mcr     p15, 0, r0, c7, c5, 0
        mcr     p15, 0, r0, c7, c5, 6
        dsb     sy
        isb     sy
        b       chain_stock
probe_token:
marker_checkpoint:
        .ascii  "aries.xnu=cp0"
marker_e01:
        .ascii  "aries.xnu=e01"
marker_e02:
        .ascii  "aries.xnu=e02"
marker_e03:
        .ascii  "aries.xnu=e03"
marker_e04:
        .ascii  "aries.xnu=e04"
marker_e05:
        .ascii  "aries.xnu=e05"
marker_e06:
        .ascii  "aries.xnu=e06"
marker_pass:
        .ascii  "aries.xnu=pt1"

        .org STATE_OFFSET
        .space 36, 0
        .org BOOT_ARGS_OFFSET
        .word   0                       @ Unused revision/version in this test.
        .word   VIRT_BASE
        .word   PHYS_BASE
        .word   MEM_SIZE
        .word   TABLE_BASE
        .org 4096
