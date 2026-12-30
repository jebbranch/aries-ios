# prl1：适配层主动调用原 printf 的固定版本显示

本候选承接 [vm1](aries-xnu-vm-bootstrap.md) 的 `800D8710` 已验证边界，
由 ARIES controller 主动调用一次固定 14G61 的原 `_printf(_version)`。
显示来源标签、原 103 字节正文和独立终止报告；不继续后续 `arm_init`。
它用于验收原 wrapper 与实际 screen callback 的闭环，**不是自然启动日志或滚屏**。
正常调用点的证据与限制见 [正常日志审计](aries-xnu-natural-log.md)。

当前结论：prl1 真机未通过，用户手动恢复已核验；保留原 guard 的后续
[prl2 入口诊断](aries-xnu-printf-entry.md) 已真机定位其自身首guard因F=0拒绝，手动恢复已核验，printf功能仍未通过。

## 固定输入与镜像

| 项目 | 固定值 |
|---|---|
| kernelcache | iPhone5,1 / iOS 10.3.4 / 14G61 |
| kernelcache SHA-256 | `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46` |
| stock SHA-256 | `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff` |
| marker | `aries.xnu_log=prl1` |
| 候选 SHA-256 | `97f7fcdb7ed21244bdf2f9546efa3389520c25a49dad54ecfecf19ba7189fd35` |
| 候选大小 | 27,887,616 字节 |
| `_printf` / `_version` | `800310B3` / `8039142C` |
| 原 callback 8 字节 | `8003111C: 41f64851c0f23d01` |
| 替换 8 字节 | `dff800f000813f81`，Thumb literal load → A32 `813F8100` |

镜像、配对 JSON、审计日志仅放 `out/boot-probe/`，不提交固件或设备私有数据。
cmdline marker 是输入标记，不能单独证明 controller 或 printf 已执行。

## 执行、映射与保存恢复

独立 `--printf-log` 要求 console、异常寄存器报告、DGT 和 VM；拒绝 board、panic、
generic timer、自测及其他 progress 组合。不启用 GIC/IRQ 候选，也不借 board 宏保留映射。

| VA 范围 | 用途 | 最终保护 |
|---|---|---|
| `813F4000..813F5000` | 既有 DGT provider | ROX |
| `813F5000..813F6000` | VM 检查与 controller 调用 | ROX |
| `813F6000..813F7000` | 一次性 printf controller | ROX |
| `813F7000..813F8000` | 独立终止报告 | ROX |
| `813F8000..813F9000` | 既有 screen logger | ROX |
| `813F9000..813FA000` | 零填充保留页 | ROX |
| `813FA000..813FC000` | logger/state 与保留 scratch | privileged RW / XN |

使用原页粒度 helper 建表；VM guard 逐项检查六 ROX、两 RW/XN PTE，allocator 保留到
物理 `853FC000`，位于 bootstrap tables `85400000` 之前。原内存、显示、高向量、
CPUData clockread 与 DGT 完成检查全部保留；失败直接进入终止报告，不调用 printf。

`vm_complete` 在 `CPSID` 或切换栈之前保存 64 字节帧。进入此处之前，原 Thumb
hook 通过无改 flags 的 veneer 跳到偶地址，因此保存的是 **A32 入口现场（T=0）**，
不是声称采到了跳转前的 Thumb T 位。帧为 CPSR、padding、R0–R12、LR。
controller 要求 R0 等于当前 SP 且指向该帧，并验证 CPU0、SVC、入口 I/F 已屏蔽、
frame/SP 范围与对齐、原帧 mode/I、VM/DGT 状态、TPIDRPRW、count/gate/locks、
callback 补丁与已启用的 VFP。

controller 自身另外保存 328 字节，包含完整 GPR/CPSR/SP/LR、D0–D31、FPSCR/FPEXC。
这是为包住原 printf 会改变的 R9；不把 R9 保留错误地归给原 wrapper。
调用顺序仅为 `INIT → 原 printf(原 version) → FLUSH → 验收 → 返回 VM`。
VM 随后恢复原 64 字节帧，在 `vm_printf_restored` 检查点后进入报告页，不执行
`800D8714` 的 idle/vector 设置或后续 CNTV enable。

logger INIT 先清零数据页 `[813FA000,813FB000)` 并写入 MAGIC，随后清零 framebuffer 的
`[90000000,902A2000)`，保留最后一页中的 VM 状态、异常记录及报告栈。
controller 在 INIT 返回后重建 `813FA040..813FA0BF` 的状态，与 `813FA100` 开始的
transcript 分开。该数据页与后续 [rf1 的 gate 和快照](aries-xnu-printf-readiness.md#日志后端与观察器的两处冲突)
重叠，两套布局不能直接合并。源码、模块 ABI 与字段完整列表见 `tools/printf_log.py`。

## 原代码与输出来源

只替换实际 printf callback 的 8 字节。原 `_printf`、formatter、gate 和 OS-log 代码保留，
不把 gate 置 1，不使用主机 collector 替代实际 screen callback。原 conslog 入口不变。
当前主动调用点为 `813F62A0`、返回 LR=`813F62A4`，位于原映像上界 `803D2000` 之外；
不能据此放行映像内 caller 的未审 OS-log 编码分支。

原 `_version` 含 103 个 ASCII 字节，无 `%`、LF 或 CR。正文不经过 shim 重建，
不加标签、换行或进度文字。72 列策略使正文显示为：

```text
Darwin Kernel Version 16.7.0: Wed Jul 26 11:08:56 PDT 2017; root:xnu-378
9.70.16~21/RELEASE_ARM_S5L8950X
```

`newlines=1` 是 sink 自动换行计数。正文 y=32/56；独立高向量 renderer 在 y=0
显示来源标签 `ARIES ADAPTER CALLS XNU PRINTF`，从 y=112 开始显示 20 行报告。
标签与报告不进入 logger 计数。logger 刷新两次，报告额外刷新一次；每次只使用
既有 `0510000C=1` / `04700090=1`，不新增 UART/GIC/CP14 写入。

## 上机前冻结的画面判据

必须同时看到来源标签、完整两行原版本正文、下面 20 行原始十六进制报告；
缺行、缺字、异常报告或黑屏均不能判成功。

```text
PASS:   00000001
PRL1:   00000004
RETURN: 00000001
CHARS:  00000067
WRAPS:  00000001
REFRESH:00000002
SCROLLS:00000000
CALLS:  00000001
ACCEPT: 00000001
RESULT: 00000000
VM1:    00000000
VMSTATE:00000008
PC:     800D8710
COUNT:  00000000
GATE:   00000000
C MUTEX:00000000
O MUTEX:00000000
IN USE: 00000000
MAGIC:  314C5250
DETAIL: 00000000
```

`printf_returned` 只在原 BLX 返回后写 1；status=4 只在返回值、两轮 logger 状态与
原 count/gate/locks 全符后写入。report 每次先清 PASS，28 个独立字段 guard 全符才置 1。
其中 PC、DETAIL 未额外加入 PASS guard：原路径在检查前无条件写 PC；state 初始化清
DETAIL，所有写非零 DETAIL 的错误路径同时写非 4 status。二者仍要求逐行照片验收；
不把任意内存损坏或预先伪造状态纳入已经通过的故障模型。

运行时其他必需状态为 row=1、column=31、logger busy/redraw_all/row_dirty=0、
accepted=1、init_done=1、call_count=1。重复进入的 busy/accepted 状态拒绝再次初始化。
错误 `81..8A` 的字段含义见 controller manifest，不能以出现正文替代完整验收。

## 离线验证与边界

171 项单测通过；其中 controller 11 项定向测试显式 mock printf/FLUSH，不能单独证明
原 wrapper。真实 INIT 测试验证末 framebuffer 页保留。report 三项测试覆盖 28 guards
逐项翻位、零 controller 状态不能 PASS、真实高向量 renderer、正文区域保留和逐像素比对，
并检查每个非空白标签字符都有实际字形，避免把缺字的参考图当通过。

35 项产物检查通过：独立复建逐字节一致、JSON 序列化后 manifest 相同，v0 header/ID、
原 stock fallback kernel、ramdisk、padding 与完整 cmdline 全部核对；wrapper、gate、
OS-log 和原 conslog 字节未改。旧 vm1、plg1、irq3 同轮复建与各自冻结 SHA 完全相同。
Python/bash 语法、ARMv7 交叉编译、VM/report/controller 无 relocation 与反汇编、
固定 kernelcache 审计通过；iOS target 有既有 sysroot warning。未运行远端 CI。

`tools/audit_xnu_printf_log.py` 已对上述最终 SHA 完成一次联合实例：从原 Thumb
`800D6151` 开始，经原 VM、controller、原 printf/formatter、原 gate=0 的 OS-log、
实际 screen callback 到终止报告 `813F7138`。27/27 正向检查通过，3,830,567 条指令，
PRL1=4/PASS=1；原 printf 实测 R0=`8039142C`、LR=`813F62A4`。两条 callback 各收到
103 字节，原 msgbuf 恰好 103 笔单字节写入；实际两行 transcript 与空余区完全相符。

原 Thumb 到 A32 veneer 只改变 T；controller 和 VM 恢复后的完整约定现场通过，
最深栈为 controller 入口以下 1,496 字节，原 VM 64 字节保存帧另计；8 KiB 预算与
canary 均通过。六 ROX/两 RW/XN 页、scratch/代码页、精确 DGT 和四对显示刷新序列通过，
四对包括初始 console 一对、logger 两对和终止报告一对。整屏（保留 scratch 页之外）
实际像素与独立字体参考 SHA 均为
`72b1b4e08dbc8aabf3c488d4a8fba4369992fdd2e3b9a27954b378e06916b6fa`。

两项仅在主机内存中的负向变异自证失败：保留 callback trampoline 而将实际 PUTC
改为直接返回，得到 status=`87`/PASS=0；禁用 controller 得到 status=0/PASS=0。
二者均到达报告，不把 HANG 或没有运行报告当作有效负向。新审计工具另有九项
原路径/符号链接/硬链接输入覆盖保护检查通过，kernelcache、image、manifest SHA 未变。
原始 INIT 清屏循环真实执行，仅纯等待循环作显式模型加速；起点之前的 A32 入口不在本次重放范围。

截至本节验收，尚未设备 dispatch。
证据留 `printf-log-full-tests.log`、`printf-log-artifact-checks.json`、
`printf-log-controller-review.json`、`printf-log-legacy-regression.json`、
`printf-report-tests.log`、`printf-log-joint-replay.json` 和 `printf-log-cli-protection.json`，
均位于本地 `out/boot-probe/`。

主机模型不模拟 Krait cache coherence、真实 MMU 权限、面板刷新、中断或独立频率；
CP/计数器/ATS 与既有 IT workaround 需要明示。最终设备轮次需先同轮 stock 正对照，
再仅一次候选，保留完整照片后手动恢复 Android，核验新 boot ID、身份、原 kernel、
完整 cmdline 与 boot_completed=1。没有独立 watchdog 的纯 HANG 仍不能定位原因。

本候选尚未证明自然启动日志、滚屏、映像内一般 printf caller、任意 format/varargs、
完整 `arm_init`、Aries ADT、IRQ/decrementer、驱动或用户态；项目阶段仍为 P2。

## 同轮 stock 正对照通过，候选待启动

实现、联合审计与冻结判据提交 `ed2c9f2` 后，root 独占设备，
只读核验初始 Android boot ID `0c1a0a96-018b-43ea-9f7d-ada39eb4bd82`，
transport/ro.serialno/boot serial 均 `433a63de`，aries/msm8960/MI 2S。
显式绑定该 serial 进入 fastboot，经 wrapper 核 `product=MSM8960`，
仅 RAM boot 一次固定 stock，SHA
`fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
Sending/Booting OKAY（0.214/0.016 秒）；新 Android boot ID
`11aaad24-66ff-47d5-ba36-e44da9f67e9f`，设备身份、原 kernel、完整 cmdline 与 boot_completed=1 全部通过。
累计约 52 次 RAM boot；本条尚未 dispatch prl1。恢复路径仍为长按电源、
Vol Down + Power 进 fastboot、必要时扣电池；无提权或分区写入。
证据 `prl1-round-{initial-android,stock-dispatch,stock-android}.json`
及 product/fastboot 日志仅在本地 out。全部提交继续保留本地，不 push。

## prl1 已单次 RAM dispatch，等待照片验收

同轮 stock 核验提交 `5a9a66a` 后，root 再核实时 Android boot ID
`11aaad24-66ff-47d5-ba36-e44da9f67e9f`、设备身份与完整 cmdline 未变，核候选及配对审计 SHA，
显式绑定 `433a63de` 进入 fastboot，经 wrapper 核 `product=MSM8960`，
仅 RAM boot 一次候选 SHA
`97f7fcdb7ed21244bdf2f9546efa3389520c25a49dad54ecfecf19ba7189fd35`。
Sending/Booting OKAY（0.855/0.057 秒，总计 0.918 秒）；累计约 53 次 RAM boot。
这仅证明 ABOOT 接受并开始执行；截至本条没有本轮照片或设备端报告，
尚未判定 printf/显示成功，也没有候选自行返回或用户手动恢复的新证据。
候选冻结画面与 PASS 判据不变，不自动重复启动。
证据 `prl1-round-candidate-dispatch.json`、product/fastboot 日志仅在 out。
下一步核对完整来源标签、两行正文与 20 行报告，之后用户手动恢复 Android，
再核新 boot ID、身份、原 kernel/完整 cmdline 与 boot_completed=1。
无提权或分区写；提交继续保留本地，不 push。

## 真机照片未通过：VM 验收完成，controller 状态全零

用户提供本轮照片并明确正在手动重启。照片原件仅归档 out，SHA-256
`86d24b7004e60b6368641d37cf931891d8c1f87914ae46e9e404b57ac0c7d874`，绑定上述唯一一次 prl1 dispatch，未新增 RAM boot。
20 行可读字段与照片顺序一致：

```text
PASS:   00000000
PRL1:   00000000
RETURN: 00000000
CHARS:  00000000
WRAPS:  00000000
REFRESH:00000000
SCROLLS:00000000
CALLS:  00000000
ACCEPT: 00000000
RESULT: 00000000
VM1:    00000000
VMSTATE:00000008
PC:     800D8710
COUNT:  00000000
GATE:   00000000
C MUTEX:00000000
O MUTEX:00000000
IN USE: 00000000
MAGIC:  00000000
DETAIL: 00000000
```

原 Darwin 版本正文未出现，旧 ARM_INIT banner 仍可见，
不把顶部来源标签或残留文字当作 printf 输出。**prl1 未通过冻结判据**，不修改原成功门槛。
VM 报告为 0/8/800D8710，但 controller MAGIC/status/计数全零；按固定源码，
fresh 零状态下 CPSR 入口 guard 或 MPIDR 低八位非零均可在 state_init 前返回。
busy/accepted 早退要求非零 MAGIC，与照片不符；frame/VM/thread/callback/VFP 等
后续失败会留下非零 MAGIC 与 81..8A，不能直接拟合当前全零状态。
照片没有采样 controller 入口 PC、raw CPSR/MPIDR 或具体 branch，不能仅凭 VM 报告
排除 controller 未进入或其他执行差异。

首 guard 为 `(CPSR & DF) == D3`，要求 SVC、I/F 均为 1；`CPSID AIF` 是写请求，
不保证实际 F 可置一。既有 [und1/und2/und3](aries-xnu-exception.md) 的真机记录
曾实测 193 而非 1D3；这是优先调查的模型差异，**不是本轮已确认的原因**。
主机定向测试也明确把 CPSR=193 的调用判为静默拒绝，成功联合重放则在 VM CPSID 后
得到 F=1。后续应保留 guard，增加独立入口现场/拒绝原因诊断，不先放宽 F 检查。

用户手动重启后只读核验通过：新 Android boot ID `520353c2-1c17-4b4e-92da-7c53cdae38a0`，
transport/ro.serialno/boot serial 均 433a63de，aries/msm8960/MI 2S，原 kernel
`3.4.113-perf-gd0a163f`、完整 cmdline 与 boot_completed=1 全符。首次 45 秒观察
窗口尚未等到 boot_completed，未触发重启或重复 dispatch；后续只读复查取得完整报告。
这是用户手动恢复，不是候选自行返回。累计仍约 53 次 RAM boot。
证据 `prl1-round-{screen.jpg,observation.json,recovery-android.json}` 仅在 out；
失败结论及恢复证据提交本地，不 push。
