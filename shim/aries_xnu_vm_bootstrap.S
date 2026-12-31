/* CPU0 inline VM candidate. Original VM allocator/protection code still runs. */
        .syntax unified
        .arm
        .section .text.aries_xnu_vm,"ax",%progbits
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm
        .equ CODE, 0x813f5000
        .equ DATA, 0x902a2000
#ifndef XNU_SHIM_CODE_END
#define XNU_SHIM_CODE_END 0x813f6000
#endif
#ifndef XNU_SHIM_RESERVED_BYTES
#define XNU_SHIM_RESERVED_BYTES 0x2000
#endif

        .org 0
vm_prebuild:
        @ Before any protection helper splits section 813 into default-XN pages.
        push    {r0-r12, lr}
        mrs     r0, cpsr
        push    {r0, r1}
        @ Original helper reaches bzero, whose NEON fast path clobbers q0/q1.
        @ VFP/NEON is already live in arm_init (7376/737A precede this hook).
        vpush   {d0-d3}
        sub     sp, sp, #8
        mov     r0, #0
        str     r0, [sp]              @ Fifth argument: execute permitted.
        load32  r0, 0x813f4000
        load32  r1, XNU_SHIM_CODE_END
        mov     r2, r0
        mov     r3, #2                @ Same APX=2 as the kernel ROX helper.
        load32  r12, 0x800d8a27
        blx     r12
#if defined(XNU_BOARD_CLOCK) || defined(XNU_PRINTF_LOG) || defined(XNU_ARM_INIT)
        @ Give scratch/IRQ stack explicit privileged RW, execute-never pages.
        mov     r0, #1
        str     r0, [sp]
        load32  r0, 0x813fa000
        load32  r1, 0x813fc000
        mov     r2, r0
        mov     r3, #0
        load32  r12, 0x800d8a27
        blx     r12
#endif
        add     sp, sp, #8
        vpop    {d0-d3}
        pop     {r0, r1}
        msr     cpsr_cxsf, r0
        pop     {r0-r12, lr}
        movw    r0, #0xed14           @ Displaced original MOVW; flags unchanged.
        ldr     pc, [pc, #-4]
        .word   0x800d73f9

        .org 0x100
vm_tail_start:
        ldr     r8, [r0]              @ Replay original LDR.W r8,[r0].
        add     r8, r8, #XNU_SHIM_RESERVED_BYTES
        ldr     pc, [pc, #-4]
        .word   0x800d7aed

        .org 0x400
vm_complete:
#if defined(XNU_BOARD_CLOCK) || defined(XNU_PRINTF_LOG) || defined(XNU_ARM_INIT)
        push    {r0-r12, lr}
        mrs     r0, cpsr
        push    {r0, r1}
#endif
        cpsid   aif
#if !defined(XNU_BOARD_CLOCK) && !defined(XNU_PRINTF_LOG) && !defined(XNU_ARM_INIT)
        load32  sp, DATA + 0x900
#endif
        load32  r4, DATA
        mov     r0, #0
        str     r0, [r4, #0x60]
        mov     r0, #7
        str     r0, [r4, #0x64]
        load32  r0, 0x800d8710
        str     r0, [r4, #0x68]
        ldr     r0, [r4]
        cmp     r0, #6
        bne     vm_bad_dgt
        ldr     r0, [r4, #4]
        cmp     r0, #0
        bne     vm_bad_dgt
        mrc     p15, 0, r5, c2, c0, 0
        str     r5, [r4, #0x6c]
        load32  r1, 0xffffc000
#ifdef XNU_VM_MEM
        @ TTBCR.N=2 means the low L1 is 4 KiB. Keep TTBR0 bits 12/13.
        bfc     r5, #0, #12
#else
        and     r5, r5, r1
#endif
        load32  r0, 0x85404000
        cmp     r5, r0
        bne     vm_bad_ttbr
        mrc     p15, 0, r0, c2, c0, 1
        str     r0, [r4, #0xb0]
        and     r0, r0, r1
        cmp     r0, r5
        bne     vm_bad_ttbr
        mrc     p15, 0, r0, c2, c0, 2
        str     r0, [r4, #0xb4]
        cmp     r0, #2
        bne     vm_bad_ttbr
        sub     r5, r5, #0x04000000   @ Active L1 table's existing linear VA.
        load32  r0, 0x204c            @ L1 index 813, little-endian table.
        ldr     r6, [r5, r0]
        and     r0, r6, #3
        cmp     r0, #1
        bne     vm_bad_l1
        load32  r1, 0xfffffc00
        and     r6, r6, r1
        load32  r0, 0x8540a000
        cmp     r6, r0
        blo     vm_bad_l1
        load32  r0, 0x87000000
        cmp     r6, r0
        bhs     vm_bad_l1
        sub     r6, r6, #0x04000000
        ldr     r0, [r6, #0x3d0]      @ VA813F4000 small-page descriptor.
        str     r0, [r4, #0x70]
        load32  r1, 0x853f4612
        cmp     r0, r1
        bne     vm_bad_pte

#if defined(XNU_BOARD_CLOCK) || defined(XNU_PRINTF_LOG) || defined(XNU_ARM_INIT)
        @ Six executable pages and two separate writable/XN data pages.
        @ Separate scratch pages were explicitly built writable/XN above.
        .macro extra_pte offset, expected
        ldr     r0, [r6, #\offset]
        load32  r1, \expected
        cmp     r0, r1
        bne     vm_bad_pte
        .endm
        extra_pte 0x3d8, 0x853f6612
        extra_pte 0x3dc, 0x853f7612
        extra_pte 0x3e0, 0x853f8612
        extra_pte 0x3e4, 0x853f9612
        extra_pte 0x3e8, 0x853fa413
        extra_pte 0x3ec, 0x853fb413
#endif
        ldr     r0, [r6, #0x3d4]
        str     r0, [r4, #0x74]
        load32  r1, 0x853f5612
        cmp     r0, r1
        bne     vm_bad_pte

        .macro mapcheck slot, field, expected
        load32  r0, (\slot * 4)
        ldr     r0, [r5, r0]
        str     r0, [r4, #\field]
        load32  r1, \expected
        cmp     r0, r1
        bne     vm_bad_map
        .endm
        mapcheck 0x020, 0x78, 0x0201041e
        mapcheck 0x047, 0x7c, 0x0471041e
        mapcheck 0x051, 0x80, 0x0511041e
        mapcheck 0x900, 0x84, 0x89110416
        mapcheck 0x901, 0x88, 0x89210416
        mapcheck 0x902, 0x8c, 0x89310416
        load32  r0, 0x3ffc
        ldr     r0, [r5, r0]
        str     r0, [r4, #0x90]
        load32  r1, 0x85409001
        cmp     r0, r1
        bne     vm_bad_high
        load32  r0, 0x814093c0
        ldr     r0, [r0]
        str     r0, [r4, #0xac]
        @ Original 7FB8/7FBC rewrites EVB AP bits to read-only (7FC0).
        load32  r1, 0x84004612
        cmp     r0, r1
        bne     vm_bad_high

        .macro globalcheck address, field, expected
        load32  r0, \address
        ldr     r0, [r0]
        str     r0, [r4, #\field]
        load32  r1, \expected
        cmp     r0, r1
        bne     vm_bad_memory
        .endm
        globalcheck 0x80456114, 0x94, 0x80000000
        globalcheck 0x80456118, 0x98, 0x84000000
        globalcheck 0x80456120, 0x9c, 0x03000000
        globalcheck 0x80000810, 0xa4, 0x85400000
        globalcheck 0x80437e20, 0xb8, 0x813f4000
        load32  r0, 0x80437e28
        ldr     r0, [r0]
        str     r0, [r4, #0xa0]
        load32  r1, 0xfff
        tst     r0, r1
        bne     vm_bad_avail
        load32  r1, 0x8540a000
        cmp     r0, r1
        blo     vm_bad_avail
        load32  r1, 0x87000000
        cmp     r0, r1
        bhs     vm_bad_avail
        mrc     p15, 0, r0, c13, c0, 4
        tst     r0, #3
        bne     vm_bad_clock
        load32  r1, 0x80000000
        cmp     r0, r1
        blo     vm_bad_clock
        load32  r2, 0x82fff000
        cmp     r0, r2
        bhi     vm_bad_clock
        ldr     r0, [r0, #0x59c]
        tst     r0, #3
        bne     vm_bad_clock
        cmp     r0, r1
        blo     vm_bad_clock
        cmp     r0, r2
        bhi     vm_bad_clock
        ldr     r0, [r0, #0x80]
        str     r0, [r4, #0xa8]
        load32  r1, 0x813f4700
        cmp     r0, r1
        bne     vm_bad_clock
        mov     r0, #8
        str     r0, [r4, #0x64]
#ifdef XNU_ARM_INIT
        @ AI1 checks the copied boot inputs before restoring this 64-byte frame.
        ldr     pc, [pc, #-4]
        .word   0x813f7000
#elif defined(XNU_BOARD_CLOCK)
        load32  r0, 0x813f89c0         @ Mark successful VM checks before restoring caller.
        load32  r12, 0x813f8900
        blx     r12
        pop     {r0, r1}
        msr     cpsr_cxsf, r0
        pop     {r0-r12, lr}
        mov     r0, #1                @ Displaced original MOV.W; preserve flags.
        ldr     pc, [pc, #-4]
        .word   0x800d8715
#elif defined(XNU_PRINTF_LOG)
        @ The original frame was captured before CPSID or a stack change.
        @ The controller invokes one fixed version printf, then returns here.
#ifdef XNU_PRINTF_ENTRY_DIAGNOSTICS
        @ Controller owns its future 16-byte diagnostic frame at SP-80.
        @ Clear without altering flags, so disabled entry is observable as zero.
        mov     r1, #0
        str     r1, [sp, #-80]
        str     r1, [sp, #-76]
        str     r1, [sp, #-72]
        str     r1, [sp, #-68]
#endif
        mov     r0, sp
        load32  r12, 0x813f6000
        blx     r12
#ifdef XNU_PRINTF_ENTRY_DIAGNOSTICS
        @ Capture expired private slots before any further stack operation.
        @ Controller never writes shared diagnostic state before CPU guards.
        sub     r12, sp, #80
        ldmia   r12, {r0-r3}
        load32  r12, DATA + 0xc4
        stmia   r12, {r0-r3}
#endif
        pop     {r0, r1}
        msr     cpsr_cxsf, r0
        pop     {r0-r12, lr}
vm_printf_restored:
        @ No continuation into idle, CNTV enable, GIC, or later arm_init.
        ldr     pc, [pc, #-4]
        .word   0x813f7000
#else
        b       vm_report
#endif
vm_bad_dgt:    mov r0, #1
        b vm_fail
#ifdef XNU_VM_MEM
vm_bad_ttbr:
        b vm_no_display
#else
vm_bad_ttbr:   mov r0, #2
        b vm_fail
#endif
vm_bad_l1:     mov r0, #3
        b vm_fail
vm_bad_pte:    mov r0, #4
        b vm_fail
#ifdef XNU_VM_MEM
vm_bad_map:
vm_bad_high:
        b vm_no_display
#else
vm_bad_map:    mov r0, #5
        b vm_fail
vm_bad_high:   mov r0, #6
        b vm_fail
#endif
vm_bad_memory: mov r0, #7
        b vm_fail
vm_bad_avail:  mov r0, #8
        b vm_fail
vm_bad_clock:  mov r0, #9
vm_fail:
        str     r0, [r4, #0x60]
        b       vm_report

#ifdef XNU_VM_MEM
        .org 0x9f0
vm_no_display:
        cpsid   aif
1:      b       1b
#endif
        .org 0xa00
vm_report:
#ifdef XNU_PRINTF_LOG
        @ A failed VM guard must never invoke the printf controller.
        ldr     pc, [pc, #-4]
        .word   0x813f7000
#endif
        cpsid   aif
        load32  sp, DATA + 0x900
        load32  r6, CODE + 0xc00
        load32  r7, DATA + 0x100
        mov     r0, #168
1:      ldr     r1, [r6], #4
        str     r1, [r7], #4
        subs    r0, r0, #1
        bne     1b
        load32  r6, CODE + 0xf00
        load32  r7, DATA + 0x108
        mov     r8, #21
2:      ldr     r0, [r6], #4
        load32  r1, DATA
        ldr     r1, [r1, r0]
        mov     r0, r7
        load32  r12, 0xffff01a0
        blx     r12
        add     r7, r7, #32
        subs    r8, r8, #1
        bne     2b
        load32  r6, DATA + 0x100
        load32  r7, 0x90008730
        mov     r8, #21
3:      mov     r0, r6
        mov     r1, r7
        load32  r12, 0xffff01b0
        blx     r12
        add     r6, r6, #32
        load32  r0, 0x8700
        add     r7, r7, r0
        subs    r8, r8, #1
        bne     3b
        dsb     sy
        load32  r12, 0x0510000c
        mov     r2, #1
        str     r2, [r12]
        dsb     sy
        mov     r3, #0x01000000
4:      subs    r3, r3, #1
        bne     4b
        load32  r12, 0x04700090
        str     r2, [r12]
        dsb     sy
5:      b       5b

        .macro line text
        .ascii "\text"
        .ascii "00000000               "
        .byte 0
        .endm
        .org 0xc00
        line "VM1:    "
        line "STATE:  "
        line "PC:     "
        line "TTE:    "
        line "PTE A:  "
        line "PTE B:  "
        line "TIMER:  "
        line "DSI:    "
        line "MDP:    "
        line "FB A:   "
        line "FB B:   "
        line "FB C:   "
        line "HIGH:   "
        line "G V:    "
        line "G P:    "
        line "MEM:    "
        line "AVAIL:  "
        line "TOP:    "
        line "CLOCK:  "
        line "DGT1:   "
        line "HELPER: "
        .org 0xf00
        .word 0x60,0x64,0x68,0x6c,0x70,0x74,0x78,0x7c,0x80,0x84,0x88
        .word 0x8c,0x90,0x94,0x98,0x9c,0xa0,0xa4,0xa8,4,0
        .org 4096
