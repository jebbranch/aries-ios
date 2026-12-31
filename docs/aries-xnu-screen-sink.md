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
控制器读取 8039142C 并逐字写入，正文第一行 72 字节、第二行 31 字节，含各自的 NUL。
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
