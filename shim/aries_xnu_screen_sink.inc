/* SL1: after the unchanged 22 readiness conditions, exercise the isolated
 * A32 sink with exactly the native version bytes. No printf or OS-log call.
 * The outer controller already owns a complete saved register frame.
 */
        .equ sink_result, 0x813fa100
        .equ sink_data, 0x813fb000
        .equ version_va, 0x8039142c
        .macro sink_check offset, value, number
        ldr     r0, [r6, #\offset]
        cmp     r0, #\value
        movne   r10, #\number
        bne     sink_rejected
        .endm
        .org 0xb40
sink_test:
        load32  r5, sink_result
        load32  r6, sink_data
        @ Keep a second, private snapshot including the readiness completion.
        sub     sp, sp, #96
        mov     r7, #0
1:      ldr     r0, [r4, r7]
        str     r0, [sp, r7]
        add     r7, r7, #4
        cmp     r7, #92
        blo     1b
        load32  r0, 0x31574e44
        str     r0, [sp, #92]
        mov     r10, #1
        load32  r8, 0x813fa000
        load32  r9, 0x31574641
        ldr     r0, [r8]
        cmp     r0, r9
        bne     sink_rejected
        mov     r7, #0
1:      ldr     r0, [r5, r7]
        cmp     r0, #0
        bne     sink_rejected
        add     r7, r7, #4
        cmp     r7, #20
        blo     1b
        mov     r0, #1
        str     r0, [r5]
        mov     r10, #2
        @ Do not reinitialize a previously active or dirty logger page.
        mov     r7, #0
1:      ldr     r0, [r6, r7]
        cmp     r0, #0
        bne     sink_rejected
        add     r7, r7, #4
        cmp     r7, #4096
        blo     1b
        load32  r12, 0x813f8000
sink_init:
        blx     r12
        mov     r10, #3
        ldr     r0, [r8]
        cmp     r0, r9
        bne     sink_rejected
        load32  r0, 0x31474f4c
        ldr     r1, [r6]
        cmp     r0, r1
        bne     sink_rejected
        mov     r7, #4
1:      ldr     r0, [r6, r7]
        cmp     r0, #0
        bne     sink_rejected
        add     r7, r7, #4
        cmp     r7, #4096
        blo     1b
        mov     r0, #2
        str     r0, [r5]
        load32  r11, version_va
        mov     r7, #0
.Lsink_char:
        mov     r10, #4
        ldrb    r0, [r11, r7]
        cmp     r0, #32
        blo     sink_rejected
        cmp     r0, #126
        bhi     sink_rejected
        load32  r12, 0x813f8100
sink_putc:
        blx     r12
        add     r7, r7, #1
        mov     r10, #5
        ldr     r0, [r6, #0x10]
        cmp     r0, r7
        bne     sink_rejected
        sink_check 4, 0, 5
        str     r7, [r5, #4]
        cmp     r7, #103
        blo     .Lsink_char
        mov     r10, #4
        ldrb    r0, [r11, r7]
        cmp     r0, #0
        bne     sink_rejected
        mov     r0, #3
        str     r0, [r5]
        sink_check 0x18, 1, 6
        sink_check 0x24, 1, 6
        load32  r12, 0x813f8400
sink_flush:
        blx     r12
        mov     r0, #4
        str     r0, [r5]
        mov     r10, #7
        load32  r1, 0x31474f4c
        ldr     r0, [r6]
        cmp     r0, r1
        bne     sink_rejected
        sink_check 4, 0, 7
        sink_check 8, 1, 7
        sink_check 0x0c, 31, 7
        sink_check 0x10, 103, 7
        sink_check 0x14, 1, 7
        sink_check 0x18, 2, 7
        sink_check 0x1c, 0, 7
        sink_check 0x20, 0, 7
        sink_check 0x24, 0, 7
        add     r1, r6, #0x100
        mov     r7, #0
        mov     r10, #8
.Lsink_compare:
        ldrb    r0, [r1], #1
        ldrb    r2, [r11, r7]
        cmp     r0, r2
        bne     sink_rejected
        add     r7, r7, #1
        cmp     r7, #72
        bne     1f
        ldrb    r0, [r1], #1
        cmp     r0, #0
        bne     sink_rejected
1:      str     r7, [r5, #8]
        cmp     r7, #103
        blo     .Lsink_compare
        ldrb    r0, [r1]
        cmp     r0, #0
        bne     sink_rejected
        mov     r0, #5
        str     r0, [r5]
        mov     r10, #9
        ldr     r0, [r8]
        cmp     r0, r9
        bne     sink_rejected
        ldr     r0, [sp, #92]
        load32  r1, 0x31574e44
        cmp     r0, r1
        bne     sink_rejected
        mov     r7, #0
1:      ldr     r0, [r4, r7]
        ldr     r1, [sp, r7]
        cmp     r0, r1
        bne     sink_rejected
        add     r7, r7, #4
        cmp     r7, #92
        blo     1b
        ldr     r0, [r5, #4]
        cmp     r0, #103
        ldreq   r0, [r5, #8]
        cmpeq   r0, #103
        ldreq   r0, [r5, #0xc]
        cmpeq   r0, #0
        bne     sink_rejected
        mov     r0, #6
        str     r0, [r5]
        load32  r0, 0x314b4e53
        dmb     sy
sink_commit:
        str     r0, [r5, #0x10]
        b       .Lsink_return
sink_rejected:
        mov     r0, #0
        str     r0, [r5, #0x10]
        str     r10, [r5, #0x0c]
        dmb     sy
.Lsink_return:
        add     sp, sp, #96
        b       readiness_return
sink_end:
