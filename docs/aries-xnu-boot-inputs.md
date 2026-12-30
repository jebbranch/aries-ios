# 启动输入重放与后续 panic 审计

当前真机证据来自无故意 UDF 注入的 exc2：`PC=80026D80`、caller `LR=800DE88B`、`CPSR=800000B3`，FSR/FAR 为 N/A。固定版本反汇编把它定位到 timebase helper 的参数校验失败分支；**真机尚未显示失败时的分子、分母**。本页补充离线重放和后续路径审计，不扩写真机成功边界。完整现场见 [异常报告记录](aries-xnu-exception.md)。

## 固定输入与重放方式

工具为 `tools/audit_xnu_boot_inputs.py`，输入是本地解压的 iPhone 5,1 / iOS 10.3.4（14G61）Mach-O。`flatten()` 按现有补丁工具的源哈希保护校验输入：

```text
SHA-256 bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46
```

在具有 `requirements-ci.txt` 所列 Capstone / Unicorn 依赖的 Python 环境运行：

```bash
python3 tools/audit_xnu_boot_inputs.py \
  firmware/extracted/kernelcache.iphone5.macho \
  > out/boot-probe/xnu-boot-inputs-audit.json
python3 -m unittest discover -s tests -p test_xnu_boot_inputs.py -v
```

本轮另一次独立重放摘要保存在 `out/boot-probe/review-startup-inputs.json`；两次都得到下述 null-tree 结果。固件和完整生成摘要仅保存在本地 `firmware/`、`out/`，不提交二进制。

重放器使用原版指令与虚拟地址布局，另设合成栈、返回地址和内存。初始 boot-args 的五个字与当前 carrier 一致：`0`、`0x80000000`、`0x84000000`、`0x03000000`、`0x85400000`，其余字段清零。因此 `boot_args+0x30` 的 DeviceTree 指针为零。重放显式开启 VFP，以 `r0=0`、`r1=boot_args` 调用 `PE_init_platform` 的同版入口 `0x8036ed06`，随后读取频率字段，单独调用 `0x800de7d0` helper。

## null-tree 模型的确定结果

| 观测 | 离线重放结果 | 结论边界 |
|---|---|---|
| `0x8036ed06` 平台函数 | 正常返回 | 只证明此合成输入下的函数执行结果 |
| `0x80454aa8` 平台 initialized 字段 | `1` | 平台标志置位不等于时钟、设备树或硬件初始化完成 |
| `0x80456aa4` timebase 分子字段 | `0` | 零 DeviceTree 这条模型路径没有填入有效分子 |
| 以该字段和分母 `1` 调用 `0x800de7d0` | 进入 `_panic=0x80026d80` | 同版软件校验可复现此次停机 |
| `_panic` 入口原始寄存器 | `R0=80399293`、`R1=00000000`、`R2=00000001`、`LR=800DE88B` | `R0` 指向错误字符串；这是离线读数，仍需 exc3 真机核对 |

错误字符串为 `rtclock timebase_callback: invalid constant %ld / %ld`。同版调用点 `0x800d6416` 从 `0x80456aa4` 取分子，`0x800d641a` 准备分母 `1`；helper 的静态校验要求 unsigned 分母为 `1..4` 且分子不小于分母。工具另以不同合成输入验证通过/失败分支，避免只覆盖 `0/1` 一个例子。

平台函数中存在写入 `100000` 的其他分支，不证明零树输入走过该分支。合成 `100000/1`、`24000000/1` 能让 helper 返回，只说明软件参数检查接受这些值；它们都没有建立 Aries 实际计时源、频率或换算关系。

## `arm_init` 内六处直接 panic

工具从 `0x800d6150` 沿直接控制流审计至上界 `0x800d88a0`，条件分支两侧都保留，跳过不可达的字面量池，不进入被调用函数。当前固定源共覆盖 3,216 条指令、103 个调用，发现以下六处到 `_panic` 的直接调用。表中的条件由相邻原版指令复核，**均是可能路径，尚未在真机触发**。

CFG 读取严格截到审计上界，顺序落出范围会记录 exit；对 IT 块中的条件式 return/间接 PC 转移保留未执行时的续行，宽 LDM 等 PC 写入也记录为 exit。九项合成测试覆盖这些边界。修正后此固定源的覆盖数和六个 panic 地址不变，唯一返回 exit 仍为 `0x800d87b0`。审计另断言 panic 调用集合恰好等于下表六处；若覆盖发生变化，拒绝静默生成一份较少调用的报告。

| 调用点 | 原错误字符串/含义 | 可见触发条件与当前判断 |
|---|---|---|
| `0x800d83e6` | `pmap_map_high_window_bd: insufficient pages` | 高地址窗口搜索用尽范围仍未取得所需页；当前 carrier 的初始映射检查不证明该后续分配可满足 |
| `0x800d87bc` | `ptd_init(): pmap mismatch` | `0x800d80c4` 在 `[r6+0x0c] != r8` 时转入；需要后续 pmap/页表描述对象一致 |
| `0x800d87ca` | `cpu_datap` | `0x800d6912` 在 `[[sp+0x24]+4] == 0` 时转入；前面的 CPU/TTBR 检查点不覆盖此检查 |
| `0x800d87d8` | `Platform Expert not initialized` | `0x800d847c` 检查 `0x80454aa8 == 0`；上述单独平台模型将其置为 `1`，但未重放完整后续路径 |
| `0x800d87f0` | `Invalid queue element pointers ...` | `0x800d64c8` 检查队列 next/prev 任一为零；此前 `0x800d6480/0x800d6482` 已写入自链，未发现该顺序路径必然损坏 |
| `0x800d880e` | `Invalid queue element linkage ...` | `0x800d64da` 检查 `next->prev` 或 `prev->next` 不等于当前队列头；当前静态结果不能排除未来错误写入 |

这些位置都使用现有 reporter 已接管的 `_panic` 入口。被调用函数中的 panic、间接控制流、内存异常或无异常的 HANG 不由这六处清单穷尽。工具输出中的 CFG 和 exits 用于说明覆盖边界，不能据此声称已经排除完整启动过程的 panic。

## 下一轮先验证原始实参

下一轮只扩展已保存异常 frame 的展示：`aries.xnu_exception=und3` 在故意 UDF 前准备三个互不相同的 `R0/R1/R2`，验证保存、格式化与屏幕显示；通过同轮 stock 对照与 und3 冻结判据后，才运行无故意 UDF 的 `aries.xnu_exception=exc3`，读取原始 `R0/R1/R2`。具体九行判据与镜像摘要以 [异常报告记录](aries-xnu-exception.md) 为准。

若真机仍停在同一 panic，`R0=80399293` 可核对错误字符串指针，`R1/R2` 可核对实际分子/分母。`0/1` 是当前离线模型的明确预期，不提前记作真机事实；若不同，应先追查状态或输入差异。此轮保持原 timebase 输入、软件校验和既有启动路径不变，以便用单一观测改动检验根因。

当前证据足以准备补齐 clock/ADT 初始化的后续方案，尚不足以选择真实 Aries timebase。直接填入通过检查的常量会同时改变被测输入，并留下计时源读取、频率、单调性、中断和 MMIO 适配空白。先取得真机实参，再按同机 Linux/板级事实确定计时源与初始化；不以绕过 panic 检查代替板级适配。

本工具不模拟 Krait MMU/cache、时钟外设、中断或硬件异常投递，也未重放从入口到完整 `arm_init` 的全部状态。显式开启 VFP、合成内存和单独函数调用都是模型前提，不能当作真机新增成功证据。此次审计与文档工作未访问设备。

最终本地 preflight 共 60 项测试全部通过、无 skip，包含九项 CFG 边界测试与实际异常 reporter/九行绘字模拟；Python/shell 语法、Krait 交叉编译、reporter 无 relocation/反汇编、固定 kernelcache 审计和两镜像逐字节检查通过。CI 同步纳入本工具、相关 shim/测试的触发路径，统一编译全部 Python 工具；无固件时仍跳过固件相关审计。
