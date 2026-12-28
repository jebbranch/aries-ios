/* First-stage diagnostic for the Mi 2S. The original zImage follows this page. */
        .syntax unified
        .arm
        .section .text.aries_probe,"ax",%progbits
        .balign 4
start:
        .rept 8
        mov     r0, r0                  @ Legacy zImage entry slots; preserve r0-r2.
        .endr
        b       original_zimage         @ No stack, load/store, or hardware access.
        .word   0x016f2818              @ ARM Linux zImage magic.
        .word   0                       @ Position-independent image.
        .word   original_zimage - start + ORIGINAL_ZIMAGE_SIZE
        .org    4096
original_zimage:
