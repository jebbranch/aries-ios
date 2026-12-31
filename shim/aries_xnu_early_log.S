/* CPU0 early printf sink; original formatting remains in the fixed XNU.
 * A32 ABI: init +0, putc +0x100, flush +0x400, emit +0x900.
 * GPRs/CPSR are preserved. EMIT accepts percent-free NUL-terminated status
 * text and calls the real fixed-version __doprnt_log, not the printf wrapper.
 * Only SVC callers with I already set may draw/refresh. Other SVC callers
 * update the text transcript; a later masked flush repaints deferred rows.
 * IRQ/FIQ and non-CPU0 callers are rejected before touching shared state.
 * SL1 uses only INIT/PUTC/FLUSH. Require its armed F0 window, bound the
 * transcript to the two version lines, and leave scanout to the observer.
 */
        .syntax unified
        .arch armv7-a
        .arm
        .section .text.aries_xnu_early_log,"ax",%progbits
#ifdef XNU_SCREEN_SINK
        /* SL1 owns the second prebuilt RW/XN page. The first page holds
         * the observation gate and must survive every logger operation. */
#if !defined(XNU_PRINTF_LOG) || defined(XNU_BOARD_CLOCK) || defined(XNU_PANIC_LOG)
#error "SL1 requires the standalone screen sink, never the IRQ stack"
#endif
        .equ DATA, 0x813fb000
#else
        .equ DATA, 0x813fa000
#endif
        .equ FB, 0x90000000
        .equ MAGIC, 0x31474f4c
        .equ COLS, 72
        .equ ROWS, 48
        .equ STRIDE, 73
        .equ PITCH, 2160
        .equ LINE, 51840
        .equ TOP, 69120
        .macro load32 reg, value
        movw    \reg, #:lower16:\value
        movt    \reg, #:upper16:\value
        .endm
        .macro localcall target
        .word 0xeb000000 | (((\target - . - 8) >> 2) & 0x00ffffff)
        .endm
        .macro save_context
        push    {r0-r12, lr}
        mrs     r12, cpsr
        push    {r12, lr}
        .endm
        .macro restore_context
        pop     {r12, lr}
        msr     cpsr_cxsf, r12
        pop     {r0-r12, lr}
        bx      lr
        .endm
#ifdef XNU_SCREEN_SINK
        .macro require_window rejected
        and     r1, r12, #0xff
        cmp     r1, #0x93
        bne     \rejected
        load32  r1, 0x813fa000
        ldr     r1, [r1]
        load32  r2, 0x31574641
        cmp     r1, r2
        bne     \rejected
        .endm
        .macro require_cursor rejected, limit
        ldr     r1, [r4, #8]
        cmp     r1, #1
        bhi     \rejected
        ldr     r2, [r4, #0xc]
        cmp     r2, #COLS
        bhs     \rejected
        cmp     r1, #1
        cmpeq   r2, #\limit
        bhi     \rejected
        ldr     r1, [r4, #0x20]
        cmp     r1, #0
        bne     \rejected
        .endm
#endif

log_init:
        save_context
        and     r0, r12, #31
        cmp     r0, #0x13
        bne     .Linit_return
        tst     r12, #0x80
        beq     .Linit_return
        mrc     p15, 0, r0, c0, c0, 5
        ubfx    r0, r0, #0, #8
        cmp     r0, #0
        bne     .Linit_return
#ifdef XNU_SCREEN_SINK
        require_window .Linit_return
#endif
        load32  r0, DATA
        mov     r1, #0
        mov     r2, #1024
1:      str     r1, [r0], #4
        subs    r2, r2, #1
        bne     1b
        load32  r4, DATA
        load32  r0, MAGIC
        str     r0, [r4]
#ifndef XNU_SCREEN_SINK
        load32  r0, FB
#if defined(XNU_PANIC_LOG) || defined(XNU_PRINTF_LOG)
        /* Capture/VM state and emergency/report stacks occupy the final
         * framebuffer page. Both bounded logging modes preserve that page. */
        load32  r2, 0x2a2000
#else
        load32  r2, 2764800
#endif
2:      str     r1, [r0], #4
        subs    r2, r2, #4
        bne     2b
#endif
        dsb     sy
.Linit_return:
        restore_context
log_init_end:

        .org 0x100
log_putc:
        save_context
        mov     r6, r12
        and     r1, r6, #31
        cmp     r1, #0x13
        bne     .Lputc_return
        mrc     p15, 0, r1, c0, c0, 5
        ubfx    r1, r1, #0, #8
        cmp     r1, #0
        bne     .Lputc_return
#ifdef XNU_SCREEN_SINK
        require_window .Lputc_return
        cmp     r0, #32
        blo     .Lputc_return
        cmp     r0, #126
        bhi     .Lputc_return
#else
        cpsid   i
#endif
        load32  r4, DATA
        ldr     r1, [r4]
        load32  r2, MAGIC
        cmp     r1, r2
        bne     .Lputc_return
        ldr     r1, [r4, #4]
        cmp     r1, #0
        bne     .Lputc_return
#ifdef XNU_SCREEN_SINK
        require_cursor .Lputc_return, 30
        ldr     r1, [r4, #0x10]
        cmp     r1, #103
        bhs     .Lputc_return
#endif
        mov     r1, #1
        str     r1, [r4, #4]
        and     r5, r0, #255
        ldr     r1, [r4, #0x10]
        add     r1, r1, #1
        str     r1, [r4, #0x10]
        cmp     r5, #10
        beq     .Lnewline
        cmp     r5, #13
        moveq   r1, #0
        streq   r1, [r4, #0xc]
        beq     .Lunlock
        cmp     r5, #9
        beq     .Ltab
        cmp     r5, #8
        beq     .Lbackspace
        cmp     r5, #32
        blo     .Lunlock
        cmp     r5, #126
        movhi   r5, #63
        mov     r0, r5
        localcall .Lappend
        cmp     r0, #COLS
        bhs     .Lnewline
        b       .Lunlock
.Ltab:
        mov     r0, #32
        localcall .Lappend
        cmp     r0, #COLS
        bhs     .Lnewline
        tst     r0, #7
        bne     .Ltab
        b       .Lunlock
.Lbackspace:
        ldr     r0, [r4, #0xc]
        cmp     r0, #0
        beq     .Lunlock
        sub     r0, r0, #1
        str     r0, [r4, #0xc]
        ldr     r1, [r4, #8]
        mov     r2, #STRIDE
        mul     r1, r2, r1
        add     r1, r4, r1
        add     r1, r1, #0x100
        mov     r2, #0
        mov     r3, r0
1:      strb    r2, [r1, r3]
        add     r3, r3, #1
        cmp     r3, #STRIDE
        blo     1b
        b       .Ldirty
.Lnewline:
        tst     r6, #0x80
        beq     .Ldefer
        localcall .Lflush_locked
        b       .Ladvance
.Ldefer:
        mov     r0, #1
        str     r0, [r4, #0x20]
.Ladvance:
        localcall .Ladvance_line
        b       .Lunlock
.Ldirty:
        mov     r0, #1
        str     r0, [r4, #0x24]
.Lunlock:
        tst     r6, #0x80
        moveq   r0, #1
        streq   r0, [r4, #0x20]
        mov     r0, #0
        str     r0, [r4, #4]
.Lputc_return:
        restore_context
log_putc_end:

        .org 0x400
log_flush:
        save_context
        and     r0, r12, #31
        cmp     r0, #0x13
        bne     .Lflush_return
        tst     r12, #0x80
        beq     .Lflush_return
        mrc     p15, 0, r0, c0, c0, 5
        ubfx    r0, r0, #0, #8
        cmp     r0, #0
        bne     .Lflush_return
#ifdef XNU_SCREEN_SINK
        require_window .Lflush_return
#endif
        load32  r4, DATA
        ldr     r0, [r4]
        load32  r1, MAGIC
        cmp     r0, r1
        bne     .Lflush_return
        ldr     r0, [r4, #4]
        cmp     r0, #0
        bne     .Lflush_return
#ifdef XNU_SCREEN_SINK
        require_cursor .Lflush_return, 31
#endif
        mov     r0, #1
        str     r0, [r4, #4]
        localcall .Lflush_locked
        mov     r0, #0
        str     r0, [r4, #4]
.Lflush_return:
        restore_context

.Lflush_locked:
        push    {r5-r11, lr}
        ldr     r0, [r4, #0x20]
        cmp     r0, #0
        bne     .Lredraw_all
        ldr     r0, [r4, #0x24]
        cmp     r0, #0
        beq     .Lrefresh
        ldr     r0, [r4, #8]
        localcall .Ldraw_line
        b       .Lrefresh
.Lredraw_all:
        mov     r11, #0
1:      mov     r0, r11
        localcall .Ldraw_line
        add     r11, r11, #1
        cmp     r11, #ROWS
        blo     1b
.Lrefresh:
        dsb     sy
#ifndef XNU_SCREEN_SINK
        load32  r0, 0x0510000c
        mov     r1, #1
        str     r1, [r0]
        dsb     sy
        mov     r2, #0x01000000
.Ldma_wait:
        subs    r2, r2, #1
        bne     .Ldma_wait
        load32  r0, 0x04700090
        str     r1, [r0]
        dsb     sy
        mov     r2, #0x01000000
.Ldsi_wait:
        subs    r2, r2, #1
        bne     .Ldsi_wait
#endif
        @ SL1 counts completed raster passes here. Only its observer refreshes.
        mov     r0, #0
        str     r0, [r4, #0x20]
        str     r0, [r4, #0x24]
        ldr     r0, [r4, #0x18]
        add     r0, r0, #1
        str     r0, [r4, #0x18]
        pop     {r5-r11, pc}

.Lappend:
        ldr     r1, [r4, #8]
        mov     r2, #STRIDE
        mul     r1, r2, r1
        add     r1, r4, r1
        add     r1, r1, #0x100
        ldr     r2, [r4, #0xc]
        strb    r0, [r1, r2]
        add     r2, r2, #1
        str     r2, [r4, #0xc]
        mov     r0, #0
        strb    r0, [r1, r2]
        mov     r0, #1
        str     r0, [r4, #0x24]
        mov     r0, r2
        bx      lr

.Ladvance_line:
        push    {r3-r7, lr}
        mov     r0, #0
        str     r0, [r4, #0xc]
        ldr     r0, [r4, #0x14]
        add     r0, r0, #1
        str     r0, [r4, #0x14]
        ldr     r0, [r4, #8]
        add     r0, r0, #1
        cmp     r0, #ROWS
        strlo   r0, [r4, #8]
        blo     .Ladvance_done
        add     r0, r4, #0x100
        add     r1, r0, #STRIDE
        load32  r2, 3431
1:      ldrb    r3, [r1], #1
        strb    r3, [r0], #1
        subs    r2, r2, #1
        bne     1b
        mov     r2, #STRIDE
        mov     r3, #0
2:      strb    r3, [r0], #1
        subs    r2, r2, #1
        bne     2b
        mov     r0, #1
        str     r0, [r4, #0x20]
        ldr     r0, [r4, #0x1c]
        add     r0, r0, #1
        str     r0, [r4, #0x1c]
.Ladvance_done:
        pop     {r3-r7, pc}

.Ldraw_line:
        push    {r3-r11, lr}
        mov     r1, #STRIDE
        mul     r1, r0, r1
        add     r8, r4, #0x100
        add     r8, r8, r1
        load32  r1, LINE
        mul     r0, r1, r0
        load32  r5, FB + TOP
        add     r5, r5, r0
        mov     r6, #COLS
.Ldraw_char:
        ldrb    r0, [r8], #1
        cmp     r0, #32
        movlo   r0, #32
        sub     r0, r0, #32
        load32  r9, 0x813f8c00
        add     r9, r9, r0, lsl #3
        mov     r7, #8
        mov     r10, r5
.Lglyph_row:
        ldrb    r11, [r9], #1
        mov     r3, #2
.Lglyph_y:
        mov     r0, r10
        mov     r1, r11
        mov     r2, #8
.Lglyph_x:
        tst     r1, #128
        moveq   r12, #0
        movne   r12, #255
        strb    r12, [r0], #1
        strb    r12, [r0], #1
        strb    r12, [r0], #1
        lsl     r1, r1, #1
        subs    r2, r2, #1
        bne     .Lglyph_x
        mov     r12, #0
        .rept 6
        strb    r12, [r0], #1
        .endr
        add     r10, r10, #PITCH
        subs    r3, r3, #1
        bne     .Lglyph_y
        subs    r7, r7, #1
        bne     .Lglyph_row
        add     r5, r5, #30
        subs    r6, r6, #1
        bne     .Ldraw_char
        pop     {r3-r11, pc}
log_draw_end:

#ifndef XNU_SCREEN_SINK
        .org 0x900
log_emit:
        save_context
        and     r1, r12, #31
        cmp     r1, #0x13
        bne     .Lemit_return
        mrc     p15, 0, r1, c0, c0, 5
        ubfx    r1, r1, #0, #8
        cmp     r1, #0
        bne     .Lemit_return
        /* The native formatter unconditionally dereferences the va_list
         * cursor even when no '%' occurs. Supply a valid empty cursor and
         * align SP at its public ABI boundary. No SIMD state is touched on
         * this native literal-only path; tests execute and check that path.
         */
        mov     r4, sp
        bic     sp, sp, #7
        sub     sp, sp, #8
        mov     r2, #0
        str     r2, [sp, #4]
        add     r2, sp, #4
        str     r2, [sp]
        mov     r1, sp
        load32  r2, 0x80031161
        mov     r3, #16
        load32  r12, 0x80030789
        blx     r12
        mov     sp, r4
.Lemit_return:
        restore_context

        .org 0x980
log_status_attached:
        .asciz "ARIES: early screen log attached\n"
        .org 0x9c0
log_status_vm:
        .asciz "ARIES: VM checks passed\n"
        .org 0xa00
log_status_timer:
        .asciz "ARIES: CPU0 timer ready\n"
#else
        .org 0x900
        .asciz "aries.xnu_sink=sl1"
#endif

        .org 0xc00
log_font:
        /* Locally authored 8x8 ASCII row masks. Lowercase has distinct glyphs. */
        .byte 0,0,0,0,0,0,0,0                      /* space */
        .byte 24,24,24,24,24,0,24,0                 /* ! */
        .byte 36,36,36,0,0,0,0,0                   /* double quote */
        .byte 36,126,36,36,126,36,0,0               /* # */
        .byte 16,60,80,56,20,120,16,0               /* $ */
        .byte 98,100,8,16,38,70,0,0                 /* % */
        .byte 48,72,80,32,82,76,50,0                /* & */
        .byte 24,24,16,0,0,0,0,0                   /* apostrophe */
        .byte 8,16,32,32,32,16,8,0                  /* ( */
        .byte 32,16,8,8,8,16,32,0                  /* ) */
        .byte 0,84,56,124,56,84,0,0                 /* * */
        .byte 0,16,16,124,16,16,0,0                 /* + */
        .byte 0,0,0,0,0,24,24,16                    /* , */
        .byte 0,0,0,124,0,0,0,0                    /* - */
        .byte 0,0,0,0,0,24,24,0                     /* . */
        .byte 2,4,8,16,32,64,0,0                    /* / */
        .byte 60,66,70,74,82,98,60,0                /* 0 */
        .byte 24,56,24,24,24,24,126,0               /* 1 */
        .byte 60,66,2,12,48,64,126,0                /* 2 */
        .byte 124,2,2,28,2,2,124,0                  /* 3 */
        .byte 8,24,40,72,126,8,8,0                  /* 4 */
        .byte 126,64,64,124,2,66,60,0               /* 5 */
        .byte 60,64,64,124,66,66,60,0               /* 6 */
        .byte 126,2,4,8,16,16,16,0                  /* 7 */
        .byte 60,66,66,60,66,66,60,0                /* 8 */
        .byte 60,66,66,62,2,2,60,0                  /* 9 */
        .byte 0,24,24,0,24,24,0,0                   /* : */
        .byte 0,24,24,0,24,24,16,0                  /* ; */
        .byte 4,8,16,32,16,8,4,0                    /* < */
        .byte 0,0,126,0,126,0,0,0                   /* = */
        .byte 32,16,8,4,8,16,32,0                   /* > */
        .byte 60,66,2,12,16,0,16,0                  /* ? */
        .byte 60,66,90,90,92,64,60,0                /* @ */
        .byte 24,36,66,66,126,66,66,0               /* A */
        .byte 124,66,66,124,66,66,124,0             /* B */
        .byte 60,66,64,64,64,66,60,0                /* C */
        .byte 120,68,66,66,66,68,120,0              /* D */
        .byte 126,64,64,124,64,64,126,0             /* E */
        .byte 126,64,64,124,64,64,64,0              /* F */
        .byte 60,66,64,78,66,66,60,0                /* G */
        .byte 66,66,66,126,66,66,66,0               /* H */
        .byte 126,24,24,24,24,24,126,0              /* I */
        .byte 14,4,4,4,68,68,56,0                   /* J */
        .byte 66,68,72,112,72,68,66,0               /* K */
        .byte 64,64,64,64,64,64,126,0               /* L */
        .byte 66,102,90,90,66,66,66,0               /* M */
        .byte 66,98,82,74,70,66,66,0                /* N */
        .byte 60,66,66,66,66,66,60,0                /* O */
        .byte 124,66,66,124,64,64,64,0              /* P */
        .byte 60,66,66,66,74,68,58,0                /* Q */
        .byte 124,66,66,124,72,68,66,0              /* R */
        .byte 60,66,64,60,2,66,60,0                 /* S */
        .byte 126,24,24,24,24,24,24,0               /* T */
        .byte 66,66,66,66,66,66,60,0                /* U */
        .byte 66,66,66,66,36,36,24,0                /* V */
        .byte 66,66,66,90,90,102,66,0               /* W */
        .byte 66,36,24,24,24,36,66,0                /* X */
        .byte 66,36,24,24,24,24,24,0                /* Y */
        .byte 126,4,8,16,32,64,126,0                /* Z */
        .byte 56,32,32,32,32,32,56,0                /* [ */
        .byte 64,32,16,8,4,2,0,0                    /* backslash */
        .byte 56,8,8,8,8,8,56,0                     /* ] */
        .byte 16,40,68,0,0,0,0,0                   /* ^ */
        .byte 0,0,0,0,0,0,126,0                    /* _ */
        .byte 32,16,8,0,0,0,0,0                    /* grave */
        .byte 0,0,60,2,62,66,62,0                   /* a */
        .byte 64,64,92,98,66,98,92,0                /* b */
        .byte 0,0,60,66,64,66,60,0                  /* c */
        .byte 2,2,58,70,66,70,58,0                  /* d */
        .byte 0,0,60,66,126,64,60,0                 /* e */
        .byte 12,18,16,56,16,16,16,0                /* f */
        .byte 0,0,58,70,70,58,2,60                  /* g */
        .byte 64,64,92,98,66,66,66,0                /* h */
        .byte 16,0,48,16,16,16,56,0                 /* i */
        .byte 4,0,12,4,4,4,68,56                    /* j */
        .byte 64,64,68,72,112,72,68,0               /* k */
        .byte 48,16,16,16,16,16,56,0                /* l */
        .byte 0,0,108,82,82,82,82,0                 /* m */
        .byte 0,0,92,98,66,66,66,0                  /* n */
        .byte 0,0,60,66,66,66,60,0                  /* o */
        .byte 0,0,92,98,98,92,64,64                 /* p */
        .byte 0,0,58,70,70,58,2,2                   /* q */
        .byte 0,0,92,98,64,64,64,0                  /* r */
        .byte 0,0,62,64,60,2,124,0                  /* s */
        .byte 16,16,56,16,16,18,12,0                /* t */
        .byte 0,0,66,66,66,70,58,0                  /* u */
        .byte 0,0,66,66,66,36,24,0                  /* v */
        .byte 0,0,66,66,82,82,44,0                  /* w */
        .byte 0,0,66,36,24,36,66,0                  /* x */
        .byte 0,0,66,66,70,58,2,60                  /* y */
        .byte 0,0,126,4,24,32,126,0                 /* z */
        .byte 12,16,16,32,16,16,12,0                /* { */
        .byte 16,16,16,16,16,16,16,0                /* | */
        .byte 48,8,8,4,8,8,48,0                     /* } */
        .byte 0,0,50,76,0,0,0,0                    /* ~ */
        .byte 0,0,0,0,0,0,0,0                     /* DEL, never indexed */
        .org 0xf00
        .word 0x31474f4c, 0x813f8000, 0x853f8000, DATA
        .word 0, 0x100, 0x400, COLS, ROWS, STRIDE, 0x100
#ifdef XNU_SCREEN_SINK
        .word 0, 0, 0, 0, 0           @ No EMIT, status strings or formatter.
        .word log_draw_end-log_init, .Ldraw_line-log_init, .Lglyph_x-log_init
        .word log_init_end-log_init, log_putc_end-log_init
#else
        .word 0x900, 0x980, 0x9c0, 0xa00, 0x80030789
#endif
        .org 4096
