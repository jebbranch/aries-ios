# Timebase 频率契约与 Aries 计时源边界

exc3 已在真实路径显示 `PANIC / PC=80026D80 / LR=800DE88B / CPSR=800000B3`，FSR/FAR 为 N/A，原始 `R0=80399293 / R1=00000000 / R2=00000001`。这与同版 timebase 校验失败分支、错误字符串指针及离线 null-tree 模型一致：**本次真机失败实参确为 `0/1`**。完整真机记录与后续判据见 [异常报告文档](aries-xnu-exception.md)；null-tree 输入链与六处后续直接 panic 见 [启动输入审计](aries-xnu-boot-inputs.md)。


**最新进展**：dgt1 的 21 行真机报告全部符合上机前冻结判据，受限 DGT provider、原版 timebase helper 返回及微秒消费者闭环已通过；用户手动恢复 Android 已核验。详细实现、原样数值与边界见 [dgt1 专题](aries-xnu-dgt-provider.md)。
本页的指令证据均来自 iPhone 5,1 / iOS 10.3.4（14G61）Mach-O，SHA-256：

```text
bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46
```

## 输入是 ticks/sec，输出才是 ns/tick

`0x800d6416` 从 `_gPEClockFrequencyInfo=0x80456a80` 的 `+0x24` 字段读取频率，放入栈上二字结构的第一字；第二字由 `0x800d641a..0x800d641c` 写为 `1`。`0x800d6420` 调用 `0x800de7d0` helper。因此这里的输入分子/分母表示返回计数的每秒 tick 数，并非对外 `mach_timebase_info` 的纳秒换算系数。

| 同版指令位置 | 行为 | 语义 |
|---|---|---|
| `0x800de7da..0x800de7ea` | 读取两个 u32；要求分母 `1..4`，分子不小于分母 | 仅检查频率比的基本范围 |
| `0x800de7ec..0x800de7f4` | 装入 `0x3b9aca00`，即十亿，再乘输入分母 | 构造每 tick 纳秒换算分子 |
| `0x800de7f8..0x800de840` | 求最大公约数并约分 | 输出比例为 `1,000,000,000 × input_den / input_num` |
| `0x800de844..0x800de84e` | 从指针槽 `0x803d20b4` 读取 `0x803ea2b8` | 本版 RTClockData 的间接地址 |
| `0x800de850 / 0x800de852` | 两次 u32 STR 到 RTClockData `+8 / +0x0c` | 纳秒换算 numer / denom |
| `0x800de854..0x800de86c` | unsigned 输入分子除以分母，u32 STR 到 `+0` | 每秒 tick 数的整数部分 `sec_divisor` |
| `0x800de860..0x800de872` | 高位乘法与移位实现 unsigned `/1,000,000`，u32 STR 到 `+4` | `usec_divisor = floor(sec_divisor / 1,000,000)` |

`0x800deafc..0x800deb10` 的导出函数 `_clock_timebase_info` 把 RTClockData `+8/+0x0c` 两个 u32 复制给 caller，进一步确认输出字段的方向与单位。较新的公开 ARM XNU 中 `osfmk/arm/rtclock.c:105–141` 有相同公式，可辅助命名；上述地址、宽度和行为来自固定二进制，未照搬后版布局。

单独执行原版 helper，读取 `0x803ea2b8..0x803ea2c7` 四个 u32，得到：

| 合成输入 num / den | sec_divisor | usec_divisor | 输出 ns numer / denom |
|---|---:|---:|---:|
| `32768 / 1` | 32768 | 0 | `1953125 / 64` |
| `100000 / 1` | 100000 | 0 | `10000 / 1` |
| `6750000 / 1` | 6750000 | 6 | `4000 / 27` |
| `24000000 / 1` | 24000000 | 24 | `125 / 3` |
| `27000000 / 1` | 27000000 | 27 | `1000 / 27` |
| `27000000 / 4` | 6750000 | 6 | `4000 / 27` |

本轮独立复核摘要在本地 `out/boot-probe/timebase-contract-review.json`。这些输入用于验证算术契约，不是对 Aries 真实频率的测量或配置。

### 合成 DeviceTree 如何影响输入频率

`tools/audit_xnu_clock_contract.py` 在固定原版 kernelcache 上分别执行 `PE_init_platform` 与 timebase helper，得到以下结果。树中的 `arm-io` 使用明确的合成类型 `aries-synthetic-io` 与合成 ranges；没有生成可用于启动的 Aries ADT，也没有访问硬件：

| 合成树输入 | bus Hz | CPU Hz | dec Hz | timebase Hz | helper 结果 |
|---|---:|---:|---:|---:|---|
| null / 仅 root | 0 | 0 | 0 | 0 | `0/1` panic，原始 `R0/R1/R2=80399293/0/1`、LR `800DE88B` |
| 有 arm-io，无 CPU | 100000000 | 400000000 | 0 | 24000000 | 返回 |
| 有 arm-io 与 CPU，无三项频率属性 | 0 | 0 | 24000000 | 24000000 | 返回 |
| 有 arm-io 与 CPU，三项频率属性齐全 | 100000000 | 400000000 | 6750000 | 6750000 | 返回，微秒除数为 `6`，不精确 |

这里的 `24,000,000 Hz` 是原版代码在这些不完整合成树上的 fallback，其他非零值也只是合成输入或原版默认分支的结果。它们均不是 Aries 计数源的测量值；helper 返回也不证明 fallback 频率匹配实际计数器。完整三频场景仍暴露下述微秒换算限制，不能以 ADT 字段齐全代替时钟适配。

### 低频与 6.75 MHz 的微秒换算陷阱

同版 `0x800dea24` 开始的微秒时间转换先以 `sec_divisor` 求整秒，再用 `0x800dea50` 的 MLS 计算剩余 tick，最后在 `0x800dea54` 用 u32 UDIV 将余数除以 `usec_divisor`。所以 helper 接受参数后仍可能留下错误消费者状态：

- 32,768 Hz GPT 和 100,000 Hz 合成默认值都会留下零微秒除数。具体零除行为取决于执行环境，不能提前断言一定 panic；但它们不满足此消费者的正常换算契约。
- 6,750,000 Hz DGT 得到的整数除数是 `6`，而实际为每微秒 `6.75` 个 raw tick。直接使用此频率会使该微秒路径失配。把输入写成 `27000000/4` 得到相同结果，不能解决问题。
- 可以设计严格匹配的规范化计数，例如经可靠 64 位扩展的 DGT raw tick 乘 `4`，并统一向 XNU 提供 27,000,000 tick/sec；对应微秒除数为 `27`。这只是接口设计方案，必须同时转换 decrementer 单位，并解决 raw 计数回绕、并发、暂停及配置验证，不能单独改一个频率字段。

## 本版默认读取路径是 CP15 generic timer

导出 `_mach_absolute_time=0x800dea20` 跳到 Thumb veneer `0x8037c884`；veneer 的原版字面量解析后转到 A32 `0x80007ff8`。同版路径为：

| 地址 | 原版行为 | 所需状态 |
|---|---|---|
| `0x80007ff8` | `MRC p15,0,ip,c13,c0,4` | 有效的 TPIDRPRW / 当前 thread |
| `0x80007ffc` | 读取 `[ip+0x59c]` 得到 CPUData | 有效的当前 CPUData 指针 |
| `0x80008000..0x80008008` | 读取 CPUData `+0x80`；非零时 `BX` 到该读取回调 | 回调必须返回同一 timebase 单位的 u64 `r1:r0` |
| `0x8000800c..0x80008020` | ISB；三次 `MRRC p15,0,...,c14`，检查两次高字一致 | 无回调时读取架构物理计数器 CNTPCT |
| `0x80008024..0x80008034` | 把 CPUData `+0x50/+0x54` 的低/高 offset 加入计数 | 64 位基准偏移必须与 tick 单位一致 |
| `0x80008038` | `BX lr` | 返回 u64 时间 |

因此，**当前 timebase 读取默认分支不是 Apple MMIO 计数读取**。后续默认 decrementer 与 enable 也使用架构 timer 寄存器：

- `0x8000803c..0x80008054` 先看 CPUData `+0x74` 的 get-decrementer 回调，缺省执行 `MRC p15,0,r0,c14,c3,0`（CNTV_TVAL）。
- `0x80008058..0x80008074` 先看 CPUData `+0x78` 的 set-decrementer 回调，缺省保存值到 CPUData `+0x70`，再执行 `MCR p15,0,r0,c14,c3,0`。
- `0x80007fdc..0x80007fe4` 向 `c14,c3,1` 写 `1`（CNTV_CTL），并向 `c14,c1,0` 写 `1`（CNTKCTL）。只安装读取回调并不覆盖这条 enable 路径。

这些指令说明 Apple 固件所选择的接口，不证明 Krait 对应寄存器可用、读值有效，或 virtual-timer 中断能经 Aries GIC 到达 XNU。ARMv7、硬件整数除法或 NEON 能力都不能替代此项验证。

### CPUData 回调的初始化顺序

`0x800d61a0` 之前调用的 `0x800d5862` CPU-data 初始化函数会清零读取/定时回调：`0x800d58c4` 准备全零 NEON 向量，`0x800d58d6` 构造 CPUData `+0x74` 地址，`0x800d58e2` 的 VST1.32 写入 16 个零字节，覆盖 `+0x74/+0x78/+0x7c/+0x80`。`+0x84/+0x88` 也在相邻指令被清零。

所以，直接在原版 CPUData 的镜像初值里填回调会被运行时初始化抹掉。后续实现必须在此初始化之后安装，并审计后续 CPU 初始化、注册、唤醒是否再次修改它们。这里确认的是固定二进制的字段访问；公开后版 XNU 的 `tbd_ops` 只有三个声明字段，不可据此复制整个 ABI。

## 下一次只读 capability 实验的判读

当前可继续实现的最小实验是：在已有可自证的异常报告框架里读取 CNTFRQ 与两个 CNTPCT 样本，把频率寄存器读数和 u64 差值放入 `R0/R1/R2`，最后执行已冻结位置的故意 UDF。它保持 DeviceTree、timebase 输入、校验失败分支和 timer MMIO 不变；不调用 helper，不启用 timer 中断，不写 CNTV_CTL/CNTKCTL。

有报告时至少应区分以下三种结果：

1. 到达主动 UDF，且两样本的 u64 模差非零：只证明本次访问条件下读取完成且两样本不同。模减会把倒退、重置或回绕也编码为非零差值，不能据此证明计数持续前进或单调性。CNTFRQ 是固件报告的频率元数据，**不是独立校准结果**；此结果也不验证 decrementer、IRQ/FIQ、跨核同步或休眠保持。
2. 到达主动 UDF，但 CNTFRQ 或差值为零：原样记录，不填入默认频率，不声称计时源通过。有限采样间隔内的零差值只表示未观察到变化，不能独立证明计数器永久停机。
3. 在 MRC/MRRC 处先发生 UDF 或 abort：由精确 PC 与 EXC LR 区分读取失败与主动 UDF。原因可涉及实现、访问权限或交接状态，不能直接概括为“Krait 完全没有计时器”。

上述三类有报告的结果不是穷尽分类。访问还可能被 Hyp 或安全世界截获，或出现纯 HANG，控制不一定到达现有 Undefined/Abort 报告器；当前没有独立 watchdog。没有新报告不能区分这些情况，也不能作为读取成功或硬件缺失的证据。

读取前后需保留现有 PRE/CPSR 自检语义；两次采样之间使用固定、有界的指令间隔，不等待计数变化而无限循环。ID_PFR1 的 generic-timer 能力字段可以作为附加元数据，不能代替实际读取与后续频率验证。镜像、原始寄存器、主动 UDF 与可能先行异常的精确地址均须在开机前冻结。

## 可重放修复的最小正确边界

下一步应以实际计数来源为中心配套实现，不能以“helper 不再 panic”为唯一验收：

- **若继续架构 generic timer**：先证明 CNTFRQ/CNTPCT 的访问与计数行为，再核对频率、权限和计数连续性；enable、CNTV_TVAL、virtual-timer 中断路由、ack 和 GIC 适配另有门槛。
- **若改用 MSM DGT/GPT**：先复核同机配置、计数寄存器、divider 与启动状态，提供明确映射；同时实现匹配单位的时间读取与频率字段。DGT 是 32 位源，6.75 MHz 下约 636 秒回绕；只在读取时补高字还需要最大读取间隔、并发及睡眠恢复约束。完整时钟还需要 get/set-decrementer、enable 和中断 delivery/ack，不能沿用原版 CP15 写入或 Apple FIQ 约定。
- **若只做早期有限轮询验证**：必须明确终止在不依赖缺失中断服务的边界，冻结计数单调性、换算误差、回绕与原始读数判据；它不能升级为完整 XNU clock 初始化成功。

Aries 公开板级参考中的 DGT/GPT `6,750,000 / 32,768 Hz`、timer `0x0200a000` / TMR0 `0x0208a000`、PPI `17/18` 仅是实现参考，来源见 [硬件文档](aries-hardware.md) 与 [入口审计](aries-kernel-entry.md)。它们不建立 ABOOT 交接时的实际计数源。保存的同机 Linux Image 确有 `msm_dgt_read`、`msm_gpt_read` 和 `msm_timer_init`，但 Linux 后续配置也不能冒充 ABOOT 已完成的配置。

本轮除引用 exc3 已取得的屏幕读数外，新增工作均为主机上的静态审计和合成重放，未访问设备、未写分区，也未把合成频率写入真机候选。

## cnt1：只读计时器能力探针的冻结判据

**状态：cnt1 的九行完成判据全部通过；原始 CNTFRQ=`FF75AD8F`，两份 CNTPCT 的模差为零，没有取得计数变化证据。用户手动恢复后的身份、新 boot ID `3fa96138-2659-4242-b944-de40ca4a9904` 与启动完成均已核验。** 独立输入 marker 为完整字符串 `aries.xnu_timer=cnt1`，不是执行输出。唯一主动 UDF 是本模式的完成报告，不沿用 `und3` 自测或 `exc3` 真实 panic 的语义。输入 DeviceTree、timebase helper 和频率字段未修改；探针在 guarded post-MMU console 后执行，不进入 `arm_init`。

构建命令（仅主机离线打包）：

```sh
python3 tools/build_kernel_mmu_probe.py \
  out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  --screen-profile out/display-research/aboot-command-profile.json \
  --xnu-console --xnu-exception-report --exception-registers \
  --generic-timer-probe -o out/boot-probe/aries-xnu-timer-cnt1.img
```

| 产物 | SHA-256 |
|---|---|
| cnt1 镜像 | `987ea91060a344670d691056ff421f34402d1730081955bb3c56a67a2d3d6feb` |
| 同轮独立 stock 正对照 | `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff` |

读取例程位于 loader 的 `0x340` 零洞；两次 CNTPCT 读取前各有 ISB，每次读取及完成 UDF 前分别保存真实 CPSR 到 PRE 槽。间隔是固定 **65,536 次**减计数循环，不等待 timer 值。计时器侧只有三条只读 CP15 指令，没有 MCR/MCRR 或 timer MMIO；显示报告仍使用已验证的显示 MMIO。

上机前固定地址如下。右栏只适用于 A32 Undefined；若是 Prefetch/Data Abort，要保留真实 IFSR/IFAR 或 DFSR/DFAR，分别按 LR−4/LR−8 解读 PC，不能要求 FSR/FAR 为 N/A。

| 位置 | PC | A32 Undefined 的 EXC LR |
|---|---|---|
| CNTFRQ 读取 | `84000364` | `84000368` |
| 首次 CNTPCT 读取 | `8400037C` | `84000380` |
| 第二次 CNTPCT 读取 | `840003A4` | `840003A8` |
| 主动完成 UDF | `840003C0` | `840003C4` |

完整九行完成判据：

```text
UDF PRE: XXXXXXXX
PC: 840003C0
EXC LR: 840003C4
CPSR: XXXXXXXX
FSR: N/A
FAR: N/A
R0: <原始 CNTFRQ，八位十六进制>
R1: <(第二样本−第一样本) mod 2^64 的低 32 位>
R2: <同一差值的高 32 位>
```

两处 `XXXXXXXX` 必须逐位相同，不预设 F 位可写。不以 R0 或差值必须非零作为“完成采样”的条件；零值也原样记录。模差非零只说明两样本不同，倒退、重置或回绕也可能产生非零大数；不据此证明单调性或真实 Hz。

若读取先触发 Undefined，精确 PC/LR 必须与表中对应项一致，PRE 与 CPSR 必须相同，FSR/FAR 应为 N/A；此时 R1/R2 仍为零，不能解读为已完成采样的零差值。CNTFRQ 读取失败前 R0 为哨兵 `434E5431`；若后续 CNTPCT 失败，R0 是已经读到的原始 CNTFRQ。不能把这类受控定位结论写成“Krait 没有架构计数器”；Hyp/安全世界截获或纯 HANG 可能不进现有报告器，仍无独立 watchdog。

上机顺序固定：核验 `aries`、两种 serial `433a63de`、原内核和 boot ID → product=`MSM8960` → 独立 stock RAM boot → 核验新 boot ID、`sys.boot_completed=1`、原 cmdline/内核 → 再核对 cnt1 SHA/marker 并 product guard RAM boot 一次 → 保留画面抄录九行 → 记录结论 → 用户长按电源手动恢复 → 核验身份、新 boot ID 与启动完成。未取得读数不得重发镜像；手动恢复 ID 不能作为候选自行返回的证据。

离线证据：77 项测试通过、无跳过，含真实 65,536 次循环、64 位借位/回绕/倒退的合成算术、三个读阶段的合成异常与实际九行报告器、完整 callback 到完成 UDF。独立复建 cnt1 逐字节一致，und3/exc3 SHA 与历史候选一致；独立 review 还确认八种旧模式逐字节不变。原 stock kernel、ramdisk 与 padding 保留，header/ID/cmdline 已 inspect；ARM 汇编语法、无 relocation、反汇编以及 kernelcache/启动输入审计通过。日志与摘要位于 `out/boot-probe/cnt1-*`；上述仿真不验证真实 Krait CP15 或异常投递。


### cnt1 真机结果：完成读取指令，有限窗口内未观测变化

在本轮 stock 正对照（boot ID `c8212ba2-2c94-413e-8730-7805cfb48007`）通过、同一 serial/product guard 后，仅运行上述固定 SHA 的 cnt1 一次。用户按九行原样抄录：

```text
UDF PRE: 60000193
PC: 840003C0
EXC LR: 840003C4
CPSR: 60000193
FSR: N/A
FAR: N/A
R0: FF75AD8F
R1: 00000000
R2: 00000000
```

**九行全部符合上机前冻结的完成判据。** PC/LR 是主动 UDF 位置，不是三个读取指令的先行 Undefined；PRE 与捕获 SPSR 逐位相同。它证明本次路径从三条读取指令走到了主动报告点，捕获的 CNTFRQ 原始值为 `0xFF75AD8F`（u32 `4285902223`），两次 CNTPCT 的模 2^64 差为 `0`。不能把该原始值当作真实 Hz，也不能从一次有限窗口零差宣称计数器永久停机、硬件不存在或默认 timebase 已可用。本模式未保存两份原始 64 位样本，下一步需要先区分样本值、实现特征与访问/交接状态，再讨论时钟适配。

原始抄录和判定保存在 `out/boot-probe/cnt1-round-observation.json`；stock、候选 SHA 和 dispatch 分别与本轮日志配对。没有修改 timebase 输入、启动 timer、执行 `arm_init` 或添加新的 timer MMIO。用户已被请长按电源恢复 Android，答复“正在重启，稍等”；恢复证据另行核验，不能把手动恢复当作候选自行返回。累计约 **39 次 RAM boot**。


### cnt1 收尾与下一功能步的范围

用户手动重启后，仅以 `adb -s 433a63de` 核验 `aries/MI 2S`、两种 serial `433a63de`、新 boot ID `3fa96138-2659-4242-b944-de40ca4a9904`、`sys.boot_completed=1`、原 kernel 和完整 cmdline。记录 `out/boot-probe/cnt1-round-recovery-android.json`；这是手动恢复，不是 cnt1 自行返回；累计仍约 39 次 RAM boot。独立复核实际镜像和真实报告器未发现 R0 污染或非零差值被人为清零：MRC 后 R0 未被修改、样本寄存器未被 PRE/loop 覆盖，SUBS/SBC 与原始 frame 捕获一致。

本轮局限是仅报告差值、未保留 raw 样本和实现特征，但若下一实现不依赖 generic timer，不应默认再拆一轮只为补齐这些元数据。后续改为以“最小 clock provider 的功能闭环”为一轮语义轴：优先离线收敛已审计的 MSM timer 映射/初始化、匹配的计数与频率单位、CPUData 安装时序及失败退出；候选应在有界范围内证明计数变化、换算及 timebase helper 真实返回，仍未具备完整中断服务时在依赖它之前终止。必要原始状态和异常放在同一份报告，不再逐函数增设屏幕停点。若存在会改变实现路线且无法离线消除的硬件未知，才单独设计区分性实验；不以任意频率绕过 guard。


### dgt1：最小 DGT provider 的功能候选

已实现 `aries.xnu_timer=dgt1`：使用同机 installed Linux 的 local 控制 / global COUNT、DGT STATUS bit2 和有界稳定读取算法；raw32 扩展为 private u64 epoch，再实际乘四提供 27 MHz 逻辑单位。在 CPUData 运行时清零后安装回调，通过原版 `mach_absolute_time` 两次取样，再保留原 timebase helper 调用并在 `0x800d6424` 返回处验收其输出与原版微秒消费者。集中报告 21 行，错误路径保留阶段及原始状态；不会进入 parser 或架构 timer enable 路径。

完整实现、读写范围、上机前冻结判据和本轮镜像验收集中在 [aries-xnu-dgt-provider.md](aries-xnu-dgt-provider.md)。该实现随后完成真机验收，结果见下；cnt1 不采纳为有效时钟的结论保持不变。


dgt1 完成 96 项离线测试、最终镜像原固件链重放及同轮 stock 对照后，仅 RAM boot 一次。用户照片的 21 行全部通过：raw 差 `973`、逻辑 tick 差 `3892=973×4`、helper 输出 `27000000/27/1000/27`、返回点 `800D6424`、消费者 `0s+151us`、回调次数 3，`STATE=6/error=0`。受限功能闭环通过，不是独立频率校准或完整时钟中断证明。用户手动恢复 Android 的新 boot ID `c89e7a21-af41-47c2-af29-3b7aeca73e32`、身份及启动完成均核验通过，累计仍约 41 次 RAM boot。现场、原照片校验和与完整边界见 [dgt1 专题](aries-xnu-dgt-provider.md)。
