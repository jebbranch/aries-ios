# CPU0 board clock / IRQ1：冻结功能候选

本步承接已真机通过的 `vm1`（`800D8710`），目标是在 `800D8786` 的
EntropyData 消费者调用前完成 CPU0 callback 安装、原 deadline consumer、
两次分别重装的 DGT PPI17 IRQ，以及持续早期屏幕日志的集中验收。
**irq1 真机未通过：`IRQ1=4/STATE=0`，GIC setup 读回 guard 失败；用户手动恢复 Android 已核验，累计约45次 RAM boot。**

唯一输入 marker：`aries.xnu_clock=irq1`。最终镜像
`out/boot-probe/aries-xnu-board-irq1.img`，27,887,616 bytes，SHA-256：
`95b4f141b869a7a5a73c8f4b03d08df3ed363bf7d908d3f1347a003197d00a55`。
固定 stock 与 kernelcache SHA 分别为
`fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`、
`bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`。
marker 只标识 boot header 输入，不证明代码执行。

## 已完成的离线子步骤

`tools/board_timer.py` 与 `shim/aries_xnu_board_timer.S` 提供独立的 4 KiB
callback 页（VA/PA `813F6000/853F6000`）。固定原版 `803D20B4` 指向
`803EA2B8`，该对象 `+20..34` 六个原始零字全部有 guard；仅写入
clockread/get/set 三个指针，让原 `800D874C..8766` 负责 CPUData 安装。
FIQ handler 与硬件寄存器二元组保持零，不伪装 Apple FIQ 契约。

- get/set 使用 local COUNT 与 MATCH；clockread 仍使用 global COUNT。
- 逻辑单位仍为 raw x4。正的 signed interval 向上除以四，非正数按立即到期，
  最小 raw delta 13；写 MATCH 后要求至少 10 raw ticks 的余量，最多四次重试。
- get 保留 signed 到期语义，乘四溢出时饱和到 int32。
- 不重置 COUNT、不写 CLEAR/ENABLE/CLK_CTL，保留已建立的 DGT epoch。
- DGT clockread 的独立 `XNU_BOARD_CLOCK` 模式在首个硬件样本到 epoch 更新完成
  之间保存并屏蔽 IRQ，最后恢复调用者 I；不假定 FIQ mask 可写。
- 所有失败必须接入集成报告；独立页默认的旧 DGT 报告不显示 board 错误，
  不能把该默认路径作为最终候选。

现有环境 `/tmp/aries-timer-test-venv/bin/python` 全量 **117 项测试通过**，
包含九项 decrementer 用例、IRQ exclusion 与旧模式保持检查。对本地固定
kernelcache 的六字 guard 及原安装指令已独立核验。以上仅是离线软件证据，
不证明 GIC 可访问、中断投递、真实 MATCH 余量或长期时钟服务。

## 固定版本集成与有界范围

原 `800D8782` 的 `BLX 80007FC8` 会直接写 CNTV/CNTKCTL，必须替换；
旧 `vm1` 仅保留 `[813F4000,813F6000)` 两页，不能直接续行新增代码页。
候选配套替换原 timer-enable 调用、静态 IRQ vector、独立 IRQ stack、
各追加页 ROX/RWNX、实际 source-table 安装与失败报告。

| 用途 | 虚拟地址 | 物理地址 / 权限 |
|---|---|---|
| DGT、VM、timer、IRQ、log 与保留代码页 | `[813F4000,813FA000)` | `[853F4000,853FA000)`，六页 ROX |
| logger transcript/state | `[813FA000,813FB000)` | `[853FA000,853FB000)`，RW/XN |
| 独立 banked IRQ stack | `[813FB000,813FC000)` | `[853FB000,853FC000)`，RW/XN |
| 原集中报告 scratch / 运行字段 | `[902A2000,902A3000)` | 既有 framebuffer 保留尾页 |

原 `800D8A26` 页粒度 helper 提前建立六页 ROX、两页 RW/XN，尾区保护
跳过全部八页；`end_kern=813F4000` 与 `topOfKernelData=85400000` 保持原值。
`800D8710` 中间验收检查八个实际 PTE 后透明恢复原现场并续行，不能只靠
主机合成表或构建成功声称权限正确。

有两项明确的原路径边界：

- `800D8714=fdf702fa` 的 `cpu_machine_idle_init(1)` 用 `ml_vtophys(gPhysBase)`
  建低向量别名。整镜重放中 `gPhysBase=84000000` 已无 VA 映射，原 lookup 返回0；
  强行把输入当 PA 又会把向量页复制到 prefix 所在物理页，覆盖 bootargs/跳板。
  本候选有 guard 地替换为 `NOP.W=aff30080`，省略 idle/sleep/SMP reset-vector 初始化。
- 原 `800D8786=eff79efb` 调用 `800C7EC6`，空 ADT 会在 `800C8158` 触发
  `EntropyData needed %lu bytes, but got %u.`，R1/R2为十六进制 `40/0`（需要64字节、取得0）。候选在 `8786`
  调用之前转入验收；没有合成 entropy，没有据此宣称到达原计划的 `879C`。

同机 installed Linux 与 ABOOT 二进制确认 distributor/CPU interface 为
`02000000/02002000`，DGT 为 **PPI17 上升沿**，不是电平 ACK/CLEAR 模型。
只用实际 IAR token EOI；mask、clear pending 与 EOI 各自有不同语义。
不修改 group/security 分类，不从 SVC 或 CTLR=1 推断安全世界/FIQ 路由。
继承的 enable/pending/active 状态必须显式检查、隔离或拒绝，不假定 ABOOT 清空。

审计输入：installed Linux SHA-256
`5a50c3142acde06b576b05ba8bf5df2cbfb4a9e973192a32b97a5d80060c18db`；
installed ABOOT SHA-256
`fe8d8bb01f7716b39706219df72603c46a0edc0da727865911ddc0448327c3b6`。
本地详证据在 `out/gic-research/gic-cpu0-contract.md`、
`installed-gic-contract.disasm` 与 `source-manifest.json`；固件和产物不入库。

屏幕 profile 只证明 `89100000` 起 `2A3000` bytes 的 framebuffer ownership。
即使 `902` section 映射更大，也不能在 `902A3000` 之后擅用内存。
新增数据位于上述独立追加页，末端 `853FC000` 小于 bootstrap tables `85400000`。

## IRQ 与日志行为

`813F7000` setup 要求 CPU0/SVC/I=1、当前 GIC controls 为支持的启用视图；
记录并保留 group/control，拒绝任意继承 active source，不补造 EOI。
按 TYPER 的1至32个 implemented bank 屏蔽来源；SGI 可能永久 enabled，
用 priority F0 与 PMR F0 排除，IRQ17 的 priority byte 单独 RMW 为 A0。
仅在 CPU I=1、17 disabled 时清旧 pending，先建立新 MATCH，再使能17。
这些 guard 不证明安全世界、组别或 FIQ 分类。

集中验收从原 `timer_resync_deadlines=800D5F54` 请求两次独立诊断 deadline：
CPUData `+108/+10C=now+270000`、`+D8/+DC=0`、`+110 bit1=0`。
原 clock/getdec/setdec dispatcher 与新 callback 共同执行。
IRQ handler 用真实 IAR token 原样 EOI；64字节整数异常帧保存 SPSR，
用 `SUBS PC,LR,#4` 返回原 ARM/Thumb 状态。每次等待最多 `01000000` 次。
第二次 IRQ 后 mask17，再设27000 logical ticks 的第三次 alarm，在 CPU I=0
而 source masked 时最多 `00100000` 次 getdec 轮询等待实际到期，要求没有第三次 IRQ。
这验证源屏蔽，不代表撤销 MATCH、清 pending 或完整 timer cancellation。

日志 hook 原 `conslog_putc=80031160` 的受 guard 入口，保留真实
`__doprnt_log=80030788` 格式化；72列×48行，换行/折行刷新、滚屏。
CPU0/SVC/I=1 才绘制并刷新，I=0 只更新 transcript、延迟重绘；IRQ/FIQ、
其他 CPU 和重入被拒绝。三条主动状态明确带 `ARIES:` 标签：
`early screen log attached`、`VM checks passed`、`CPU0 timer ready`。
它们不是原 XNU 自发日志；没有据此宣称完整 `_printf` wrapper、OS log 或 msgbuf 工作。
同版printf/vprintf实际使用 `8003111D` 的独立callback，本conslog hook不会自动
接管它们；见[正常日志输出契约](aries-xnu-natural-log.md#原printf与plg1的callback不同)。
最终报告前清顶部400像素行，再使用既有高向量 formatter/renderer 绘制21行。

MMIO 写限于既有 DGT 初始化五次写和后续 local MATCH `0200A024`；
GIC implemented disable banks `02000180..020001FC`、SGI priority `02000400..40C`、
IRQ17 priority `02000410` 的单字节 RMW、config `02000C04 OR8`、
pending17 `02000280`、enable17 `02000100`、PMR `02002004=F0`、
实际 token EOI `02002010`，及既有显示刷新 `0510000C/04700090=1`。
不写 GIC controls/group，不在 callback 中重置 timer COUNT/CLEAR/ENABLE/CLK_CTL。

## 上机前冻结的21行判据

以下条件全部成立才称“受限 CPU0 decrementer/IRQ 功能闭环通过”；
不能只看 `IRQ1=0`。失败、异常或无输出按原样记录，不自动重发候选。

| 屏幕字段 | 成功要求 |
|---|---|
| IRQ1 / STATE | `00000000 / 00000003` |
| IRQS / EOIS | 均 `00000002` |
| TOKEN A / TOKEN B | 各自低10位为17；EOI 使用原始完整 token |
| RAW A / RAW B | `0 < (B-A) mod 2^32 < 2^31`；内部另核对两次完整 u64 clock 严格递增 |
| CLOCK / GETDEC / SETDEC | `813F4700 / 813F6000 / 813F6100`，来自原版 installer |
| READS | 至少7，且相对最终验收起点内部增量至少4；不能固定等于旧 dgt1 的3 |
| TIMERR / DGT1 | 均0 |
| MASKED | `00000002`；第三次 alarm 实际到期时 IRQ count 保持2 |
| GROUP | 与本轮 setup 读值逐位相同；无固定预设组别 |
| CPU CTL / DISTCTL | 前者低5位为1，后者 bit0 为1；仅记录/guard，不推断安全视图 |
| CONFIG / PRIOR | 前者 bit3 为1；后者 bits15:8 为A0，其他字节保持 |
| EXPIRED | 第二次 IRQ 内 getdec 的 signed32 结果小于或等于0 |

错误码 `1` CPU0/SVC/mask；`2` unsupported/disabled GIC view；`3` inherited active；
`4` isolation/config/priority/PMR 读回；`5` callbacks/setup state；`6` callback/初始到期；
`7` unexpected/spurious/过多 IRQ；`8` 到期前 IRQ；`9` 有限等待超限；
`A` 两事件/时间/源屏蔽/组保持最终交叉检查。
timer 与 DGT callback 失败接 `813F79C0`，保存各自原错误码，标 IRQ1=6 并 mask17。
ACK 后的致命失败不补造 EOI，active 可能保持到手动重启；这属于冻结故障，
不是完整 GIC 清理。VM 中间验收失败仍显示原 VM 报告；异常显示已有寄存器报告。

## 构建与离线证据

```sh
/tmp/aries-timer-test-venv/bin/python tools/build_kernel_mmu_probe.py \
  out/boot-probe/installed-android-boot.img firmware/extracted/kernelcache.iphone5.macho \
  --screen-profile out/display-research/aboot-command-profile.json \
  --xnu-console --xnu-exception-report --exception-registers \
  --dgt-clock-provider --vm-bootstrap --board-clock \
  -o out/boot-probe/aries-xnu-board-irq1.img > out/boot-probe/irq1-build.json
```

产物16项保留/布局/ID/确定性检查全过，旧 dgt1/vm1 模式复建逐字节不变，
证据 `irq1-final-artifact-verification.json`；全量137项测试通过（约11秒），
包含原 formatter/完整RGB888栅格、异常返回、错误读回、有限超时与页保护fixture。
语法、ARMv7交叉编译、固定kernelcache/boot-input/clock审计通过。
最终镜像的原 helper/installer/deadline 路径重放结果单独绑定该 SHA，
不得用测试中的合成consumer或旧镜像重放充当最终验收。

```sh
/tmp/aries-timer-test-venv/bin/python tools/audit_xnu_board_clock.py \
  firmware/extracted/kernelcache.iphone5.macho \
  --image out/boot-probe/aries-xnu-board-irq1.img \
  --manifest out/boot-probe/irq1-build.json --exercise-irqs \
  -o out/boot-probe/irq1-board-replay.json
```

最终SHA主机重放3,174,120条模型指令，到 `813F7A00`：六条原installer stores、
原timer_resync两次（非stub）、原dispatcher、新callback、真实handler/EOI/异常返回与
第三masked alarm均通过。末态 `IRQ1=0/STATE=3/IRQS=2/EOIS=2/MASKED=2/TIMERR=0/DGT1=0`；
八PTE全符、追加代码页无写，DGT初始5写后仅三次MATCH，GIC写精确，
81字符/3行/3次刷新标签精确，未执行原CNTV/c15或kernel_bootstrap。
idle omission、原installer和consumer三项负向字节护栏均拒绝篡改镜像。

重放使用合成CP寄存器/GIC/timer及IRQ时机；CP指令等长NOP后日志建模，
保留旧VM审计 `800D8B98` 的IT模型workaround，未改真实镜像；display delay算术快进。
运行时描述符验收不等于硬件MMU/cache证明，模拟IRQ不是实际GIC投递。
限制及证据见 `irq1-board-replay.json`。最终集中报告另用两组21字段独立重放，
均14/14检查通过：实际高向量formatter/renderer各21次，完整RGB888栅格、
全部字模（含新增Q）、top400清屏、数据/栈哨兵和两次刷新均匹配，
证据 `irq1-report-render-verification.json` 绑定同一SHA。

## 本轮设备记录

实现和判据先本地提交 `bbb9a69`。普通只读ADB核验目标aries/msm8960/MI 2S、
transport/ro.serialno/硬件serial均433a63de，初始boot ID为
`0515e53d-6cdb-4faf-b915-5563dfb20fc2`。wrapper核product=MSM8960后，
仅RAM boot一次固定SHA stock；Android新boot ID
`a94fa5a6-3d0b-49b0-a957-7fa6d2320c4e`、boot_completed=1、原kernel/完整cmdline
及身份均通过。证据 `irq1-round-{initial-android,stock-dispatch,stock-android}.json`、
`irq1-round-stock-{product,fastboot}.log`。累计约44次，irq1尚未启动。

随后提交 stock 记录 `2509e04`，candidate helper 重新核对同一 stock boot ID/cmdline、
最终镜像 SHA 及三份通过的最终离线报告。ADB 显式绑定已核验目标，进入 fastboot 后
固定 `-s 433a63de`，wrapper 核对 product=MSM8960；仅执行一次
`fastboot -s 433a63de boot out/boot-probe/aries-xnu-board-irq1.img`。
Sending/Booting 均 OKAY（0.856/0.058秒），累计约45次 RAM boot。
证据 `irq1-round-candidate-dispatch.json`、`irq1-round-candidate-{product,fastboot}.log`。
dispatch 阶段仅确认 ABOOT 接受，当时尚无屏幕报告，未判定 CPU0 IRQ/日志功能通过。

## 真机结果：GIC setup 冻结失败，Android 恢复通过

用户完整照片原样转录（十六进制），绑定上述最终镜像和同轮 stock boot ID：

```text
IRQ1:    00000004
STATE:   00000000
IRQS:    00000000
EOIS:    00000000
TOKEN A: 00000000
TOKEN B: 00000000
RAW A:   00000000
RAW B:   00000000
CLOCK:   00000000
GETDEC:  00000000
SETDEC:  00000000
READS:   00000003
TIMERR:  00000000
DGT1:    00000000
MASKED:  00000000
GROUP:   00000000
CPU CTL: 00000001
DISTCTL: 00000001
CONFIG:  00000000
PRIOR:   00000000
EXPIRED: 00000000
```

**未通过上机前冻结判据。** `STATE=0` 表明 setup 尚未成功返回，实际 deadline/IRQ
投递阶段未执行。按实际指令顺序，仍有三类可能：implemented enable-bank 隔离读回
非零；四个 SGI priority word 之一不等于 F0F0F0F0；IRQ17 priority RMW 后整字读回零。
最后一种不能由 `PRIOR=0` 排除，因为代码先存读回再检查 A0。
`CONFIG=0/PRIOR=0` 可排除后面的 config bit3/PMR 失败（要先通过 A0 检查）。
现有报告没有具体失败 bank、MMIO 地址或实际读回，不能进一步确定根因；
`GROUP=0` 与两个 control=1 仍不证明安全/非安全分类。零 callback 字段是未到采样点，
不是安装指针为零的证据；READS=3 和 TIMERR/DGT1=0 也不证明后续 IRQ 功能。
报告已真实可见，但照片不证明清屏前曾出现三条持续日志。

原始照片 SHA-256 `736a71cefe2cbddbddeb2e273ee3dbf262a298aa1727523d5968543cdeae65aa`；
照片、完整字段和失败判定仅保存在 `out/boot-probe/irq1-round-screen.jpg`、
`irq1-round-observation.json`。没有自动重发候选或恢复命令。

用户主动手动重启后，普通只读 ADB 核验 transport/ro.serialno/boot serial 均
433a63de、aries/msm8960/MI 2S、新 boot ID
`b3b8cad4-85e4-4195-8b00-3cabaf0eed3f`、Linux `3.4.113-perf-gd0a163f`、
完整原 cmdline 和 boot_completed=1；证据 `irq1-round-recovery-android.json`。
这是手动恢复，不是候选自行返回。累计仍约45次 RAM boot，不推送。

后续 [irq2 失败现场诊断](aries-xnu-board-clock-irq2.md) 保留原guard与GIC访问顺序，
真机定位为 `813F7138` 的SGI第四word比较：`0200040C` 读回 `0000F0F0`，
预期 `F0F0F0F0`。这是irq2本轮实测，不倒填为irq1当时的精确分支；
irq1原冻结判据与失败结论不变。irq2仍未进入真实deadline/IRQ阶段，手动恢复已核验。

完整 `arm_init`、idle/sleep/SMP reset-vector、EntropyData、kernel allocator/bootstrap、scheduler IRQ、Aries ADT、
独立频率校准、SMP、休眠、驱动与 userland 均不属于本步已验证事实。
