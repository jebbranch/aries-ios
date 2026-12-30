# irq2：GIC setup 失败现场诊断

承接 [irq1 真机失败](aries-xnu-board-clock.md#真机结果gic-setup-冻结失败android-恢复通过)：
`IRQ1=4/STATE=0/PRIOR=CONFIG=0` 尚有 enable-bank 隔离、SGI priority 和
IRQ17 priority 整字读零三类解释。用户手动恢复 Android 已核验。
本步只补失败仪器，保留原功能候选的 GIC 访问、比较条件、MMIO 顺序与失败停止。
没有根据猜测放宽 guard、改 group/control 或继续启用 IRQ。

同机 Linux/ABOOT 已审计代码提供 disable-bank、priority A0 和 PMR F0 的写入惯例，
没有候选的 enable 全零或 SGI F0 精确读回检查；这些额外 guard 是候选的拒绝条件，
不能据参考代码声称硬件必过。优先级可写位和安全视图重编码仍无本机实测证据。

## 镜像与范围

唯一 boot header marker：`aries.xnu_clock=irq2`（输入标记，不证明执行）。
镜像 `out/boot-probe/aries-xnu-board-irq2.img`，27,887,616 bytes，SHA-256：
`55cad7217608efe340b5bbed3e421a635a57ffee6c5162e0137ef1cc77c97c76`。
固定 stock/kernelcache SHA 与 irq1 相同。

相对 irq1 最终镜像，只有 header 的 marker/ID 与 `813F7000` 的 IRQ 页不同；
原 handler/COMPLETE `[813F7400,813F7A00)` 逐字节相同，其余 payload、页表、
原 callback installer/deadline consumer、日志、高向量与 stock carrier 均保持。
不执行新 MMIO 读取；只把原读值保存在寄存器或已有数据页。
失败分支写入 `902A2480..902A2493` 五个字，setup 清零范围相应延长20字节。
原 `800D8714` idle/sleep/SMP reset-vector 省略、CNTV 替换和
`800D8786` EntropyData 消费前终止的边界均沿用 irq1，未完成完整 arm_init。

## 上机前冻结的报告判据

原 [21 行成功判据](aries-xnu-board-clock.md#上机前冻结的21行判据) 保持。
仅当 `IRQ1=4` 且 `STATE=0` 时，原 TOKEN A/B、RAW A/B、CLOCK 五行替换为：

| 字段 | 含义 |
|---|---|
| FAIL AT | 本次失败的原比较指令 VA，不是猜测的异常 PC |
| MMIO | 产生失败读值的寄存器地址 |
| GOT | 本次已经取得的完整原始32位读值，不进行第二次 MMIO 读取 |
| EXPECT | 冻结比较条件所需值 |
| MASK | 与 GOT 按位 AND 后参与比较的位 |

可解释的诊断必须同时满足：五字段与下表同一行匹配，且
`(GOT & MASK) != EXPECT`。setup 失败不能称 CPU0 IRQ 功能通过。
成功/其他错误/非零 STATE 沿用原21行，不替换字段。

| FAIL AT | 检查 | MMIO | EXPECT | MASK |
|---|---|---|---|---|
| `813F70FC` | implemented enable bank 已禁用 | `02000100 + 4*bank`，bank 由 TYPER 约束 | `00000000` | bank0=`FFFF0000`，其余=`FFFFFFFF` |
| `813F7138` | 四个 SGI priority word | `02000400/404/408/40C` | `F0F0F0F0` | `FFFFFFFF` |
| `813F7168` | IRQ17 priority byte | `02000410` | `0000A000` | `0000FF00` |
| `813F7188` | PPI17 上升沿 bit3 | `02000C04` | `00000008` | `00000008` |
| `813F71B8` | PMR | `02002004` | `000000F0` | `000000FF` |

无输出、异常、字段不自洽均按原样记为未获得可解释诊断，不自动重发。
一次失败读回只证明本次观察值；不单独证明安全世界、寄存器永久不可写、
优先级实现精度或真实中断投递。`GROUP=0/control=1` 的解释边界保持。

## 离线验证

- 全量141项单测通过（11.977秒）；语法、脚本检查与ARMv7交叉编译通过。
- 单测包含九种读回故障：bank0、bank1、四个 SGI word、IRQ17 整字读零、config 和 PMR；
  确认原 guard 仍停止，五字段准确，退出前 mask17，无 group/control/EOI 写入。
- 三项报告回归验证字段 ABI、仅指定 error/state 替换五行、真实高向量 formatter 输入和字模。
- 最终镜像五组独立 report 重放，每组14项检查通过：真实formatter/renderer、21行字符串与
  全部像素栅格、top400清屏、40字节栈、ROX/A/B页与哨兵、显示写均匹配。
- 17项产物检查通过，包含固定输入、stock kernel/ramdisk/padding/cmdline、容器ID/布局、
  确定性复建、相对irq1只有上述header和IRQ页差异、handler/COMPLETE保持。
- 最终镜像完整原consumer重放通过，与irq1完整成功路径每笔MMIO读写序列相同；
  独立执行新旧实际镜像setup页，成功和七个定向失败的MMIO读写、error/state/终点均一致。
  五字段packet逐项对应本次已有read值、实际guardPC和冻结谓词，没有新增MMIO读取。
- 语法、ARMv7交叉编译、修改汇编对象与反汇编、无relocation、固定kernelcache/boot-input/clock审计通过。

证据仅本地：`irq2-build.json`、`irq2-final-artifact-verification.json`、
`irq2-report-render-verification.json`、`irq2-failure-predicates.json`、
`irq2-board-replay.json`、`irq2-independent-trace-comparison.json` 及 preflight 日志。
合成输入不是硬件GIC证据；像素模型不证明物理显示或日志可达性。

## 设备执行计划与结果

本地验证和本页冻结提交后，由root独占核验当前Android身份/新boot ID，
同轮一次stock正对照后仅RAM boot一次irq2。所有ADB显式绑定经核验目标，
fastboot固定 `-s 433a63de`，wrapper先核product=MSM8960；不提权，不写分区。
长按电源恢复，必要时Vol Down+Power或扣电池；候选后先保留完整照片，再手动恢复核验。
本页冻结时尚无irq2设备操作，累计仍约45次RAM boot；不推送。

### 同轮stock正对照通过

冻结实现与判据提交 `8488af6` 后，root核验初始Android boot ID
`b3b8cad4-85e4-4195-8b00-3cabaf0eed3f`、aries/msm8960/MI 2S、
transport/ro.serialno/ro.boot.serialno均433a63de、boot_completed=1及原kernel/cmdline。
显式绑定ADB进入fastboot，wrapper先核product=MSM8960，再仅RAM boot一次固定stock
SHA `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`，
Sending/Booting OKAY（0.213/0.016秒）。随后普通只读ADB核验新boot ID
`119d3189-ed0a-4d81-a4d0-e200f15e4d3a`，身份、原kernel/完整cmdline及boot_completed=1全符。
累计约46次RAM boot；本条irq2候选尚未dispatch。证据仅本地：
`irq2-round-initial-android.json`、`irq2-round-stock-{dispatch,android}.json`和product/fastboot日志。

### 单次irq2已dispatch，屏幕待验

stock gate记录提交 `fb86085` 后，再核目标身份、同一stock boot ID/cmdline、
最终候选SHA及三份绑定该SHA的通过报告（完整consumer、17项产物与报告栅格重放）。
显式ADB进入fastboot，固定433a63de并由wrapper核product=MSM8960，
仅执行一次 `fastboot -s 433a63de boot out/boot-probe/aries-xnu-board-irq2.img`；
Sending/Booting OKAY（0.856/0.058秒），累计约47次RAM boot。
此时只证明ABOOT接受镜像，完整21行与五字段现场、后续手动恢复均待验，
不判定GIC guard或真实IRQ已通过，不自动重发或重启。
证据仅本地：`irq2-round-candidate-dispatch.json`、
`irq2-round-candidate-{product,fastboot}.log`。无提权或分区写命令，不推送。

### 真机结果：第四个SGI priority word读回失败

用户提供的完整21行照片经两人独立核对：

```text
IRQ1:    00000004
STATE:   00000000
IRQS:    00000000
EOIS:    00000000
FAIL AT: 813F7138
MMIO:    0200040C
GOT:     0000F0F0
EXPECT:  F0F0F0F0
MASK:    FFFFFFFF
GETDEC:  00000000
SETDEC:  00000000
READS:   00000003
TIMERR:  00000000
DGT1:    00000000
MASKED:  00000000
GROUP:   00000000
CPU CTL: 00000001
DISTCTL: 00000001
CONFIG:  00000000
PRIOR:   00000000
EXPIRED: 00000000
```

五字段符合冻结表的SGI行，`(0000F0F0 & FFFFFFFF) != F0F0F0F0`。
实际镜像 `813F7134` 为 `ldr r1,[r8],#4`，`813F7138` 为 `cmp r1,r0`；
失败路径保存既有r1并以r8-4记录地址，没有第二次MMIO读取。
本次已通过所有implemented enable-bank隔离和前三个SGI priority word；
第四个word `0200040C` 的小端四byte对应SGI12/13=`F0`、SGI14/15=`00`。
尚未执行IRQ17 priority RMW、config、PMR或真实deadline/IRQ投递；功能冻结判据未通过，
但失败仪器取得了可解释现场。不能把本轮精确地址倒填为irq1当时的实测。

单次读值不能证明SGI14/15安全分类、永久只读/未实现、实际内部优先级或当前安全世界。
保留原guard，不凭猜测忽略这两个byte。后续须先查同机代码和GIC契约，再冻结最小实验。
照片还显示I/1字形接近，用户已反馈；后续字模调整单独提交，不改变本次照片或镜像SHA。

照片SHA-256 `8d6c9fc6bb16f567b4ea297826249c5d70bd0e578763849f49d052e6c007341d`；
`irq2-round-screen.jpg`、转正预览和 `irq2-round-observation.json` 仅保存在out，不入库。
用户手动重启后，普通只读ADB核验新boot ID
`b0f244d4-3c88-4fc4-977a-03f89745d1fb`、aries/msm8960/MI 2S、三种serial均433a63de、
Linux `3.4.113-perf-gd0a163f`、完整原cmdline和boot_completed=1。
证据 `irq2-round-recovery-android.json` 属手动恢复，不是候选自行返回；
未自动重发/重启，累计仍约47次RAM boot，无分区写命令，不推送。

### SGI14/15同机契约复核：尚无放行依据

随后仅离线复核已保存的同机二进制和公开参考，没有新增设备轮次：

- installed Linux的 `C0A6C110..124` 对SGI/PPI八个priority word统一写A0，
  `C0A6C12C` 写PMR=F0；ABOOT的 `88F0C484` 循环也包含SGI14/15。
  两者都没有候选F0的精确读回guard，不能据此保证14/15可精确读回。
- installed `handle_IPI=C010D8E4` 的正常分派范围为ID1..7；14/15进入unknown IPI分支。
  但 `gic_handle_irq` 的 `C0102C94..2CA8` 对任意ID<16先EOI原token再调用handle_IPI，
  `gic_raise_softirq=C0119898..9904` 也没有14/15专属过滤。
  软件未把14/15定义为正常IPI，不能证明硬件不会投递它们。
- 公开参考 [gic.c](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/blob/lineage-18.1/arch/arm/common/gic.c)
  blob `9dd434700a9350045052fe931c9267bf4d03785b`，SHA-256
  `0734fdd1cd203944666e5967a3b509e8f17dabf3d2cffa589289e8ab0fb422be`；
  第439..453、568..601、959..984行分别对应SGI接收、CPU初始化和SGI发送。
  这是参考源码，未认定与installed Linux完全同源；本地来源清单为 `out/gic-research/source-manifest.json`，
  installed初始化/接收反汇编为 `installed-gic-contract.disasm`。

现有来源仍不能解释两个00：固定零、RAZ/WI、未实现/保留、安全归属和真实内部优先级均未确认。
原guard保持。下一步候选可先只补第四word的写前原值及已有enable/pending/active快照，
与已取得的写后值配对；不改priority写入，不改group/control、不发送SGI、不读取有副作用的IAR。
该方案尚未实现或冻结，新增读数也不能单独作为放宽guard的依据。

### 后续board报告的I/1字模可读性

用户照片反馈I/1难以区分。原高向量报告字模I为 `18 18 18 18 18 18 7E 00`，
数字1为 `18 38 18 18 18 18 7E 00`，只有1个源像素差，绘制后也只有4个屏幕像素差。
在结果基线 `6bae351` 之后，仅对 `XNU_BOARD_CLOCK` 模式给I增加顶部横杠，
改为 `7E 18 18 18 18 18 7E 00`；数字1保留左肩和底座，两者增至5个源像素差。
数字0已有内部斜线，字母O内部留空，保持原样。

八种board/DGT/register编译组合验证通过：四个board页仅偏移 `0x868` 一个字节
`18→7E`；四个非board页逐字节不变，4096字节布局及无relocation通过。
真实 `FFFF01B0` renderer在旧/新字模分别绘制I1、IRQ1、FAIL AT、0O，共八次，
实际输出像素与编译字模全符。全量141项单测通过（12.025秒），修改汇编的编译和反汇编完成。
本地证据为 `font-readability-verification.{py,json,log}`、
`font-readability-full-tests.log`、`font-readability-report.disasm` 和
`font-readability-preview.png`；预览是主机执行真实renderer的输出，不是新真机照片。

此次只改变后续board报告字模，没有新设备操作或新boot image。
本次irq2镜像/冻结报告SHA均保持；重放本轮冻结镜像应使用 `8488af6` 的构建代码，
不要用后续字模源码覆盖原irq2产物。后续新候选须使用新marker并重新冻结验收，
本次实测及失败判据不变，累计仍约47次RAM boot。
