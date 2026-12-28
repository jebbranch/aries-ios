/* Draw a 64x32 marker in a linear scanout buffer. Caller supplies an aligned
 * cell start in r4, a writable scanout mapping, and a white quadrant mask in
 * r10 (bits 0-3: top left, top right, bottom left, bottom right). Clobbers
 * r4-r9 and flags; uses no stack. FB_HALF_WORDS is the number of 32-bit words
 * in 32 pixels (16, 24 or 32 for 2, 3 or 4 bytes per pixel).
 */
        .macro aries_display_mark
        movw    r5, #(FB_ROW_BYTES & 0xffff)
        movt    r5, #((FB_ROW_BYTES >> 16) & 0xffff)
        mov     r6, #32
paint_row\@:
        cmp     r6, #16
        movhi   r9, #1                  @ Top left.
        movls   r9, #4                  @ Bottom left.
        tst     r10, r9
        mvnne   r9, #0                  @ White is all ones; black is all zeros.
        moveq   r9, #0
        mov     r8, r4
        mov     r7, #FB_HALF_WORDS
paint_left_half\@:
        str     r9, [r8], #4
        subs    r7, r7, #1
        bne     paint_left_half\@
        cmp     r6, #16
        movhi   r9, #2                  @ Top right.
        movls   r9, #8                  @ Bottom right.
        tst     r10, r9
        mvnne   r9, #0
        moveq   r9, #0
        mov     r7, #FB_HALF_WORDS
paint_right_half\@:
        str     r9, [r8], #4
        subs    r7, r7, #1
        bne     paint_right_half\@
        add     r4, r4, r5
        subs    r6, r6, #1
        bne     paint_row\@
        dsb     sy
        .endm
