/* AI1, CPU0 only. The low-vector page is inert data, never a reset target.
 * All continuations are pinned 14G61 Thumb addresses. No device IRQ enable.
 */
        .syntax unified
        .arm
        .section .text.aries_xnu_arm_init,"ax",%progbits
        .equ SHADOW, 0x813fa000
        .equ TREE,   0x813fb000
        .equ STATE,  0x813fb200
        .equ CPU,    0x803ea000
        .equ DATA,   0x902a2000
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm
        .macro resume address
        ldr     pc, [pc, #-4]
        .word   \address
        .endm
        .macro require reg, value, err
        load32  r12, \value
        cmp     \reg, r12
        movne   r0, #\err
        bne     ai_fail
        .endm
        .macro read32 reg, address
        load32  \reg, \address
        ldr     \reg, [\reg]
        .endm
        .macro check_at address, value, err
        read32  r2, \address
        require r2, \value, \err
        .endm
        .macro sample address, value, slot, err
        check_at \address, \value, \err
        str     r2, [r4, #\slot]
        .endm
        .macro step n
        mov     r2, #\n
        str     r2, [r4, #4]
        .endm
        .macro require_stage n, err
        check_at STATE + 4, \n, \err
        .endm

        .org 0
ai_start:
        @ VM saved r0-r12,lr and two words incl. entry CPSR. Check that
        @ snapshot before returning to the original MOV.W / BL pair.
        load32  r4, STATE
        mov     r1, #0
        mov     r2, #31
        mov     r3, r4
1:      str     r1, [r3], #4
        subs    r2, r2, #1
        bne     1b
        ldr     r1, [sp]
        load32  r2, 0x3bf              @ A/I, LE, A32, SVC. F is observed only.
        and     r1, r1, r2
        require r1, 0x193, 1
        mrc     p15, 0, r1, c0, c0, 5
        str     r1, [r4, #0x10]
        tst     r1, #0xff
        movne   r0, #2
        bne     ai_fail
        add     r1, sp, #64
        str     r1, [r4, #0x14]
        tst     r1, #15
        movne   r0, #3
        bne     ai_fail
        load32  r2, 0x803e0000
        sub     r1, r1, r2
        cmp     r1, #0x1000
        blo     ai_bad_stack
        cmp     r1, #0x7000
        bhi     ai_bad_stack
        sample  DATA + 0x60, 0, 8, 4
        sample  DATA + 0x64, 8, 12, 4
        b       ai_inputs
ai_bad_stack:
        mov     r0, #3
        b       ai_fail

        .org 0x100
ai_map:
        @ Instead of translating gPhysBase as a VA, use the already checked
        @ RW/XN page. Resume at the original LowExceptionVectorsAddr store.
        require r0, 0x84000000, 10
        require r6, 0x80456118, 10
        require r10, CPU, 10
        require_stage 1, 10
        load32  r1, STATE
        mov     r2, #2
        str     r2, [r1, #4]
        load32  r0, SHADOW
        resume  0x800d5cd3

        .macro copy_word stage, source, offset, expected, ret, err
        @ Preserve the original computations and both halves of each PA.
        @ Only these two 4-byte destinations are redirected. Call original
        @ bcopy with checked linear aliases instead of a new physical mapping.
        require r0, \source, \err
        require r2, 0x84000000 + \offset, \err
        orrs    r1, r1, r3
        bne     .Lbad_copy\@
        ldr     r1, [sp]
        cmp     r1, #4
        bne     .Lbad_copy\@
        require_stage \stage, \err
        sub     r0, r0, #0x04000000
        ldr     r1, [r0]
        require r1, \expected, \err
        load32  r1, STATE
        mov     r2, #(\stage + 1)
        str     r2, [r1, #4]
        load32  r1, SHADOW + \offset
        mov     r2, #4
        load32  lr, \ret
        resume  0x80008fa1
.Lbad_copy\@:
        mov     r0, #\err
        b       ai_fail
        .endm

        .org 0x180
ai_boot_args:
        b       ai_copy_boot
        .org 0x200
ai_cpu_entries:
        b       ai_copy_cpu
        .org 0x280
ai_clean:
        @ Only r0 is displaced at 800D5DD6. r1/r2/r12 are dead before or
        @ clobbered by the following native clean. r8 remains gVirtBase.
        require_stage 4, 13
        load32  r1, STATE
        mov     r2, #5
        str     r2, [r1, #4]
        load32  r0, SHADOW
        resume  0x800d5ddb

        .org 0x300
ai_clock:
        @ Replaces only direct CNTV enable, after all six original stores.
        push    {r0-r12, lr}
        mrs     r1, cpsr
        push    {r0, r1}
        require r0, 1, 14
        load32  r2, 0x3bf
        and     r1, r1, r2
        require r1, 0x193, 14
        load32  r4, STATE
        require_stage 5, 14
        ldr     r1, [r4, #0x14]
        add     r2, sp, #64
        cmp     r2, r1
        movne   r0, #14
        bne     ai_fail
        mrc     p15, 0, r1, c13, c0, 4
        require r1, 0x804090f0, 15
        ldr     r1, [r1, #0x59c]
        require r1, CPU, 15
        sample  0x80437df8, SHADOW, 0x18, 16
        sample  SHADOW + 0x260, 0x843d5c98, 0x1c, 17
        sample  SHADOW + 0x25c, 0x843e9000, 0x20, 18
        sample  CPU + 0xac, 0x84007000, 0x24, 19
        b       ai_page

        .org 0x440
ai_copy_boot:
        copy_word 2, 0x84437e04, 0x260, 0x843d5c98, 0x800d5d93, 11
ai_copy_cpu:
        copy_word 3, 0x84437e08, 0x25c, 0x843e9000, 0x800d5dd7, 12

        .org 0x5a0
ai_inputs:
        check_at DATA + 0x68, 0x800d8710, 4
        check_at 0x80437e14, 0, 5
        check_at 0x80000838, 0, 5
        check_at 0x803d5cd0, 0, 5
        check_at 0x80000830, TREE, 6
        check_at 0x80000834, 0xd0, 6
        check_at 0x803d5cc8, TREE, 6
        check_at 0x803d5ccc, 0xd0, 6
        sample  0x80454b14, TREE, 0x38, 6
        check_at 0x80454a58, TREE, 6
        check_at 0x80454a5c, 1, 6
        sample  TREE + 0x8c, 64, 0x3c, 7
        @ Never report entropy, the random output, or the stack protector.
        load32  r1, TREE + 0x90
        mov     r2, #16
        mov     r3, #0
1:      ldr     r0, [r1], #4
        orr     r3, r3, r0
        subs    r2, r2, #1
        bne     1b
        cmp     r3, #0
        moveq   r0, #7
        beq     ai_fail
        check_at CPU + 0x34, 0, 8     @ No external cache callback.
        check_at CPU + 0x7c, 0, 8
        check_at DATA + 0x5c, 3, 9
        step    1
        pop     {r0, r1}
        msr     cpsr_cxsf, r0
        pop     {r0-r12, lr}
        mov     r0, #1
        resume  0x800d8715

        .org 0x800
ai_terminal:
#ifdef XNU_VM_MEM
        @ MB1 intercepts MOVW at 8003CD0A, leaving all original label BLs
        @ intact. Preserve the input flags before the checks alter them.
        push    {r0-r12, lr}
        mrs     r1, cpsr
        push    {r0, r1}
        load32  r4, STATE
        require r0, 0x5a20, 30
#else
        @ Taken from the first vm_mem_bootstrap label call, after both
        @ original BLs. Use the original SP until the saved frames are checked.
        load32  r4, STATE
        require r0, 0x80392f7a, 30
#endif
        str     r0, [r4, #0x6c]
        require lr, 0x8003cc8f, 30
        str     lr, [r4, #0x70]
        mrs     r1, cpsr
        str     r1, [r4, #0x74]
        load32  r2, 0x3bf
        and     r1, r1, r2
        require r1, 0x193, 30
        require_stage 6, 31
        step    7
#ifdef XNU_VM_MEM
        add     r3, sp, #64
        str     r3, [r4, #0x54]
        ldr     r1, [r4, #0x14]
        sub     r2, r1, #0xc0
        cmp     r3, r2
#else
        str     sp, [r4, #0x54]
        ldr     r1, [r4, #0x14]
        sub     r2, r1, #0xc0
        cmp     sp, r2
#endif
        subeq   r2, r1, #0x1c
        cmpeq   r7, r2
        movne   r0, #32
        bne     ai_fail
        ldr     r2, [r1, #-4]
        require r2, 0x800d87a1, 33
        str     r2, [r4, #0x4c]
        ldr     r2, [r1, #-24]
        require r2, 0x800dba11, 34
        str     r2, [r4, #0x50]
        check_at 0x803d20a4, 0x80456000, 35
        read32  r1, 0x80456000
#ifdef XNU_VM_MEM
        ldr     r2, [sp, #0xc4]
#else
        ldr     r2, [sp, #0x84]
#endif
        cmp     r1, r2
        tsteq   r1, #0xff00
        movne   r0, #35
        bne     ai_fail
        cmp     r1, #0
        moveq   r0, #35
        beq     ai_fail
        mov     r2, #1
        str     r2, [r4, #0x48]
        load32  r1, TREE + 0x90
        load32  r3, 0x803ea91c
        mov     r2, #0
        mov     r5, #0
1:      ldr     r0, [r1, r2]
        cmp     r0, #0
        movne   r0, #36
        bne     ai_fail
        ldr     r0, [r3, r2]
        orr     r5, r5, r0
        add     r2, r2, #4
        cmp     r2, #64
        bne     1b
        cmp     r5, #0
        moveq   r0, #36
        beq     ai_fail
        str     r2, [r4, #0x40]
        sample  DATA + 0x5c, 4, 0x44, 37
        sample  0x80407b78, 0x03000000, 0x58, 38
        sample  0x80402328, 0x205, 0x5c, 39
        sample  0x8040232c, 0xb440, 0x60, 39
        sample  0x80402330, 0xec8, 0x64, 39
        sample  0x804087f8, 0x5a20, 0x68, 39
        check_at DATA + 4, 0, 40
        check_at STATE, 0, 40
        step    8
        dsb     sy
#ifdef XNU_VM_MEM
        resume  0x813f8200             @ MB1 restores the 64-byte frame.
#else
        load32  r1, 0x3149414b
        str     r1, [r4, #0x78]
        b       ai_report
#endif

        .org 0xb00
ai_page:
        @ Check every word of the completed inert page. The old sleep token
        @ gap is initialized with a private test pattern and must not change.
        load32  r5, SHADOW
        load32  r6, 0x80003000
        mov     r7, #0
1:      ldr     r0, [r6, r7]
        cmp     r7, #0x80
        beq     2f
        cmp     r7, #0x84
        beq     3f
        cmp     r7, #0x90
        blo     4f
        cmp     r7, #0xa0
        blo     5f
        load32  r1, 0x25c
        cmp     r7, r1
        ldreq   r0, [r4, #0x20]
        add     r1, r1, #4
        cmp     r7, r1
        ldreq   r0, [r4, #0x1c]
        b       4f
2:      load32  r0, 0x4d4f5358
        b       4f
3:      load32  r0, 0x52554e4e
        b       4f
5:      load32  r0, 0x51a1cafe
4:      ldr     r1, [r5, r7]
        cmp     r1, r0
        movne   r0, #20
        bne     ai_fail
        add     r7, r7, #4
        cmp     r7, #4096
        bne     1b
        str     r7, [r4, #0x28]
        sample  CPU + 0x80, 0x813f4700, 0x2c, 21
        sample  CPU + 0x74, 0x813f6000, 0x30, 22
        sample  CPU + 0x78, 0x813f6100, 0x34, 23
        check_at CPU + 0x7c, 0, 24
        check_at CPU + 0x84, 0, 24
        check_at CPU + 0x88, 0, 24
        check_at CPU + 0x70, 0x7fffffff, 25
        check_at CPU + 0x50, 0, 25
        check_at CPU + 0x54, 0, 25
        check_at CPU + 0x58, 0, 25
        check_at CPU + 0x5c, 0, 25
        check_at DATA + 0x5c, 3, 26
        check_at DATA + 4, 0, 26
        check_at 0x80000830, TREE, 27
        check_at 0x80000834, 0xd0, 27
        step    6
        pop     {r0, r1}
        msr     cpsr_cxsf, r1
        pop     {r0-r12, lr}
        load32  lr, 0x800d8787         @ The replaced Thumb BLX link.
        resume  0x800d8787

        .org 0xe00
ai_timer_fault:
        mov     r0, #41
ai_fail:
        load32  r4, STATE
        str     r0, [r4]
        mov     r1, #0
        str     r1, [r4, #0x78]
#ifdef XNU_VM_MEM
        @ Forward the original AI failure and partial progress, never
        @ alias the new report to the old state or its completion slot.
        ldr     r2, [r4, #4]
        load32  r4, 0x813fb400
        str     r0, [r4]
        str     r2, [r4, #8]
        str     r1, [r4, #0x78]
        resume  0x813f8f00             @ Validate translation before drawing.
#else
ai_report:
        cpsid   aif
        load32  sp, 0x813fc000
        resume  0x813f8000
#endif
        .org 0x1000
