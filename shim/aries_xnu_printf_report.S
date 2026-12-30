/* Terminal report for the adapter-called, fixed original XNU version printf.
 * Text uses the existing immutable high-vector renderer, never the logger.
 * Body rows at y=32/56 remain untouched; this report starts at y=112.
 */
        .syntax unified
        .arch armv7-a
        .arm
        .section .text.aries_xnu_printf_report,"ax",%progbits
        .equ CODE, 0x813f7000
        .equ VM, 0x902a2000
        .equ STATE, 0x813fa040
#if defined(XNU_PRINTF_SCTLR_DIAGNOSTICS) && !defined(XNU_PRINTF_ENTRY_DIAGNOSTICS)
#error XNU_PRINTF_SCTLR_DIAGNOSTICS requires XNU_PRINTF_ENTRY_DIAGNOSTICS
#endif
#ifdef XNU_PRINTF_SCTLR_DIAGNOSTICS
        .equ REPORT_LINES, 26
        .equ TEMPLATES, 0xb00
#elif defined(XNU_PRINTF_ENTRY_DIAGNOSTICS)
        .equ REPORT_LINES, 24
        .equ TEMPLATES, 0xc00
#else
        .equ REPORT_LINES, 20
        .equ TEMPLATES, 0xc00
#endif
        .macro load32 reg, value
        movw    \reg, #:lower16:\value
        movt    \reg, #:upper16:\value
        .endm

printf_report:
        cpsid   aif
        load32  sp, VM + 0x900
        load32  r4, VM + 0xc0
        mov     r0, #0
        str     r0, [r4]
        load32  r5, CODE + 0xa00
        mov     r6, #28
1:      ldr     r0, [r5], #4
        ldr     r1, [r5], #4
        ldr     r0, [r0]
        cmp     r0, r1
        bne     2f
        subs    r6, r6, #1
        bne     1b
        mov     r0, #1
        str     r0, [r4]              @ PASS only after all independent guards.
2:      load32  r6, CODE + TEMPLATES
        load32  r7, VM + 0x100
        mov     r0, #(REPORT_LINES * 8) @ Fixed 32-byte report lines.
3:      ldr     r1, [r6], #4
        str     r1, [r7], #4
        subs    r0, r0, #1
        bne     3b
        load32  r6, CODE + 0xf00
        load32  r7, VM + 0x108
        mov     r8, #REPORT_LINES
4:      ldr     r0, [r6], #4
        ldr     r1, [r0]
        mov     r0, r7
        load32  r12, 0xffff01a0
        blx     r12
        add     r7, r7, #32
        subs    r8, r8, #1
        bne     4b
        load32  r0, CODE + 0x900
        load32  r1, 0x90000030        @ Source label: y=0, x=16 pixels.
        load32  r12, 0xffff01b0
        blx     r12
        load32  r6, VM + 0x100
        load32  r7, 0x9003b130        @ First raw report: y=112, x=16.
        mov     r8, #REPORT_LINES
5:      mov     r0, r6
        mov     r1, r7
        load32  r12, 0xffff01b0
        blx     r12
        add     r6, r6, #32
        load32  r0, 51840
        add     r7, r7, r0
        subs    r8, r8, #1
        bne     5b
        dsb     sy
        load32  r12, 0x0510000c
        mov     r2, #1
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
6:      subs    r3, r3, #1
        bne     6b
        load32  r12, 0x04700090
        str     r2, [r12]
        dsb     sy
printf_report_halt:
        b       printf_report_halt

        .org 0x900
        .asciz "ARIES ADAPTER CALLS XNU PRINTF"
        .org 0xa00
        .word STATE, 0x314c5250, STATE+4, 0, STATE+8, 4
        .word STATE+0xc, 1, STATE+0x28, 1, STATE+0x2c, 0
        .word STATE+0x30, 103, STATE+0x34, 1, STATE+0x38, 2
        .word STATE+0x3c, 0, STATE+0x40, 1, STATE+0x44, 31
        .word STATE+0x48, 0, STATE+0x4c, 0, STATE+0x50, 0
        .word STATE+0x20, 0, STATE+0x24, 0, STATE+0x54, 0
        .word STATE+0x58, 0, STATE+0x5c, 0, STATE+0x60, 0
        .word STATE+0x64, 0xf000f8df, STATE+0x68, 0x813f8100
        .word STATE+0x70, 0x8039142c, STATE+0x74, 1, STATE+0x78, 1
        .word VM+0x60, 0, VM+0x64, 8
        .macro line text
        .ascii "\text"
        .ascii "00000000               "
        .byte 0
        .endm
        .org TEMPLATES
        line "PASS:   "
#ifdef XNU_PRINTF_SCTLR_DIAGNOSTICS
        line "PRL3:   "
#elif defined(XNU_PRINTF_ENTRY_DIAGNOSTICS)
        line "PRL2:   "
#else
        line "PRL1:   "
#endif
        line "RETURN: "
        line "CHARS:  "
        line "WRAPS:  "
        line "REFRESH:"
        line "SCROLLS:"
        line "CALLS:  "
        line "ACCEPT: "
        line "RESULT: "
        line "VM1:    "
        line "VMSTATE:"
        line "PC:     "
        line "COUNT:  "
        line "GATE:   "
        line "C MUTEX:"
        line "O MUTEX:"
        line "IN USE: "
        line "MAGIC:  "
        line "DETAIL: "
#ifdef XNU_PRINTF_ENTRY_DIAGNOSTICS
        @ Raw entry evidence only; none of these values adds a PASS guard.
        line "E CPSR: "
        line "MPIDR:  "
        line "STAGE:  "
        line "E MAGIC:"
#endif
#ifdef XNU_PRINTF_SCTLR_DIAGNOSTICS
        line "SCTLR:  "
        line "S MAGIC:"
#endif
        .org 0xf00
        .word VM+0xc0, STATE+8, STATE+0x28, STATE+0x30, STATE+0x34
        .word STATE+0x38, STATE+0x3c, STATE+0x78, STATE+0xc, STATE+0x2c
        .word VM+0x60, VM+0x64, VM+0x68, STATE+0x54, STATE+0x58
        .word STATE+0x5c, STATE+0x60, STATE+4, STATE, STATE+0x6c
#ifdef XNU_PRINTF_ENTRY_DIAGNOSTICS
        .word VM+0xc4, VM+0xc8, VM+0xcc, VM+0xd0
#endif
#ifdef XNU_PRINTF_SCTLR_DIAGNOSTICS
        .word VM+0xd4, VM+0xd8
#endif
        .org 0xf80
        .word 0x31525050, CODE, VM, STATE, REPORT_LINES, 112, 24, 0x900
        .org 4096
