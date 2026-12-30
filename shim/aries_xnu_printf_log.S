/* One explicit ARIES test call to original printf(_version), screen callback.
 * Entry A32: r0 = original VM caller's 64-byte frame, also current SP.
 * Return to vm1 with the complete controller entry context restored. Labels
 * and terminal reporting belong to the separate VM reporter, not this body.
 */
        .syntax unified
        .arch armv7-a
        .fpu neon
        .arm
        .section .text.aries_xnu_printf_log,"ax",%progbits
        .equ STATE, 0x813fa040
        .equ LOG, 0x813fa000
        .equ VM, 0x902a2000
        .equ MAGIC, 0x314c5250
        .macro load32 reg, value
        movw    \reg, #:lower16:\value
        movt    \reg, #:upper16:\value
        .endm
        .macro localcall target
        .word 0xeb000000 | (((\target - . - 8) >> 2) & 0x00ffffff)
        .endm
        .macro logcheck offset, value, error
        ldr     r0, [r5, #\offset]
        cmp     r0, #\value
        addne   r1, r5, #\offset
        movne   r0, #\error
        bne     .Lerror_fp
        .endm

printf_log_entry:
        push    {r0-r12, lr}
        mrs     r12, cpsr
        push    {r12, lr}
#ifdef XNU_PRINTF_ENTRY_DIAGNOSTICS
        /* Private caller-stack record survives INIT without shared-state writes.
         * VM reads these words at its controller-call SP minus 80 after return. */
        sub     sp, sp, #16
        str     r12, [sp]
        mvn     r1, #0
        str     r1, [sp, #4]          /* MPIDR remains unread on CPSR rejection. */
        mov     r1, #1
        str     r1, [sp, #8]
        load32  r1, 0x32474944
        str     r1, [sp, #12]
#endif
        and     r1, r12, #0xdf
        cmp     r1, #0xd3            /* CPU0 SVC, I/F already masked. */
#ifdef XNU_PRINTF_ENTRY_DIAGNOSTICS
        bne     .Ldiag_cpsr_rejected
#else
        bne     .Lreturn
#endif
        mrc     p15, 0, r1, c0, c0, 5
#ifdef XNU_PRINTF_ENTRY_DIAGNOSTICS
        str     r1, [sp, #4]          /* Preserve the full existing read. */
#endif
        ubfx    r1, r1, #0, #8
        cmp     r1, #0
#ifdef XNU_PRINTF_ENTRY_DIAGNOSTICS
        bne     .Ldiag_cpu_rejected
        mov     r1, #4
        str     r1, [sp, #8]
#else
        bne     .Lreturn
#endif
        mov     r8, r0
#ifdef XNU_PRINTF_ENTRY_DIAGNOSTICS
        add     r7, sp, #80
#else
        add     r7, sp, #64
#endif
        load32  r4, STATE
        ldr     r1, [r4]
        load32  r2, MAGIC
        cmp     r1, r2
        bne     .Lnew_state
        ldr     r1, [r4, #4]
        cmp     r1, #0
        bne     .Lreturn
        ldr     r1, [r4, #0xc]
        cmp     r1, #0
        bne     .Lreturn             /* One shot, including completed calls. */
.Lnew_state:
        localcall .Lstate_init
        mov     r1, r8
        cmp     r8, r7
        bne     .Lbad_frame
        tst     r7, #7
        bne     .Lbad_frame
        load32  r2, 0x80005000
        cmp     r7, r2
        blo     .Lbad_frame
        load32  r2, 0x82ffe000
        cmp     r7, r2
        bhi     .Lbad_frame
        ldr     r0, [r8]
        str     r0, [r4, #0x7c]
        and     r0, r0, #0xbf
        cmp     r0, #0x93            /* Veneer-normalized A32/SVC, I set.
                                     * vm_complete saved after Thumb -> A32;
                                     * it did not capture the prebranch T bit. */
        bne     .Lbad_frame
        load32  r1, VM + 0x60
        ldr     r0, [r1]
        cmp     r0, #0
        bne     .Lbad_vm
        add     r1, r1, #4
        ldr     r0, [r1]
        cmp     r0, #8
        bne     .Lbad_vm
        load32  r1, VM
        ldr     r0, [r1]
        cmp     r0, #6
        bne     .Lbad_vm
        add     r1, r1, #4
        ldr     r0, [r1]
        cmp     r0, #0
        bne     .Lbad_vm
        mrc     p15, 0, r6, c13, c0, 4
        str     r6, [r4, #0x1c]
        mov     r1, r6
        tst     r6, #3
        bne     .Lbad_thread
        load32  r2, 0x80000000
        cmp     r6, r2
        blo     .Lbad_thread
        load32  r2, 0x82fff000
        cmp     r6, r2
        bhi     .Lbad_thread
        add     r1, r6, #0x5a0
        ldr     r0, [r1]
        str     r0, [r4, #0x20]
        cmp     r0, #0
        bne     .Lbad_thread
        load32  r1, 0x80402e70
        ldr     r0, [r1]
        str     r0, [r4, #0x24]
        cmp     r0, #0
        bne     .Lbad_thread
        load32  r1, 0x80436950
        ldr     r0, [r1]
        cmp     r0, #0
        bne     .Lbad_thread
        load32  r1, 0x80407ba4
        ldr     r0, [r1]
        cmp     r0, #0
        bne     .Lbad_thread
        load32  r1, 0x8003111c
        ldr     r0, [r1]
        str     r0, [r4, #0x64]
        load32  r2, 0xf000f8df
        cmp     r0, r2
        bne     .Lbad_callback
        add     r1, r1, #4
        ldr     r0, [r1]
        str     r0, [r4, #0x68]
        load32  r2, 0x813f8100
        cmp     r0, r2
        bne     .Lbad_callback
        vmrs    r0, fpexc
        tst     r0, #0x40000000
        moveq   r1, r0
        beq     .Lbad_fp
        vmrs    r1, fpscr
        vpush   {d0-d15}
        vpush   {d16-d31}
        push    {r0, r1}
        load32  r12, 0x813f8000
        blx     r12
        /* INIT clears all of DATA, including private state. Rebuild it only
         * after the caller frame/stack and original VM/thread guards passed. */
        localcall .Lstate_init
        str     r6, [r4, #0x1c]
        ldr     r0, [r6, #0x5a0]
        str     r0, [r4, #0x20]
        load32  r0, 0x80402e70
        ldr     r0, [r0]
        str     r0, [r4, #0x24]
        ldr     r0, [r8]
        str     r0, [r4, #0x7c]
        load32  r0, 0x8003111c
        ldr     r0, [r0]
        str     r0, [r4, #0x64]
        load32  r0, 0x80031120
        ldr     r0, [r0]
        str     r0, [r4, #0x68]
        load32  r5, LOG
        ldr     r0, [r5]
        load32  r1, 0x31474f4c
        cmp     r0, r1
        movne   r1, r5
        movne   r0, #0x86
        bne     .Lerror_fp
        add     r1, r5, #4
        mov     r2, #9
1:      ldr     r0, [r1]
        cmp     r0, #0
        movne   r0, #0x86
        bne     .Lerror_fp
        add     r1, r1, #4
        subs    r2, r2, #1
        bne     1b
        mov     r0, #1
        str     r0, [r4, #0xc]
        str     r0, [r4, #0x74]
        str     r0, [r4, #0x78]      /* Explicit call is about to be attempted. */
        mov     r0, #2
        str     r0, [r4, #8]
        load32  r0, 0x8039142c        /* Original _version, no copied text. */
        load32  r12, 0x800310b3
        blx     r12
        load32  r4, STATE
        str     r0, [r4, #0x2c]
        mov     r0, #1
        str     r0, [r4, #0x28]      /* Only reached after original printf BX. */
        mov     r0, #3
        str     r0, [r4, #8]
        localcall .Lsnapshot
        logcheck 0x10, 103, 0x87
        logcheck 0x14, 1, 0x87
        logcheck 0x18, 1, 0x87
        logcheck 0x1c, 0, 0x87
        logcheck 8, 1, 0x87
        logcheck 0xc, 31, 0x87
        logcheck 4, 0, 0x87
        logcheck 0x20, 0, 0x87
        logcheck 0x24, 1, 0x87
        load32  r12, 0x813f8400
        blx     r12
        localcall .Lsnapshot
        logcheck 0x10, 103, 0x88
        logcheck 0x14, 1, 0x88
        logcheck 0x18, 2, 0x88
        logcheck 0x1c, 0, 0x88
        logcheck 8, 1, 0x88
        logcheck 0xc, 31, 0x88
        logcheck 4, 0, 0x88
        logcheck 0x20, 0, 0x88
        logcheck 0x24, 0, 0x88
        ldr     r0, [r4, #0x54]
        cmp     r0, #0
        load32  r1, 0x5a0
        addne   r1, r6, r1
        bne     .Lbad_after
        ldr     r0, [r4, #0x58]
        cmp     r0, #0
        load32  r1, 0x80402e70
        bne     .Lbad_after
        ldr     r0, [r4, #0x5c]
        cmp     r0, #0
        load32  r1, 0x80436950
        bne     .Lbad_after
        ldr     r0, [r4, #0x60]
        cmp     r0, #0
        load32  r1, 0x80407ba4
        bne     .Lbad_after
        ldr     r0, [r4, #0x2c]
        cmp     r0, #0
        movne   r0, #0x8a
        load32  r1, 0x800310b3
        bne     .Lerror_fp
        mov     r0, #4
        b       .Lstatus_fp

.Lbad_frame:    mov r0, #0x81
        b       .Lerror
.Lbad_vm:       mov r0, #0x82
        b       .Lerror
.Lbad_thread:   mov r0, #0x83
        b       .Lerror
.Lbad_callback: mov r0, #0x84
        b       .Lerror
.Lbad_fp:       mov r0, #0x85
.Lerror:
        str     r1, [r4, #0x6c]
        str     r0, [r4, #8]
        mov     r0, #0
        str     r0, [r4, #4]
        b       .Lreturn
.Lbad_after:    mov r0, #0x89
.Lerror_fp:
        str     r1, [r4, #0x6c]
.Lstatus_fp:
        str     r0, [r4, #8]
        mov     r0, #0
        str     r0, [r4, #4]
        pop     {r0, r1}
        vpop    {d16-d31}
        vpop    {d0-d15}
        vmsr    fpscr, r1
        vmsr    fpexc, r0
.Lreturn:
#ifdef XNU_PRINTF_ENTRY_DIAGNOSTICS
        add     sp, sp, #16
#endif
        pop     {r12, lr}
        msr     cpsr_cxsf, r12
        pop     {r0-r12, lr}
        bx      lr

.Lstate_init:
        load32  r4, STATE
        mov     r0, #0
        mov     r1, r4
        mov     r2, #32
1:      str     r0, [r1], #4
        subs    r2, r2, #1
        bne     1b
        load32  r0, MAGIC
        str     r0, [r4]
        mov     r0, #1
        str     r0, [r4, #4]
        str     r0, [r4, #8]
        str     r8, [r4, #0x10]
        str     r7, [r4, #0x14]
        /* r7 is the controller entry SP; its saved CPSR is 64 bytes below. */
        ldr     r0, [r7, #-64]
        str     r0, [r4, #0x18]
        load32  r0, 0x8039142c
        str     r0, [r4, #0x70]
        bx      lr

.Lsnapshot:
        load32  r4, STATE
        load32  r5, LOG
        ldr     r0, [r5, #0x10]
        str     r0, [r4, #0x30]
        ldr     r0, [r5, #0x14]
        str     r0, [r4, #0x34]
        ldr     r0, [r5, #0x18]
        str     r0, [r4, #0x38]
        ldr     r0, [r5, #0x1c]
        str     r0, [r4, #0x3c]
        ldr     r0, [r5, #8]
        str     r0, [r4, #0x40]
        ldr     r0, [r5, #0xc]
        str     r0, [r4, #0x44]
        ldr     r0, [r5, #4]
        str     r0, [r4, #0x48]
        ldr     r0, [r5, #0x20]
        str     r0, [r4, #0x4c]
        ldr     r0, [r5, #0x24]
        str     r0, [r4, #0x50]
        ldr     r6, [r4, #0x1c]
        ldr     r0, [r6, #0x5a0]
        str     r0, [r4, #0x54]
        load32  r0, 0x80402e70
        ldr     r0, [r0]
        str     r0, [r4, #0x58]
        load32  r0, 0x80436950
        ldr     r0, [r0]
        str     r0, [r4, #0x5c]
        load32  r0, 0x80407ba4
        ldr     r0, [r0]
        str     r0, [r4, #0x60]
        bx      lr

#ifdef XNU_PRINTF_ENTRY_DIAGNOSTICS
        .org 0xb00
.Ldiag_cpsr_rejected:
        mov     r1, #2
        str     r1, [sp, #8]
        b       .Lreturn
.Ldiag_cpu_rejected:
        mov     r1, #3
        str     r1, [sp, #8]
        b       .Lreturn
#endif

        .org 0xc00
#ifdef XNU_PRINTF_SCTLR_DIAGNOSTICS
        .asciz "aries.xnu_log=prl3"
#elif defined(XNU_PRINTF_ENTRY_DIAGNOSTICS)
        .asciz "aries.xnu_log=prl2"
#else
        .asciz "aries.xnu_log=prl1"
#endif
        .org 0xf00
        .word MAGIC, 0x813f6000, 0x853f6000, STATE
        .word VM, 0x800310b3, 0x8039142c, 0x8003111c
        .word 0x813f8000, 0x813f8100, 0x813f8400
        .word 0x80005000, 0x82ffe000, 0x80402e70, 0x80436950, 0x80407ba4
        .word 103, 1, 2, 0, 1, 31, 0x80, 1
#ifdef XNU_PRINTF_ENTRY_DIAGNOSTICS
        .org 0xf60
        .word 0x32474944, 16, 80, 344, 0xffffffff, 1, 2, 3, 4
#endif
        .org 0x1000
