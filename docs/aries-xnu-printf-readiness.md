# rf1：F0 窗口内采样原 printf 的前提条件

基线为 `9fe4603`，承接 [fw1 的有界终止观察器](aries-xnu-fiq-window-device.md)。
prl2/prl3 真机在原 controller 首个 CPSR guard 返回，MPIDR、thread/count、原 gate/locks、
callback 与 FPEXC 均未由该 controller 读取。本轮单独采样这些真实值，区分是否存在
F 位以外的调用前提拒绝条件；不调用原 printf、formatter、logger INIT 或日志 callback。

**本轮不建立 printf 可放行的结论。** `RF1 RETURN` 只表示观察器按定义完成收束；
其中 `ERROR` 可以非零，表示取得了首次前提拒绝的现场。`DONE=31524459` 仅在本轮
列明的全部前提通过后写入。无论其是否通过，都不修改旧 prl3 的 F guard，
不继续 `arm_init`，也不推断硬件 FIQ 投递、安全路由或异步 printf 安全性。

## 固定输入、布局和分派

- marker：`aries.xnu_read=rf1`。
- 固定 fw1 输入 SHA-256：
  `e1e5b095000807bdce21497f8ab07ccc11f105116e6710f0f3ba449efd66cf28`。
- 固定 stock SHA-256：
  `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
- 固定 14G61 kernelcache SHA-256：
  `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`。
- 最终候选 SHA-256 为 `d377b1331ef4f81524763448db6b88342d660fb64d9879edb84239f48203c899`。
- observer 页 SHA-256 为 `5960c54b5632accf6be1f1a9a3d98be7106b63390db7f12203d801fda1a92300`。
- 模板与 controller 页 SHA-256 为 `e3056115ef1eaf64aacfbc941088437d4cf8d529cdeccde61e546815e0b8c682`。

| 区域 | rf1 用途及边界 |
|---|---|
| `813F4000/5000/6000/7000` | 保留 DGT、VM、旧 controller、旧失败报告；VM 仅改本轮分派 |
| `813F8000` | 复用 fw1 terminal capture、arm、独立栈报告与刷新；finish 改为 rf1 收束 |
| `813F8400..8600` | rf1 专用 finish，第一步关闭 active gate，再验收诊断 |
| `813F9000..9800` | rf1 不可变报告模板及来源表，不与新 controller 重叠 |
| `813F9800..A000` | 新独立 A32 readiness controller，执行有限读取及专属 snapshot 写入 |
| `813FA000` | 保留镜像自带零值 gate，ARMED=`31574641` |
| `813FA040..A09C` | 新 controller 独占的 23-word snapshot；既有 RW/XN 映射、镜像自带零值 |
| `902A2C60..2CA0` | 既有 64-byte observer record |
| `902A2CA0..2CC0` / `2CC0..2D00` | 既有行缓冲 / 独立绘图栈；保留双 record canary 与低栈 canary |
| 高向量 `+1C` → `+1C0` | 保留通往 `813F8000` 的 literal veneer，不进入原 XNU FIQ 后续链 |

VM 已验收 `0/8/800D8710` 后，沿既有 `813F57D0` arm wrapper 初始化并打开窗口。
原 controller 分派的 `813F57E8` 为 `MOVW r12,#6000`，word `E306C000`；
rf1 仅把该 word 改成 `MOVW r12,#9800`，word `E309C800`。
`813F57EC` 的 `MOVT r12,#813F` 与 `813F57F0` 的 `BLX r12` 不变。
`813F57F4` 仍跳到本轮 finish，先清 gate，再验收 controller 已完成的专属 snapshot。

旧 `813F6000` 页逐字节保留固定 fw1 输入，其中原 guard `813F6030..603C`
字节仍为 `df100ce2d30051e3b002001a`；fw1 已有的 `603C` F1 skip 分支也保留。
该页在 rf1 正常路径不可达。rf1 是独立候选，不改旧 fw1 builder 的输出或既有判据。

## 23-word 诊断 ABI 与有限读取

新 controller 入口的 `r0` 必须等于其入口 SP，后者仍指向 VM 原 64-byte 帧。
controller 用原 caller 的 64-byte 保存帧保护上下文，readiness 字段直接写入其独占的
`813FA040..A09C`，不进入原 STATE/INIT 或通用 logger。该区与 gate、observer record、
缓冲及绘图栈分离。返回恢复完整 GPR/CPSR/SP/LR；本轮只读取 FPEXC，
不保存、修改或使用 VFP/NEON 数据寄存器。
在进入新 controller 前，VM 原 `813F57D4..57E0` 仍把其未来旧诊断槽
`入口SP-80..入口SP-65` 清零；这16字节位于新 controller 的64字节保存区之外。
它们只是保留的旧 VM 写入，不承担 rf1 完成语义，须单独纳入 active 窗口的精确写集。

`813FA040` 起的 snapshot ABI 如下。字段在 active 窗口内逐步写入，
其存在不表示 FIQ 捕获时的 controller 已经读完全部字段。
FIQ 路径不返回被打断的 controller，因此不会在终止报告后继续更新该 snapshot；
这是一条专用终止观察契约，不是一般共享 logger 的异步安全证明。

| offset | 字段 | 读取对象或含义 |
|---|---|---|
| `00` | `cpsr` | 新 controller 的原始入口 CPSR |
| `04` | `mpidr` | 完整 MPIDR；仅以低八位判 CPU0 |
| `08` | `thread` | TPIDRPRW 原始值，后续解引用前先检查范围与对齐 |
| `0C` | `tcount` | `[thread+5A0]` |
| `10` | `pcount` | `[80402E70]` |
| `14` | `oscount` | `[80436950]` |
| `18` | `lock` | `[80407BA4]` |
| `1C` | `cb0` | `[8003111C]` |
| `20` | `cb1` | `[80031120]` |
| `24` | `fpexc` | FPEXC 原始值；本轮仅检查 EN bit30 |
| `28` | `error` | 首次 readiness 拒绝码；通过为零 |
| `2C` | `addr` | 首次拒绝的实际内存读取地址，或 CPSR/CP 寄存器读取指令 PC |
| `30` | `act` | 与该 guard 对应的实际原始值 |
| `34` | `exp` | 该 guard 的冻结期望值；掩码/范围关系以 manifest 为准 |
| `38` | `done` | 仅全部前提通过时为 `31524459`，其余为零 |
| `3C` | `entrysp` | 新 controller 的入口 SP |
| `40` | `framearg` | 新 controller 的原始 `r0` 参数 |
| `44` | `framecpsr` | 经 frame/SP guard 后读取的 VM 原帧 CPSR |
| `48` | `vm1` | 本 controller 读取的 `[902A2060]` |
| `4C` | `vmstate` | 本 controller 读取的 `[902A2064]` |
| `50` | `pc` | 本 controller 读取的 `[902A2068]` |
| `54` | `dgtstate` | 本 controller 读取的 `[902A2000]` |
| `58` | `dgtstatus` | 本 controller 读取的 `[902A2004]` |

未执行的 raw 读取字段初始化为 `FFFFFFFF`；`error/addr/act/exp/done` 初始化为零。
因此 `FFFFFFFF` 可能是未读哨兵，不能当作硬件读数；只有按冻结控制流已执行的字段才能称 raw 样本。
首次 guard 失败后不继续进行后续读取，保留该次 `ERROR/ADDR/ACT/EXP` 后返回。

最低前提集合为：入口是 A32 SVC/I1/F0；MPIDR 低八位为零；
framearg=entrysp，栈八字节对齐且在原 controller 的允许范围；原帧满足
`(framecpsr & BF)==93`，即 A32 SVC/I1，允许原帧 F 位不同；
TPIDRPRW 四字节对齐且在 `80000000..82FFF000`；TCOUNT、PCOUNT、OSCOUNT、LOCK 均为零；
CB0/CB1 与保留的两字 patch 一致；FPEXC.EN=1。
本 controller 另采样并检查 VM=`0/8/800D8710`、DGT=`6/0`，五个值追加保存于
`813FA088..A098`。屏幕前三个 VM 字段仍读取既有 live endpoint `902A2060/64/68`，
不与这五个追加 snapshot 混称同一次采样；readiness 首次拒绝则由 ACT 保留其实际输入。
VM 端点状态还由本轮 finish 独立验收，不能仅凭 DONE 推定。
具体 error 枚举、指令 PC、检查顺序、掩码和范围关系由 `printf_readiness.manifest`
随最终代码一并冻结；最终镜像需逐项核对，不能在看到照片后更改期望。

**callback 两字只核对既有 patch 一致性。** 本轮预期 `CB0=F000F8DF`、
`CB1=813F8100`，但 `813F8100` 所在原 logger 页已被 terminal observer 覆盖，
当前不是可调用的日志后端。即使两个值符合，也只能说保留了该 patch，不能称回调可用。
本候选的正常、拒绝和报告路径均不得调用它。

## 上机前冻结的 32 行画面

本轮预算 stock 第62次、候选第63次 RAM boot，各一次，不自动重试。
先完成全部本地预检、固定输入/镜像 inspect/逐字节保留检查和同轮 stock 正对照，
再 dispatch 候选。恢复路径沿用长按电源、必要时按键进入 fastboot/recovery 或扣电池。
只做 RAM boot；候选 terminal 后等待用户提供完整清晰照片，再由用户手动恢复。

正常报告的行顺序冻结如下；RAW 使用同一字段布局与来源标识，不能套用 RETURN 的字段含义。

```text
RF1 RETURN
VM1:    XXXXXXXX
VMSTATE:XXXXXXXX
PC:     XXXXXXXX
PRE:    XXXXXXXX
SP:     XXXXXXXX
E CPSR: XXXXXXXX
CPSR:   XXXXXXXX
SPSR:   XXXXXXXX
LR:     XXXXXXXX
R0:     XXXXXXXX
R1:     XXXXXXXX
R2:     XXXXXXXX
MPIDR:  XXXXXXXX
THREAD: XXXXXXXX
TCOUNT: XXXXXXXX
PCOUNT: XXXXXXXX
OSCOUNT:XXXXXXXX
LOCK:   XXXXXXXX
CB0:    XXXXXXXX
CB1:    XXXXXXXX
FPEXC:  XXXXXXXX
ERROR:  XXXXXXXX
ADDR:   XXXXXXXX
ACT:    XXXXXXXX
EXP:    XXXXXXXX
DONE:   XXXXXXXX
GATE:   XXXXXXXX
CAN A:  XXXXXXXX
CAN B:  XXXXXXXX
STATE:  XXXXXXXX
COMMIT: XXXXXXXX
```

**RETURN 诊断收束必须同时满足所有观察器字段与关系：**

| 行或关系 | 冻结要求 |
|---|---|
| 来源标题 | 完整 `RF1 RETURN`，不是 RAW、FAIL、条纹、旧画面或部分文本 |
| `VM1 / VMSTATE / PC` | `00000000 / 00000008 / 800D8710` |
| `PRE / E CPSR` | 两个完整 raw 值逐 bit 相等，且各自低八位为 `93`；不固定 flags 或 A 位 |
| `SP` | `803E6F00`，八字节对齐，为本轮从既有初始 SP/固定调用路径推导的冻结预期 |
| 六 raw：`CPSR/SPSR/LR/R0/R1/R2` | 全零，表示本轮 finish 对空 raw record 的验收；不能据此证明没有硬件 FIQ |
| `GATE` | `00000000` |
| `CAN A / CAN B` | `A55A3CC3 / 5AA5C33C` |
| `STATE / COMMIT` | `00000004 / 31574652` |

32行均使用最终高向量的既有字形，文字区域为 x=`16..573`、y=`16..527`（含端点），
最后像素 byte 地址 `90116549`，不接近末 framebuffer 页的 observer record/缓冲/绘图栈。
模板来源表止于 `813F9680`，与 `813F9800` 新 controller 入口之间保留间隔。

这些关系只确认 observer 正常收束。还须独立判读 readiness：

- `ERROR=0`、`DONE=31524459`，且 MPIDR、thread 范围/对齐、四个零状态、
  callback 两字和 FPEXC.EN 的实际字段全部符合 manifest，才能称“本轮采样的全部前提通过”。
  `ADDR/ACT/EXP` 应保持零。仍不得称 printf 可放行。
- `ERROR!=0`、`DONE=0`，且 `ADDR/ACT/EXP` 与冻结的首次失败 guard、已读字段和未读哨兵
  自洽时，是有效的首次拒绝诊断。保持原实际值，继续围绕该分支研究，不能通过放宽 guard 消去失败。
- `ERROR=0` 且 DONE 不是完成值、ERROR 非零却 DONE 为完成值、未读字段伪装为样本，
  或 observer 的任一字段/关系不符，都不构成完整有效的 RETURN 诊断。

若出现 `RF1 RAW`，保存全屏和六 raw 的原始值，不用 RETURN 的空 raw、正常 CPSR 或
readiness 完成关系解释。基础完整性要求沿用 observer：STATE=2、COMMIT=`31574643`、
GATE=0、双 canary 正确；入口为 A32 FIQ，saved context 为 A32 SVC/I1。
LR 原样保留，不泛化解码为异常 PC。PRE/SP 仍是较早 arm 时的状态；
readiness snapshot 可能在任意初始化/读取/写入边界被打断，不能把部分字段拼成完整完成记录，
也不能仅据零值或哨兵推断 controller 进度。
RAW 输出不单独证明真实硬件投递、首次事件或所有字段的写入发生。

`RF1 FAIL`、失败条纹、部分画面、黑屏、旧画面、ABOOT 的 OKAY 或没有 ADB，
都不能替代完整的上述判据。observer 失败路径须失效 COMMIT；保存现场后再恢复设备。

## 生命周期、离线验证与结论限制

readiness 全路径保持 A32，且不进入原 printf/formatter 或任何 Thumb helper，
因此可保留 fw1 的 A32 saved-SVC capture guard。本轮扩展了 active 窗口，
必须对新的最终镜像重新审计，不能把 fw1 的 41 边界结果直接当作 rf1 的验证。

未 arm、初始化中或已 disarm 的非 FIQ saved-mode 入口无写 halt；
armed 时使用独占 record/缓冲/绘图栈终止报告，不返回被打断的 controller；
saved-mode FIQ 的重入走无栈失败条纹，避免复用活动绘图栈。
无论哪个阶段进入，都不进入原 FIQ 后续链，不清硬件源，不异常返回。

最终离线验收至少覆盖：固定 fw1 输入及新增 patch 范围；旧 `6000` 页/guard 与旧 fw1 输出不变；
模板/controller/record/stack 无重叠；正常前提通过、每个首次 guard 拒绝和未读哨兵；
完整 GPR/CPSR/SP/LR 恢复；active 窗口写集精确限定为 controller 的64-byte保存栈、
VM 原四条 STR 清零的额外16字节旧诊断槽、
专属23-word snapshot、gate与observer record/缓冲/独立绘图栈和已列明显示区域；
finish 的 disarm 先于正常验收与报告；snapshot 初始化/逐字段写入及完成字段顺序与固定代码一致；
原 printf、formatter、callback、INIT 零命中；
真实高向量合成 RAW 与重入拒绝；六 raw 的固定代码字节及精确写集；32 行全部字形和独立像素结果。
还须完成仓库要求的单测、Python/bash 语法、Krait 交叉编译、反汇编/无 relocation、
固定 kernelcache 审计与 boot image inspect，并把镜像 SHA 与证据绑定。

主机注入与逐前缀模型不证明硬件中断投递或嵌套安全；普通 latch/readback/cookie
不保证首次事件、新鲜性或写入发生。保留 fw1 的零 raw 漏 STR 与 preclaim 第二写者反例，
不能仅凭 DONE/COMMIT 或尺寸/hash 作为行为证据。

本轮能新增的结论只限真实端点的前提 raw 值及首次拒绝分支。
原 logger/printf 的联合异步契约、原 FIQ 后续链、正常启动滚屏、完整 `arm_init`、
真实 deadline/IRQ、SMP、驱动、rootfs 与用户态仍不在本轮验证范围。

## 上机前冻结结果

最终镜像通过 19 项产物核验。重建的 fw1 与既有固定 SHA 完全一致。
原四个 VM 清零槽、新 controller 的 64 字节保存区、独占数据和关闭 gate 的写入顺序均经重放核对。
正常 F0 模型记录 68 次窗口内写入，32 行文字与独立渲染的像素一致。
主机重放使用合成 SP `803E1F40`，真机 SP 预期沿用 fw1 的 `803E6F00`。
屏幕显示进入观察窗口时的 SP，返回时寄存器是否恢复由主机重放另行验证。

主机共重放 14 组。F0 的 31 项、F1 的 25 项、合成 RAW 的 26 项以及其余 11 组首次拒绝
各 31 项检查均通过。F1 虽在 controller 内得到 ERROR=1，外层 finish 的低字节校验仍会拒绝它，
进入失败条纹。持续不符的 VM 端点也会被 finish 拒绝。只有外层条件全符时才会出现 RETURN。
F0 窗口覆盖的 281 个动态指令边界逐例合成进入高向量，均产生预期的 10 次写入。
MPIDR 与 FPEXC 使用主机模型输入，TPIDRPRW 跟随同一实例在 `80007800` 的写入。
这些检查不提供真机寄存器读数。

251 项测试全部通过，其中 8 项新增测试覆盖 22 种首次拒绝、未开启窗口、重入拒绝及完整绘制。
首次运行时，测试把 160 字节缓冲区传给 64 字节解码器，且模拟指令上限仅够画出 6 行。
修正切片和执行预算后，测试还要求到达预定停止地址。修正只涉及测试。
Python、两个 shell 脚本、Krait 交叉编译、反汇编和重定位检查、固定 kernelcache 审计及镜像 inspect 通过。

复现入口如下。构建器会从原始输入依次重建固定 prl3、fw1，再生成 rf1。
产物核对函数为 `build_printf_readiness_probe.verify(stock, previous, image, manifest)`，其中 previous 为固定 fw1。
本轮日志和源码摘要仅保留在 `out/boot-probe/rf1-*`。

```sh
python3 tools/build_printf_readiness_probe.py out/boot-probe/installed-android-boot.img firmware/extracted/kernelcache.iphone5.macho --screen-profile out/display-research/aboot-command-profile.json -o out/boot-probe/aries-xnu-read-rf1.img
python3 tools/audit_xnu_printf_readiness.py firmware/extracted/kernelcache.iphone5.macho --image out/boot-probe/aries-xnu-read-rf1.img -o out/boot-probe/rf1-joint-audit.json
```

## 同轮设备记录

实现 `1998059` 对应的 stock 正对照已通过。第 62 次 RAM boot 后，Android 新 boot ID
为 `705f381c-3e2a-4f9b-8dfc-3a7c4d10494f`。核对了目标身份、原内核、完整启动参数和
`sys.boot_completed=1`。命令和执行时间见[逐轮记录](chronology.md)。

### 真机照片与判读

同轮 stock 通过后，`aries.xnu_read=rf1` 仅启动一次。照片及发送记录对应上文冻结的最终候选。
以下为照片逐行转录，原图摘要与候选 SHA-256 见[逐轮记录](chronology.md#rf1-单次候选通过真机-32-行判据)。

```text
RF1 RETURN
VM1:    00000000
VMSTATE:00000008
PC:     800D8710
PRE:    60000193
SP:     803E6F00
E CPSR: 60000193
CPSR:   00000000
SPSR:   00000000
LR:     00000000
R0:     00000000
R1:     00000000
R2:     00000000
MPIDR:  80000000
THREAD: 804090F0
TCOUNT: 00000000
PCOUNT: 00000000
OSCOUNT:00000000
LOCK:   00000000
CB0:    F000F8DF
CB1:    813F8100
FPEXC:  40000000
ERROR:  00000000
ADDR:   00000000
ACT:    00000000
EXP:    00000000
DONE:   31524459
GATE:   00000000
CAN A:  A55A3CC3
CAN B:  5AA5C33C
STATE:  00000004
COMMIT: 31574652
```

**观察器正常结束。** 标题与 VM 端点符合预期，PRE 和 E CPSR 逐位相同且低八位为 `93`。
窗口开始时的 SP 符合预期且八字节对齐。六个 raw 字段、GATE、两个 canary、STATE 和 COMMIT
均通过判据。空 raw 记录不能证明没有发生硬件 FIQ。

**本次采样的前提全部通过。** MPIDR 低八位为零，线程地址在允许范围内且四字节对齐，
三个计数和锁均为零，回调补丁两字匹配，FPEXC.EN 为 1。
ERROR、ADDR、ACT、EXP 均为零，DONE 为完成值。屏幕没有单独显示全部 22 个判定的输入，
其余条件依靠固定代码的检查顺序和完成路径判读。

与上机前 F0 主机报告相比，只有 SP（主机 `803E1F40`）和 MPIDR（主机 `00000000`）不同。
真机 SP 来自窗口开始时的采样，MPIDR 按冻结掩码判定，两项均通过。未更改判据。
本轮没有执行旧 controller、printf、INIT 或日志回调，`813F8100` 仍属于观察器。
本次读数无法证明计数和锁长期稳定，也不支持放宽原 F guard。

### 恢复核验

拍屏后按手动重启恢复记录核验。Android boot ID 为 `3e5cb9a1-5ee4-4209-898e-25280ac39156`，
与初始和正对照均不同。身份、原内核、完整 cmdline 和 `sys.boot_completed=1` 均符合预期。
该 boot ID 仅用于确认 Android 恢复，不能计作 rf1 自行返回或额外一次 RAM boot。

### 拍屏后的主机对照

用上文固定 SHA-256 的 rf1 镜像与配套 manifest 重放四次。每次沿用原 F0 检查，
从 Thumb `arm_init` 开始执行。初始 SP 的另一组输入取自[入口审计](aries-xnu-entry-probe.md)
推导的 `803E6FB0`，不直接写入报告行。另一项输入只改 controller 在 `813F9878` 的 MPIDR
模型读数，保留更早 DGT 读取的原模型值。两处采样不在同一时刻。

| 初始 SP | controller MPIDR 输入 | 观察窗口 SP | 与照片不同的行 |
|---|---|---|---|
| `803E1FF0` | `00000000` | `803E1F40` | SP、MPIDR |
| `803E6FB0` | `00000000` | `803E6F00` | MPIDR |
| `803E1FF0` | `80000000` | `803E1F40` | SP |
| `803E6FB0` | `80000000` | `803E6F00` | 全部 32 行一致 |

四组均通过原 F0 检查，窗口均为 281 个动态边界和 68 次写入。两组栈从入口到观察点均下降
`0xB0`。最后一组采用了照片中的 MPIDR，属于事后一致性检查，不提供独立的硬件读数。
上机前判据和默认重放脚本保持原样。复现命令为
`python3 -m unittest discover -s tests -p 'test_xnu_printf_readiness_replay.py' -v`。
缺少本地固件、镜像或配套 JSON 时只检查归档转录格式及摘要，跳过四组联合重放。

### 日志后端与观察器的两处冲突

对照固定 [prl3](aries-xnu-printf-sctlr.md) 和 rf1 镜像，核验各自 SHA-256 后，
两者在 `8003111C` 处的回调补丁完全相同。两像的 `813F8000` 页分别与各自源码重汇编结果
逐字节一致，但同一地址有不同用途。下表范围均为左闭右开。

| 地址 | prl3 中的用途 | rf1 中的用途 |
|---|---|---|
| `813F8000` | 日志 INIT | capture 入口 |
| `813F8100` | PUTC 入口，首条为 PUSH | 位于 capture 的 `[813F8000,813F8170)` 内，为跳往 `813F8640` 的 BNE |
| `813F8400` | FLUSH 入口 | finish 入口 |
| `813FA000` | 日志 MAGIC | 观察窗口 gate |
| `[813FA040,813FA09C)` | 位于 printf 状态区 `[813FA040,813FA0C0)` | 23 个 32 位采样字段 |

为单独验证数据冲突，主机在日志测试实例中给 gate 和全部 23 个字段填入非零值，
只执行原 shim 的日志 INIT。实测按地址递增向 `[813FA000,813FB000)` 写了 1024 个零字，
随后将首字写成 `31474F4C`。gate 因此失去原值，23 个字段全部归零。
位于 framebuffer 末页的 `[902A2C60,902A2D00)` 仍逐字节保留。旧 printf controller
在 INIT 后会重建自身状态，不能据此推断它会恢复另一个模块的数据。

这项反例只针对直接合并两套布局的假设。实际 rf1 没有调用 INIT，本轮照片结论不变。
后续须分别核对可执行入口和可写数据的归属，并验证初始化及回调写入不会破坏观察记录。
即使解决这两处冲突，也仍需核对 FIQ 期间的行为，保留原 F guard。
两个无需固件的回归测试可运行
`python3 -m unittest discover -s tests -p 'test_xnu_printf_log.py' -k rf1 -v`。
