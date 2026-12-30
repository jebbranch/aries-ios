# Aries XNU early-stop report

状态：**und2 六行真机自测通过，exc2 捕获 timebase constant 校验失败的真实 PANIC；新增原始 R0/R1/R2 行的 und3 已通过本轮九行冻结自测，用户手动恢复后的身份、新 boot ID 和启动完成均已核验；随后 exc3 已取得 PANIC 九行并确认 timebase 实参 `0/1`，用户手动恢复后的身份和启动完成已核验**。und1 的完整固定 CPSR 判据仍未通过。目标是先让故意异常自证可读，再运行真实路径取得故障记录；不逐调用追加静态屏幕停点。离线准备后用户确认可以看屏幕，本轮独立 stock RAM 正对照已核验身份、新 boot ID 和启动完成，随后 und3 经相同 serial/product guard RAM boot；累计约 37 次 RAM boot，异常候选已发起 5 次。

## und3/exc3 本轮候选与上机前九行冻结判据

新增开关 `--exception-registers` 从入口已保存的 frame `+8/+12/+16` 复制原始 R0/R1/R2 到 record `+48/+52/+56`，分别格式化并显示，不解引用这些值。真实 exc3 的 timebase 输入和失败 guard 保持与 exc2 相同；这一步先核验实际输入，不填入未经板级验证的频率。

| 本地产物 | 完整输入 marker | SHA-256 |
|---|---|---|
| `out/boot-probe/aries-xnu-exception-und3.img` | `aries.xnu_exception=und3` | `60e48bd61e98738a07b70d87367224c2c10038d446150480df130948beeb836e` |
| `out/boot-probe/aries-xnu-exception-exc3.img` | `aries.xnu_exception=exc3` | `f555fbad411a785c6a0e5430defb16d927735637e440f45adf1b54a38a4ff23f` |

**以下判据在上机前冻结，und3 必须完整通过九行：**

```text
UDF PRE: XXXXXXXX
PC: 8400058C
EXC LR: 84000590
CPSR: XXXXXXXX
FSR: N/A
FAR: N/A
R0: 01234567
R1: 89ABCDEF
R2: 13579BDF
```

两处 `XXXXXXXX` 必须是完整八位十六进制且逐位相同，不预设 F 位。R0/R1/R2 是 UDF 前用不改 flags 的 MOVW/MOVT 写入的三组不同值；PRE 快照与异常 SPSR 仍走独立保存路径。所有九行必须被实际覆盖绘制且可读；任一缺失、旧画面或数值不同均不通过，不能因 PC 相对 und2 移动而使用旧判据。

本轮完整离线 preflight 为 60 项测试通过、无 skip，包含所有异常入口的原始寄存器保存、三个不同数值组合、完整九行 framebuffer、只读向量页、MMIO 顺序和最大 104-byte 栈检查；另实际执行 guarded callback，确认清 lock/PRE、写三组值、MRS/STR 与 UDF 地址。Python/shell 语法、Krait 交叉编译、reporter ELF 无 relocation/反汇编、固定 kernelcache 审计均通过。新增启动输入 CFG 的九项边界测试也纳入这 60 项；同版零树重放和六处后续直接 panic 条件见 [启动输入审计](aries-xnu-boot-inputs.md)。独立复建两镜像逐字节相同：每份 image 27,854,848 字节，kernel 26,099,712 字节；page 2048、kernel `0x80208000`、ramdisk `0x82200000`、tags `0x80200100`、ID 正确，原 cmdline 参数和 stock zImage、padding、ramdisk/trailer 保留。核验摘要 `out/boot-probe/exception-v3-image-validation.json`。

und3/exc3 的 patched XNU payload 完全相同。exc3 的 4 KiB loader prefix 与已上机 exc2 逐字节相同，无故意 UDF；两者 kernel 内的 900 个差异字节全部位于 vector/reporter page（kernel offset `[0x4f4000,0x4f5000)`），其余不变。未加新开关时，und2/exc2 reporter 字节及历史模式保持不变。

下一轮仍按：恢复路径/设备身份核验 → 独立 stock RAM 正对照并取得新 boot ID/启动完成 → und3 九行自测 → 用户手动恢复 Android 并核验身份/新 boot ID → 无注入 exc3。在九行自测通过前不运行 exc3。每次仅绑定 `433a63de`，fastboot 先经 wrapper 核对 `MSM8960`，无提权或分区写入。

exc3 需完整记录 type、PC、LR/EXC LR、CPSR、FSR、FAR、R0、R1、R2 及该镜像 SHA。若仍是同一 PANIC/PC `80026D80`/LR `800DE88B`，R0 可与静态 fmt 地址 `80399293` 交叉核对，R1/R2 才按同版调用点解释为 numerator/denominator。**上机前 `R1=0/R2=1` 仅为离线模型预测，不是真机通过门槛；本轮实测结果另记下文，不追改判据**；不同结果原样保留并重新审计。其他 caller/异常不能照搬该实参解释。纯 HANG 无新报告仍记为未取得现场，完整记录后由用户手动恢复，不自动重启或重复启动。

## und2/exc2 已上机候选与冻结判据

| 本地产物 | 输入 marker | SHA-256 |
|---|---|---|
| `out/boot-probe/aries-xnu-exception-und2.img` | `aries.xnu_exception=und2` | `456c2271531466e6ea5e2deb5c16746fa84b7e692eb9d22331fe53602d2a9c71` |
| `out/boot-probe/aries-xnu-exception-exc2.img` | `aries.xnu_exception=exc2` | `4ecff4a0b62e4753e4ab9723250f4b5ba98dfe3de07db5c2a1ae0b48646128cb` |

两镜像的 patched XNU payload（含完整 reporter）逐字节相同；差异是 shim 的快照/故意 UDF 路径与 header 输入 marker。kernel section 仍为 26,099,712 字节；stock zImage、padding、ramdisk/trailer 保留。新轮设备操作前仍需本地 preflight、设备身份/恢复路径和同轮 stock 对照。

**und2 的六行冻结判据**（在上机前确定）：

```text
UDF PRE: XXXXXXXX
PC: 84000574
EXC LR: 84000578
CPSR: XXXXXXXX
FSR: N/A
FAR: N/A
```

两处 `XXXXXXXX` 必须分别为可读的八位十六进制，并且逐位完全相同；不预设 F 位必须为一。首行不能是 N/A。PC/LR 必须与上列一致，FSR/FAR 必须 N/A；出现固定 banner、错误值或两个状态不同均不通过。

实现：guarded post-MMU callback 同时清 record.lock 与 record+44；在最后 CMP 后，UDF 紧前执行实际 `MRS CPSR → MOVW/MOVT → STR [record,#44]`。四条指令都不改 flags。快照地址 `0x902a29ac`，UDF 位于 `0x84000574`。报告器另一条独立路径从异常 SPSR 保存并显示第四行；首行从预存快照显示，不把其中一个值复制给另一个。自然 UDF 的快照未填写，显示 `UDF PRE: N/A`。

完整 und2 自测通过且用户手动恢复 Android、核对身份/新 boot ID 后，才运行无注入 exc2。其真实故障验收仍需读取完整现场；纯 HANG 无异常输出不能认作完成。候选均停在报告后等待手动恢复，不自动返回 Android。

V2 本地验证为 45 项全部通过，包含 `193/193`、`1D3/1D3`、`193/1D3`、`1D3/193` 四种快照/SPSR 组合；不匹配组合原样显示两份不同数值。实际 callback 从非零 framebuffer 开始，先检查清零，再执行真正 MRS 与存储并验证快照等于 UDF 前 CPSR。两份状态的保存/绘字、readonly vector page、全部 framebuffer 输出字节、MMIO 顺序与最大 104-byte 栈均已检查。`py_compile`、shell 语法、Krait 交叉编译、ELF 无 relocation、同版 kernelcache 审计、镜像 inspect 与逐字节载荷审计通过。原 MMU v3 / console v4 的历史 SHA 未变。**以上为离线证据；本轮 und2 的六行真机读数也已全部满足冻结判据，见下方续接轮记录。**

## und1/exc1 历史候选与冻结判据（保留，不追改）

固定输入：stock image SHA-256 `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`；iPhone5,1 / 14G61 Mach-O SHA-256 `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`。

| 本地产物 | 输入 marker | SHA-256 |
|---|---|---|
| `out/boot-probe/aries-xnu-exception-und1.img` | `aries.xnu_exception=und1` | `7e4062cd0b789e232025aa796b9100e1a5bf38052fe55d87b0415b357f58fd05` |
| `out/boot-probe/aries-xnu-exception-exc1.img` | `aries.xnu_exception=exc1` | `ab06e7246c53d4db5288ccfd757991d1a5f394393f146cffae7b0a6a4a9074ae` |

每个镜像 kernel section 仍为 26,099,712 字节。Header marker 仅是输入，不是执行证据。

1. 完成本地 preflight、核对设备 `433a63de` / `aries`、确认长按电源及 Vol Down + Power / Vol Up + Power 的恢复路径。仅 RAM boot，不写分区，不提权。
2. 同轮先启动 stock repack，记录新 boot ID、serial、cmdline、`sys.boot_completed=1`。它验证 carrier/恢复路径；不证明 XNU 健康。
3. 用户准备观察后启动 **und1**。必须由旧 banner 被以下六行覆盖，且所有数值可读、与预期相符，才能认定这条异常报告通道阳性：

```text
UDF
PC: 84000560
EXC LR: 84000564
CPSR: 800001D3
FSR: N/A
FAR: N/A
```

`0x84000560` 是实际 A32 `UDF #0x5a` 地址；紧前设置确定的 flags 与 A/I/F masks。LR 是 **异常 banked LR**，不是被中断函数的 caller LR。此处 `SPSR=0x800001d3` 表示 ARM / SVC。只出现 UDF 字样、只有旧 banner、不可读数值或错误 PC/LR 都不通过；`fastboot boot OKAY` 不替代这些判据。

4. 用户手动恢复 Android，核验身份、boot ID 与启动完成后，才启动无注入的 **exc1**。它继续原 v4 路径，遇到受覆盖的异常/panic 时覆盖六行。记录完整 type/PC/LR/CPSR/FSR/FAR 与该镜像 SHA。若仍为 `ARM STATE` 且没有报告，结果是“真实停机尚未取到现场”，不能声称一定 panic 或归因于某个调用。
5. 候选停在报告后不自动回 Android。用户长按电源恢复；恢复后的 Android boot ID 属于新开机，不是候选自报。每次结果同轮写回本文、README、AGENTS。

## 实现及地址

构建：

```bash
python3 tools/build_kernel_mmu_probe.py \
  out/boot-probe/installed-android-boot.img firmware/extracted/kernelcache.iphone5.macho \
  --screen-profile out/display-research/aboot-command-profile.json \
  --xnu-console --arm-init-progress --arm-init-cpu-state \
  --xnu-exception-report --exception-registers --exception-self-test \
  -o out/boot-probe/aries-xnu-exception-und3.img
```

当前真实路径去掉 `--exception-self-test`，输出 `aries-xnu-exception-exc3.img`；去掉 `--exception-registers` 则复现已上机的 und2/exc2。历史 und1/exc1 由旧 SHA-1 `5db06a6` 的构建器复现，保留原镜像和 SHA；迁移后的对应 ID 查 [Git 迁移说明](git-sha256-migration.md)。原 MMU v3 与 console v4 不加新开关时保持历史镜像字节不变。

`shim/aries_xnu_exception_report.S` 是独立 4 KiB 页映像。builder 对原向量页 `0x80004000` 的三个原字节及 `Octopus ` / 空白区作保护，只修改 `+0x04/+0x0c/+0x10` 的分支及 `+0x180..+0xfff` 的已确认空白区；reset/SVC/reserved/IRQ/FIQ 槽和原桩保留。代码在 MMU 开启前复制到 RAM，原 loader 在进入 XNU 前执行 I-cache/branch predictor invalidate。

| 内容 | 地址/范围 |
|---|---|
| 高向量页 | VA `0xffff0000` → PA `0x84004000`，原 PTE `0x84004412` |
| Undef / Prefetch / Data entry | VA `0xffff0200 / 0xffff0230 / 0xffff0260` |
| `_panic` / `_panic_with_options` entry | VA `0xffff0290 / 0xffff02c0` |
| 两个 Thumb veneer | VM `0x80004180 / 0x80004190`，LDR.W PC 到各自高地址 A32 入口 |
| 字体 / 只读字符串模板 | 高页 `+0x800/+0x840` 与 `+0xa00..+0xbff`，寄存器模式扩展到 `+0xc5f` |
| framebuffer 映射 | VA `0x90000000..0x902fffff` → PA `0x89100000..0x893fffff` |
| 可写 scratch 页 | VA `[0x902a2000,0x902a3000)` → PA `[0x893a2000,0x893a3000)` |
| record | VA `0x902a2980`，word: lock/type/PC/LR/CPSR/FSR/FAR/type-ptr/FSR-ptr/FAR-ptr/LR-ptr/PRE-CPSR；寄存器模式另有原始 R0/R1/R2 |
| UND / ABT / panic 栈顶 | `0x902a2e00 / 0x902a2f00 / 0x902a3000`，各 256 字节向下增长 |

scratch 在已验证 RGB888 scanout 的**最后 4096 字节**：`720*1280*3=0x2a3000`。不借用所有权未知的内核后方 RAM。首次进入报告器后复制只读模板到 scratch；记录和栈可能使屏幕底部约两行出现杂点，不覆盖顶部报告。每行 31 字符，加 NUL；实际字宽 18 px，总宽 558 px，从 x16 起绘制。原六行从 y16 到 y111，寄存器模式九行到 y159；RGB888 / stride 2160，明确 MDP `0x0510000c=1` → DSB/有界等待 → DSI `0x04700090=1` → 有界等待 → 停机。寄存器模式复制 608 字节模板到 scratch `[+0xa00,+0xc60)`，与 record 和从 `+0xd00` 开始的栈区不重叠。

每个入口自行建立 64 字节 frame，不依赖原 banked SP、CPUData 或 XNU helper。frame 保存 CPSR/SPSR 和 r0-r12、raw LR；绘字再用 40 字节，最大栈深 104 字节。一次性 lock 阻止嵌套异常替换首份 record；如果报告器在首份字段尚未写全时自身故障，只能停机，不能认作完整报告。

post-MMU 检查原五项页表、显示描述符、`SCTLR.V=1 / TE=0 / EE=0 / TRE=1` 及 pinned `PRRR=0x1f08022a / NMRR=0x01210121`，然后清零 scratch 的 lock。真实路径不额外修改 A mask。高向量页在该内存属性重映射下为 Normal WBWA；framebuffer 为 Normal non-cacheable，MMIO 为 Strongly-ordered。不能称高向量页 non-cacheable。

## 现场语义及覆盖边界

- Undef：`SPSR.T=0` 用 `LR-4`，`T=1` 用 `LR-2`；同版原处理器 `0x80005024..0x80005030` 是直接证据。
- Prefetch Abort：PC 为 `LR-4`，读 IFSR / IFAR。
- Data Abort：显示 `LR-8` 并保留完整 DFSR / DFAR。只有精确同步 abort 能把该 PC 当作故障指令；异步/不精确 abort 必须结合 FSR 解释，FAR 也不保证有效。
- 软件 panic：字节保护 `_panic=0x80026d80` 的 `83 b0 f0 b5`、`_panic_with_options=0x80027096` 的 `f0 b5 03 af`，各改四字节 B.W。PC 是确定的 **panic 入口**，LR 是原 caller 返回地址，CPSR 在修改 masks 前捕获并补回入口 Thumb T 位。FSR/FAR 显示 N/A，不冒充本次有效状态。`panic_with_options` 的 fmt 在原 `[SP]`，不把 r0 误当 fmt，也不解引用未知字符串。
- 两个具名 panic 入口不是全部软件停机路径；同版 `0x8002712a` 另有未命名 wrapper，未接管。原 panic/Debugger 依赖 TPIDRPRW/CPUData 的 `+0x59c/+0x5a0`，所以在入口接管，不能等待原输出自己工作。
- **纯自旋、死锁、屏蔽中断后等待、总线永久阻塞，以及报告器自己的映射/显示总线失效，不保证产生同步异常。** 当前没有独立超时中断/调试通道，不能以 UDF 自测推广为覆盖所有 HANG。

## 页表生命周期审计

`0x800d63a4` 的 0x600 字节复制是 `[0x80408af0,0x804090f0)` → `[0x804090f0,0x804096f0)`，与向量页无重叠。

`0x800d6a68` 复制原 16 KiB L1 到 PA `0x85404000`；`0x800d6ac0..0x800d6b0c` 清除 clone 的 48 个槽 `[0x840,0x870)`。随后 `0x800d6ec4 / 0x800d6ed6` 更换 TTBR，`0x800d6eda` 全局 TLBI。这会撤掉旧 `0x84004xxx` identity 和旧 framebuffer `0x851..0x853`。新 `0x900..0x902` 与 MDP/DSI `0x051/0x047`、高向量 `0xfff` 在该 clone/clear 边界逐字保留。

`0x800d7fb8..0x800d7fc0` 将高向量 PTE 从 `0x84004412` 改为 `0x84004612`，设为只读。实现的可变数据/栈因此移到 framebuffer scratch，高页仅执行和读。此审计证明避开这两处已知失效点，不承诺整个后续内核永久保留这些虚拟地址。

## 离线证据与未通过的草稿

`404993f` 保存最初未验证草稿。复核否定了“Undef 统一 LR-4”“FSR/FAR 值可作为类型比较”“外部 renderer + 0x8400 identity 会一直有效”“向量页一直可写”这些假设；其证据和修正已列在上文。迁移 FB 时曾误把 MDP guard 的固定 `0x144` 换成 FB slot offset；独立复核查出，现已固定，并用实际 callback 指令执行验证到 UDF。上述中间版本均未上机。

最终离线检查：44 项测试全过（含 Unicorn 2.1.4 执行实际 A32/Thumb reporter；六条捕获样例覆盖 ARM/Thumb Undef、两种 abort 和两个 panic，检查 record、完整十六进制/补零、六行所有 framebuffer 字节、MMIO 顺序、递归 lock、只读高向量页和栈深；另执行实际 post-MMU guards/banner 到注入点）。寄存器与地址转换由测试合成，等待循环被缩短；这些**不验证 Krait 硬件异常投递、真实 MMU/cache 或显示硬件**。

`py_compile`、两个 shell 脚本 `bash -n`、Krait clang smoke、reporter ELF 无 relocation/反汇编、pinned kernelcache 审计、两镜像 inspect 均通过。Unicorn 已加入 `requirements-ci.txt`；本机隔离安装到 gitignored `out/exception-emulator`，使用 `PYTHONPATH=out/exception-emulator python3 -m unittest discover -s tests -v`。stock zImage、padding、ramdisk 与 trailer 逐字节保留；载荷变化均在声明的补丁范围内。没有候选真机结果，不能标记目标完成。


## und1 本轮设备证据与判据差异

本地验证完成并提交 `5db06a6` 后核验 Android：`aries`、两种 serial 均 `433a63de`、原 boot ID `204acb7e-402a-4c63-865f-cdc5acd1d4f4`、`sys.boot_completed=1`。只读 getvar wrapper 的 inventory 调用补上显式 `-s`，提交 `f27996c`。

执行 `adb -s 433a63de reboot bootloader`，经 `bash tools/fastboot-aries-getvar.sh product` 确认 `MSM8960`，再执行 `fastboot -s 433a63de boot out/boot-probe/installed-android-boot.img`。stock SHA 与上表输入一致；Sending / Booting 均 OKAY。随后同一目标 serial 在新 boot ID `3764371a-43c6-4704-bf6a-47d048995500` 达到 `sys.boot_completed=1`，内核 `3.4.113-perf-gd0a163f`，cmdline 含设备端 `androidboot.serialno=433a63de`。本轮 stock 对照通过，累计约 30 次 RAM boot。原始证据位于 gitignored `out/boot-probe/exception-stock-control-fastboot.log` 与 `exception-stock-control-android.json`。

用户确认“可以看”后，重新核对 und1 SHA-256 为 `7e4062cd0b789e232025aa796b9100e1a5bf38052fe55d87b0415b357f58fd05`，执行 `adb -s 433a63de reboot bootloader`；`bash tools/fastboot-aries-getvar.sh product` 再次返回 `MSM8960`。随后执行 `fastboot -s 433a63de boot out/boot-probe/aries-xnu-exception-und1.img`，Sending / Booting 均 OKAY；日志 `out/boot-probe/exception-und1-fastboot.log`。累计约 31 次 RAM boot。

用户抄录 PC `84000560`、EXC LR `84000564`、CPSR `80000193`，FSR/FAR 均 N/A，另确认第一行 UDF。这证明有可读的注入异常现场，但冻结判据要求 CPSR `800001D3`，实测 XOR `0x40`（FIQ mask），因此 **und1 未通过完整冻结自测**，不事后改判据为通过。原始结构化记录 `out/boot-probe/exception-und1-observation.json`。

最终镜像中的 `0x84000550` 确为 `cpsid aif`，`0x84000558` 为仅写 APSR flags 的 MSR；reporter 原样读取/保存 SPSR 并格式化，独立模拟输入 `80000193` 与 `800001D3` 能分别输出，字体 9/D 也有不同点阵。当前没有发现软件路径清除 F 位的证据；本机 F 位改写受何控制尚不能确认，不能从一位差异推定具体安全寄存器值。

用户手动恢复 Android；仅以 `adb -s 433a63de` 读取验证 `aries`、两种 serial 均 `433a63de`，boot ID `462c769d-9b8d-4666-80f0-82f3fb8cd3f7`，`sys.boot_completed=1`，内核 `3.4.113-perf-gd0a163f`。这是手动恢复，不是候选返回 Android。累计约 31 次 RAM boot，exc1 尚未启动。

下一版将 UDF 紧前的实际 CPSR 快照与捕获的 SPSR 同时显示，预先冻结两者逐位一致的判据，不假设 F 位一定能置一。完成后再安排上机。


### F 位前提复核的外部依据

[ARMv7-A/R DDI0406 C.b 的 SCR/FW 章节](https://developer.arm.com/documentation/ddi0406/cb/System-Level-Architecture/System-Control-Registers-in-a-VMSA-implementation/VMSA-System-control-registers-descriptions--in-register-order/SCR--Secure-Configuration-Register--Security-Extensions)说明：没有 Virtualization Extensions 时，SCR.FW=0 只允许 Secure state 修改 CPSR.F，FW=1 允许任一 security state 修改；含 Virtualization Extensions 时 FW 不限制该写入。[QEMU v7.2.0 cpsr_write](https://github.com/qemu/qemu/blob/v7.2.0/target/arm/helper.c#L9039)也体现这一规则，并处理 SCTLR.NMFI=1 时不能将 F 置一的情况。

这否定“CPSID aif 必然使 F=1”的通用前提，但本机具体 SCR/NMFI 状态未知，不能据此判定实际原因。V2 直接比较实际快照与 SPSR，既保留 und1 未通过冻结判据的结论，也避免把架构条件当作本机事实。


## und2 续接轮：六行冻结自测通过，手动恢复已核验

从上一会话的 fastboot 状态续接，原第二版候选尚未启动。再次完成 45 项单测、Python/shell 语法、Krait 交叉编译、同版 kernelcache 审计、两份镜像 inspect 和三个输入/候选 SHA 核对；独立离线复核确认 und2 的 MRS/STR/UDF 地址、PRE 与 SPSR 的独立来源及 exc2 无注入，与冻结判据一致。没有修改候选字节。

`bash tools/fastboot-aries-getvar.sh product` 再次核验目标 `433a63de` 为 `MSM8960`，随后执行 `fastboot -s 433a63de boot out/boot-probe/installed-android-boot.img`。stock SHA-256 仍为 `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`，Sending/Booting 均 OKAY；日志 `out/boot-probe/exception-v2-resume-stock-fastboot.log`，累计约 32 次 RAM boot。

有界轮询未取得 `433a63de` 的 Android 自报；用户确认手机显示 Android 开机动画或系统界面。以显式绑定序列号的 `adb -s 433a63de devices -l` 只读清单可见 `product:mk_aries model:MI_2S device:aries` 当前使用占位序列号 `0123456789ABCDEF`。没有向该占位序列号发送 shell/reboot 命令，没有改用另一台设备，也没有重发 RAM boot。历史入口 v2 记录过拔插 USB 后恢复序列号的同类现象，见 [入口探针记录](aries-xnu-entry-probe.md)。

用户确认重新插拔 Mi 2S USB 后，`adb -s 433a63de` 恢复；设备自报 `aries`、两种 serial 均 `433a63de`、新 boot ID `49368d25-6659-484f-962f-3953d855c36e`、`sys.boot_completed=1`、内核 `3.4.113-perf-gd0a163f`，cmdline 含 `androidboot.serialno=433a63de`。结构化证据为 `out/boot-probe/exception-v2-resume-stock-android.json`。这次未重启、未重发镜像，只恢复 USB 连接。该阶段 stock 对照通过、用户已确认可观察 und2，随后按下文执行候选。


随后再次核对 und2 SHA-256、同一 stock boot ID 与设备身份，通过 `adb -s 433a63de reboot bootloader` 进入 fastboot，再用只读 wrapper 确认 `MSM8960`，执行 `fastboot -s 433a63de boot out/boot-probe/aries-xnu-exception-und2.img`。Sending/Booting 均 OKAY，日志 `out/boot-probe/exception-v2-resume-und2-fastboot.log`；累计约 33 次 RAM boot。该次启动当时只有 ABOOT 接受证据；下文另记实际六行及自测判定。


用户抄录 `pre 80000193,pc84000574,84000578,cpsr193 剩下俩na`；追问第四行完整八位是否 `80000193` 后，用户确认“是”。六行合并记录如下：

```text
UDF PRE: 80000193
PC: 84000574
EXC LR: 84000578
CPSR: 80000193
FSR: N/A
FAR: N/A
```

**und2 全部六行满足上机前冻结判据，自测通过。** PRE 与异常 SPSR 来自独立路径，实测逐位相等；这验证本次故意 A32 UDF 的捕获/显示，不追溯修改 und1 固定全值判据未通过的结论，也不判定 F 位受控原因。原始抄录和补充确认保存在 `out/boot-probe/exception-v2-resume-und2-observation.json`。

用户随后确认“正在重启，稍等”。当时等待手动恢复后的 `433a63de` / `aries`、新 boot ID 及 `sys.boot_completed=1`；exc2 在完成下述核验后启动。这次手动恢复不计为新的 RAM boot，也不作为候选返回 Android 的证据。


随后仅用 `adb -s 433a63de` 核验手动恢复：设备 `aries`，两种 serial 均 `433a63de`，boot ID `33188156-bdb6-49f8-8af5-3f7072edd472`，`sys.boot_completed=1`，内核 `3.4.113-perf-gd0a163f`，cmdline 含设备 serial。证据 `out/boot-probe/exception-v2-resume-und2-recovery.json`；这是用户手动恢复，**不是 und2 自行返回 Android**。至此满足本轮从 und2 转入无注入 exc2 的设备门槛，仍保留上文真实故障验收与 HANG 覆盖边界。


## exc2 续接轮：真实 PANIC 已捕获

本轮 stock 阳性对照、und2 六行自测及用户手动恢复身份核验均已完成，且均由同一设备会话控制。再次核对 exc2 SHA-256 `4ecff4a0b62e4753e4ab9723250f4b5ba98dfe3de07db5c2a1ae0b48646128cb`、恢复后的 Android 身份与 boot ID 后，执行 `adb -s 433a63de reboot bootloader`；`bash tools/fastboot-aries-getvar.sh product` 返回 `MSM8960`，随后 `fastboot -s 433a63de boot out/boot-probe/aries-xnu-exception-exc2.img` Sending/Booting 均 OKAY。日志 `out/boot-probe/exception-v2-resume-exc2-fastboot.log`；累计约 34 次 RAM boot。

启动时仅有 ABOOT 接受证据，随后取得下列真实 PANIC 六行。 此镜像无故意 UDF，继续原受限 v4 路径；并未恢复被绕过的全部 cache/c15 路径。若仍为 ARM STATE，无新增报告不能定位故障函数；报告器没有独立 HANG watchdog。不自动重启、不重发镜像，先完整保留类型/PC/LR/CPSR/FSR/FAR，再由用户手动恢复。


用户实际报告：

```text
PANIC
PC: 80026D80
LR: 800DE88B
CPSR: 800000B3
FSR: N/A
FAR: N/A
```

FSR/FAR 由补充回复 `na,正在重启` 确认。PC 是已接管的 `_panic` 入口，不是故障内存访问地址；LR 是原 caller 的 Thumb 返回地址。**无故意 UDF 的 exc2 已取得真实软件 panic 现场**，与仅停留旧 ARM STATE 的 v4 证据不同。原始抄录 `out/boot-probe/exception-v2-resume-exc2-observation.json`。用户随后手动重启，恢复证据见下文，不计为候选自行返回。

同版 kernelcache 直接反汇编初步确认 `0x800de886` 的 `48 f7 7b fa` 是到 `_panic=0x80026d80` 的 Thumb BL，其返回地址为 `0x800de88a | 1 = 0x800de88b`。该调用位于 `0x800de7d0` helper 的失败分支，r0 指向原字符串 `0x80399293`：`rtclock timebase_callback: invalid constant %ld / %ld`。屏幕没有打印 panic 实参，不能把静态推断写成实际分子/分母读数；后续输入链审计如下。


### 同版本 timebase 输入链与下一轮判据

以上调用关系已用原版 Mach-O SHA-256 `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46` 重新直接反汇编核验；本地摘要 `out/boot-probe/exception-exc2-timebase-audit.txt`。地址和指令均来自该固定版本，不借用其他 XNU 版本的函数布局。

| 地址 | 原版字节/行为 | 可得结论 |
|---|---|---|
| `0x800d6406..0x800d640e` | MOVW/MOVT + PC-relative ADD，r2=`0x80456a80` | 后续频率字段的对象地址 |
| `0x800d6416 / 0x800d6418` | `50 6a / 0d 90`，读 `[r2,#0x24]`，存 `[sp,#0x34]` | helper 输入分子的静态来源为 `0x80456aa4` |
| `0x800d641a / 0x800d641c` | `01 25 / 0e 95`，r5=1，存 `[sp,#0x38]` | 该调用点静态准备 denominator=1 |
| `0x800d641e / 0x800d6420` | r0=`sp+0x34`，`08 f0 d6 f9` BL `0x800de7d0` | 本轮确已进入该 helper 的校验失败分支 |
| `0x800de7da..0x800de7e6` | 读取两字；以 unsigned `(denominator-1)>3` 判失败 | denominator 必须为 1..4 |
| `0x800de7e8 / 0x800de7ea` | `92 45 / 46 d3`，CMP numerator,denominator；BLO 失败 | numerator 必须不小于 denominator |
| `0x800de87a..0x800de886` | 装载错误 fmt，r1=numerator，r2 保留 denominator，BL `_panic` | 现有异常 frame 已保存这两个原始寄存器，但六行未展示 |

源镜像 `0x80456aa4` 初始四字节为零；现有 boot-args 模板的 `+0x30`（DeviceTree 指针）也为零。它们使“时钟初始化路径未填入有效分子”成为明确待验证方向。此前 console 静态审计提到的平台函数存在默认值写入分支，但不能据此认定本次走过那条分支或已建立有效 timebase。**当前实测结论是校验失败并调用 panic，不是已实测 0/1。**

下一轮最小观测：在现有 panic reporter 展示其 frame 中已保存的原始 r1/r2，并冻结这两个八位值的独立保存/格式化判据；先用合成的不同数值及完整异常自测离线验证，再按同轮 stock/UDF gate 进行 RAM-only 真机测试。保持本次 timebase 输入与失败分支不变，不追加逐调用屏幕停点。拿到实参后再决定如何补齐经过板级依据核对的 clock/ADT 初始化。

用户手动恢复后，仅用 `adb -s 433a63de` 核验 `aries`、两种 serial 均 `433a63de`、新 boot ID `a21d112b-a9aa-4830-9864-7e2f7da824bb`、`sys.boot_completed=1` 和原内核版本。证据 `out/boot-probe/exception-v2-resume-exc2-recovery.json`。本轮结束于正常 Android；累计约 34 次 RAM boot，没有新增候选、没有分区写入，也未自动 push。


## und3/exc3 上机轮：und3 通过，exc3 确认真实 timebase 实参 0/1

用户确认“现在可以看屏幕”后，仅用 `adb -s 433a63de` 核对初始 Android：`aries`、两种 serial 均 `433a63de`、boot ID `a21d112b-a9aa-4830-9864-7e2f7da824bb`、`sys.boot_completed=1` 和原内核版本。该初始 ID 与上轮手动恢复一致，未把它当作本轮 stock 新 ID。初始证据 `out/boot-probe/exception-v3-round-initial-android.json`。

本地 60 项 preflight、两镜像 hash/逐字节审计和九行冻结判据已完成并提交；远端 `230f1d4` 的 CI 也已 success。再次 inspect stock 并核对 SHA-256 `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff` 后，执行 `adb -s 433a63de reboot bootloader`，由 `bash tools/fastboot-aries-getvar.sh product` 核验 `MSM8960`，仅执行一次 `fastboot -s 433a63de boot out/boot-probe/installed-android-boot.img`；Sending/Booting 均 OKAY。日志 `out/boot-probe/exception-v3-round-stock-fastboot.log`，dispatch 摘要 `out/boot-probe/exception-v3-round-stock-dispatch.json`。累计约 35 次 RAM boot。

该阶段仅确认 ABOOT 接受 stock，未据此启动 und3/exc3。随后取得本轮设备自报：`aries`、两种 serial 均 `433a63de`、新 boot ID `39bb36fb-c322-49c8-b330-809ed5f3113b`、`sys.boot_completed=1`、内核 `3.4.113-perf-gd0a163f` 和含 serial 的 cmdline；与初始 ID 不同。本轮 stock 正对照通过，原始证据 `out/boot-probe/exception-v3-round-stock-android.json`。und3/exc3 尚未启动。恢复方式仍为长按电源、音量下＋电源进 fastboot、音量上＋电源进 recovery，必要时扣电池；本轮无提权或分区写入命令。


在上述 stock 对照通过后，再次核验同一设备身份、启动完成与 stock boot ID，并复核 und3 SHA-256 `60e48bd61e98738a07b70d87367224c2c10038d446150480df130948beeb836e` 和完整输入 marker `aries.xnu_exception=und3`。通过 `adb -s 433a63de reboot bootloader` 与 wrapper 的 `MSM8960` guard 后，执行一次 `fastboot -s 433a63de boot out/boot-probe/aries-xnu-exception-und3.img`，Sending/Booting 均 OKAY。日志 `out/boot-probe/exception-v3-round-und3-fastboot.log`，dispatch 摘要 `out/boot-probe/exception-v3-round-und3-dispatch.json`；累计约 36 次 RAM boot。

该阶段只确认 ABOOT 接受 und3，随后实际九行及判定另记下文；未凭 OKAY 直接运行 exc3。 已请用户保留画面并抄录 UDF PRE、PC、EXC LR、CPSR、FSR、FAR、R0、R1、R2。判据仍为本文开头已提交的完整九行，未因启动结果调整。


### und3 九行真机判据完整通过

用户按要求顺序抄录原文：`80000193,8400058C，lr84000590,sr80000193,na,na,r0:01234567,89ABCDEF,13579BDF`。对应九行：

```text
UDF PRE: 80000193
PC: 8400058C
EXC LR: 84000590
CPSR: 80000193
FSR: N/A
FAR: N/A
R0: 01234567
R1: 89ABCDEF
R2: 13579BDF
```

**全部九行符合本轮上机前已提交的冻结判据，und3 自测通过。** PRE 与独立捕获 SPSR 逐位一致，三组不同原始寄存器值的保存/格式化/显示均符合预期；没有更改判据。该结论限定于本次故意 A32 UDF 路径，不将合成值当作真实 panic 实参，也不推翻 und1 固定 CPSR 判据未通过的历史结论。原始抄录与字段保存在 `out/boot-probe/exception-v3-round-und3-observation.json`。

已请用户长按电源手动恢复 Android，用户答复“正在重启，稍等”；当时身份、新 boot ID 和 `sys.boot_completed=1` 待核验，exc3 未启动；随后的核验结果见下文。此次手动恢复不增加 RAM boot 次数，也不作为 und3 自行返回 Android 的证据。累计仍约 36 次 RAM boot。


仅用 `adb -s 433a63de` 核验用户手动恢复后的 `aries`、两种 serial 均 `433a63de`、新 boot ID `c7626d1c-b6e1-4af8-9ddc-a4d8cf090ee1`、`sys.boot_completed=1`、原内核版本及带 serial 的 cmdline，完整证据 `out/boot-probe/exception-v3-round-und3-recovery.json`。该 ID 与本轮 stock 和上轮恢复 ID 均不同；这是用户手动恢复，不是 und3 自行返回。至此满足本轮从 und3 转入 exc3 的 gate，exc3 尚未启动。累计仍约 36 次 RAM boot。


### exc3 RAM boot 与真实九行现场

在本轮 stock、und3 九行及手动恢复 gate 完成后，重新核对 exc3 SHA-256 `f555fbad411a785c6a0e5430defb16d927735637e440f45adf1b54a38a4ff23f`、完整输入 marker `aries.xnu_exception=exc3`、loader prefix 内无故意 UDF，并再次核验同一设备身份、启动完成和恢复 boot ID `c7626d1c-b6e1-4af8-9ddc-a4d8cf090ee1`。执行 `adb -s 433a63de reboot bootloader`，由 wrapper 确认 `MSM8960` 后，仅执行一次 `fastboot -s 433a63de boot out/boot-probe/aries-xnu-exception-exc3.img`，Sending/Booting 均 OKAY。日志 `out/boot-probe/exception-v3-round-exc3-fastboot.log`，dispatch 摘要 `out/boot-probe/exception-v3-round-exc3-dispatch.json`；累计约 37 次 RAM boot。

该阶段只确认 ABOOT 接受 exc3，随后实际九行另记下文；没有用模型预测填写缺失字段。 不自动重启、不重发镜像；记录完整后由用户手动恢复 Android，恢复后另核验身份/新 boot ID。


### exc3 真机 PANIC：timebase 分子/分母确为 0/1

用户按字段顺序抄录 `80026D80,800DE88B,800000B3,NA,NA,80399293,00000000,00000001`，再独立补充类型 `panic`。完整现场：

```text
PANIC
PC: 80026D80
LR: 800DE88B
CPSR: 800000B3
FSR: N/A
FAR: N/A
R0: 80399293
R1: 00000000
R2: 00000001
```

固定源 Mach-O SHA-256 `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46` 的 `0x800de886`（`48 f7 7b fa`）仍精确对应 `_panic=0x80026d80` 与 caller LR `800de88b`；`0x800de87a..0x800de882` 将 R0 准备为 `0x80399293`，其错误字符串是 `rtclock timebase_callback: invalid constant %ld / %ld`。`0x800de884` 将输入首字保存在 sl 的值移入 R1，R2 保留输入次字。因此本轮已经取得真实 numerator=`0`、denominator=`1`，不再只有模型预测。原始两条用户回复和结构化字段在 `out/boot-probe/exception-v3-round-exc3-observation.json`。

该结果与本轮同版 null-tree 模型一致，确认当前路径缺少有效 timebase 分子；不证明已确定 Aries 计时源、helper 已返回、完整 arm_init 或硬件时钟适配成功。真实实参只归属于 exc3；不把它倒填成 exc2 当时已显示的字段。后续先离线核对 PE/ADT 初始化与实际计数器读取契约，不写入仅能通过 guard 的任意频率。

用户确认“已回到 Android”；仅通过 `adb -s 433a63de` 核验 `aries`、两种 serial `433a63de`、新 boot ID `e295ebe6-6757-4b48-bb43-bbc0a70c6472`、`sys.boot_completed=1`、原内核版本及带 serial 的 cmdline。恢复证据 `out/boot-probe/exception-v3-round-exc3-recovery.json`；这是用户手动恢复，不是 exc3 自行返回。不自动重启、不再发起候选，累计仍约 37 次 RAM boot。
