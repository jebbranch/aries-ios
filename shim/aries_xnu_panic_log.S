/* Fixed original timebase panic -> original formatter -> early screen sink.
 * r0 = untouched 64-byte capture frame, r1 = kind. Parent capture has already
 * locked and populated its one-shot record. Return to the original reporter.
 * No device access except the early logger's existing display refresh writes.
 */
        .syntax unified
        .arch armv7-a
        .arm
        .section .text.aries_xnu_panic_log,"ax",%progbits
        .equ STATE, 0x813fa040
        .equ LOG, 0x813fa000
        .macro load32 reg, value
        movw    \reg, #:lower16:\value
        movt    \reg, #:upper16:\value
        .endm

panic_log_entry:
        push    {r0-r12, lr}
        mrs     r12, cpsr
        push    {r12, lr}
        cmp     r1, #4
        bne     .Lreturn
        and     r2, r12, #0x9f
        cmp     r2, #0x93            /* CPU0 SVC, IRQ already masked. */
        bne     .Lreturn
        mrc     p15, 0, r2, c0, c0, 5
        ubfx    r2, r2, #0, #8
        cmp     r2, #0
        bne     .Lreturn
        load32  r2, 0x902a2fc0
        cmp     r0, r2
        bne     .Lreturn            /* Never dereference an arbitrary frame. */
        mov     r8, r0
        load32  r9, 0x902a2980
        ldr     r2, [r9]
        cmp     r2, #1
        bne     .Lreturn
        ldr     r2, [r9, #4]
        cmp     r2, #4
        bne     .Lreturn
        ldr     r2, [r9, #8]
        load32  r3, 0x80026d80
        cmp     r2, r3
        bne     .Lreturn
        ldr     r2, [r9, #12]
        load32  r3, 0x800de88b
        cmp     r2, r3
        bne     .Lreturn
        ldr     r3, [r8, #60]
        cmp     r2, r3
        bne     .Lreturn
        ldr     r2, [r9, #16]
        ldr     r3, [r8]
        cmp     r2, r3
        bne     .Lreturn
        and     r2, r2, #0xbf
        cmp     r2, #0xb3            /* Original Thumb/SVC, IRQ masked. */
        bne     .Lreturn
        ldr     r2, [r8, #8]
        load32  r3, 0x80399293
        cmp     r2, r3
        bne     .Lreturn
        ldr     r3, [r9, #48]
        cmp     r2, r3
        bne     .Lreturn
        ldr     r2, [r8, #12]
        cmp     r2, #0
        bne     .Lreturn
        ldr     r3, [r9, #52]
        cmp     r2, r3
        bne     .Lreturn
        ldr     r2, [r8, #16]
        cmp     r2, #1
        bne     .Lreturn
        ldr     r3, [r9, #56]
        cmp     r2, r3
        bne     .Lreturn
        load32  r4, STATE
        ldr     r2, [r4]
        load32  r3, 0x31474c50
        cmp     r2, r3
        bne     .Linit
        ldr     r2, [r4, #4]
        cmp     r2, #0
        bne     .Lreturn
        ldr     r2, [r4, #0x1c]
        cmp     r2, #0
        bne     .Lreturn            /* One-shot even after successful return. */
.Linit:
        /* INIT must be compiled with XNU_PANIC_LOG=1 to preserve the final
         * framebuffer scratch page containing our live stack/frame/record.
         * The parent's record lock prevents recursive capture during INIT.
         */
        load32  r12, 0x813f8000
        blx     r12
        load32  r5, LOG
        ldr     r2, [r5]
        load32  r3, 0x31474f4c
        cmp     r2, r3
        bne     .Lreturn
        load32  r4, STATE
        load32  r2, 0x31474c50
        str     r2, [r4]
        mov     r2, #1
        str     r2, [r4, #4]
        str     r2, [r4, #8]
        str     r2, [r4, #0x1c]
        str     r8, [r4, #0x20]
        mov     r2, #4
        str     r2, [r4, #0x24]
        ldr     r2, [r8, #8]
        str     r2, [r4, #0xc]
        ldr     r2, [r8, #12]
        str     r2, [r4, #0x10]
        ldr     r2, [r8, #16]
        str     r2, [r4, #0x14]
        mov     r2, #10
        str     r2, [r5, #8]         /* Leave the original nine-line report. */
        load32  r0, 0x813f4800
        load32  r12, 0x813f8900
        blx     r12
        ldr     r2, [r5, #0x10]
        str     r2, [r4, #0x28]
        cmp     r2, #39
        movne   r0, #0x82
        bne     .Lerror
        sub     sp, sp, #16          /* Eight-byte-aligned native va_list. */
        ldr     r2, [r8, #12]
        str     r2, [sp, #8]
        ldr     r2, [r8, #16]
        str     r2, [sp, #12]
        add     r2, sp, #8
        str     r2, [sp]
        mov     r1, sp
        ldr     r0, [r8, #8]         /* Native format; never copied/rebuilt. */
        load32  r2, 0x80031161
        mov     r3, #16
        load32  r12, 0x80030789
        blx     r12
        add     sp, sp, #16
        mov     r2, #1
        str     r2, [r4, #0x18]      /* Specifically the panic formatter. */
        ldr     r2, [r5, #0x10]
        str     r2, [r4, #0x2c]
        cmp     r2, #90
        movne   r0, #0x83
        bne     .Lerror
        mov     r2, #2
        str     r2, [r4, #8]
        mov     r0, #10
        load32  r12, 0x813f8100
        blx     r12
        load32  r0, 0x813f4840
        load32  r12, 0x813f8900
        blx     r12
        load32  r12, 0x813f8400
        blx     r12
        ldr     r2, [r5, #0x14]
        str     r2, [r4, #0x30]
        cmp     r2, #3
        bne     .Lfinal_error
        ldr     r2, [r5, #0x18]
        str     r2, [r4, #0x34]
        cmp     r2, #4
        bne     .Lfinal_error
        ldr     r2, [r5, #0x10]
        cmp     r2, #123
        bne     .Lfinal_error
        ldr     r2, [r5, #8]
        cmp     r2, #13
        bne     .Lfinal_error
        ldr     r2, [r5, #0xc]
        cmp     r2, #0
        bne     .Lfinal_error
        ldr     r2, [r5, #4]
        cmp     r2, #0
        bne     .Lfinal_error
        mov     r0, #3
        b       .Lstatus
.Lfinal_error:
        mov     r0, #0x84
.Lerror:
.Lstatus:
        str     r0, [r4, #8]
        mov     r0, #0
        str     r0, [r4, #4]
.Lreturn:
        pop     {r12, lr}
        msr     cpsr_cxsf, r12
        pop     {r0-r12, lr}
        bx      lr

        .org    0x800
panic_log_label:
        .asciz "ARIES: captured XNU panic text follows\n"
        .org    0x840
panic_log_done_label:
        .asciz "ARIES: panic formatter returned\n"
        .org    0xc00
panic_log_marker:
        .asciz "aries.xnu_log=plg1"
        .org    0xf00
        .word 0x31474c50, 0x813f4000, 0x853f4000, STATE
        .word 0x902a2fc0, 0x902a2980, 0x80399293, 0x80030789
        .word 0x813f8000, 0x813f8100, 0x813f8400, 0x813f4800
        .word 10, 0x80026d80, 0x800de88b, 1
        .org    0x1000
