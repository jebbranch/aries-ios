# aries-ios

实验目标：评估并尝试为 Xiaomi Mi 2S（`aries`）移植 iOS 10 时代的系统环境。标准 iPhone IPSW 不是可直接刷到 Mi 2S 的镜像；这需要 SoC、启动链、设备树、内核和外设驱动适配。

当前优先路线是 **iPhone 5 iOS 10 kernelcache/rootfs + Mi 2S 专用 SHIM/内核补丁**，参考 `m0xnu` 的 kernelcache 适配方法；`darwin-on-arm/xnu` 与 `xnu-hd2` 作为 ARM/Qualcomm 源码参考。第一阶段只求 RAM-only 启动最小 kernel/init；这不代表 iOS 10 用户态已兼容。路线证据见 [docs/prior-ports.md](docs/prior-ports.md)。

已完成 iOS 10.3.4 kernelcache 结构/入口审计、ARMv7/Krait 工具链 smoke compile、v0 boot image 工具，以及 stock、链入 Android zImage、relocated staging 与 iOS kernelcache 入口/页表探针。入口 v3 证明 A32 入口和初始页表检查执行；26,099,712 字节 kernel section 已在该 carrier 上运行到 marker。MMU v1 两轮和 v2 一轮均未产生 status。修正 v2 回调回跳地址后，MMU v3 以 SHA-256 `6eb4e3679d5582af2a072618d845ff88c529ed84052562477830c05dc5161115` 在 `433a63de` 上生成 `aries.xnu=mm1`；同一 kernel boot ID `ee9c3f08-738d-4263-8da8-a2e7c86604d9` 随后达到 Android `sys.boot_completed=1`。这证明到达并通过 post-MMU 五项描述符检查后安全返回 stock zImage；不证明被跳过的 cache/c15 路径、Thumb `arm_init` 或正常 XNU 初始化。所有操作均为 RAM-only，没有写分区；IPSW/kernelcache 不进入 Git/artifact。

机身显示已取得同一 ABOOT 的 scanout 布局和 stock 对照图案阳性结果。XNU console v1 到达 post-MMU 绘图阶段；v2 到达 guarded Thumb `arm_init` 入口；v3 第五行证明首个平台相关调用返回并到达 `0x800d61ae`。随后审计发现 v3 跳板将 `movt r0,#0x2f` 错复现为 `#0x2f00`，且恢复 APSR 后的填充会改写 N/Z；第五行在这些指令之前，不能证明 hook 续行。v4 修复 replay 并在 `0x800d63e2` 加入 CPU/TTBR 检查点；两次候选启动都显示 `ARM STATE`，但没有后续可见输出，且尚无 panic 报告。画面不证明 v4 已续行到 `0x800d63ea`。详见 [docs/aries-xnu-console.md](docs/aries-xnu-console.md)。

机身显示已取得首次真机阳性结果：本机 ABOOT 的 `0x89100000` / 720×1280 RGB888 / stride 2160 路径，配合明确的 MDP/DSI 刷新，在独立 stock 对照中显示黑白图案并由用户确认；该 stock-only checker 随后完整启动 Android。**这只验证 pre-Linux 绘制/刷新；XNU console v1–v4 先后到达 post-MMU、Thumb `arm_init`、平台调用返回、CPU-data/TTBR 保存阶段。v4 阶段画面在其跳板续行前生成。** 见 [docs/aries-aboot-display.md](docs/aries-aboot-display.md) 和 [docs/aries-xnu-console.md](docs/aries-xnu-console.md)；同版本 Linux Image/配置/符号提取见 [docs/aries-display-handoff.md](docs/aries-display-handoff.md)。

异常自报已推进到真实路径：und1 的固定 CPSR 判据仍因 FIQ mask 差 `0x40` 未通过；und2 通过全部六行冻结判据（PRE/CPSR 均 `80000193`、PC `84000574` / LR `84000578`、FSR/FAR N/A）。本轮 stock 对照及 und2 后手动恢复身份已核验，随后无注入 exc2 报告 **PANIC / PC `80026D80` / caller LR `800DE88B` / CPSR `800000B3` / FSR、FAR N/A**。同版 BL 与 LR 精确对应，caller 为 `0x800de7d0` helper 的 `rtclock timebase_callback: invalid constant %ld / %ld` 失败分支；实际分子/分母尚未捕获。用户手动恢复后的新 boot ID `a21d112b-a9aa-4830-9864-7e2f7da824bb`、设备身份及启动完成已核验，累计约 34 次 RAM boot。45 项离线测试和本轮完整证据见 [停机自报判据](docs/aries-xnu-exception.md)。这验证真实软件 panic 的捕获，不代表 timebase helper 返回、完整 arm_init、板级初始化或用户态成功；纯 HANG 仍无独立 watchdog。

**工作守则（必读）**：[AGENTS.md](AGENTS.md) —— 设备红线、提交纪律、构建→验证→开机流程、补丁纪律、仪器坑、已验证事实。

## 路线决策

- **主路径：iPhone 5 iOS 10 kernelcache/rootfs + Mi 2S 专用 shim/内核补丁**
  ABOOT → `fastboot -s 433a63de boot`（RAM-only）→ shim → kernelcache。
  no-console MMU v3 验证了 A32 入口、初始页表和 `mm1`；console v4 画面到达 `0x800d63e2` CPU/TTBR 阶段；后续 exc2 证明其沿用的 hook 已续行并进入 timebase helper 的 panic 分支，helper 返回和 boot-argument parser 仍未验证。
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
3. **所有设备命令绑定唯一序列号 `433a63de`**：ADB 用 `adb -s 433a63de`；fastboot 用
   `fastboot -s 433a63de` 并先核 `getvar product` 为 `MSM8960`（同主机出现过 `marble`）。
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
| P2 | iOS kernelcache early entry | exc2 已越过 v4 续行并捕获 timebase helper 的真实 panic；helper 返回、完整 arm_init 和后续板级初始化尚未验证 |
| P3 | 最小 kernel/init（RAM-only） | 存储/显示/触摸/中断/定时器替换后，iOS 侧能自报启动 |
| P4 | rootfs | 挂载 iOS 10 rootfs，验证用户态 |

## 目录

- [AGENTS.md](AGENTS.md) — 工作守则入口（红线、流程、踩坑、已验证事实）
- [docs/aries-hardware.md](docs/aries-hardware.md) — Mi 2S / MSM8960 板级参考与移植限制
- [docs/aries-p15-audit.md](docs/aries-p15-audit.md) — exact ARM/Thumb p15 register census and path limits
- [docs/aries-display-probe.md](docs/aries-display-probe.md) — on-device display probe and the unverified ABOOT framebuffer gate
- [docs/aries-display-handoff.md](docs/aries-display-handoff.md) — installed Linux extraction, live command-panel evidence and ABOOT refresh gate
- [docs/aries-aboot-display.md](docs/aries-aboot-display.md) — installed ABOOT display audit and visually verified stock command-panel control
- [docs/aries-xnu-exception.md](docs/aries-xnu-exception.md) — early-stop capture, injected UDF gate, mappings and panic coverage
- [docs/aries-xnu-boot-inputs.md](docs/aries-xnu-boot-inputs.md) — pinned null-tree/timebase replay and six later direct panic conditions
- [docs/aries-xnu-console.md](docs/aries-xnu-console.md) — offline XNU command-panel text candidate, mapping assumptions, `arm_init` hook and device gate
- [docs/display-notes.md](docs/display-notes.md) — display path comparison with the Aries shim and Marble XNU
- [docs/aries-uart-notes.md](docs/aries-uart-notes.md) — Mi-Two schematic / GSBI7 / headset UART candidate and Mi 2S validation limits
- [docs/aries-ram-probe.md](docs/aries-ram-probe.md) — RAM boot 正对照与 A32 链式探针记录
- [docs/iphone5-kernelcache.md](docs/iphone5-kernelcache.md) — iPhone 5 iOS 10.3.4 kernelcache 静态审计
- [docs/kernel-baseline.md](docs/kernel-baseline.md) — XNU 源码基线与 ARMv7k 限制
- [docs/prior-ports.md](docs/prior-ports.md) — 参考移植案例与路线
- `tools/` — 离线审计、v0 打包、RAM 探针、机身显示阶段探针、XNU console candidate builder 与 ADB/fastboot 只读脚本
- `tests/` — 单测与 ARMv7 最小 C 探针
- `shim/` — chain/staging、iOS entry/table、post-MMU 与条件式机身显示诊断汇编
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

同一主机还出现过另一台 `marble` 设备；它不是目标设备。当前 Mi 2S 的 USB ADB 和 fastboot 序列号都是 `433a63de`，所有 ADB 调用也显式使用该序列号。每次进 fastboot 先核对这个序列号，再对所有检测或启动命令使用 `fastboot -s 433a63de ...`。禁止使用未绑定序列号的 fastboot 命令。只读查询脚本见 `tools/fastboot-aries-getvar.sh`。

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

1. 设备读取和诊断固定使用 `adb -s 433a63de`；若转回网络 ADB，先核实设备 serial 仍为 `433a63de`。
2. 进入 fastboot 后先核对序列号 `433a63de`；只读查询可用 `tools/fastboot-aries-getvar.sh`，目标不在 fastboot 时脚本会拒绝执行。
3. und2 六行真机自测通过，exc2 已捕获 timebase constant 校验失败的真实 panic。新增原始 R0/R1/R2 行的 und3/exc3 已完成离线验证，本轮已通过 stock 并启动 und3，已确认九行冻结自测与手动恢复核验，exc3 已取得真实 `0/1` 输入，接下来离线核对 clock/ADT 修复，再处理 clock/ADT 初始化；不逐调用添加屏幕停点。最近已核验的 Android 手动恢复 boot ID 为 `a21d112b-a9aa-4830-9864-7e2f7da824bb`，离线准备阶段未操作设备，当前上机轮进度见下方「当前状态」。候选 SHA 与冻结判据见 [docs/aries-xnu-exception.md](docs/aries-xnu-exception.md)。
4. ARMv7 链式探针和正对照均已离线审计，并以 `fastboot -s 433a63de boot` 临时启动通过；探针运行后观察到 `/proc/cmdline` 标记、Linux `3.4.113-perf-gd0a163f` 和 Android `sys.boot_completed=1`。离线正对照、镜像摘要和真机结果见 [docs/aries-ram-probe.md](docs/aries-ram-probe.md)。无串口/ADB 枚举本身不算入口成功证据。

## 从 marble-ios 复用的通用工具

- `tools/adt.py` 来自 `marble-ios/work/xnu-gh/scripts/adt.py`，已直接用于 dump 本地 iPhone 5 `N41AP` Apple Device Tree；它处理 Apple ADT/IM4P，不是 Linux FDT。
- `tools/fdt_dump.py` 来自 `marble-ios/scripts/fdt_dump.py`，用于今后从 Mi 2S Android boot image 提取 Linux DTB 后输出 DTS-like 文本；目前还没有 Aries Linux DTB 输入。
- `tools/aries_device_inventory.sh` 是 Aries 专用重写，ADB 全程绑定 `433a63de`、确认 MI 2S/aries 后才采集，不运行 `su`、不重启、不读分区内容、不保存序列号。
- `tools/aries_bootimg.py` 按 aries 的 2 KiB page、`0x80200000` base 和 ramdisk offset 构造/检查旧式 Android boot image v0；它只验证容器布局，不证明 kernel payload 可执行。
- Marble 的 `mkpayload.py`、`mkadt.py`、`mkimage.sh` 和 boot/sweep 脚本没有复制；它们的 ARM64、SM7475、默认序列号和设备映射与 Aries 不符。

截至 v3 已读取设备属性、查询 fastboot 变量，并只读复制 boot 分区作为正对照；逐轮结果见 [docs/aries-ram-probe.md](docs/aries-ram-probe.md)、[docs/aries-xnu-entry-probe.md](docs/aries-xnu-entry-probe.md) 和 [docs/aries-xnu-mmu-probe.md](docs/aries-xnu-mmu-probe.md)。没有执行 flash 或 erase。RAM 启动的 Android 会按正常行为挂载并写自己的文件系统。曾有一次未带 `-s` 的 fastboot 查询/重启，当时列表只有一台 fastboot 设备；之后所有设备操作都显式核对并绑定 `433a63de`。

## 当前状态

und3/exc3 上机轮 stock 正对照已通过：新 boot ID `39bb36fb-c322-49c8-b330-809ed5f3113b`、`aries` / 两种 serial `433a63de` 及 `sys.boot_completed=1` 已核验。随后 und3 已经相同 serial/product guard RAM boot，Sending/Booting OKAY；累计约 36 次 RAM boot。用户实际九行已全部符合冻结判据，und3 自测通过；手动恢复后的身份、新 boot ID `c7626d1c-b6e1-4af8-9ddc-a4d8cf090ee1` 和启动完成也已核验。随后 exc3 经相同 serial/product guard RAM boot，Sending/Booting OKAY；当前累计约 37 次 RAM boot，实际 PANIC 九行已确认 timebase 实参 R1/R2=`0/1`；用户手动恢复后新 boot ID `e295ebe6-6757-4b48-bb43-bbc0a70c6472`、身份与启动完成均已核验，见 [本轮记录](docs/aries-xnu-exception.md)。

当前 **P2 已在无注入 exc2 上定位 timebase constant 校验失败，并由 exc3 取得真实实参 `0/1`**：PC `80026D80`、caller LR `800DE88B`、CPSR `800000B3`、FSR/FAR N/A。同版 `0x800de886` 的 Thumb BL 与 LR 精确对应，错误字符串为 `rtclock timebase_callback: invalid constant %ld / %ld`。exc3 另显示 R0 `80399293`、R1 `00000000`、R2 `00000001`，与同版实参布局对应。这证明 exc2 沿用的 v4 hook 已续行并执行 `0x800d6420` 调用，进入 `0x800de7d0` helper；尚未证明 helper 返回、boot-argument parser 或完整 `arm_init`。原 v4 两次仅见 ARM STATE 的历史边界保留在 [console 记录](docs/aries-xnu-console.md)。

此前 exc2 轮先通过 stock 对照，再通过 und2 的六行冻结自测：PRE/CPSR 均 `80000193`、PC `84000574`、EXC LR `84000578`、FSR/FAR N/A。随后用户手动恢复 Android 并核验身份/新 boot ID，再启动无注入 exc2。取得 panic 后，用户手动恢复到 Android；最新 boot ID `a21d112b-a9aa-4830-9864-7e2f7da824bb`、`aries` / `433a63de` 及 `sys.boot_completed=1` 均已核验。累计约 34 次 RAM boot；本轮没有写分区或提权。六行现场与恢复证据见 [exception 记录](docs/aries-xnu-exception.md)。

新增原始 R0/R1/R2 行的 **und3/exc3 已通过离线验证并冻结九行判据；und3 九行真机自测与手动恢复核验通过，exc3 已确认真实 timebase 实参 `0/1`，手动恢复后的身份和启动完成也已核验**。60 项测试实际执行通过、无 skip，复建镜像字节一致；exc3 的 loader prefix 与 exc2 相同，kernel 变化仅在报告页，timebase 输入/guard 未改。本轮 stock 正对照、und3 自测与手动恢复核验已通过，exc3 实际九行已完整取得，分子/分母确为 `0/1`；下一步离线核对 PE/ADT 与真实计数器契约。具体 SHA、九行内容和观测顺序见 [exception 记录](docs/aries-xnu-exception.md)。

调用点静态准备分母 1、从 `0x80456aa4` 读取分子，exc3 已实测对应实参 `0/1`。新增可重放的 [启动输入审计](docs/aries-xnu-boot-inputs.md) 确认零 DeviceTree 在同版离线模型中留下零频率，以 `0/1` 触发同一 panic；另列出后续六处直接 panic 条件。CFG 保留条件路径、IT 续行和未解析出口，不进入 callees；该模型不验证 Krait 时钟/MMU/cache，也不能把任意可通过检查的频率当作 Aries 适配。完整 `arm_init`、Aries ADT、APQ8064 GIC/timer、存储、rootfs 和 iOS 用户态仍未验证。离线准备阶段未新增 RAM boot；当前上机轮计数以上方最新记录为准。

本地仓库已按授权迁为 SHA-256，原有成果已 fast-forward push；旧 `.git`、完整 74 提交归档及 ID 映射已保留，见 [迁移记录](docs/git-sha256-migration.md)。

此前 staging/MMU/入口结果见 [内存与入口审计](docs/aries-kernel-entry.md)、[staging 探针](docs/aries-staging-probe.md) 和 [MMU 探针](docs/aries-xnu-mmu-probe.md)；一次性用户授权的 `/proc/iomem` 只读采集属于历史操作，不构成本轮提权授权。UART 仍有本机实装、触点与电平门槛，见 [UART 记录](docs/aries-uart-notes.md)。
