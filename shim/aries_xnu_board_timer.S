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


#ifdef XNU_VM_MEM_DYN
        @ MB3 dynamic page-queue checker, placed in the unused timer-page gap.
        @ Entry at 0x813f6680 from the report snapshot; r4=STATE, r10=phase,
        @ r11=return LR. Only bounded reads of STATE, descriptors, active queue
        @ heads and timer-page code/tables occur; observed links are scalars.
        .equ MB_STATE, 0x813fb400
        .equ MB_DESC,  0xc0016000
        .equ MB_QUEUE, 0x80435a74
        .equ MB_LAST,  0x813fb800
        .equ MB_FIRST, 0x813fba00
        .equ MB_WORK,  0x813fbc00
        .equ MB_FWORDS, 0x813f6e80
        .equ MB_FAILCOOKIE, 0x33444d56

        .org 0x680
mb_dyn_entry:
        b       mb_dyn_body

mb_dyn_capture:
        str     r12, [r4, #0x8c]
        str     r2, [r4, #0x90]
        str     r0, [r4, #0x94]
        str     r1, [r4, #0x98]
        ldr     r12, [r4, #0x74]
        str     r12, [r4, #0x9c]
        dsb     sy
        load32  r12, MB_FAILCOOKIE
        str     r12, [r4, #0xa0]
        @ Same final stop as mb_fail, then the pinned error-report gate.
        mov     r0, r3
        load32  r4, MB_STATE
        str     r0, [r4]
        mov     r1, #0
        str     r1, [r4, #0x78]
        load32  r12, 0x813f8f00
        bx      r12

mb_dyn_body:
mb_dyn_snapshot:
        mov     r0, #0
        str     r0, [r4, #0x74]         @ BAD SLOT = 0 before dynamic checks
        load32  r12, MB_WORK
        str     r10, [r12, #0x24]       @ phase for the final B-only fields

        @ Derive colors from the raw geometry sampled at A: zero means 32 and
        @ values above 128 saturate at 128; the result must be a power of two.
        ldr     r5, [r4, #0x7c]
        cmp     r5, #0
        moveq   r5, #32
        cmp     r5, #128
        movhi   r5, #128                @ r5 = colors
        sub     r1, r5, #1
        and     r0, r5, r1              @ residual = colors & (colors-1)
        add     r2, r4, #0x7c           @ compared field address
        mov     r1, #0
        cmp     r0, r1
        bne     mb_site_0
        sub     r1, r5, #1              @ expected MASK = colors-1
        ldr     r0, [r4, #0x80]
        add     r2, r4, #0x80
        cmp     r0, r1
        bne     mb_site_1
        mov     r6, r1                  @ r6 = validated mask
        mov     r1, r5, lsl #2          @ expected REFILL = 4*colors
        ldr     r0, [r4, #0x84]
        add     r2, r4, #0x84
        cmp     r0, r1
        bne     mb_site_2
        @ The fixed six-page allocation window removes max(8, 4*colors) pages.
        cmp     r5, #1
        moveq   r1, #8
        str     r1, [r4, #0xa4]         @ BATCH report field
        load32  r12, MB_WORK
        str     r5, [r12, #0x1c]        @ colors
        str     r6, [r12, #0x20]        @ mask
        str     r1, [r12, #0x18]        @ batch
        cmp     r10, #0
        bne     mbd_b_counts
        load32  r0, 7008                @ expected free at snapshot A
        mov     r2, #0
        mov     r3, #0
        b       mbd_store_exp
mbd_b_counts:
        load32  r0, 7008
        sub     r0, r0, r1              @ expected free at snapshot B
        sub     r2, r1, #6              @ expected held
        mov     r3, #6                  @ expected used
mbd_store_exp:
        str     r0, [r12, #0x00]
        str     r2, [r12, #0x04]
        str     r3, [r12, #0x08]

        @ Clear the per-color first/last tables for the active bucket count.
        load32  r2, MB_LAST
        load32  r3, MB_FIRST
        mov     r1, #0
        mov     r12, r5
mbd_clear:
        str     r1, [r2], #4
        str     r1, [r3], #4
        subs    r12, r12, #1
        bne     mbd_clear

        mov     r5, #0                  @ actual free count
        mov     r10, #0                 @ actual held count
        mov     r7, #0                  @ zero-based descriptor index
        load32  r8, MB_DESC
        load32  r9, 0x854a0
        and     r9, r9, r6              @ current color = PPN & mask

mbd_loop:
        add     r0, r7, #1
        str     r0, [r4, #0x74]         @ one-based slot for failure capture
        ldr     r0, [r8, #28]
        cmp     r0, #0x30000
        beq     mbd_free
        cmp     r0, #0x40000
        beq     mbd_held
        load32  r1, 0x10001
        add     r2, r8, #28
        cmp     r0, r1
        bne     mb_site_3
        b       mbd_next                @ valid USED page
mbd_held:
        add     r10, r10, #1
        b       mbd_next
mbd_free:
        add     r5, r5, #1
        load32  r12, MB_FWORDS
        mov     r3, #7
mbd_wloop:
        ldr     r2, [r12], #4           @ descriptor offset
        ldr     r0, [r8, r2]            @ actual fixed word
        ldr     r1, [r12], #4           @ expected fixed word
        add     r2, r8, r2              @ compared address
        cmp     r0, r1
        bne     mb_site_4
        subs    r3, r3, #1
        bne     mbd_wloop

        @ Verify the free doubly-linked lists with per-color first/last tables.
        load32  r3, MB_LAST
        ldr     r2, [r3, r9, lsl #2]    @ previous index+1 for this color, or 0
        load32  r12, MB_QUEUE
        add     r12, r12, r9, lsl #3    @ head = QUEUE + 8*color
        cmp     r2, #0
        bne     mbd_has_prev
        load32  r3, MB_FIRST
        add     r1, r7, #1
        str     r1, [r3, r9, lsl #2]    @ first node for this color
        ldr     r0, [r8]                @ node word0
        mov     r1, r12                 @ expected head
        mov     r2, r8
        cmp     r0, r1
        bne     mb_site_5
        b       mbd_set_last
mbd_has_prev:
        str     r2, [r4, #0x74]         @ slot = previous node (this comparison)
        sub     r2, r2, #1
        add     r2, r2, r2, lsl #2
        lsl     r2, r2, #3
        load32  r3, MB_DESC
        add     r3, r3, r2              @ r3 = previous node address
        ldr     r0, [r3, #4]            @ actual previous node word1
        mov     r1, r8                  @ expected current node address
        add     r2, r3, #4
        cmp     r0, r1
        bne     mb_site_6
        add     r0, r7, #1
        str     r0, [r4, #0x74]         @ slot = current descriptor
        ldr     r0, [r8]                @ actual node word0
        mov     r1, r3                  @ expected previous node address
        mov     r2, r8
        cmp     r0, r1
        bne     mb_site_7
mbd_set_last:
        load32  r3, MB_LAST
        add     r0, r7, #1
        str     r0, [r3, r9, lsl #2]
mbd_next:
        add     r8, r8, #40
        add     r7, r7, #1
        add     r9, r9, #1
        and     r9, r9, r6
        load32  r1, 7008
        cmp     r7, r1
        blo     mbd_loop

        @ Persist tallies; used follows from the validated three-state partition.
        load32  r12, MB_WORK
        str     r5, [r12, #0x0c]        @ actual free
        str     r10, [r12, #0x10]       @ actual held
        load32  r0, 7008
        sub     r0, r0, r5
        sub     r0, r0, r10
        str     r0, [r12, #0x14]        @ actual used
        ldr     r5, [r12, #0x1c]        @ colors

        @ Counts are part of the contract: (free, held, used).
        mov     r0, #1
        str     r0, [r4, #0x74]
        ldr     r1, [r12, #0x00]
        ldr     r0, [r12, #0x0c]
        mov     r2, #0
        cmp     r0, r1
        bne     mb_site_8
        mov     r0, #2
        str     r0, [r4, #0x74]
        ldr     r1, [r12, #0x04]
        ldr     r0, [r12, #0x10]
        mov     r2, #0
        cmp     r0, r1
        bne     mb_site_9
        mov     r0, #3
        str     r0, [r4, #0x74]
        ldr     r1, [r12, #0x08]
        ldr     r0, [r12, #0x14]
        mov     r2, #0
        cmp     r0, r1
        bne     mb_site_10
        @ Complete the end-of-bucket links and both head sentinels.
        mov     r7, #0
mbd_kloop:
        load32  r12, MB_QUEUE
        add     r12, r12, r7, lsl #3    @ head
        load32  r3, MB_LAST
        ldr     r0, [r3, r7, lsl #2]    @ last index+1, 0 if empty
        load32  r3, MB_FIRST
        ldr     r3, [r3, r7, lsl #2]    @ first index+1
        cmp     r0, #0
        bne     mbd_nonempty
        mov     r2, #0
        str     r2, [r4, #0x74]         @ sentinel failures use slot 0
        ldr     r0, [r12]               @ head.word0
        mov     r1, r12                 @ empty bucket expects head both ways
        mov     r2, r12
        cmp     r0, r1
        bne     mb_site_11
        ldr     r0, [r12, #4]
        add     r2, r12, #4
        cmp     r0, r1
        bne     mb_site_12
        b       mbd_knext
mbd_nonempty:
        str     r0, [r4, #0x74]         @ slot = last descriptor index+1
        @ Last node's word1 must point back to the head sentinel.
        sub     r2, r0, #1
        add     r2, r2, r2, lsl #2
        lsl     r2, r2, #3
        load32  r1, MB_DESC
        add     r2, r1, r2              @ last node address
        ldr     r0, [r2, #4]
        add     r2, r2, #4
        mov     r1, r12
        cmp     r0, r1
        bne     mb_site_13
        @ head.word0 must be the last node address.
        mov     r2, #0
        str     r2, [r4, #0x74]
        load32  r2, MB_LAST
        ldr     r2, [r2, r7, lsl #2]
        sub     r2, r2, #1
        add     r2, r2, r2, lsl #2
        lsl     r2, r2, #3
        load32  r1, MB_DESC
        add     r1, r1, r2              @ expected last node address
        ldr     r0, [r12]               @ actual head.word0
        mov     r2, r12
        cmp     r0, r1
        bne     mb_site_14
        @ head.word1 must be the first node address.
        sub     r3, r3, #1
        add     r3, r3, r3, lsl #2
        lsl     r3, r3, #3
        load32  r1, MB_DESC
        add     r1, r1, r3              @ expected first node address
        ldr     r0, [r12, #4]           @ actual head.word1
        add     r2, r12, #4
        cmp     r0, r1
        bne     mb_site_15
mbd_knext:
        add     r7, r7, #1
        load32  r0, MB_WORK
        ldr     r0, [r0, #0x1c]
        cmp     r7, r0
        blo     mbd_kloop

        mov     r0, #0
        str     r0, [r4, #0x74]         @ clear BAD SLOT only after full pass
        load32  r12, MB_WORK
        ldr     r1, [r12, #0x24]        @ phase
        cmp     r1, #0
        beq     mbd_done
        ldr     r0, [r12, #0x10]
        str     r0, [r4, #0x54]         @ HELD at snapshot B
        ldr     r0, [r12, #0x14]
        str     r0, [r4, #0x58]         @ USED at snapshot B
mbd_done:
        ldr     r3, [r12, #0x0c]        @ return checked free count
        bx      r11

        @ Per-site capture stubs; literals are the exact CMP addresses.
mb_site_0:
        load32  r12, 0x813f6708
        mov     r3, #84
        b       mb_dyn_capture
mb_site_1:
        load32  r12, 0x813f671c
        mov     r3, #84
        b       mb_dyn_capture
mb_site_2:
        load32  r12, 0x813f6734
        mov     r3, #84
        b       mb_dyn_capture
mb_site_3:
        load32  r12, 0x813f6808
        mov     r3, #86
        b       mb_dyn_capture
mb_site_4:
        load32  r12, 0x813f683c
        mov     r3, #85
        b       mb_dyn_capture
mb_site_5:
        load32  r12, 0x813f6888
        mov     r3, #79
        b       mb_dyn_capture
mb_site_6:
        load32  r12, 0x813f68bc
        mov     r3, #80
        b       mb_dyn_capture
mb_site_7:
        load32  r12, 0x813f68d8
        mov     r3, #79
        b       mb_dyn_capture
mb_site_8:
        load32  r12, 0x813f694c
        mov     r3, #87
        b       mb_dyn_capture
mb_site_9:
        load32  r12, 0x813f6968
        mov     r3, #87
        b       mb_dyn_capture
mb_site_10:
        load32  r12, 0x813f6984
        mov     r3, #87
        b       mb_dyn_capture
mb_site_11:
        load32  r12, 0x813f69d0
        mov     r3, #88
        b       mb_dyn_capture
mb_site_12:
        load32  r12, 0x813f69e0
        mov     r3, #89
        b       mb_dyn_capture
mb_site_13:
        load32  r12, 0x813f6a14
        mov     r3, #80
        b       mb_dyn_capture
mb_site_14:
        load32  r12, 0x813f6a50
        mov     r3, #88
        b       mb_dyn_capture
mb_site_15:
        load32  r12, 0x813f6a78
        mov     r3, #89
        b       mb_dyn_capture

        .org 0xe80
mb_dyn_free_words:
        .word   8, 0
        .word   12, 0
        .word   16, 0xffffffff
        .word   20, 0xffffffff
        .word   24, 0
        .word   32, 0
        .word   36, 1
#endif

        .org 0xf00
        .word   0x42544d31            @ BTM1: callback ABI/layout contract.
        .word   0x813f6000, 0x853f6000, DATA
        .word   0, 0x100, 0x400, 0x600
        .word   13, 9, 4, 17
        .word   BOARD_TIMER_FAILURE_ADDRESS
        .org 0x1000
