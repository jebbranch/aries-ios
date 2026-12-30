# prl3 F0 拒绝窗口：精确路径与独立 raw fixture

承接 [fiq1 后续审查](aries-xnu-fiq-selftest.md#后续只读收口不能直接拼入-prl3)。
基线 `015bbf5`。本步只做主机实验，不生成新 boot 候选、不修改设备向量或原 F guard。
fiq1 的固定页与 DGT 冲突，固定 fixture 也不能充当真实 FIQ 协议；本步先把研究范围
缩至已经明确的 F0 拒绝路径，不进入 printf。

## 固定输入与窗口

原 prl3 镜像 SHA-256 固定为
`361290fabf8e74eadbdc91132d52ec1324d714b4e42a0301aab512f8ae9c905e`，
kernelcache 固定为
`bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`。
镜像及其 manifest 留在 `out/boot-probe/aries-xnu-printf-prl3.{img,json}`，不提交固件。

| 边界 | 精确含义 |
|---|---|
| 起点 `813F57D0`，包含 | VM 已通过检查并写入 STATE=8；即将清 controller 私有诊断槽 |
| 原 guard `813F6030..603C` | `AND r1,r12,#DF; CMP r1,#D3; BNE 813F6B00`，原字节 `df100ce2d30051e3b002001a` 保持 |
| 拒绝 stub `813F6B00..6B0C` | 写本轮诊断 stage=2，然后转入原返回路径 |
| 终点 `813F57F4`，不包含 | controller 已返回；VM 尚未复制诊断槽，也未恢复外层 VM 帧或运行 terminal reporter |

实际动态路径共32条 A32 指令，按执行次序保存 PC、机器码、寄存器 API 快照及所有数据读写。
起点来自已有单实例 joint replay 执行较早的 Thumb `800D6151` 到 VM 成功边界，
随后**主机在起点显式提供 F0 输入**。这不是设备采集的逐指令现场，也不模拟本机 F 写权限。
复用的 joint replay 仍有合成 CP14/CP15、timer/PAR、显示等待加速和 Unicorn 兼容处理，
完整限制随 JSON 保留；此前 A32/MMU 入口没有在这个实例中重放。

## 窗口内的写集与映射边界

窗口内25次 word 写全部位于 caller SP 以下的80字节中：准备阶段清4个诊断槽，
controller 保存14个通用寄存器/返回地址及2个状态字，再写4个诊断字和一次 stage=2。
这些写入不是 FIQ record，也不是共享 logger state。
16次数据读取来自返回时的保存帧。起点/终点之间无 CP15 转换寄存器访问、
页表或高向量数据访问；返回路径有原 `MSR CPSR`，不把它算作页表操作。

在这个**确定的动态 F0 路径**中，logger INIT、printf 及显示刷新均不可达。
`902A2C60..902A2D00` 没有被该路径写入；这只支持局部几何选择，
不证明初始化、结束报告、异步进入或扩大 printf 窗口的独占所有权。
joint machine 内的 boot-table 区和高向量页在窗口前后取实际内存快照；
相同哈希及关键描述符只是模型字节存活证据，不证明硬件 MMU/AP/XN 或缓存一致性。
本步没有给新设备代码页分配 VA/PA，也没有解决 fiq1 与 DGT 的冲突。

## 主机 CPSR 快照的限制

部分 A32 指令 hook 的 `reg_read(CPSR)` 快照包含 `0x800`，
而 controller 原 `MRS` 存入诊断槽的值为 `60000193`。
两者是不同的主机观察途径，原始值分别保留，不静默归一化。
这些 API 快照不能直接标作 Krait 上硬件 FIQ 进入时的 CPSR/SPSR，
也不能用来推断本机 IT 状态、F 写限制或安全控制。

本次26个边界出现非零 API ITSTATE。独立 Unicorn 2.1.4 最小复现中，
在 A32 block 的首个 hook 显式写入 `60000993` 后，同 block 的 API 继续显示该值，
执行 `MRS` 却得到 `60000193`；分支目标 hook 又显示 `60000193`。
测试机器码为 `0000a0e300100fe1000000ea0000a0e100200fe10000a0e1`
（MOV、MRS、B、NOP、MRS、NOP），ITSTATE mask=`0600FC00`。
本地复现脚本/输出为 `fiq-window-cpsr-api-repro.{py,json}`，四项观察检查通过。
该复现只说明 API/翻译块与执行 MRS 可以产生观察差异；
**尚未追到 prl3 replay 最初产生该位的指令**，不把复现当作根因已查清。

## 与 host1 的数据连接

本步沿用 [host1](aries-xnu-fiq-capture-model.md) 的真实汇编代码，
将窗口各条指令前的模型快照字段作为**另一个独立 fixture 的输入**。
两实例没有共同执行高向量、页表或原始 prl3 FIQ 链；
host1 的 `10000000` / `20000100` 仍只是主机模拟地址。
FIQ 入口 CPSR 和 raw LR 由主机构造并另行标注；即使 LR 取 `pc+4`，
也只是测试输入标签，不是硬件返回地址判定或异常 PC 解码。

验收同时比较六个 raw 字段、精确九次 word 写、整页 canary、
共享 r0-r7/SVC 银行保持和最终 halt。`SP_FIQ` 在 host1 中作临时寄存器，
这里只检查无栈内存访问，不声称保持 SP_FIQ。
另以显式合成的 ARM/Thumb、F0/F1、flags 和零/全一/指针样输入检查敏感性，
与窗口原快照分开标注。

每个 capture 动态指令前缀外部停止后，再构造 saved-mode=FIQ 的新入口：
要求新增写集恰为先清 COMMIT、再写 REJECTED，保留停下时的 payload 前缀，
不恢复外层。它只验证实际汇编在这个主机调度方式下的拒绝行为，
不证明硬件嵌套、首次事件、SMP 排他或异常时序。

必须保留两类反例：

1. 每个 payload STR 单独被 NOP 后，完成 cookie 仍可能出现，但六字段/精确写集不通过。
   每个字段预填为预期值的按位取反，避免哨兵恰与输入相同而掩盖漏写。
2. 首次 BUSY 写之前，另一个 saved-mode=SVC 写入者可以形成完整记录。
   因而普通 latch 不是“首次现场”或跨启动新鲜性证明。

host1 没有 generation 协议；初始 record 由主机准备。
未 arm/部分初始化、旧 generation、窗口结束 disarm、真实向量/新代码页存活和显示阶段
仍需另设计。没有 renderer 就没有出屏、draw 内重入或显示总线可用性的结论。
记录器访问失败或未出屏，也不能解释为没有 FIQ。

## 复现与下一步

```bash
python3 tools/audit_xnu_fiq_window.py firmware/extracted/kernelcache.iphone5.macho \
  --image out/boot-probe/aries-xnu-printf-prl3.img \
  -o out/boot-probe/fiq-window-audit.json
python3 tools/audit_xnu_fiq_window_capture.py out/boot-probe/fiq-window-audit.json \
  -o out/boot-probe/fiq-window-capture.json
```

本轮本地结果如下；各项均通过，反例项目的“通过”表示确实重现了所要求的反例：

| 验证 | 结果 |
|---|---|
| 固定镜像窗口审计 | 17项检查；32条动态指令、25次精确栈写、16次栈读 |
| 独立 raw 输入 | 160项：32个窗口快照＋128个显式合成敏感性输入 |
| 逐 capture 边界的合成 FIQ 重入 | 1,216项；只新增失效记录两笔写，外层不恢复 |
| 六个 payload STR 逐一遗漏 | 192项；cookie仍可完成，完整字段/写集拒绝 |
| preclaim 第二个 SVC 写入者 | 32项；第二份仍可完成，首次事件反例保留 |
| 新增专项 / 全量单测 | 16项 / 232项通过 |
| 其余本地预检 | Python/bash语法、Krait ARMv7 C交叉编译及Mach-O V7检查、原kernelcache审计、prl3镜像inspect通过 |

专项还覆盖9个窗口内独立 store 被逐一 NOP、guard 比较常量被替换但仍走相同拒绝路径、
重复动态 PC 编号、错误 raw 源寄存器，以及来源 JSON 的17个必需检查逐一缺失时拒绝。
consumer 仅核对输入 schema/契约，不认证外部 JSON；实际镜像绑定由上游 auditor 完成。
没有修改任何已生成的镜像或 host1 汇编；prl3、fiq1及原kernelcache整份 SHA 复核保持。

本地 `fiq-window-audit.json` SHA-256 为
`aa6f2f015c405053d15afcd94ef3c6b6c20feebc0f82ceca0dd21b7c525d6364`；
`fiq-window-capture.json` SHA-256 为
`713eb57a6a7682609f202a781b749aa73386cbb80b29773a5e0bf0d4b36b4e08`，
后者内嵌的 window JSON hash 与前者一致。
host1代码页仍为 `335ac547bc02e82e8c86cb731501a993294dd208952456b149578600088162c2`。
摘要、完整测试日志、kernelcache审计与inspect均以 `fiq-window-*` 保存在 `out/boot-probe/`。

本步保持原 F guard；
下一阶段要先设计有明确初始化/arm/disarm和失败语义的 raw-only 协议，
再审新页/向量与有限显示的联合接入，之后才判断是否值得新一轮真机实验。
这一步没有推进真实 IRQ、完整 `arm_init`、调度或用户态的已验证边界。

本轮没有设备命令、新 boot ID 或 RAM boot，累计仍约59次。
最近已核恢复记录见 [chronology](chronology.md)，不声称本轮重新核验设备状态。
全部留本地，不 push。

后续已实现独立[fw1设备候选](aries-xnu-fiq-window-device.md)，具体生命周期、扩大后的active边界和上机冻结判据见该专题；本页原prl3审计结果不变。
