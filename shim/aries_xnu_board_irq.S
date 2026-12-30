/* Bounded CPU0 diagnostic deadline / IRQ17 service, before kernel_bootstrap.
 * GIC group and controls remain unchanged. No CNTV, FIQ, SGI send or timer reset.
 */
        .syntax unified
        .arm
        .section .text.aries_xnu_board_irq,"ax",%progbits
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm
        .macro localcall target
        adr     lr, 1f
        b       \target
1:
        .endm
        .equ CODE, 0x813f7000
        .equ DATA, 0x902a2000
        .equ DIST, 0x02000000
        .equ CPU, 0x02002000
        .equ BIT17, 0x00020000

        .org 0
board_irq_setup:
        push    {r0-r12, lr}
        mrs     r0, cpsr
        push    {r0, r1}
        cpsid   i
        load32  r4, DATA
        add     r1, r4, #0x400
        mov     r2, #0
        mov     r3, #38              @ Also clear setup diagnostics and the pre-write sample.
1:      str     r2, [r1], #4
        subs    r3, r3, #1
        bne     1b
        str     r0, [r4, #0x464]
        and     r1, r0, #0x9f
        cmp     r1, #0x93             @ SVC with IRQ already masked.
        movne   r0, #1
        bne     board_irq_fail
        mrc     p15, 0, r0, c0, c0, 5
        ands    r0, r0, #3
        movne   r0, #1
        bne     board_irq_fail
        load32  r5, DIST
        load32  r6, CPU
        ldr     r0, [r5]
        str     r0, [r4, #0x420]
        tst     r0, #1
        moveq   r0, #2
        beq     board_irq_fail
        ldr     r0, [r6]
        str     r0, [r4, #0x424]
        and     r1, r0, #0x1f
        cmp     r1, #1                @ Reject FIQEn/AckCtl/CBPR changes or disabled view.
        movne   r0, #2
        bne     board_irq_fail
        ldr     r0, [r5, #0x80]
        str     r0, [r4, #0x428]      @ Record only, never rewrite security/group.
        ldr     r0, [r5, #0x104 - 4]
        str     r0, [r4, #0x434]
        ldr     r0, [r5, #0x200]
        str     r0, [r4, #0x438]
        ldr     r0, [r6, #4]
        str     r0, [r4, #0x474]
        ldr     r7, [r5, #4]
        str     r7, [r4, #0x430]
        and     r7, r7, #31
        add     r7, r7, #1            @ Exactly 1..32 implemented 32-ID banks.
        mov     r8, #0
        mvn     r9, #0
2:      add     r10, r5, r8, lsl #2
        ldr     r0, [r10, #0x300]
        cmp     r0, #0                @ Do not fabricate EOI for inherited active IDs.
        strne   r0, [r4, #0x42c]
        movne   r0, #3
        bne     board_irq_fail
        str     r9, [r10, #0x180]     @ Deliberate whole-controller source isolation.
        dsb     sy
        ldr     r0, [r10, #0x100]
        mov     r11, r0              @ Preserve the unmasked readback for a failure.
        cmp     r8, #0
        moveq   r0, r0, lsr #16
        moveq   r0, r0, lsl #16       @ SGIs can be permanently enabled.
.Lisolation_guard:
        cmp     r0, #0
        movne   r0, #4
        bne     .Lisolation_failure
        add     r8, r8, #1
        cmp     r8, r7
        blo     2b
        @ Suppress unavoidable enabled SGIs by priority >= the PMR threshold.
        ldr     r1, [r5, #0x40c]      @ Ordinary priority read; never ACK an interrupt.
        str     r1, [r4, #0x494]      @ Fourth SGI word before any priority writes.
        load32  r0, 0xf0f0f0f0
        str     r0, [r5, #0x400]
        str     r0, [r5, #0x404]
        str     r0, [r5, #0x408]
        str     r0, [r5, #0x40c]
        add     r8, r5, #0x400
        mov     r9, #4
3:      ldr     r1, [r8], #4
.Lsgi_priority_guard:
        cmp     r1, r0
        movne   r0, #4
        bne     .Lsgi_priority_failure
        subs    r9, r9, #1
        bne     3b
        ldr     r0, [r5, #0x410]
        bic     r0, r0, #0xff00
        orr     r0, r0, #0xa000
        str     r0, [r5, #0x410]
        ldr     r0, [r5, #0x410]
        str     r0, [r4, #0x43c]
        and     r0, r0, #0xff00
.Lirq_priority_guard:
        cmp     r0, #0xa000
        movne   r0, #4
        bne     .Lirq_priority_failure
        ldr     r0, [r5, #0xc04]
        orr     r0, r0, #8
        str     r0, [r5, #0xc04]
        ldr     r0, [r5, #0xc04]
        str     r0, [r4, #0x440]
.Lconfig_guard:
        tst     r0, #8
        moveq   r0, #4
        beq     .Lconfig_failure
        mov     r0, #BIT17
        dsb     sy
        str     r0, [r5, #0x280]      @ Disabled source, CPU I=1, then clear stale pending.
        mov     r0, #0xf0
        str     r0, [r6, #4]
        dsb     sy
        ldr     r0, [r6, #4]
        str     r0, [r4, #0x478]
        and     r0, r0, #0xff
.Lpmr_guard:
        cmp     r0, #0xf0
        movne   r0, #4
        bne     .Lpmr_failure
        mov     r0, #1
        str     r0, [r4, #0x404]
        load32  r0, 0x813f8a00       @ Explicit shim message, not an invented XNU log.
        load32  r12, 0x813f8900
        blx     r12
        pop     {r0, r1}
        msr     APSR_nzcvq, r0
        pop     {r0-r12, lr}
        ldr     pc, [pc, #-4]         @ Original BLX would return Thumb at8786.
        .word   0x800d8787

        @ Preserve the original failure predicates and existing readback values.
        @ The sole extra MMIO read is the pre-write SGI sample above.
        .org 0x300
.Lisolation_failure:
        adr     r0, .Lisolation_guard
        add     r1, r10, #0x100
        mov     r2, r11
        mov     r3, #0
        mvn     r9, #0
        cmp     r8, #0
        lsleq   r9, r9, #16
        b       .Lsetup_readback_failure
.Lsgi_priority_failure:
        adr     r0, .Lsgi_priority_guard
        mov     r2, r1
        sub     r1, r8, #4
        load32  r3, 0xf0f0f0f0
        mvn     r9, #0
        b       .Lsetup_readback_failure
.Lirq_priority_failure:
        adr     r0, .Lirq_priority_guard
        add     r1, r5, #0x410
        ldr     r2, [r4, #0x43c]
        mov     r3, #0xa000
        mov     r9, #0xff00
        b       .Lsetup_readback_failure
.Lconfig_failure:
        adr     r0, .Lconfig_guard
        add     r1, r5, #0xc00
        add     r1, r1, #4
        ldr     r2, [r4, #0x440]
        mov     r3, #8
        mov     r9, #8
        b       .Lsetup_readback_failure
.Lpmr_failure:
        adr     r0, .Lpmr_guard
        add     r1, r6, #4
        ldr     r2, [r4, #0x478]
        mov     r3, #0xf0
        mov     r9, #0xff
.Lsetup_readback_failure:
        add     r12, r4, #0x480
        stmia   r12, {r0-r3, r9}     @ guard PC, MMIO address, raw got, expected, mask.
        mov     r0, #4
        b       board_irq_fail

        .org 0x400
board_irq_entry:
        @ Hardware IRQ mode has banked SP/LR and SPSR. No mode switch/VFP use.
        load32  sp, 0x813fc000
        push    {r0-r12, lr}
        mrs     r0, spsr
        push    {r0, r1}              @ 64-byte aligned full integer exception frame.
        load32  r4, DATA
        str     r0, [r4, #0x468]
        load32  r5, CPU
        ldr     r6, [r5, #0xc]        @ Side-effecting ACK: preserve this exact token.
        ubfx    r0, r6, #0, #10
        cmp     r0, #17
        bne     .Lunexpected_irq
        ldr     r7, [r4, #0x408]
        cmp     r7, #2
        movhs   r0, #7
        bhs     board_irq_fail
        add     r0, r4, r7, lsl #2
        str     r6, [r0, #0x410]
        load32  r12, 0x8000803c      @ Real original getdec dispatch to CPUData+74.
        blx     r12
        str     r0, [r4, #0x47c]
        cmp     r0, #0
        movgt   r0, #8
        bgt     board_irq_fail
        load32  r12, 0x80007ff8      @ Real original clock dispatch to CPUData+80.
        blx     r12
        cmp     r7, #0
        add     r2, r4, #0x400
        addeq   r2, r2, #0x54
        addne   r2, r2, #0x5c
        stmia   r2, {r0, r1}
        ldr     r0, [r4, #0xe0]
        add     r1, r4, r7, lsl #2
        str     r0, [r1, #0x418]
        add     r7, r7, #1
        str     r7, [r4, #0x408]
        dsb     sy
        str     r6, [r5, #0x10]       @ EOI the raw token just ACKed, never an invented17.
        dsb     sy
        ldr     r0, [r4, #0x40c]
        add     r0, r0, #1
        str     r0, [r4, #0x40c]
        pop     {r0, r1}
        msr     spsr_cxsf, r0
        pop     {r0-r12, lr}
        subs    pc, lr, #4            @ Exact A32/Thumb interrupted state from SPSR.
.Lunexpected_irq:
        load32  r1, 1020
        cmp     r0, r1
        strlo   r6, [r5, #0x10]       @ No EOI for architecturally spurious/reserved IDs.
        dsb     sy
        mov     r0, #7
        b       board_irq_fail

        .org 0x600
board_irq_complete:
        cpsid   i
        load32  sp, DATA + 0x900
        load32  r4, DATA
        ldr     r0, [r4, #0x404]
        cmp     r0, #1
        movne   r0, #5
        bne     board_irq_fail
        mov     r0, #2
        str     r0, [r4, #0x404]
        @ Runtime callback installation must be the original arm_init stores.
        mrc     p15, 0, r5, c13, c0, 4
        ldr     r5, [r5, #0x59c]
        ldr     r0, [r5, #0x80]
        str     r0, [r4, #0x444]
        load32  r1, 0x813f4700
        cmp     r0, r1
        movne   r0, #5
        bne     board_irq_fail
        ldr     r0, [r5, #0x74]
        str     r0, [r4, #0x448]
        load32  r1, 0x813f6000
        cmp     r0, r1
        movne   r0, #5
        bne     board_irq_fail
        ldr     r0, [r5, #0x78]
        str     r0, [r4, #0x44c]
        load32  r1, 0x813f6100
        cmp     r0, r1
        movne   r0, #5
        bne     board_irq_fail
        ldr     r0, [r4, #0x5c]
        str     r0, [r4, #0x450]
        mov     r6, #1
.Lnew_deadline:
        cpsid   i
        @ Fresh diagnostic deadline through the real timer_resync consumer.
        @ +108/10C=now+10ms, +D8/DC=0 and +110 bit1=0 choose that deadline.
        load32  r12, 0x80007ff8
        blx     r12
        load32  r2, 270000
        adds    r0, r0, r2
        adc     r1, r1, #0
        str     r0, [r5, #0x108]
        str     r1, [r5, #0x10c]
        mov     r0, #0
        str     r0, [r5, #0xd8]
        str     r0, [r5, #0xdc]
        ldrb    r0, [r5, #0x110]
        bic     r0, r0, #2
        strb    r0, [r5, #0x110]
        load32  r12, 0x800d5f55
        blx     r12
        cpsid   i                     @ Original helper restores its caller's I.
        ldr     r0, [r4, #0xc0]
        cmp     r0, #0
        movne   r0, #6
        bne     board_irq_fail
        load32  r12, 0x8000803c
        blx     r12
        cmp     r0, #0
        movle   r0, #6
        ble     board_irq_fail
        load32  r12, DIST
        mov     r0, #BIT17
        str     r0, [r12, #0x100]
        dsb     sy
        mov     r7, #0x01000000       @ Finite CPU loop; no WFI/hang-only wait.
        cpsie   i
.Lwait_irq:
        ldr     r0, [r4, #0x408]
        cmp     r0, r6
        bhs     .Lgot_irq
        subs    r7, r7, #1
        bne     .Lwait_irq
        cpsid   i
        mov     r0, #9
        b       board_irq_fail
.Lgot_irq:
        cpsid   i
        mov     r0, #BIT17
        str     r0, [r12, #0x180]
        dsb     sy
        cmp     r6, #2
        beq     .Ltwo_irqs
        add     r6, r6, #1
        b       .Lnew_deadline
.Ltwo_irqs:
        @ Masked window with a third fresh alarm must not enter the handler.
        load32  r0, 27000            @ 1ms diagnostic compare via original wrapper.
        load32  r12, 0x80008058
        blx     r12
        load32  r7, 0x100000
        cpsie   i
1:      load32  r12, 0x8000803c
        blx     r12
        cmp     r0, #0
        ble     2f                   @ Mask test requires actual timer expiry.
        subs    r7, r7, #1
        bne     1b
        cpsid   i
        mov     r0, #10
        b       board_irq_fail
2:      cpsid   i
        ldr     r0, [r4, #0x408]
        str     r0, [r4, #0x46c]
        cmp     r0, #2
        movne   r0, #10
        bne     board_irq_fail
        ldr     r0, [r4, #0x40c]
        cmp     r0, #2
        movne   r0, #10
        bne     board_irq_fail
        ldr     r0, [r4, #0x454]
        ldr     r1, [r4, #0x458]
        ldr     r2, [r4, #0x45c]
        ldr     r3, [r4, #0x460]
        subs    r2, r2, r0
        sbcs    r3, r3, r1
        movlo   r0, #10
        blo     board_irq_fail
        orrs    r2, r2, r3
        moveq   r0, #10
        beq     board_irq_fail
        ldr     r0, [r4, #0x418]
        ldr     r1, [r4, #0x41c]
        subs    r0, r1, r0
        cmp     r0, #0
        movle   r0, #10
        ble     board_irq_fail
        ldr     r0, [r4, #0x5c]
        ldr     r1, [r4, #0x450]
        sub     r0, r0, r1
        cmp     r0, #4
        movlo   r0, #10
        blo     board_irq_fail
        load32  r5, DIST
        ldr     r0, [r5, #0x100]
        tst     r0, #BIT17
        movne   r0, #10
        bne     board_irq_fail
        ldr     r0, [r5, #0x80]
        ldr     r1, [r4, #0x428]
        cmp     r0, r1
        movne   r0, #10
        bne     board_irq_fail
        mov     r0, #3
        str     r0, [r4, #0x404]
        b       board_irq_report

        .org 0x980
board_irq_fail:
        cpsid   i
        load32  r4, DATA
        str     r0, [r4, #0x400]
        load32  r1, DIST
        mov     r2, #BIT17
        str     r2, [r1, #0x180]
        dsb     sy
        b       board_irq_report

        .org 0x9c0
board_timer_failure:
        mov     r0, #6
        b       board_irq_fail

        .org 0xa00
board_irq_report:
        cpsid   aif
        load32  sp, DATA + 0x900
        @ Remove the old variable-pitch live log behind the fixed report.
        @ Top400 pixel rows only: far below DATA at framebuffer+2A2000.
        load32  r0, 0x90000000
        load32  r1, (720 * 400 * 3 / 4)
        mov     r2, #0
0:      str     r2, [r0], #4
        subs    r1, r1, #1
        bne     0b
        load32  r6, CODE + 0xc00
        load32  r7, DATA + 0x100
        mov     r0, #168
1:      ldr     r1, [r6], #4
        str     r1, [r7], #4
        subs    r0, r0, #1
        bne     1b
        @ Only setup readback failures replace nine existing report rows.
        @ Change labels before formatting so their eight value bytes remain
        @ owned by the original high-vector hex formatter.
        mov     r9, #0
        load32  r4, DATA
        ldr     r0, [r4, #0x400]
        cmp     r0, #4
        bne     .Lreport_labels_ready
        ldr     r0, [r4, #0x404]
        cmp     r0, #0
        bne     .Lreport_labels_ready
        mov     r9, #1
        load32  r0, CODE + 0xfb0
        load32  r1, DATA + 0x180
        mov     r2, #9
.Lreport_failure_labels:
        ldr     r3, [r0], #4
        str     r3, [r1]
        ldr     r3, [r0], #4
        str     r3, [r1, #4]
        add     r1, r1, #32
        subs    r2, r2, #1
        bne     .Lreport_failure_labels
.Lreport_labels_ready:
        load32  r6, CODE + 0xf00
        load32  r7, DATA + 0x108
        mov     r8, #21
2:      ldr     r0, [r6], #4
        cmp     r9, #0
        beq     .Lreport_field_ready
        cmp     r8, #17             @ Rows4..12 use setup diagnostics and snapshots.
        bhi     .Lreport_field_ready
        cmp     r8, #9
        blo     .Lreport_field_ready
        rsb     r0, r8, #17
        load32  r1, CODE + 0xf58
        ldr     r0, [r1, r0, lsl #2]
.Lreport_field_ready:
        load32  r1, DATA
        ldr     r1, [r1, r0]
        mov     r0, r7
        load32  r12, 0xffff01a0
        blx     r12
        add     r7, r7, #32
        subs    r8, r8, #1
        bne     2b
        load32  r6, DATA + 0x100
        load32  r7, 0x90008730
        mov     r8, #21
3:      mov     r0, r6
        mov     r1, r7
        load32  r12, 0xffff01b0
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
        line "IRQ1:   "
        line "STATE:  "
        line "IRQS:   "
        line "EOIS:   "
        line "TOKEN A:"
        line "TOKEN B:"
        line "RAW A:  "
        line "RAW B:  "
        line "CLOCK:  "
        line "GETDEC: "
        line "SETDEC: "
        line "READS:  "
        line "TIMERR: "
        line "DGT1:   "
        line "MASKED: "
        line "GROUP:  "
        line "CPU CTL:"
        line "DISTCTL:"
        line "CONFIG: "
        line "PRIOR:  "
        line "EXPIRED:"
        .org 0xf00
        .word 0x400,0x404,0x408,0x40c,0x410,0x414,0x418,0x41c
        .word 0x444,0x448,0x44c,0x5c,0xc0,4,0x46c,0x428,0x424,0x420,0x440,0x43c,0x47c
        .org 0xf58
        .word 0x480,0x484,0x488,0x48c,0x490,0x494,0x434,0x438,0x42c
        .org 0xf80
        .word 0x42524931, CODE, 0x853f7000, DATA
        .word 0,0x400,0x600,0x980,0xa00,0x813fc000
        .org 0xfb0
        .ascii "FAIL AT:MMIO:   GOT:    EXPECT: MASK:   "
        .ascii "PRE SGI:ENAB:   PEND:   ACTIVE: "
        .org 0x1000
