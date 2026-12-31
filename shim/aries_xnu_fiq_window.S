/* fw1: a bounded VM-end window observer. No printf or exception return.
 * GATE is zero in the freshly copied image. It is the only arm authority.
 * The six raw values are accepted only after individual memory readback.
 */
#ifndef XNU_FIQ_WINDOW
#error "Explicit XNU_FIQ_WINDOW opt-in is required"
#endif
#ifndef XNU_WINDOW_LINES
#define XNU_WINDOW_LINES 23
#endif
        .syntax unified
        .arm
#ifdef XNU_SCREEN_SINK
#if !defined(XNU_PRINTF_READINESS) || XNU_WINDOW_LINES != 40
#error "SL1 requires the readiness checks and 40 separate report rows"
#endif
        .equ code, 0x813f7000
        .equ title_fb, 0x90000030
        .equ raw_text, 0x700
        .equ fail_text, 0x720
#else
        .equ code, 0x813f8000
        .equ title_fb, 0x90008730
        .equ raw_text, 0x400
        .equ fail_text, 0x420
#endif
        .equ templates, 0x813f9000
        .equ gate, 0x813fa000
        .equ record, 0x902a2c60
        .equ buffer, 0x902a2ca0
        .equ stack_bottom, 0x902a2cc0
        .equ stack_top, 0x902a2d00
        .equ armed, 0x31574641
        .equ captured, 0x31574643
        .equ returned, 0x31574652
        .equ canary_a, 0xa55a3cc3
        .equ canary_b, 0x5aa5c33c
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm
        .macro fail_if condition, value
        mov\condition r12, #\value
        b\condition failure
        .endm
        .macro check_raw offset, reg
        ldr     r12, [r11, #\offset]
        cmp     r12, \reg
        fail_if ne, 6
        .endm

        .section .text.aries_xnu_fiq_window,"ax",%progbits
capture:
        mrs     r8, cpsr                 @ Before the first flag-changing op.
        mrs     r9, spsr
        mov     r10, lr
        load32  r11, record
        and     r12, r9, #0x1f
        cmp     r12, #0x11
        fail_if eq, 1                   @ No active renderer-stack reuse.
        load32  r12, gate
        ldr     sp, [r12]
        load32  lr, armed
        cmp     sp, lr
        bne     unarmed_halt             @ No writes when not armed.
        and     sp, r9, #0x3f
        cmp     sp, #0x13               @ This window is A32 SVC only.
        fail_if ne, 2
        tst     r9, #0x80
        fail_if eq, 2
        and     sp, r8, #0x3f
        cmp     sp, #0x11
        fail_if ne, 2
        ldr     sp, [r11]
        cmp     sp, lr
        fail_if ne, 3
        ldr     sp, [r11, #4]
        cmp     sp, #0
        fail_if ne, 3
        ldr     sp, [r11, #8]
        cmp     sp, #0
        fail_if ne, 3
        ldr     sp, [r11, #0x38]
        load32  lr, canary_a
        cmp     sp, lr
        fail_if ne, 4
        ldr     sp, [r11, #0x3c]
        load32  lr, canary_b
        cmp     sp, lr
        fail_if ne, 4
        mov     sp, #0
capture_disarm:
        str     sp, [r12]               @ gate, before any rendering.
        mov     sp, #1
        str     sp, [r11, #4]
        str     r8, [r11, #0x0c]
        str     r9, [r11, #0x10]
        str     r10, [r11, #0x14]
        str     r0, [r11, #0x18]
        str     r1, [r11, #0x1c]
        str     r2, [r11, #0x20]
        check_raw 0x0c, r8
        check_raw 0x10, r9
        check_raw 0x14, r10
        check_raw 0x18, r0
        check_raw 0x1c, r1
        check_raw 0x20, r2
        mov     r12, #2
        str     r12, [r11, #4]
        load32  r12, captured
        dmb     sy
capture_commit:
        str     r12, [r11, #8]
        b       report
capture_end:

        .org    0x200
arm_window:
        push    {r0-r12, lr}
        mrs     r0, cpsr
        push    {r0, r1}
        load32  r4, gate
        mov     r5, #0
        str     r5, [r4]               @ Disarm before any initialization.
        dmb     sy
        load32  r4, record
        mov     r6, #24                @ Complete record and one line buffer.
        mov     r7, r4
.Lclear:
        str     r5, [r7], #4
        subs    r6, r6, #1
        bne     .Lclear
        ldr     r3, [sp]
        str     r3, [r4, #0x24]
        add     r3, sp, #64
        str     r3, [r4, #0x28]
        load32  r5, canary_a
        str     r5, [r4, #0x38]
        load32  r6, canary_b
        str     r6, [r4, #0x3c]
        load32  r7, stack_bottom
        mov     r6, #16
.Lstack_init:
        str     r5, [r7], #4
        subs    r6, r6, #1
        bne     .Lstack_init
        load32  r5, armed
        str     r5, [r4]
        load32  r4, gate
        dmb     sy
arm_store:
        str     r5, [r4]               @ The active interval starts here.
        pop     {r0, r1}
        msr     cpsr_cxsf, r0
        pop     {r0-r12, lr}
        mov     r1, #0                 @ Replaced original at 813F57D0.
        ldr     pc, [pc, #-4]
        .word   0x813f57d4
arm_window_end:

        .org    0x400
finish_window:
#ifdef XNU_PRINTF_READINESS
#include "aries_xnu_readiness_finish.inc"
#else
        load32  r11, gate
        mov     r12, #0
finish_disarm:
        str     r12, [r11]             @ End active interval before diag reads.
        dmb     sy
        sub     r12, sp, #80           @ Replaced original at 813F57F4.
        ldmia   r12, {r0-r3}
        load32  r12, 0x902a20c4
        stmia   r12, {r0-r3}
        load32  r11, record
        str     r0, [r11, #0x34]
        str     r2, [r11, #0x2c]
        cmp     r2, #2
        fail_if ne, 7                  @ Includes explicit F1 stage 5.
        load32  r12, 0x32474944
        cmp     r3, r12
        fail_if ne, 8
        mvn     r12, #0
        cmp     r1, r12
        fail_if ne, 8
        and     r12, r0, #0xff
        cmp     r12, #0x93
        fail_if ne, 8
        ldr     r0, [r11, #4]
        cmp     r0, #0
        fail_if ne, 9
        ldr     r0, [r11, #8]
        cmp     r0, #0
        fail_if ne, 9
        ldr     r0, [r11]
        load32  r1, armed
        cmp     r0, r1
        fail_if ne, 9
        add     r0, r11, #0x0c
        mov     r1, #6
.Lzero_raw:
        ldr     r2, [r0], #4
        cmp     r2, #0
        fail_if ne, 9
        subs    r1, r1, #1
        bne     .Lzero_raw
        load32  r0, 0x902a2060
        ldmia   r0, {r1-r3}
        cmp     r1, #0
        fail_if ne, 10
        cmp     r2, #8
        fail_if ne, 10
        load32  r0, 0x800d8710
        cmp     r3, r0
        fail_if ne, 10
        mov     r0, #4
        str     r0, [r11, #4]
        load32  r0, returned
        dmb     sy
finish_commit:
        str     r0, [r11, #8]
        b       report
#endif
finish_window_end:

        .org    0x600
f1_skip:
        mov     r1, #5
        str     r1, [sp, #8]           @ Private entry diagnostics stage slot.
        ldr     pc, [pc, #-4]
        .word   0x813f6540
f1_skip_end:

        .org    0x640
failure:
        load32  r11, record
        mov     r8, #0
        str     r8, [r11, #8]          @ Invalidate completion before state.
        load32  r9, gate
        str     r8, [r9]
        mov     r8, #3
        str     r8, [r11, #4]
        str     r12, [r11, #0x30]
        dmb     sy
        b       failure_stripe
failure_end:

        .org    0x700
failure_stripe:
        @ No calls, stack access or formatter. Overwrite the entire title row
        @ with alternating solid rows, so a partial old source cannot pass.
        load32  r8, title_fb
        mov     r9, #16
        mvn     r10, #0
.Lstripe_row:
        mov     r11, #432
.Lstripe_words:
        str     r10, [r8], #4
        subs    r11, r11, #1
        bne     .Lstripe_words
        add     r8, r8, #432
        mvn     r10, r10
        subs    r9, r9, #1
        bne     .Lstripe_row
        b       refresh
failure_stripe_end:

        .org    0x800
report:
        load32  sp, stack_top
        load32  r6, templates + 0x500
        mov     r7, #XNU_WINDOW_LINES
        load32  r8, record
        load32  r9, title_fb
        load32  r10, buffer
.Lline:
        ldmia   r6!, {r0-r2}           @ source, absolute value address, column.
        mov     r11, r1
        mov     r12, r2
        cmp     r7, #XNU_WINDOW_LINES
        bne     .Lcopy_start
        ldr     r1, [r8, #4]
        cmp     r1, #2
        load32  r0, templates + raw_text
        beq     .Lcopy_start
        cmp     r1, #4
        load32  r0, templates
        beq     .Lcopy_start
        load32  r0, templates + fail_text
.Lcopy_start:
        mov     r4, r10
        mov     r5, #8
.Lcopy:
        ldr     r3, [r0], #4
        str     r3, [r4], #4
        subs    r5, r5, #1
        bne     .Lcopy
        cmn     r11, #1
        beq     .Ldraw
        add     r0, r10, r12
        ldr     r1, [r11]
        load32  r12, 0xffff01a0
        blx     r12
.Ldraw:
        mov     r0, r10
        mov     r1, r9
        load32  r12, 0xffff01b0
        blx     r12
        load32  r0, stack_bottom
        mov     r1, #6
        load32  r3, canary_a
.Lcheck_low_stack:
        ldr     r2, [r0], #4
        cmp     r2, r3
        movne   r12, #11
        bne     failure
        subs    r1, r1, #1
        bne     .Lcheck_low_stack
        ldr     r2, [r8, #0x38]
        cmp     r2, r3
        movne   r12, #11
        bne     failure
        ldr     r2, [r8, #0x3c]
        load32  r3, canary_b
        cmp     r2, r3
        movne   r12, #11
        bne     failure
#ifdef XNU_SCREEN_SINK
        @ y=0 for the title, y=32/56 reserved for the logger, y=96 for VM1.
        cmp     r7, #XNU_WINDOW_LINES
        movweq  r9, #0x2a30
        movteq  r9, #0x9003
        addne   r9, r9, #0x8700
#else
        add     r9, r9, #0x8700
#endif
        subs    r7, r7, #1
        bne     .Lline
        b       refresh
report_end:

        .org    0xe00
refresh:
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
        b       unarmed_halt
refresh_end:
        .org    0xe80
unarmed_halt:
        b       unarmed_halt
        .org    0xec0
#ifdef XNU_SCREEN_SINK
        .asciz  "aries.xnu_sink=sl1"
#elif defined(XNU_PRINTF_READINESS)
        .asciz  "aries.xnu_read=rf1"
#else
        .asciz  "aries.xnu_fiq=fw1"
#endif
        .org    0xf00
        .word 0x31574946, code, code+0x04000000, templates, gate, record, buffer
        .word stack_bottom, stack_top, armed, captured, returned, canary_a, canary_b
        .word capture_end-capture, arm_window_end-arm_window
        .word finish_window_end-finish_window, f1_skip_end-f1_skip
        .word failure_end-failure, failure_stripe_end-failure_stripe
        .word report_end-report, refresh_end-refresh
        .word capture_disarm-capture, capture_commit-capture
        .word arm_store-capture, finish_disarm-capture, finish_commit-capture
        .word .Lmdp_delay-capture, .Ldsi_delay-capture, XNU_WINDOW_LINES
        .org    0x1000

        /* The existing assembler helper accepts a 4 KiB AX section. This page
         * is mapped ROX with the other shim pages, but has no entry path. */
        .section .text.aries_xnu_fiq_window_templates,"ax",%progbits
        .macro line text
        .Lline_text\@:
        .ascii "\text"
        .fill 31-(.-.Lline_text\@),1,32
        .byte 0
        .endm
        line "FW1 RETURN"
        line "VM1:    00000000"
        line "VMSTATE:00000000"
        line "PC:     00000000"
        line "STAGE:  00000000"
        line "PRE:    00000000"
        line "SP:     00000000"
        line "E CPSR: 00000000"
        line "MPIDR:  00000000"
        line "E MAGIC:00000000"
        line "CPSR:   00000000"
        line "SPSR:   00000000"
        line "LR:     00000000"
        line "R0:     00000000"
        line "R1:     00000000"
        line "R2:     00000000"
        line "COOKIE: 00000000"
        line "GATE:   00000000"
        line "CAN A:  00000000"
        line "CAN B:  00000000"
        line "ERROR:  00000000"
        line "STATE:  00000000"
        line "COMMIT: 00000000"
        .org 0x400
        line "FW1 RAW"
        line "FW1 FAIL"
        .org 0x500
        .word templates, 0xffffffff, 0
        .word templates+0x020, 0x902a2060, 8
        .word templates+0x040, 0x902a2064, 8
        .word templates+0x060, 0x902a2068, 8
        .word templates+0x080, record+0x2c, 8
        .word templates+0x0a0, record+0x24, 8
        .word templates+0x0c0, record+0x28, 8
        .word templates+0x0e0, record+0x34, 8
        .word templates+0x100, 0x902a20c8, 8
        .word templates+0x120, 0x902a20d0, 8
        .word templates+0x140, record+0x0c, 8
        .word templates+0x160, record+0x10, 8
        .word templates+0x180, record+0x14, 8
        .word templates+0x1a0, record+0x18, 8
        .word templates+0x1c0, record+0x1c, 8
        .word templates+0x1e0, record+0x20, 8
        .word templates+0x200, record, 8
        .word templates+0x220, gate, 8
        .word templates+0x240, record+0x38, 8
        .word templates+0x260, record+0x3c, 8
        .word templates+0x280, record+0x30, 8
        .word templates+0x2a0, record+4, 8
        .word templates+0x2c0, record+8, 8
        .org 0x1000
