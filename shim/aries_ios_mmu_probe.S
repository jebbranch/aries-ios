/* Diagnostic: execute the XNU MMU transition, then return to stock Android. */
#ifdef FB_MARK_ADDRESS
#include "aries_display_mark.inc"
#endif
        .syntax unified
        .arm
        .section .text.aries_ios_loader,"ax",%progbits
        .balign 4
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm
#ifdef FB_MARK_ADDRESS
        .macro show_display pattern
        mov     r10, #\pattern
        adr     lr, 1f                  @ Local A32 call without an ELF R_ARM_CALL relocation.
        b       .Ldisplay_marker
1:
        .endm
        .macro show_display_result
        mov     r10, #15                @ Classify the generated ATAG status in the helper.
        adr     lr, 1f
        b       .Ldisplay_marker
1:
        .endm
#endif
start:
        .rept 8
        mov     r0, r0
        .endr
        b       probe_entry
        .word   0x016f2818
        .word   0
        .word   ZIMAGE_TOTAL_SIZE

probe_entry:
        mrs     r12, cpsr
        mov     r11, sp                @ Restore the original physical Linux stack.
        cpsid   if
        and     r4, r12, #0x1f
        cmp     r4, #0x13               @ Require the Linux SVC handoff.
        bne     chain_stock
        mrc     p15, 0, r4, c1, c0, 0
        tst     r4, #5                  @ Require MMU and D-cache disabled.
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
        cmp     r4, #0                  @ ATAG_NONE ends the bounded list.
        beq     chain_stock
        mov     r9, r5
        add     r5, r5, r8, lsl #2
        cmp     r4, r7
        bne     find_atag

        add     r9, r9, #8
        mov     r8, r9
        sub     r6, r5, #14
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
        mov     r3, #0
compare_byte:
        ldrb    r4, [r9, r3]
        ldrb    r5, [r7, r3]
        cmp     r4, r5
        bne     next_token
        add     r3, r3, #1
        cmp     r3, #13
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
        str     r10, [r5, #16]          @ State +0x1c: original ATAG marker PA.
        mrc     p15, 0, r7, c2, c0, 0
        mrc     p15, 0, r8, c2, c0, 1
        mrc     p15, 0, r9, c2, c0, 2
        mrc     p15, 0, r10, c1, c0, 0
        stmia   r5!, {r7-r10}           @ TTBR0, TTBR1, TTBCR, SCTLR.
        orr     r12, r12, #0xc0         @ Return to Linux with IRQ/FIQ still masked.
        str     r12, [r5, #4]           @ State +0x20: original CPSR.
        mrc     p15, 0, r7, c3, c0, 0
        str     r7, [r5, #8]            @ DACR.
        mrc     p15, 0, r7, c10, c2, 0
        str     r7, [r5, #12]           @ PRRR.
        mrc     p15, 0, r7, c10, c2, 1
        str     r7, [r5, #16]           @ NMRR.
        mrc     p15, 0, r7, c13, c0, 3
        str     r7, [r5, #20]           @ TPIDRURO.
        mrc     p15, 0, r7, c1, c0, 2
        str     r7, [r5, #24]           @ CPACR (not modified at MMU checkpoint).
        str     r11, [r5, #28]          @ Original SVC stack pointer at state +0x38.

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
#ifdef FB_MARK_ADDRESS
        mov     r12, lr                 @ The XNU entry uses the incoming LR.
        show_display 9                  @ Checker: ready to enter XNU.
        mov     lr, r12
#endif
        load32  r0, PHYS_BASE + BOOT_ARGS_OFFSET
        mov     r1, #0
        mov     r2, #0
        load32  r4, IOS_ENTRY_PHYS
        bx      r4

#ifndef FB_MARK_ADDRESS
chain_stock:
        load32  r4, STOCK_ENTRY
        bx      r4
#endif
source_token:
        .ascii  "user_debug=31"
        .balign 4

        .org PRE_CALLBACK_OFFSET
pre_mmu_checkpoint:
        @ Save the live XNU argument and register set before returning to it.
        load32  r3, PHYS_BASE + STATE_OFFSET + 0x40
        stmia   r3!, {r0-r2}
        stmia   r3, {r4-r12, lr}
        load32  r4, PHYS_BASE + MARKER_OFFSET
        b       write_pre_marker
pre_marker_return:
#ifdef FB_MARK_ADDRESS
        show_display 3                  @ Horizontal: initial-table callback ran.
#endif
        load32  r3, PHYS_BASE + STATE_OFFSET + 0x40
        ldmia   r3!, {r0-r2}
        ldmia   r3, {r4-r12, lr}
        load32  r3, XNU_CONTINUE_PHYS  @ Already a physical address (includes PHYS_BASE).
        bx      r3
write_pre_marker:
        load32  r5, PHYS_BASE + STATE_OFFSET + 28
        ldr     r5, [r5]
        mov     r6, #13
write_pre_marker_loop:
        ldrb    r7, [r4], #1
        strb    r7, [r5], #1
        subs    r6, r6, #1
        bne     write_pre_marker_loop
        b       pre_marker_return

        .org MMU_CALLBACK_OFFSET
mmu_checkpoint:
        @ This callback is entered only after M=1,C=1 and the ISB at 0x74b0.
        @ All table loads use the kernel VA alias for physical topOfKernelData.
        load32  r5, TABLE_VA
        add     r4, r5, #0x2000
        ldr     r6, [r4]
        load32  r7, PHYS_BASE + 0x10402
        cmp     r6, r7
        bne     fail_m01
        ldr     r6, [r4, #0xbc]
        load32  r7, PHYS_BASE + MEM_SIZE - 0x100000 + 0x10402
        cmp     r6, r7
        bne     fail_m02
        ldr     r6, [r4, #0x100]
        load32  r7, PHYS_BASE + 0x10402
        cmp     r6, r7                  @ Identity slot maps the same 0x840 section.
        bne     fail_m03
        add     r4, r5, #0x3000
        ldr     r6, [r4, #0xffc]
        load32  r7, TABLE_BASE + 0x9001
        cmp     r6, r7
        bne     fail_m04
        load32  r4, TABLE_VA + HIGH_VECTOR_PTE_OFFSET
        ldr     r6, [r4]
        load32  r7, PHYS_BASE + 0x4412
        cmp     r6, r7
        bne     fail_m05
        load32  r12, PHYS_BASE + MARKER_OFFSET + 0x4e
        b       enter_identity_exit
fail_m01:
        load32  r12, PHYS_BASE + MARKER_OFFSET + 0x0d
        b       enter_identity_exit
fail_m02:
        load32  r12, PHYS_BASE + MARKER_OFFSET + 0x1a
        b       enter_identity_exit
fail_m03:
        load32  r12, PHYS_BASE + MARKER_OFFSET + 0x27
        b       enter_identity_exit
fail_m04:
        load32  r12, PHYS_BASE + MARKER_OFFSET + 0x34
        b       enter_identity_exit
fail_m05:
        load32  r12, PHYS_BASE + MARKER_OFFSET + 0x41
enter_identity_exit:
        load32  r5, PHYS_BASE + MMU_EXIT_OFFSET
        bx      r5                     @ Continue at the identity alias while M is still set.

        .org MMU_EXIT_OFFSET
identity_exit:
        load32  r5, PHYS_BASE + STATE_OFFSET + 0x18
        ldr     r6, [r5]                @ Original SCTLR, with M=C=0.
        mcr     p15, 0, r6, c1, c0, 0
        dsb     sy
        isb     sy
        load32  r5, PHYS_BASE + STATE_OFFSET
        ldr     r6, [r5, #0x14]
        mcr     p15, 0, r6, c2, c0, 2  @ Restore TTBCR after MMU is off.
        ldr     r6, [r5, #0x0c]
        mcr     p15, 0, r6, c2, c0, 0
        ldr     r6, [r5, #0x10]
        mcr     p15, 0, r6, c2, c0, 1
        ldr     r6, [r5, #0x24]
        mcr     p15, 0, r6, c3, c0, 0
        ldr     r6, [r5, #0x28]
        mcr     p15, 0, r6, c10, c2, 0
        ldr     r6, [r5, #0x2c]
        mcr     p15, 0, r6, c10, c2, 1
        ldr     r6, [r5, #0x30]
        mcr     p15, 0, r6, c13, c0, 3
        mov     r6, #0
        mcr     p15, 0, r6, c8, c7, 0
        mcr     p15, 0, r6, c7, c5, 0
        mcr     p15, 0, r6, c7, c5, 6
        dsb     sy
        isb     sy
        ldr     r5, [r5, #0x1c]        @ Original ATAG token PA.
        mov     r6, #13
write_final_marker:
        ldrb    r7, [r12], #1
        strb    r7, [r5], #1
        subs    r6, r6, #1
        bne     write_final_marker
#ifdef FB_MARK_ADDRESS
        show_display_result             @ Distinct pattern for mm1 or m01-m05.
        mov     r3, #0x10000000         @ Bounded hold; give the panel time to refresh.
hold_display:
        subs    r3, r3, #1
        bne     hold_display
#endif
        load32  r5, PHYS_BASE + STATE_OFFSET
        ldmia   r5!, {r0-r2}
        ldr     sp, [r5, #0x2c]        @ Restore SP changed by the XNU trampoline.
        ldr     r6, [r5, #0x14]        @ State +0x20: original CPSR.
        msr     cpsr_cxsf, r6
        load32  r4, STOCK_ENTRY
        bx      r4

        .org MARKER_OFFSET
marker_pre:
        .ascii  "aries.xnu=pre"
marker_m01:
        .ascii  "aries.xnu=m01"
marker_m02:
        .ascii  "aries.xnu=m02"
marker_m03:
        .ascii  "aries.xnu=m03"
marker_m04:
        .ascii  "aries.xnu=m04"
marker_m05:
        .ascii  "aries.xnu=m05"
marker_mmu:
        .ascii  "aries.xnu=mm1"

        .org STATE_OFFSET
        .space 0x80, 0
        .org BOOT_ARGS_OFFSET
        .word   0
        .word   VIRT_BASE
        .word   PHYS_BASE
        .word   MEM_SIZE
        .word   TABLE_BASE
#ifdef FB_MARK_ADDRESS
        .org    0x900
.Ldisplay_marker:
        mrs     r4, cpsr
        tst     r4, #0x200              @ Require little endian for framebuffer stores.
        bxne    lr
        mrc     p15, 0, r4, c1, c0, 0
        tst     r4, #5                  @ Never touch the physical framebuffer with M/C set.
        bxne    lr
        cmp     r10, #15
        bne     .Ldisplay_draw
        mov     r10, #0
        load32  r4, PHYS_BASE + 0x71A
        cmp     r12, r4
        moveq   r10, #1
        load32  r4, PHYS_BASE + 0x727
        cmp     r12, r4
        moveq   r10, #2
        load32  r4, PHYS_BASE + 0x734
        cmp     r12, r4
        moveq   r10, #4
        load32  r4, PHYS_BASE + 0x741
        cmp     r12, r4
        moveq   r10, #8
        load32  r4, PHYS_BASE + 0x74E
        cmp     r12, r4
        moveq   r10, #6
        load32  r4, PHYS_BASE + 0x75B
        cmp     r12, r4
        moveq   r10, #5
.Ldisplay_draw:
        load32  r4, FB_MARK_ADDRESS
        aries_display_mark
        bx      lr
        .org    0xA00
chain_stock:
        load32  r4, STOCK_ENTRY
        bx      r4
#endif
        .org 4096
