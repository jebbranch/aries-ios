/* Compiler smoke probe for the Krait/ARMv7-A target used by the future shim. */
__attribute__((used, noinline)) unsigned aries_probe(unsigned value)
{
    return (value * 17u) ^ 0x41524953u;
}
