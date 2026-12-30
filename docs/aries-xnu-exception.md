# XNU early-stop report — implementation baseline

Target: the pinned iPhone5,1 iOS 10.3.4 kernelcache on Aries, RAM-only.
The first draft adds three guarded vector branches and a framebuffer formatter.
It has only been assembled independently; no complete candidate or device test
has passed. This baseline preserves the draft before further changes.

Known defects found during review: Undef PC must use SPSR.T (ARM LR-4,
Thumb LR-2, as in this kernelcache at 0x80005024..0x80005030); formatter field
offsets incorrectly compare FSR/FAR values with the exception kind; JSON patch
metadata assumes every patch has word fields; code-PA metadata omits 0x4000.
The draft also depends on a separate renderer and preinstalled banked stacks.

Required gate: build/inspect both injected-UDF and real-path images, audit all
vector/code/data ranges and original carrier bytes, pass local preflight, then
run a same-round stock control. The injected exception must produce readable
values matching its actual PC/LR/CPSR before running the real path. No exception
report has yet been observed. Pure loops, deadlocks and unresponsive hardware
do not necessarily raise a synchronous exception.
