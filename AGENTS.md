# aries / iOS-on-Mi 2S —— 工作守则

> 新会话第一入口：先读本文件与 [README.md](README.md)；当前状态见 README「当前状态」与 [docs/aries-ram-probe.md](docs/aries-ram-probe.md)。
> 本文件只留操作守则、踩坑清单与已验证事实；逐轮细节写进 `docs/`，不要把结论只留在对话里。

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

评估并尝试为 **Xiaomi Mi 2S（`aries` / MSM8960 / APQ8064 / Krait ARMv7）** 移植 iOS 10 时代的系统环境。主路线是 **iPhone 5（`iPhone5,1`）iOS 10.3.4（`14G61`）kernelcache/rootfs + Mi 2S 专用 shim/内核补丁**，参考 `m0xnu` 的 kernelcache 适配思路；`darwin-on-arm/xnu` 与 `xnu-hd2` 只作 ARM/Qualcomm 源码参考。

启动链路已用 RAM-only carrier 进入 iOS 10.3.4 A32 kernelcache、通过初始页表/高向量 PTE 检查并验证 `mm1` 后返回 stock Android；26,099,712-byte kernel section 已在该 carrier 上实际运行。Console v3 第五行到 `0x800d61ae`，v4 第六行到 `0x800d63e2`；这两处都在各自跳板恢复原指令之前。这两轮画面不证明续行。后续 und2 六行自测已通过；无注入 exc2 捕获 timebase constant 校验失败的真实 panic，证明其沿用的 hook 已续行并进入 `0x800de7d0` helper；helper 返回、完整 `arm_init`、Aries ADT、驱动和用户态仍未验证。全程不写任何分区。

## 0.5 内核是 Apple 的，板级是 Qualcomm 的 —— 不要用 Android / macOS 的思维

内核目标是 Apple 的 iOS kernelcache，板级参考却是 Android/Linux 3.4 board files；两边的启动约定、设备描述、特权寄存器模型完全不同。用 Android 或桌面 Linux 的先验去推断会走弯路：

| 想法（惯性思维） | aries 的事实 |
|---|---|
| “ARMv7s kernelcache 只能在 A6/Swift 上跑，Krait 一定不行” | Krait 报告 `idiva`/`idivt`/NEON/VFPv4；`SDIV` 探针在两个 target 下一致。subtype 首先是 loader/ABI 选择问题，不是指令集拒绝；真正的风险在 `p15 c15` 等 Apple S5L8950X 启动访问，要逐条审计 |
| “`fastboot boot` 能用 = bootloader 已解锁，可以顺手刷分区” | ABOOT 只证明接受标准 v0 RAM 镜像；`unlocked`/`secure` 变量为空，任何写入仍禁止 |
| “Android 内核有 DTS，照抄就行” | 该 3.4 内核走 board files + ATAG 派生的 memory bank，不是 Mi 2S DTS；`0x80000000` 共享映射不是完整 DRAM 图，常量只是参考 |
| “Android 内核能起来，iOS 用户态就差不多能跑” | 已验证 kernelcache A32 入口、初始页表和受限 post-MMU `mm1`；console v3 到达首个平台调用返回点；真实 cache/c15、后续 Thumb `arm_init`、板级初始化、驱动、rootfs 与 userland 仍未验证 |
| “XNU 开源的，拿 `xnu-4903` 编一个就行” | `xnu-3789` / `xnu-3248` 公开树没有 ARM；`xnu-4903` 的 `ARMA7` 路径选 ARMv7k/WatchOS 且无 aries/Krait 配置，只能当代码参考 |
| “同主机 fastboot 只有一台设备，不带 `-s` 也行” | 主机上出现过另一台 `marble`，并且曾有一次未带 `-s` 的查询/重启。所有 ADB/fastboot 命令必须显式绑定 `433a63de` 并核对 product |

**规矩**：任何“某块代码/某个地址/某个机制应该能用”的结论，先用同版本事实核对——本地 IPSW/kernelcache 审计、`adb`/`fastboot` 设备属性、公开板级源码逐条比对；核对不了就明说未验证。

## 1. 设备红线（不可协商）

- **所有 ADB 命令必须显式 `-s 433a63de`**（`adb -s 433a63de ...`）；网络 ADB `192.168.1.11:5555` 不稳定，若转回网络 ADB 先核实 serial 仍是 `433a63de`。禁止裸 `adb`。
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

- **一步一 commit**：每步做完就提交，**无论成败**。失败的探测、被否掉的假设同样提交（写清“试了什么、结论是什么”）,有重大成果时再问用户是否push，不要自作主张push。
- **重大进展同步文档**：每轮入口/探针结论完成时，必须同一轮更新 `README.md` 当前状态、`AGENTS.md` 已验证事实和对应 probe 文档的判据/结论边界；不得只新增一份文档而让旧入口继续写相反事实。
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
3. **开机前核对设备身份**：`adb -s 433a63de getprop ro.product.device` = `aries`、`ro.serialno` = `433a63de`；fastboot `product` 含 `MSM8960`。不匹配立即停手。
4. **判据先写进仓库**，开机后不改判据；一个语义变量一轮，阳性对照（stock repack）必须同轮跑。
5. **一轮只动一个轴**：链式探针和正对照是两次独立 RAM boot，不混在同一镜像里猜结论。
6. **结果证据**：`fastboot boot` 返回 `OKAY` 只表示 ABOOT 接受镜像并开始执行。还要核对设备端自报：`/proc/cmdline` 含 marker、`getprop sys.boot_completed=1`、内核版本、`ro.boot.boot_id` / serial 前后一致。**没有 ADB 枚举不算成功，也不单独算入口成功证据**。
7. 每次 RAM boot 后把镜像 sha256、命令、结果写进 `docs/`（或先落 `out/` 日志再收敛到文档）。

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

> 详细证据在 `docs/`；本节只留操作结论与不能再踩的约束。

- **设备**：`ro.product.device=aries`，`ro.board.platform=msm8960`，model `MI 2S`；Android 7.1.2 / SDK 25（build fingerprint 里的 `6.0.1/MMB29M` 是 ROM 基线字段）；`armv7l`，Linux `3.4.113`，ARMv7-A，`idiva`/`idivt`/NEON/VFPv4；4 核，约 1.97 GiB 可见内存；serial 全为 `433a63de`；USB VID `18d1`/PID `4ee7`，USB 2 speed；`sys.usb.config=adb`，无 MTP；recovery 为 Omni Aries / Android 5.1.1（不是主系统版本）；fastboot product `MSM8960`。详见 [README.md](README.md)「已确认的设备事实」。
- **固件**：iPhone 5,1 iOS 10.3.4 `14G61` IPSW（SHA-256 `31b4e67c…108695`）；kernelcache 为 IMG3 `ATAD` + Apple `complzss`，解压 Mach-O 20,566,016 字节，32-bit ARM `CPU_SUBTYPE_ARM_V7S`，入口 `0x80007084`，DeviceTree `N41AP`；`p15 c15` 启动访问集中在 `0x80007378` 附近。详见 [docs/iphone5-kernelcache.md](docs/iphone5-kernelcache.md)。
- **内核基线**：`xnu-3789.70.16` / `xnu-3248.60.10` 无 ARM 目录；`xnu-4903.270.47` 仅作 ARM32 代码参考（`ARMA7` 走 ARMv7k/WatchOS 分支，无 aries/Krait 配置）。详见 [docs/kernel-baseline.md](docs/kernel-baseline.md)。
- **启动链**：入口 v3 在 serial `433a63de` 上执行 iOS 10.3.4 A32 kernelcache 入口和初始页表写入；读取/比较高向量 PTE `0x854093c0 == 0x84004412` 后写出 `aries.xnu=pt1`，再回 Android 并达到 `sys.boot_completed=1`。修正回调物理续行后的 MMU v3 image SHA-256 `6eb4e3679d5582af2a072618d845ff88c529ed84052562477830c05dc5161115` 在同一 serial 先过 stock 正对照，再写出 `aries.xnu=mm1`；kernel boot ID `ee9c3f08-738d-4263-8da8-a2e7c86604d9` 达到 `sys.boot_completed=1`。完整边界和 v1/v2/v3 记录见 [docs/aries-xnu-mmu-probe.md](docs/aries-xnu-mmu-probe.md)。这不验证被跳过的 cache-maintenance loop、Apple c15 路径、Thumb `arm_init`、ADT 或正常 XNU 初始化。**从未执行 flash 或 erase**。
- **板级地址**：GIC distributor `0x02000000`、CPU interface `0x02002000`、MSM timer `0x0200A000`、TMR0 `0x0208A000`；DGT 6.75 MHz / GPT 32,768 Hz；SDCC1 内部 eMMC、SDCC3 外置卡。来自第三方 board files，**只是参考，用前独立复核**。详见 [docs/aries-hardware.md](docs/aries-hardware.md)。
- **UART 图纸/软件参考**：用户提供的 Mi-Two 原理图把 APQ8064 GPIO82/83 `DEBUG_UART_TXD/RXD` 接入 U708 / ISL54062，再经 HPH 网到 J700 耳机座；公开 Aries Linux 参考将其对应到 GSBI7 / `ttyHSL0`，GPIO62 注释为 HIGH→UART、LOW→HS。独立 `UART_RX/TX` 属 MDM9215M 基带网，图中到 AP 网的串联位标 NM，不得按已装导通。PDF/位号图标 MI-TWO / `3501M2P4000`，**尚未匹配本机 Mi 2S PCB、实装、插头触点、电平或 ABOOT 交接状态**；不能据此接线或写 GPIO/MMIO。证据见 [docs/aries-uart-notes.md](docs/aries-uart-notes.md)。
- **显示与 installed Linux**：不提权读取本机 `fb0/msm_fb_type=mipi dsi cmd panel`、debugfs type 9；Linux 内存格式 32 bpp / stride 2944，panel-info bpp 24。保存的 stock boot 在 zImage `0x35b8` 含有效 XZ，解出 Image SHA-256 `5a50c314…60c18db` 及 IKCONFIG SHA-256 `baa51f51…e4dc7bf`，并恢复 94,226 个符号；配置含 `CONFIG_MSM_UART_HS_USE_HS=y`。命令屏需要刷新触发；这些 Linux 事实不证明 ABOOT handoff。见 [docs/aries-display-handoff.md](docs/aries-display-handoff.md)。
- **本机 ABOOT 显示与 post-MMU 文字已获真机阳性**：获准只读复制的 4 MiB ABOOT SHA-256 为 `fe8d8bb01f7716b39706219df72603c46a0edc0da727865911ddc0448327c3b6`；Mi-Two 分支设置 `0x89100000` / 720×1280 / RGB888 / row 2160，刷新为 MDP `0x0510000c=1` 后 DSI `0x04700090=1`。独立 stock control SHA-256 `b65d1dcb…3b20016` 的 checker 已由用户确认，boot ID `01f04119-f2ba-4357-92f2-21c64102b4b6` 随后达到 Android `sys.boot_completed=1`。Console v1 显示三个阶段标签；v2 marker `aries.xnu_console=con2`、SHA-256 `888a964916d56dc9ecb099bf2054b7f51993a9e93382941858fab0ba732f8539` 在同轮 stock boot ID `92ab0e28-344e-4ba1-a8ff-ce807dfcec56` 后显示至 guarded Thumb `arm_init` entry hook，画面在 `0x800d6158` 续行之前生成。V3 marker `aries.xnu_console=con3`、SHA-256 `2c2471b9fdb90af3a5c7c665452014d6579d5eacb67ace09268b2d6a3982b7eb` 通过 stock boot ID `b5b6faa4-8559-4e4d-aaba-82a5714064c7` 正对照后启动；第五阶段画面证明首个平台相关调用返回至 `0x800d61ae`。后续字节审计发现 v3 跳板把 pinned `movt r0,#0x2f` 错复现为 `#0x2f00`，且恢复 APSR 后执行了改写 N/Z 的 `movs r0,r0` 填充指令；第五行在它们之前，因此不证明续行。V4 marker aries.xnu_console=con4、镜像 SHA-256 e7c74375ebdb526a5a59dca7f64f20ba3fdf8979036c9b93605b68a23ce299ad 在 stock boot ID 2bfd9680-5c7c-4c7c-96d3-a4f40fcd423f 达到 sys.boot_completed=1 后启动；用户确认 ARM STATE，证明到达 0x800d63e2 renderer，画面在 MOV replay/续行之前。用户报告此后无可见进展并手动重启；重启 Android boot ID 8258c3ff-1172-419f-89d9-75fb97e0e6e5 达 sys.boot_completed=1，属于手动恢复，不是 candidate self-report。Console v1/v2 后 Android 均由用户手动重启恢复；v3/v4 candidate self-report 均未取得。第二轮 v4 在 stock boot ID 3acad688-747a-4c5a-88c6-5f2f91dfa06f 达 sys.boot_completed=1 后也再次显示 ARM STATE；用户随后手动重启到 Android，boot ID 204acb7e-402a-4c63-865f-cdc5acd1d4f4 达 sys.boot_completed=1。两次均无 panic 报告，Android ID 均为手动重启结果。截至 v4 两轮 RAM boot 累计约 29 次。其后完成整体 ARM-init/平台初始化静态审计，再通过 und2 自测并取得 exc2 真实 panic，见下一项；不逐调用添加屏幕停点。完整证据边界见 [docs/aries-xnu-console.md](docs/aries-xnu-console.md)。
- **异常自报 und2 自测通过，exc2 捕获真实 timebase PANIC；und1 原判据仍未通过**：SHA-256 `7e4062cd0b789e232025aa796b9100e1a5bf38052fe55d87b0415b357f58fd05` 在 stock 对照 boot ID `3764371a-43c6-4704-bf6a-47d048995500` 启动完成后经 `MSM8960` guard RAM boot。用户读到 UDF、PC `84000560`、EXC LR `84000564`、CPSR `80000193`、FSR/FAR N/A；冻结 CPSR 预期是 `800001D3`，差 `0x40`，不得事后改为完整通过。独立复核没有找到保存/格式化清 F 位或 9/D 混淆；本机 F 位写权限/控制仍未确认。第二版 und2（SHA-256 `456c2271531466e6ea5e2deb5c16746fa84b7e692eb9d22331fe53602d2a9c71`）/exc2（SHA-256 `4ecff4a0b62e4753e4ab9723250f4b5ba98dfe3de07db5c2a1ae0b48646128cb`）已过45项离线测试；und2 已在本轮 stock 对照后通过六行真机冻结自测（PRE/CPSR 均 `80000193`、PC `84000574` / EXC LR `84000578`、FSR/FAR N/A）；exc2 随后无注入 RAM boot，报告 PANIC / PC `80026D80` / caller LR `800DE88B` / CPSR `800000B3` / FSR、FAR N/A；新冻结判据为 UDF PRE 与 CPSR 逐位相同、PC `84000574` / EXC LR `84000578`，FSR/FAR N/A；快照由 UDF 紧前 MRS 写 record+44。用户手动恢复 Android，boot ID `462c769d-9b8d-4666-80f0-82f3fb8cd3f7` 达 `sys.boot_completed=1`，serial `433a63de`；续接轮 stock RAM boot 经相同 serial/product guard 返回 OKAY，但 Android USB 暂以 `0123456789ABCDEF` 占位序列号枚举；未向占位序列号发送 shell/reboot 命令。用户拔插 USB 后恢复 `433a63de`，核验 `aries`、两种 serial、新 boot ID `49368d25-6659-484f-962f-3953d855c36e` 和 `sys.boot_completed=1`，本轮 stock 对照通过；随后 und2 经相同 serial/product guard RAM boot，Sending/Booting OKAY，用户完整确认六行符合冻结判据。用户手动恢复后的 `aries` / `433a63de`、新 boot ID `33188156-bdb6-49f8-8af5-3f7072edd472` 及启动完成已核验；这不是候选自行返回；随后 exc2 经相同 serial/product guard RAM boot，Sending/Booting OKAY，随后取得上述真实 panic；同版 BL `0x800de886` 精确对应 LR，指向 `0x800de7d0` helper 的 invalid timebase constant 分支，实际分子/分母未捕获。用户手动恢复后已核验 `aries` / `433a63de`、新 boot ID `a21d112b-a9aa-4830-9864-7e2f7da824bb` 及 `sys.boot_completed=1`；累计约 34 次 RAM boot，真实路径 exc1 未启动。独立 reporter 的紧急栈/可写状态位于已知 framebuffer 尾页，显示 VA90000000 避开初始 identity 清理；无自然异常的 HANG 尚无独立 watchdog。详见 [docs/aries-xnu-exception.md](docs/aries-xnu-exception.md)。
- **未验证（不要当已完成）**：真实 cache-maintenance 路径在 Krait 上是否安全、`0x800d6420` timebase helper 能否返回（exc2 已越过 v4 hook 续行并在 helper 内捕获真实 panic）、后续 boot-argument parser、Aries ADT、APQ8064 GIC/timer、storage/display/touch 驱动、rootfs 和用户态。V4 第六行只证明 hook 已绘制，不证明其 MOV replay 或续行。`mm1` 只证明该探针绕过 cache/c15 后通过五项描述符检查并返回 Android。低地址 `virtBase=0x80000000` / `physBase=0x80200000` 会覆盖物理 PC 恒等项，已否定。详见 `docs/aries-xnu-entry-probe.md`、`docs/aries-xnu-mmu-probe.md` 和 [docs/aries-p15-audit.md](docs/aries-p15-audit.md)。
- **und3/exc3 离线准备与冻结判据**：`--exception-registers` 增加原始 R0/R1/R2，不解引用寄存器值；und3 SHA-256 `60e48bd61e98738a07b70d87367224c2c10038d446150480df130948beeb836e`，exc3 `f555fbad411a785c6a0e5430defb16d927735637e440f45adf1b54a38a4ff23f`。60 项离线测试通过、无 skip，候选复建字节相同。冻结 und3 为九行：PRE=CPSR 逐位一致、PC `8400058C`、EXC LR `84000590`、FSR/FAR N/A、R0 `01234567` / R1 `89ABCDEF` / R2 `13579BDF`。exc3 loader 与 exc2 相同、无故意 UDF，变化仅在报告页，输入和 timebase guard 不变。当前上机轮已通过 stock 与 und3 九行自测，手动恢复身份/新 boot ID `c7626d1c-b6e1-4af8-9ddc-a4d8cf090ee1` 和启动完成均已核验，随后 exc3 已确认 PANIC 九行及真实 timebase 实参 `0/1`，手动恢复后身份/新 boot ID `e295ebe6-6757-4b48-bb43-bbc0a70c6472` 和启动完成均已核验；累计约 37 次 RAM boot。完整判据见 [docs/aries-xnu-exception.md](docs/aries-xnu-exception.md)。
- **启动输入与后续 panic 离线审计**：固定源零 DeviceTree 模型中 `PE_init_platform` 返回且 initialized=1，但 timebase 分子仍零；随后 `0/1` 精确复现 `_panic` 与 caller LR `800DE88B`。该离线模型原先不是实测；后续 exc3 已独立显示对应真实 R1/R2=`0/1`，不能倒填成 exc2 当时已显示的字段。`arm_init` bounded CFG 列出六处直接 panic 条件，不进入 callees、不排除完整启动失败；IT 条件续行、间接 PC 写入和范围边界均有测试。复现方式和判据见 [docs/aries-xnu-boot-inputs.md](docs/aries-xnu-boot-inputs.md)。
- **und3/exc3 上机轮：und3 通过，exc3 实测 timebase 0/1**：已核验 `aries` / 两种 serial `433a63de`、stock 新 boot ID `39bb36fb-c322-49c8-b330-809ed5f3113b`、`sys.boot_completed=1` 和原内核版本。随后 und3 经相同 serial/product guard RAM boot，Sending/Booting OKAY；用户九行完整抄录全部符合冻结判据（PRE/CPSR 均 `80000193`，其余含三组寄存器值均匹配），und3 自测通过。用户手动恢复后的 `aries` / `433a63de`、新 boot ID `c7626d1c-b6e1-4af8-9ddc-a4d8cf090ee1` 与启动完成均已核验；随后 exc3 经相同 guard RAM boot，Sending/Booting OKAY，实际完整九行为 PANIC / PC `80026D80` / LR `800DE88B` / CPSR `800000B3` / FSR、FAR N/A / R0 `80399293` / R1 `00000000` / R2 `00000001`。同版 BL、fmt 与参数布局均对应，故本轮真实分子/分母为 `0/1`；用户手动恢复后 `aries` / 两种 serial `433a63de`、新 boot ID `e295ebe6-6757-4b48-bb43-bbc0a70c6472` 和启动完成已核验，不是候选自行返回。累计约 37 次 RAM boot。详见 [docs/aries-xnu-exception.md](docs/aries-xnu-exception.md)。

## 6. 环境与工具

### 外部参考（先查再逆向）

- 板级/内核参考：[XKYMKXY/android_kernel_xiaomi_msm8960](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960)（Linux 3.4.113 + aries board files）、[LineageOS android_device_xiaomi_aries](https://github.com/LineageOS/android_device_xiaomi_aries)（`BoardConfig.mk` 参数）。先读源码再逆向，不靠记忆里的地址。
- 移植方法参考：[square3ang/m0xnu](https://github.com/square3ang/m0xnu)（kernelcache patch + shim 方法；其刷机命令不可用）、[darwin-on-arm/xnu](https://github.com/darwin-on-arm/xnu)、[Garysss123/xnu-hd2](https://github.com/Garysss123/xnu-hd2)、[ios-sweet](https://github.com/dipa-studio/ios-sweet)（ARM64，仅思路）、[PortQuarry](https://github.com/atomsprout/portquarry)（解释器路线，不是原生刷机）。
- 其他移植先例与差异见 [docs/prior-ports.md](docs/prior-ports.md)。

### 本地与 CI

- 本地与远端均使用 Git SHA-256；完整旧 SHA-1 `.git` 备份、74 个旧提交归档及 ID 映射均已保留，见 [docs/git-sha256-migration.md](docs/git-sha256-migration.md)。历史文档中的旧 SHA 需通过本机 `.git/commit-map-sha1-to-sha256.tsv` 查对应，不假设对象 ID 为 40 位。
- 本地依赖：`python3` + `capstone==5.0.7` / `unicorn==2.1.4`（`requirements-ci.txt`）；Xcode 的 `clang` / `llvm-objdump`（支持 `-target armv7-apple-ios10 -mcpu=krait`）。工具离线为主，除 ADB/fastboot 外不接触设备。
- 测试：`python3 -m unittest discover -s tests -v`；shell 语法 `bash -n`；Python 语法 `py_compile`；交叉编译探针见 §2。
- CI（`.github/workflows/ci.yml`）：push `main` / PR 在内核、补丁、builder、启动输入审计工具/测试及异常 reporter/shim/测试等白名单路径变化时触发，完整列表见 workflow；也可 `workflow_dispatch` 手动触发。Job 在 `macos-15` 上跑单测、ARMv7 交叉编译、Python/shell 语法及本地 kernelcache/启动输入审计（CI 不含固件，缺文件时跳过两项固件审计）。当前公开 XNU 源码缺 iOS 10 ARM32 内核构建输入，所以 workflow 还没有完整 kernel build 步骤。
- CI 拉源码走 GitHub tarball API 快照；`Job is waiting for a hosted runner` 表示尚未开始构建，先看日志，不要乱改代码。本地 preflight 全过再推。
- `audit_xnu_boot_inputs.py` 在主机重放固定版本零 DeviceTree/timebase 路径并列出 `arm_init` 内六处直接 panic；合成频率通过校验不证明 Aries 的真实计时源，不能据此写入频率或 MMIO。
- 工具清单：`adt.py`（Apple ADT/IM4P dump，来自 marble）、`fdt_dump.py`（Linux DTB → DTS-like，来自 marble）、`aries_bootimg.py`（v0 打包/检查）、`aries_chainprobe.py`（4 KiB A32 链式探针）、`aries_staging_probe.py`（relocated A32/ATAG self-report probe）、`build_kernel_entry_probe.py`（iOS 入口/页表检查点 RAM carrier）、`build_kernel_display_probe.py`（只在提供有证据的 ABOOT scanout profile 后构建 stock 屏幕对照）、`build_kernel_mmu_probe.py`（post-MMU RAM probe；`--xnu-console --arm-init-progress --arm-init-cpu-state` 加入受限 command-panel 映射、六阶段文字诊断和 continuation hooks；v3 真机画面到达首个平台调用返回点，v4 两次到达 ARM STATE；exception und2 真机自测通过、exc2 捕获 timebase PANIC）、`patch_aries_kernelcache.py`（有 SHA 和指令保护的 Krait 分支候选）、`flatten_iphone_kernelcache.py`（Mach-O segments → VM-layout flat blob）、`aries_device_inventory.sh`（ADB 只读采集）、`fastboot-aries-getvar.sh`（fastboot 只读白名单查询）、`extract_iphone_kernelcache.py`、`inspect_kernelcache.py`、`audit_arm_kernelcache.py`（分别统计 CRn=c15 与 CRm=c15，并提示符号/Thumb/A32 扫描限制）。

## 7. 目录与产物

```text
README.md                       项目总览、设备事实、路线与里程碑
AGENTS.md                       本文件：工作守则、踩坑清单、已验证事实
.github/workflows/ci.yml        CI：单测、ARMv7 探针编译、脚本检查、可选 kernelcache 审计
docs/
  aries-hardware.md             Mi 2S / MSM8960 板级参考与移植限制
  aries-display-handoff.md      installed Linux extraction, command-panel evidence and ABOOT refresh gate
  aries-aboot-display.md        same-ABOOT static audit and stock command-panel visual test
  aries-xnu-console.md          post-MMU console v1-v4 checkpoints, replay correction, and remaining XNU limits
  aries-xnu-boot-inputs.md      pinned startup input replay and bounded direct panic conditions
  aries-ram-probe.md            RAM boot 正对照 + A32 链式探针结果
  aries-xnu-entry-probe.md      iOS entry and initial-table checkpoint
  aries-xnu-mmu-probe.md        post-MMU checkpoint, v1-v3 evidence and limits
  aries-p15-audit.md            full-kernel ARM/Thumb p15 census and path classes
  iphone5-kernelcache.md        iPhone 5 iOS 10.3.4 kernelcache 静态审计
  kernel-baseline.md            XNU 源码基线与 ARMv7k 限制
  prior-ports.md                参考移植案例与路线依据
tools/                          离线审计、打包、探针、设备只读脚本
tests/                          单测与 ARMv7 最小 C 探针
shim/                           RAM-only chain/staging/kernelcache/MMU and gated display diagnostic assembly sources
firmware/                       本地 IPSW 与解包产物（gitignored，不入库）
third_party/                    本地 XNU 快照（gitignored，不入库）
out/                            本地 boot 分区副本、探针镜像与日志（gitignored，不入库）
requirements-ci.txt             CI/审计依赖（capstone==5.0.7）
```
