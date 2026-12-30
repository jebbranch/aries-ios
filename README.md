# aries-ios

实验目标：评估并尝试为 Xiaomi Mi 2S（`aries`）移植 iOS 10 时代的系统环境。标准 iPhone IPSW 不是可直接刷到 Mi 2S 的镜像；这需要 SoC、启动链、设备树、内核和外设驱动适配。

当前优先路线是 **iPhone 5 iOS 10 kernelcache/rootfs + Mi 2S 专用 SHIM/内核补丁**，参考 `m0xnu` 的 kernelcache 适配方法；`darwin-on-arm/xnu` 与 `xnu-hd2` 作为 ARM/Qualcomm 源码参考。第一阶段只求 RAM-only 启动最小 kernel/init；这不代表 iOS 10 用户态已兼容。路线证据见 [docs/prior-ports.md](docs/prior-ports.md)。

已完成 iOS 10.3.4 kernelcache 结构/入口审计、ARMv7/Krait 工具链 smoke compile、v0 boot image 工具，以及 stock、链入 Android zImage、relocated staging 与 iOS kernelcache 入口/页表探针。入口 v3 证明 A32 入口和初始页表检查执行；26,099,712 字节 kernel section 已在该 carrier 上运行到 marker。MMU v1 两轮和 v2 一轮均未产生 status。修正 v2 回调回跳地址后，MMU v3 以 SHA-256 `6eb4e3679d5582af2a072618d845ff88c529ed84052562477830c05dc5161115` 在 `433a63de` 上生成 `aries.xnu=mm1`；同一 kernel boot ID `ee9c3f08-738d-4263-8da8-a2e7c86604d9` 随后达到 Android `sys.boot_completed=1`。这证明到达并通过 post-MMU 五项描述符检查后安全返回 stock zImage；不证明被跳过的 cache/c15 路径、Thumb `arm_init` 或正常 XNU 初始化。所有操作均为 RAM-only，没有写分区；IPSW/kernelcache 不进入 Git/artifact。

机身显示已取得同一 ABOOT 的 scanout 布局和 stock 对照图案阳性结果。XNU console v1 到达 post-MMU 绘图阶段；v2 到达 guarded Thumb `arm_init` 入口；v3 第五行证明首个平台相关调用返回并到达 `0x800d61ae`。随后审计发现 v3 跳板将 `movt r0,#0x2f` 错复现为 `#0x2f00`，且恢复 APSR 后的填充会改写 N/Z；第五行在这些指令之前，不能证明 hook 续行。v4 修复 replay 并在 `0x800d63e2` 加入 CPU/TTBR 检查点；两次候选启动都显示 `ARM STATE`，但没有后续可见输出，且尚无 panic 报告。画面不证明 v4 已续行到 `0x800d63ea`。详见 [docs/aries-xnu-console.md](docs/aries-xnu-console.md)。

机身显示已取得首次真机阳性结果：本机 ABOOT 的 `0x89100000` / 720×1280 RGB888 / stride 2160 路径，配合明确的 MDP/DSI 刷新，在独立 stock 对照中显示黑白图案并由用户确认；该 stock-only checker 随后完整启动 Android。**这只验证 pre-Linux 绘制/刷新；XNU console v1–v4 先后到达 post-MMU、Thumb `arm_init`、平台调用返回、CPU-data/TTBR 保存阶段。v4 阶段画面在其跳板续行前生成。** 见 [docs/aries-aboot-display.md](docs/aries-aboot-display.md) 和 [docs/aries-xnu-console.md](docs/aries-xnu-console.md)；同版本 Linux Image/配置/符号提取见 [docs/aries-display-handoff.md](docs/aries-display-handoff.md)。

停机自报 und1 已取得可读真机现场：`UDF / PC 84000560 / EXC LR 84000564 / CPSR 80000193 / FSR、FAR N/A`。PC/LR 对应实际注入点；CPSR 比冻结预期 `800001D3` 少 FIQ mask 位 `0x40`，**尚未通过完整自测，未启动真实路径 exc1**。报告器原样保存 SPSR，离线复核能区分两种 CPSR 与 9/D 字形。第二版 und2/exc2 已通过 45 项离线测试，新增异常前实际 CPSR 快照：要求首行 UDF PRE 与第四行 CPSR 逐位相同，PC `84000574`、EXC LR `84000578`。und2 已在本轮 stock 对照后取得完整六行：PRE/CPSR 均为 `80000193`、PC/LR 对应冻结地址、FSR/FAR 均 N/A，**真机自测通过**；用户手动恢复后的 boot ID `33188156-bdb6-49f8-8af5-3f7072edd472`、身份及启动完成已核验，无注入 exc2 已经相同 serial/product guard RAM boot、等待读数。上次手动恢复 Android 的 boot ID `462c769d-9b8d-4666-80f0-82f3fb8cd3f7` 已核验启动完成。续接轮 stock RAM boot 后 USB 曾以占位序列号枚举，用户拔插 USB 后恢复 `433a63de`；新 boot ID `49368d25-6659-484f-962f-3953d855c36e`、设备身份及 `sys.boot_completed=1` 已核验，本轮 stock 对照通过。und2 随后经 `MSM8960` guard 启动并通过六行自测；手动恢复后的设备身份/新 boot ID 已核验，无注入 exc2 已发起、等待现场，累计约 34 次 RAM boot。独立高向量报告器、两类 panic 接管、45 项离线测试及地址生命周期见 [停机自报判据](docs/aries-xnu-exception.md)。纯死锁/硬件挂起仍不保证触发异常。

**工作守则（必读）**：[AGENTS.md](AGENTS.md) —— 设备红线、提交纪律、构建→验证→开机流程、补丁纪律、仪器坑、已验证事实。

## 路线决策

- **主路径：iPhone 5 iOS 10 kernelcache/rootfs + Mi 2S 专用 shim/内核补丁**
  ABOOT → `fastboot -s 433a63de boot`（RAM-only）→ shim → kernelcache。
  no-console MMU v3 验证了 A32 入口、初始页表和 `mm1`；console v4 画面到达 `0x800d63e2` CPU/TTBR 阶段，跳板续行、timebase helper 和 boot-argument parser 仍未验证。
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
| P2 | iOS kernelcache early entry | 真机画面已验证到 `0x800d63e2` 检查点；hook 续行、timebase helper 和 boot-argument parser 尚未验证 |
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
3. no-console MMU v3 已验证 iOS kernelcache A32 entry/initial tables/post-MMU `mm1`。Console v1–v4 依次到达显示检查点；v3 第五行只证明到 `0x800d61ae` 绘制。v4 两次都显示 `ARM STATE`，证明重复到达 `0x800d63e2` renderer，但未证明 `0x800d63ea` 之后的指令；两次后用户都手动重启，最近 Android boot ID `204acb7e-402a-4c63-865f-cdc5acd1d4f4` 达 `sys.boot_completed=1`。两次都没有 panic 报告，也都不是 candidate self-report。固定屏幕绘出阶段文字后不会持续更新。详见 [docs/aries-xnu-console.md](docs/aries-xnu-console.md)。
4. ARMv7 链式探针和正对照均已离线审计，并以 `fastboot -s 433a63de boot` 临时启动通过；探针运行后观察到 `/proc/cmdline` 标记、Linux `3.4.113-perf-gd0a163f` 和 Android `sys.boot_completed=1`。离线正对照、镜像摘要和真机结果见 [docs/aries-ram-probe.md](docs/aries-ram-probe.md)。无串口/ADB 枚举本身不算入口成功证据。

## 从 marble-ios 复用的通用工具

- `tools/adt.py` 来自 `marble-ios/work/xnu-gh/scripts/adt.py`，已直接用于 dump 本地 iPhone 5 `N41AP` Apple Device Tree；它处理 Apple ADT/IM4P，不是 Linux FDT。
- `tools/fdt_dump.py` 来自 `marble-ios/scripts/fdt_dump.py`，用于今后从 Mi 2S Android boot image 提取 Linux DTB 后输出 DTS-like 文本；目前还没有 Aries Linux DTB 输入。
- `tools/aries_device_inventory.sh` 是 Aries 专用重写，ADB 全程绑定 `433a63de`、确认 MI 2S/aries 后才采集，不运行 `su`、不重启、不读分区内容、不保存序列号。
- `tools/aries_bootimg.py` 按 aries 的 2 KiB page、`0x80200000` base 和 ramdisk offset 构造/检查旧式 Android boot image v0；它只验证容器布局，不证明 kernel payload 可执行。
- Marble 的 `mkpayload.py`、`mkadt.py`、`mkimage.sh` 和 boot/sweep 脚本没有复制；它们的 ARM64、SM7475、默认序列号和设备映射与 Aries 不符。

截至 v3 已读取设备属性、查询 fastboot 变量，并只读复制 boot 分区作为正对照；逐轮结果见 [docs/aries-ram-probe.md](docs/aries-ram-probe.md)、[docs/aries-xnu-entry-probe.md](docs/aries-xnu-entry-probe.md) 和 [docs/aries-xnu-mmu-probe.md](docs/aries-xnu-mmu-probe.md)。没有执行 flash 或 erase。RAM 启动的 Android 会按正常行为挂载并写自己的文件系统。曾有一次未带 `-s` 的 fastboot 查询/重启，当时列表只有一台 fastboot 设备；之后所有设备操作都显式核对并绑定 `433a63de`。

## 当前状态

当前 **P2 已在真机验证到 `0x800d63e2` 屏幕检查点**。Console v1 到达 post-MMU 绘图阶段，v2 到达 guarded Thumb `arm_init` 入口；v3 第五行证明首个平台相关调用返回到 `0x800d61ae`，但之后审计发现其跳板错复现 `movt` 立即数，并在 APSR 恢复后运行改写 flags 的填充。V4 SHA-256 `e7c74375ebdb526a5a59dca7f64f20ba3fdf8979036c9b93605b68a23ce299ad` 两次都在 stock control 达 Android `sys.boot_completed=1` 后被 ABOOT 接受，并各自显示 `ARM STATE`，证明重复到达 `0x800d63e2` renderer，不证明 hook 续行到 `0x800d63ea`。两次随后用户均手动重启到 Android，最近 boot ID `204acb7e-402a-4c63-865f-cdc5acd1d4f4` 达 `sys.boot_completed=1`。目前无 panic 报告；固定屏幕不会报告 hook 后的运行状态。设备 RAM boot 累计约 29 次。下一步做整体 ARM-init/平台初始化静态审计，不逐调用添加屏幕停点。详见 [docs/aries-xnu-console.md](docs/aries-xnu-console.md)。

本地对 iOS 10 kernelcache 入口完成了第一轮静态审计：`r0` 会被当作 boot-args 指针，`r1` 置零；地址空间重叠意味着引导代码必须先迁到经核实的安全内存区。布局与证据见 [docs/aries-kernel-entry.md](docs/aries-kernel-entry.md)。

当前 Android 内核的 `/proc/iomem` 已用一次性、用户授权的 `su` 只读采集。RAM-only relocated staging probe 在 `0x81600000` 改写 marker、链回原 Android 并完整启动；后续 v3 已验证 iOS A32 entry 和初始页表。详细内存图与结果边界见 [docs/aries-kernel-entry.md](docs/aries-kernel-entry.md)、[docs/aries-staging-probe.md](docs/aries-staging-probe.md) 和 entry probe 文档。

下一步先离线审计 `0x800d61b6–0x800d63e2` 的 CPU-data/TTBR 设置路径，并设计下一处有字节保护的可见检查点；v3 成功路径会继续留在 XNU，不会自动回 Android。当前候选 ADB 自报缺失；完整 `arm_init`、ADT、APQ8064 GIC/timer、存储、rootfs 和 iOS 用户态仍未验证。UART 候选仍有本机实装、触点、电平门槛，见 [docs/aries-uart-notes.md](docs/aries-uart-notes.md)。静态 call-path 与边界见 [docs/aries-p15-audit.md](docs/aries-p15-audit.md)。
