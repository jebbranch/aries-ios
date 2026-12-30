# plg1：把真实 timebase panic 文本显示出来

用户希望看到XNU屏幕日志。当前[irq3](aries-xnu-board-clock-irq3.md)仍在GIC setup停止，
不为显示日志放宽它的guard。本候选独立回到[exc3](aries-xnu-exception.md)已捕获的
真实timebase panic，以原格式及原实参验收屏幕输出链路。
这不是正常启动滚屏，不验证完整 `_printf`/OS log/msgbuf，也不续行panic。

当前状态：同轮stock通过后，plg1仅RAM boot一次；照片完整满足冻结九行+三行判据，真实panic文本显示通过，用户手动重启后的Android身份与启动状态也已只读核验通过。

## 固定来源与执行边界

- kernelcache为iPhone5,1 / 14G61，SHA-256
  `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`。
- 原timebase helper `800DE7D0` 的invalid constant路径调用原 `_panic=80026D80`，
  caller LR=`800DE88B`，R0=`80399293`、R1/R2=`0/1`。本候选保留原helper/caller/format字节，
  不合成频率，不启用DGT provider、VM bootstrap、GIC或IRQ。
- 原format（包括首尾双引号）为 `"rtclock timebase_callback: invalid constant %ld / %ld"`。
  只接受这条已审计仅需两个寄存器varargs的路径。现有panic捕获切换了SP，
  不保留调用者原SP，故不尝试解码任意format或栈上varargs。
- 现有panic capture先锁定并保存原record/frame，再调用新控制页；
  控制页核对kind、PC、caller、format及两个真实实参与record/frame一致，
  从frame取值构造va_list，调用原 `__doprnt_log=80030788`。
  字符经原 `conslog_putc=80031160` 的guarded入口替换进入已有screen sink。
  不匹配的异常保持原报告，不尝试解引用任意传入地址。
  这是父capture的私有入口，依赖其已设置的固定、8字节对齐紧急栈及record lock，
  不支持任意SP调用；本路径重放中SIMD保持不等于通用formatter的SIMD保存契约。

唯一header及控制页marker均为 `aries.xnu_log=plg1`。
控制页VA/PA=`813F4000/853F4000`，复用screen sink=`813F8000`、data=`813FA000`，
payload止于 `813FB000`，均在现有初始30MiB线性映射内；不走后续VM保护/allocator，
不宣称这些页已被拆成最终ROX/RWXN权限。DATA所在初始L1[813]描述符
为 `85310402`，是privileged RW、XN=0的1MiB section；manifest已按此覆盖board模式字段。

本模式的screen INIT仅清 `[90000000,902A2000)`，保留末页
`[902A2000,902A3000)` 的capture record、frame、报告模板和当前紧急栈。
原board模式的INIT字节与整镜保持不变。日志从row10（像素y272）开始，
上方保留原九行异常报告；显示刷新仍只使用已验证的两处显示MMIO及原有限等待。
无新增timer/GIC/调试寄存器访问，不改变安全视图。

## 上机前冻结的画面判据

完整成功必须同时满足：

1. 上方原九行异常报告为PANIC；PC=`80026D80`、LR=`800DE88B`、
   CPSR=`800000B3`，FSR/FAR为N/A，R0/R1/R2=`80399293/00000000/00000001`。
2. 下方依次出现以下三行，区分适配层标签与XNU原始文本：

   ```text
   ARIES: captured XNU panic text follows
   "rtclock timebase_callback: invalid constant 0 / 1"
   ARIES: panic formatter returned
   ```

3. 完成标签只在原formatter返回且内部原文本计数检查通过后输出；
   仍需原九行报告完成，不能只见一行文字就判定整体通过。

异常报告不同、无文本、缺完成标签、文字错误、旧画面或黑屏均按实际记录，
不自动重发。不因本次输出宣称中断可用、完整arm_init、正常启动日志或滚屏成功。
它的用途是让真实XNU诊断内容可读，为后续日志链路提供一个有真机判据的最小闭环。

## 复现与设备纪律

```bash
python3 tools/build_kernel_mmu_probe.py \
  out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  --screen-profile out/display-research/aboot-command-profile.json \
  --xnu-console --xnu-exception-report --exception-registers --panic-log \
  -o out/boot-probe/aries-xnu-panic-plg1.img
```

先完成本地测试、固定源审计、独立确定性复建、inspect/stock保留检查、
实际helper→panic capture→原formatter→sink→原报告的最终镜像重放及像素核对，
提交实现与判据后才执行一次同轮stock、一次候选。
root独占设备；ADB显式绑定经核验serial，fastboot固定433a63de并先核MSM8960。
恢复路径为长按电源，必要时Vol Down+Power或扣电池；先留照片，再手动恢复并核验。
全程RAM-only，不提权、不写分区、不push。

离线准备时累计约49次RAM boot，最近手动恢复boot ID
`a46619c3-7297-4dc6-b432-dabc08fb6a0d`。当时尚未执行plg1设备轮次。

## 本地冻结验证

基线提交为 `d8f62f8`；候选镜像SHA-256：
`cbd62d19692f5307608ddc7c8e4559b4f6a4090f64d94e271adee6dcc5b9b64c`。
固定stock SHA-256为
`fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。

- 全量153项单测通过；Python/shell语法、ARMv7/Krait交叉编译及三份相关汇编的编译/反汇编检查通过，无relocation。
- 独立27项产物检查通过；另一输出路径复建逐字节相同。v0布局/ID正确，原stock kernel（candidate文件偏移6144）、kernel padding、ramdisk及尾部逐字节保留；cmdline仅追加一次 `aries.xnu_log=plg1`。header只改变kernel size/cmdline/ID，包含原非零os_version的其他字段均保留。
- 固定kernelcache、boot-input、clock契约离线审计已完成。未启用新模式时，irq3与本次准确基线exc3逐字节相同；不能把本次exc3复建与更早不同源码版本的产物混比。
- `tools/audit_xnu_panic_log.py` 对最终镜像完成22项检查、2,887,752条指令。
  从原helper的合成0/1输入开始，原调用确实到达PC/LR/CPSR=`80026D80/800DE88B/800000B3`；
  原panic formatter恰好调用一次，前后两条适配层标签各调用一次原formatter。
  123个sink字节、全部transcript行、包括原九行报告的完整可见framebuffer逐像素符合独立参考。
  controller返回后GPR/CPSR/SP/LR、frame及record关键字段、D0..D31保持；
  完成状态为status3/busy0/accepted1/formatter_returned1，3次换行、4次logger刷新；
  加上九行报告，共5对既有显示写，无MMIO读、越界写、代码变化或模型fault。
- 仪器负向验证：控制页入口换为 `bx lr` 并重算合法容器ID/manifest SHA时，
  原九行仍可完成，但9项日志检查失败；修改原format也被固定源guard拒绝。
  两种变异仅在主机内存中完成，未修改冻结镜像。

证据仅留out：`plg1-{build,helper-panic-replay,audit-self-check,legacy-regression}.json`、
`plg1-full-tests.log`及汇编反汇编输出。重放命令：

```bash
python3 tools/audit_xnu_panic_log.py \
  firmware/extracted/kernelcache.iphone5.macho \
  --image out/boot-probe/aries-xnu-panic-plg1.img \
  --manifest out/boot-probe/plg1-build.json \
  -o out/boot-probe/plg1-helper-panic-replay.json
```

这是主机软件集成验证：MPIDR模拟为CPU0，原显示等待循环被加速，
没有模拟真实MMU/cache权限和显示总线。自然可达性依据仍是此前exc3真机捕获，
本节主机验证不能代替真机判据；本轮硬件结果见后文照片与恢复核验。

## 同轮stock正对照通过

实现/判据冻结提交 `e711fcc` 后，root确认初始Android仍为
`a46619c3-7297-4dc6-b432-dabc08fb6a0d`，身份/serial及完整原cmdline通过。
显式绑定433a63de进fastboot，wrapper核product=MSM8960后，仅RAM boot一次固定stock
SHA `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。Sending/Booting OKAY（0.213/0.016秒）。
新Android boot ID `5d2b0be0-6f2a-4260-ac29-044640341f53`；aries/msm8960/MI 2S、
transport/ro.serialno/boot serial均433a63de，原kernel/完整cmdline及boot_completed=1全符。
证据 `plg1-round-{initial-android,stock-dispatch,stock-android}.json`及product/fastboot日志仅在out。
累计约50次RAM boot；本条plg1候选未dispatch，无提权或分区写，未push。

## plg1单次dispatch记录（当时画面待核）

同轮stock自报通过并提交 `08c93b0` 后，root重新核对设备身份、
完整原cmdline和stock boot ID `5d2b0be0-6f2a-4260-ac29-044640341f53`，
确认冻结镜像和三份本地preflight/replay/artifact报告绑定同一SHA。
显式ADB进fastboot，wrapper核MSM8960，仅执行一次
`fastboot -s 433a63de boot out/boot-probe/aries-xnu-panic-plg1.img`。
SHA `cbd62d19692f5307608ddc7c8e4559b4f6a4090f64d94e271adee6dcc5b9b64c`，
Sending/Booting OKAY（0.855/0.057秒）；累计约51次RAM boot。

本条dispatch归档时只证明ABOOT接受镜像并开始执行，当时尚无屏幕证据；照片验收见下一节。
本轮无iOS侧boot ID；`5d2b0be0-6f2a-4260-ac29-044640341f53`为dispatch前Android身份。
`plg1-round-candidate-dispatch.json`及绑定product/fastboot日志只留out。
不自动重发/重启；下一步先采集完整画面，对照冻结九行+三行判据，再手动恢复并核验Android。
没有提权、flash/erase或其他分区写命令，未push。

## 真机照片与手动恢复：冻结判据全部通过

用户提供照片并报告设备已重启。root归档原图，顺时针旋转90度阅读，
独立只读审阅也逐项确认以下内容，没有需要猜填的模糊字段：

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

ARIES: captured XNU panic text follows
"rtclock timebase_callback: invalid constant 0 / 1"
ARIES: panic formatter returned
```

原文本首尾双引号、`timebase_callback` 下划线、`0 / 1` 和完成标签均完整可见。
它与冻结提交 `e711fcc` 的九行+三行判据全部一致；结合提交 `88729a5`
已绑定的单次dispatch，判定 **plg1真机固定panic文本显示通过**。
镜像SHA-256仍为 `cbd62d19692f5307608ddc7c8e4559b4f6a4090f64d94e271adee6dcc5b9b64c`，
原照片SHA-256为 `57b5c9ed4206e86d2303cfdf9ccffbbe23a04403d8a3cd1edb46936685ec8bf3`。
原照片、便于阅读的旋转预览及逐字段observation只留out：
`plg1-round-screen.jpg`、`plg1-round-screen-upright.png`、`plg1-round-observation.json`。

随后仅运行既有脚本的只读 `recovery-report`，没有请求设备再次重启或RAM boot。
新Android boot ID `0c1a0a96-018b-43ea-9f7d-ada39eb4bd82`，
不同于同轮stock的 `5d2b0be0-6f2a-4260-ac29-044640341f53`；
aries/msm8960/MI 2S、transport/ro.serialno/boot serial均433a63de，
原kernel `3.4.113-perf-gd0a163f`、完整原cmdline及boot_completed=1全符。
`plg1-round-recovery-android.json`证明用户手动恢复，不能记为候选自行返回。
累计仍约51次RAM boot；本次照片归档/恢复核验新增0次。

### 本轮新增的结论与边界

本轮在真实硬件证明：自然timebase失败调用被capture，保存的原format/0与1实参
经原XNU formatter和已有screen sink形成可读文本，并达到formatter返回后的完成标签；
原九行异常报告也完整显示。它推进的是诊断输出能力，没有推进vm1的初始化验收地址。

照片不能直接读取私有STATE状态/计数或iOS侧boot ID；123字节、内部status3及刷新计数
仍是本节之前主机重放的验证项，不把它们当作本轮直接采样。
真机完整 `_printf`/kprintf callback、正常启动日志/滚屏、完整arm_init、GIC/IRQ、驱动和用户态
仍未验证。后续主机已完成原gate=0、映像外synthetic调用者的受限literal联合返回，
范围和映像内caller未审分支见[正常日志审计](aries-xnu-natural-log.md#联合原console与os-log受限literal完整返回)。后续先离线找出已达路径上的原生正常日志调用点及其依赖，保留irq3原guard。
全程无提权、自动重发或分区写命令，未push。

后续[正常日志离线审计](aries-xnu-natural-log.md)已补充vm1执行PC入口观测。
同版printf/vprintf实际选择callback=`8003111D`，并非本模式显式选用的
conslog=`80031161`；现有hook不会自动覆盖完整wrapper的输出。
