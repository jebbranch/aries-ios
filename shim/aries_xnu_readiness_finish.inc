/* Disarm before reading the private readiness snapshot. A RETURN
 * means observation returned; DATA.error may describe a rejected prerequisite.
 * No original printf/logger/shared kernel state is written here. */
        load32  r11, gate
        mov     r12, #0
#ifdef XNU_SCREEN_SINK
        ldr     r2, [r11]             @ Confirm that INIT never consumed the gate.
#endif
finish_disarm:
        str     r12, [r11]
        dmb     sy
#ifdef XNU_SCREEN_SINK
        mrs     r3, cpsr              @ No previous instruction changed NZCV.
        load32  r1, armed
        cmp     r2, r1
        fail_if ne, 8
        cmp     r0, sp
        fail_if ne, 8
        load32  r1, record
        ldr     r2, [r1, #0x28]
        cmp     r0, r2
        fail_if ne, 8
        ldr     r2, [r1, #0x24]
        cmp     r3, r2
        fail_if ne, 8
#endif
        load32  r11, record
        load32  r12, 0x813fa040
        ldr     r0, [r12]
        str     r0, [r11, #0x34]
        ldr     r1, [r11, #0x24]
        cmp     r0, r1
        fail_if ne, 8
        and     r1, r0, #0xff
        cmp     r1, #0x93
        fail_if ne, 8
        ldr     r0, [r12, #0x3c]
        ldr     r1, [r11, #0x28]
        cmp     r0, r1
        fail_if ne, 8
        ldr     r0, [r11, #4]
        cmp     r0, #0
        fail_if ne, 9
        ldr     r0, [r11, #8]
        cmp     r0, #0
        fail_if ne, 9
        ldr     r0, [r11]
        load32  r1, armed
        cmp     r0, r1
        fail_if ne, 9
        add     r0, r11, #0x0c
        mov     r1, #6
.Lrf1_zero_raw:
        ldr     r2, [r0], #4
        cmp     r2, #0
        fail_if ne, 9
        subs    r1, r1, #1
        bne     .Lrf1_zero_raw
        load32  r0, 0x902a2060
        ldmia   r0, {r1-r3}
        cmp     r1, #0
        fail_if ne, 10
        cmp     r2, #8
        fail_if ne, 10
        load32  r0, 0x800d8710
        cmp     r3, r0
        fail_if ne, 10
        load32  r0, 0x813fa068
        ldr     r1, [r0]
        ldr     r2, [r0, #0x10]
        cmp     r1, #0
        bne     .Lrf1_rejected
        load32  r3, 0x31524459
        cmp     r2, r3
        fail_if ne, 8
        b       .Lrf1_return
.Lrf1_rejected:
        cmp     r1, #22
        fail_if hi, 8
        cmp     r2, #0
        fail_if ne, 8
.Lrf1_return:
        mov     r0, #4
        str     r0, [r11, #4]
        load32  r0, returned
        dmb     sy
finish_commit:
        str     r0, [r11, #8]
        b       report
