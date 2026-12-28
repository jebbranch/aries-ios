/* RAM-only validation of a candidate executable staging address on Aries. */
        .syntax unified
        .arm
        .section .text.aries_staging_probe,"ax",%progbits
        .balign 4
start:
        .rept 8
        mov     r0, r0                  @ Preserve the legacy zImage header slots.
        .endr
        b       probe_entry
        .word   0x016f2818              @ ARM Linux zImage magic.
        .word   0                       @ Position-independent image.
        .word   ZIMAGE_TOTAL_SIZE

probe_entry:
        cpsid   if
        adr     r5, start
        movw    r4, #(STAGING_ADDRESS & 0xffff)
        movt    r4, #((STAGING_ADDRESS >> 16) & 0xffff)
        cmp     r5, r4
        beq     relocated_entry

        mov     r6, #1024               @ Copy this complete 4 KiB probe prefix.
copy_prefix:
        ldr     r7, [r5], #4
        str     r7, [r4], #4
        subs    r6, r6, #1
        bne     copy_prefix

        dsb     sy
        mcr     p15, 0, r0, c7, c5, 0  @ Invalidate I-cache before executing the copy.
        isb     sy
        sub     r4, r4, #4096
        add     r4, r4, #(relocated_entry - start)
        bx      r4

relocated_entry:
        cmp     r2, #0                  @ r2 is the Linux ATAG pointer.
        beq     chain_to_stock_zimage
        mov     r5, r2
        ldr     r6, [r5]
        ldr     r7, [r5, #4]
        cmp     r6, #2
        blo     chain_to_stock_zimage
        movw    r11, #1
        movt    r11, #0x5441            @ ATAG_CORE = 0x54410001.
        cmp     r7, r11
        bne     chain_to_stock_zimage

        mov     r10, #1024              @ Bound the ATAG walk to 4 KiB of tag data.
scan_atags:
        ldr     r6, [r5]
        ldr     r7, [r5, #4]
        cmp     r7, #0                  @ ATAG_NONE.
        beq     chain_to_stock_zimage
        cmp     r6, #2
        blo     chain_to_stock_zimage
        cmp     r6, r10
        bhi     chain_to_stock_zimage
        cmp     r6, #256                @ Reject an implausible tag length.
        bhi     chain_to_stock_zimage
        movw    r11, #9
        movt    r11, #0x5441            @ ATAG_CMDLINE = 0x54410009.
        cmp     r7, r11
        beq     inspect_cmdline
        add     r5, r5, r6, lsl #2
        subs    r10, r10, r6
        bne     scan_atags
        b       chain_to_stock_zimage

inspect_cmdline:
        add     r8, r5, #8              @ ATAG_CMDLINE payload start.
        add     r9, r5, r6, lsl #2
        sub     r9, r9, #13             @ Last candidate for a 13-byte match.
        adr     r4, source_token
find_token:
        cmp     r8, r9
        bhi     chain_to_stock_zimage
        mov     r11, #0
compare_token:
        ldrb    r12, [r8, r11]
        ldrb    r3, [r4, r11]
        cmp     r12, r3
        bne     next_token
        add     r11, r11, #1
        cmp     r11, #13
        bne     compare_token

        adr     r4, probe_token
        mov     r11, #0
write_token:
        ldrb    r3, [r4, r11]
        strb    r3, [r8, r11]
        add     r11, r11, #1
        cmp     r11, #13
        bne     write_token
        b       chain_to_stock_zimage

next_token:
        add     r8, r8, #1
        b       find_token

chain_to_stock_zimage:
        movw    r4, #((KERNEL_LOAD_ADDRESS + 4096) & 0xffff)
        movt    r4, #(((KERNEL_LOAD_ADDRESS + 4096) >> 16) & 0xffff)
        bx      r4

source_token:
        .ascii  "user_debug=31"
probe_token:
        .ascii  "aries.probe=1"

        .org    4096
original_zimage:
