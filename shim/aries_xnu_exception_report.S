        .syntax unified
        .arm
        .section .text.aries_xnu_exception,"ax",%progbits
        .macro  load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm

        @ Replacement high-vector instructions. The builder copies these three
        @ guarded words only and preserves XNU's reset/SVC/IRQ/FIQ entries.
        .org    0x04
        b       exception_undef
        .org    0x0c
        b       exception_prefetch_abort
        .org    0x10
        b       exception_data_abort

        .macro  save_exception type
        cpsid   aif
        stmdb   sp!, {r0-r12, lr}
        mrs     r0, spsr
        stmdb   sp!, {r0}
        mov     r1, #\type
        b       exception_capture
        .endm

        .org    0x200
exception_undef:
        save_exception 1
exception_prefetch_abort:
        save_exception 2
exception_data_abort:
        save_exception 3

exception_capture:
        @ Frame: SPSR at +0, r0-r12 at +4..+52, exception LR at +56.
        ldr     r4, [sp]                @ SPSR: interrupted/fault CPSR.
        ldr     r5, [sp, #56]          @ Raw LR_und or LR_abt.
        mov     r6, r5
        cmp     r1, #3
        subeq   r6, r6, #8             @ Data-abort instruction PC.
        cmp     r1, #2
        subeq   r6, r6, #4             @ Prefetch-abort instruction PC.
        cmp     r1, #1
        subeq   r6, r6, #4             @ Undefined-instruction PC.

        mov     r7, #0                 @ Undef has no IFSR/DFSR or FAR.
        mov     r8, #0
        cmp     r1, #2
        beq     .Lread_prefetch_fault
        cmp     r1, #3
        beq     .Lread_data_fault
        b       .Lfault_registers_ready
.Lread_prefetch_fault:
        mrc     p15, 0, r7, c5, c0, 1  @ IFSR.
        mrc     p15, 0, r8, c6, c0, 2  @ IFAR.
        b       .Lfault_registers_ready
.Lread_data_fault:
        mrc     p15, 0, r7, c5, c0, 0  @ DFSR.
        mrc     p15, 0, r8, c6, c0, 0  @ DFAR.
.Lfault_registers_ready:
        load32  r9, 0x840048c0
        str     r1, [r9]
        str     r6, [r9, #4]
        str     r5, [r9, #8]
        str     r4, [r9, #12]
        str     r7, [r9, #16]
        str     r8, [r9, #20]
        mrc     p15, 0, r2, c1, c0, 0
        tst     r2, #1
        beq     .Lphysical_fb
        load32  r2, 0x85100000
        b       .Lfb_base_ready
.Lphysical_fb:
        load32  r2, 0x89100000
.Lfb_base_ready:
        str     r2, [r9, #36]

        cmp     r1, #1
        beq     .Lformat_undef
        cmp     r1, #2
        beq     .Lformat_prefetch
        load32  r0, 0x84004940
        load32  r10, 0x84004a00
        load32  r11, 0x84004a60
        b       .Lformat_values
.Lformat_undef:
        load32  r0, 0x84004900
        load32  r10, 0x840049c0
        load32  r11, 0x84004a20
        b       .Lformat_values
.Lformat_prefetch:
        load32  r0, 0x84004920
        load32  r10, 0x840049e0
        load32  r11, 0x84004a40
.Lformat_values:
        load32  r9, 0x840048c0
        str     r0, [r9, #24]
        str     r10, [r9, #28]
        str     r11, [r9, #32]
        ldr     r1, [r9, #4]
        load32  r0, 0x84004960
        add     r0, r0, #4
.Lhex_pc_call:
        adr     lr, .Lhex_pc_return
        b       format_hex8
.Lhex_pc_return:
        ldr     r1, [r9, #8]
        load32  r0, 0x84004980
        add     r0, r0, #4
        adr     lr, .Lhex_lr_return
        b       format_hex8
.Lhex_lr_return:
        ldr     r1, [r9, #12]
        load32  r0, 0x840049a0
        add     r0, r0, #6
        adr     lr, .Lhex_cpsr_return
        b       format_hex8
.Lhex_cpsr_return:
        ldr     r1, [r9, #16]
        ldr     r0, [r9, #28]
        cmp     r1, #1                 @ UDF's "FSR" label is one char shorter.
        addeq   r0, r0, #5
        addne   r0, r0, #6
        adr     lr, .Lhex_fsr_return
        b       format_hex8
.Lhex_fsr_return:
        ldr     r1, [r9, #20]
        ldr     r0, [r9, #32]
        cmp     r1, #1                 @ UDF's "FAR" label is one char shorter.
        addeq   r0, r0, #5
        addne   r0, r0, #6
        adr     lr, .Lhex_far_return
        b       format_hex8
.Lhex_far_return:

        ldr     r0, [r9, #24]
        ldr     r1, [r9, #36]
        load32  r10, 0x8730
        add     r1, r1, r10
        adr     lr, .Lreport_line0_return
        load32  r12, CONSOLE_DRAW_LINE_VA
        bx      r12
.Lreport_line0_return:
        load32  r0, 0x84004960
        ldr     r1, [r9, #36]
        load32  r10, 0x10e30
        add     r1, r1, r10
        adr     lr, .Lreport_line1_return
        load32  r12, CONSOLE_DRAW_LINE_VA
        bx      r12
.Lreport_line1_return:
        load32  r0, 0x84004980
        ldr     r1, [r9, #36]
        load32  r10, 0x19530
        add     r1, r1, r10
        adr     lr, .Lreport_line2_return
        load32  r12, CONSOLE_DRAW_LINE_VA
        bx      r12
.Lreport_line2_return:
        load32  r0, 0x840049a0
        ldr     r1, [r9, #36]
        load32  r10, 0x21c30
        add     r1, r1, r10
        adr     lr, .Lreport_line3_return
        load32  r12, CONSOLE_DRAW_LINE_VA
        bx      r12
.Lreport_line3_return:
        ldr     r0, [r9, #28]
        ldr     r1, [r9, #36]
        load32  r10, 0x2a330
        add     r1, r1, r10
        adr     lr, .Lreport_line4_return
        load32  r12, CONSOLE_DRAW_LINE_VA
        bx      r12
.Lreport_line4_return:
        ldr     r0, [r9, #32]
        ldr     r1, [r9, #36]
        load32  r10, 0x32a30
        add     r1, r1, r10
        adr     lr, .Lreport_line5_return
        load32  r12, CONSOLE_DRAW_LINE_VA
        bx      r12
.Lreport_line5_return:
        dsb     sy
        load32  r12, 0x0510000c
        mov     r2, #1
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
.Lreport_mdp_delay:
        subs    r3, r3, #1
        bne     .Lreport_mdp_delay
        load32  r12, 0x04700090
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
.Lreport_dsi_delay:
        subs    r3, r3, #1
        bne     .Lreport_dsi_delay
.Lreport_halt:
        b       .Lreport_halt

format_hex8:
        load32  r5, 0x84004a80
        mov     r2, #8
        mov     r3, #28
.Lformat_hex_loop:
        mov     r4, r1, lsr r3
        and     r4, r4, #0xf
        ldrb    r4, [r5, r4]
        strb    r4, [r0], #1
        subs    r3, r3, #4
        subs    r2, r2, #1
        bne     .Lformat_hex_loop
        bx      lr

        .org    0x700
exception_font_map:
        .byte   0,0,0,0,0,0,0,0,0,0,0,0,0,0,0,0
        .byte   14,15,20,21,22,16,17,23,18,24,30,0,0,0,0,0
        .byte   0,1,25,2,3,4,26,0,27,5,0,0,28,6,7,0
        .byte   29,0,8,9,10,11,12,0,13,0,0,0,0,0,0,19
        .org    0x740
exception_font_data:
        .byte 0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00 @ space
        .byte 0x18,0x24,0x42,0x42,0x7e,0x42,0x42,0x00 @ A
        .byte 0x3c,0x42,0x40,0x40,0x40,0x42,0x3c,0x00 @ C
        .byte 0x78,0x44,0x42,0x42,0x42,0x44,0x78,0x00 @ D
        .byte 0x7e,0x40,0x40,0x7c,0x40,0x40,0x7e,0x00 @ E
        .byte 0x18,0x18,0x18,0x18,0x18,0x18,0x7e,0x00 @ I
        .byte 0x42,0x66,0x5a,0x5a,0x42,0x42,0x42,0x00 @ M
        .byte 0x42,0x62,0x52,0x4a,0x46,0x42,0x42,0x00 @ N
        .byte 0x7c,0x42,0x42,0x7c,0x48,0x44,0x42,0x00 @ R
        .byte 0x3c,0x42,0x40,0x3c,0x02,0x42,0x3c,0x00 @ S
        .byte 0x7e,0x18,0x18,0x18,0x18,0x18,0x18,0x00 @ T
        .byte 0x42,0x42,0x42,0x42,0x42,0x42,0x3c,0x00 @ U
        .byte 0x42,0x42,0x42,0x42,0x42,0x24,0x18,0x00 @ V
        .byte 0x42,0x24,0x18,0x18,0x18,0x24,0x42,0x00 @ X
        .byte 0x3c,0x42,0x46,0x4a,0x52,0x62,0x3c,0x00 @ 0
        .byte 0x18,0x38,0x18,0x18,0x18,0x18,0x7e,0x00 @ 1
        .byte 0x7e,0x40,0x40,0x7c,0x02,0x42,0x3c,0x00 @ 5
        .byte 0x3c,0x42,0x40,0x7c,0x42,0x42,0x3c,0x00 @ 6
        .byte 0x3c,0x42,0x42,0x3c,0x42,0x42,0x3c,0x00 @ 8
        .byte 0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x7e @ underscore
        .byte 0x3c,0x42,0x02,0x0c,0x30,0x40,0x7e,0x00 @ 2
        .byte 0x7c,0x02,0x02,0x1c,0x02,0x02,0x7c,0x00 @ 3
        .byte 0x08,0x18,0x28,0x48,0x7e,0x08,0x08,0x00 @ 4
        .byte 0x7e,0x02,0x04,0x08,0x10,0x10,0x10,0x00 @ 7
        .byte 0x3c,0x42,0x42,0x3e,0x02,0x04,0x38,0x00 @ 9
        .byte 0x7c,0x42,0x42,0x7c,0x42,0x42,0x7c,0x00 @ B
        .byte 0x7e,0x40,0x40,0x7c,0x40,0x40,0x40,0x00 @ F
        .byte 0x42,0x42,0x42,0x7e,0x42,0x42,0x42,0x00 @ H
        .byte 0x40,0x40,0x40,0x40,0x40,0x40,0x7e,0x00 @ L
        .byte 0x7c,0x42,0x42,0x7c,0x40,0x40,0x40,0x00 @ P
        .byte 0x00,0x18,0x18,0x00,0x18,0x18,0x00,0x00 @ colon

        .org    0x8c0
exception_record:
        .space  40, 0
        .org    0x900
report_type_undef:
        .asciz  "UDF               "
        .org    0x920
report_type_prefetch:
        .asciz  "PREFETCH          "
        .org    0x940
report_type_data:
        .asciz  "DATA              "
        .org    0x960
report_pc:
        .asciz  "PC: 00000000      "
        .org    0x980
report_lr:
        .asciz  "LR: 00000000      "
        .org    0x9a0
report_cpsr:
        .asciz  "CPSR: 00000000    "
        .org    0x9c0
report_fsr_undef:
        .asciz  "FSR: 00000000     "
        .org    0x9e0
report_fsr_prefetch:
        .asciz  "IFSR: 00000000    "
        .org    0xa00
report_fsr_data:
        .asciz  "DFSR: 00000000    "
        .org    0xa20
report_far_undef:
        .asciz  "FAR: 00000000     "
        .org    0xa40
report_far_prefetch:
        .asciz  "IFAR: 00000000    "
        .org    0xa60
report_far_data:
        .asciz  "DFAR: 00000000    "
        .org    0xa80
exception_hex_digits:
        .ascii  "0123456789ABCDEF"
        .org    4096
