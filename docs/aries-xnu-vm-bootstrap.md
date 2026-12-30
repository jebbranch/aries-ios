# vm1：原版参数解析与早期 VM 初始化

本候选沿用已真机通过的 DGT provider，在原 timebase helper 和微秒消费者验收后恢复现场，继续执行原 `arm_init` 的空命令行解析与内联 VM 初始化，统一停在 `0x800d8710`。**vm1 真机照片的 21 行全部满足本页上机前冻结判据，用户手动恢复 Android 亦已核验。** 不进入该点之后的 clock callback 重装、架构 timer enable 或后续板级初始化。

## 固定输入与实现

- 原 kernelcache SHA-256：`bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`。
- stock RAM 镜像 SHA-256：`fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
- 唯一输入 marker：`aries.xnu_vm=vm1`。输入 marker 本身不证明执行。
- boot args 五字保持 `0 / 80000000 / 84000000 / 03000000 / 85400000`；命令行与 ADT 仍为空。仅验证这些固定输入，不称为 Aries ADT 适配。
- DGT 页 VA/PA 为 `813f4000/853f4000`，新增 VM 页为 `813f5000/853f5000`，两页末端 `853f6000` 小于 bootstrap table 起点 `85400000`。`end_kern=813f4000` 与 `topOfKernelData=85400000` 保持原值。
- helper 验收 hook 保存完整 GPR、SP 与 CPSR，成功后重放原 MOVW/MOVT 并回到 `800d642c`；失败仍集中报告，不放行。
- 在 `800d73f4` 先调用原 `800d8a26` 页粒度保护函数，将且仅将 `[813f4000,813f6000)` 预建为 ROX；保存 GPR、完整 CPSR 和被该函数改写的 `d0-d3`，随后重放原 MOVW。该路径此前已执行原版 VFP 指令。
- 在 `800d7ae8` 重放原 LDR，将本次尾区保护的局部起点加 `2000`，排除上述两页；不修改全局 kernel 末端，不扩大其余区域的执行权限。
- 在 `800d8710` 集中验收实际 active TTBR、PTE、显示/时钟/高向量映射、内存全局状态与 CPUData clockread，然后冻结画面。

仅移动尾区起点不能保住执行权限：原 helper 首次把 `813` section 拆成 coarse table 时，会把未覆盖页初始化为 `613`（XN）。必须先预建双页 ROX，再排除尾区。原函数的主机重放中，两页为 `853f4612/853f5612`，相邻页仍为 `853f3413/853f6413`（XN）。这些是离线结果，实际页表由本候选终点另行检查。

## 上机前冻结的屏幕判据

同一屏幕的全部字段与内部 guard 必须通过，才称为“固定空输入下的早期 VM 功能边界通过”。字段为八位十六进制；失败时保留错误码和已采集字段，未采集行不能解释为实际状态。

| 行 | 成功条件 |
|---|---|
| VM1 | `00000000` |
| STATE | `00000008`（只有全部检查后写入） |
| PC | `800D8710` |
| TTE | `TTE & FFFFC000 = 85404000`；内部另查 TTBR1 同基址、TTBCR=`2` |
| PTE A / PTE B | `853F4612 / 853F5612`，两页精确 ROX 描述符 |
| TIMER | `0201041E` |
| DSI / MDP | `0471041E / 0511041E` |
| FB A / FB B / FB C | `89110416 / 89210416 / 89310416` |
| HIGH | `85409001`；内部另查高向量页 PTE=`84004612`（原 `800D7FC0` 设置 ROX） |
| G V / G P | `80000000 / 84000000` |
| MEM | `03000000` |
| AVAIL | 按页对齐，`8540A000 <= AVAIL < 87000000` |
| TOP | `85400000`；内部另查 `end_kern=813F4000` |
| CLOCK | `813F4700`，由运行时 thread/CPUData 指针查得 |
| DGT1 | `00000000`，原 provider error 为零 |
| HELPER | `00000006`，原 helper 与微秒消费者已验收 |

错误码固定：`1` 原 DGT 状态不符；`2` TTBR/TTBCR 不符；`3` provider L1 不是有效且在内存范围内的 coarse table；`4` 双页 PTE 不符；`5` timer/display 映射不符；`6` 高向量映射不符；`7` 内存全局值不符；`8` allocator 边界不符；`9` thread/CPUData/clockread 不符。失败保持 `STATE=7`。自然 UND/ABT/PANIC 仍用既有九行报告；只有旧 banner 或无画面不算通过，无一般 HANG watchdog。

报告复用 NC framebuffer 尾页 `902a2000`：原 DGT `+0..5f` 不覆盖，VM 字段 `+60..b8`，字符串 `+100..3a0`，报告栈顶 `+900`；异常 record `+980` 和紧急栈保持原布局。屏幕照片仅存 `out/`。

## 离线验收与设备顺序

```sh
PYTHONPATH=out/review-boot-inputs-deps python3 tools/build_kernel_mmu_probe.py \
  out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  --screen-profile out/display-research/aboot-command-profile.json \
  --xnu-console --xnu-exception-report --exception-registers \
  --dgt-clock-provider --vm-bootstrap -o out/boot-probe/aries-xnu-vm-vm1.img
```

启动前完成全量单测、语法与交叉编译、三个固定固件审计、最终镜像原路径重放、无 relocation 与反汇编检查、inspect/stock 段及 padding 逐字节保留、确定性复建；旧 dgt1 模式须保持原镜像逐字节一致。最终 SHA 与验收摘要另记于本页，判据不因观察结果改变。

本轮实际设备顺序：普通只读 ADB 核验 `aries`、两种 serial=`433a63de` 与启动完成 → 绑定 serial 进入 fastboot，经 wrapper 核 product=`MSM8960` → 同轮独立 stock RAM boot，核新 boot ID、原 kernel/cmdline 与启动完成 → 同样 guard 启动 vm1 一次 → 用户照片留证 → 用户长按电源恢复 Android，核新 boot ID 与启动完成。本轮 ADB/fastboot 均显式 `-s 433a63de`；当时未向占位 serial 发送操作命令。其后用户明确授权的占位 serial 身份例外已写入 [AGENTS.md §1](../AGENTS.md#1-设备红线不可协商)，后续按该规则执行。卡死先长按电源，必要时音量下＋电源进入 fastboot 或扣电池。全程不提权、不写分区、不自动重发候选。

用户已授权连续 RAM-only 推进和直接启动，涉及 userland 写入前再确认；此前已选择提交留在本地，不推送。

## 最终候选与离线结果

- 镜像 `out/boot-probe/aries-xnu-vm-vm1.img`，27,863,040 字节，SHA-256 `28187ca17a2ae21929e1f7c9c201c0417f2fe2a909f6a2618142ece27b07a70b`；manifest 同名 `.json`。
- 全量 103 项测试通过、无跳过（5.881 秒）；Python/shell 语法、ARMv7/Krait 交叉编译、汇编无 relocation/反汇编、kernelcache/boot-input/clock 三项审计及 VM hook 静态审计通过。日志 `out/boot-probe/vm1-final-tests.log`。
- 15 项产物检查通过：原 stock kernel/padding、ramdisk/padding/完整尾部逐字节保留，header 只改预期字段，legacy 三段 ID 独立重算相符，唯一 marker、对齐空隙和 section padding 有效，追加页与源码一致，独立复建逐字节一致。证据 `out/boot-probe/vm1-final-artifact-verification.json`。旧 dgt1 模式复建与既有真机镜像逐字节相同。
- 从最终 SHA 镜像提取实际代码，原 `arm_init` 连续执行 372,433 条指令到终点并进入报告入口，`VM1=0/STATE=8`，21 字段全符，模型中的 `AVAIL=85445000`。两处续行的 GPR/SP/LR/APSR/D0–D31 保持，双追加页运行时无写入；五次 DGT 写、两次既有显示刷新精确匹配，无其他 MMIO 访问，禁止的 timer/Apple 平台入口未触达。高向量 PTE 唯一由原 `800d7fc0` 写为 `84004612`。
- 完整重放工具 `tools/audit_xnu_vm_bootstrap.py`；结果 `out/boot-probe/vm1-final-firmware-replay.json`（同 `arm-init-next-vm1-integration.json`）。模型从真实初始 `TTBR0/1=8540006a/TTBCR=2` 和初始页表播种，VA/PA 共享 backing；合成 CP14/15 寄存器、PAR=VA+04000000、同长度 CP NOP 与 `800d8b98` 的主机 IT workaround 均未写入镜像。完整重放在最终报告入口停止，设备显示结果另验。

本节只记录离线验收，未据此宣称真机 VM 初始化通过；准备阶段累计仍约 41 次 RAM boot。

## 本轮 stock dispatch

实现与判据已本地提交 `c0f16b8`。先以普通只读 ADB 核验原 Android 身份、启动完成与 boot ID `c89e7a21-af41-47c2-af29-3b7aeca73e32`；绑定 serial 进入 fastboot，经 wrapper product=`MSM8960` RAM boot 固定 SHA stock 一次，Sending/Booting 均 OKAY，累计约 42 次 RAM boot。

stock 后 USB 以历史占位 serial `0123456789ABCDEF` 枚举为 `mk_aries/MI_2S/aries`。未向占位 serial 发送 shell 或 reboot；本轮新 boot ID/启动完成 gate 尚未通过，vm1 未启动。已请用户确认 Android 并拔插 USB；不重发 stock。日志 `out/boot-probe/vm1-round-stock-fastboot.log`、`vm1-round-stock-dispatch.json`、`vm1-round-stock-usb-pending.json`。

用户确认 Android 并重新拔插后，USB 恢复目标 serial。普通只读 ADB 已核验 `aries/MI 2S`、两种 serial=`433a63de`、新 boot ID `5a6610bf-71f4-4af6-9b0f-2f2ecf49e331`、`sys.boot_completed=1`、原 kernel 与完整原 cmdline；**本轮 stock gate 已通过**，累计仍约 42 次。证据 `out/boot-probe/vm1-round-stock-android.json`。

最终 vm1 的报告路径亦从相同 SHA 镜像提取代码执行通过：原 formatter/renderer 各 21 次，完整 integration 字段与独立 pattern 两组的 21 行字符串/逐行栅格逐字节正确，像素写入仅文本区域，其他 framebuffer 保留；只产生两次预期显示刷新写，无代码页写入。证据 `out/boot-probe/vm1-report-render-verification.json`；只缩短固定显示延时，未替换 formatter/renderer，不证明真实面板刷新。

## vm1 已 dispatch，等待屏幕证据

在本轮 stock gate 后，重新核验目标身份、同一 stock boot ID 与启动完成，最终镜像 SHA/完整重放/产物验收配对无误，经 wrapper product=`MSM8960` 仅 RAM boot 一次 vm1。Sending/Booting 均 OKAY，累计约 43 次 RAM boot。证据 `out/boot-probe/vm1-round-candidate-fastboot.log`、`vm1-round-candidate-dispatch.json`。

**目前仅确认 ABOOT 接受，尚无 vm1 实际报告，不能判定早期 VM 功能通过。** 已请用户保留画面并拍照，不自动重发或重启；自然异常/旧标签/黑屏原样记录。恢复仍为用户长按电源，必要时音量下＋电源进入 fastboot；恢复 Android 另核新 boot ID，不当作候选自行返回。

## 真机结果：固定空输入下的早期 VM 功能通过

用户在本轮候选启动后提供完整照片，21 行逐项读取如下，与最终候选 SHA 和本轮 stock boot ID 配对；没有用主机预测补字段：

```text
VM1:    00000000
STATE:  00000008
PC:     800D8710
TTE:    8540406A
PTE A:  853F4612
PTE B:  853F5612
TIMER:  0201041E
DSI:    0471041E
MDP:    0511041E
FB A:   89110416
FB B:   89210416
FB C:   89310416
HIGH:   85409001
G V:    80000000
G P:    84000000
MEM:    03000000
AVAIL:  85445000
TOP:    85400000
CLOCK:  813F4700
DGT1:   00000000
HELPER: 00000006
```

全部符合冻结判据。`TTE & FFFFC000=85404000`；`AVAIL=85445000` 按页对齐、在保留区之后且低于内存末端。`VM1=0/STATE=8` 只能在内部 TTBR1/TTBCR、高向量 PTE、`end_kern` 等未显示 guard 通过后生成；这些未显示字段没有照片原始值，不事后重建为观测值。

本轮证明：原 timebase/helper 验收后已透明续行，固定空命令行/空 ADT 下的原参数解析与早期 VM 代码到达 `800D8710`；双追加页保留 ROX，allocator 边界、时钟回调及计时/显示/高向量映射通过运行时检查，报告在真实面板可见。只覆盖这条实际路径，不能泛化为所有 cache-maintenance/CP15 路径安全，也不证明完整 `arm_init` 或后续中断/平台初始化。

原照片 `out/boot-probe/vm1-round-screen.jpg` SHA-256 `47d55e67ffa38a39550c2d060bc20d55d4401a464202cbd6ab6f6a7d6f19a28c`，转正副本 `vm1-round-screen-upright.png`，转录与逐字段校验 `vm1-round-observation.json`，照片不入库。

用户随后主动重启。仅用普通只读 ADB 核验恢复 Android：`aries/MI 2S`、两种 serial=`433a63de`、新 boot ID `0515e53d-6cdb-4faf-b915-5563dfb20fc2`、`sys.boot_completed=1`、原 `3.4.113-perf-gd0a163f` 与完整原 cmdline。证据 `vm1-round-recovery-android.json`；这是手动恢复，不是候选自行返回。未重发镜像，累计仍约 43 次 RAM boot。

下一功能步处理 `8710` 后 clock 函数重装与 CPU0 timer/decrementer/IRQ 契约，再推进至后续稳定边界；不能原样放行 Apple CNTV enable，不能以空树平台函数返回当作 Aries 板级初始化完成。提交继续保留本地。

## 结论边界

本候选终点早于 `8746..8766` 对 clockread 的后续覆盖与 `8782` 的架构 timer enable 调用；后续必须先适配 clock/decrementer 接口。主机模型对 CP14/CP15、地址翻译与 Unicorn IT 状态的替换须在审计输出中明确列出，不能把主机到点当作真实 Krait MMU/cache 已通过。即使本轮真机通过，也不证明完整 `arm_init`、Aries ADT、GIC/中断、驱动、rootfs 或用户态可用。
