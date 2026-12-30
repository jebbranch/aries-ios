/* Bounded, boot-CPU-only DGT provider. No interrupt/decrementer support. */
        .syntax unified
        .arm
        .section .text.aries_xnu_dgt,"ax",%progbits
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm
        .macro localcall target
        adr     lr, 1f
        b       \target
1:
        .endm
        .equ DATA, 0x902a2000
        .equ CODE, 0x813f4000

        .org 0
dgt_setup:
        @ arm_init has already initialized CPUData (and cleared +0x80).
        push    {r0-r12, lr}
        mrs     r0, cpsr
        push    {r0, r1}               @ Preserve flags and eight-byte alignment.
        cpsid   aif
#ifdef XNU_BOARD_CLOCK
        load32  r12, 0x813f8000        @ Initialize dedicated log data before provider state.
        blx     r12
        load32  r0, 0x813f8980         @ Explicit shim status through original formatter.
        load32  r12, 0x813f8900
        blx     r12
#endif
        load32  r4, DATA
        mov     r0, #0
        mov     r1, #24
        mov     r2, r4
1:      str     r0, [r2], #4
        subs    r1, r1, #1
        bne     1b
        mov     r0, #1
        str     r0, [r4]              @ Stage 1: configuration.
        mrs     r0, cpsr
        and     r0, r0, #0x180
        cmp     r0, #0x180            @ A/I must be set; F may be security-controlled.
        movne   r0, #13
        bne     dgt_fail
        mrc     p15, 0, r0, c0, c0, 5
        ands    r0, r0, #3            @ This implementation only owns boot CPU0.
        movne   r0, #1
        bne     dgt_fail
        load32  r5, 0x0200a000
        mov     r0, #0
        str     r0, [r5, #0x2c]       @ Local ENABLE=0.
        mov     r1, #3
        str     r1, [r5, #0x34]       @ Local CLK_CTL: 27 MHz / 4.
        str     r0, [r5, #0x30]       @ CLEAR=0.
        mvn     r1, #0
        str     r1, [r5, #0x24]       @ MATCH=ffffffff, no clear-on-match.
        dsb     sy
        localcall dgt_wait_status
        cmp     r0, #0
        movne   r0, #2
        bne     dgt_fail
        ldr     r0, [r5, #0x2c]
        ands    r0, r0, #3
        movne   r0, #3
        bne     dgt_fail
        mov     r0, #1
        str     r0, [r5, #0x2c]
        dsb     sy
        localcall dgt_wait_status
        cmp     r0, #0
        movne   r0, #4
        bne     dgt_fail
        ldr     r0, [r5, #0x2c]
        str     r0, [r4, #0xc]
        and     r0, r0, #3
        cmp     r0, #1
        movne   r0, #5
        bne     dgt_fail
        ldr     r0, [r5, #0x34]
        str     r0, [r4, #0x10]
        and     r0, r0, #3
        cmp     r0, #3
        movne   r0, #6
        bne     dgt_fail
        mov     r0, #2
        str     r0, [r4]
        localcall dgt_stable_read
        cmp     r1, #0
        movne   r0, #7
        bne     dgt_fail
        str     r0, [r4, #0x14]       @ Epoch: this first stable global raw sample.

        mrc     p15, 0, r0, c13, c0, 4
        tst     r0, #3
        bne     dgt_bad_cpu_data
        load32  r1, 0x80000000
        cmp     r0, r1
        blo     dgt_bad_cpu_data
        load32  r1, 0x82fff000
        cmp     r0, r1
        bhi     dgt_bad_cpu_data
        ldr     r0, [r0, #0x59c]
        tst     r0, #3
        bne     dgt_bad_cpu_data
        load32  r1, 0x80000000
        cmp     r0, r1
        blo     dgt_bad_cpu_data
        load32  r1, 0x82fff000
        cmp     r0, r1
        bhi     dgt_bad_cpu_data
        ldr     r1, [r0, #0x80]
        cmp     r1, #0
        bne     dgt_bad_cpu_data
        load32  r1, CODE + 0x700
        str     r1, [r0, #0x80]
        dmb     sy
        mov     r0, #3
        str     r0, [r4]
        load32  r12, 0x800dea21       @ Original mach_absolute_time and CPUData dispatch.
        blx     r12
        str     r0, [r4, #0x28]
        str     r1, [r4, #0x2c]
        ldr     r0, [r4, #0x14]
        str     r0, [r4, #0x20]
        ldr     r0, [r5, #0x28]
        str     r0, [r4, #0x38]
        load32  r0, 0x10000
1:      subs    r0, r0, #1
        bne     1b
        load32  r12, 0x800dea21
        blx     r12
        str     r0, [r4, #0x30]
        str     r1, [r4, #0x34]
        ldr     r0, [r4, #0x14]
        str     r0, [r4, #0x24]
        ldr     r0, [r5, #0x28]
        str     r0, [r4, #0x3c]
        ldr     r0, [r4, #0x20]
        ldr     r1, [r4, #0x24]
        subs    r2, r1, r0
        beq     dgt_no_change
        tst     r2, #0x80000000        @ Reject a gross backward/reset ambiguity.
        bne     dgt_no_change
        mov     r3, r2, lsr #30
        mov     r2, r2, lsl #2
        ldr     r0, [r4, #0x28]
        ldr     r1, [r4, #0x30]
        subs    r0, r1, r0
        cmp     r0, r2
        bne     dgt_bad_units
        ldr     r0, [r4, #0x2c]
        ldr     r1, [r4, #0x34]
        @ Compute the high difference with the low-word subtraction's borrow.
        ldr     r2, [r4, #0x28]
        ldr     r6, [r4, #0x30]
        subs    r2, r6, r2
        sbc     r0, r1, r0
        cmp     r0, r3
        bne     dgt_bad_units
        load32  r0, 0x80456aa4
        load32  r1, 27000000
        str     r1, [r0]              @ Provider and original helper share the same unit.
        mov     r0, #4
        str     r0, [r4]
        pop     {r0, r1}
        msr     APSR_nzcvq, r0
        pop     {r0-r12, lr}
        @ Replay the two displaced instructions with the original SP and r2.
        ldr     r0, [r2, #0x24]
        str     r0, [sp, #0x34]
        ldr     pc, [pc, #-4]         @ Interworking literal preserves even r12.
        .word   0x800d641b
dgt_bad_cpu_data:
        mov     r0, #8
        b       dgt_fail
dgt_no_change:
        mov     r0, #9
        b       dgt_fail
dgt_bad_units:
        mov     r0, #10
        b       dgt_fail

        .org 0x400
dgt_helper_return:
#ifdef XNU_VM_BOOTSTRAP
        @ The VM candidate continues with the exact original call-site state.
        push    {r0-r12, lr}
        mrs     r0, cpsr
        push    {r0, r1}
#endif
        cpsid   aif
        load32  r4, DATA
        mov     r0, #5
        str     r0, [r4]
        load32  r0, 0x800d6424
        str     r0, [r4, #0x58]
        load32  r0, 0x803d20b4
        ldr     r0, [r0]
        load32  r1, 0x803ea2b8
        cmp     r0, r1
        bne     dgt_bad_conversion
        ldmia   r0, {r0-r3}
        add     r5, r4, #0x40
        stmia   r5, {r0-r3}
        load32  r5, 27000000
        cmp     r0, r5
        bne     dgt_bad_conversion
        cmp     r1, #27
        bne     dgt_bad_conversion
        cmp     r2, #1000
        bne     dgt_bad_conversion
        cmp     r3, #27
        bne     dgt_bad_conversion
        add     r0, r4, #0x50
        add     r1, r4, #0x54
        load32  r12, 0x800dea25       @ Original microtime consumer calls installed callback.
        blx     r12
        ldr     r0, [r4, #0x54]
        load32  r1, 1000000
        cmp     r0, r1
        bhs     dgt_bad_consumer
        ldr     r0, [r4, #0x5c]
        cmp     r0, #3                @ Two mach_absolute_time calls plus microtime.
        bne     dgt_bad_consumer
        @ Independently reconstruct the consumed ticks from seconds/useconds.
        @ Truncation must leave only 0..26 logical ticks (less than one usec).
        ldr     r0, [r4, #0x50]
        load32  r1, 27000000
        umull   r5, r6, r0, r1
        ldr     r0, [r4, #0x54]
        mov     r1, #27
        umull   r0, r1, r0, r1
        adds    r5, r5, r0
        adc     r6, r6, r1
        ldr     r0, [r4, #0x18]
        ldr     r1, [r4, #0x1c]
        mov     r2, r0, lsr #30
        mov     r0, r0, lsl #2
        orr     r1, r2, r1, lsl #2
        subs    r0, r0, r5
        sbc     r1, r1, r6
        cmp     r1, #0
        bne     dgt_bad_consumer
        cmp     r0, #27
        bhs     dgt_bad_consumer
        mov     r0, #6
        str     r0, [r4]              @ Success, before original parser/timer enables.
#ifdef XNU_VM_BOOTSTRAP
        pop     {r0, r1}
        @ Snapshot was taken in A32/SVC; restore its masks before interworking.
        msr     cpsr_cxsf, r0
        pop     {r0-r12, lr}
        @ Replay the full displaced MOVW/MOVT pair, leaving flags unchanged.
        movw    r0, #0xcb0a
        movt    r0, #0x002b
        ldr     pc, [pc, #-4]
        .word   0x800d642d
#else
        b       dgt_report
#endif
dgt_bad_conversion:
        mov     r0, #11
        b       dgt_fail
dgt_bad_consumer:
        mov     r0, #12
        b       dgt_fail

        .org 0x600
dgt_wait_status:
        load32  r2, 0x10000
1:      ldr     r0, [r5, #0x88]
        str     r0, [r4, #8]
        tst     r0, #4                @ Installed Linux APQ8064 DGT status_mask BIT(2).
        moveq   r0, #0
        bxeq    lr
        subs    r2, r2, #1
        bne     1b
        mov     r0, #1
        bx      lr
dgt_fail:
        load32  r1, DATA
        str     r0, [r1, #4]
#if defined(XNU_BOARD_CLOCK) && defined(BOARD_CLOCK_FAILURE_ADDRESS)
        load32  r12, BOARD_CLOCK_FAILURE_ADDRESS
        bx      r12
#else
        b       dgt_report
#endif

        .org 0x700
dgt_clockread:
#ifdef XNU_BOARD_CLOCK
        @ CPU0 IRQ dispatch also reads this epoch. Exclude IRQs before the
        @ first volatile sample, through all three epoch stores. Preserve
        @ only the caller's I bit; no assumption is made about writable F.
        push    {r4-r6, lr}
        mrs     r5, cpsr
        cpsid   i
#else
        push    {r4, lr}
#endif
        localcall dgt_stable_read
        cmp     r1, #0
#ifdef XNU_BOARD_CLOCK
        bne     dgt_clockread_unstable
#else
        movne   r0, #7
        bne     dgt_fail
#endif
        load32  r4, DATA
        ldr     r2, [r4, #0x14]
        str     r0, [r4, #0x14]
        sub     r2, r0, r2            @ raw32 wrap is deliberate modulo arithmetic.
        ldr     r0, [r4, #0x18]
        ldr     r1, [r4, #0x1c]
        adds    r0, r0, r2
        adc     r1, r1, #0
        str     r0, [r4, #0x18]
        str     r1, [r4, #0x1c]
        mov     r2, r0, lsr #30
        mov     r0, r0, lsl #2
        orr     r1, r2, r1, lsl #2     @ Full u64 logical tick count = accumulated raw * 4.
        ldr     r2, [r4, #0x5c]
        add     r2, r2, #1
        str     r2, [r4, #0x5c]
#ifdef XNU_BOARD_CLOCK
        mrs     r6, cpsr
        bic     r6, r6, #0x80
        and     r5, r5, #0x80
        orr     r6, r6, r5
        msr     cpsr_c, r6
        pop     {r4-r6, pc}
dgt_clockread_unstable:
        mrs     r6, cpsr
        bic     r6, r6, #0x80
        and     r5, r5, #0x80
        orr     r6, r6, r5
        msr     cpsr_c, r6
        pop     {r4-r6, lr}
        mov     r0, #7
        b       dgt_fail
#else
        pop     {r4, pc}
#endif

        .org 0x800
dgt_stable_read:
        @ Installed Linux bounded read algorithm for unstable COUNT reads.
        @ r0=raw32, r1=0 on success / 1 on exhaustion; r4-r11 preserved.
        push    {r4, lr}
        load32  r12, 0x0208a028
        ldr     r0, [r12]
        ldr     r1, [r12]
        sub     r2, r1, r0
        cmp     r2, #1
        bls     .Lstable_second
        mov     r3, #5
.Lstable_retry:
        ldr     r0, [r12]
        ldr     r1, [r12]
        ldr     r2, [r12]
        sub     r4, r2, r1
        cmp     r4, #1
        bls     .Lstable_third
        sub     r4, r1, r0
        cmp     r4, #1
        bls     .Lstable_second
        cmp     r1, r0
        blo     .Lunstable
        cmp     r2, r1
        bhs     .Lstable_second
.Lunstable:
        subs    r3, r3, #1
        bne     .Lstable_retry
        mov     r0, r2
        mov     r1, #1
        pop     {r4, pc}
.Lstable_third:
        mov     r0, r2
        b       .Lstable_ok
.Lstable_second:
        mov     r0, r1
.Lstable_ok:
        mov     r1, #0
        pop     {r4, pc}

        .org 0xa00
dgt_report:
        @ One concentrated report for success and all software-detected errors.
        cpsid   aif
        load32  sp, 0x902a2900        @ Separate from reporter record/exception stacks.
        load32  r6, CODE + 0xc00
        load32  r7, DATA + 0x100
        mov     r0, #168              @ 21 fixed-width, 32-byte lines.
1:      ldr     r1, [r6], #4
        str     r1, [r7], #4
        subs    r0, r0, #1
        bne     1b
        load32  r6, CODE + 0xf00
        load32  r7, DATA + 0x108
        mov     r8, #21
2:      ldr     r0, [r6], #4
        load32  r1, DATA
        ldr     r1, [r1, r0]
        mov     r0, r7
        load32  r12, 0xffff01a0       @ Optional stable veneer to existing formatter.
        blx     r12
        add     r7, r7, #32
        subs    r8, r8, #1
        bne     2b
        load32  r6, DATA + 0x100
        load32  r7, 0x90008730
        mov     r8, #21
3:      mov     r0, r6
        mov     r1, r7
        load32  r12, 0xffff01b0       @ Optional stable veneer to existing renderer.
        blx     r12
        add     r6, r6, #32
        load32  r0, 0x8700
        add     r7, r7, r0
        subs    r8, r8, #1
        bne     3b
        dsb     sy
        load32  r12, 0x0510000c
        mov     r2, #1
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
4:      subs    r3, r3, #1
        bne     4b
        load32  r12, 0x04700090
        str     r2, [r12]
        dsb     sy
5:      b       5b

        .macro line text
        .ascii "\text"
        .ascii "00000000               "
        .byte 0
        .endm
        .org 0xc00
        line "DGT1:   "
        line "STATE:  "
        line "STATUS: "
        line "ENABLE: "
        line "DIV:    "
        line "RAW A:  "
        line "RAW B:  "
        line "RAW LA: "
        line "RAW LB: "
        line "TICK AL:"
        line "TICK AH:"
        line "TICK BL:"
        line "TICK BH:"
        line "SEC D:  "
        line "USEC D: "
        line "NS N:   "
        line "NS D:   "
        line "TIME S: "
        line "TIME US:"
        line "RETURN: "
        line "READS:  "
        .org 0xf00
        .word 4, 0, 8, 0xc, 0x10, 0x20, 0x24, 0x38, 0x3c
        .word 0x28, 0x2c, 0x30, 0x34, 0x40, 0x44, 0x48, 0x4c
        .word 0x50, 0x54, 0x58, 0x5c
        .org 4096
