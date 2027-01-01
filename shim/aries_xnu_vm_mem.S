/* MB1, bounded CPU0 14G61 vm_mem_bootstrap. Merged into report +200..FFF.
 * Never follow an unchecked pointer or write through the observed aliases.
 * The one-based BAD SLOT is cleared only after a complete pass.
 */
        .syntax unified
        .arm
        .section .text.aries_xnu_vm_mem,"ax",%progbits
        .equ INIT,  0x813fb200
        .equ STATE, 0x813fb400
        .equ PTE,   0x81443000
        .equ DESC,  0xc0016000
        .equ QUEUE, 0x80435a74
        .equ VM,    0x80435fc0
#ifdef XNU_VM_MEM_DYN
        .equ SNAPCOOKIE, 0x33504d53
        .equ DYN_ENTRY, 0x813f6680 @ timer-page dynamic checker entry
#endif
        .macro load32 reg, value
        movw    \reg, #((\value) & 0xffff)
        movt    \reg, #(((\value) >> 16) & 0xffff)
        .endm
        .macro read reg, address
        load32  \reg, \address
        ldr     \reg, [\reg]
        .endm
        .macro jump address
        ldr     pc, [pc, #-4]
        .word   \address
        .endm
        .macro reject error
#ifdef XNU_VM_MEM_DIAG
        .if \error == 79
        bne     mb_prev_failure
        nop                             @ Keep both original comparison PCs.
        .elseif \error == 80
        bne     mb_next_failure
        nop
        .else
#endif
        movne   r0, #\error
        .if (\error == 67) || (\error == 68) || (\error == 70) || (\error == 83)
        bne     mb_no_display
        .else
        bne     mb_fail
        .endif
#ifdef XNU_VM_MEM_DIAG
        .endif
#endif
        .endm
        .macro require reg, value, error
        load32  r12, \value
        cmp     \reg, r12
        reject  \error
        .endm
        .macro check address, value, error
        read    r2, \address
        require r2, \value, \error
        .endm
        .macro record address, value, slot, error
        check   \address, \value, \error
        str     r2, [r4, #\slot]
        .endm
        .macro stage value
        mov     r2, #\value
        str     r2, [r4, #4]
        .endm
        .macro save
        push    {r0-r12, lr}
        mrs     r1, cpsr
        push    {r0, r1}
        load32  r4, STATE
        .endm
        .macro restore
        pop     {r0, r1}
        msr     cpsr_fs, r1            @ Restore NZCVQ and GE, no change to A/I/F.
        pop     {r0-r12, lr}
        .endm
        .macro call target
        adr     lr, .Lret\@
        b       \target
.Lret\@:
        .endm

#if defined(XNU_VM_MEM_DIAG) || defined(XNU_VM_MEM_DYN)
        @ Sample the original queue globals once, before the first snapshot.
        @ Inputs are the original globals, not new CP15 observations.
        .org 0x110
mb_geometry:
        read    r0, 0x804351ac
        str     r0, [r4, #0x7c]
        read    r0, 0x80436098
        str     r0, [r4, #0x80]
        read    r0, 0x804351b0
        str     r0, [r4, #0x84]
        dsb     sy
#ifdef XNU_VM_MEM_DYN
        load32  r0, SNAPCOOKIE
#else
        load32  r0, 0x32504d53
#endif
        str     r0, [r4, #0x88]
        bx      lr
#endif

#ifdef XNU_VM_MEM_DIAG
mb_prev_failure:
        @ Tests pin these literal PCs to the actual CMP instructions.
        load32  r1, 0x813f8e00
        mov     r12, r5
        mov     lr, #79
        b       mb_link_failure
mb_next_failure:
        load32  r1, 0x813f8e1c
        add     r12, r5, #4
        mov     lr, #80
mb_link_failure:
        @ R0/R2 still hold the exact operands of the failed CMP. Never
        @ dereference either operand, nor reread the descriptor here.
        str     r1, [r4, #0x8c]
        str     r12, [r4, #0x90]
        str     r0, [r4, #0x94]
        str     r2, [r4, #0x98]
        str     r3, [r4, #0x9c]
        dsb     sy
        load32  r12, 0x32444d56
        str     r12, [r4, #0xa0]
        mov     r0, lr
        b       mb_fail
#endif

        .org 0x200
mb_enter:
        @ AI checked R0=5A20, LR, both saved frames, input clearing,
        @ protector, CPU and scale. Its saved frame remains on the stack.
        load32  r4, STATE
        mov     r0, #0
#ifdef XNU_VM_MEM_DYN
        mov     r1, #42
#elif defined(XNU_VM_MEM_DIAG)
        mov     r1, #41
#else
        mov     r1, #31
#endif
        mov     r2, r4
1:      str     r0, [r2], #4
        subs    r1, r1, #1
        bne     1b
        record  INIT + 4, 8, 8, 42
        read    r1, INIT + 0x14
        str     r1, [r4, #0x0c]
        read    r1, INIT + 0x54
        str     r1, [r4, #0x10]
        record  0x80437e28, 0x85445000, 0x14, 43
        check   0x80437e2c, 0x87000000, 43
        check   0x80437e5c, 0x85445000, 43
        check   VM, 0xc0000000, 44
        check   VM + 0x14, 0, 44
        check   0x80456044, 0, 44
        call    mb_mapping_tables
        load32  r1, PTE
        mov     r3, #0
1:      add     r3, r3, #1
        str     r3, [r4, #0x74]
        ldr     r2, [r1], #4
        cmp     r2, #0
        reject  45
        cmp     r3, #92                @ Include the first following PTE.
        blo     1b
        mov     r2, #0
        str     r2, [r4, #0x74]
        stage   1
        restore
        movw    r0, #0x6264
        jump    0x8003cd0f

        .org 0x3a0
mb_mapped:
        @ 800AD39C, immediately after BL 800CDB1C. Its return value
        @ would otherwise be discarded by the overwritten LDR.W R0,[R8].
        save
        ldr     r3, [r4, #0x18]
        add     r9, r3, #1
        str     r9, [r4, #0x74]
        cmp     r3, #91
        movhs   r0, #46
        bhs     mb_fail
        cmp     r0, #0
        reject  47
        ldr     r2, [r4, #4]
        cmp     r2, #1
        reject  46
        load32  r2, 0x3bf
        and     r1, r1, r2
        require r1, 0x193, 48
        require r8, 0x80456044, 49
        require r11, VM + 0x14, 49
        require r5, 0x80437e5c, 49
        ldr     r0, [r8]
        ldr     r1, [r11]
        cmp     r0, r3
        cmpeq   r1, r3
        reject  49
        mov     r0, #0xc0000000
        add     r0, r0, r3, lsl #12
        cmp     r6, r0
        reject  50
        load32  r0, 0x85445000
        add     r0, r0, r9, lsl #12
        ldr     r1, [r5]
        cmp     r1, r0
        reject  51
        sub     r0, r0, #0x1000
        load32  r1, 0x413
        orr     r0, r0, r1
        load32  r1, PTE
        ldr     r2, [r1, r3, lsl #2]
        cmp     r0, r2
        reject  52
        ldr     r0, [r1, r9, lsl #2]
        cmp     r0, #0
        reject  53
        cmp     r3, #0
        streq   r2, [r4, #0x1c]
        str     r9, [r4, #0x18]
        mov     r1, #0
        str     r1, [r4, #0x74]
        cmp     r9, #91
        streq   r2, [r4, #0x20]
        moveq   r1, #2
        streq   r1, [r4, #4]
        restore
        ldr     r0, [r8]
        jump    0x800ad3a1

        .org 0x500
mb_queued:
        @ Just after the original vm_page_bootstrap complete label.
        save
        check   STATE + 4, 2, 54
        check   STATE + 0x18, 91, 54
        check   VM + 0x14, 91, 54
        record  VM + 8, 0x1b60, 0x3c, 55
        record  0x80456044, 0x14a0, 0x40, 56
        check   VM + 0x0c, 0x14a0, 56
        stage   3
#if defined(XNU_VM_MEM_DIAG) || defined(XNU_VM_MEM_DYN)
        call    mb_geometry
#endif
        mov     r10, #0
        call    mb_snapshot
        str     r3, [r4, #0x44]
        stage   4
        restore
        movw    r0, #0x76f2
        jump    0x8003d943

        .org 0x640
mb_terminal:
        load32  r4, STATE
        str     r0, [r4, #0x68]
        str     lr, [r4, #0x6c]
        mrs     r1, cpsr
        str     r1, [r4, #0x70]
        require r0, 0x80392f8b, 57
        require lr, 0x800dc7cd, 57
        ldr     r2, [r4, #0x10]
        cmp     r2, sp
        addeq   r2, r2, #0xa4
        cmpeq   r2, r7
        reject  58
        ldr     r2, [r4, #0x0c]
        sub     r3, r2, #0xc0
        cmp     sp, r3
        reject  58
        ldr     r3, [r2, #-4]
        require r3, 0x800d87a1, 58
        ldr     r3, [r2, #-24]
        require r3, 0x800dba11, 58
        read    r2, 0x80456000
        ldr     r3, [sp, #0x84]
        cmp     r2, r3
        reject  59
        cmp     r2, #0
        moveq   r0, #59
        beq     mb_fail
        check   STATE + 4, 4, 60
        check   STATE + 0x44, 0x1b60, 60
#ifdef XNU_VM_MEM_DYN
        @ MB3 free count is the runtime total minus the batch removed in this
        @ fixed six-page window. BATCH was computed and validated at snapshot A.
        ldr     r1, [r4, #0xa4]
        load32  r0, 7008
        sub     r1, r0, r1
        read    r2, VM + 8
        cmp     r2, r1
        movne   r0, #61
        bne     mb_fail
        str     r2, [r4, #0x48]
#else
        record  VM + 8, 0x1b58, 0x48, 61
#endif
        record  0x80456044, 0x14a6, 0x4c, 62
        read    r2, 0x80437548
        and     r2, r2, #255
        cmp     r2, #1
        reject  63
        str     r2, [r4, #0x5c]
        @ Check the original paging-map allocation without reporting the
        @ randomized VA, the offset, any seed bytes or the protector.
        read    r2, 0x80429dc4
        cmp     r2, #512
        movhs   r0, #64
        bhs     mb_fail
        load32  r3, 0xc1afe000
        add     r3, r3, r2, lsl #12
        read    r2, 0x80435038
        ldr     r1, [sp, #0x50]
        cmp     r2, r3
        cmpeq   r2, r5
        cmpeq   r2, r1
        reject  64
        mov     r2, #1
        str     r2, [r4, #0x60]
        stage   5
        mov     r10, #1
        call    mb_snapshot
        str     r3, [r4, #0x50]
#ifndef XNU_VM_MEM_DYN
        @ Verify the remaining eight descriptor states in index order.
        mov     r3, #0
        load32  r1, DESC + 7000 * 40
1:      add     r0, r3, #1
        str     r0, [r4, #0x74]
        ldr     r2, [r1, #0x1c]
        cmp     r3, #2
        movlo   r0, #0x40000
        movhs   r0, #0x10000
        addhs   r0, r0, #1
        cmp     r2, r0
        reject  65
        add     r1, r1, #40
        add     r3, r3, #1
        cmp     r3, #2
        streq   r3, [r4, #0x54]
        cmp     r3, #8
        blo     1b
        sub     r3, r3, #2
        str     r3, [r4, #0x58]
        mov     r2, #0
        str     r2, [r4, #0x74]
#endif
        check   INIT, 0, 66
        check   STATE, 0, 66
        check   STATE + 0x78, 0, 66
        check   0x902a2004, 0, 66
        check   0x902a205c, 4, 66
        stage   6
        dsb     sy
        load32  r0, 0x31424d56
        str     r0, [r4, #0x78]
        b       mb_report

mb_tables:
        mrs     r1, cpsr
        load32  r2, 0x3bf
        and     r1, r1, r2
        require r1, 0x193, 67
        mrc     p15, 0, r1, c2, c0, 0
        mrc     p15, 0, r2, c2, c0, 1
        load32  r3, 0xffffc000
        @ TTBR0 selects 1024 entries for N=2, TTBR1 uses the full L1.
        bfc     r1, #0, #12
        and     r2, r2, r3
        require r1, 0x85404000, 68
        cmp     r1, r2
        reject  68
        mrc     p15, 0, r1, c2, c0, 2
        cmp     r1, #2
        reject  68
        check   0x81407ffc, 0x85409001, 83
        check   0x814093c0, 0x84004612, 83
        check   0x8140604c, 0x85431001, 83
        check   0x81406400, 0x89110416, 83
        check   0x81406404, 0x89210416, 83
        check   0x81406408, 0x89310416, 83
        check   0x81404080, 0x0201041e, 83
        check   0x8140411c, 0x0471041e, 83
        check   0x81404144, 0x0511041e, 83
        load32  r1, 0x814313d0
        load32  r2, 0x853f4612
        mov     r3, #0
1:      ldr     r0, [r1], #4
        cmp     r0, r2
        reject  70
        add     r3, r3, #1
        add     r2, r2, #0x1000
        cmp     r3, #6
        subeq   r2, r2, #0x200
        addeq   r2, r2, #1
        cmp     r3, #8
        blo     1b
        bx      lr

mb_mapping_tables:
        check   0x81407000, 0x85443001, 69
        b       mb_tables

mb_snapshot:
        mov     r11, lr
        call    mb_mapping_tables
        record  VM, 0xc005b000, 0x24, 71
        check   VM + 4, 0xfffef000, 71
        record  0x80437e5c, 0x87000000, 0x28, 72
        check   0x80437e28, 0x85445000, 72
        check   0x80437e2c, 0x87000000, 72
        check   0x800044b4, 0x85400000, 73
        check   0x800044b8, 0x45000, 73
        record  0x800044c4, DESC, 0x2c, 74
        record  0x800044c8, 0xc005a700, 0x30, 74
        record  0x800044d0, 0x854a0, 0x34, 74
        check   0x804351a0, DESC, 75
        check   0x804351a8, 0x854a0, 75
        check   VM + 0x18, 0x854a0, 75
        check   VM + 0x1c, DESC, 75
        check   VM + 0x20, 0xc005a700, 75
        record  0x804351a4, 7008, 0x38, 76
        check   VM + 0x10, 7008, 76

        @ Verify every mapping before reading the descriptor array.
        load32  r1, PTE
        load32  r2, 0x85445413
        mov     r3, #0
1:      add     r3, r3, #1
        str     r3, [r4, #0x74]
        ldr     r0, [r1], #4
        cmp     r0, r2
        reject  77
        add     r2, r2, #0x1000
        cmp     r3, #91
        blo     1b
        str     r3, [r4, #0x64]
        ldr     r0, [r1]
        cmp     r0, #0
        reject  78

#ifdef XNU_VM_MEM_DYN
        @ Snapshot B/A: the dynamic checker lives in the timer page gap.
        jump    DYN_ENTRY
#else
        @ Check links in both directions and both sentinel pairs. Walk
        @ linearly over known VAs, never use an observed link as a pointer.
        load32  r5, DESC
        load32  r6, QUEUE
        load32  r8, 7008
        sub     r8, r8, r10, lsl #3
        add     r9, r8, r8, lsl #2
        add     r9, r5, r9, lsl #3
        sub     r9, r9, #80
        mov     r3, #0
1:      add     r3, r3, #1
        str     r3, [r4, #0x74]
        tst     r3, #1
        addeq   r1, r6, #8
        movne   r1, r6
        cmp     r3, #2
        movls   r2, r1
        subhi   r2, r5, #80
        ldr     r0, [r5]
        cmp     r0, r2
        reject  79
        cmp     r5, r9
        movhs   r2, r1
        addlo   r2, r5, #80
        ldr     r0, [r5, #4]
        cmp     r0, r2
        reject  80
        ldr     r0, [r5, #0x1c]
        cmp     r0, #0x30000
        reject  81
        ldr     r0, [r5, #0x24]
        cmp     r0, #1
        reject  81
        add     r5, r5, #40
        cmp     r3, r8
        blo     1b
        load32  r2, DESC
        ldm     r6, {r0, r1, r7, r8}
        cmp     r0, r9
        cmpeq   r1, r2
        add     r9, r9, #40
        add     r2, r2, #40
        cmpeq   r7, r9
        cmpeq   r8, r2
        reject  82
        mov     r1, #0
        str     r1, [r4, #0x74]
        bx      r11
#endif

mb_fail:
        load32  r4, STATE
        str     r0, [r4]
        mov     r1, #0
        str     r1, [r4, #0x78]
        b       mb_error_report
mb_report:
        cpsid   aif
        load32  sp, 0x813fc000
        jump    0x813f8000
        .org 0xf00
mb_error_report:
        @ Failures may precede the initial table pass. Never refresh if
        @ the display, timer, vectors, shim or active bases fail validation.
        call    mb_tables
        b       mb_report
        .org 0xff0
mb_no_display:
        cpsid   aif
1:      b       1b
        .org 0x1000
