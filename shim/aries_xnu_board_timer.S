/* CPU0 DGT decrementer callbacks; all values exposed to XNU use 27 MHz.
 * Requires the dgt1 divider/continuous-count configuration and a caller-owned
 * GIC edge-IRQ adapter. This page never enables/clears/resets the counter.
 */
        .syntax unified
        .arm
        .section .text.aries_xnu_board_timer,"ax",%progbits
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
        .equ TIMER, 0x0200a000
#ifndef BOARD_TIMER_FAILURE_ADDRESS
#define BOARD_TIMER_FAILURE_ADDRESS 0x813f4a00
#endif

        .org 0
board_get_decrementer:
        @ uint32_t callback(void). Preserve AAPCS callee-saved registers and I.
        push    {r4-r8, lr}
        mrs     r8, cpsr
        cpsid   i
        load32  r7, DATA
        ldr     r0, [r7, #0xc8]
        add     r0, r0, #1
        str     r0, [r7, #0xc8]
        mrc     p15, 0, r0, c0, c0, 5
        ands    r0, r0, #3
        movne   r0, #1
        bne     board_timer_fail
        load32  r5, TIMER
        ldr     r6, [r5, #0x24]       @ Actual local MATCH, including initial state.
        localcall board_local_count
        cmp     r1, #0
        movne   r0, #2
        bne     board_timer_fail
        str     r0, [r7, #0xe0]
        sub     r0, r6, r0            @ Signed modulo raw ticks until the compare.
        @ CNTV_TVAL's ABI is a signed 32-bit remaining interval. Saturate the
        @ multiplied result rather than allowing +2^31 to appear expired.
        cmp     r0, #0x20000000
        bge     .Lget_positive_saturated
        load32  r1, 0xe0000000
        cmp     r0, r1
        blt     .Lget_negative_saturated
        lsl     r0, r0, #2
        b       .Lget_result
.Lget_positive_saturated:
        mvn     r0, #0x80000000
        b       .Lget_result
.Lget_negative_saturated:
        mov     r0, #0x80000000
.Lget_result:
        str     r0, [r7, #0xe4]
        b       board_timer_return

        .org 0x100
board_set_decrementer:
        @ void callback(uint32_t dec_value). TVAL is signed; <=0 is due now.
        push    {r4-r8, lr}
        mrs     r8, cpsr
        cpsid   i
        mov     r4, r0
        load32  r7, DATA
        ldr     r0, [r7, #0xc4]
        add     r0, r0, #1
        str     r0, [r7, #0xc4]
        mov     r0, #0
        str     r0, [r7, #0xec]
        str     r4, [r7, #0xcc]
        mrc     p15, 0, r0, c0, c0, 5
        ands    r0, r0, #3
        movne   r0, #1
        bne     board_timer_fail
        mrc     p15, 0, r0, c13, c0, 4
        tst     r0, #3
        bne     .Lbad_cpu_data
        load32  r1, 0x80000000
        cmp     r0, r1
        blo     .Lbad_cpu_data
        load32  r1, 0x82fff000
        cmp     r0, r1
        bhi     .Lbad_cpu_data
        ldr     r0, [r0, #0x59c]
        tst     r0, #3
        bne     .Lbad_cpu_data
        load32  r1, 0x80000000
        cmp     r0, r1
        blo     .Lbad_cpu_data
        load32  r1, 0x82fff000
        cmp     r0, r1
        bhi     .Lbad_cpu_data
        str     r4, [r0, #0x70]       @ Original fallback's CPU_DECREMENTER contract.

        cmp     r4, #0
        movle   r4, #0
        movgt   r0, r4, lsr #2
        andgt   r1, r4, #3
        cmpgt   r1, #0
        addgt   r0, r0, #1            @ ceil(positive logical ticks / 4).
        cmp     r4, #0
        movle   r0, #0
        cmp     r0, #13               @ Linux write_delay(9)+4 minimum raw ticks.
        movlo   r0, #13
        mov     r4, r0
        str     r4, [r7, #0xd0]
        load32  r5, TIMER
        mov     r6, #4                @ Finite retries if a very short match is late.
.Lset_attempt:
        localcall board_local_count
        cmp     r1, #0
        movne   r0, #2
        bne     board_timer_fail
        str     r0, [r7, #0xd8]
        add     r0, r0, r4            @ Relative to LOCAL count, never private epoch.
        str     r0, [r7, #0xd4]
        str     r0, [r5, #0x24]       @ The only MMIO write in this page.
        dsb     sy
        localcall board_local_count
        cmp     r1, #0
        movne   r0, #2
        bne     board_timer_fail
        str     r0, [r7, #0xdc]
        ldr     r1, [r7, #0xd4]
        sub     r0, r1, r0
        cmp     r0, #9                @ Linux rejects an alarm within write_delay.
        bgt     .Lset_accepted
        ldr     r0, [r7, #0xe8]
        add     r0, r0, #1
        str     r0, [r7, #0xe8]
        subs    r6, r6, #1
        bne     .Lset_attempt
        mov     r0, #4
        b       board_timer_fail
.Lset_accepted:
        mov     r0, #1
        str     r0, [r7, #0xec]
        b       board_timer_return
.Lbad_cpu_data:
        mov     r0, #3
        b       board_timer_fail

        .org 0x400
board_local_count:
        @ Same 17-read bounded stabilization as installed Linux, local bank.
        @ r0=value, r1=0 success/1 exhausted; preserves r4-r11, including masks.
        push    {r4, lr}
        load32  r12, TIMER + 0x28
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
        mov     r1, #0
        pop     {r4, pc}
.Lstable_second:
        mov     r0, r1
        mov     r1, #0
        pop     {r4, pc}

        .org 0x600
board_timer_fail:
        @ The common failure sink receives a board error code in r0. Unwind
        @ the callback and restore only I before entering the bounded report.
        str     r0, [r7, #0xc0]
        mrs     r1, cpsr
        bic     r1, r1, #0x80
        and     r2, r8, #0x80
        orr     r1, r1, r2
        msr     cpsr_c, r1
        pop     {r4-r8, lr}
        load32  r12, BOARD_TIMER_FAILURE_ADDRESS
        bx      r12

        .org 0x650
board_timer_return:
        mrs     r1, cpsr
        bic     r1, r1, #0x80
        and     r2, r8, #0x80
        orr     r1, r1, r2
        msr     cpsr_c, r1
        pop     {r4-r8, pc}

        .org 0xf00
        .word   0x42544d31            @ BTM1: callback ABI/layout contract.
        .word   0x813f6000, 0x853f6000, DATA
        .word   0, 0x100, 0x400, 0x600
        .word   13, 9, 4, 17
        .word   BOARD_TIMER_FAILURE_ADDRESS
        .org 0x1000
