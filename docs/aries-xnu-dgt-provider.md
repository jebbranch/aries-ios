# dgt1：最小 DGT clock provider 的有界功能候选

本候选将硬件配置、真实计数读取、单位归一、CPUData 回调、原版 timebase helper 和微秒消费者作为一个功能步。它替代默认追加 generic-timer 元数据探测的做法；`cnt1` 的零差结论仍保持原边界。**本页保留上机前冻结实现与判据；dgt1 的 21 行真机报告全部通过，原版 helper 返回及微秒消费者闭环已验证。**

## 固定实现

- 源 kernelcache SHA-256：`bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`。
- 唯一输入 marker：`aries.xnu_timer=dgt1`。这是 boot header 输入，不是执行证据。
- provider 页追加在原 flat image 的 exclusive end：VA `0x813f4000` / PA `0x853f4000`，末端 PA `0x853f5000`，不进入 `0x85400000` 起始的 bootstrap tables。
- 保留原线性映射属性；post-MMU 检查必须同时确认 L1 `[0x813]=0x85310402`（可执行）以及新增 `[0x020]=0x0201041e`（强序、shareable、privileged RW、XN）。不新增可执行 NC 别名。
- CPUData 的 `+0x80` 在运行时初始化中清零后，才在 `0x800d6416` hook 中安装 VA `0x813f4700` 的 A32 回调。thread / CPUData 必须对齐且落在已知线性窗口，原回调必须为零。
- setup 保留原通用寄存器与 APSR，复现被替换的 `ldr r0,[r2,#0x24]; str r0,[sp,#0x34]`，回到 `0x800d641a`。原版 `0x800d6420 BL 0x800de7d0` 保留。
- helper 返回到 `0x800d6424` 后截断，核验原版输出，并调用原版 `0x800dea24` 微秒消费者。不会进入 `0x800d643e` boot-argument parser 或后续架构 timer enable/decrementer 路径。

原路径 958 条指令 / 515 次写的离线 trace 仅在 `[0x803d5c98,0x80454bf4)` 写入，追加页 canary 未改变，bootstrap table alias 未被改写；初始 A32 table 清零范围为 PA `0x85400000..0x8540a000`。这只支持本候选到 `0x800d6424` 的早期窗口，不能替代后续 allocator / `arm_vm_init` 对追加页保留性的验证。

## DGT bank 与写入范围

地址及顺序依据同机 installed Linux 和 ABOOT 的独立审计，见 [timer handoff](aries-timer-handoff.md)。本候选只写 local bank，读 global COUNT；不会为了“保持与 ABOOT 一样”沿用其 bit0 等待掩码。

| 寄存器 | PA / VA | 本候选行为 |
|---|---|---|
| MATCH | `0x0200a024` | 写 `ffffffff` |
| local COUNT | `0x0200a028` | 只读，保存两次参考值 |
| ENABLE | `0x0200a02c` | 写 `0`，配置完成后写 `1`，低两位读回应为 `1` |
| CLEAR | `0x0200a030` | 写 `0` |
| CLK_CTL | `0x0200a034` | 写 `3`，低两位读回应为 `3` |
| STATUS | `0x0200a088` | 检查 installed Linux 的 DGT `BIT(2)`，每次最多 65,536 次读取 |
| global COUNT | `0x0208a028` | 稳定读取、private epoch 的实际计数源 |

配置按 `ENABLE=0 → CLK_CTL=3 → CLEAR=0 → MATCH=ffffffff → DSB → 等待 bit2 清除 → disable 读回 → ENABLE=1 → DSB → 等待 bit2 清除 → enable/divider 读回` 执行。没有 GIC、GPT、global bank 控制寄存器写入，也没有 `CNTV_CTL` / `CNTKCTL` / architected counter 指令。总线事务自身发生不可恢复挂起仍无独立 watchdog。

稳定读取使用 Linux 已有的双读 / 最多五组三读算法，总数最多 17 次；若不能收敛，本候选报错，不把 Linux 的 warning 后最后一个值当作成功样本。

## 统一时间单位

参考配置的额定 raw DGT 为 6,750,000 tick/sec。回调维护 `u64 accumulated_raw += (raw-last_raw) mod 2^32`，输出完整 `u64 accumulated_raw × 4`，因而向 XNU 提供 27,000,000 逻辑 tick/sec。`gPEClockFrequencyInfo+0x24` 只在配置、安装、两次真实 dispatch 和单位交叉检查通过后写为 27,000,000。

这不是把硬件设置为 27 MHz，也不是凭空填入一个可绕过 guard 的频率。原版 helper 的预期输出为：sec divisor `27000000`、usec divisor `27`、ns numerator/denominator `1000/27`。同一候选调用两次原版 `mach_absolute_time`，再经原版微秒消费者第三次调用回调。

范围只限 boot CPU0、无休眠的早期窗口。请求屏蔽 A/I/F 后，必须实际读回 CPSR 确认 A/I 均置位，否则在 timer 写入前报错 `D`；F mask 是否可写仍由安全态决定，FIQ 路由尚未验证。回调遵守 AAPCS，保存 r4-r11；它直接返回完整 u64，使用 private epoch，因原 `+0x80` 直接 BX 路径绕过 CPUData `+0x50/+0x54` offset。读取间隔必须远小于 raw32 约 636 秒的回绕周期。尚无独立频率校准、SMP、睡眠恢复或中断语义。

## 上机前冻结的集中报告

21 行均为标签加八位十六进制，不以早期 banner 或 `fastboot boot OKAY` 为成功证据。数据使用已验证的 NC framebuffer 尾页 `0x902a2000`，模板使用 `+0x100..+0x3a0`，集中报告专用栈顶 `+0x900`；与异常 record `+0x980`、异常模板及紧急栈不重叠。自然异常仍走既有九行 UND/ABT/PANIC 报告。

| 行 | 完整成功条件 / 含义 |
|---|---|
| DGT1 | `00000000`（错误码为零） |
| STATE | `00000006`（消费者验收后的终点） |
| STATUS | bit2 为零，其他位原样保留 |
| ENABLE | 低两位为 `1` |
| DIV | 低两位为 `3` |
| RAW A / RAW B | 两次回调各自保存的 raw32，令 `d=(B-A) mod 2^32`，要求 `0<d<2^31` |
| RAW LA / RAW LB | local COUNT 参考样本，不要求与 global 同时刻相等 |
| TICK AL / AH / BL / BH | 两次原版 `mach_absolute_time` 得到的完整 u64；要求 `(B-A) mod 2^64 = d×4` |
| SEC D | `019BFCC0`（27000000） |
| USEC D | `0000001B`（27） |
| NS N | `000003E8`（1000） |
| NS D | `0000001B`（27） |
| TIME S / TIME US | 原版微秒消费者输出，US 小于 `000F4240`（1000000）；内部另要求 `0 <= third_ticks-(S×27000000+US×27) < 27`，误差小于一微秒；不是外部校准 |
| RETURN | `800D6424`，只能由原 helper 返回 hook 写入 |
| READS | `00000003`，两次 `mach_absolute_time` 加一次微秒消费者 |

上述数值、非零变化、单位关系及 helper 输出同时符合才称“受限 clock provider 功能闭环通过”。它仍不证明真实频率精度、长时间单调性、完整 `arm_init`、GIC/decrementer 或 timer 中断可用。

错误码固定：`1` 非 CPU0；`2` disable/clear/match 等待超限；`3` disable 读回不符；`4` enable 等待超限；`5` enable 读回不符；`6` divider 读回不符；`7` COUNT 稳定读取失败；`8` thread/CPUData 无效或 callback 非零；`9` 零变化或大幅倒退/重置歧义；`A` 逻辑单位关系失败；`B` 原 helper 输出不符；`C` 微秒消费者/调用次数/逆算不符；`D` CPSR A/I 屏蔽位读回不符。保留同屏的阶段和原始状态，不改判据、不自动重发。

## 构建与本轮执行边界

```sh
PYTHONPATH=out/review-boot-inputs-deps python3 tools/build_kernel_mmu_probe.py \
  out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  --screen-profile out/display-research/aboot-command-profile.json \
  --xnu-console --xnu-exception-report --exception-registers \
  --dgt-clock-provider -o out/boot-probe/aries-xnu-clock-dgt1.img
```

上机前运行完整本地 preflight、真实指令仿真和固件调用链重放、inspect/逐字节保留及可复建检查；最终 hash 随验收记录落本页和 chronology。设备顺序保持：绑定 serial `433a63de` 的 Android 身份核验 → wrapper product=`MSM8960` → 同轮独立 stock RAM boot 与新 boot ID/启动完成核验 → 同一 guard 下 dgt1 一次 → 保存集中报告 → 用户长按电源恢复 Android → 核验新 boot ID 和启动完成。必要时 Vol Down + Power 进 fastboot；不刷写任何分区。


## 最终产物与离线验收记录（上机前）

- dgt1 镜像：`out/boot-probe/aries-xnu-clock-dgt1.img`，27,858,944 bytes；SHA-256 `8d3df2806ab07a1513928881c6c0e7c2c2facc5beeafcda31fe0d991f9b621e3`。
- 同轮 stock 输入 SHA-256：`fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
- 独立复建逐字节相同；inspect 确认 v0、page 2048、kernel `80208000`、ramdisk `82200000`、tags `80200100`、有效 ID / padding；原 stock kernel、section padding、ramdisk 及其 padding 保留，原 cmdline 仅追加完整唯一 marker。产物核验：`out/boot-probe/dgt1-final-artifact-verification.json`，构建 manifest：`out/boot-probe/aries-xnu-clock-dgt1.json`。
- Python / shell 语法、ARMv7/Krait 交叉编译、provider 汇编与无 relocation 检查、反汇编、固定 kernelcache / 启动输入 / clock 契约审计通过。独立代码与原固件调用点审阅未发现阻塞项。

这里的 27 MHz 是参考配置与 raw×4 对应的逻辑单位，没有独立外部频率校准。仅 RAW A→B 显式排除零变化和大幅倒退/重置歧义；epoch→A 与 B→第三样本没有独立重置检测。即使本候选通过，也不能扩展为长期单调性或持续时钟服务证明。

离线准备阶段尚未对本候选发送设备命令，累计当时约 39 次 RAM boot；最新已核验的 Android 恢复 boot ID 属于 cnt1 轮 `3fa96138-2659-4242-b944-de40ca4a9904`，本轮不会将其借作新 stock 或候选结果。


最终验收：**96 项测试全部通过、无跳过（5.540 秒），其中 DGT 19 项**；包含实际 A/I 拒绝、F 位为零可接受、setup 现场及 r12 保留、u64 回绕与稳定读取上限、错误路径、微秒逆算边界及完整 21 行栅格绘制。日志 `out/boot-probe/dgt1-final-tests.log`。

从上述最终 SHA 镜像提取 prefix / payload 后，实际执行原 `mach_absolute_time`→CPUData dispatch→provider 两次→原 timebase helper→原返回点 `800D6424`→原 microtime→provider 第三次；普通样本与 raw32 回绕样本均到达集中报告入口 `DGT1=0 / STATE=6 / READS=3`，未执行 CNTPCT fallback。普通合成输入输出 `1s+2us`、逆算余 26 ticks；回绕合成输入末样本 `0066FFAB` 输出 `1s+56us`、余 4 ticks。原函数范围已与固定源逐字节核对；timer 写入仅预期五次。可复跑脚本 `out/boot-probe/replay_dgt1_firmware.py`，结果 `out/boot-probe/dgt1-provider-firmware-integration.json` 精确绑定最终 SHA。以上仍为主机合成 MMIO，不是硬件频率或真机返回证据。


## 本轮 stock 对照已通过

实现与判据已提交 `dc757c5`。用户确认现在可观察后，绑定目标身份、wrapper product=`MSM8960` 启动一次固定 SHA stock；核验新 boot ID `7184f6c1-fa06-49d3-8578-bc5e56029206`、`aries` / 两种 serial `433a63de`、`sys.boot_completed=1` 和原 kernel/cmdline。同轮 stock gate 通过，累计约 40 次 RAM boot；dgt1 尚未启动。证据 `out/boot-probe/dgt1-round-stock-android.json` 与同轮 stock dispatch/fastboot 日志配对。


## dgt1 dispatch 阶段记录

上述同轮 stock gate 后，再核验 `aries`、两种 serial、stock boot ID 与启动完成；最终镜像 SHA、marker 和固件重放配对无误，经 wrapper product=`MSM8960` 仅 RAM boot 一次 dgt1，Sending/Booting 均 OKAY。累计约 41 次 RAM boot。日志 `out/boot-probe/dgt1-round-candidate-fastboot.log`，摘要 `dgt1-round-candidate-dispatch.json`。

**dispatch 阶段当时仅确认 ABOOT 接受，尚无实际集中报告，未判定功能闭环或 helper 真机返回。** 保留画面供用户拍照或抄录；自然异常仍按九行原样记录，只有旧画面/启动标签同样不能推断后续执行。未取得观察前不自动重发，不重启。恢复仍由用户长按电源，必要时音量下＋电源进入 fastboot；恢复 boot ID 将另行核验，不作为候选自行返回证据。


## 真机结果：受限 clock provider 功能闭环通过

用户提供完整屏幕照片，以下 21 行原样转录；与本轮最终镜像 SHA `8d3df2806ab07a1513928881c6c0e7c2c2facc5beeafcda31fe0d991f9b621e3` 及 stock boot ID `7184f6c1-fa06-49d3-8578-bc5e56029206` 配对：

```text
DGT1:     00000000
STATE:    00000006
STATUS:   00000001
ENABLE:   00000001
DIV:      00000003
RAW A:    00000017
RAW B:    000003E4
RAW LA:   0000001C
RAW LB:   000003E9
TICK AL:  00000038
TICK AH:  00000000
TICK BL:  00000F6C
TICK BH:  00000000
SEC D:    019BFCC0
USEC D:   0000001B
NS N:     000003E8
NS D:     0000001B
TIME S:   00000000
TIME US:  00000097
RETURN:   800D6424
READS:    00000003
```

**全部符合上机前冻结判据。** `STATUS=1` 的 bit2 为零，bit0 不在本候选等待判据内，不能改用 ABOOT 的 bit0 掩码否定本次结果。global raw 差 `0x3cd=973`，两次原 `mach_absolute_time` 的 u64 差 `0xf34=3892=973×4`；local raw 差同为 973，仅为顺序读取的一致参考，不证明两 bank 同时刻同步。helper 四个输出为 `27000000/27/1000/27`；`RETURN=800D6424` 证明原 helper 返回，`READS=3` 包括微秒消费者的第三次回调。`TIME S=0`、`TIME US=0x97`，即 151 微秒；`STATE=6/error=0` 还表明第三样本逆算在设备内部通过。第三份 raw/ticks 未显示，不事后重建精确值。

本轮已在真机证明：local DGT 配置及读回、有界 COUNT 读取和样本变化、private u64 / ×4 单位、CPUData 读取回调、原版 timebase helper 返回及原版微秒消费者的受限闭环。仍不证明独立频率校准、长期单调性、FIQ 路由、中断/decrementer、SMP、休眠或完整 `arm_init`。

原照片仅保存在本地 `out/boot-probe/dgt1-round-screen.png`，SHA-256 `c77fda50cb0a26da030175a359d2457b21d12de0a795b88246553ef5cc6b7300`；原样值及逐项算术核对在 `out/boot-probe/dgt1-round-observation.json`，不提交照片或固件。

用户随后表示设备正在重启。仅使用绑定 serial 的普通只读 ADB 核验恢复：`aries/MI 2S`、两种 serial `433a63de`、新 boot ID `c89e7a21-af41-47c2-af29-3b7aeca73e32`、`sys.boot_completed=1`、原 kernel `3.4.113-perf-gd0a163f` 与完整 cmdline。证据 `out/boot-probe/dgt1-round-recovery-android.json`；这是用户手动恢复，不是候选自行返回。没有重发候选，累计仍约 41 次 RAM boot。

下一功能步 [vm1](aries-xnu-vm-bootstrap.md) 已真机通过：保留本页 dgt1 模式，透明续行原空输入 parser 与早期 VM 初始化，到 `0x800d8710` 集中验收双页 ROX、实际映射、内存状态与 callback，21 行均符合冻结判据并已手动恢复 Android。原 decrementer `+0x74/+0x78` 和 `CNTV_CTL/CNTKCTL` enable 尚未替换，不能直接移除该新终点进入正常中断初始化。
