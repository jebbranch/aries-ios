/* Offline raw-capture model. Not linked into any boot image or vector page. */
#if !defined(ARIES_FIQ_OFFLINE_ONLY) || ARIES_FIQ_OFFLINE_ONLY != 1
#error "FIQ capture model is offline-only"
#endif
#ifndef FIQ_MODEL_RECORD
#error "Supply an explicit host-fixture record address"
#endif
        .syntax unified
        .arm
        .section .text.aries_fiq_model,"ax",%progbits
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm

model_start:
        @ Precondition: A32 LE entry in FIQ mode. Only r8-r13 are scratch.
        @ SP_FIQ is a register here;
        @ there is no stack access. Shared r0-r7 and raw LR_FIQ stay intact.
        mrs     r8, cpsr
        and     r12, r8, #0x1f
        cmp     r12, #0x11
        bne     model_halt
        mrs     r9, spsr
        mov     r10, lr
        load32  r11, FIQ_MODEL_RECORD
        ldr     r12, [r11]
        load32  sp, 0x31415146          @ ARM cookie; fixture, not an address.
        cmp     r12, sp
        bne     model_halt              @ Unarmed: no writes, no claim.
        and     r12, r9, #0x1f
        cmp     r12, #0x13              @ Scope: interrupted SVC only.
        bne     model_reject
        ldr     r12, [r11, #4]
        cmp     r12, #0
        bne     model_reject
        ldr     r12, [r11, #8]          @ Check old commit BEFORE any clearing.
        cmp     r12, #0
        bne     model_reject
        mov     r12, #1
        str     r12, [r11, #4]          @ BUSY: ordinary store, not atomic claim.
        str     r8, [r11, #12]          @ Raw entry CPSR before flag changes.
        str     r9, [r11, #16]          @ Raw SPSR_FIQ, not a decoded PC.
        str     r10, [r11, #20]         @ Raw LR_FIQ, no ARM/Thumb subtraction.
        str     r0, [r11, #24]
        str     r1, [r11, #28]
        str     r2, [r11, #32]
        mov     r12, #2
        str     r12, [r11, #4]          @ DONE is insufficient without commit.
        dmb     sy
        load32  r12, 0x31514946
        str     r12, [r11, #8]          @ Last store of a completed capture.
        b       model_halt

model_reject:
        mov     r12, #0
        str     r12, [r11, #8]          @ Invalidate an old completion first.
        dmb     sy
        mov     r12, #3
        str     r12, [r11, #4]          @ REJECTED; payload is not replaced.
        b       model_halt
model_code_end:

        .org    0x180
model_halt:
        b       model_halt              @ No return, clear-source or WFI.
        .org    0xf00
        .asciz  "aries.xnu_fiq=host1"
        .org    0xf20
        .word   model_code_end - model_start
        .org    0x1000
