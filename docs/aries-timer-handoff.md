# Aries timebase：同机 timer 与 ABOOT 交接审计

## 当前结论与证据边界

exc3 已在真机报告 timebase panic 的原始实参 `R1=00000000`、`R2=00000001`；它们与同版本零 DeviceTree 输入的离线结果一致。该结果定位了无效输入，没有验证实际计数器或其频率。完整异常记录见 [aries-xnu-exception.md](aries-xnu-exception.md)。

本轮只读审计保存的 installed Linux 与 ABOOT，得到以下结论：

1. 同机 Linux 包含 Qualcomm GPT/DGT 的读取和初始化代码，能从实际二进制核对寄存器映射及额定频率；DGT 的初始化频率为 `6,750,000`，GPT 的初始频率字段为 `32,768`。
2. **同机 ABOOT 在跳入 kernel entry 前明确关闭并清理 DGT。** 不能假设 LK 的计数器仍在运行，也不能只把 XNU timebase 分子填成 `6750000` 就判定已修复。
3. 保存的 Linux 配置未启用 `CONFIG_ARM_ARCH_TIMER`。这说明这个内核没有通过该驱动使用 ARM architected timer，**不证明 Krait 没有实现、没有暴露或不能访问相应 CP15 寄存器**。
4. 后续 `aries.xnu_timer=cnt1` 已到达三条 CP15 读取之后的主动 UDF：原始 CNTFRQ=`FF75AD8F`，两次 CNTPCT 的 u64 模差为零。它证明本次读取流程到达完成报告，未提供可用计数源、递增或频率校准的证据。
5. installed Linux 的 APQ8064 路径明确使用 DGT STATUS mask `BIT(2)`、local bank 控制和 CPU0/global bank 读取，并为不稳定 COUNT 实现最多 17 次读取。后续 dgt1 以这一固定二进制为依据，已通过 local 配置、global COUNT 变化、原 helper 返回与微秒消费者的真机闭环；timer 中断与独立频率校准仍未验证。完整结果见 [dgt1 专题](aries-xnu-dgt-provider.md)。

最初 timer 静态调查对应手动恢复 boot ID `e295ebe6-6757-4b48-bb43-bbc0a70c6472`，当时累计约 37 次 RAM boot。cnt1 之后用户再次手动恢复，当时已核验 Android boot ID 为 `3fa96138-2659-4242-b944-de40ca4a9904`，累计约 **39 次**；这些均是手动恢复结果，不是 candidate self-report。本页的离线 DGT 指令审计没有新增设备访问、RAM boot、提权或 MMIO 写入。后续 dgt1 真机轮累计约 41 次 RAM boot，手动恢复的新 boot ID `c89e7a21-af41-47c2-af29-3b7aeca73e32`、身份与启动完成已核验；候选 21 行全部通过，不将手动恢复当自行返回。逐轮记录见 [chronology.md](chronology.md)。

## 固定输入与地址模型

所有二进制均为此前已获准保存在本地的副本，本轮没有新增设备采集。它们位于被忽略的 `out/` 或 `firmware/`，不提交、分发或上传。

| 本地输入 | SHA-256 / 地址模型 |
|---|---|
| `out/display-research/installed-linux.Image` | `5a50c3142acde06b576b05ba8bf5df2cbfb4a9e973192a32b97a5d80060c18db`；Image VA base `0xc0008000` |
| `out/display-research/installed-linux.config` | `baa51f513c002ecd05b69f6807381ab3f75f2f5246c15728d40d4ed8fe4dc7bf`；由同一 stock boot 的 IKCONFIG 提取 |
| `out/display-research/installed-linux.kallsyms` | 由该 Image 恢复的本地符号表，符号边界用于定位，再用实际指令和数据字核验 |
| `out/display-research/installed-aboot.bin` | `fe8d8bb01f7716b39706219df72603c46a0edc0da727865911ddc0448327c3b6`；4,194,304 字节 |
| `firmware/extracted/kernelcache.iphone5.macho` | `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`；下文 XNU 回调和 hook 地址均以此原版为准 |
| ABOOT 地址换算 | `file_offset = 40 + VA - 0x88f00000`；**必须跳过 40-byte MBN header** |

Linux 提取过程、banner 与 live release 的对应见 [aries-display-handoff.md](aries-display-handoff.md)。ABOOT header 与地址换算已有 [audit_aries_aboot_display.py](../tools/audit_aries_aboot_display.py) 的 whole-file SHA、header tuple 和指令保护；本轮 timer 地址也按同一模型直接读取原始副本核验，不能把 raw partition 的 byte 0 当作 `0x88f00000` 指令。

本地 board/LK 源码快照仅作对照，不能凭目录名将它们视作 installed Linux/ABOOT 的精确源码版本。下文把源码声明与本机二进制证据分别标明。

## Installed Linux 的配置与符号

下列行号对应本地保存的 `out/display-research/installed-linux.config`：

| 行号 | 配置 | 可支持的结论 |
|---|---|---|
| 351、362 | `CONFIG_ARCH_APQ8064=y`、`CONFIG_ARCH_MSM_KRAIT=y` | 保存内核包含 APQ8064/Krait 支持 |
| 406–407 | `CONFIG_MSM7X00A_USE_GP_TIMER=y`，DG timer 选项未设 | 编译配置选择 GP timer；不是运行时 clocksource 自报 |
| 35–36 | `CONFIG_ARM_USE_USER_ACCESSIBLE_TIMERS=y`、base `0xfffef000` | Linux 建立的用户 timer 映射；这个 Linux VA 不能用于当前 XNU 页表 |
| 544 | `CONFIG_MSM_USE_USER_ACCESSIBLE_TIMERS=y` | 与 Qualcomm timer 的用户读取路径一致 |
| 629 | `# CONFIG_ARM_ARCH_TIMER is not set` | 没有编译该 Linux 驱动；不能据此推断硬件无 architected counter |
| 636 | `CONFIG_LOCAL_TIMERS=y` | 编译了 local timer 支持；不验证当前中断或计数状态 |

同机符号位置来自 `out/display-research/installed-linux.kallsyms`：

| 行号 | 符号与 VA |
|---|---|
| 684–686 | `msm_read_timer_count=0xc011d754`，`msm_dgt_read=0xc011d80c`，`msm_gpt_read=0xc011d888` |
| 689 | `msm_read_current_timer=0xc011daa8` |
| 694 | `msm_timer_get_timer0_base=0xc011df8c` |
| 69854、69861 | `msm_map_apq8064_io=0xc0f09338`，`msm_timer_init=0xc0f097c0` |
| 72043 | `apq8064_io_desc=0xc1001778` |
| 74699 | `gpt_hz=0xc10575f4` |
| 80707 | `msm_clocks=0xc112f540` |
| 89858–89859 | BSS `msm_global_timer=0xc12196e0`、`global_timer_offset=0xc12196e4` |

用户手动恢复 Android 后，普通 ADB shell 已保存 boot ID `e295ebe6-6757-4b48-bb43-bbc0a70c6472` 的运行时读数：`current_clocksource=gp_timer`、`available_clocksource=gp_timer dg_timer`，两项读取的 exit code 均为 `0`，未使用 `su` 或 `adb root`。原始记录为 `out/boot-probe/timebase-linux-runtime.json`。这证明该次 Android 初始化后的 clocksource 选择与可用项，不证明 ABOOT/XNU 交接后的 GPT/DGT 配置、计数连续性或 CP15 counter 能力。

## Installed Linux 的实际数据与指令

以下 VA 均属于上述固定 SHA 的 Linux Image，不是 XNU VA。

### 静态映射和 timer 对象

`apq8064_io_desc` 中两条四字数据条目已逐字核对：

| Image 内条目 VA | 实际四字 `{virtual, pfn, length, type}` | 对应映射 |
|---|---|---|
| `0xc1001798` | `{0xfa000000, 0x200a, 0x1000, 0}` | Linux VA `0xfa000000` → PA `0x0200a000`，长度 4 KiB |
| `0xc10017a8` | `{0xfa001000, 0x208a, 0x1000, 0}` | Linux VA `0xfa001000` → PA `0x0208a000`，长度 4 KiB |

`msm_clocks` 含间隔 `0x140` 的两个 timer 对象：

| 字段 | GPT 对象 `0xc112f540` | DGT 对象 `0xc112f680` |
|---|---|---|
| `+0x4c` / `+0xac` 名称指针 | `gp_timer` | `dg_timer` |
| `+0x80` 读取函数 | `0xc011d888` (`msm_gpt_read`) | `0xc011d80c` (`msm_dgt_read`) |
| `+0xb8` 初始 clocksource rating | `200` | `100` |
| `+0x104` 寄存器基址 | `0xfa000004` | `0xfa000024` |
| `+0x108` 初始频率字段 | `32768` | `0`，由初始化器填写 |
| `+0x110` flags | APQ8064 初始化分支置 `BIT(0)` | APQ8064 初始化分支置 `BIT(0)`；启用不稳定 COUNT 处理 |
| `+0x128` status_mask | 初始化分支写 `0x400` (`BIT(10)`) | 初始化分支写 `0x4` (`BIT(2)`) |

单独的 `gpt_hz` 数据字 `0xc10575f4` 也为 `32768`。这些字段及初始化写入均不代表当前寄存器状态。

两 bank 在 Linux VA 中相差 `0x1000`，在物理地址中相差 **`0x80000`**。`global_timer_offset=0x1000` 是 Linux 的映射布局，不能直接加到物理基址上。

### 初始化、STATUS 掩码与控制 bank

| Image VA | 实际指令/数据与行为 | 结论边界 |
|---|---|---|
| `0xc0f09cb4` | literal word `0x0066ff30` = `6750000` | 初始化器使用的 DGT 额定频率 |
| `0xc0f09818` | 将 `0x1000` 写入 `global_timer_offset` | 该 SoC 初始化分支建立 timer0 偏移；不是 ABOOT handoff 状态 |
| `0xc0f09824` | 将 `6750000` 写入 DGT 对象 `+0x108` | DGT frequency 字段初始化 |
| `0xc0f09828` | 向 Linux VA `0xfa000034` 写 `3` | DGT divider 初始化，对应 PA `0x0200a034` |
| `0xc0f0982c..0xc0f09830` | `MOV r3,#0x400`；存 GPT 对象 `+0x128` | GPT STATUS mask 为 `BIT(10)` |
| `0xc0f09834..0xc0f09838` | `MOV r3,#4`；存 DGT 对象 `+0x128` | DGT STATUS mask 为 `BIT(2)` |
| `0xc0f0990c` / `0xc0f09914` / `0xc0f0991c` | 每个对象依次写 `ENABLE=0`、`CLEAR=0`、`MATCH=0xffffffff` | 对 DGT 而言均写 local bank；不是每写一步各等一次 STATUS |
| `0xc0f09c84..0xc0f09c9c` | 取对象 `status_mask`，读 local `0xfa000088`，`TST` 后 `BNE` 等待清零 | 位于三次写入及其他注册/屏蔽之后；原 Linux 等待无上限 |
| `0xc0f09b0c` | SMP 初始化尾部向 local DGT `ENABLE` 写 `1` | 与参考源码 `is_smp()` 分支一致 |
| `0xc011dde4`、`0xc011df60` | `msm_timer_set_mode` 路径向 `ENABLE` 写 `1`，退出前 `DSB SY` | 支持使能和屏障的来源；不证明当前交接状态 |

在本次 APQ8064 初始化分支只找到 local `DGT_CLK_CTL` 写 `3` 的证据，不能补写为“local/global 两个 CLK_CTL 均被配置”。local DGT 控制寄存器为 MATCH `0x0200a024`、COUNT `0x0200a028`、ENABLE `0x0200a02c`、CLEAR `0x0200a030`、CLK_CTL `0x0200a034`，local STATUS 为 `0x0200a088`。

### CPU0/global COUNT 与有界稳定读取

| Image VA | 实际指令/数据与行为 | 结论边界 |
|---|---|---|
| `0xc011d760..0xc011d77c` | 读取 `global_timer_offset`；计算 `regbase + global_timer_offset * global + 4` | `global=1` 时走 timer0 映射 |
| `0xc011d778` | 检查 flags `BIT(0)` | 未置位时单次 `LDR`；APQ8064 分支置位，走稳定化路径 |
| `0xc011d784..0xc011d798` | 先读 `t1,t2`，比较 unsigned `(t2-t1)<=1` | 成立则返回 `t2` |
| `0xc011d79c..0xc011d7d4` | 最多 5 组三次读取与差值/顺序判断 | 总读取上限为 `2+5×3=17` |
| `0xc011d7d8..0xc011d7fc` | 耗尽后打印错误，返回最后 `t3` | Linux 容错行为；新 provider 应显式失败，不将耗尽视为正常值 |
| `0xc011d858..0xc011d85c` | 选择 DGT 对象、`global=1`，调用通用读取器 | `msm_dgt_read` 的未停机分支 |
| `0xc011d8bc..0xc011d8c8` | 选择 GPT 对象、`global=1`，调用通用读取器 | `msm_gpt_read` 的未停机分支 |
| `0xc011daa8..0xc011dab8` | 选择 DGT 对象、`global=1`，尾调用通用读取器 | 低层 current-timer 使用 DGT，不等于默认 clocksource 选择 DGT |

结合实际对象和该初始化分支，Linux 的 global GPT COUNT 对应 PA `0x0208a008`，global DGT COUNT 对应 PA `0x0208a028`。本地 board 源码 `out/display-research/linux/msm_iomap-8064.h:35–39` 独立声明 TMR PA `0x0200a000`、TMR0 PA `0x0208a000`、各 4 KiB，与 installed Image 映射一致。**这仍不提供当前 XNU 页表映射或可安全读写的运行时证明。**

稳定读取器 `msm_read_timer_count=0xc011d754` 的三读分支依次判断：unsigned `(t3-t2)<=1` 则返回 `t3`；否则 unsigned `(t2-t1)<=1` 则返回 `t2`；否则 `t3>=t2 && t2>=t1` 则返回 `t2`；否则重试下一组。减法按 32-bit unsigned 进行，不能以有符号比较替换。该顺序与本地参考 `arch/arm/mach-msm/timer.c` 的 `msm_read_timer_count()` 一致，掩码、bank 和次数以上述固定 Image 的实际指令为依据。

## 同机 ABOOT：DGT 初始化及交接前停机

本地 LK 参考 `out/display-research/lk/platform__msm8960__include__platform__iomap.h:48–65` 定义 TMR base `0x0200a000`、GPT base `+0x04`、DGT base `+0x24`。以这个布局给下表的本机实际 MMIO 指令命名：

| 寄存器 | PA |
|---|---|
| DGT MATCH / COUNT | `0x0200a024` / `0x0200a028` |
| DGT ENABLE / CLEAR / CLK_CTL | `0x0200a02c` / `0x0200a030` / `0x0200a034` |
| SPSS timer STATUS | `0x0200a088` |

### 早期初始化

固定 ABOOT 的 `0x88f01928` 初始化路径包含：

| ABOOT VA | 行为 |
|---|---|
| `0x88f01934..0x88f0193c` | 建立 base `0x0200a000` |
| `0x88f0194c` | `DGT_ENABLE = 0` |
| `0x88f01954` | `DGT_CLK_CTL = 3` |
| `0x88f01950`、`0x88f01958..0x88f0195c` | 构造 `0x0066ff30`，向 ticks-per-second 状态写入 `6750000` |

本地 LK 参考 `platform__msm8960__platform.c:146–157` 的注释为 DGT 使用 27 MHz LPXO，divider 4，得到 6.75 MHz。该解释与本机代码和 installed Linux 常量一致；不是实际频率测量。

### kernel entry 前的真实 disable chain

固定 ABOOT 的完整相邻路径为：

```text
0x88f11dc4: BL  0x88f0196c       ; kernel entry 前 cleanup
0x88f01970: BL  0x88f01910       ; 可选显示 cleanup
0x88f01978: B   0x88f0ed0c       ; timer uninit
0x88f0ed1c: STR 0 -> 0x0200a02c ; DGT_ENABLE
0x88f0ed20..0x88f0ed30: 等待 STATUS bit0 清零
0x88f0ed38: STR 0 -> 0x0200a030 ; DGT_CLEAR
0x88f0ed3c..0x88f0ed44: 再等待 STATUS bit0 清零
0x88f0ed48: BX  LR
0x88f11dc8..0x88f11dd4: 后续 cache/MMU cleanup 调用
0x88f11de4: BLX R5             ; 进入 kernel entry
```

已有本地 `out/display-research/aboot-a32.disasm` 可定位：初始化在 1620–1624 行，timer-uninit 跳转在 1631 行，disable/clear 在 15172–15186 行，handoff 调用在 18290 行。该反汇编的 timer 指令已重新按固定原副本和 40-byte header 直接核验。

本地 LK 参考 `platform__msm8960__platform.c:99–106` 为 `platform_uninit()` 调用 `platform_uninit_timer()`；`app__aboot__aboot.c:1299–1307` 为 kernel entry 前 platform cleanup、cache/MMU cleanup。它们帮助解释调用含义，**本机 disable 结论以实际 ABOOT 指令为依据**。

另在 `0x88f0ed4c..0x88f0eda8` 与 `0x88f0edac..0x88f0ee28` 看到 ABOOT 的 GPT 延时流程，包含清零、使能、轮询 COUNT、再关闭/清零。它们说明 ABOOT 会主动管理 GPT，也不能支持“GPT 一定会在交接后持续运行”的假设。

**掩码差异必须保留**：ABOOT 停机实际等待 STATUS **bit0**，installed Linux APQ8064 的 DGT 对象实际使用 **bit2**，GPT 使用 bit10。这是两个固定二进制的不同事实，尚无证据可把它们解释为同一位或互相覆盖；不能将 ABOOT 的 bit0 直接当成新 provider 完整初始化的等待判据。

## cnt1 结果与下一功能步

只读 `aries.xnu_timer=cnt1` 已在真实路径完成三条 CP15 读和主动 UDF，九行符合冻结判据：PC/LR=`840003C0/840003C4`、PRE=CPSR=`60000193`、R0=`FF75AD8F`、R1/R2=`00000000/00000000`。R0 是原始 CNTFRQ，R2:R1 是两次 CNTPCT 的 u64 模差；两份原样本没有保存。镜像 SHA、完整判据和恢复记录见 [aries-xnu-timebase.md](aries-xnu-timebase.md) 与 [chronology.md](chronology.md)。

这一结果未观察到采样间隔内计数变化，不能据此证明计数器永久停机或硬件缺失。模差非零也只能证明样本不同，不能排除倒退、重置或回绕，更不能独立校准频率。Hyp/安全世界截获或纯 HANG 可能不到达现有 Undefined/Abort 报告器；没有新报告不能作为访问成功或硬件缺失的证据，当前没有独立 watchdog。下一步不默认追加 generic timer 元数据/原样本诊断轮，直接收敛一个有界 DGT clock 功能候选。

### 最小 DGT provider 的受限设计

以下设计已实现为 [dgt1 有界功能候选](aries-xnu-dgt-provider.md)，并完成本次早期窗口的真机验收；判据、原始报告及边界以该专题为准：

1. 只实现 DGT 一种源。在已审计的空 L1 slot 加入 timer MMIO 映射，guard 原描述符与访问属性；不复用 Linux VA。
2. 依据 installed Linux，向 local CLK_CTL 写 `3`，依次写 `ENABLE=0`、`CLEAR=0`、`MATCH=0xffffffff`，以 local STATUS mask `0x4` 检查等待，再 `ENABLE=1`。原 Linux 的一次无限等待必须改为固定上限并在耗尽时报告失败。读回 divider/enable、每步额外等待或屏障属于候选保护措施，应单列其设计依据，不能声称原 Linux 每写一步都等待。
3. 从 CPU0/global COUNT PA `0x0208a028` 读取，保留上文两读加五组三读的稳定化顺序；稳定化耗尽、STATUS 超时、配置读回不符、原始计数在有界窗口内不变化均交付失败。local 控制与 global 读取是否在本次交接状态对应同一计数源，仍由候选验证。
4. 仅在 boot CPU0、实际确认 CPSR A/I 屏蔽位、无休眠的受限窗口（FIQ 路由仍未验证），将 raw32 的 modulo 差累加为 u64，再乘 `4` 返回 27 MHz 单位；读取间隔和总验证窗口须远小于 DGT 约 `636` 秒的 32-bit 回绕周期。GPT 的 32-bit 回绕约 `36.4` 小时仅作对照，本轮不实现 GPT。
5. 在 CPUData 初始化清零 `+0x74..+0x80` 之后安装 `+0x80` clockread 回调，返回完整 `r1:r0` u64 epoch；回调必须保存 AAPCS 要求的寄存器。实际 `0x80008008 BXNE r2` 会直接返回 caller，绕过默认 CPUData `+0x50/+0x54` offset，因此不能期待原版自动再加 offset。
6. 原 helper 输入与回调单位配套设置 `27000000/1`。`6750000/1` 和 `27000000/4` 均得到原版 `usec_divisor=6`，不能精确表达每微秒 6.75 tick；raw64×4 与 `27000000/1` 对应 `sec_divisor=27000000`、`usec_divisor=27`、ns 比例 `1000/27`。完整契约见 [aries-xnu-timebase.md](aries-xnu-timebase.md)。

该受限 provider 只覆盖读取时钟。get/set-decrementer 的 CPUData `+0x74/+0x78` 与默认 `CNTV_TVAL`、enable 路径的 `CNTV_CTL/CNTKCTL` 仍需另行替换；不能在尚未实现这些路径时继续进入正常中断初始化。完整 GIC、timer IRQ/FIQ、SMP、休眠与持续时钟服务均不在本轮验收内。

### provider 追加页的早期寿命

固定 Mach-O 的最后一段 `__PRELINK_INFO=[0x81342000,0x813f4000)`，因此候选代码页可追加在 `[VA 0x813f4000,0x813f5000)` / `[PA 0x853f4000,0x853f5000)`，页末距离 table PA `0x85400000` 仍有 `0xb000`。原 A32 `0x80007204..0x80007228` 按候选 48 MiB 内存窗口建立线性 section，`L1[0x813]=0x85310402`，XN=0；该 VA 使用已有线性代码属性，不需要另建指向同一 PA 的非缓存代码别名。builder 仍须保护原 flat end、追加页大小/物理不重叠及该 L1 描述符。

原 A32 `0x800071a0..0x800071c0` 清零的是从 `topOfKernelData=0x85400000` 起 `0x2800` words，即 `[0x85400000,0x8540a000)`；原 BSS/common 的最高 end 为 `0x80456b24`，均不覆盖追加页。另用同版原始 `arm_init 0x800d6151`、候选零树 boot_args、入口 SP `0x803e6fb0` 完整执行到 `0x800d6416` 前，未跳过 callees：host Unicorn trace 为 958 条指令、515 次内存写，写入包络 `[0x803d5c98,0x80454bf4)`，追加页 4 KiB canary 逐字节不变；其中 `0x800d6362` 的 bzero 仅写 `0x80408dd0` 起 4 bytes。主体 `0x800d63ba/0x800d63be/0x800d63c2` 仅读取 TTBR0/TTBR1/TTBCR。这支持当前早期截断窗口的代码存活性，**不模拟 Krait MMU/cache，也不证明后续 `arm_vm_init` 或 allocator 会保留未登记追加页**。

### 原 helper 返回后的最早停止边界

固定 XNU 在 `0x800d6416` 从 clock-info `+0x24` 取频率，`0x800d6418` 存 `[sp,#0x34]`，`0x800d641a..0x800d641e` 构造 denominator=`1` 与参数指针，`0x800d6420 BL 0x800de7d0` 调用原版 helper。**最早返回 hook 为 `0x800d6424`**，原始连续 8 bytes 是 `MOVW r0,#0xcb0a` / `MOVT r0,#0x2b`；改写必须核对这些原字节，精确保留调用前后寄存器/flags 约定。

`0x800d643e` 已开始调用 boot-argument parser `0x8036e4f4`，该后续路径尚未验证。候选应在 `0x800d6424` 截断：setup 先经原 `_mach_absolute_time=0x800dea20`（经 veneer 到 `0x80007ff8`）完成两次样本与单位检查；原 helper 真实返回后，再由自有 hook 调用原微秒消费者 `0x800dea24` 完成第三次回调与逆算检查，验证 clockread 回调、27 MHz 单位和换算一致，最终交付一次完整报告并停止，不进入 parser 或默认 generic timer enable。函数是否返回和消费者是否正确，必须用候选自身可失败的报告字段分别验证，不能由无 panic 推断。

上述静态证据支持的受限功能候选已由 dgt1 真机 21 行验收通过；原 helper 返回及读取/单位/微秒消费者闭环成立。它仍不等于频率已在真机独立校准、正常中断已工作或完整 `arm_init` 成功。
