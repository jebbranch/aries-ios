# SL1 在早期 VM 之后单独测试屏幕日志后端

## 目的和范围

在同一版 iPhone5,1 14G61、同一空输入、同一 DGT 和 VM 端点上，测试观察器运行时，
独立日志后端能否显示原映像的 103 字节版本串。唯一新增的功能是直接调用 INIT、PUTC 和 FLUSH。
原 _printf、formatter、OS-log、后续 arm_init 都不在本轮路径内。没有自然启动滚屏或硬件 FIQ 的结论。

基线为 [rf1](aries-xnu-printf-readiness.md) 的同版 RAM 镜像，SHA-256
为 d377b1331ef4f81524763448db6b88342d660fb64d9879edb84239f48203c899。
修改四个共用汇编文件后，默认 rf1 构建与旧文件逐字节相同。构建器沿固定 prl3、fw1、rf1
父级哈希重建并重新校验。SL1 输入标记为 `aries.xnu_sink=sl1`，只用于区分输入。

## 地址和写入约束

| 范围或入口（十六进制） | 职责 |
|---|---|
| 813F4000、813F5000 | 原 DGT、VM。57D0 和 57F4 分别进入 7200、7400。原 5818 和 5A04 两个指针均改回 5A08 的 21 行 VM 独立报告 |
| 813F6000 | 旧控制器不会分派。6030 至 603B 的 F 检查逐字节保留，603C 的 F1 分支改指 7600，再返回旧 6540 |
| 813F7000 | FIQ 终止观察器。FFFF001C 经 FFFF01C0 的字面量加载到此；只有正常 arm 到 disarm 的窗口允许捕获 |
| 813F8000、8100、8400 | 日志初始化、单字节写入和绘制。要求 A32 SVC、I1/F0、CPU0 和已开启的 gate，无新增 MMIO 写入 |
| 813F9000 | 40 行模板、来源表、RAW 和 FAIL 标题。9800 原 22 项前提检查只改成功后的分支，9B40 开始屏幕实验 |
| 813FA000 | gate。A040 至 A09B 存 23 个采样字，A100 至 A113 存 STEP、SENT、MATCH、L ERR、L DONE |
| 813FB000 | 独立日志数据，入场先检查整个 4 KiB 全零。INIT 只清这页，写 MAGIC 后复查 gate 及整页余量 |
| 902A2C60 至 902A2CFF | 观察器记录 64 字节、行缓冲 32 字节、专用绘图栈 64 字节。日志不得借用 |

前六页只读可执行，最后两页可写不可执行，物理保留上界 853FC000。与 board IRQ 栈互斥。
原 8003111C 两字仍指向 813F8100，本轮主动调用 A32 入口，未经过原版回调选择链。
外层保存 64 字节，额外 96 字节保存采样副本及 31574E44，含绘制时最深使用入口 SP 下方 296 字节。
控制器读取 8039142C 并逐字写入，正文第一行 72 字节、第二行 31 字节，每行另存一个 NUL。
自动折行和显式 FLUSH 各完成一次绘制。只有观察器触发最后一次面板刷新。
提交前比对原字节、两处行尾、23 个采样字、栈哨兵及 gate。finish 验证关闭前的 gate、
返回的 R0、SP 和 CPSR。屏幕的 SP 字段仍取自 arm 前。

## 第一轮离线复核

候选 27,887,616 字节，SHA-256 为 1d9f7d0504f16ef775139e80f45ecc94a4f0fe78bbde22655703576270091651。
三段 ARMv7 Krait 汇编均能装入单页，无 ELF relocation。28 项产物校验和 6 项独立测试通过。
首版像素测试假设按扫描行顺序写入，偏移 30 处实际跳到下一行的同一字符。
按反汇编重建字符、行、字节三层顺序后，两个 720×16 RGB888 区域的 69,120 次写入地址逐项相符，
无重叠。镜像未因此更改。独立测试另覆盖原 22 项逐项拒绝和 9 类日志错误。
仅凭这些不能判定 VM 联合路径或真机通过。

构建与离线产物校验使用下列命令。镜像、固件和 JSON 只存放在忽略目录。

```bash
python3 tools/build_screen_sink_probe.py out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  --screen-profile out/display-research/aboot-command-profile.json \
  -o out/boot-probe/aries-xnu-sink-sl1.img
```

## 最终像联合重放与真机判据（发送前冻结）

使用 tools/audit_xnu_screen_sink.py 重放原 800D6151 至窗口和报告。输入为固定 macho，
--image 指向上节镜像，-o 指向 out/boot-probe/sl1-joint-audit.json。
主机以 SP=803E6FB0、入口 MPIDR=80000000 为模型输入，明确给出 F0/F1。
保留原 VM 模型的 CP 寄存器、计时、ITSTATE 和等待循环限制。未模拟真实 MMU 权限或异步投递。

- 21 组联合重放 627 项检查均通过。F0 窗口 231,814 个动态边界、72,904 次写入，
  含 1,766 次栈写、1,757 次日志页写、213 次结果写、47 次采样写、69,120 次正文像素写和一次 disarm。
  另用按扫描行计算的 RGB888 参考值复核整幅正文与报告。终止前未执行原日志入口或 OS-log。
- F1、CPU1、锁、CB1、FPEXC、VM 拒绝、初始脏页、禁用 INIT/PUTC/FLUSH、漏写首字节、
  破坏采样、丢失 gate、嵌套，以及在 INIT 前、清页中、PUTC、绘制两行和提交前共六处合成捕获。
  嵌套负向初次被主机写入检查拒绝，反汇编核实 813F764C 在 disarm 前向 902A2C68 写零撤销 COMMIT。
  只在该合成场景要求这一次精确写入，其他写入限制不变。未改镜像。
- 另取每个执行到的 PC 第一次出现时的快照，共 693 组独立向量捕获，各核对十次写入。
  不覆盖每一轮循环的所有上下文。普通 gate、cookie 和合成捕获不能证明首次事件、无硬件 FIQ 或异步安全。
- 265 项单测、py_compile、两个脚本分别 bash -n、Krait 交叉编译、三段汇编反汇编、
  kernelcache/boot inputs/clock 审计、stock 与 SL1 inspect、完整重建及 28 项产物核验通过。
  原 iOS 10 探针以 iPhoneOS SDK 复编，Thumb 反汇编核对通过。

### 冻结画面

以下为主机正向参考，首行为来源标签，随后两行为正文，另有 39 个数值行。
正文从 x=0 起占满首行，须拍到左右边缘。最后一行在 y=704 至 719。

```text
SL1 RETURN / DIRECT SINK
Darwin Kernel Version 16.7.0: Wed Jul 26 11:08:56 PDT 2017; root:xnu-378
9.70.16~21/RELEASE_ARM_S5L8950X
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
STEP:   00000006
SENT:   00000067
MATCH:  00000067
CHARS:  00000067
WRAPS:  00000001
DRAWS:  00000002
L ERR:  00000000
L DONE: 314B4E53
GATE:   00000000
CAN A:  A55A3CC3
CAN B:  5AA5C33C
STATE:  00000004
COMMIT: 31574652
```

### 分层验收

1. 观察器正常返回须有完整 SL1 RETURN / DIRECT SINK 标题、VM1=0、VMSTATE=8、PC=800D8710，
   PRE 与 E CPSR 全字相等且低八位 93，SP=803E6F00，六个 raw 值全零，GATE=0，
   CAN A/B=A55A3CC3/5AA5C33C，STATE=4 且 COMMIT=31574652。
2. 采样通过须满足原 22 项检查。MPIDR 低八位零，THREAD 四字节对齐且在 80000000 至 82FFF000，
   TCOUNT/PCOUNT/OSCOUNT/LOCK 全零，CB0/CB1=F000F8DF/813F8100，FPEXC bit30 置位，
   ERROR/ADDR/ACT/EXP 全零且 DONE=31524459。参考中的 flags、MPIDR 高位和线程具体地址并非额外要求。
3. 后端通过还须同时显示两行原正文，逐字正确，STEP=6，SENT=MATCH=CHARS=00000067（十进制 103），
   WRAPS=1、DRAWS=2、L ERR=0、L DONE=314B4E53。单独的完成字、标题或输入 marker 不算通过。
4. ERROR 为 1 至 22 且 DONE=0 时按 rf1 的首次失败和未读哨兵判读，不应进入日志入口。
   L ERR 从 1 到 9 依次表示 gate/结果区、日志页非空、初始化、输入、逐字接收、
   折行、刷新后状态、正文比对、最终副本与计数检查失败。失败时 L DONE 应为零。
5. SL1 RAW / DIRECT SINK 只按中断现场判读。须核对六个 raw、SVC 与 FIQ 模式、对齐的 LR-4、
   已开启的代码范围、GATE=0、双 canary、STATE=2 和 COMMIT=31574643。保留当时局部正文和计数。
   首次事件和硬件投递均不推断。条纹、SL1 FAIL、21 行 VM 回退、旧屏、缺行、黑屏或模糊均不计功能通过。

### 当轮设备约束

仅绑定已核验的 aries，fastboot 固定 433a63de，先核 product=MSM8960。
同轮原厂正对照和候选各一次 RAM boot，预计累计约 64 和 65 次。前者使用固定原厂
fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff。
须有新 Android boot ID、完整 cmdline 和内核一致、设备身份无冲突及 boot_completed=1，才能发送候选。
后者停屏取证，OKAY 仅表示 ABOOT 接受。拍照前不重启，拍后由用户手动恢复并独立核验。
长按电源优先，必要时音量下加电源进入 fastboot，或音量上加电源进入 recovery，最后再考虑取下电池。
不写分区、不提权、不自动重试。

## 当轮实机记录

[原厂正对照](chronology.md#sl1-同轮原厂-ram-正对照通过)只启动一次，boot ID 从
3e5cb9a1-5ee4-4209-898e-25280ac39156 更新到 d9d50e16-a47b-428f-bda5-18d3ea63680d。
只读复核同一新 boot ID 的启动完成值为 1，原内核、完整 cmdline、目标身份均匹配。

## 真机照片判读

原厂对照提交 9df4d7c 后，确认同一 boot ID 和 product=MSM8960，仅一次候选 RAM boot。
Sending 0.856 秒、Booting 0.056 秒均 OKAY。候选 SHA-256 与冻结值一致。
照片 SHA-256 为 9692b27f2fb1b08d981419eb154bd83741bf8f0701dbcdd08006de31eb3f106e。
原图、放大图和转录仅保存在本地 out/boot-probe 下，照片记录 sl1-round-photo.json 绑定本轮候选与 stock boot ID。

放大原图逐行转录，再与冻结文本及同镜像主机输出比对。完整 40 行报告和两行正文均与
[上机前参考](#冻结画面)相同。转录按标题、正文、其余 39 行的顺序排列，每行末尾一个 LF，
SHA-256 为 4065db35555e68fd874e496e7ef6133dfbfa507d3b5419d3e5a090cf9ceeeb68。
两行正文直接拼接，不含 NUL，SHA-256 为 8e5b1e1b35d164e834978b31656d2bc4bb841ac36c4065170dd93baf3799a9f9。
二者是人工转录后的校验值，未在手机计算照片或正文哈希。

| 判据 | 真机证据 | 判读 |
|---|---|---|
| 观察器 | SL1 RETURN / DIRECT SINK，VM1/VMSTATE/PC 为 0/8/800D8710，PRE=E CPSR=60000193，SP=803E6F00。六个 raw 全零，GATE=0，CAN A/B=A55A3CC3/5AA5C33C，STATE=4，COMMIT=31574652 | 正常返回 |
| 22 项前提 | MPIDR=80000000，THREAD=804090F0，四个计数与锁为零，CB0/CB1=F000F8DF/813F8100，FPEXC=40000000。ERROR/ADDR/ACT/EXP 皆零，DONE=31524459 | 本轮采样通过 |
| 屏幕后端 | STEP=6，SENT=MATCH=CHARS=00000067，WRAPS=1，DRAWS=2，L ERR=0，L DONE=314B4E53。第一行止于 xnu-378，第二行从 9.70.16 开始，末尾 RELEASE_ARM_S5L8950X | 103 字节逐字显示和回读通过 |

正文周围有早期 ARIES XNU 字样残留，报告下方仍见 FASTBOOT 图案。SL1 只改写标题、正文和报告的矩形，
没有全屏清空。可见旧图案不能作为运行阶段判据。两次 DRAWS 表示栅格绘制，不能解释为两次独立的面板刷新。
仅证明该固定窗口内直接使用独立日志后端可行，仍未验证原 printf、自然日志、硬件 FIQ 投递、IRQ 或后续内核初始化。

## 手动恢复验收

用户拍照后手动重启。恢复 boot ID 为 02bd4f27-a7c0-4ddb-9d53-e98763f1fad5，与初始及原厂对照均不同。
设备身份和序列号一致，原内核与完整 cmdline 逐字匹配，未携带候选 marker，sys.boot_completed=1。
未将此次恢复算作候选自动返回，未追加 RAM boot。
