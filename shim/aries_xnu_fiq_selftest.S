/* Terminal synthetic mode-switch test. Not a hardware FIQ injection/return. */
#ifndef XNU_FIQ_SELF_TEST
#error "Explicit XNU_FIQ_SELF_TEST opt-in is required"
#endif
        .syntax unified
        .arm
        .section .text.aries_xnu_fiq_selftest,"ax",%progbits
        .equ record, 0x902a2c60
        .equ buffer, 0x902a2ca0
        .equ stack_bottom, 0x902a2cc0
        .equ stack_top, 0x902a2d00
        .equ armed, 0x31415146
        .equ committed, 0x31514946
        .equ fixture, 0x31545346
        .equ canary_a, 0xa55a3cc3
        .equ canary_b, 0x5aa5c33c
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm
        .macro reject_if condition, code
        mov\condition r12, #\code
        b\condition capture_reject
        .endm

capture:
        @ Before the six payload stores, only FIQ-banked r8-r13 are scratch.
        @ No frame or old stack is accessed. The first MRS precedes CMP/TST.
        mrs     r8, cpsr
        mrs     r9, spsr
        mov     r10, lr
        load32  r11, record
        ldr     r12, [r11]
        load32  sp, armed
        cmp     r12, sp
        reject_if ne, 1
        ldr     r12, [r11, #4]
        cmp     r12, #0
        reject_if ne, 2
        ldr     r12, [r11, #8]
        cmp     r12, #0
        reject_if ne, 3
        mov     r12, #1
        str     r12, [r11, #4]
        str     r8, [r11, #12]
        str     r9, [r11, #16]
        str     r10, [r11, #20]
        str     r0, [r11, #24]
        str     r1, [r11, #28]
        str     r2, [r11, #32]
        b       validate
capture_end:

        .org    0x200
injector:
        @ Save actual SVC flags/masks BEFORE initialization changes flags.
        mrs     r3, cpsr
        load32  r4, record
        mov     r5, #0
        mov     r6, #24                 @ record64 + buffer32, no zero assumption.
        mov     r7, r4
.Lclear:
        str     r5, [r7], #4
        subs    r6, r6, #1
        bne     .Lclear
        str     r3, [r4, #0x24]
        str     sp, [r4, #0x28]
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
        load32  r5, fixture
        str     r5, [r4, #0x2c]
        load32  r5, armed
        str     r5, [r4]
        dmb     sy
        @ Refuse other modes, Thumb input, or an unmasked IRQ window.
        and     r5, r3, #0x3f
        cmp     r5, #0x13
        movne   r12, #4
        bne     injector_reject
        tst     r3, #0x80
        moveq   r12, #5
        beq     injector_reject
        @ CPS changes only the mode: do not request or assume F=1.
        msr     cpsr_f, r3
        cps     #0x11
        msr     spsr_fsxc, r3          @ Synthetic saved value, not HW stacking.
        adr     lr, synthetic_raw_lr
        load32  r0, 0x01234567
        load32  r1, 0x89abcdef
        load32  r2, 0x13579bdf
        load32  r12, 0xffff001c
        bx      r12                    @ Execute actual high vector and veneer.
injector_end:

injector_reject:
        mov     r11, r4
        b       capture_reject
        .org    0x3f0
synthetic_raw_lr:
        b       halt                   @ Not a return test; no return attempted.

        .org    0x400
validate:
        @ PASS certifies the stored six fields, not merely surviving live regs.
        ldr     r8, [r11, #12]
        ldr     r9, [r11, #16]
        ldr     r10, [r11, #20]
        ldr     r0, [r11, #24]
        ldr     r1, [r11, #28]
        ldr     r2, [r11, #32]
        and     r12, r8, #0x1f
        cmp     r12, #0x11
        reject_if ne, 6
        ldr     r3, [r11, #0x24]
        and     r12, r3, #0x3f
        cmp     r12, #0x13
        reject_if ne, 4
        tst     r3, #0x80
        reject_if eq, 5
        cmp     r9, r3
        reject_if ne, 7
        bic     r12, r3, #0x1f
        orr     r12, r12, #0x11
        cmp     r8, r12
        reject_if ne, 8
        load32  r12, 0x813f43f0
        cmp     r10, r12
        reject_if ne, 9
        load32  r12, 0x01234567
        cmp     r0, r12
        reject_if ne, 10
        load32  r12, 0x89abcdef
        cmp     r1, r12
        reject_if ne, 11
        load32  r12, 0x13579bdf
        cmp     r2, r12
        reject_if ne, 12
        ldr     r12, [r11, #0x2c]
        load32  r3, fixture
        cmp     r12, r3
        reject_if ne, 13
        ldr     r12, [r11, #0x38]
        load32  r3, canary_a
        cmp     r12, r3
        reject_if ne, 14
        ldr     r12, [r11, #0x3c]
        load32  r3, canary_b
        cmp     r12, r3
        reject_if ne, 14
        load32  r0, stack_bottom
        mov     r1, #16
.Lcheck_initial_stack:
        ldr     r2, [r0], #4
        load32  r3, canary_a
        cmp     r2, r3
        reject_if ne, 15
        subs    r1, r1, #1
        bne     .Lcheck_initial_stack
        mov     r12, #1
        str     r12, [r11, #0x30]
        mov     r12, #2
        str     r12, [r11, #4]
        dmb     sy
        load32  r12, committed
        str     r12, [r11, #8]
        b       report
validate_end:

capture_reject:
        @ Terminal rejection invalidates completion, never replaces six raws.
        str     r12, [r11, #0x34]
        mov     r12, #0
        str     r12, [r11, #8]
        str     r12, [r11, #0x30]
        dmb     sy
        mov     r12, #3
        str     r12, [r11, #4]
        b       report

        .org    0x600
report:
        load32  sp, stack_top
        load32  r6, 0x813f4d00
        mov     r7, #17
        load32  r8, record
        load32  r9, 0x90008730
        load32  r10, buffer
.Lline:
        ldmia   r6!, {r0-r2}           @ source, record offset, hex column.
        mov     r11, r1
        mov     r12, r2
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
        ldr     r1, [r8, r11]
        load32  r12, 0xffff01a0
        blx     r12
.Ldraw:
        mov     r0, r10
        mov     r1, r9
        load32  r12, 0xffff01b0
        blx     r12
        @ A real renderer call may use 40B, leaving the low24B intact.
        @ Check AFTER every draw, including the final PASS line.
        load32  r0, stack_bottom
        mov     r1, #6
        load32  r3, canary_a
.Lcheck_low_stack:
        ldr     r2, [r0], #4
        cmp     r2, r3
        bne     report_damaged
        subs    r1, r1, #1
        bne     .Lcheck_low_stack
        ldr     r2, [r8, #0x38]
        cmp     r2, r3
        bne     report_damaged
        ldr     r2, [r8, #0x3c]
        load32  r3, canary_b
        cmp     r2, r3
        bne     report_damaged
        add     r9, r9, #0x8700
        subs    r7, r7, #1
        bne     .Lline
        b       refresh
report_end:

report_damaged:
        ldr     r0, [r8, #0x34]
        cmp     r0, #0
        moveq   r0, #16                 @ Keep an earlier, more specific error.
        streq   r0, [r8, #0x34]
        mov     r0, #0
        str     r0, [r8, #8]
        str     r0, [r8, #0x30]
        mov     r0, #3
        str     r0, [r8, #4]
        load32  r0, 0x813f4c40        @ Explicit FAIL supersedes partial report.
        load32  r1, 0x90008730
        load32  r12, 0xffff01b0
        blx     r12
        b       refresh

        .org    0x900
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
        .org    0x980
halt:
        b       halt

        .macro line text
        .Lline_text\@:
        .ascii "\text"
        .fill 31-(.-.Lline_text\@),1,32
        .byte 0
        .endm
        .org    0xa00
        line "FIQ TEST"
        line "CPSR: 00000000"
        line "SPSR: 00000000"
        line "LR: 00000000"
        line "R0: 00000000"
        line "R1: 00000000"
        line "R2: 00000000"
        line "PRE: 00000000"
        line "SP: 00000000"
        line "ARM: 00000000"
        line "FIX: 00000000"
        line "CAN A: 00000000"
        line "CAN B: 00000000"
        line "ERROR: 00000000"
        line "STATE: 00000000"
        line "COMMIT: 00000000"
        line "PASS: 00000000"
        .org    0xc40
        line "FIQ FAIL"
        .org    0xd00
        .word 0x813f4a00, 0xffffffff, 0
        .word 0x813f4a20, 0x0c, 6
        .word 0x813f4a40, 0x10, 6
        .word 0x813f4a60, 0x14, 4
        .word 0x813f4a80, 0x18, 4
        .word 0x813f4aa0, 0x1c, 4
        .word 0x813f4ac0, 0x20, 4
        .word 0x813f4ae0, 0x24, 5
        .word 0x813f4b00, 0x28, 4
        .word 0x813f4b20, 0x00, 5
        .word 0x813f4b40, 0x2c, 5
        .word 0x813f4b60, 0x38, 7
        .word 0x813f4b80, 0x3c, 7
        .word 0x813f4ba0, 0x34, 7
        .word 0x813f4bc0, 0x04, 7
        .word 0x813f4be0, 0x08, 8
        .word 0x813f4c00, 0x30, 6
        .org    0xe80
        .asciz  "aries.xnu_fiq=fiq1"
        .org    0xf00
        .word 0x31544651, 0x813f4000, 0x853f4000, 0x813f4000
        .word 0x813f4200, 0x813f43f0, record, buffer
        .word stack_bottom, stack_top, 0xffff01a0, 0xffff01b0
        .word armed, committed, fixture, canary_a, canary_b
        .word capture_end-capture, injector_end-injector, validate_end-validate
        .word report_end-report, .Lmdp_delay-capture, .Ldsi_delay-capture
        .word 17
        .org    0x1000
