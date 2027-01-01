/* AI1 read-only report templates use their own ROX page. */
        .syntax unified
        .arm
        .section .text.aries_xnu_arm_init_report,"ax",%progbits
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm

ai_draw:
        load32  r0, 0x90000000
#if defined(XNU_VM_MEM_DIAG) || defined(XNU_VM_MEM_DYN)
        load32  r1, 2160 * 832 / 4
#else
        load32  r1, 2160 * 640 / 4
#endif
        mov     r2, #0
ai_clear:
        str     r2, [r0], #4
        subs    r1, r1, #1
        bne     ai_clear
        load32  r6, 0x813f9000
#ifdef XNU_VM_MEM
        load32  r7, 0x813fb400
#else
        load32  r7, 0x813fb200
#endif
        load32  r8, 0x90008730
        load32  r9, 0x813fb300
        mov     r10, #0
ai_line:
        mov     r2, r9
        mov     r3, #8
1:      ldr     r0, [r6], #4
        str     r0, [r2], #4
        subs    r3, r3, #1
        bne     1b
        cmp     r10, #0
        beq     ai_emit
        add     r0, r9, #10
        ldr     r1, [r7], #4
        load32  r12, 0xffff01a0
        blx     r12
ai_emit:
        mov     r0, r9
        mov     r1, r8
        load32  r12, 0xffff01b0
        blx     r12
        load32  r0, 2160 * 19
        add     r8, r8, r0
        add     r10, r10, #1
#ifdef XNU_VM_MEM_DYN
        cmp     r10, #43
#elif defined(XNU_VM_MEM_DIAG)
        cmp     r10, #42
#else
        cmp     r10, #32
#endif
        blo     ai_line
        dsb     sy
        load32  r12, 0x0510000c
        mov     r2, #1
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
ai_wait:
        subs    r3, r3, #1
        bne     ai_wait
        load32  r12, 0x04700090
        str     r2, [r12]
        dsb     sy
        b       ai_stop
        .org 0x100
ai_stop:
        b       ai_stop
        .org 0x1000
