# irq3：SGI第四priority word的写前原值

承接[irq2实测](aries-xnu-board-clock-irq2.md)：`0200040C` 写后读回
`0000F0F0`，在原 `813F7138` 比较失败。SGI14/15的两个00尚无同机访问契约解释，
原 `F0F0F0F0` guard保持。本步仅增加一次普通配置读取和失败报告，不放行IRQ。

## 范围与冻结判据

唯一header marker `aries.xnu_clock=irq3`，IRQ页marker `aries.xnu_irq=irq3`。
基线为 `f8390c4`。只在全implemented bank隔离检查之后、四个SGI priority写之前，
增加一次对齐32位 `0200040C` 读取，保存到 `902A2494`。该寄存器已在irq2同一映射下读取，
公开GIC保存路径也普通读取SGI/PPI priority words；这不解释14/15的访问属性。
不读有副作用的IAR、不发送SGI、不改group/control。CPU IRQ继续屏蔽，
原写入顺序、比较值、失败停止和真实IRQ功能判据保持。

仅 `IRQ1=4/STATE=0` 时，原21行中的rows4..12替换为以下九项，其余报告保持：

| 字段 | 来源与时间边界 |
|---|---|
| FAIL AT | 本次原比较指令VA，见下表 |
| MMIO | 产生失败读值的地址 |
| GOT | 原guard已取得的完整32位值，不补读 |
| EXPECT | 原比较预期值 |
| MASK | 原按位比较掩码 |
| PRE SGI | `0200040C` 在四个priority写之前的完整原值；仅FAIL AT为SGI或更后guard时采样已到达 |
| ENAB | 既有 `02000100` 初始enable快照，位于disable-bank之前 |
| PEND | 既有 `02000200` 初始pending快照，位于disable-bank之前 |
| ACTIVE | 既有first-nonzero active失败槽；到达SGI guard时表示此前各implemented bank采样均为0，不是当前或SGI14/15专属active值 |

快照来自不同时间，不可拼作同一时刻硬件状态。PRE SGI显示0不单独证明采样执行，
必须与FAIL AT所处路径配对。`PRE SGI/GOT` 相等或不同都不能单独判定RAZ/WI、
永久只读、安全归属、实际内部优先级或可安全放行。

| FAIL AT | 检查 | MMIO | EXPECT | MASK |
|---|---|---|---|---|
| `813F70FC` | implemented enable bank | `02000100 + 4*bank` | `00000000` | bank0=`FFFF0000`，其余=`FFFFFFFF` |
| `813F7140` | SGI priority四word | `02000400/404/408/40C` | `F0F0F0F0` | `FFFFFFFF` |
| `813F7170` | IRQ17 priority byte | `02000410` | `0000A000` | `0000FF00` |
| `813F7190` | IRQ17上升沿 | `02000C04` | `00000008` | `00000008` |
| `813F71C0` | PMR | `02002004` | `000000F0` | `000000FF` |

可解释的失败须五字段匹配同一行，且 `(GOT & MASK) != EXPECT`。
若再次SGI失败，只记录写前/写后与已有快照，不据此绕过guard。
成功仍须满足[原21行全部功能判据](aries-xnu-board-clock.md#上机前冻结的21行判据)。
无输出、异常或字段不自洽如实归档，不自动重发候选。

原handler/COMPLETE保持，idle/sleep/SMP reset-vector仍省略，CNTV路径仍替换，
终点仍在 `800D8786` EntropyData消费前。功能已通过边界仍为vm1的 `800D8710`。
字体沿用单独提交的I顶部横杠；不为字体新增独立设备轮次。

## 镜像与离线验证

镜像 `out/boot-probe/aries-xnu-board-irq3.img`，27,887,616 bytes，SHA-256：
`e62f43c42c69efd0bdd5e4f8d15ebf4f509d15da869c056909a95100d2942f9e`。
stock与kernelcache固定SHA沿用irq2，后者仍为 `bbc90ec2…ebe4b46`。

- 全量142项单测通过（12.606秒），新增覆盖四种PRE值均不放行同一post失败、
  恰一次写前读、异时快照保存与隔离早退未采样。17项定向测试也通过。
- 17项产物检查通过：stock kernel/ramdisk/padding/cmdline保留、v0布局/ID、
  确定性复建；相对irq2只改变header marker/ID、IRQ页及已单独验证的I字模一字节。
  handler/COMPLETE/fail `[813F7400,813F7A00)` 逐字节相同。
- 最终镜像五组完整报告栅格重放，每组14项检查通过；21行、九字段条件选择、
  真实高向量formatter/renderer、全部像素、top400清屏、40字节栈和A/B页哨兵均匹配。
- 最终镜像原helper/installer/deadline consumer整镜重放3,174,141条指令通过，
  原写序不变，新增pre样本取自显式合成A0A0A0A0输入，恰在四写之前读取/保存。
  首次重放因模型缺少pre-read输入主动拒绝；只补显式模型输入及更严格采样判据，
  未改镜像或放宽硬件guard。合成GIC/timer/IRQ仍不证明真实投递。
- 从固定irq2/irq3最终镜像提取实际setup页，成功加九种原读回失败共十场景逐笔对照通过：
  原MMIO写、停止/错误状态保持；到达SGI阶段恰多一次写前读，两个隔离早退不增加读。
  两镜像SHA与提取页偏移/哈希均绑定报告 `irq3-setup-trace-comparison.json`。
  整镜MMIO共20,352笔，比irq2多1笔；删除唯一写前读后，余下20,351笔地址/读写/值逐项相同。
- 语法、ARMv7交叉编译、IRQ对象反汇编/无relocation、固定kernelcache、
  boot-input与clock审计通过；独立静态审阅未发现阻断问题。

本地证据 `irq3-{build,final-artifact-verification,board-replay,report-render-verification}.json`、
`irq3-full-tests.log`、`irq3-board.disasm` 与相关preflight输出；均不入库。

## 设备执行计划

实现、镜像与判据本地提交后才执行设备轮次。

随后由root独占，同轮一次固定stock正对照、一次irq3候选。ADB显式绑定经核验serial，
fastboot固定433a63de并由wrapper先核MSM8960；不提权、不写分区。
恢复路径为长按电源，必要时Vol Down+Power或扣电池；先保留完整照片后手动恢复核验。
本页起草时尚无本轮设备操作，累计仍约47次RAM boot，未push。

### 同轮stock正对照通过

冻结实现/判据提交 `4be216c` 后，root只读核验初始Android仍为
`b0f244d4-3c88-4fc4-977a-03f89745d1fb`、aries/msm8960/MI 2S、
transport/ro.serialno/boot serial均433a63de，原kernel/完整cmdline及boot_completed=1。
显式ADB进入fastboot，wrapper核MSM8960后仅RAM boot一次固定stock
SHA `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`，
Sending/Booting OKAY（0.214/0.016秒）。
新Android boot ID `74e1b784-47ef-440c-a714-0ef3f1b8ccc8`，
身份、原kernel/完整cmdline及boot_completed=1全通过。
证据 `irq3-round-{initial-android,stock-dispatch,stock-android}.json` 与绑定product/fastboot日志仅在out。
累计约48次RAM boot；本条候选尚未dispatch，无提权/分区写，不push。

### 单次候选、真机诊断与手动恢复

stock记录提交 `5e0b0ed` 后，root重新核验同一stock boot ID及最终SHA，
显式绑定目标ADB进入fastboot，经MSM8960 product guard后只RAM boot一次上述irq3。
Sending/Booting OKAY（0.855/0.058秒），累计约49次RAM boot。
该dispatch先前已完成，本次交接没有重发镜像或重启设备。

用户照片21行完整转录：

```text
IRQ1:    00000004
STATE:   00000000
IRQS:    00000000
EOIS:    00000000
FAIL AT: 813F7140
MMIO:    0200040C
GOT:     0000F0F0
EXPECT:  F0F0F0F0
MASK:    FFFFFFFF
PRE SGI: 0000A0A0
ENAB:    00023FFF
PEND:    80040000
ACTIVE:  00000000
DGT1:    00000000
MASKED:  00000000
GROUP:   00000000
CPU CTL: 00000001
DISTCTL: 00000001
CONFIG:  00000000
PRIOR:   00000000
EXPIRED: 00000000
```

五字段匹配冻结的第四SGI priority word guard，失败PC因新增两条采样指令
较irq2移动8字节，符合预期。小端SGI12/13在本轮写前为A0/A0、写后F0/F0；
SGI14/15两次可见值均00/00。结合FAIL AT可确认写前采样已执行；
仍不能证明RAZ/WI、安全归属、永久不可写或真实内部优先级，不据此放宽guard。

ENAB为隔离前bit0..13及bit17置位，bit14/15为0；PEND为隔离前ID18/31置位，
不属于SGI14/15，二者均不代表priority写后状态。ACTIVE=0结合到达该guard的路径，
表示此前各implemented bank的active采样均为0，不是与PRE/GOT同时刻的快照。
CONFIG/PRIOR尚未采样，不能解释为IRQ17配置失败；真实deadline/IRQ尚未进入。

照片SHA-256 `6efa7bd031ba784725586fde64e19c678ee7b8e83f0ba0b95a9bd1ba53265f0c`，
原图及逐字段核对仅存 `out/boot-probe/irq3-round-{screen.jpg,observation.json}`。
本轮dispatch日志绑定最终镜像SHA及stock boot ID，不借用irq2现场。

用户告知正在重启后，交接会话仅普通只读ADB核验：新boot ID
`a46619c3-7297-4dc6-b432-dabc08fb6a0d`、aries/msm8960/MI 2S、
transport/ro.serialno/boot serial均433a63de、原kernel及完整cmdline、boot_completed=1全通过。
这是用户手动恢复，不是候选自行返回；证据 `irq3-round-recovery-android.json`。
累计仍约49次，无自动重发/重启、无提权/分区写，未push。

后续先离线核查该GIC版本和访问视图中SGI14/15的enable/priority可见性契约；
并独立推进原XNU自然启动日志的可达性，不以三条ARIES状态信息替代。
