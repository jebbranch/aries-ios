/* Diagnostic: execute the XNU MMU transition, then return to stock Android. */
#ifdef FB_MARK_ADDRESS
#include "aries_display_mark.inc"
#endif
#ifdef XNU_EXCEPTION_REPORT
#define CONSOLE_FB_SLOT0 0x400
#define CONSOLE_FB_SLOT1 0x404
#define CONSOLE_FB_SLOT2 0x408
#else
#define CONSOLE_FB_SLOT0 0x144
#define CONSOLE_FB_SLOT1 0x148
#define CONSOLE_FB_SLOT2 0x14c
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
#ifdef XNU_ARM_INIT
        b       .Ldiscard_input
.Ldiscard_return:
#endif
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
#ifdef XNU_CONSOLE
        @ The table is complete here, while SCTLR.M/C are still clear. Add
        @ only the five display sections whose L1 entries were proved empty.
        adr     lr, .Lconsole_map_return
        b       console_map
.Lconsole_map_return:
        cmp     r0, #0
        beq     console_map_failed_pre
#endif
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
#ifdef XNU_CONSOLE
console_map_failed_pre:
        load32  r12, PHYS_BASE + MARKER_OFFSET + 7 * 13
        b       enter_identity_exit    @ Restore pre-XNU Linux state before chaining.
#endif

#ifdef XNU_GENERIC_TIMER_PROBE
        @ This diagnostic occupies an otherwise zero gap in the loader, not
        @ boot_args or the XNU payload. It never continues into arm_init.
        .org    0x340
        .macro timer_probe_snapshot
        mrs     r3, cpsr
        load32  r8, 0x902a2980
        str     r3, [r8, #44]          @ Snapshot immediately before each read/UDF.
        .endm
generic_timer_probe:
        cpsid   aif
        load32  r0, 0x434e5431         @ CNT1 sentinel if CNTFRQ itself is undefined.
        mov     r1, #0
        mov     r2, #0
        timer_probe_snapshot
        mrc     p15, 0, r0, c14, c0, 0 @ CNTFRQ: firmware metadata, not calibration.
        isb
        timer_probe_snapshot
        mrrc    p15, 0, r4, r5, c14    @ First CNTPCT sample, low/high.
        load32  r3, 0x10000
.Ltimer_probe_delay:
        subs    r3, r3, #1
        bne     .Ltimer_probe_delay     @ Fixed 65,536 iterations; never poll timer.
        isb
        timer_probe_snapshot
        mrrc    p15, 0, r6, r7, c14    @ Second CNTPCT sample, low/high.
        subs    r1, r6, r4
        sbc     r2, r7, r5             @ Unsigned modulo-2^64 elapsed count.
        timer_probe_snapshot
        udf     #0x5a                 @ Completion report: R0=freq, R2:R1=delta.
        b       .                     @ No XNU continuation if an emulator skips UDF.
#endif

#ifdef XNU_DGT_PROVIDER
        .org    0x340
dgt_console_map:
        ldr     r4, [r3, #0x80]
        cmp     r4, #0
        bne     .Lconsole_map_no
        load32  r4, 0x0201041e
        str     r4, [r3, #0x80]
        b       .Ldgt_console_map_return
#endif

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
#ifdef XNU_CONSOLE
        @ Confirm that the early physical writes survived the XNU table setup.
        load32  r4, TABLE_VA
        ldr     r6, [r4, #0x11c]
        load32  r7, CONSOLE_TABLE_DSI
        cmp     r6, r7
        bne     fail_map
        ldr     r6, [r4, #0x144]         @ MDP L1[0x051], independent of FB VA.
        load32  r7, CONSOLE_TABLE_MDP
        cmp     r6, r7
        bne     fail_map
        add     r4, r4, #0x2000
        ldr     r6, [r4, #CONSOLE_FB_SLOT0]
        load32  r7, CONSOLE_TABLE_FB0
        cmp     r6, r7
        bne     fail_map
        ldr     r6, [r4, #CONSOLE_FB_SLOT1]
        load32  r7, CONSOLE_TABLE_FB1
        cmp     r6, r7
        bne     fail_map
        ldr     r6, [r4, #CONSOLE_FB_SLOT2]
        load32  r7, CONSOLE_TABLE_FB2
        cmp     r6, r7
        bne     fail_map
#ifdef XNU_DGT_PROVIDER
        load32  r4, TABLE_VA
        ldr     r6, [r4, #0x80]
        load32  r7, 0x0201041e
        cmp     r6, r7
        bne     fail_map
        add     r4, r4, #0x2000
        ldr     r6, [r4, #0x4c]        @ L1[0x813], executable original linear RAM map.
        load32  r7, 0x85310402
        cmp     r6, r7
        bne     fail_map
#endif
#ifdef XNU_FIQ_SELF_TEST
        @ The standalone page must retain the original executable RAM section.
        load32  r4, TABLE_VA + 0x2000
        ldr     r6, [r4, #0x4c]
        load32  r7, 0x85310402
        cmp     r6, r7
        bne     fail_map
#endif
#ifdef XNU_EXCEPTION_REPORT
        @ Standalone handlers set their own SP on entry. Require high vectors,
        @ A32 exceptions, LE data and the pinned TEX-remap interpretation.
        mrc     p15, 0, r4, c1, c0, 0
#ifdef XNU_PRINTF_SCTLR_DIAGNOSTICS
        @ Preserve this existing post-MMU read; no new CP access or flags.
        @ r6/r7 are dead here and reloaded by the original PRRR checks.
        load32  r6, 0x902a20d4
        str     r4, [r6]
        load32  r7, 0x334c5443
        str     r7, [r6, #4]
#endif
        tst     r4, #0x42000000         @ TE | EE must both be clear.
        bne     fail_map
        tst     r4, #0x2000            @ V: high vectors.
        beq     fail_map
        tst     r4, #0x10000000        @ TRE: PRRR/NMRR are in use.
        beq     fail_map
        mrc     p15, 0, r6, c10, c2, 0
        load32  r7, 0x1f08022a
        cmp     r6, r7
        bne     fail_map
        mrc     p15, 0, r6, c10, c2, 1
        load32  r7, 0x01210121
        cmp     r6, r7
        bne     fail_map
        @ Private record/stack page occupies only the last 4 KiB of the known
        @ active framebuffer. Initialize its lock and optional pre-UDF CPSR.
        load32  r4, 0x902a2980
        mov     r6, #0
        str     r6, [r4]
        str     r6, [r4, #44]
#endif
        push    {r3, lr}               @ Keep XNU's arm_init target across the local call.
        adr     lr, .Lconsole_boot_return
        b       console_boot
.Lconsole_boot_return:
        pop     {r3, lr}
#ifdef XNU_FIQ_SELF_TEST
        load32  r12, 0x813f4200
        bx      r12
#endif
#ifdef XNU_GENERIC_TIMER_PROBE
        b       generic_timer_probe
#endif
#ifdef XNU_EXCEPTION_SELF_TEST
        @ Snapshot the actual CPSR: the non-secure F mask may be write-limited.
        cpsid   aif
        mov     r3, #0
        msr     cpsr_fs, r3
        cmp     r3, #1
#if XNU_EXCEPTION_REGISTERS
        @ Independent known values exercise the actual hardware capture path.
        @ MOVW/MOVT do not alter the PRE/CPSR flags compared below.
        load32  r0, 0x01234567
        load32  r1, 0x89abcdef
        load32  r2, 0x13579bdf
#endif
        mrs     r3, cpsr
        load32  r4, 0x902a2980
        str     r3, [r4, #44]           @ These instructions preserve all flags.
        udf     #0x5a
#endif
        @ The displaced instruction at 0x800074b4 reads CPACR into r2.
        mrc     p15, 0, r2, c1, c0, 2
        load32  r3, XNU_MMU_CONTINUE_PHYS
        bx      r3
fail_map:
        load32  r12, PHYS_BASE + MARKER_OFFSET + 7 * 13
        b       enter_identity_exit
#else
        load32  r12, PHYS_BASE + MARKER_OFFSET + 0x4e
        b       enter_identity_exit
#endif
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
#ifdef XNU_CONSOLE
marker_map:
        .ascii  "aries.xnu=map"
#endif

        .org STATE_OFFSET
        .space 0x80, 0
        .org BOOT_ARGS_OFFSET
        .word   0
        .word   VIRT_BASE
        .word   PHYS_BASE
        .word   MEM_SIZE
        .word   TABLE_BASE
#ifdef XNU_ARM_INIT
        .org    BOOT_ARGS_OFFSET + 0x30
        .word   0x813fb000
        .word   0xd0
#endif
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
#ifdef XNU_CONSOLE
        .org    0xA00
console_map:
        @ Pre-MMU, the command-panel profile must still match the independent
        @ ABOOT control before we add any translation-table entries.
        load32  r3, 0x05190000
        ldr     r4, [r3]
        load32  r5, 0x0000123f
        cmp     r4, r5
        bne     .Lconsole_map_no
        ldr     r4, [r3, #4]
        load32  r5, 0x050002d0
        cmp     r4, r5
        bne     .Lconsole_map_no
        ldr     r4, [r3, #8]
        load32  r5, 0x89100000
        cmp     r4, r5
        bne     .Lconsole_map_no
        ldr     r4, [r3, #0xc]
        load32  r5, 0x00000870
        cmp     r4, r5
        bne     .Lconsole_map_no
        load32  r3, TABLE_BASE
        ldr     r4, [r3, #0x11c]
        cmp     r4, #0
        bne     .Lconsole_map_no
        ldr     r4, [r3, #0x144]
        cmp     r4, #0
        bne     .Lconsole_map_no
        add     r6, r3, #0x2000
        ldr     r4, [r6, #CONSOLE_FB_SLOT0]
        cmp     r4, #0
        bne     .Lconsole_map_no
        ldr     r4, [r6, #CONSOLE_FB_SLOT1]
        cmp     r4, #0
        bne     .Lconsole_map_no
        ldr     r4, [r6, #CONSOLE_FB_SLOT2]
        cmp     r4, #0
        bne     .Lconsole_map_no
#ifdef XNU_DGT_PROVIDER
        b       dgt_console_map        @ L1[0x020]: local/global banks, guarded empty.
.Ldgt_console_map_return:
#endif
        load32  r4, CONSOLE_TABLE_DSI
        str     r4, [r3, #0x11c]
        load32  r4, CONSOLE_TABLE_MDP
        str     r4, [r3, #0x144]
        load32  r4, CONSOLE_TABLE_FB0
        str     r4, [r6, #CONSOLE_FB_SLOT0]
        load32  r4, CONSOLE_TABLE_FB1
        str     r4, [r6, #CONSOLE_FB_SLOT1]
        load32  r4, CONSOLE_TABLE_FB2
        str     r4, [r6, #CONSOLE_FB_SLOT2]
        mov     r0, #1
        bx      lr
.Lconsole_map_no:
        mov     r0, #0
        bx      lr

console_boot:
        push    {r4-r12, lr}
        load32  r3, PHYS_BASE + STATE_OFFSET + 0x74
        str     r0, [r3]
        str     r1, [r3, #4]
        str     lr, [r3, #8]
        load32  r0, PHYS_BASE + 0xD00
        load32  r1, FB_LINE_0
        adr     lr, .Lconsole_line1_return
        b       console_draw_line
.Lconsole_line1_return:
        load32  r0, PHYS_BASE + 0xD0D
        load32  r1, FB_LINE_1
        adr     lr, .Lconsole_line2_return
        b       console_draw_line
.Lconsole_line2_return:
        load32  r0, PHYS_BASE + 0xD18
        load32  r1, FB_LINE_2
        adr     lr, .Lconsole_line3_return
        b       console_draw_line
.Lconsole_line3_return:
        dsb     sy
        load32  r3, 0x0510000c
        mov     r4, #1
        str     r4, [r3]
        dsb     sy
        mov     r5, #0x01000000
.Lconsole_dma_delay:
        subs    r5, r5, #1
        bne     .Lconsole_dma_delay
        load32  r3, 0x04700090
        str     r4, [r3]
        dsb     sy
        mov     r5, #0x01000000
.Lconsole_dsi_delay:
        subs    r5, r5, #1
        bne     .Lconsole_dsi_delay
        load32  r3, PHYS_BASE + STATE_OFFSET + 0x74
        ldr     r0, [r3]
        ldr     r1, [r3, #4]
        ldr     lr, [r3, #8]
        pop     {r4-r12, lr}
        bx      lr

console_draw_line:
        push    {r3-r11, lr}
        mov     r4, r0                  @ String pointer.
        mov     r5, r1                  @ Top-left RGB888 destination.
        adr     r6, console_font_map
        adr     r10, console_font_data
        movw    lr, #2160               @ ABOOT row pitch in bytes.
.Lconsole_char:
        ldrb    r7, [r4], #1
        cmp     r7, #0
        beq     .Lconsole_draw_done
        sub     r8, r7, #32
        cmp     r8, #64
        movhs   r8, #0
        ldrb    r8, [r6, r8]
        add     r9, r10, r8, lsl #3
        mov     r8, #8                  @ Eight source rows.
        mov     r12, r5
.Lconsole_glyph_row:
        ldrb    r11, [r9], #1
        mov     r2, #2                  @ Double-height each glyph row.
.Lconsole_glyph_y:
        mov     r1, r12
        mov     r3, r11
        mov     r0, #8                  @ Eight source columns.
.Lconsole_glyph_x:
        tst     r3, #0x80
        moveq   r7, #0
        movne   r7, #0xff
        strb    r7, [r1], #1
        strb    r7, [r1], #1
        strb    r7, [r1], #1
        strb    r7, [r1], #1
        strb    r7, [r1], #1
        strb    r7, [r1], #1
        lsl     r3, r3, #1
        subs    r0, r0, #1
        bne     .Lconsole_glyph_x
        mov     r7, #0                  @ Two black spacing pixels.
        strb    r7, [r1], #1
        strb    r7, [r1], #1
        strb    r7, [r1], #1
        strb    r7, [r1], #1
        strb    r7, [r1], #1
        strb    r7, [r1], #1
        add     r12, r12, lr
        subs    r2, r2, #1
        bne     .Lconsole_glyph_y
        subs    r8, r8, #1
        bne     .Lconsole_glyph_row
        add     r5, r5, #54             @ 16 pixels plus a two-pixel gap.
        b       .Lconsole_char
.Lconsole_draw_done:
        pop     {r3-r11, pc}

        .org    0xC70
console_arm_init_hook:
        @ Guarded Thumb entry patch preserves the first three arm_init prologue ops.
        load32  r12, PHYS_BASE + STATE_OFFSET + 0x74
        str     r0, [r12]               @ Keep boot_args outside the scratch area.
        stmdb   sp!, {r4-r7, lr}
        add     r7, sp, #0xc
        stmdb   sp!, {r8, r10, r11}
        load32  r0, PHYS_BASE + 0xE10
        load32  r1, FB_LINE_3
        adr     lr, .Lconsole_arm_init_line_return
        b       console_draw_line
.Lconsole_arm_init_line_return:
        dsb     sy
        load32  r12, 0x0510000c
        mov     r2, #1
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
.Lconsole_arm_init_dma_delay:
        subs    r3, r3, #1
        bne     .Lconsole_arm_init_dma_delay
        load32  r12, 0x04700090
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
.Lconsole_arm_init_dsi_delay:
        subs    r3, r3, #1
        bne     .Lconsole_arm_init_dsi_delay
        load32  r12, PHYS_BASE + STATE_OFFSET + 0x74
        ldr     r0, [r12]
        ldr     lr, [sp, #28]          @ Original LR saved by the emulated prologue.
        load32  r12, 0x800d6159
        bx      r12

        .org    0xD00
console_line1:
        .asciz  "ARIES XNU 10"
console_line2:
        .asciz  "MMU ACTIVE"
console_line3:
        .asciz  "ARM_INIT 800D6151"
        .balign 4
console_font_map:
        .byte   0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0
        .byte   14,15,0,0,0,16,17,0,18,0,0,0,0,0,0,0
        .byte   0,1,0,2,3,4,0,0,0,5,0,0,0,6,7,0
        .byte   0,0,8,9,10,11,12,0,13,0,0,0,0,0,0,19
        .balign 4
console_font_data:
        @ Locally authored 8x8 glyphs. Glyph bytes are row masks, left pixel in bit 7.
        @ Index 0 is blank; 1..19 are the characters used by the boot banner.
        .byte 0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00 @ space
        .byte 0x18,0x24,0x42,0x42,0x7e,0x42,0x42,0x00 @ A
        .byte 0x3c,0x42,0x40,0x40,0x40,0x42,0x3c,0x00 @ C
        .byte 0x78,0x44,0x42,0x42,0x42,0x44,0x78,0x00 @ D
        .byte 0x7e,0x40,0x40,0x7c,0x40,0x40,0x7e,0x00 @ E
        .byte 0x18,0x18,0x18,0x18,0x18,0x18,0x7e,0x00 @ I
        .byte 0x42,0x66,0x5a,0x5a,0x42,0x42,0x42,0x00 @ M
        .byte 0x42,0x62,0x52,0x4a,0x46,0x42,0x42,0x00 @ N
        .byte 0x7c,0x42,0x42,0x7c,0x48,0x44,0x42,0x00 @ R
        .byte 0x3c,0x42,0x40,0x3c,0x02,0x42,0x3c,0x00 @ S
        .byte 0x7e,0x18,0x18,0x18,0x18,0x18,0x18,0x00 @ T
        .byte 0x42,0x42,0x42,0x42,0x42,0x42,0x3c,0x00 @ U
        .byte 0x42,0x42,0x42,0x42,0x42,0x24,0x18,0x00 @ V
        .byte 0x42,0x24,0x18,0x18,0x18,0x24,0x42,0x00 @ X
        .byte 0x3c,0x42,0x46,0x4a,0x52,0x62,0x3c,0x00 @ 0
        .byte 0x18,0x38,0x18,0x18,0x18,0x18,0x7e,0x00 @ 1
        .byte 0x7e,0x40,0x40,0x7c,0x02,0x42,0x3c,0x00 @ 5
        .byte 0x3c,0x42,0x40,0x7c,0x42,0x42,0x3c,0x00 @ 6
        .byte 0x3c,0x42,0x42,0x3c,0x42,0x42,0x3c,0x00 @ 8
        .byte 0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x7e @ underscore
        .org    0xE10
console_line4:
        .asciz  "ARM_INIT ENTERED"
#ifdef XNU_DGT_PROVIDER
        .thumb
        .org    0xE40
        ldr.w   pc, [pc, #0]
        .word   0x813f4000
        .org    0xE50
        ldr.w   pc, [pc, #0]
        .word   0x813f4400
#ifdef XNU_VM_BOOTSTRAP
        .org    0xE60
        ldr.w   pc, [pc, #0]
        .word   0x813f5000
        .org    0xE70
        ldr.w   pc, [pc, #0]
        .word   0x813f5100
        .org    0xE80
        ldr.w   pc, [pc, #0]
        .word   0x813f5400
#ifdef XNU_ARM_INIT
        .org    0xE90
        .irp    address, 0x813f7100, 0x813f7180, 0x813f7200, 0x813f7280, 0x813f7300, 0x813f7800
        ldr.w   pc, [pc, #0]
        .word   \address
        .endr
#ifdef XNU_VM_MEM
        .irp    address, 0x813f83a0, 0x813f8500, 0x813f8640
        ldr.w   pc, [pc, #0]
        .word   \address
        .endr
#endif
#elif defined(XNU_BOARD_CLOCK)
        .org    0xE90
        ldr.w   pc, [pc, #0]
        .word   0x813f7000
        .org    0xEA0
        ldr.w   pc, [pc, #0]
        .word   0x813f7600
#endif
#endif
        .arm
#ifdef XNU_ARM_INIT
        .org    0xF00
.Ldiscard_input:
        @ The only input copy outside the relocated payload is in the RAM
        @ download buffer. Discard just those 64 bytes while MMU/cache are off.
        load32  r4, ARM_INIT_SEED_SOURCE
        mov     r5, #16
        mov     r6, #0
.Ldrop_seed:
        str     r6, [r4], #4
        subs    r5, r5, #1
        bne     .Ldrop_seed
        b       .Ldiscard_return
#endif
#endif
#ifdef ARM_INIT_PROGRESS
        .balign 4
        .org    0xE24
console_progress_line:
        .asciz  "ARM_INIT RESUMED"
#ifdef ARM_INIT_CPU_STATE_PROGRESS
        .org    0xE36
console_cpu_state_line:
        .asciz  "ARM STATE"
#endif
        .org    0xE40
        .thumb
console_arm_init_progress_thunk:
        @ The post-platform patch site is only 2-byte aligned. A B.W reaches
        @ this Thumb thunk without an inline-literal alignment assumption.
        @ Save all GPRs/LR and APSR before calling the A32 drawing helper.
        push.w  {r0-r12, lr}
        sub     sp, #8
        mrs     r3, apsr
        str     r3, [sp, #4]
        movw    r12, #0x0e80
        movt    r12, #0x8400
        blx     r12
        ldr     r3, [sp, #4]
        msr     APSR_nzcvq, r3
        add     sp, #8
        pop.w   {r0-r12, lr}
        @ Emulate the two guarded MOVW/MOVT instructions at 0x800d61ae.
        movw    r0, #0xbe8e
        movt    r0, #0x2f
        nop
        .balign 4
        ldr.w   pc, [pc, #4]
        nop
        nop
        .word   0x800d61b7
        .arm
        .org    0xE80
console_arm_init_progress_hook:
        @ Reached only after the initial args copy, processor helper, the
        @ platform-dependent call, and the original store at 0x800d61ac.
        @ The Thumb thunk owns full register/APSR preservation around this call.
        push    {r3, lr}
        load32  r0, PHYS_BASE + 0xE24
        load32  r1, FB_LINE_4
        adr     lr, .Lconsole_progress_line_return
        b       console_draw_line
.Lconsole_progress_line_return:
        dsb     sy
        load32  r12, 0x0510000c
        mov     r2, #1
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
.Lconsole_progress_dma_delay:
        subs    r3, r3, #1
        bne     .Lconsole_progress_dma_delay
        load32  r12, 0x04700090
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
.Lconsole_progress_dsi_delay:
        subs    r3, r3, #1
        bne     .Lconsole_progress_dsi_delay
        pop     {r3, lr}
        bx      lr
#ifdef ARM_INIT_CPU_STATE_PROGRESS
        .thumb
        .org    0xF00
console_arm_init_cpu_state_thunk:
        @ 0x800d63e2 is halfword-aligned; enter this mapped Thumb thunk by B.W.
        @ Save all GPRs/LR and APSR while the A32 hook renders the sixth line.
        push.w  {r0-r12, lr}
        sub     sp, #8
        mrs     r3, apsr
        str     r3, [sp, #4]
        movw    r12, #0x0f80
        movt    r12, #0x8400
        blx     r12
        ldr     r3, [sp, #4]
        msr     APSR_nzcvq, r3
        add     sp, #8
        pop.w   {r0-r12, lr}
        movw    r0, #0x139a
        movt    r0, #0x36
        nop
        .balign 4
        ldr.w   pc, [pc, #4]
        nop
        nop
        .word   0x800d63eb
        .arm
        .org    0xF80
console_arm_init_cpu_state_hook:
        push    {r3, lr}
        load32  r0, PHYS_BASE + 0xE36
        load32  r1, FB_LINE_5
        adr     lr, .Lconsole_cpu_state_line_return
        b       console_draw_line
.Lconsole_cpu_state_line_return:
        dsb     sy
        load32  r12, 0x0510000c
        mov     r2, #1
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
.Lconsole_cpu_state_dma_delay:
        subs    r3, r3, #1
        bne     .Lconsole_cpu_state_dma_delay
        load32  r12, 0x04700090
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
.Lconsole_cpu_state_dsi_delay:
        subs    r3, r3, #1
        bne     .Lconsole_cpu_state_dsi_delay
        pop     {r3, lr}
        bx      lr
#endif
#endif
        .org    4096
#endif
        .org 4096
