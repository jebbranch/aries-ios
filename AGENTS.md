# aries / iOS-on-Mi 2S —— 工作守则

> 新会话第一入口，先读本文件与 [README.md](README.md)。入口分工：
> - **现在在哪、下一步做什么** → [README.md「当前状态」](README.md#当前状态)
> - **逐轮执行记录**（镜像 SHA-256、boot ID、RAM boot 计数、恢复核验；原 §5 已迁出）→ [docs/chronology.md](docs/chronology.md)
> - **专题证据链与判据边界** → [README.md「目录」](README.md#目录)；本文件 §5 每行也带对应专题链接
> - **本文件**只留操作守则、踩坑与结论级事实，不再堆历史记录。

## 判断纪律（独立判断，禁止附和）

用户的反驳、施压或重复追问不是证据。遇到“你不对 / 再想想 / 你是不是错了”时：

1. **先复核再改口**：重查代码、日志、命令输出、文档或直接复测；不得因为用户语气或追问次数就改变结论。
2. **禁止无依据附和**：不得说“你说得对”“确实是我错了”“完全同意”之类的话，除非刚查到能推翻原结论的证据。
3. **三种结果都要讲清**：
   - 复核后自己错了：指出是哪条证据/哪次复测推翻的，给出修正结论；
   - 复核后自己没错：直说原结论和依据，不顺着用户改口；
   - 仍无法判断：明说“目前不能确认”，给出还缺什么证据、怎么验证。
4. **禁止顺从式开场**：回复不要以“你说得对”开头；先写查到的证据或打算怎么核。
5. **区分理解与同意**：可以复述用户意图确认理解，但不同意时直接指出问题、代价或反例；方案有错就直说。
6. **已有证据优先**：已被日志、测试或文档验证过的事实，不因口头质疑推翻；要推翻必须拿出新证据。

## 0. 这是什么

评估并尝试为 **Xiaomi Mi 2S（`aries` / MSM8960 / APQ8064 / Krait ARMv7）** 移植 iOS 10 时代的系统环境。主路线是 **iPhone 5（`iPhone5,1`）iOS 10.3.4（`14G61`）kernelcache/rootfs + Mi 2S 专用 shim/内核补丁**，参考 `m0xnu` 的 kernelcache 适配方法；`darwin-on-arm/xnu` 与 `xnu-hd2` 只作 ARM/Qualcomm 源码参考。

当前处于 **P2 早期启动**。Mi 2S 已执行 iOS 10.3.4 A32 入口、初始页表和受限 post-MMU 路径，dgt1 与 vm1 真机验收通过。AI1 已沿受限 CPU0 的 `arm_init` 尾段和 `machine_startup` 进入 `kernel_bootstrap`，到达 `8003CD14` 的 `vm_mem_bootstrap` 标签调用前。plg1 与 SL1 分别验证固定 panic 文本和独立版本串显示。MB3 动态运行时分桶检查器已完成离线验收与候选冻结（`f6f1561d…52d5`），尚未上机；旧 MB2 真机仍停在首次队列拒绝。后续 VM 内存启动、正常滚屏、硬件时钟 IRQ、调度、完整 Aries ADT、驱动与用户态仍未真机验收。

## 0.5 内核是 Apple 的，板级是 Qualcomm 的 —— 不要用 Android / macOS 的思维

内核目标是 Apple 的 iOS kernelcache，板级参考却是 Android/Linux 3.4 board files；两边的启动约定、设备描述、特权寄存器模型完全不同。用 Android 或桌面 Linux 的先验去推断会走弯路：

| 想法（惯性思维） | aries 的事实 |
|---|---|
| “ARMv7s kernelcache 只能在 A6/Swift 上跑，Krait 一定不行” | Krait 报告 `idiva`/`idivt`/NEON/VFPv4；`SDIV` 探针在两个 target 下一致。subtype 首先是 loader/ABI 选择问题，不是指令集拒绝；真正的风险在 `p15 c15` 等 Apple S5L8950X 启动访问，要逐条审计 |
| “`fastboot boot` 能用 = bootloader 已解锁，可以顺手刷分区” | ABOOT 只证明接受标准 v0 RAM 镜像；`unlocked`/`secure` 变量为空，任何写入仍禁止 |
| “Android 内核有 DTS，照抄就行” | 该 3.4 内核走 board files + ATAG 派生的 memory bank，不是 Mi 2S DTS；`0x80000000` 共享映射不是完整 DRAM 图，常量只是参考 |
| “Android 内核能起来，iOS 用户态就差不多能跑” | AI1 已在 CPU0 进入 `kernel_bootstrap` 前段，仍需验证后续内存管理、真实 IRQ 与调度、驱动、rootfs 和用户态 |
| “XNU 开源的，拿 `xnu-4903` 编一个就行” | `xnu-3789` / `xnu-3248` 公开树没有 ARM；`xnu-4903` 的 `ARMA7` 路径选 ARMv7k/WatchOS 且无 aries/Krait 配置，只能当代码参考 |
| “同主机 fastboot 只有一台设备，不带 `-s` 也行” | 主机上出现过另一台 `marble`，并且曾有一次未带 `-s` 的查询/重启。ADB 必须显式绑定经核验的目标 serial（占位 serial 例外见 §1）；fastboot 固定 `433a63de` 并核对 product |

**规矩**：任何“某块代码/某个地址/某个机制应该能用”的结论，先用同版本事实核对——本地 IPSW/kernelcache 审计、`adb`/`fastboot` 设备属性、公开板级源码逐条比对；核对不了就明说未验证。

## 1. 设备红线（不可协商）

- **所有 ADB 命令必须显式绑定目标 serial，默认 `-s 433a63de`**；禁止裸 `adb`。网络 ADB `192.168.1.11:5555` 不稳定，若转回网络 ADB 先核实硬件身份仍是 `433a63de`。
- **已知占位 serial `0123456789ABCDEF` 也允许使用（用户明确授权）**：无需仅因占位值要求拔插 USB。先显式 `adb -s 0123456789ABCDEF` 做最小只读身份核验，确认 `ro.product.device=aries`、`ro.board.platform=msm8960`、model 为 `MI 2S`，且 `ro.boot.serialno` 或 `/proc/cmdline` 的 `androidboot.serialno` 为 `433a63de`；同时记录当前枚举的 transport serial、`ro.serialno` 与硬件 serial。全部相符后，本次连接可继续显式绑定该占位 serial 执行已授权的 ADB 操作（含普通只读采集、`reboot bootloader`）。断连/重新枚举后重新核验；身份缺项、冲突或多个同名 transport 无法区分时停手，不按设备数量猜身份。此例外不扩大提权/写入权限；fastboot 仍只用 `-s 433a63de` 并核 product=`MSM8960`。
- **所有 fastboot 命令必须显式 `-s 433a63de`**，且进 fastboot 后先 `fastboot -s 433a63de getvar product` 必须返回 `MSM8960`。禁止裸 `fastboot`。只读查询走 `tools/fastboot-aries-getvar.sh <var>`（白名单变量，内置 serial/product 校验）。
- **只允许 RAM-only 启动**：`fastboot -s 433a63de boot <img>`。禁止 `fastboot flash` / `erase` / `format` / `set_active` / `oem` 等写命令；禁止 `dd`、改系统分区或任何对 `boot`、`recovery`、`aboot`、`sbl*`、`persist`、`modemst*`、`efs`、`userdata` 的写入。默认不提权；只有用户当轮明确许可时，才可用精确绑定 serial 的 `adb -s 433a63de shell "su -c '<read-only command>'"` 做该次只读采集。不得以 `adb root` 替代，也不得授予持久 adbd root。
- **只读复制**现有 boot 分区做对照可以；复制出的分区镜像只放 `out/`（已 gitignore），不得提交仓库或上传公共 artifact。
- 每次开机前先确认恢复路径：按键进 fastboot（Vol Down + Power）/ recovery（Vol Up + Power），必要时扣电池；死机先长按电源，不反复盲试。
- **一次开机一个会话**（one-device-one-session）；不要在子智能体里抢设备。
- RAM 启动的 Android 会按正常行为挂载并写入它的文件系统；测试前后知道这一点，重要数据自行备份。
- 每轮设备操作前必须完成本地验证：单测、`py_compile`/`bash -n`、交叉编译检查、镜像 inspect、判据已写进仓库。
- 仓库不含 Apple / Qualcomm / Xiaomi 的二进制固件、IPSW、kernelcache、rootfs（`.gitignore` 已覆盖 `firmware/`、`third_party/`、`out/`）；只允许在文档里记录校验和与审计元数据。
- 只做研究用途；不把项目包装成可日常使用的产品，不提供刷机教程。

## 1.5 提交纪律

- **一步一 commit**：每个完整工作步骤做完就提交，**无论成败**；设备测试轮次按下一条合并提交。失败的探测、被否掉的假设同样提交（写清“试了什么、结论是什么”），有重大成果时再问用户是否 push，不要自作主张 push。
- **同轮 stock 与实机结果一起 commit**：stock 正对照和对应候选的实机运行结果视为一个完整步骤，统一更新文档并合为一次提交，不得 stock 单独一次、候选实机结果再一次。stock 完成后先将证据保存到 `out/`，待候选实机结果可判读后一起提交；若候选因故无法执行，收尾时将 stock 结果与阻塞原因一并提交。
- **重大进展同步文档**：每轮结论完成时，同一轮更新 `README.md` 当前状态、`docs/chronology.md`（镜像 SHA、boot ID、轮次计数、恢复核验）和对应 probe 文档的判据/结论边界；不得只新增一份文档而让旧入口继续写相反事实。`AGENTS.md` 只留结论与操作约束，不堆逐轮记录。
- 提交信息写**结论**而不是动作（例：“boot: ABOOT accepts stock v0 repack, Android reaches boot_completed” 优于 “update probe”）。
- 取得重大成果后先问用户是否 push，不要自作主张推送；日常小步提交留在本地即可。
- 文档与结论写进仓库 `docs/`，不要只留在对话里。
- 提交前 `git add` 后用 `git diff --cached --numstat` 核对暂存内容；确保没有 `out/`、`firmware/`、`third_party/`、`__pycache__` 或设备私有数据混入。

## 2. 构建 → 验证 → 开机

```bash
cd ~/Desktop/aries-ios

# 本地 preflight（与 CI 同款）
python3 -m unittest discover -s tests -v
python3 -m py_compile tools/*.py
bash -n tools/fastboot-aries-getvar.sh tools/aries_device_inventory.sh
xcrun clang -target armv7-apple-ios10 -mcpu=krait \
  -ffreestanding -fno-stack-protector -fno-builtin \
  -c tests/armv7_probe.c -o /tmp/aries-armv7-probe.o

# 离线审计 / 打包 / 探针（示例）
python3 tools/audit_arm_kernelcache.py firmware/extracted/kernelcache.iphone5.macho
python3 tools/aries_bootimg.py inspect out/boot-probe/aries-a32-chain-v1.img
python3 tools/aries_chainprobe.py out/boot-probe/installed-android-boot.img -o <out.img>
python3 tools/build_kernel_entry_probe.py out/boot-probe/installed-android-boot.img firmware/extracted/kernelcache.iphone5.macho -o out/boot-probe/aries-xnu-tables-v1.img
python3 tools/build_kernel_mmu_probe.py out/boot-probe/installed-android-boot.img firmware/extracted/kernelcache.iphone5.macho -o out/boot-probe/aries-xnu-mmu-v1.img
python3 tools/build_kernel_mmu_probe.py out/boot-probe/installed-android-boot.img firmware/extracted/kernelcache.iphone5.macho --screen-profile out/display-research/aboot-command-profile.json --xnu-console --arm-init-progress -o out/boot-probe/aries-xnu-console-v3.img

# 真机（必须显式 -s，并先核对 product=MSM8960）
bash tools/aries_device_inventory.sh               # ADB 只读采集
fastboot -s 433a63de getvar product
fastboot -s 433a63de boot <out.img>
```

1. **离线优先**：打包、探针、审计先在主机上跑通并留日志/摘要。交叉编译只证 ABI/语法，不证明真机可执行。
2. **产物逐字节核**，不是只看“构建成功”：
   - `aries_bootimg.py inspect` 核对 page size 2048、base `0x80200000`、kernel `0x80208000`、ramdisk `0x82200000`、tags `0x80200100`、ID；
   - sha256 与原镜像比对；原 kernel 段、ramdisk 段和 section padding 必须逐字节保留；
   - 对 cmdline 做字面 grep，确认 marker 存在且原有参数未丢（`aries.ram_probe=a32-chain-v1`）。
3. **开机前核对设备身份**：默认 transport 下 `ro.product.device=aries`、`ro.serialno=433a63de`；占位 transport 按 §1 的硬件身份例外逐项核验，不把 transport serial 当硬件 serial。fastboot `product` 含 `MSM8960` 且仍绑定 `433a63de`。身份不匹配立即停手。
4. **判据先写进仓库**，开机后不改判据；一个语义变量一轮，阳性对照（stock repack）必须同轮跑。
5. **一轮只动一个轴**：链式探针和正对照是两次独立 RAM boot，不混在同一镜像里猜结论。
6. **结果证据**：`fastboot boot` 返回 `OKAY` 只表示 ABOOT 接受镜像并开始执行。还要核对设备端自报：`/proc/cmdline` 含 marker、`getprop sys.boot_completed=1`、内核版本、`ro.boot.boot_id` / serial 前后一致。**没有 ADB 枚举不算成功，也不单独算入口成功证据**。
7. 每次 RAM boot 后把镜像 sha256、命令、结果写进 `docs/`（先落 `out/` 日志，再收敛到 `docs/chronology.md` 与对应 probe 文档）。

## 3. 补丁与适配纪律

- kernelcache 补丁、shim、探针必须**可重放**：脚本放 `tools/`，输入是固定 sha256 的原版 iPhone 5 IPSW/kernelcache；输出确定性、可复现。
- 改代码前先 commit 基线；生成 diff 用 `git diff <基线 rev> -- <file>`，**不是**裸 `git diff`。
- ARM 汇编/C 改动先做语法与反汇编检查：`xcrun clang -fsyntax-only`、`xcrun llvm-objdump -d`；确认无意外指令、无 relocation、无未预期栈/MMIO 访问（chainprobe 的 4 KiB 前缀只允许 8 条 `MOV r0,r0` + 1 条 `B`，分支字 `0xea0003f6`）。
- 每个探针/补丁自带唯一 marker；marker 写**整条字符串**；改 marker 同步更新脚本、文档和 CI。
- 改 printf/日志字面量后，在同一提交里更新相关文档与检查脚本。
- 不照搬参考项目（`m0xnu`、`ios-sweet`、`xnu-hd2`、`marble-ios`）的地址、时钟、中断、序列或刷机命令；每条寄存器/偏移独立复核并记录来源。`m0xnu` 的刷机命令绝对不能在 Mi 2S 上用。
- 改了 kernelcache 相关逻辑后重跑 `tools/audit_arm_kernelcache.py` 和 `tests/`。
- `git add` 不许把 `head` 当路径参数（SIGPIPE 会吞掉 add）；用 `git diff --cached --numstat` 核对实际暂存内容。

## 4. 仪器与日志的坑

- **仪器必须能自证失败**：只在已被证明会执行的路径上打印，否则标注「非判据」。
- `/proc/cmdline` 里的 marker 是 boot header 带进去的**输入标记**，不是探针执行后写出的输出；它不能证明探针指令实际执行、寄存器被改或时序被观测（见 [docs/aries-ram-probe.md](docs/aries-ram-probe.md)）。
- 阳性对照要在同一轮里被证明会出数；聚合数按轮次/进程/pid 拆开。
- 尺寸/长度/hash 匹配不是行为证据；boot image 能打包不等于 kernel 能跑。
- 没有串口、ADB 不枚举，都不算入口成功；需要设备端自报（boot_id、cmdline、内核版本、serial 等）。
- **一次只动一个轴**：两个解释都能拟合一个结果时，先设计能区分的实验。
- `fastboot boot` 后设备回到 Android/恢复模式正常，不等于探针失败（RAM-only 本就不落盘）；但也不能据此声称 iOS 侧成功。
- 旧轮日志必须与本轮镜像的 sha256 / boot_id 配对，别把上一轮结果当本轮证据。
- 静态扫描计数（如 384 `UDIV`/45 `SDIV`）是 triage 结果：符号边界由相邻符号推断，可能混入字面量数据，不是完整正确性证明。

## 5. 已验证事实 / 不要重走

> 逐轮记录（镜像 SHA-256、boot ID、RAM boot 计数、恢复核验）见 [docs/chronology.md](docs/chronology.md)；这里只留结论与不可再踩的边界。

- **设备**：`aries` / `msm8960` / `MI 2S`；Android 7.1.2（SDK 25，fingerprint 中 `6.0.1/MMB29M` 是 ROM 基线字段），`armv7l`，Linux `3.4.113`，ARMv7-A（`idiva`/`idivt`/NEON/VFPv4），4 核约 1.97 GiB 可见内存；serial 全为 `433a63de`；USB VID `18d1`/PID `4ee7`；`sys.usb.config=adb` 无 MTP；recovery 为 Omni Aries / Android 5.1.1；fastboot product `MSM8960`。详见 [README.md](README.md)。
- **固件**：iPhone 5,1 iOS 10.3.4 `14G61` IPSW（SHA-256 `31b4e67c…108695`）；kernelcache 为 IMG3 `ATAD` + `complzss`，Mach-O 20,566,016 字节，ARMv7s，入口 `0x80007084`，DeviceTree `N41AP`；`p15 c15` 启动访问集中在 `0x80007378`。详见 [docs/iphone5-kernelcache.md](docs/iphone5-kernelcache.md)。
- **内核基线**：公开 `xnu-3789` / `xnu-3248` 无 ARM；`xnu-4903` 仅作 ARM32 参考（`ARMA7` 走 ARMv7k/WatchOS，无 aries 配置）。详见 [docs/kernel-baseline.md](docs/kernel-baseline.md)。
- **启动链（已达边界）**：入口 v3 执行 A32 入口与初始页表写入，比较/写出高向量 PTE 后以 `aries.xnu=pt1` 返回 Android；MMU v3 通过 post-MMU 五项描述符检查后以 `aries.xnu=mm1` 返回 `sys.boot_completed=1`。**不**验证被跳过的 cache/c15、Thumb `arm_init`、ADT 或正常 XNU 初始化。**从未执行 flash 或 erase**。见 [docs/aries-xnu-mmu-probe.md](docs/aries-xnu-mmu-probe.md)。
- **板级地址**：GIC `0x02000000` / `0x02002000`、MSM timer `0x0200A000`、TMR0 `0x0208A000`；DGT 6.75 MHz / GPT 32,768 Hz；SDCC1 eMMC、SDCC3 外置卡。来自第三方 board files，**用前独立复核**。见 [docs/aries-hardware.md](docs/aries-hardware.md)。
- **UART**：Mi-Two 原理图的 APQ8064 GPIO82/83 `DEBUG_UART` 经 U708 到耳机座，公开参考对应 GSBI7 / `ttyHSL0`（GPIO62 HIGH→UART / LOW→HS）；独立 `UART_RX/TX` 属 MDM9215M 基带网，图中串联位标 NM，不得按已装导通。**尚未匹配本机 PCB、触点、电平或 ABOOT 交接**，不能据此接线或写 GPIO/MMIO。见 [docs/aries-uart-notes.md](docs/aries-uart-notes.md)。
- **显示与时钟前置事实**：面板为 `mipi dsi cmd panel`（32 bpp / stride 2944，命令屏需刷新触发）；installed Linux 未启用 `CONFIG_ARM_ARCH_TIMER`，ABOOT 跳入 kernel 前关闭并清理 DGT；这些 Linux 事实不证明 ABOOT handoff。见 [docs/aries-display-handoff.md](docs/aries-display-handoff.md)、[docs/aries-timer-handoff.md](docs/aries-timer-handoff.md)。
- **ABOOT 显示与 console**：ABOOT 的 `0x89100000` / 720×1280 RGB888 路径在 stock 对照中真机显示并经用户确认。console v1–v4 均真机出画；v4 到达 `0x800d63e2` 后无输出、无 panic，画面在续行前生成，不证明续行。见 [docs/aries-aboot-display.md](docs/aries-aboot-display.md)、[docs/aries-xnu-console.md](docs/aries-xnu-console.md)。
- **异常自报与 timebase**：und2 / und3 分别通过六行 / 九行冻结自测；无注入 exc2 / exc3 走真实路径捕获同一 PANIC（PC `80026D80` / caller LR `800DE88B` / CPSR `800000B3`），exc3 显示原始 `R0/R1/R2=80399293/0/1`，确认真实 timebase 实参为 `0/1`（`0x800de7d0` helper 的 invalid constant 分支）。und1 因 FIQ mask 差 `0x40` 未通过原判据。详见 [docs/aries-xnu-exception.md](docs/aries-xnu-exception.md)、[docs/aries-xnu-timebase.md](docs/aries-xnu-timebase.md)。
- **真实panic屏幕文本**：`aries.xnu_log=plg1` 真机完整通过原PANIC九行和下方三行冻结判据，显示原format/捕获0与1实参经原XNU formatter产生的 `"rtclock timebase_callback: invalid constant 0 / 1"` 及formatter返回标签；用户手动恢复Android已核验。只证明该固定诊断路径，不证明完整printf/kprintf、正常启动滚屏、完整arm_init或IRQ；照片不直接读取STATE内部计数。不得泛化解码任意panic varargs，原SP已在capture切栈时丢失。见 [plg1专题](docs/aries-xnu-panic-log.md)。
- **离线审计结论**：零 DeviceTree 模型复现「`PE_init_platform` 返回但 timebase 分子为零 → `0/1` panic」；`arm_init` bounded CFG 列出六处直接 panic 条件（不进入 callees、不排除完整启动失败）。合成频率通过校验不证明真实计时源，不能据此写 MMIO。见 [docs/aries-xnu-boot-inputs.md](docs/aries-xnu-boot-inputs.md)。
- **架构计数器只读能力**：`aries.xnu_timer=cnt1` 九行真机完成判据通过（主动 UDF PC/LR `840003C0/840003C4`，PRE=CPSR=`60000193`）；CNTFRQ 原始值 `FF75AD8F`，两次 CNTPCT 模差为零。只证明本次读取指令到达主动报告点，未证明计数变化、真实频率、架构时钟或中断可用；两份原始样本未保存。不得直接把该原始值或软件 fallback 写成 Hz。见 [docs/aries-xnu-timebase.md](docs/aries-xnu-timebase.md)。
- **受限 DGT clock provider**：`aries.xnu_timer=dgt1` 真机通过上机前冻结的完整功能判据，证明 local 配置/读回、global COUNT 变化、private u64 / raw×4 单位、CPUData clockread、原 timebase helper 返回与微秒消费者闭环。只覆盖 CPU0 的早期窗口，未校准独立频率，未验证长期单调性、FIQ、中断/decrementer、SMP 或休眠；后续不能直接放行原 CNTV enable 路径。见 [docs/aries-xnu-dgt-provider.md](docs/aries-xnu-dgt-provider.md)。
- **固定空输入早期 VM**：`aries.xnu_vm=vm1` 真机 21 行通过，证明原 parser/内联 VM 路径到 `800D8710`，双追加页 ROX、active table、内存/allocator 边界、显示/计时/高向量映射和 CPUData clockread 均通过运行时检查。仍停在后续 clock 函数重装/CNTV enable 之前，不证明完整 `arm_init`。见 [docs/aries-xnu-vm-bootstrap.md](docs/aries-xnu-vm-bootstrap.md)。
- **主动原 printf 候选**：`aries.xnu_log=prl1` 仅在主机联合重放通过原 VM→适配层主动 `_printf(_version)`→实际 screen callback/原 gate=0 OS-log→终止报告；27 项正向及两项禁用负向通过。来源标签和正文/报告分离，正文 103 字节、自动换行1、logger刷新2、scroll0；不代表自然启动日志或完整 `arm_init`；后续真机未通过、controller全零，手动恢复已核验。见 [docs/aries-xnu-printf-log.md](docs/aries-xnu-printf-log.md)。
- **未验证（不要当已完成）**：Krait 上未走路径的 cache-maintenance 安全性、非空 boot-argument parser、Aries ADT、APQ8064 GIC/decrementer/时钟中断、驱动、rootfs 与用户态；`mm1` 仅证绕过 cache/c15 后通过五项检查并返回；`virtBase=0x80000000`/`physBase=0x80200000` 覆盖物理 PC 恒等项已否定；纯 HANG 无独立 watchdog。见 [docs/aries-p15-audit.md](docs/aries-p15-audit.md)、[docs/aries-xnu-entry-probe.md](docs/aries-xnu-entry-probe.md)。
- **正常日志接入边界**：固定14G61的printf/vprintf选择callback=`8003111D`，不由plg1显式选用的conslog=`80031161`自动覆盖；kprintf另走PE_kputc。vm1固定合成重放的五个具名日志入口与PA别名均未命中，只限定该模型路径，不能推断真机或后续无日志。原gate=0、原console+OS-log的103字节literal已联合主机返回；仅覆盖IRQ屏蔽且synthetic LR在映像外的调用，映像内caller仍在未审编码区前停止。console后端ready=0，不能把msgbuf写入当屏幕输出。见[正常日志审计](docs/aries-xnu-natural-log.md)。

- **fiq1独立自测边界**：`aries.xnu_fiq=fiq1` 主动切FIQ mode、显式写SPSR/LR并跳真实高向量，采用独占64B record/32B行缓冲/64B绘图栈；真机17行已全字段/关系通过，用户手动恢复已核验；只覆盖本次早期post-MMU窗口。合成入口不证明硬件FIQ投递、首次事件、嵌套、异步安全或printf可放行，原F guard保持。见 [fiq1专题](docs/aries-xnu-fiq-selftest.md)。
- **F0最小窗口离线边界**：原prl3镜像的813F57D0到813F57F4（不含）有32条动态指令、25次精确caller-stack写，未执行printf或CP15访问。其API快照另接独立host1，不是联合向量/MMU或硬件FIQ；API CPSR部分含ITSTATE而原MRS不含，必须分别保留。普通cookie既不保证首次事件也不保证新鲜性，F guard保持。见 [窗口专题](docs/aries-xnu-fiq-window.md)。
- **fw1有界窗口边界**：复用813F8000/9000、镜像自带零gate与arm/disarm，原F guard保持且F1明确stage5返回；F0 active区共41个动态边界。最终像同实例F0/F1/合成raw及逐边界捕获检查通过，真机23行RETURN全字段/关系及用户手动恢复核验通过；RETURN不证明没有硬件FIQ，RAW不证明硬件投递或首次事件，普通latch/读回/cookie不能替代固定代码与精确写集。见 [fw1专题](docs/aries-xnu-fiq-window-device.md)。

- **后续离线边界**：原 `800D8714 cpu_machine_idle_init` 的低向量映射/复制与当前prefix/bootargs冲突；原 `800D8786` 后空ADT缺64字节EntropyData而panic。irq1省略idle/sleep/SMP reset-vector setup、替换CNTV并在8786前验收原callback/deadline/IRQ，不得称完整arm_init；主机模拟IRQ不证明真机投递。见 [docs/aries-xnu-board-clock.md](docs/aries-xnu-board-clock.md)。
- **irq1 真机边界**：`IRQ1=4/STATE=0` 为 GIC setup 读回 guard 失败，实际 deadline/IRQ 尚未验证；零 `PRIOR/CONFIG` 仍有 enable-bank 隔离、SGI priority 和 IRQ17 priority 整字读零三类分支。不要从 `GROUP=0` 或 control=1 猜安全视图，不要把尚未采样的 callback 零字段当作指针安装失败；先补失败地址/实际读回证据。见 [docs/aries-xnu-board-clock.md](docs/aries-xnu-board-clock.md)。
- **irq2 精确失败现场**：五字段自洽，停止于 `813F7138` 的第四个 SGI priority word guard：`0200040C` 读回 `0000F0F0`，预期 `F0F0F0F0`。本轮已通过 enable-bank 隔离及前三个 SGI word；未进入 IRQ17 priority/config/PMR 或真实 deadline/IRQ。小端字节对应 SGI12/13=`F0`、14/15=`00`，但不证明安全分类、永久不可写或中断实际优先级；不能倒填为 irq1 的精确失败现场，不据此放宽 guard。见 [irq2专题](docs/aries-xnu-board-clock-irq2.md)。

- **irq3 写前/写后边界**：第四SGI priority word写前 `0000A0A0`、写后 `0000F0F0`，在原guard移动后的 `813F7140` 失败；SGI12/13可见字节A0→F0，14/15两次均00。初始ENAB=`00023FFF`、PEND=`80040000`，此前各bank ACTIVE采样0，时间均不同。仍不能证明RAZ/WI、安全分类、永久不可写或可放行；真实deadline/IRQ未测试，原guard保持。见 [irq3专题](docs/aries-xnu-board-clock-irq3.md)。

- **prl1 真机边界**：VM1=0/VMSTATE=8/PC=800D8710，但 controller 状态/MAGIC/计数全零、原version正文未显示，未通过冻结判据；入口CPSR/MPIDR未采样，不据历史F位差直接定因或放宽guard。用户手动恢复已核验。见 [prl1专题](docs/aries-xnu-printf-log.md)。

- **prl2 入口诊断边界**：E CPSR=60000193/MPIDR=FFFFFFFF/STAGE=2/E MAGIC=32474944，按冻结判读确认本轮controller首CPSR guard因F=0拒绝，MPIDR未读、printf未调用。VM报告仍0/8/800D8710，入口诊断完成但printf功能未通过；手动恢复已核验。不倒填prl1 raw现场，不据此推断SCR/NMFI、FIQ路由或安全性；先审查调用契约，不直接放宽guard。见[prl2专题](docs/aries-xnu-printf-entry.md)。

- **F前提与SCTLR采样边界**：原preempt helper的I=1快返回不测试F，但shim共享写与原FIQ链仍无完整异步契约，不能放宽guard。最终像最后SCTLR写是保留bit27的读改写，prl3真机26行自洽，既有84000520的post-MMU raw=30C5787D、cookie334C5443，本次所见NMFI bit27=0；入口仍60000193/stage2、printf未调用，手动恢复已核验。仅该较早读取，无新增CP访问，不由NMFI位推断SCR/F0原因/FIQ安全性或倒填历史现场。见[prl3专题](docs/aries-xnu-printf-sctlr.md)。
- **FIQ离线模型边界**：host1仅在独立主机fixture验证banked raw捕获、无栈及有限写集，未接builder/高向量，模拟地址不是设备分配。普通latch不能保证首次事件或SMP独占，完成cookie也不能代替全部字段与写集检查；合成重入拒绝不证明硬件FIQ投递/嵌套安全，不放宽printf F guard。见[host1专题](docs/aries-xnu-fiq-capture-model.md)。

- **rf1 前提采样边界**：真机 32 行 RETURN 与本次采样前提均通过，两者须分开判读。独立 F0 只读 controller 未调用 printf/INIT，旧 guard 保留。此模式 `813F8100` 已属于 terminal observer，callback 两字只核既有 patch，不证明后端可调用。屏幕 SP 是 arm 前采样，完整上下文恢复依赖固定路径与联合重放，不能当作返回后 live SP 的独立测量。见 [rf1专题](docs/aries-xnu-printf-readiness.md)。
- **日志与观察器不能直接共用布局**。旧日志 INIT 会清零整个 `[813FA000,813FB000)` 并写入 MAGIC，覆盖 rf1 的 gate 和采样区。保留 framebuffer 末页不能保护这两个区域。合并前须分别核对代码入口和可写数据的归属。见[离线对照](docs/aries-xnu-printf-readiness.md#日志后端与观察器的两处冲突)。

- **SL1 真机边界**。40 行报告及两行共 103 字节的原版本串显示和回读均通过，用户手动恢复 Android 已核验。观察器在 813F7000，日志在 813F8000，数据独占 813FB000。原 22 项检查通过才直接调用 INIT/PUTC/FLUSH。RETURN、采样成功、两行原版本正文及计数分别验收。DRAWS 是绘制次数，未调用原 printf、formatter 或 OS-log，不证明自然滚屏或真实 FIQ 投递。见 [SL1 专题](docs/aries-xnu-screen-sink.md)。

- **AI1 真机边界**。32 行报告全部通过，两层 LR、栈差 C0 和终点参数共同证明已到 8003CD14。保留原 800D8714 调用，使用 RW/XN 非活动副本、最小 chosen 输入和 DGT 检查。IRQ 屏蔽，AI1 本身未执行后续 VM 内存启动、decrementer 或调度；后续 MB1 部分进展见下一条。见 [AI1 判读](docs/aries-xnu-arm-init.md#真机照片判读)。
- **MB1 真机边界**。32 行照片为 ERROR=4F/STAGE=3/BAD SLOT=1/COMMIT=0，91 次映射返回与首次快照 91 项 PTE、边界和计数检查已通过，但首个页描述符的 +0 链接与预期 80435A74 不符，实际读值未保存。未完成首次队列，更未到 8003EDF2；后续零字段为未采样，不据此归因。仅主机通过两次完整页队列。候选已发送一次，禁止重发或复用输入。TTBCR.N=2 时 TTBR0 用 FFFFF000，TTBR1 用 FFFFC000；共用掩码会漏低表位 12、13，首版已否决。见 [MB1 判读](docs/aries-xnu-vm-mem-bootstrap.md#真机照片判读)。
- **MB1 两桶模型边界**。原 XNU 根据 cache geometry 生成 mask 并按 PPN 分桶，旧主机固定 CCSIDR 与检查器共用两桶前提。仅改变主机 selector2 的合成输入，64/128 桶的原始完整队列通过独立检查，但旧 guard 同样报 4F/3/slot1；1/4 桶报 50/3/slot1。真机未保存 geometry、mask 和失败 actual，不能据此归因、倒填或放宽 guard；新诊断优先读取原代码已有 globals，不凭主机值新增 CP15 访问。见 [离线反例](docs/aries-xnu-vm-mem-bootstrap.md#队列分桶输入的离线反例)。
- **MB2 真机诊断边界**。42 行完整，失败诊断 13 项冻结检查通过；globals 为 geometry=40/mask=3F/refill=100，首项实际 80435B74，旧两桶预期 80435A74；854A0&3F=20、80435A74+20×8=80435B74，定位本次首项拒绝为分桶检查前提不符。原 4F/3/slot1/COMMIT0 及失败终止保持；未验收全部 7,008 项，未到 8003EDF2，不倒填 MB1 raw 现场。三个 globals 不是原始 CCSIDR，不证明缓存一致性；用户手动恢复 Android 已核验，不是候选自行返回。详见 [MB2 照片判读](docs/aries-xnu-vm-mem-diagnostic.md#真机照片判读)。
- **动态队列离线边界**。独立 Python 检查器按页号/状态重建全部 free 图及活动哨兵，不跟随捕获指针；10 组合成 geometry 的原代码 A/B 快照通过。主机显式跳过旧 A 点观察器，在 B 点停止，不是设备 A32 实现。refill=4×桶数；仅本次固定六页消耗、未触发 reserve 限制的路径中总移除量为 max(8,4×桶数)，64 桶 B 点为 6752 free/250 held/6 used，不能沿用“末八页”或推广成通用公式。非空闲字段/分配来源未由 Python API 验收，真机仍停在 MB2 原拒绝。见 [离线专题](docs/aries-xnu-vm-page-queue.md)。
- **MB3 离线边界**。设备端动态 A32 检查器位于计时器页空洞 `813F6680..`，报告 43 行（新增 BATCH），42 字 STATE 与 `813FB800..` 暂存。按运行时 geometry 推导 max(8,4×COLORS) 批量，两次快照动态检查全部描述符状态、free 固定字、按 `(PPN+index)&MASK` 的 free 链接/桶头哨兵与计数；79/80 改为动态节点前驱/后继，84..89 为 geometry/字/状态/计数/哨兵，统一保存 CMP 地址与原始 ACTUAL/EXPECT/VA/SLOT，不重读失败地址、不跟随观测指针，保持原错误门与终止。空桶哨兵与 used 单独计数在固定计数下不可达，仅防御性保留；非空闲字段/分配来源不验收。27 组/1,363 项整像重放与真实汇编控制器通过，仅离线；候选 SHA `f6f1561d3e9b0d51e058f9422eb7d839d8fe92b8733164c9520c0378980f52d5`，只读 ADB 空列表未上机。见 [MB3 专题](docs/aries-xnu-vm-mem-dynamic.md)。
- **高向量与 lowGlo 共享物理页**。14G61 原 VM 在 800D816A/6E 向 800044B4/B8 写静态区地址和大小。AI1 在向量页留出 +480..4FF，异常路径跳过该区。主机重放须保持 FFFF0000、80004000、84004000 的共享关系。历史独立页模型不能证明 VM 后异常捕获仍可用。见 [AI1 专题](docs/aries-xnu-arm-init.md)。

## 6. 环境与工具

### 外部参考（先查再逆向）

- 板级/内核参考：[XKYMKXY/android_kernel_xiaomi_msm8960](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960)（Linux 3.4.113 + aries board files）、[LineageOS android_device_xiaomi_aries](https://github.com/LineageOS/android_device_xiaomi_aries)（`BoardConfig.mk` 参数）。先读源码再逆向，不靠记忆里的地址。
- 移植方法参考：[square3ang/m0xnu](https://github.com/square3ang/m0xnu)（kernelcache patch + shim 方法；刷机命令不可用）、[darwin-on-arm/xnu](https://github.com/darwin-on-arm/xnu)、[Garysss123/xnu-hd2](https://github.com/Garysss123/xnu-hd2)、[ios-sweet](https://github.com/dipa-studio/ios-sweet)（ARM64，仅思路）、[PortQuarry](https://github.com/atomsprout/portquarry)（解释器路线，不是原生刷机）。其他先例见 [docs/prior-ports.md](docs/prior-ports.md)。

### 本地与 CI

- Git 已迁 SHA-256（旧 SHA-1 备份、74 提交归档与映射见 [docs/git-sha256-migration.md](docs/git-sha256-migration.md)）；旧 SHA 用本机 `.git/commit-map-sha1-to-sha256.tsv` 查，不假设 40 位。
- 依赖 `capstone==5.0.7` / `unicorn==2.1.4`（`requirements-ci.txt`）+ Xcode `clang` / `llvm-objdump`（`-target armv7-apple-ios10 -mcpu=krait`）。除 ADB/fastboot 外不接触设备。
- 测试：`python3 -m unittest discover -s tests -v`；`bash -n`；`py_compile`；交叉编译见 §2。
- CI（`.github/workflows/ci.yml`）：push `main` / PR 白名单路径或 `workflow_dispatch` 触发；`macos-15` 上跑单测、ARMv7 交叉编译、语法检查及本地 kernelcache / 启动输入审计（无固件时跳过两项固件审计）。尚无完整 kernel build 步骤。CI 拉源码走 GitHub tarball API 快照；`Job is waiting for a hosted runner` = 尚未开始构建，先看日志，不要乱改代码；本地 preflight 全过再推。
- 工具（`tools/`）：`aries_bootimg.py`（v0 打包/检查）、`aries_chainprobe.py` / `aries_staging_probe.py`（A32 链式/搬迁探针）、`build_kernel_{entry,display,mmu}_probe.py`（入口/显示/post-MMU 镜像构建）、`patch_aries_kernelcache.py`（Krait 分支候选）、`flatten_iphone_kernelcache.py` / `extract_iphone_kernelcache.py` / `inspect_kernelcache.py` / `audit_arm_kernelcache.py`（kernelcache 提取/展平/审计）、`audit_xnu_boot_inputs.py` / `audit_xnu_clock_contract.py`（启动输入与 clock 契约离线审计）、`audit_aries_aboot_display.py` / `extract_aries_linux.py`（显示 / installed Linux 静态审计）、`aries_device_inventory.sh` / `fastboot-aries-getvar.sh`（设备只读脚本）、`adt.py` / `fdt_dump.py`（来自 marble）。`vm_mem_dynamic.py` 为 MB3 动态契约/模板/变体（审计/构建器 `--vm-mem-dynamic`）。各探针真机结果见 [docs/chronology.md](docs/chronology.md)。

## 7. 目录与产物

```text
README.md               项目总览、设备事实、路线与里程碑
AGENTS.md               本文件：工作守则、踩坑、结论级已验证事实
.github/workflows/ci.yml CI：单测、ARMv7 探针编译、脚本检查、可选 kernelcache 审计
docs/
  chronology.md         逐轮执行记录（镜像 SHA、boot ID、RAM boot 计数、恢复核验）
  aries-hardware.md     Mi 2S / MSM8960 板级参考与移植限制
  aries-p15-audit.md    全内核 ARM/Thumb p15 普查与路径分类
  aries-uart-notes.md   Mi-Two 原理图 / GSBI7 / 耳机 UART 候选与验证限制
  aries-aboot-display.md       同 ABOOT 静态审计与 stock 显示对照
  aries-display-probe.md       机身显示探针与未验证的 framebuffer 门
  aries-display-handoff.md     installed Linux 提取、命令屏证据与 ABOOT 刷新门
  aries-timer-handoff.md       同机 timer 与 ABOOT 交接审计
  aries-xnu-console.md         post-MMU console v1-v4 检查点与边界
  aries-xnu-boot-inputs.md     固定启动输入重放与六处直接 panic 条件
  aries-xnu-timebase.md        timebase 频率契约与 Aries 计时源边界
  aries-xnu-exception.md       异常自报、冻结判据与真实 panic 证据
  aries-ram-probe.md           RAM 正对照与 A32 链式探针
  aries-staging-probe.md       relocated staging 探针
  aries-kernel-entry.md        iPhone 5 kernel 入口/布局静态审计
  aries-xnu-entry-probe.md     iOS 入口与初始页表检查点
  aries-xnu-mmu-probe.md       post-MMU 检查点 v1-v3 证据与边界
  iphone5-kernelcache.md       iPhone 5 iOS 10.3.4 kernelcache 静态审计
  kernel-baseline.md           XNU 源码基线与 ARMv7k 限制
  prior-ports.md               参考移植案例与路线依据
  display-notes.md             Aries 与 Marble 显示路径对比
  git-sha256-migration.md      Git SHA-256 迁移记录
tools/                  离线审计、打包、探针、设备只读脚本
tests/                  单测与 ARMv7 最小 C 探针
shim/                   RAM-only chain/staging/kernelcache/MMU/exception 与显示诊断汇编
firmware/               本地 IPSW 与解包产物（gitignored）
third_party/            本地 XNU 快照（gitignored）
out/                    本地 boot 分区副本、探针镜像与日志（gitignored）
requirements-ci.txt     CI/审计依赖（capstone==5.0.7）
```
