        .syntax unified
        .arm
        .section .text.aries_xnu_exception,"ax",%progbits
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm
        .macro localcall target
        adr     lr, 1f
        b       \target
1:
        .endm

        @ Three synchronous vector entries, plus mode-specific IRQ/FIQ slots.
        @ Code and immutable data use the high alias; writable capture state,
        @ strings and stacks use the last page of the active framebuffer.
        .org    0x04
        b       exception_undef
        .org    0x0c
        b       exception_prefetch_abort
        .org    0x10
        b       exception_data_abort
#ifdef XNU_ARM_INIT
        .org    0x18
        b       ai_interrupt_stop
        b       ai_interrupt_stop
#elif defined(XNU_BOARD_CLOCK)
        .org    0x18
        b       board_irq_veneer
#endif
#ifdef XNU_FIQ_SELF_TEST
        .org    0x1c
        b       fiq_selftest_veneer
#endif

        @ Pinned Thumb panic prologues B.W to these low linear aliases. A
        @ word-aligned LDR.W PC literal then selects our high A32 entry.
        .thumb
        .org    0x180
        ldr.w   pc, [pc, #0]
        .word   0xffff0290
        .org    0x190
        ldr.w   pc, [pc, #0]
        .word   0xffff02c0
        .arm
#if defined(XNU_DGT_PROVIDER) || defined(XNU_FIQ_SELF_TEST)
        @ Opt-in ABI for the bounded provider's concentrated report.
        .org    0x1a0
        b       format_hex8
        .org    0x1b0
        b       draw_line
#endif
#ifdef XNU_FIQ_SELF_TEST
        .org    0x1c0
fiq_selftest_veneer:
        ldr     pc, [pc, #-4]
        .word   0x813f4000
#endif
#ifdef XNU_ARM_INIT
        .org    0x1c0
ai_interrupt_stop:
        @ Unexpected asynchronous entry is terminal. No stack, return or
        @ access to shared state, no interrupt-controller transaction.
        cpsid   aif
1:      b       1b
#elif defined(XNU_BOARD_CLOCK)
        .org    0x1c0
board_irq_veneer:
        ldr     pc, [pc, #-4]
        .word   0x813f7400
#endif

        .macro save_exception kind, stack_top
        cpsid   aif                      @ Never changes the interrupted SPSR.
        load32  sp, \stack_top
        stmdb   sp!, {r0-r12, lr}
        sub     sp, sp, #8               @ 64-byte, eight-byte-aligned frame.
        mrs     r0, spsr
        str     r0, [sp]
        mov     r1, #\kind
        b       exception_capture
        .endm
        .org    0x200
exception_undef:
        save_exception 1, 0x902a2e00
        .org    0x230
exception_prefetch_abort:
        save_exception 2, 0x902a2f00
        .org    0x260
exception_data_abort:
        save_exception 3, 0x902a2f00

        .macro save_panic kind
        load32  sp, 0x902a3000
        stmdb   sp!, {r0-r12, lr}
        mrs     r0, cpsr                 @ Capture flags/masks before masking.
        cpsid   aif
        sub     sp, sp, #8
        orr     r0, r0, #0x20            @ Original panic entry was Thumb.
        str     r0, [sp]
        mov     r1, #\kind
        b       exception_capture
        .endm
        .org    0x290
exception_panic:
        save_panic 4
        .org    0x2c0
exception_panic_options:
        save_panic 5

exception_capture:
        @ Frame: saved CPSR/SPSR +0, padding +4, r0-r12 +8..+56,
        @ raw LR_und/LR_abt or panic caller LR +60. The record is one-shot;
        @ a nested fault may overwrite a frame, but cannot replace the record.
        load32  r9, 0x902a2980
        ldr     r2, [r9]
        cmp     r2, #0
        bne     .Lreport_halt
        mov     r2, #1
        str     r2, [r9]
        ldr     r4, [sp]
        ldr     r5, [sp, #60]
        mov     r6, r5
        cmp     r1, #1
        bne     .Lnot_undef
        @ The pinned iOS 10.3.4 handler at 0x80005024..30 uses this T test.
        tst     r4, #0x20
        subeq   r6, r6, #4
        subne   r6, r6, #2
        b       .Lpc_ready
.Lnot_undef:
        cmp     r1, #2
        subeq   r6, r6, #4
        cmp     r1, #3
        subeq   r6, r6, #8
        cmp     r1, #4
        bne     .Lnot_panic
        load32  r6, 0x80026d80
        b       .Lpc_ready
.Lnot_panic:
        cmp     r1, #5
        bne     .Lpc_ready
        load32  r6, 0x80027096
.Lpc_ready:
        mov     r7, #0
        mov     r8, #0
        cmp     r1, #2
        beq     .Lread_prefetch
        cmp     r1, #3
        bne     .Lfault_regs_ready
        mrc     p15, 0, r7, c5, c0, 0    @ DFSR; PC/FAR precision depends on status.
        mrc     p15, 0, r8, c6, c0, 0    @ DFAR.
        b       .Lfault_regs_ready
.Lread_prefetch:
        mrc     p15, 0, r7, c5, c0, 1    @ IFSR.
        mrc     p15, 0, r8, c6, c0, 2    @ IFAR.
.Lfault_regs_ready:
        str     r1, [r9, #4]
        str     r6, [r9, #8]
        str     r5, [r9, #12]
        str     r4, [r9, #16]
        str     r7, [r9, #20]
        str     r8, [r9, #24]
#if XNU_EXCEPTION_REGISTERS
        @ Read the untouched entry frame, never the register-value addresses.
        ldr     r0, [sp, #8]
        ldr     r2, [sp, #12]
        ldr     r3, [sp, #16]
        str     r0, [r9, #48]
        str     r2, [r9, #52]
        str     r3, [r9, #56]
#endif
#ifdef XNU_PANIC_LOG
        @ The native panic arguments are now captured and the one-shot record
        @ is locked. The optional fixed-format logger preserves all GPRs and
        @ CPSR, then returns to this same nine-line diagnostic report.
        mov     r0, sp
        load32  r12, 0x813f4000
        blx     r12
#endif

        @ The vector page becomes read-only later in arm_init. Copy writable
        @ formatting templates into the last active framebuffer page instead.
        load32  r0, 0xffff0a00
        load32  r2, 0x902a2a00
#if XNU_EXCEPTION_REGISTERS
        mov     r3, #152                 @ Includes three raw-register strings.
#else
        mov     r3, #128
#endif
.Lcopy_templates:
        ldr     r4, [r0], #4
        str     r4, [r2], #4
        subs    r3, r3, #1
        bne     .Lcopy_templates

        @ A self-test records its actual CPSR immediately before UDF. Natural
        @ exceptions retain PRE: N/A because the shim clears this word first.
        ldr     r2, [r9, #4]
        cmp     r2, #1
        bne     .Lpre_snapshot_ready
        ldr     r1, [r9, #44]
        cmp     r1, #0
        beq     .Lpre_snapshot_ready
        load32  r0, 0x902a2a09
        localcall format_hex8
.Lpre_snapshot_ready:
        ldr     r1, [r9, #4]            @ Restore kind after the optional format.

        @ One 32-byte type slot per kind. UDF and software panic do not read
        @ stale abort registers; their FSR/FAR lines remain explicitly N/A.
        load32  r0, 0x902a2a00 - 32
        add     r0, r0, r1, lsl #5
        str     r0, [r9, #28]
        load32  r0, 0x902a2b00
        load32  r2, 0x902a2b20
        cmp     r1, #2
        beq     .Lprefetch_labels
        cmp     r1, #3
        bne     .Llabels_ready
        load32  r0, 0x902a2b80
        load32  r2, 0x902a2ba0
        b       .Llabels_ready
.Lprefetch_labels:
        load32  r0, 0x902a2b40
        load32  r2, 0x902a2b60
.Llabels_ready:
        str     r0, [r9, #32]
        str     r2, [r9, #36]
        load32  r0, 0x902a2ac0
        cmp     r1, #4
        blo     .Llr_label_ready
        load32  r0, 0x902a2be0
.Llr_label_ready:
        str     r0, [r9, #40]
#ifdef XNU_ARM_INIT
        @ In 14G61, 800D816A/6E fill lowGlo +3B4/+3B8 via 80004100.
        @ Leave the entire +380..+3FF field range to XNU on both aliases.
        b       .Lafter_low_globals
        .org    0x500
.Lafter_low_globals:
#endif

        ldr     r1, [r9, #8]
        load32  r0, 0x902a2aa4
        localcall format_hex8
        ldr     r1, [r9, #12]
        ldr     r0, [r9, #40]
        ldr     r2, [r9, #4]
        cmp     r2, #4
        addlo   r0, r0, #8               @ EXC LR: has eight prefix bytes.
        addhs   r0, r0, #4               @ Software panic shows the caller LR.
        localcall format_hex8
        ldr     r1, [r9, #16]
        load32  r0, 0x902a2ae6
        localcall format_hex8
        ldr     r2, [r9, #4]
        cmp     r2, #2
        beq     .Lformat_abort
        cmp     r2, #3
        bne     .Ldraw_report
.Lformat_abort:
        ldr     r1, [r9, #20]
        ldr     r0, [r9, #32]
        add     r0, r0, #6
        localcall format_hex8
        ldr     r1, [r9, #24]
        ldr     r0, [r9, #36]
        add     r0, r0, #6
        localcall format_hex8

.Ldraw_report:
#if XNU_EXCEPTION_REGISTERS
        ldr     r1, [r9, #48]
        load32  r0, 0x902a2c04
        localcall format_hex8
        ldr     r1, [r9, #52]
        load32  r0, 0x902a2c24
        localcall format_hex8
        ldr     r1, [r9, #56]
        load32  r0, 0x902a2c44
        localcall format_hex8
#endif
        ldr     r0, [r9, #28]
        load32  r1, 0x90008730
        localcall draw_line
        load32  r0, 0x902a2aa0
        load32  r1, 0x90010e30
        localcall draw_line
        ldr     r0, [r9, #40]
        load32  r1, 0x90019530
        localcall draw_line
        load32  r0, 0x902a2ae0
        load32  r1, 0x90021c30
        localcall draw_line
        ldr     r0, [r9, #32]
        load32  r1, 0x9002a330
        localcall draw_line
        ldr     r0, [r9, #36]
        load32  r1, 0x90032a30
        localcall draw_line
#if XNU_EXCEPTION_REGISTERS
        load32  r0, 0x902a2c00
        load32  r1, 0x9003b130
        localcall draw_line
        load32  r0, 0x902a2c20
        load32  r1, 0x90043830
        localcall draw_line
        load32  r0, 0x902a2c40
        load32  r1, 0x9004bf30
        localcall draw_line
#endif
        dsb     sy
        load32  r12, 0x0510000c
        mov     r2, #1
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
.Lmdp_delay:
        subs    r3, r3, #1
        bne     .Lmdp_delay
        load32  r12, 0x04700090
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
.Ldsi_delay:
        subs    r3, r3, #1
        bne     .Ldsi_delay
.Lreport_halt:
        b       .Lreport_halt

format_hex8:
        load32  r5, 0xffff0bc0
        mov     r2, #8
        mov     r3, #28
.Lhex_loop:
        mov     r4, r1, lsr r3
        and     r4, r4, #0xf
        ldrb    r4, [r5, r4]
        strb    r4, [r0], #1
        sub     r3, r3, #4
        subs    r2, r2, #1
        bne     .Lhex_loop
        bx      lr

        @ Standalone renderer. Immutable high-vector data remains readable
        @ after XNU protects that page; writable state/stacks use Normal NC
        @ framebuffer memory. No CPUData or external stack/helper.
        @ Maximum stack use is the 64-byte entry frame plus these 40 bytes.
draw_line:
        push    {r3-r11, lr}
        mov     r4, r0
        mov     r5, r1
        load32  r6, 0xffff0800
        load32  r10, 0xffff0840
        movw    lr, #2160
.Lchar:
        ldrb    r7, [r4], #1
        cmp     r7, #0
        beq     .Ldraw_done
        sub     r8, r7, #32
        cmp     r8, #64
        movhs   r8, #0
        ldrb    r8, [r6, r8]
        add     r9, r10, r8, lsl #3
        mov     r8, #8
        mov     r12, r5
.Lglyph_row:
        ldrb    r11, [r9], #1
        mov     r2, #2
.Lglyph_y:
        mov     r1, r12
        mov     r3, r11
        mov     r0, #8
.Lglyph_x:
        tst     r3, #0x80
        moveq   r7, #0
        movne   r7, #0xff
        .rept 6
        strb    r7, [r1], #1
        .endr
        lsl     r3, r3, #1
        subs    r0, r0, #1
        bne     .Lglyph_x
        mov     r7, #0
        .rept 6
        strb    r7, [r1], #1
        .endr
        add     r12, r12, lr
        subs    r2, r2, #1
        bne     .Lglyph_y
        subs    r8, r8, #1
        bne     .Lglyph_row
        add     r5, r5, #54
        b       .Lchar
.Ldraw_done:
        pop     {r3-r11, pc}

        .org    0x800
exception_font_map:
        .byte   0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,31
        .byte   14,15,20,21,22,16,17,23,18,24,30,0,0,0,0,0
#if defined(XNU_DGT_PROVIDER) || defined(XNU_FIQ_SELF_TEST)
        .byte   0,1,25,2,3,4,26,33,27,5,0,34,28,6,7,32
#else
        .byte   0,1,25,2,3,4,26,0,27,5,0,0,28,6,7,32
#endif
#if defined(XNU_VM_MEM_DIAG) || defined(XNU_VM_MEM_DYN)
        .byte   29,36,8,9,10,11,12,35,13,37,0,0,0,0,0,19
#elif defined(XNU_BOARD_CLOCK) || defined(XNU_FIQ_SELF_TEST) || defined(XNU_ARM_INIT)
        .byte   29,36,8,9,10,11,12,35,13,0,0,0,0,0,0,19
#elif defined(XNU_DGT_PROVIDER)
        .byte   29,0,8,9,10,11,12,35,13,0,0,0,0,0,0,19
#else
        .byte   29,0,8,9,10,11,12,0,13,0,0,0,0,0,0,19
#endif
        .org    0x840
exception_font_data:
        .byte 0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00 @ space
        .byte 0x18,0x24,0x42,0x42,0x7e,0x42,0x42,0x00 @ A
        .byte 0x3c,0x42,0x40,0x40,0x40,0x42,0x3c,0x00 @ C
        .byte 0x78,0x44,0x42,0x42,0x42,0x44,0x78,0x00 @ D
        .byte 0x7e,0x40,0x40,0x7c,0x40,0x40,0x7e,0x00 @ E
#if defined(XNU_BOARD_CLOCK) || defined(XNU_FIQ_SELF_TEST) || defined(XNU_ARM_INIT)
        .byte 0x7e,0x18,0x18,0x18,0x18,0x18,0x7e,0x00 @ I: distinct top bar from 1
#else
        .byte 0x18,0x18,0x18,0x18,0x18,0x18,0x7e,0x00 @ I
#endif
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
        .byte 0x3c,0x42,0x02,0x0c,0x30,0x40,0x7e,0x00 @ 2
        .byte 0x7c,0x02,0x02,0x1c,0x02,0x02,0x7c,0x00 @ 3
        .byte 0x08,0x18,0x28,0x48,0x7e,0x08,0x08,0x00 @ 4
        .byte 0x7e,0x02,0x04,0x08,0x10,0x10,0x10,0x00 @ 7
        .byte 0x3c,0x42,0x42,0x3e,0x02,0x04,0x38,0x00 @ 9
        .byte 0x7c,0x42,0x42,0x7c,0x42,0x42,0x7c,0x00 @ B
        .byte 0x7e,0x40,0x40,0x7c,0x40,0x40,0x40,0x00 @ F
        .byte 0x42,0x42,0x42,0x7e,0x42,0x42,0x42,0x00 @ H
        .byte 0x40,0x40,0x40,0x40,0x40,0x40,0x7e,0x00 @ L
        .byte 0x7c,0x42,0x42,0x7c,0x40,0x40,0x40,0x00 @ P
        .byte 0x00,0x18,0x18,0x00,0x18,0x18,0x00,0x00 @ colon
        .byte 0x02,0x04,0x08,0x10,0x20,0x40,0x00,0x00 @ slash
        .byte 0x3c,0x42,0x42,0x42,0x42,0x42,0x3c,0x00 @ O
#if defined(XNU_DGT_PROVIDER) || defined(XNU_FIQ_SELF_TEST)
        .byte 0x3c,0x42,0x40,0x4e,0x42,0x42,0x3c,0x00 @ G
        .byte 0x42,0x44,0x48,0x70,0x48,0x44,0x42,0x00 @ K
        .byte 0x42,0x42,0x42,0x5a,0x5a,0x66,0x42,0x00 @ W
#endif
#if defined(XNU_BOARD_CLOCK) || defined(XNU_FIQ_SELF_TEST) || defined(XNU_ARM_INIT)
        .byte 0x3c,0x42,0x42,0x42,0x4a,0x44,0x3a,0x00 @ Q
#endif
#if defined(XNU_VM_MEM_DIAG) || defined(XNU_VM_MEM_DYN)
        .byte 0x42,0x42,0x24,0x18,0x18,0x18,0x18,0x00 @ Y
#endif
        .org    0x980
exception_record:
        .space  0x80, 0

        .macro report_string text
        .ascii  "\text"
        .fill   31-(.-.Lstring_start),1,32
        .byte   0
        .endm
        .org    0xa00
.Lstring_start:
        report_string "UDF PRE: N/A"
        .org    0xa20
.Lstring_start2:
        .ascii  "PREFETCH                       "
        .byte   0
        .org    0xa40
        .ascii  "DATA                           "
        .byte   0
        .org    0xa60
        .ascii  "PANIC                          "
        .byte   0
        .org    0xa80
        .ascii  "PANIC OPTIONS                  "
        .byte   0
        .org    0xaa0
        .ascii  "PC: 00000000                   "
        .byte   0
        .org    0xac0
        .ascii  "EXC LR: 00000000               "
        .byte   0
        .org    0xae0
        .ascii  "CPSR: 00000000                 "
        .byte   0
        .org    0xb00
        .ascii  "FSR: N/A                       "
        .byte   0
        .org    0xb20
        .ascii  "FAR: N/A                       "
        .byte   0
        .org    0xb40
        .ascii  "IFSR: 00000000                 "
        .byte   0
        .org    0xb60
        .ascii  "IFAR: 00000000                 "
        .byte   0
        .org    0xb80
        .ascii  "DFSR: 00000000                 "
        .byte   0
        .org    0xba0
        .ascii  "DFAR: 00000000                 "
        .byte   0
        .org    0xbc0
        .ascii  "0123456789ABCDEF"
        .org    0xbe0
        .ascii  "LR: 00000000                   "
        .byte   0
#if XNU_EXCEPTION_REGISTERS
        .org    0xc00
        .ascii  "R0: 00000000                   "
        .byte   0
        .org    0xc20
        .ascii  "R1: 00000000                   "
        .byte   0
        .org    0xc40
        .ascii  "R2: 00000000                   "
        .byte   0
#endif
        @ Scratch-page offsets 0xd00..0xdff UND, 0xe00..0xeff ABT,
        @ 0xf00..0xfff panic. These reserved bytes in the code page stay zero.
        .org    4096
