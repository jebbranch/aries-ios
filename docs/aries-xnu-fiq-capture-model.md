# host1：FIQ 原始现场捕获的离线模型

基线 `2659d9a`。承接 [prl3 后续审查](aries-xnu-printf-sctlr.md#后续离线收口原-fiq-首-callee-与独立捕获的设计边界)，
本步实现独立的无栈、无显示、只终止的 A32 捕获核心，先验证寄存器银行与有限写集。
它没有接入 boot builder、高向量或现有 printf 路径，没有生成新 boot 候选或操作设备。
`aries.xnu_fiq=host1` 仅为离线模型标识，不是已经上机的 cmdline marker。

## 为什么先做独立 raw 核心

当前 printf 入口 F=0，原 guard 保持；现有 reporter 没有 FIQ 入口/私有存储契约。
FIQ 的 r8-r14 为独立银行，不能把通用异常帧中的这些值标成被打断 SVC 的寄存器。
本步只保存 raw 入口 CPSR、SPSR_FIQ、LR_FIQ 和共享 r0-r2，不计算异常 PC，不返回。

已有存储不能直接占用：logger INIT 会清 `813FA000..813FB000`，
board 候选以 `813FC000` 为 IRQ 栈顶；prl3 的 RW/XN 保留不证明 FIQ 独占。
framebuffer 尾页的 `C60..D00` 仅有160字节，也不足以直接搬入旧帧、renderer栈和独立record。
本模型不使用 renderer，因此不需要第四栈或 Q 字模；这些仍是未来真机接入的前置问题。

## 入口、记录与终止协议

源文件 [aries_xnu_fiq_capture_model.S](../shim/aries_xnu_fiq_capture_model.S)
要求显式定义 `ARIES_FIQ_OFFLINE_ONLY=1` 和 `FIQ_MODEL_RECORD`，缺任一项编译失败。
主机 fixture 使用 code=`10000000`、record=`20000100`，另测 code/record 搬移；
它们都是模拟地址，未分配为设备 VA/PA，也不声称拥有 Aries PTE 或真实物理别名。
代码页 RX、记录页 RW/XN，只映射这两页，不映射栈或 MMIO。

合法输入是 A32、little-endian、FIQ mode，且 SPSR 中的被打断模式为 SVC。
首条 `MRS r8,CPSR` 在 flags 改变前采样；r8-r13 是 FIQ bank scratch，
SP_FIQ 只作寄存器，不访问栈。r0-r7 及 SVC r8-r14 银行保持，raw LR_FIQ 不改写。
**非 FIQ 调用不在保持性保证内**：早退前 r8/r12 可能已改，且不会清旧 COMMIT。
cookie 缺失也只终止、不写记录，不能概括为所有拒绝都会清 COMMIT。

record 为64字节，偏移均为十六进制：

| 偏移 | 含义 |
|---|---|
| 00 | 输入 armed cookie `31415146` |
| 04 | state：0可用，1 BUSY，2 DONE，3 REJECTED |
| 08 | commit：初值0，完成为 `31514946` |
| 0C | raw 入口 CPSR |
| 10 | raw SPSR_FIQ |
| 14 | raw LR_FIQ |
| 18 / 1C / 20 | 共享 r0 / r1 / r2 |
| 24..3F | 保留，模型不写 |

检查 cookie、SPSR.mode、原 state=0、原 commit=0 后，普通 STR 写 BUSY，
再写六个 raw 字段，写 DONE、DMB、最后写 COMMIT，之后永久分支停机。
成功路径恰有9笔word写；不使用 CPS、CP14/15、VFP、CPUData、printf、GIC/timer或显示MMIO。
有 cookie 的非法 saved mode、已有 BUSY/DONE/REJECTED 或非零初始 commit，
先清 COMMIT、DMB，再写 REJECTED，保留原 payload，然后停机；不 ACK/EOI 或返回。

这些普通 LDR/STR 不是原子首次取得协议，DMB 也不构成主机以外的缓存/总线证明。
`complete()` 只检查 cookie+DONE+COMMIT 的形状；**完整验收还要比较六个原始字段、
精确写集、canary、寄存器保持和终止地址**，不能把该函数单独当行为判据。

## 离线验证与明确反例

15项专项测试通过，覆盖：

- 三组入口 flags/masks、SVC ARM/Thumb SPSR、LR及变化的共享GPR；包括0/FFFFFFFF和不同r0-r2。
- 真实 Unicorn SVC/FIQ 银行哨兵，未映射的 SP_FIQ scratch、共享r0-r7及SVC r8-r14保持。
- 精确9写、3读、整页canary；代码RX、记录RW/XN；只读及未映射record异常。
- 缺cookie、已有状态、陈旧commit、串行重复、其他被打断mode，以及不在范围内的非FIQ入口。
- 成功路径38个指令边界的部分记录检查；最后commit之前的前缀不能形成完整记录。
- 同样38个边界外部停止模拟后，构造 SPSR.mode=FIQ 的新入口，实际汇编清commit并写REJECTED。
  新入口终止，不恢复外层；宿主不预填输出字段，也不在运行中的code hook里强改PC。
- 显式代码/record搬移、编译门、完整43条主体连续解码、仅允许banked寄存器/flags/PC写、无relocation。

两类反例也作为通过所必需的测试保留：

1. 在首次 BUSY 写前换入另一个 saved-mode=SVC 写入者，第二份记录可形成完整形状，
   LR属于第二次输入。普通latch不能证明保留第一次事件或排除SMP写入者。
2. 单独禁用六个payload STR之一，commit仍可完成，但对应raw字段与输入不符；
   只有完成cookie不能检出任意漏写，完整字段比较必须保留。

FIQ->FIQ 合成重入的拒绝结果不证明硬件路由或任意嵌套安全；Unicorn未模拟本机
SCR/NMFI/F写语义、真实中断投递、异常覆盖时序、MMU、物理alias或缓存一致性。
这里也没有证明真实首次事件一定保存、显示能刷新或系统能从halt恢复。

复现专项验证：

```bash
python3 -m unittest discover -s tests -p test_xnu_fiq_capture_model.py -v
```

全量200项单测、Python/bash语法、Krait C交叉编译、模型ELF反汇编/无relocation及固定kernelcache审计通过。
模型4KiB section SHA-256为
`335ac547bc02e82e8c86cb731501a993294dd208952456b149578600088162c2`，
主体172字节/43条，halt另占1条。证据在out的
`fiq-host1-{focused-tests.log,full-tests.log,model.disasm,kernelcache-audit.json,summary.json}`。
测试不依赖固件；固定kernelcache审计为本轮额外回归检查，未修改其字节。

## 真机接入仍缺什么

下一步先冻结独立record的映射、保留区及整个调用窗口的生命周期，
明确高向量替换的原字节guard、最早可达入口与vector/PTE存活，再设计最小有限显示/合成入口自测。
需要独立解决重复/异常覆盖的失败可见性和显示栈预算，不直接复用现有日志状态或IRQ栈。
任何未来合成自测即使通过，也不能单独放宽F0 printf条件；真实FIQ路由/处理契约须另证。

本轮没有设备命令、新镜像SHA或新boot ID，累计仍约57次RAM boot。
最近一次已核验Android boot ID仍是 `2112e360-78f4-4735-8db9-b223c1690969`，
这里引用历史核验，不声称本轮重新采集设备状态。所有提交保留本地，不push。

后续已单独收敛为[fiq1合成入口自测](aries-xnu-fiq-selftest.md)：
新模块接入真实高向量与有限显示，host1本身保持纯离线；两者均不证明硬件FIQ投递或首次事件所有权。

fiq1后续已真机通过冻结17行及用户手动恢复验收，细节见上述专题；host1仍仅主机模型，
不能将fiq1结果倒填为host1硬件投递/首次事件证据。

后续[prl3最小窗口](aries-xnu-fiq-window.md)已把32条实际模型指令边界的数据输入本模块的独立fixture，
完成raw/精确写集、每capture边界拒绝重入及漏写/首次事件反例检查。
host1汇编字节和本页协议保持；没有接入prl3向量、MMU或renderer，
也未增加generation/初始化/结束disarm契约。原API CPSR中的ITSTATE位保留为模型输入，
不得称硬件FIQ SPSR。该步无新增RAM boot，累计仍约59次，详见窗口专题。
