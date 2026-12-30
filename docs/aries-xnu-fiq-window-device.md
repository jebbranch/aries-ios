# fw1：VM 完成后的有界 raw 观察窗口

基线 `7f760c0`。承接[原32条F0拒绝路径](aries-xnu-fiq-window.md)，本轮新增实际
向量、初始化/arm/disarm及有限显示。原 printf 的 F guard 三条指令保持；
`813F603C` 的通过分支被明确截断为 stage5 返回，两个分支都不进入原 logger/printf。
本轮不尝试让 F0 printf 运行，不继续 `arm_init`。

## 固定布局与生命周期

候选 marker 为 **`aries.xnu_fiq=fw1`**，镜像 SHA-256 为
`e1e5b095000807bdce21497f8ab07ccc11f105116e6710f0f3ba449efd66cf28`。
以固定 prl3 SHA `361290fabf8e74eadbdc91132d52ec1324d714b4e42a0301aab512f8ae9c905e`
确定性重建并局部修改；stock/kernelcache SHA 沿用原固定输入。

| 区域 | 本轮用途 |
|---|---|
| `813F4000/5000/6000/7000` | 保留 DGT、VM、controller、旧失败报告；不与 fiq1 混用 |
| `813F8000` / PA `853F8000` | 复用原 logger 页：capture/arm/finish/F1 skip/报告 |
| `813F9000` | 原保留 ROX 页内放不可变23行模板，无新增保留页 |
| `813FA000` | 镜像自带零值 fresh gate，ARMED=`31574641` |
| `902A2C60..2CA0` | 64字节 record，不覆盖旧三异常栈 |
| `902A2CA0..2CC0` / `2CC0..2D00` | 32字节行缓冲 / 64字节绘图栈；低24字节 canary |
| 高向量 `+1C` → `+1C0` | 无共享寄存器损坏的 literal veneer → `813F8000` |

loader 的完整 payload copy 覆盖 gate 的 PA `853FA000`；原初始线性项
`813→85310402` 覆盖它，后续 VM prebuild 明确保留两页 RW/XN，gate 页 PTE 为
`853FA413`。这段 A32 早期事实来自 loader/原入口/VM 代码与最终镜像静态核对；
联合 replay 从较晚的 `800D6151` 开始，只在该动态范围观测 gate 首写来自 arm wrapper。
不把主机映射当作硬件 AP/XN、cache coherence 或异常路由证明。

VM 已写 `0/8/800D8710` 后，`813F57D0` 跳 arm wrapper：保存64字节帧、先 disarm，
完整初始化 record/buffer/stack，最后写 gate，再恢复寄存器/flags并补原 `MOV r1,0`。
执行原 guard 路径后，`813F57F4` 跳 finish，先清 gate，才复制 controller 四字诊断并验收。
正常 F0 active interval 共41个动态指令边界，包含 wrapper 尾部、原窗口子路径和 finish 前缀，
不能仍称“只有原32条”。失败或 RAW 捕获均 terminal，不异常返回、不清硬件源、不 WFI。

未 arm/初始化中/窗口关闭后，saved-mode非FIQ的入口无写 halt。
saved-mode=FIQ 则先失效 COMMIT，再清gate、写state3/error1，以无栈条纹覆盖标题并刷新；
不复用外层活动绘图栈。合法 armed 输入先保存六raw、逐字段读回，再 state2/commit；
无固定 PRE/LR/GPR fixture 公式。`SP_FIQ` 作 scratch，不声称保持其值。

## 上机前冻结的23行判据

本轮默认 stock 一次＋候选一次，不自动重试。恢复路径沿用长按电源、必要时按键进
fastboot/recovery或扣电池。只做 RAM boot；候选终止后等完整屏幕照片，再由用户手动恢复。

**RETURN 功能通过必须同时满足全部23行和关系**，不能仅看 cookie/title：

| 行 | 冻结要求 |
|---|---|
| `FW1 RETURN` | 标题完整，不是条纹或旧画面 |
| `VM1 / VMSTATE / PC` | `00000000 / 00000008 / 800D8710` |
| `STAGE` | `00000002` |
| `PRE / SP` | arm入口实际值；PRE为A32 SVC、I1/F0，SP八字节对齐且为本版路径预期 `803E6F00` |
| `E CPSR` | 与 PRE 逐bit一致；不固定A位/flags为主机样本 |
| `MPIDR / E MAGIC` | `FFFFFFFF / 32474944`，前者是未读哨兵 |
| `CPSR / SPSR / LR / R0 / R1 / R2` | 全部 `00000000`，只表示本轮空raw记录被finish验收 |
| `COOKIE / GATE` | `31574641 / 00000000` |
| `CAN A / CAN B` | `A55A3CC3 / 5AA5C33C` |
| `ERROR / STATE / COMMIT` | `00000000 / 00000004 / 31574652` |

SP判据来源：原入口literal计算的初始SP为 `803E6FB0`（见[入口审计](aries-xnu-entry-probe.md)），
当前原arm_init/VM保存路径至arm wrapper合计下降 `B0`。补充同镜像联合重放以该初始SP为输入，
24项检查通过并记录PRE SP=`803E6F00`，证据 `fw1-device-stack-model.json` 仅存out。
这仍是上机前预期，照片值不同须先保留现场，不直接通过。
finish内部只验E CPSR低8位=`93`；PRE与E CPSR逐bit相等须另对照照片，不能只凭STATE/COMMIT推定。

若出现 **`FW1 RAW`**，按原样保存六raw及全屏，不套用RETURN成功判据或旧fiq1公式。
其基础完整性要求 state2/commit=`31574643`、error0、双canary正确、gate0；
入口CPSR为A32 FIQ，SPSR为A32 SVC/I1，raw LR不解码为异常PC。
这表示记录器路径有输出，不能仅凭标题认证为硬件投递或首次事件。
RAW 下 PRE/SP 是较早 arm 入口状态；STAGE/E CPSR为尚未由finish写入的零值，
MPIDR/E MAGIC为原样 VM mailbox，均不作本次controller已采样/未执行的证据。
F1 被截断为 stage5/error7、state3/commit0并显示失败条纹；它是诊断失败，不算F0通过。
黑屏、部分画面、旧画面或没有ADB，都不能证明没有FIQ，也不算功能通过。

## 离线证据及限制

最终镜像同一实例重放三变体：F0 RETURN、F1 SKIP失败、显式合成raw经实际高向量进入捕获/显示。
检查原VM成功、八个实际PTE、高向量字节存活、唯一原VM高向量PTE更新
`800D7FC0: [814093C0]=84004612`、DGT/显示写集、ROX页存活、原printf入口零命中和独立像素。
F0的41个active边界另送最终向量/capture字节，逐例比较精确10次写（gate、状态、六raw、完成）。
该sweep是独立fixture，不含renderer；原API CPSR保留，另行提供明确清ITSTATE的合成saved输入，
不伪装为硬件SPSR。

11项专项覆盖初始化每个store前缀与旧record、关闭窗口后入口、六STR逐漏、
capture/report/formatter/draw各不同可达指令PC的合成saved-FIQ拒绝、真实字形与独立像素。
这些是模型中外部stop/restart的前缀样本，不是所有动态循环迭代或真实硬件嵌套证明。
保留两个反例：preclaim前第二个saved-SVC writer仍可完成；raw与旧值同为零时，
漏STR仍可通过逐值读回/cookie。写入发生由固定代码字节与精确写集另验，普通latch不证明首次事件。

复现入口：`tools/build_fiq_window_probe.py`、`tools/verify_fiq_window_artifact.py`、
`tools/audit_xnu_fiq_window_device.py`；本地日志前缀 `out/boot-probe/fw1-*`。
最终预检：243项全量单测（含11项本轮专项）、18项产物检查通过；
F0/F1/合成raw各24/17/22项联合检查及41个active边界的精确捕获写集检查全部通过。
Python/bash语法、Krait C交叉编译/Mach-O V7、汇编反汇编/无relocation、
固定kernelcache审计与镜像inspect通过。初版审计器把原VM唯一预期高向量PTE更新误判，
现仅接受精确事件 `800D7FC0: [814093C0]=84004612`，其余非预期写仍拒绝。
硬件FIQ投递/屏蔽语义、长期异步安全、SMP、原FIQ后续链、printf、完整arm_init、IRQ和用户态仍未验证。

本节为上机前冻结版本；本轮设备记录待追加，不倒改判据。

## 同轮stock正对照通过

实现/冻结判据提交 `266bc24` 后，root独占设备；初始Android boot ID
`c8d4ec0d-4a6b-4759-970e-0a968d567b85`，aries/msm8960/MI 2S、
transport/ro.serialno/硬件serial均433a63de，原kernel/完整cmdline与boot_completed=1全符。
显式ADB进入fastboot，经wrapper核product=MSM8960后，仅RAM boot一次固定stock
SHA `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
Sending/Booting OKAY（0.214/0.016秒）；新boot ID `ff15961c-84a6-4320-aeec-347413079fb0`，
身份、原kernel `3.4.113-perf-gd0a163f`、完整cmdline与boot_completed=1全通过。
绑定本轮候选SHA的单次runner重核243单测、18产物、三变体与41边界证据及9个源文件hash，
dispatch intent先落盘，不自动重复发送。证据 `fw1-round-*.json/log` 仅存out。
累计约60次RAM boot；本条候选尚未dispatch，无提权/分区写，不push。

## 候选单次上机：23行RETURN判据全部通过，恢复待核验

同轮stock已通过并提交 `ee844ff` 后，重新核验同一Android boot ID/身份及完整cmdline，
重核候选SHA与全部绑定预检，显式ADB进入fastboot，wrapper核product=MSM8960，
仅发送一次候选RAM boot。Sending/Booting OKAY（0.977/0.057秒），累计约61次。
镜像SHA仍为 `e1e5b095000807bdce21497f8ab07ccc11f105116e6710f0f3ba449efd66cf28`。

用户本轮完整照片SHA-256 `2d2a41df4b9332202d3e9ecf87dd5b31ecf5f70bcfc01c329b6c8ecfe5f67e1c`；
原图及转正副本仅留本地out，不提交。root与独立只读核对的23行转录完全相同：

```text
FW1 RETURN
VM1:     00000000
VMSTATE: 00000008
PC:      800D8710
STAGE:   00000002
PRE:     60000193
SP:      803E6F00
E CPSR:  60000193
MPIDR:   FFFFFFFF
E MAGIC: 32474944
CPSR:    00000000
SPSR:    00000000
LR:      00000000
R0:      00000000
R1:      00000000
R2:      00000000
COOKIE:  31574641
GATE:    00000000
CAN A:   A55A3CC3
CAN B:   5AA5C33C
ERROR:   00000000
STATE:   00000004
COMMIT:  31574652
```

标题完整、无失败条纹；PRE与E CPSR逐bit相同，A32 SVC/I1/F0，
SP八字节对齐且等于上机前冻结的803E6F00；六raw、gate、双canary及完成关系全部符合。
据此本次 **fw1有界RETURN功能通过**。这仅覆盖本次早期窗口，不证明没有硬件FIQ、
硬件投递/屏蔽语义、首次事件或长期异步安全，不放宽printf F guard，不继续arm_init。
本次新增有效证据是实际arm/原F0拒绝子路径/finish及报告链完成；不是完整XNU启动。

设备dispatch/照片转录记录为 `fw1-round-{candidate-dispatch,photo}.json`
及fastboot/product日志，仅存out；本条仍待用户手动恢复及新Android身份/boot ID核验。
没有追加RAM boot、提权或分区写，所有提交保留本地，不push。

## 用户手动恢复：Android核验通过

23行照片结果提交 `fae56b4` 后，用户确认已重启。root仅做精确serial绑定的只读核验：
transport/ro.serialno/ro.boot.serialno及cmdline硬件serial均433a63de，
aries/msm8960/MI 2S、原kernel `3.4.113-perf-gd0a163f`、完整cmdline与同轮stock逐字相同，
boot_completed=1，新boot ID `998d3ae3-7a28-4c7f-a91e-89a331bdad86`，与本轮初始及stock均不同。
证据 `fw1-round-recovery-android.json` 仅存out。本轮有界RETURN及用户手动恢复验收闭环；
不是候选自行返回Android。照片/恢复核验未增加RAM boot，累计仍约61次。
无提权、分区写或追加候选，不push。下一步须继续审查F0下日志共享写/原FIQ后续链的契约，
不能把本次短窗口RETURN当作放宽printf guard的依据。
