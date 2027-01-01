# aries-ios

实验目标：评估并尝试为 Xiaomi Mi 2S（`aries`）移植 iOS 10 时代的系统环境。标准 iPhone IPSW 不是可直接刷到 Mi 2S 的镜像；这需要 SoC、启动链、设备树、内核和外设驱动适配。

当前优先路线是 **iPhone 5 iOS 10 kernelcache/rootfs + Mi 2S 专用 SHIM/内核补丁**，参考 `m0xnu` 的 kernelcache 适配方法；`darwin-on-arm/xnu` 与 `xnu-hd2` 作为 ARM/Qualcomm 源码参考。第一阶段只求 RAM-only 启动最小 kernel/init；这不代表 iOS 10 用户态已兼容。路线证据见 [docs/prior-ports.md](docs/prior-ports.md)。

## 文档入口

| 想知道什么 | 看哪里 |
|---|---|
| 现在在哪、下一步做什么 | 本页 [当前状态](#当前状态) |
| 逐轮执行记录（镜像 SHA-256、boot ID、RAM boot 计数、恢复核验） | [docs/chronology.md](docs/chronology.md) |
| 工作守则（设备红线、提交纪律、构建→验证→开机、补丁纪律、仪器坑、结论级事实） | [AGENTS.md](AGENTS.md) |
| 某专题的证据链、判据与未验证边界 | [目录](#目录) 中的 `docs/` 专题文档 |
| 已确认的设备事实 | 本页 [已确认的设备事实](#已确认的设备事实) |

## 路线决策

- **主路径：iPhone 5 iOS 10 kernelcache/rootfs + Mi 2S 专用 shim/内核补丁**
  ABOOT → `fastboot -s 433a63de boot`（RAM-only）→ shim → kernelcache。
  no-console MMU v3 验证了 A32 入口、初始页表和 `mm1`；console v4 画面到达 `0x800d63e2` CPU/TTBR 阶段；exc2/exc3 捕获 timebase helper panic（实参 `0/1`）；dgt1 已真机验证受限时钟闭环，vm1 已续行固定空输入 parser/早期 VM 初始化到 `0x800d8710`，并通过实际页表/内存/callback 验收。[AI1](docs/aries-xnu-arm-init.md#真机照片判读) 已在 CPU0 越过适配后的 `arm_init` 尾段，沿原调用进入 `kernel_bootstrap`，到达 `8003CD14`。完整板级初始化和硬件中断仍未验证。
- **参考路线**：`m0xnu` 的 kernelcache patch + shim 方法；
  `darwin-on-arm/xnu` 与 `xnu-hd2` 仅作 ARM/Qualcomm 源码参考；
  `ios-sweet`、`iOS16_on_mix2s`、`PortQuarry` 目标或机制不同，只作思路对照。
- **不采用**：把 `xnu-4903` 直接当构建基线（只有 ARMv7k/WatchOS 路径，无 aries/Krait 配置）；
  照搬 `m0xnu` 的刷机命令或其他设备的地址/时钟/引脚。
- **路线依据**：[docs/prior-ports.md](docs/prior-ports.md)。

## 铁律

1. **备份/对照完成前，不写任何分区**：boot / recovery / aboot / sbl* / persist /
   modemst / userdata 全部不写；只读复制 boot 分区仅放 `out/`，不入库。
2. **只允许 RAM-only 启动**：`fastboot -s 433a63de boot <img>`；禁止 `fastboot flash`、
   `erase`、`format`、`set_active`、`oem` 写命令。
3. **所有设备命令显式绑定目标 serial**：ADB 默认 `-s 433a63de`；已知占位 `0123456789ABCDEF` 经硬件身份逐项核验后也可使用，详见 [AGENTS.md §1](AGENTS.md#1-设备红线不可协商)。fastboot 固定
   `-s 433a63de` 并先核 `getvar product` 为 `MSM8960`（同主机出现过 `marble`）。
4. **每次测试前确认恢复路径**（Vol Down + Power 进 fastboot；必要时扣电池）。
5. **开机前本地验证**：单测、脚本语法、交叉编译、镜像 inspect、产物 sha256/marker 已核对；
   判据先写进仓库。
6. **不把 `fastboot boot` OKAY 或 Android 恢复当 iOS 成功**；没有设备端自报证据不算入口成功。
7. 研究用途；不分发 Apple 固件/IPSW/kernelcache/rootfs；不把项目包装成可日常使用的产品。

## 里程碑

| 阶段 | 目标 | 验收 |
|---|---|---|
| P0 | 硬件考古 + 工具链 + 静态审计 | 设备事实表、kernelcache 审计、v0 boot image、CI 通过 |
| P1 | RAM 链式探针 | 已达成：正对照与 4 KiB A32 探针均通过 `fastboot boot` 启动原 Android |
| P2 | iOS kernelcache 早期启动 | AI1 真机已通过受限 CPU0 的 `arm_init` 尾段，到达 `kernel_bootstrap` 内 `8003CD14`。后续 VM 内存启动、硬件中断与调度尚未在真机验收 |
| P3 | 最小 kernel/init（RAM-only） | 存储/显示/触摸/中断/定时器替换后，iOS 侧能自报启动 |
| P4 | rootfs | 挂载 iOS 10 rootfs，验证用户态 |

## 目录

**守则与记录**

- [AGENTS.md](AGENTS.md) — 工作守则：红线、流程、踩坑、结论级已验证事实
- [docs/chronology.md](docs/chronology.md) — 逐轮执行记录（唯一编年：镜像 SHA、boot ID、RAM boot 计数、恢复核验）
- [README.md](README.md) — 本页：项目总览、文档入口、当前状态、设备事实

**主线专题（按证据链顺序）**

- [docs/aries-ram-probe.md](docs/aries-ram-probe.md) — RAM 正对照与 A32 链式探针记录
- [docs/aries-staging-probe.md](docs/aries-staging-probe.md) — relocated staging probe
- [docs/aries-xnu-entry-probe.md](docs/aries-xnu-entry-probe.md) — iOS 入口与初始页表检查点
- [docs/aries-xnu-mmu-probe.md](docs/aries-xnu-mmu-probe.md) — post-MMU 检查点 v1–v3 证据与边界
- [docs/aries-aboot-display.md](docs/aries-aboot-display.md) — 同 ABOOT 静态审计与 stock 命令屏对照
- [docs/aries-xnu-console.md](docs/aries-xnu-console.md) — post-MMU console v1–v4 检查点、replay 修正与边界
- [docs/aries-xnu-exception.md](docs/aries-xnu-exception.md) — 异常自报、冻结判据与 exc2/exc3 真实 panic
- [docs/aries-xnu-boot-inputs.md](docs/aries-xnu-boot-inputs.md) — 固定启动输入重放与六处直接 panic 条件
- [docs/aries-xnu-timebase.md](docs/aries-xnu-timebase.md) — timebase 频率契约与 Aries 计时源边界
- [docs/aries-xnu-dgt-provider.md](docs/aries-xnu-dgt-provider.md) — 最小 DGT clock provider、冻结功能判据与集中报告
- [docs/aries-xnu-vm-bootstrap.md](docs/aries-xnu-vm-bootstrap.md) — 原参数解析、早期 VM 初始化与双页 ROX 保留候选
- [docs/aries-xnu-arm-init.md](docs/aries-xnu-arm-init.md) — AI1 的 CPU0 启动调用链、32 行真机判据与后续 VM 主机探索
- [docs/aries-xnu-vm-mem-bootstrap.md](docs/aries-xnu-vm-mem-bootstrap.md) — MB1 通用 VM 的页表、物理页和空闲队列检查
- [docs/aries-xnu-vm-mem-diagnostic.md](docs/aries-xnu-vm-mem-diagnostic.md) — MB2 保留原比较并保存失败操作数与分桶参数
- [docs/aries-xnu-vm-page-queue.md](docs/aries-xnu-vm-page-queue.md) — 运行时分桶完整队列的独立 Python 检查与原分配器主机重放
- [docs/aries-xnu-vm-mem-dynamic.md](docs/aries-xnu-vm-mem-dynamic.md) — MB3 设备端运行时分桶动态队列检查、有界读写与精确失败捕获
- [docs/aries-xnu-board-clock.md](docs/aries-xnu-board-clock.md) — CPU0 decrementer、IRQ17 与早期日志候选和冻结判据
- [docs/aries-xnu-board-clock-irq2.md](docs/aries-xnu-board-clock-irq2.md) — GIC setup 失败的具体地址、原始读值与比较条件诊断
- [docs/aries-xnu-board-clock-irq3.md](docs/aries-xnu-board-clock-irq3.md) — 第四SGI priority写前原值及已有状态快照，保留原guard
- [docs/aries-xnu-panic-log.md](docs/aries-xnu-panic-log.md) — 捕获真实timebase panic，通过原XNU formatter显示诊断文字
- [docs/aries-xnu-printf-entry.md](docs/aries-xnu-printf-entry.md) — prl2原始入口CPSR/MPIDR与拒绝阶段诊断，不放宽guard
- [docs/aries-xnu-printf-sctlr.md](docs/aries-xnu-printf-sctlr.md) — prl3保存既有post-MMU SCTLR，26行独立诊断，原guard保持
- [docs/aries-xnu-fiq-capture-model.md](docs/aries-xnu-fiq-capture-model.md) — host1独立无栈raw捕获模型、合成重入及首次事件反例
- [docs/aries-xnu-fiq-selftest.md](docs/aries-xnu-fiq-selftest.md) — fiq1合成FIQ向量、raw记录与有限显示，独立终止自测
- [docs/aries-xnu-fiq-window-device.md](docs/aries-xnu-fiq-window-device.md) — fw1有界raw窗口、fresh gate与23行冻结判据
- [docs/aries-xnu-screen-sink.md](docs/aries-xnu-screen-sink.md) — SL1 独立日志后端及 FIQ 观察器的分区布局
- [docs/aries-xnu-printf-readiness.md](docs/aries-xnu-printf-readiness.md) — rf1 在早期 VM 端点只读采样 printf 调用前提及真机 32 行报告
- [docs/aries-xnu-fiq-window.md](docs/aries-xnu-fiq-window.md) — prl3原F0拒绝窗口逐指令审计、独立raw输入联结与反例
- [docs/aries-xnu-printf-log.md](docs/aries-xnu-printf-log.md) — 适配层主动调用原printf显示固定version，独立screen候选与冻结判据
- [docs/aries-xnu-natural-log.md](docs/aries-xnu-natural-log.md) — 固定14G61的日志入口观测、正常输出可达性与callback边界
- [docs/aries-timer-handoff.md](docs/aries-timer-handoff.md) — 同机 timer 与 ABOOT 交接审计

**支撑审计与参考**

- [docs/aries-hardware.md](docs/aries-hardware.md) — Mi 2S / MSM8960 板级参考与移植限制
- [docs/aries-p15-audit.md](docs/aries-p15-audit.md) — 全内核 ARM/Thumb p15 普查与路径分类
- [docs/aries-kernel-entry.md](docs/aries-kernel-entry.md) — iPhone 5 kernel 入口/布局静态审计
- [docs/aries-display-probe.md](docs/aries-display-probe.md) — on-device display probe 与未验证的 ABOOT framebuffer 门
- [docs/aries-display-handoff.md](docs/aries-display-handoff.md) — installed Linux 提取、命令屏证据与 ABOOT 刷新门
- [docs/aries-uart-notes.md](docs/aries-uart-notes.md) — Mi-Two 原理图 / GSBI7 / 耳机 UART 候选与验证限制
- [docs/iphone5-kernelcache.md](docs/iphone5-kernelcache.md) — iPhone 5 iOS 10.3.4 kernelcache 静态审计
- [docs/kernel-baseline.md](docs/kernel-baseline.md) — XNU 源码基线与 ARMv7k 限制
- [docs/prior-ports.md](docs/prior-ports.md) — 参考移植案例与路线
- [docs/display-notes.md](docs/display-notes.md) — Aries 与 Marble 显示路径对比
- [docs/git-sha256-migration.md](docs/git-sha256-migration.md) — Git SHA-256 迁移记录

**代码与本地数据**

- `tools/` — 离线审计、v0 打包、RAM 探针、阶段探针、镜像构建与 ADB/fastboot 只读脚本（清单见 [AGENTS.md](AGENTS.md) §6）
- `tests/` — 单测与 ARMv7 最小 C 探针
- `shim/` — chain/staging、iOS entry/table、post-MMU、exception 与条件式显示诊断汇编
- `firmware/`、`third_party/`、`out/` — 本地数据（gitignored，不入库）

## 已确认的设备事实

通过 USB recovery 与后续无线 ADB 读取到：

- `ro.product.device=aries`，`ro.board.platform=msm8960`，硬件标识 `MI 2`
- 系统信息页和 ADB 都报告 Android 7.1.2 / SDK 25；页面 architecture 为 `armv7l`，Linux `3.4.113`，ARMv7-A，`idiva`/`idivt`/NEON/VFPv4；4 个 CPU，约 1.97 GiB 可见内存。build fingerprint 中的 `6.0.1/MMB29M` 是 ROM 基线字段，不覆盖实际 release `7.1.2`
- recovery 另报告 Omni Aries / Android 5.1.1；这不是主系统版本
- `ro.serialno` 和 `ro.boot.serialno` 均为 `433a63de`
- USB ADB 可用；Mac USB 树报告 Android VID `18d1` / PID `4ee7`，USB 2 speed
- 当前 `sys.usb.config=adb`、`sys.usb.state=adb`，没有 MTP；Finder 不显示手机存储符合当前 USB gadget 配置
- 网络 ADB 曾在 `192.168.1.11:5555` 连通；正常重启后 TCP 端口连接超时，当前应使用 USB ADB 序列号 `433a63de`
- 从 recovery 请求重启后，fastboot 枚举到序列号 `433a63de`；`fastboot getvar product` 返回 `MSM8960`
- 设备 `/dev/block/platform/msm_sdcc.1/by-name` 中存在 `aboot`、`sbl1`、`sbl2`、`sbl3`、`boot`、`recovery` 等分区。stock 正对照和链式、staging、kernelcache v1/v2/v3/v4 RAM 镜像均被 ABOOT 接受；v3 取得设备端 `aries.xnu=pt1`。这证明 tested image class 可通过 `fastboot boot`，不证明 bootloader 已解锁或允许写分区。
- `unlocked`、`secure` 变量为空；fastboot 未返回 boot/recovery 分区容量。不要把 RAM boot 接受推断成解锁或允许 flash。
- Mi 2S Linux 3.4.113 板级参考、GIC/MSM timer/SDCC 地址见 [docs/aries-hardware.md](docs/aries-hardware.md)。

同一主机还出现过另一台 `marble` 设备；它不是目标设备。Mi 2S 的正常 USB ADB 和 fastboot 序列号为 `433a63de`；ADB 有时枚举为已知占位 `0123456789ABCDEF`，经 [AGENTS.md §1](AGENTS.md#1-设备红线不可协商) 的硬件身份核验后可显式绑定它继续，不必仅因占位值拔插 USB。每次进 fastboot 仍核对并固定 `fastboot -s 433a63de ...`，先核 product=`MSM8960`。禁止未绑定 serial 的设备命令。只读查询脚本见 `tools/fastboot-aries-getvar.sh`。

## 源码与案例

- [Apple XNU `xnu-3789.70.16`（iOS 10 时代）](https://github.com/apple-oss-distributions/xnu/tree/xnu-3789.70.16)：公开树中没有 ARM32 `osfmk/arm` 或 ARM 配置，不能直接作为 Mi 2S ARMv7 内核构建基线。
- [Apple XNU `xnu-3248.60.10`（iOS 9 时代）](https://github.com/apple-oss-distributions/xnu/tree/xnu-3248.60.10/osfmk)：同样只公开 `i386` 和 `x86_64`，没有 ARM 目录。
- [XNU `xnu-4903.270.47` 的 ARM 代码](https://github.com/apple-oss-distributions/xnu/tree/xnu-4903.270.47/osfmk/arm)：代码识别 ARMv7/7s/7k 等变体，但当前 `ARMA7` 路径选 ARMv7k，且有 WatchOS 专属分支；没有 Mi 2S/Krait 配置，不能直接视作 iOS 10 或 Mi 2S 可用内核。与 iOS 10 用户态的兼容性尚未验证。
- 本地 `xnu-4903.270.47` 快照及 ARMv7k/WatchOS ABI 证据见 [docs/kernel-baseline.md](docs/kernel-baseline.md)。
- iPhone 5 kernelcache 的 ARMv7s subtype、入口 `0x80007084`、UDIV/SDIV 统计及 Apple `p15 c15` 启动访问见 [docs/iphone5-kernelcache.md](docs/iphone5-kernelcache.md)。
- [Mi 2 / `aries` 的 LineageOS 设备配置](https://github.com/LineageOS/android_device_xiaomi_aries)：记录了 ARM / Krait、`armv7-a-neon`、2048-byte boot image page 和设备分区布局。
- [ios-sweet](https://github.com/dipa-studio/ios-sweet)：项目 README 报告在 Redmi Note 10 Pro / SM7150（ARM64）上启动 iOS 16 用户态。
- [iOS16_on_mix2s](https://github.com/JaneAwA/iOS16_on_mix2s)：目标是 Mi MIX 2S / `polaris` / Snapdragon 845（ARM64），不是 Mi 2S / `aries`；README 状态显示 Apple 用户态仍待设备验证。
- [PortQuarry](https://github.com/atomsprout/portquarry)：Android 7+ ARM64 上以解释器和兼容层运行 iOS 6 用户态，不是原生刷机，也不支持当前 ARMv7 目标。

## 当前可继续的工作

本轮由 [host1](docs/aries-xnu-fiq-capture-model.md)收敛为独立 [fiq1合成入口自测](docs/aries-xnu-fiq-selftest.md)：
冻结私有record/行缓冲/绘图栈、高向量接入与17行判据；上机前216项单测、10项联合正向/8项负向及37项产物检查通过。
它主动构造FIQ mode/SPSR/LR，不测试硬件投递；printf F guard保持，当轮功能边界为 vm1。
实现 `d03708e` / 启动记录 `53177a4` 后，fiq1真机17行全部通过：CPSR=60000091、SPSR/PRE=60000093、固定raw/双canary/STATE2/COMMIT/PASS1全符；用户手动恢复Android已核验（新boot ID `c8d4ec0d-4a6b-4759-970e-0a968d567b85`）。累计仍约59次，未重发。
后续只读审查确认fiq1与prl3的DGT页硬冲突，固定fixture协议不能直接接真实异步FIQ。
现已完成[原F0拒绝窗口离线审计](docs/aries-xnu-fiq-window.md)：绑定原prl3镜像，
从VM成功后的813F57D0到controller返回后的813F57F4（不含），32条实际指令、25次精确栈写；
未进入printf，窗口内无私有候选区/页表/高向量写或CP15访问。
32个模型快照另接独立host1：160项raw输入、1216项逐capture边界重入拒绝、192项漏STR及32项首次事件反例通过。
保留Unicorn API CPSR与实际MRS差异，不作硬件现场解释；尚未接入新设备页/向量、初始化arm/disarm或显示。
后续独立[fw1候选](docs/aries-xnu-fiq-window-device.md)已实现fresh gate、arm/disarm、raw/RETURN分支和23行冻结判据；复用813F8000/9000且原F guard保持，F1明确截断为stage5。243项单测、18项产物检查、F0/F1/合成raw各24/17/22项联合检查及41个active边界捕获检查全过。同轮stock核验通过后，fw1候选仅RAM boot一次（累计约61次）；真机完整23行RETURN全部符合冻结判据：PRE=E CPSR=60000193、SP803E6F00、六raw0、GATE0、双canary及STATE4/COMMIT31574652全符。仅证明本次有界窗口完成，不证明无硬件FIQ/投递、printf或完整arm_init；用户手动恢复已核验，新Android boot ID `998d3ae3-7a28-4c7f-a91e-89a331bdad86`、身份、原kernel/完整cmdline和启动完成全符。

[rf1 前提采样](docs/aries-xnu-printf-readiness.md)已在真机通过 32 行判据。
独立只读 controller 在 F=0 时读到 `MPIDR=80000000`、`THREAD=804090F0` 和 `FPEXC=40000000`，
三个计数与锁均为零。上机前 251 项单测、19 项产物检查、14 组主机重放和 281 个边界的合成捕获检查通过。

[离线对照](docs/aries-xnu-printf-readiness.md#日志后端与观察器的两处冲突)确认代码与数据均有重叠。
在 rf1 中，旧日志回调目标 `813F8100` 落在观察器内部。沿用旧 INIT 还会覆盖窗口开关和全部 23 个采样字段。
SL1 已隔离两者的代码和数据，已验证主机合成捕获，真实 FIQ 投递未验证。rf1 未调用 printf 或 INIT，保留原 F guard。

1. **设备操作**：ADB 显式绑定经核验的目标 serial，默认 `433a63de`，允许 §1 所述占位例外；fastboot 固定 `-s 433a63de` 并先核 product=`MSM8960`。只允许 RAM-only `fastboot boot`，禁止写分区；网络 ADB 也需核硬件身份。只读查询用 `tools/fastboot-aries-getvar.sh`。完整红线见 [AGENTS.md](AGENTS.md) §1，恢复路径与预检流程见 §2。
2. **早期日志和中断研究记录**：[plg1](docs/aries-xnu-panic-log.md)真机九行+三行冻结判据全部通过，已显示原XNU timebase panic文本并完成用户手动恢复核验。后续[正常日志审计](docs/aries-xnu-natural-log.md)中，原vm1合成路径五个日志入口及PA别名均未命中；原printf/vprintf选择8003111D，现有conslog hook不自动覆盖。后续原console与OS-log已在一次联合主机重放中处理固定103字节version并完整返回，原gate=0、无collector，7用例18项检查通过；适用范围是IRQ屏蔽、映像外synthetic调用者LR，映像内caller仍在未审编码分支前停止。后续[prl1独立候选](docs/aries-xnu-printf-log.md)已完成原VM→主动原printf→实际screen callback/原OS-log→终止报告的联合主机重放，27项正向及两项禁用负向通过；来源标签明确，停在800D8710边界；本轮真机 VM 报告通过但 controller 全零，未通过 prl1，恢复已核验，也未证明自然启动滚屏。[prl2入口诊断](docs/aries-xnu-printf-entry.md)已真机定位本轮首guard因F=0拒绝（E CPSR=60000193、stage=2、cookie正确、MPIDR未读），手动恢复已核验；printf功能仍未通过。后续[prl3](docs/aries-xnu-printf-sctlr.md)已完成F前提有界审查及既有post-MMU SCTLR采样候选，185项单测、36项联合正向/四项负向和30项产物检查通过；冻结26行诊断，原guard保持；同轮stock已通过，候选仅RAM boot一次；真机26行诊断自洽，post-MMU raw SCTLR=30C5787D、本次NMFI bit27=0，入口仍F0/stage2、printf未调用。用户手动恢复Android已核验通过。[irq3](docs/aries-xnu-board-clock-irq3.md)仍在第四SGI priority word `0200040C` 的原guard `813F7140`停止，写前 `0000A0A0`、写后 `0000F0F0`，不据此放宽guard；GIC访问视图仍需核查；[后续离线设计](docs/aries-xnu-board-clock-irq3.md#irq4前置离线审查仅设计一次raw-dscr观察)仅新增一次raw DSCR观察，不按bit18分类或放行，尚未实现/上机。irq3 没有通过真实 deadline/IRQ 验收。后续 AI1 在 IRQ 屏蔽下已沿另一条路线到达 `8003CD14`。
3. **证据归档**：每轮镜像 SHA、boot ID、RAM boot 计数与恢复核验记入 [docs/chronology.md](docs/chronology.md)；判据/结论边界更新到对应专题文档；[AGENTS.md](AGENTS.md) 只留结论与操作约束。

## 从 marble-ios 复用的通用工具

- `tools/adt.py` 来自 `marble-ios/work/xnu-gh/scripts/adt.py`，已直接用于 dump 本地 iPhone 5 `N41AP` Apple Device Tree；它处理 Apple ADT/IM4P，不是 Linux FDT。
- `tools/fdt_dump.py` 来自 `marble-ios/scripts/fdt_dump.py`，用于今后从 Mi 2S Android boot image 提取 Linux DTB 后输出 DTS-like 文本；目前还没有 Aries Linux DTB 输入。
- `tools/aries_device_inventory.sh` 是 Aries 专用重写，ADB 全程绑定 `433a63de`、确认 MI 2S/aries 后才采集，不运行 `su`、不重启、不读分区内容、不保存序列号。
- `tools/aries_bootimg.py` 按 aries 的 2 KiB page、`0x80200000` base 和 ramdisk offset 构造/检查旧式 Android boot image v0；它只验证容器布局，不证明 kernel payload 可执行。
- Marble 的 `mkpayload.py`、`mkadt.py`、`mkimage.sh` 和 boot/sweep 脚本没有复制；它们的 ARM64、SM7475、默认序列号和设备映射与 Aries 不符。

所有设备操作均为 RAM-only，没有执行过 flash 或 erase；RAM 启动的 Android 会按正常行为挂载并写自己的文件系统。曾有一次未带 `-s` 的 fastboot 查询/重启，之后所有设备操作都显式核对并绑定 `433a63de`。逐轮结果统一见 [docs/chronology.md](docs/chronology.md)。

## 当前状态

**[MB3 运行时分桶动态队列检查器离线验收并冻结，待真机](docs/aries-xnu-vm-mem-dynamic.md)。**
MB3 在设备端按运行时 `GEOMETRY/MASK/REFILL` 推导 `COLORS/MASK/REFILL/BATCH`，对 A/B 两次快照
单遍检查全部 7,008 个描述符的状态、free 固定字、动态分桶链接/哨兵与计数，并支持运行时
`max(8,4×COLORS)` 批量；成功报告 43 行（新增 `BATCH` 字段），失败为每个可达 CMP 保存
`FAIL PC/VA/ACTUAL/EXPECT/FAIL SLOT` 与 `FAIL DONE`，保持原错误门与终止。
候选镜像 SHA-256 `f6f1561d3e9b0d51e058f9422eb7d839d8fe92b8733164c9520c0378980f52d5`，
28 项构建/产物检查、345 项全量单测、27 组/1,363 项整像联合重放（10 组合法 geometry +
17 组损坏注入）与真实汇编控制器测试全部通过；MB1/MB2 旧镜像逐字节复建不变。
**本轮未访问设备**：绑定 ADB 只读检查返回空列表，未做原厂或候选 RAM boot，累计仍约 71 次；
下一步需连接目标后按同轮原厂对照 → 仅一次 MB3 RAM boot → 43 行照片判读 → 手动恢复核验推进。

**[AI1 真机通过](docs/aries-xnu-arm-init.md#真机照片判读)。** 小米 2S 的 CPU0 已沿适配后的 `arm_init` 尾段，
经 `machine_startup` 进入 iOS 10.3.4 的 `kernel_bootstrap`，在 `8003CD14` 停下。
同轮原厂对照及候选均仅 RAM 启动一次。照片 32 行全部符合预先判据。
两层返回地址为 `800D87A1` 和 `800DBA11`，栈差 `0xC0`，终点参数指向 `vm_mem_bootstrap`。
本轮保留原启动输入消费和时钟安装，采用非活动低向量副本、最小 ADT 与受限 DGT，IRQ 保持屏蔽。
[拍屏后已核验 Android 恢复](docs/aries-xnu-arm-init.md#拍屏后-android-恢复核验)，新 boot ID、原内核、完整启动参数和启动完成状态均通过。

**[MB1 真机在首次页队列检查拒绝，未通过完整验收](docs/aries-xnu-vm-mem-bootstrap.md#真机照片判读)。**
完整 32 行照片为 `ERROR=4F / STAGE=3 / BAD SLOT=1 / COMMIT=0`。
本轮已通过 91 次映射返回、首次快照 91 项 PTE 重读、边界及 `FREE A=1B60 / WIRE A=14A0` 检查，
到达 `8003D93E` 的首次队列检查入口；随后首个页描述符的 `+0` 链接不符合预期
`[C0016000]=80435A74`。实际读值未采样，不能判断是队列、检查假设还是其他原因。
未完成 7,008 项队列验收，未进入 B 点，也未到达 `8003EDF2`；末段零字段是未采样，不能用于定因。
原厂 RAM 对照已通过，候选 `aries.xnu_mem=mb1` 仅发送一次，累计约 69 次 RAM boot，不能重发或复用输入。
此前 293 项单测、28 项产物和 61 组 1,606 项联合检查仅为离线证据，
主机两次完整队列与末端成功未在真机复现。手动恢复后已核验新 Android boot ID、身份、原内核、完整启动参数和启动完成状态。
[后续离线审计](docs/aries-xnu-vm-mem-bootstrap.md#队列分桶输入的离线反例)确认原 XNU 按运行时 cache geometry 分桶，
旧主机输入与 MB1 检查器共用“两桶”前提。仅把主机 selector2 的合成 CCSIDR 改为产生 64 或 128 桶，
原代码构造的 7,008 项队列仍全部自洽，但旧检查器复现 `4F / 3 / slot 1`；1 或 4 桶则在首项 `+4` 报 `50`。
这是检查假设不足的证据，不能据此确定真机分桶或倒填实际链接。
后续独立 [MB2 诊断候选](docs/aries-xnu-vm-mem-diagnostic.md#离线验收与本轮冻结)已完成离线验收：
313 项单测、65 组/1,989 项联合检查与 28 项产物检查全部通过，旧 AI1/MB1 回归及整像 SHA 保持。
MB2 保存失败地址、实际/预期值及已有 geometry/mask globals，保持原比较和终止行为；
42 行判据已在 `0f7c1c6` 冻结；收尾重新运行的 313 项单测与复建也通过。
此前 ADB 空列表的连接阻塞已解除；重新核验 118 个源码/41 个产物和目标身份后，
本轮原厂 RAM 对照已通过，新 boot ID `40a8b6f1-c387-4cfa-8ef1-ded9e260b048`，
原内核、完整启动参数、全部 serial 与启动完成状态均匹配。
随后 MB2 仅 RAM boot 一次，Sending/Booting 均 OKAY，累计约 71 次。
照片完整 42 行经两次独立核对，失败诊断 13 项冻结检查全部通过：
`GEOMETRY=40 / MASK=3F / REFILL=100`，首项 `ACTUAL=80435B74`，旧两桶 `EXPECT=80435A74`。
`854A0 & 3F=20`，原队列头 `80435A74+20×8=80435B74`，实测足以定位本次首项拒绝来自分桶检查前提不符。
原 `ERROR=4F / STAGE=3 / BAD SLOT=1 / COMMIT=0` 保持；尚未验收全部实际队列，未到 `8003EDF2`，
不倒填 MB1 当轮现场。[MB2 照片判读](docs/aries-xnu-vm-mem-diagnostic.md#真机照片判读)已归档。
用户手动重启后，[本轮 Android 恢复核验已通过](docs/aries-xnu-vm-mem-diagnostic.md#拍屏后-android-恢复核验)：
新 boot ID `87d25946-a136-4e92-b0c4-a6e0819fcd04`，身份、全部 serial、原内核、完整启动参数和启动完成状态均匹配，
无候选 marker；这是用户手动恢复，不是候选自行返回。
[后续独立离线检查](docs/aries-xnu-vm-page-queue.md)已完成：331 项单测、新研究 10 组／590 项检查与
788 个复制快照损坏拒绝全部通过，旧 AI1/MB1/MB2 全量回归通过。
主机在 A 点明确跳过旧两桶观察器、重建被覆盖指令，再让原分配器运行到 B 点 `8003EDF2`。
10 组合成 geometry 的完整 A/B 队列均通过，包括默认与上限；不是设备 A32 替换检查器验收。
原指令还确认 refill 为桶数的四倍：本次固定六页消耗路径中，64 桶 B 点为
6,752 页 free／250 页 held／6 页 used，旧“末八页”假设同样不足。
后续 [MB3 动态 A32 检查器](docs/aries-xnu-vm-mem-dynamic.md)已完成离线验收与候选冻结，尚未上机；不重发 MB2，真机边界保持。
首版 TTBR0 掩码错误仍已否决；真实时钟 IRQ 仍由 irq3 独立跟踪。

**[SL1 独立屏幕日志后端真机通过](docs/aries-xnu-screen-sink.md#真机照片判读)。** 同轮原厂对照通过后，候选仅 RAM boot 一次。
照片中 40 行报告符合冻结判据。适配层逐字读取原 14G61 的 Darwin 版本串，103 个字节完整显示和回读，折行 1 次、绘制 2 次。
旧标题和 FASTBOOT 图案在未重绘区域仍可见。原 printf 的 F 位检查保留，未调用原 printf、formatter 或 OS-log。
拍照后用户手动重启，已核验新的 Android boot ID、完整启动参数、原内核和启动完成状态。
SL1 未越过早期 VM 的 800D8710。时钟 IRQ 的独立阻塞仍由 irq3 记录。

**[rf1 真机前提采样](docs/aries-xnu-printf-readiness.md)通过。** 同轮 stock 正对照通过后，候选仅 RAM boot 一次。
照片 32 行符合冻结判据，`PRE=E CPSR=60000193`、`ERROR=0`、`DONE=31524459`。
手动重启后已核验 Android 新 boot ID、设备身份、原内核、完整启动参数和 `sys.boot_completed=1`。
[四组离线对照](docs/aries-xnu-printf-readiness.md#拍屏后的主机对照)分别复现了 SP 和 MPIDR 两行的模型差异。
这次验证到的内核位置仍是早期 VM 的 `800D8710`，正常 printf 和启动滚屏尚未验证。

**P2 早期启动已验证的各阶段**

- kernelcache：iPhone 5 iOS 10.3.4 A32 入口、初始页表、post-MMU 五项描述符检查（`mm1`）在真机执行并安全返回 stock Android（[docs/aries-xnu-mmu-probe.md](docs/aries-xnu-mmu-probe.md)）。
- 显示：同 ABOOT 的 `0x89100000` / 720×1280 RGB888 路径在 stock 对照中真机可见；console v1–v4 均出画，v4 到达 `0x800d63e2` CPU/TTBR renderer（画面在续行前生成）（[docs/aries-aboot-display.md](docs/aries-aboot-display.md)、[docs/aries-xnu-console.md](docs/aries-xnu-console.md)）。
- 异常自报：und2 六行 / und3 九行冻结自测通过；无注入 exc2/exc3 在真实路径捕获同一 timebase constant 校验失败 panic（PC `80026D80` / caller LR `800DE88B` / CPSR `800000B3`，FSR/FAR N/A），exc3 实测原始 `R0/R1/R2=80399293/0/1`（[docs/aries-xnu-exception.md](docs/aries-xnu-exception.md)）。

- 屏幕诊断：plg1在真机把自然timebase panic的原format与捕获0/1实参交给原XNU formatter，显示完整原文本及返回标签；原九行报告同时符合冻结判据。用户手动重启后的Android身份、完整cmdline与boot_completed=1已核验（[plg1专题](docs/aries-xnu-panic-log.md)）。这未验证正常启动滚屏或完整printf wrapper。
- FIQ诊断：fiq1真机17行通过，主动CPS切mode并显式构造SPSR/LR后，经真实高向量完成raw记录/读回及有限显示；手动恢复已核验。此为合成入口，不验证硬件FIQ投递或异步安全，printf F guard保持（[fiq1专题](docs/aries-xnu-fiq-selftest.md)）。
- 有界窗口：fw1真机23行RETURN全部符合冻结判据，PRE=E CPSR=60000193、SP803E6F00、六raw0、GATE0、STATE4/COMMIT31574652及双canary通过；用户手动恢复Android已核验。只证明本次arm/原F0拒绝子路径/finish和报告链完成，不证明无硬件FIQ、真实投递或printf可放行（[fw1专题](docs/aries-xnu-fiq-window-device.md)）。
- 时钟：dgt1 真机 21 行全部满足冻结判据，确认 DGT 配置/计数变化、CPUData 读取回调、64 位单位、原版 timebase helper 返回及微秒消费者闭环（[dgt1 专题](docs/aries-xnu-dgt-provider.md)）。
- 早期 VM：vm1 真机 21 行全部满足冻结判据，固定空输入 parser/内联 VM 路径到达 `800D8710`，双追加页 ROX、active table、内存/allocator 边界、显示/计时/高向量映射和 CPUData callback 均通过运行时检查（[vm1 专题](docs/aries-xnu-vm-bootstrap.md)）。

- 通用内核启动前段：[AI1](docs/aries-xnu-arm-init.md#真机照片判读) 到达 `8003CD14`，确认两层调用帧、64 字节启动输入清零和规模计算。

独立频率精度、长期时钟服务、真实中断及 decrementer、完整板级初始化、完整 Aries ADT、驱动、rootfs 与用户态均未验证。全程 RAM-only，从未 flash 或 erase。

“正式跑起来”按目标区分：

| 目标 | 当前证据与剩余门槛 |
|---|---|
| 原XNU机器码在真机执行 | 已通过受限 timebase、早期 VM 与适配后的 CPU0 启动路径，进入 `kernel_bootstrap` 前段，到 `8003CD14` |
| XNU内核持续运行并进入调度 | 尚未完成；需解决板级描述、初始化冲突、真实时钟IRQ及后续内核初始化，验证可重复运行的线程/调度 |
| Darwin/iOS用户态启动 | 尚未进入验证；还需rootfs访问、存储与相应驱动/系统接口 |

当前仍属早期内核适配，剩余主线包含尚未验证的机制，无法据探针次数给出可靠完成百分比或工期。
此前 [fiq1](docs/aries-xnu-fiq-selftest.md)已真机通过17行合成FIQ向量/捕获/显示及手动恢复验收；它完善早期诊断工具，尚未推进真实中断、完整arm_init或调度边界。216项单测、10项联合正向/8项负向和37项产物检查为上机前证据。
后续[prl3窗口审计](docs/aries-xnu-fiq-window.md)已完成32条F0拒绝路径与独立host1数据输入联结；
模型捕获/重入拒绝及漏写/首次事件反例均有记录。它未执行真实FIQ投递或printf，不改变上述真机功能边界。

**irq3已归档现场**：[irq3](docs/aries-xnu-board-clock-irq3.md)同轮stock通过后仅RAM boot一次（SHA `e62f43c42c69efd0bdd5e4f8d15ebf4f509d15da869c056909a95100d2942f9e`）。照片 `IRQ1=4/STATE=0/IRQS=EOIS=0`，五字段确认 `FAIL AT=813F7140/MMIO=0200040C/GOT=0000F0F0/EXPECT=F0F0F0F0/MASK=FFFFFFFF`，新增 `PRE SGI=0000A0A0/ENAB=00023FFF/PEND=80040000/ACTIVE=0`。SGI12/13可见值A0→F0，14/15两次均00；这些异时样本不证明安全分类、永久不可写或真实内部优先级，不放宽guard。IRQ17 priority/config/PMR及真实deadline/IRQ仍未测试。

**当前plg1结论与下一步**：[plg1](docs/aries-xnu-panic-log.md)同轮stock通过后仅RAM boot一次，SHA `cbd62d19692f5307608ddc7c8e4559b4f6a4090f64d94e271adee6dcc5b9b64c`，累计约51次。照片九行PANIC和下方三行全部符合冻结判据，真实原文本 `"rtclock timebase_callback: invalid constant 0 / 1"` 与完成标签清楚可见。用户手动重启后，新Android boot ID `0c1a0a96-018b-43ea-9f7d-ada39eb4bd82`、设备身份、原kernel/完整cmdline和boot_completed=1全符。照片/恢复核验未新增boot。主机153项测试、22项路径重放和27项产物检查为上机前依据；照片不直接采样内部STATE。后续[正常日志审计](docs/aries-xnu-natural-log.md)补强直接PC观测：固定vm1合成重放372,433条指令，五个日志入口及PA别名均未命中；原printf/vprintf的8003111D callback与plg1选用的conslog不同，原gate=0的非空固定literal已在联合主机实例中经原console/OS-log完整返回，23,134步、最大栈1,168字节，7用例18检查通过；这限定于映像外synthetic调用者LR及IRQ屏蔽状态，console仍无实际输出，映像内caller编码分支仍未审。独立[prl1候选](docs/aries-xnu-printf-log.md)已在最终镜像中联合通过实际screen callback与原gate=0 OS-log，27项正向/两项禁用负向、171项单测及35项产物检查通过，冻结来源标签+两行原version+20行报告；它是适配层主动调用，不代表自然日志；本轮真机未通过，controller 报告全零，原版本正文未显示，手动恢复已核验。完整arm_init、正常滚屏或IRQ投递仍未证明，irq3 guard保持。

逐轮镜像 SHA-256、boot ID、累计 RAM boot 次数（当前约 71 次）、恢复核验与失败尝试统一记在 [docs/chronology.md](docs/chronology.md)。

prl1 本轮 stock 正对照已通过：新 Android boot ID `11aaad24-66ff-47d5-ba36-e44da9f67e9f`，
设备身份、原 kernel/完整 cmdline 和 boot_completed=1 全部核验。候选 SHA
`97f7fcdb7ed21244bdf2f9546efa3389520c25a49dad54ecfecf19ba7189fd35`
随后仅 RAM boot 一次，Sending/Booting OKAY（0.855/0.057 秒），累计约 53 次 RAM boot。
照片确认 prl1 未通过：VM1=0/VMSTATE=8/PC=800D8710，但 controller 状态/MAGIC/字符数全零，原版本正文未显示。用户手动恢复后新 boot ID `520353c2-1c17-4b4e-92da-7c53cdae38a0`、身份和启动状态全符。prl1本轮raw入口仍未知；后续 [prl2](docs/aries-xnu-printf-entry.md) 已独立采样并确认其自身首guard因F=0拒绝，不能倒填为prl1的raw现场。

[prl2入口诊断](docs/aries-xnu-printf-entry.md)同轮stock通过后仅RAM boot一次：E CPSR=60000193、MPIDR=FFFFFFFF、STAGE=2、E MAGIC=32474944，符合冻结判读，确认本轮首guard因F=0拒绝，未读MPIDR、未调用printf。VM报告仍为0/8/800D8710，正文未显示；入口诊断完成，printf功能未通过。用户手动恢复后新Android boot ID `58cb60cc-64fe-44e6-94bf-940fba7097e4`、身份/原kernel/完整cmdline与boot_completed=1全符，累计约55次。178项单测、30项联合正向/四项负向及21项产物检查为上机前依据；不推断SCR/NMFI或FIQ安全性，原guard保持。

[prl3独立SCTLR诊断](docs/aries-xnu-printf-sctlr.md)已离线完成并冻结：仅保存既有84000520读取值，无新增CP访问，追加raw/cookie两行；原controller指令和28个功能guard保持。SHA `361290fabf8e74eadbdc91132d52ec1324d714b4e42a0301aab512f8ae9c905e`，185项单测、36项联合正向/四项负向和30项产物检查通过，prl1/prl2整像SHA不变。离线确认最后SCTLR写为读改写且保留bit27，原FIQ链在首次未审callee前已写当前SVC栈，不能放宽F前提；合成NMFI输入不模拟硬件F写限制。26行判读已冻结。实现提交 `a4653a0` 后，同轮stock正对照已通过：新Android boot ID `ee3c1295-56b8-48be-8fcd-98698e808f4a`，身份/原kernel/完整cmdline与boot_completed=1全符，累计约56次。随后仅一次prl3 RAM boot，Sending/Booting OKAY（0.855/0.058秒），累计约57次；照片26行与冻结诊断判据全符：SCTLR=30C5787D/S MAGIC=334C5443，本次既有post-MMU读取所见NMFI bit27=0；E CPSR=60000193/MPIDR=FFFFFFFF/STAGE=2/E MAGIC=32474944，原首guard因F0拒绝、printf未调用。诊断完成，printf功能未通过；不推SCR.FW/F0原因或FIQ安全性，guard保持。用户澄清此前忘了重启后完成手动恢复，新Android boot ID `2112e360-78f4-4735-8db9-b223c1690969`、三种serial/身份/原kernel/完整cmdline与boot_completed=1全符，未重发。后续有界离线审查已核原FIQ首callee为VFP保存leaf，正常返回后的TTBR0/CONTEXTIDR访问仍未审；现有reporter有banked现场、私有存储/嵌套和字形缺口。独立[fiq1合成自测](docs/aries-xnu-fiq-selftest.md)已真机通过17行及用户手动恢复验收；[host1 raw捕获模型](docs/aries-xnu-fiq-capture-model.md)保持独立，不能据此放宽F前提。
