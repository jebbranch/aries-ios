/* rf1: read-only printf preconditions in a separate bounded F0 controller.
 * No printf/state_init/CP15 write/VFP save. No return from FIQ.
 * Only the SL1 build branches to a private sink test after all checks pass.
 * Entry r0 = existing VM 64-byte frame, exactly equal to the entry SVC SP.
 * The observer owns the surrounding arm/disarm lifetime; this body returns.
 */
#if !defined(XNU_PRINTF_READINESS) || XNU_PRINTF_READINESS != 1
#error "Explicit XNU_PRINTF_READINESS=1 opt-in is required"
#endif
        .syntax unified
        .arch armv7-a
        .fpu neon
        .arm
        .section .text.aries_xnu_printf_readiness,"ax",%progbits
        .equ state, 0x813fa040
        .equ code, 0x813f9000
        .equ done, 0x31524459
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm
        .macro reject condition, number
        mov\condition r10, #\number
        b\condition readiness_fail
        .endm
        .macro read_equal name, address, field, expected, number
        load32  r7, \address
read_\name:
        ldr     r8, [r7]
        .if \field >= 0
        str     r8, [r4, #\field]
        .endif
        load32  r9, \expected
        cmp     r8, r9
        .Lguard_\name:
        reject ne, \number
        .endm

        @ First 0x800 bytes are filled by the image builder's immutable report.
        .org 0x800
readiness_entry:
        push    {r0-r12, lr}
read_cpsr:
        mrs     r12, cpsr              @ PUSH did not change entry flags/masks.
        push    {r12, lr}              @ Complete controller frame = 64 bytes.
        load32  r4, state
        mvn     r5, #0
        mov     r6, #23
        mov     r7, r4
.Linit_unknown:
        str     r5, [r7], #4
        subs    r6, r6, #1
        bne     .Linit_unknown
        mov     r5, #0
        str     r5, [r4, #0x28]        @ ERROR/ADDR/ACT/EXP/DONE = zero.
        str     r5, [r4, #0x2c]
        str     r5, [r4, #0x30]
        str     r5, [r4, #0x34]
        str     r5, [r4, #0x38]
        add     r5, sp, #64
        str     r5, [r4, #0x3c]        @ Entry SP is data, not a new pointer.
        add     r7, sp, #8
read_framearg:
        ldr     r6, [r7]               @ Original saved r0, not caller memory.
        str     r6, [r4, #0x40]
        ldr     r8, [sp]
        str     r8, [r4]
        adr     r7, read_cpsr
        mov     r9, #0x93
        and     r11, r8, #0xff
        cmp     r11, r9
.Lguard_cpsr:
        reject ne, 1                  @ Explicit F0/A32/SVC/I1 low-byte ABI.
read_mpidr:
        mrc     p15, 0, r8, c0, c0, 5
        str     r8, [r4, #4]
        adr     r7, read_mpidr
        mov     r9, #0
        and     r11, r8, #0xff
        cmp     r11, r9
.Lguard_mpidr:
        reject ne, 2
        add     r7, sp, #8             @ Failure address = saved r0 slot.
        mov     r8, r6
        mov     r9, r5
        cmp     r8, r9
.Lguard_framearg:
        reject ne, 3
        mov     r7, r6                 @ Subsequent address is caller-frame VA.
        mov     r9, #0
        tst     r8, #7
.Lguard_framealign:
        reject ne, 4
        load32  r9, 0x80005000
        cmp     r8, r9
.Lguard_framemin:
        reject lo, 5
        load32  r9, 0x82ffe000
        cmp     r8, r9
.Lguard_framemax:
        reject hi, 6
read_framecpsr:
        ldr     r8, [r7]               @ First caller dereference, after guards.
        str     r8, [r4, #0x44]
        mov     r9, #0x93
        and     r11, r8, #0xbf
        cmp     r11, r9
.Lguard_framecpsr:
        reject ne, 7                  @ F may vary; raw flags/A stay recorded.
        read_equal vm1, 0x902a2060, 0x48, 0, 8
        read_equal vmstate, 0x902a2064, 0x4c, 8, 9
        read_equal vmpc, 0x902a2068, 0x50, 0x800d8710, 10
        read_equal dgtstate, 0x902a2000, 0x54, 6, 11
        read_equal dgtstatus, 0x902a2004, 0x58, 0, 12
read_thread:
        mrc     p15, 0, r8, c13, c0, 4
        str     r8, [r4, #8]
        adr     r7, read_thread
        mov     r9, #0
        tst     r8, #3
.Lguard_threadalign:
        reject ne, 13
        load32  r9, 0x80000000
        cmp     r8, r9
.Lguard_threadmin:
        reject lo, 14
        load32  r9, 0x82fff000
        cmp     r8, r9
.Lguard_threadmax:
        reject hi, 15
        add     r7, r8, #0x5a0
read_tcount:
        ldr     r8, [r7]
        str     r8, [r4, #0x0c]
        mov     r9, #0
        cmp     r8, r9
.Lguard_tcount:
        reject ne, 16
        read_equal pcount, 0x80402e70, 0x10, 0, 17
        read_equal oscount, 0x80436950, 0x14, 0, 18
        read_equal lock, 0x80407ba4, 0x18, 0, 19
        read_equal cb0, 0x8003111c, 0x1c, 0xf000f8df, 20
        read_equal cb1, 0x80031120, 0x20, 0x813f8100, 21
read_fpexc:
        vmrs    r8, fpexc
        str     r8, [r4, #0x24]
        adr     r7, read_fpexc
        load32  r9, 0x40000000
        tst     r8, r9
.Lguard_fpexc:
        reject eq, 22
        load32  r8, done
        dmb     sy
ready_commit:
        str     r8, [r4, #0x38]
#ifdef XNU_SCREEN_SINK
        b       sink_test
#else
        b       readiness_return
#endif
readiness_fail:
        str     r10, [r4, #0x28]       @ First failure only; no further inputs read.
        str     r7, [r4, #0x2c]
        str     r8, [r4, #0x30]        @ Always raw ACT, including masked guards.
        str     r9, [r4, #0x34]
        dmb     sy
readiness_return:
        pop     {r12, lr}
        msr     cpsr_cxsf, r12
        pop     {r0-r12, lr}
        bx      lr
readiness_end:

#ifdef XNU_SCREEN_SINK
#include "aries_xnu_screen_sink.inc"
        .org    0xe80
        .asciz  "aries.xnu_sink=sl1"
        .org    0xea0
        .word   0x31474c53, 0x813f9b40, sink_end-sink_test, sink_result
        .word   sink_init-sink_test, sink_putc-sink_test, sink_flush-sink_test
        .word   sink_commit-sink_test
#else
        .org    0xe80
        .asciz  "aries.xnu_read=rf1"
#endif
        .org    0xec0
        .word 0x31524650, code, 0x853f9000, 0x813f9800, state, 23, done
        .word readiness_end-readiness_entry, ready_commit-readiness_entry
        .org    0xf00
        @ Exact read-PC/guard-PC pairs, in the ERRORS order 1..22.
        .word read_cpsr-readiness_entry+0x813f9800, .Lguard_cpsr-readiness_entry+0x813f9800
        .word read_mpidr-readiness_entry+0x813f9800, .Lguard_mpidr-readiness_entry+0x813f9800
        .word read_framearg-readiness_entry+0x813f9800, .Lguard_framearg-readiness_entry+0x813f9800
        .word read_framearg-readiness_entry+0x813f9800, .Lguard_framealign-readiness_entry+0x813f9800
        .word read_framearg-readiness_entry+0x813f9800, .Lguard_framemin-readiness_entry+0x813f9800
        .word read_framearg-readiness_entry+0x813f9800, .Lguard_framemax-readiness_entry+0x813f9800
        .word read_framecpsr-readiness_entry+0x813f9800, .Lguard_framecpsr-readiness_entry+0x813f9800
        .word read_vm1-readiness_entry+0x813f9800, .Lguard_vm1-readiness_entry+0x813f9800
        .word read_vmstate-readiness_entry+0x813f9800, .Lguard_vmstate-readiness_entry+0x813f9800
        .word read_vmpc-readiness_entry+0x813f9800, .Lguard_vmpc-readiness_entry+0x813f9800
        .word read_dgtstate-readiness_entry+0x813f9800, .Lguard_dgtstate-readiness_entry+0x813f9800
        .word read_dgtstatus-readiness_entry+0x813f9800, .Lguard_dgtstatus-readiness_entry+0x813f9800
        .word read_thread-readiness_entry+0x813f9800, .Lguard_threadalign-readiness_entry+0x813f9800
        .word read_thread-readiness_entry+0x813f9800, .Lguard_threadmin-readiness_entry+0x813f9800
        .word read_thread-readiness_entry+0x813f9800, .Lguard_threadmax-readiness_entry+0x813f9800
        .word read_tcount-readiness_entry+0x813f9800, .Lguard_tcount-readiness_entry+0x813f9800
        .word read_pcount-readiness_entry+0x813f9800, .Lguard_pcount-readiness_entry+0x813f9800
        .word read_oscount-readiness_entry+0x813f9800, .Lguard_oscount-readiness_entry+0x813f9800
        .word read_lock-readiness_entry+0x813f9800, .Lguard_lock-readiness_entry+0x813f9800
        .word read_cb0-readiness_entry+0x813f9800, .Lguard_cb0-readiness_entry+0x813f9800
        .word read_cb1-readiness_entry+0x813f9800, .Lguard_cb1-readiness_entry+0x813f9800
        .word read_fpexc-readiness_entry+0x813f9800, .Lguard_fpexc-readiness_entry+0x813f9800
        .org    0x1000
