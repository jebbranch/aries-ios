# prl3：保存既有 post-MMU SCTLR 读取值

[prl2](aries-xnu-printf-entry.md) 真机已确认本轮 controller 首 guard 因 F=0 拒绝，
尚未调用 printf。prl3 只增加一个独立观测量：保存既有 post-MMU SCTLR MRC 的原始结果，
与原入口诊断一起显示。原 DF/D3、CPU0 guard、28 个功能 PASS 检查和 `800D8710` 终点保持。
它不修改 SCTLR/SCR、FIQ 向量、GIC 或后续 arm_init，也不把诊断完成称为 printf 功能通过。

## F 前提的有界离线复核

F=1 是当前 shim 整个调用窗口的保守前提。原 preemption helper 的 I=1 快返回不测试 F，
因此不能把这个条件归因成该 helper 的固有必要条件；但 controller/logger 和原锁/msgbuf
仍有普通共享写，尚无支持在未知异步 FIQ 下放行的完整契约。

固定 prl2 最终像字节显示，同步路径最后一次 SCTLR 写入 `800074A8` 的值为
`(MRC@8000748C & ~2) | 30003C05`，并非固定常量覆盖，clear/set mask 均不含 NMFI bit27。
既有 `84000520`（prefix `+520`）已经 `MRC p15,0,r4,c1,c0,0`；原来只检查 TE/EE/V/TRE，
没有保存 raw。该数据流不能证明 Krait 安全视图中的实际读写语义或本机 bit27 值。

原 FIQ 向量 `FFFF001C` 经 `FFFF0090`、TPIDRPRW→thread+59C→CPUData+A8→table+1C 动态取目标。
固定初始化代码把 `80005B60` 写入初始表的 +1C，但文件初值为零，真机运行时指针未采样。
按该初始化链及 SVC/I=1 入口推导，原 handler 会切回 SVC，将当前 SVC SP 减 `168`（360 字节），
写 15 word 后于 `80005C2C` 调用首次未审 callee `80007754`。到此停止审计；
不能由 logger 拒绝 FIQ mode 推出原异步 handler 不会触及 SVC 栈或共享状态。
现有 UND/ABT/panic reporter 没有独立 FIQ 捕获/栈/恢复契约。

最终像反汇编、77 条到首 guard 的主机 mask 事件及 FIQ 安装/栈证据保存在
`out/boot-probe/prl2-{mask-sctlr-disasm.txt,mask-host-events.json,fiq-vector-review.md,fiq-stack-crosscheck.md}`。
主机 mask 事件不包含前置 A32，不能代替硬件 SCTLR/FIQ 观测。

## 固定输入、构建与唯一变化

- kernelcache：iPhone5,1 / iOS 10.3.4 / 14G61，SHA-256
  `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`。
- stock SHA-256：`fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
- marker：`aries.xnu_log=prl3`；候选大小 27,887,616 字节，SHA-256
  `361290fabf8e74eadbdc91132d52ec1324d714b4e42a0301aab512f8ae9c905e`。

```bash
/tmp/aries-timer-test-venv/bin/python tools/build_kernel_mmu_probe.py \
  out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  --screen-profile out/display-research/aboot-command-profile.json \
  --xnu-console --xnu-exception-report --exception-registers \
  --dgt-clock-provider --vm-bootstrap --printf-log \
  --printf-entry-diagnostics --printf-sctlr-diagnostics \
  -o out/boot-probe/aries-xnu-printf-prl3.img \
  > out/boot-probe/aries-xnu-printf-prl3.json
```

新选项依赖原 entry diagnostics，后者仍依赖 printf-log 全套条件。
既有 `84000520` MRC 编码 `104f11ee` 和 PC 不变；仅在其后插入 24 字节 MOVW/MOVT/STR，
`8400052C` 把原 r4 写到 `902A20D4`，在 `84000538` 写 cookie `334C5443` 到 `902A20D8`。
不增加 CP 访问、不改 flags，只使用随后原检查会重新装载的 r6/r7；首 TST 移到 `8400053C`。
对应失败分支 prefix+2B4 从 `EA0000C8` 改为 `EA0000CE`，目标 +5DC→+5F4，
其余 callback 外 prefix 字节保持。prefix 仍为 4 KiB，入口检查代码恰好止于 +600。

原 controller 指令完全不变，仅 marker 改 prl3；logger、DGT/VM 模块和原 callback 替换保持。
六页 ROX、两页 RW/XN 和 allocator 保留边界不变。入口诊断仍占 VM+C4..D0、PASS=C0，
新字段为 D4/D8，报告文本 +100..43F，低于报告栈最低 +8D8 和异常记录 +980。
26 条 32 字节模板改放报告页 B00..E3F，避开 A00..ADF 的原 28 guard 数组和 F00..F67 地址表；
metadata 仍在 F80。logger INIT 继续保留整个末 framebuffer 页。

## 上机前冻结的 26 行与判读

顶部来源标签、原版本正文区域及原前 24 行布局保持，只把 PRL2 标签改为 PRL3，追加 SCTLR/S MAGIC。
报告从 y=112 起、间距 24，末行 y=712。全部数值按八位十六进制显示。

```text
PASS:   XXXXXXXX
PRL3:   XXXXXXXX
RETURN: XXXXXXXX
CHARS:  XXXXXXXX
WRAPS:  XXXXXXXX
REFRESH:XXXXXXXX
SCROLLS:XXXXXXXX
CALLS:  XXXXXXXX
ACCEPT: XXXXXXXX
RESULT: XXXXXXXX
VM1:    XXXXXXXX
VMSTATE:XXXXXXXX
PC:     XXXXXXXX
COUNT:  XXXXXXXX
GATE:   XXXXXXXX
C MUTEX:XXXXXXXX
O MUTEX:XXXXXXXX
IN USE: XXXXXXXX
MAGIC:  XXXXXXXX
DETAIL: XXXXXXXX
E CPSR: XXXXXXXX
MPIDR:  XXXXXXXX
STAGE:  XXXXXXXX
E MAGIC:XXXXXXXX
SCTLR:  XXXXXXXX
S MAGIC:XXXXXXXX
```

诊断完成须同时满足：完整 26 行可读，VM1=0/VMSTATE=8/PC=800D8710，
E MAGIC=`32474944` 且 entry 四字段符合 [prl2 冻结判读](aries-xnu-printf-entry.md#上机前冻结的画面与判读)，
S MAGIC=`334C5443`，raw SCTLR 与已执行的原检查自洽：`raw & 42000000 == 0`、
`raw & 2000 != 0`、`raw & 10000000 != 0`。缺行、cookie 缺失/不符或字段矛盾均为诊断无效，
不能定位具体硬件原因。SCTLR 值本身不预设为主机模型的 `30003C05`。

| 自洽 raw 的 bit27 | 本轮允许的解释 |
|---|---|
| 0 | 这一次既有 post-MMU 读取所见 NMFI 位为 0；不能推出 SCR.FW、FIQ 路由或 F=0 的原因 |
| 1 | 这一次既有 post-MMU 读取所见 NMFI 位为 1；不能证明这是 F=0 的唯一原因或 FIQ 可安全执行 |

这是较早 post-MMU 采样，不能称作 controller 入口 SCTLR，也不能倒填 prl2/prl1 的 raw。
原首 guard 仍可能以 STAGE=2/PASS=0 拒绝。诊断完成与功能通过独立判定：
printf 功能仍须原 28 guards、完整版本正文、PRL3=4、STAGE=4 和两个原始入口值均符合
[prl1 功能判据](aries-xnu-printf-log.md)及 prl2 entry 判据。SCTLR/cookie 不参加原功能 PASS，
不得凭诊断完成把 PASS=0 改判成功。

## 离线验证与边界

185 项单测通过；新增真实七指令块覆盖 raw=0/30003C05/38003C05/FFFFFFFF、缺 raw/cookie store、
精确两写、flags/其他寄存器保持及 prefix 容量；报告覆盖 26 行原样像素、字形、布局和原 28 guard 逐项拒绝。
30 项产物检查通过，包括确定性镜像/manifest、stock kernel/ramdisk/padding/cmdline 保留、
原 prl1/prl2 完整镜像 SHA 不变、controller 仅 marker 变化、原 guard 数组字节不变、无新增 CP 访问。
Python/bash 语法、Krait 交叉编译与七个汇编对象反汇编/无 relocation、固定 kernelcache 审计通过；
iOS target 有既有 sysroot warning，未运行远端 CI。

最终镜像联合重放 36 项正向及四组负向通过（禁 callback、禁 controller、入口 F0、入口 CPU1）。
主机起点原在 `800D6151`，晚于 SCTLR 采样点；审计改为在同一 Unicorn 实例先执行
`84000520..84000538` 七条指令，mailbox 起始为零且不预填 raw/cookie，核精确两写，
恢复完整 CPU context 后再走原 arm_init，独立核采样值存活、无后续覆盖及 26 行像素。
这两个片段之间没有执行完整 prefix，不能称完整 A32/MMU 启动重放。

F0 负向保留 `60000193/FFFFFFFF/2/32474944`、printf_entries=0/PASS=0，同时 raw/cookie 正确；
旧 prl2 联合兼容仍为 30/30。另以 SCTLR=`38003C05`（NMFI=1）为合成输入的 prl3 也通过 36/36，
仅证明采样/传递/报告，不模拟硬件 NMFI 对 F 写入的限制。
主机 CP/timer/ATS/IT 及显示等待模型仍不证明真实 MMU/cache、面板、FIQ/IRQ 或独立频率。
固定输入主动 printf 不代表自然启动滚屏、完整 arm_init、驱动或用户态。

证据 `prl3-{full-tests.log,local-preflight.json,artifact-checks.json,joint-replay.json,joint-audit-compat.json}`、
配对镜像/manifest 和 kernelcache audit 仅在 out。实现/判据本地提交后，
下一轮先同轮 stock（约第 56 次），核新 boot ID/身份/完整 cmdline/原 kernel/boot_completed=1，
再仅一次候选（约第 57 次），不自动重发。恢复路径沿用长按电源、Vol Down+Power 进 fastboot，
必要时扣电池；照片后用户手动恢复，再独立核验新 Android boot ID。
截至本节候选未 dispatch，累计仍约 55 次；不提权、不写分区，提交保留本地，不 push。


## 同轮 stock 正对照通过

实现/冻结判据提交 `a4653a0` 后，root独占设备，显式绑定433a63de，重新核初始Android
boot ID `58cb60cc-64fe-44e6-94bf-940fba7097e4`、aries/msm8960/MI 2S、三种serial、
原kernel/完整cmdline与boot_completed=1。经wrapper核product=MSM8960，仅RAM boot一次固定stock，
SHA `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
Sending/Booting OKAY（0.214/0.016秒），新Android boot ID
`ee3c1295-56b8-48be-8fcd-98698e808f4a`；身份、三种serial433a63de、原kernel
`3.4.113-perf-gd0a163f`、完整cmdline和boot_completed=1全部通过。
累计约56次RAM boot；截至本节候选尚未dispatch。
证据 `prl3-round-{initial-android,stock-dispatch,stock-android}.json` 和product/fastboot日志仅在out。
恢复路径再次确认，无提权/分区写；本地提交，不push。


## 单次候选 RAM dispatch：ABOOT 接受，照片与恢复待核验

同轮stock核验提交 `17bfa48` 后，root再次核其Android boot ID
`ee3c1295-56b8-48be-8fcd-98698e808f4a`、目标身份及完整cmdline，显式绑定433a63de，
经MSM8960 product guard，仅RAM boot一次上述冻结候选SHA
`361290fabf8e74eadbdc91132d52ec1324d714b4e42a0301aab512f8ae9c905e`。
Sending/Booting均OKAY（0.855/0.058秒，总计0.919秒），累计约57次RAM boot。
当前只确认ABOOT接受镜像，尚未取得本轮26行照片、raw SCTLR或printf功能通过证据；
用户手动恢复Android也待后续独立核验。不自动重复启动或发出重启命令。
证据 `prl3-round-candidate-dispatch.json` 和绑定product/fastboot日志仅在out；
无提权/分区写，提交保留本地，不push。


## 真机诊断完成：post-MMU SCTLR=30C5787D，printf 仍因 F=0 拒绝

本轮唯一候选 SHA `361290fabf8e74eadbdc91132d52ec1324d714b4e42a0301aab512f8ae9c905e`
的照片原件已归档，SHA `c73affdb683685cb8df92c54740732ae1aee6d0636a1e056a1fff00c4910e915`。
26行全部可读，顶部来源标签和旧banner可见，原version正文未出现；ABOOT底图条纹不遮挡数值。

```text
PASS:   00000000
PRL3:   00000000
RETURN: 00000000
CHARS:  00000000
WRAPS:  00000000
REFRESH:00000000
SCROLLS:00000000
CALLS:  00000000
ACCEPT: 00000000
RESULT: 00000000
VM1:    00000000
VMSTATE:00000008
PC:     800D8710
COUNT:  00000000
GATE:   00000000
C MUTEX:00000000
O MUTEX:00000000
IN USE: 00000000
MAGIC:  00000000
DETAIL: 00000000
E CPSR: 60000193
MPIDR:  FFFFFFFF
STAGE:  00000002
E MAGIC:32474944
SCTLR:  30C5787D
S MAGIC:334C5443
```

raw的八位为3/0/C/5/7/8/7/D。两个cookie正确；
`30C5787D & 42000000 = 0`、`& 2000 = 2000`、`& 10000000 = 10000000`，
与原TE/EE/V/TRE检查自洽，VM1=0/VMSTATE=8/PC=800D8710。
因此符合上机前冻结的完整诊断判据，取得本次既有 `84000520` post-MMU读取值。
`30C5787D & 08000000 = 0`，仅确认这一次读取所见NMFI bit27为0；
不能改称controller入口SCTLR，不能倒填prl1/prl2或推出SCR.FW、FIQ路由、F=0原因及异步安全性。

入口字段同样自洽：`60000193 & DF = 93 != D3`，STAGE=2，MPIDR为未读哨兵FFFFFFFF。
本轮原首guard因F=0拒绝，未读MPIDR、未初始化功能STATE或调用printf。
因此**SCTLR/入口诊断完成，printf功能未通过**；原28个功能guard和F前提保持，
PASS=0没有事后改判。功能已验证边界仍为固定VM路径800D8710，非自然滚屏或完整arm_init。

用户明确正在手动重启；两次配置45秒的只读等待均未取得授权目标的ADB device报告，随后绑定两种授权ADB serial及fastboot433a63de的只读枚举也均未发现目标；未发重启/boot命令。
当时恢复待核验，不能称候选自行返回。照片/判读本身未新增RAM boot，累计仍约57次。
证据 `prl3-round-{observation,recovery-wait}.json`、screen.jpg仅在out，不push。

用户随后澄清此前忘了重启、现在正在启动；此前未枚举样本属于尚未完成手动重启的等待，
不是Android恢复失败证据。恢复核验按这次手动重启继续，只读等待、不新增RAM boot。


用户这次手动恢复后只读核验通过：新Android boot ID
`2112e360-78f4-4735-8db9-b223c1690969`，transport/ro.serialno/boot serial均433a63de，
aries/msm8960/MI 2S、原kernel `3.4.113-perf-gd0a163f`、完整cmdline和boot_completed=1全符。
这是用户手动恢复，不是候选自行返回；未重发候选、未发自动重启命令，累计仍约57次。
恢复证据 `prl3-round-recovery-android.json` 与上述等待/观察记录仅在out。
本轮结论为诊断完成、printf功能未通过、手动恢复已核验；不push。

## 后续离线收口：原 FIQ 首 callee 与独立捕获的设计边界

恢复核验后，继续只读审计原先停下的 `80007754`，没有构建新候选或新增设备操作。
固定源与最终 prl3 的 `80007754..8000779C`（末端不含 `800077A0`）76 字节逐字节一致，
共 19 条 A32 指令：读取 FPSCR，先写到输入 P+0x100，再用十六条 VST1.64 将 D0..D31
写到 P..P+0xFF，最后 BX LR。正常返回时 r0=P+0x100、r1=原 FPSCR，SP/LR 不变；
没有 BL、自有栈帧、CP15 或 CPS，FPEXC 未保存。

这些是目标地址相对写；只有 P 是有效、16 字节对齐、Normal 可写保存区且 VFP/NEON
访问成功，才可视作栈写，不能由没有绝对 MMIO 常量推断任意输入都不会写 MMIO。
令 S 为原 SVC SP、N=S-0x168、P=align_down(N+0x50,16)+0x10；若 S 八字节对齐，
P 为 N+0x58 或 N+0x60，含 FPSCR 的写入末端（不含）为 N+0x15C 或 N+0x164，
均容纳于 0x168（360）字节帧。这只证明布局几何，不证明本机异步入口栈的映射、独占或可恢复性。

本步审计在正常返回地址 `80005C30` 停止。其后 `5C34` 改 FPSCR，`5C38/40` 读写 TTBR0，
`5C44/4C` 读写 CONTEXTIDR，后跟 DSB/ISB；完整 handler/异常返回仍未认证。
固定字节/逐条反汇编及两种栈对齐计算见 out 中
`prl3-fiq-first-callee-review.json`，后续设计依据见 `prl3-fiq-next-step-review.md`。

下一步优先设计独立、只终止不返回的高向量 FIQ 捕获，再决定是否实现；当前 printf guard 保持。
最小记录应明确区分 raw SPSR_FIQ/LR_FIQ、入口 CPSR 和共享 r0-r2；FIQ 下 r8-r12 是 banked 值，
不能直接复用现有异常保存帧并声称捕获了被打断 SVC 的完整寄存器。
候选需独立 record/栈，不追 CPUData、不调用 printf/OS-log、不写 GIC/timer，
先完成 raw 记录再做有限显示，重复/嵌套/缺 cookie/部分记录均不能判成功。
普通 LDR/STR latch 和 CPSID 请求没有建立原子首次记录或嵌套安全证明。

当前末 framebuffer 页 D00..1000 是 UND/ABT/panic 三份栈预留，不能因零填充便当第四栈；
原 64 字节入口帧、40 字节 renderer 栈再加独立 64 字节 record 共需 168 字节，
超过所审的 C60..D00 连续 160 字节区间，必须另审更小 terminal 帧或新存储的映射/生命周期。
prl3 字体也没有可用的 Q map/glyph，直接复用标签 FIQ 会丢 Q，须独立验字形。
这里没有指定新 SP、marker、镜像或上机判据，也没有把零区认定为可直接使用的地址。

人工构造 banked 入口的未来自测只能验证捕获代码/有限写集，不能证明真实 FIQ 投递或路由；
即使自测通过，也不能单独授权 F0 日志，仍须另列运行窗口、vector/PTE 存活、私有内存独占，
以及任何捕获令功能试验无效的条件。显示总线挂起、二次异常、纯 HANG 仍无独立 watchdog。
本步仅有界静态审查和设计收口，累计仍约 57 次 RAM boot，当前 Android 恢复事实保持，不 push。

后续已实现独立的 [host1 raw 捕获离线模型](aries-xnu-fiq-capture-model.md)：
无栈/无显示、不接入builder，15项专项与全量200项测试通过。
它只验证合成FIQ入口的寄存器银行、原始字段与有限写集；普通latch不能保留首次事件的反例也已固定。
真机私有存储、高向量接入和显示仍待设计；没有新boot候选或设备操作，F前提保持。

后续已冻结独立[fiq1合成入口/有限显示候选](aries-xnu-fiq-selftest.md)，
显式构造FIQ mode/SPSR/LR，不继续printf，也不放宽其F guard；host1仍单独保留。

fiq1后续真机17行及手动恢复验收已全部通过（PRE60000093/CPSR60000091）；
这只补齐早期合成入口/raw/有限显示证据，不能直接把固定fixture用于prl3或放宽printf F guard。

后续[原F0最小窗口审计](aries-xnu-fiq-window.md)已绑定本页prl3镜像，
从VM成功后到controller拒绝返回共32条动态指令、25次精确栈写，17项审计检查通过。
各边界另接host1做raw/拒绝重入与反例检查；API CPSR和原MRS的主机观察差异分别保留。
未接入新向量/代码页或执行printf，原guard保持；该离线步无新增RAM boot。
