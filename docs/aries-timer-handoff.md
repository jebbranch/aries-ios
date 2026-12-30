# Aries timebase：同机 timer 与 ABOOT 交接审计

## 当前结论与证据边界

exc3 已在真机报告 timebase panic 的原始实参 `R1=00000000`、`R2=00000001`；它们与同版本零 DeviceTree 输入的离线结果一致。该结果定位了无效输入，没有验证实际计数器或其频率。完整异常记录见 [aries-xnu-exception.md](aries-xnu-exception.md)。

本轮只读审计保存的 installed Linux 与 ABOOT，得到以下结论：

1. 同机 Linux 包含 Qualcomm GPT/DGT 的读取和初始化代码，能从实际二进制核对寄存器映射及额定频率；DGT 的初始化频率为 `6,750,000`，GPT 的初始频率字段为 `32,768`。
2. **同机 ABOOT 在跳入 kernel entry 前明确关闭并清理 DGT。** 不能假设 LK 的计数器仍在运行，也不能只把 XNU timebase 分子填成 `6750000` 就判定已修复。
3. 保存的 Linux 配置未启用 `CONFIG_ARM_ARCH_TIMER`。这说明这个内核没有通过该驱动使用 ARM architected timer，**不证明 Krait 没有实现、没有暴露或不能访问相应 CP15 寄存器**。
4. 现有证据没有验证 XNU 交接时 GPT/DGT 的当前计数、使能、时钟或中断状态，也没有验证 CP15 architected counter 的可访问性与递增行为。

截至本轮，用户手动恢复后已核验 Android boot ID `e295ebe6-6757-4b48-bb43-bbc0a70c6472`。这是手动恢复结果，不是 candidate self-report。本项离线调查没有新增 RAM boot，累计仍约 **37 次**；没有提权、timer MMIO 写入或分区写入。

## 固定输入与地址模型

所有二进制均为此前已获准保存在本地的副本，本轮没有新增设备采集。它们位于被忽略的 `out/`，不提交、分发或上传。

| 本地输入 | SHA-256 / 地址模型 |
|---|---|
| `out/display-research/installed-linux.Image` | `5a50c3142acde06b576b05ba8bf5df2cbfb4a9e973192a32b97a5d80060c18db`；Image VA base `0xc0008000` |
| `out/display-research/installed-linux.config` | `baa51f513c002ecd05b69f6807381ab3f75f2f5246c15728d40d4ed8fe4dc7bf`；由同一 stock boot 的 IKCONFIG 提取 |
| `out/display-research/installed-linux.kallsyms` | 由该 Image 恢复的本地符号表，符号边界用于定位，再用实际指令和数据字核验 |
| `out/display-research/installed-aboot.bin` | `fe8d8bb01f7716b39706219df72603c46a0edc0da727865911ddc0448327c3b6`；4,194,304 字节 |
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

单独的 `gpt_hz` 数据字 `0xc10575f4` 也为 `32768`。这些是初始镜像字段，不是当前寄存器状态。

### 初始化和读取路径

| Image VA | 实际指令/数据与行为 | 结论边界 |
|---|---|---|
| `0xc0f09cb4` | literal word `0x0066ff30` = `6750000` | 初始化器使用的 DGT 额定频率 |
| `0xc0f09818` | 将 `0x1000` 写入 `global_timer_offset` | 该 SoC 初始化分支建立 timer0 偏移；不是 ABOOT handoff 状态 |
| `0xc0f09824` | 将 `6750000` 写入 DGT 对象 `+0x108` | DGT frequency 字段初始化 |
| `0xc0f09828` | 向 Linux VA `0xfa000034` 写 `3` | DGT divider 初始化，对应 PA `0x0200a034` |
| `0xc011d760..0xc011d77c` | 读取 `global_timer_offset`；计算 `regbase + global_timer_offset * global + 4` 并加载计数 | `global=1` 时走 timer0 映射 |
| `0xc011d784..0xc011d7d4` | 依 timer 标志连续两次/三次读取，判断读数差或顺序并有限次重试 | 存在读取稳定性处理，不应无条件删成一次 `LDR` |
| `0xc011d858..0xc011d85c` | 选择 DGT 对象、`global=1`，调用通用读取器 | `msm_dgt_read` 的未停机分支 |
| `0xc011d8bc..0xc011d8c8` | 选择 GPT 对象、`global=1`，调用通用读取器 | `msm_gpt_read` 的未停机分支 |
| `0xc011daa8..0xc011dab8` | 选择 DGT 对象、`global=1`，尾调用通用读取器 | 低层 current-timer 使用 DGT，不等于默认 clocksource 选择 DGT |

结合实际对象和该初始化分支，Linux 的 global GPT COUNT 对应 PA `0x0208a008`，global DGT COUNT 对应 PA `0x0208a028`。本地 board 源码 `out/display-research/linux/msm_iomap-8064.h:35–39` 独立声明 TMR PA `0x0200a000`、TMR0 PA `0x0208a000`、各 4 KiB，与 installed Image 映射一致。**这仍不提供当前 XNU 页表映射或可安全读写的运行时证明。**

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

## 下一步：先测 CP15 counter 能力，不写 timer MMIO

本轮调查已识别 DGT 停机事实；在没有验证计数源前，直接修改 clock 参数会把停机位置向后移动，却无法说明时间服务正确。另一方面，Linux 未启用 architected-timer 驱动并不排除硬件能力，值得用能报告异常的既有路径直接验证。

下一轮候选计划复用已验证的 guarded post-MMU 路径和异常报告器，只读 `CNTFRQ` / `CNTPCT`，采集频率寄存器与两份计数样本，再用受控 UDF 交付观测结果；不写 GPT/DGT 及其他 timer MMIO。其具体 marker、镜像 SHA、寄存器到报告字段的映射、指令 PC 和完整冻结判据必须在构建与离线验证后另行写入，不能从本页计划推断已经完成或已经上机。

需要区分以下结果：

- 若寄存器访问产生 Undef/Abort，保留异常 PC 与状态；这能否定该执行环境下此次访问的可用性，不能单凭一次异常宣称整个硬件没有计数器。
- 若读取成功但两样本相同，只能记录该有限采样间隔内未观察到变化；不能独立证明计数器永久停机，需结合取样间距、权限、停钟和探针保存状态解释。
- 若读取成功且两样本的 u64 模差非零，只证明本次访问条件下两样本不同。模差也可能包含倒退、重置或回绕，不能据此证明持续前进或单调性。`CNTFRQ` 的读数还可能为零、由固件配置或与真实计数速率不符，**不直接采纳为真实 Hz，不据此宣称频率已校准或 XNU timebase 已工作**。
- 若访问被 Hyp 或安全世界截获，或出现纯 HANG，控制可能不到达现有 Undefined/Abort 报告器。没有新报告不能区分这些情况，也不能作为读取成功或硬件缺失的证据；当前没有独立 watchdog。
- 后续若考虑 GPT/DGT，应另行冻结其映射、初始化、只读验证与失败退出判据；不能照搬 ABOOT 的无限状态等待循环。DGT 在 6.75 MHz 下的 32-bit 回绕约为 636 秒，GPT 在 32,768 Hz 下约为 36.4 小时；64-bit 扩展、SMP、休眠和 timer interrupt 都仍需适配。

当前没有验证任何新计数器或时钟适配。完整 `arm_init`、平台中断/定时器初始化和 iOS 用户态的状态不因本次静态调查而改变。
