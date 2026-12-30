# prl2：保留 printf 入口 guard 的原始早退诊断

prl1 真机显示 VM1=0、VMSTATE=8、PC=800D8710，但 controller 全零，原版本正文未出现。
完整照片和手动恢复记录见 [prl1](aries-xnu-printf-log.md#真机照片未通过vm-验收完成controller-状态全零)。
本候选只补能区分入口拒绝的原始诊断，不放宽原 DF/D3、CPU0 guard，不继续 arm_init。

## 固定输入与布局

- kernelcache：iPhone5,1 / iOS 10.3.4 / 14G61，SHA-256
  `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`。
- stock SHA-256：`fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
- marker：`aries.xnu_log=prl2`；大小 27,887,616 字节；候选 SHA-256
  `c2cbd3b07ca8ddb8fac518f3f4d8dfd581c70e641561dec53e57dd9394e283dc`。
- 构建在原 `--printf-log` 参数上追加 `--printf-entry-diagnostics`，缺前者立即拒绝。
  所有 console/exception/DGT/VM 依赖及与 board/panic/progress 的互斥保持。
- DGT/VM/controller/report/logger 六页 ROX、两页 RW/XN、allocator 保留边界均同 prl1。
  原 printf callback 的八字节替换、原 gate=0 与原 OS-log 路径保持。

## 诊断的因果链

controller 在原 64 字节 GPR/CPSR 保存后另分配 16 字节私有栈，记录：

| controller 入口 SP 以下位置 | 内容 |
|---|---|
| -80 | 原始入口 CPSR |
| -76 | 完整 MPIDR；未执行原读取时为 FFFFFFFF |
| -72 | 阶段：1=已建记录，2=原 CPSR guard 拒绝，3=原 CPU guard 拒绝，4=两 guard 通过 |
| -68 | cookie `32474944` |

第一条 guard 仍检查 `(CPSR & DF) == D3`。MPIDR 只在此 guard 通过后、原有 MRC 处读取一次；
没有新增系统寄存器读取或写入。两 guard 通过前只写既有 caller 的私有栈，不写共享 STATE。
所有返回释放新增 16 字节；GPR/CPSR/SP/LR/FP 保存恢复保持，controller 自身帧为 344 字节。

VM 在 BLX 前不改 flags 地清零四个未来栈槽，controller 返回后立即将 SP-80 四 word
复制到 `902A20C4/C8/CC/D0`，之后才恢复 VM 原 64 字节现场。PASS 位在 `902A20C0`，
报告文本从 `902A2100` 开始，彼此不重叠；logger INIT 保留整个末 framebuffer 页。
控制器完全未执行时，四 word 保持零，不能伪装成有 cookie 的早退现场。

## 上机前冻结的画面与判读

保持顶部来源标签、原版本正文区域和前 20 行报告布局；仅把 PRL1 标签改为 PRL2，
再追加以下四行。总共 24 行报告，从 y=112 起每行间距 24，最后一行 y=664。
标签使用 STAGE，现有字模可显示全部字符；没有改字体。

```text
E CPSR: XXXXXXXX
MPIDR:  XXXXXXXX
STAGE:  XXXXXXXX
E MAGIC:32474944
```

| 观测 | 预先冻结的解释 |
|---|---|
| E MAGIC=32474944，STAGE=2，MPIDR=FFFFFFFF，且 `(E CPSR & DF) != D3` | 本候选到达 controller，在原第一 guard 拒绝；没有执行 MPIDR 读取或 printf |
| E MAGIC=32474944，STAGE=3，且 `(E CPSR & DF)==D3`、`MPIDR & FF != 0` | 本候选通过第一 guard，在原 CPU0 guard 拒绝；没有调用 printf |
| E MAGIC=32474944，STAGE=4，两原始值满足 guard | 已过两个入口 guard；需结合原 20 行状态判断后续成功或失败 |
| 四诊断均为零或 cookie 不符、STAGE=1、字段缺失/矛盾 | 未取得自洽完成的入口诊断，不能定位具体早退 |

原 28 个 PASS guard 完全保持；早退时 PASS=0 是预期的功能拒绝，不能称 printf 成功。
若声称功能成功，还必须同时符合 prl1 的完整版本正文和 20 行成功值（PRL2=4）、
上述 STAGE=4/cookie 与两个原始入口值，不能单看 PASS。
不预设本机一定得到某个 CPSR/MPIDR。既有 F=0 记录只是前置假设来源；
prl2 得到的 raw 现场也不能倒填成 prl1 当时已经采样的事实。

## 离线验证

178 项单测通过，包含 F0/F1、I0、非 SVC、非零完整 MPIDR、真实 INIT、one-shot、
错误返回和完整现场恢复；拒绝路径没有调用 INIT/printf 或写 MMIO。
两模式原 28 guards、24 行真实 high-vector renderer 像素、诊断原样显示和全部标签字形通过。
宏关闭时原 prl1 整像逐字节保持冻结 SHA：
`97f7fcdb7ed21244bdf2f9546efa3389520c25a49dad54ecfecf19ba7189fd35`。

最终整像联合主机重放 30 项正向通过，4,052,810 步，原 printf LR=`813F62D4`，
原 wrapper/formatter/OS-log 与实际 screen callback 同实例返回；最深栈 1512 字节，原 VM
64 字节另计。四组负向：禁 callback、禁 controller、入口 F0、入口 CPU1 均到达报告且 PASS=0。
F0 得到 `60000193/FFFFFFFF/2/32474944`；CPU1 得到 `600001D3/1/3/32474944`，
禁 controller 得到四零。F0 仅在 controller 边界注入，是主机敏感性输入，
不模拟 SCR/NMFI 或证明本机限制；CPU1 也只在原 controller MRC 输入点替换值。
四字诊断复制由唯一原始 STMIA 指令及精确 16 字节写序列独立核对。

21 项产物检查通过：独立重建字节及 JSON-roundtrip manifest 一致、原 stock kernel/ramdisk/
padding/cmdline 保留、原 guard 数组不变、VM 前全部 payload 与 logger/剩余页不变。
Python/bash 语法、Krait ARMv7 交叉编译与反汇编/无 relocation、同版 kernelcache 审计通过；
iOS target 有既有 sysroot warning。未运行远端 CI。

证据 `prl2-{full-tests.log,local-preflight.json,artifact-checks.json,joint-replay.json}`、
配对镜像/manifest 和 kernelcache audit 仅在 out。主机模型仍不验证真实 MMU 权限/cache、
面板、FIQ/IRQ 或独立频率；不证明自然启动滚屏、完整 arm_init、驱动或用户态。

截至本节候选未 dispatch，累计仍约 53 次 RAM boot。下一轮先同轮 stock 正对照，
再仅一次 prl2 RAM boot，核完整照片后用户手动恢复 Android；身份、新 boot ID、原 kernel/
完整 cmdline 和 boot_completed=1 均需核验。不自动重发；全部提交保留本地，不 push。


## 同轮 stock 正对照通过

冻结实现/判据提交 `1aabe45` 后，root 独占设备，先核初始 Android boot ID
`520353c2-1c17-4b4e-92da-7c53cdae38a0`、aries/msm8960/MI 2S、
transport/ro.serialno/boot serial 均 433a63de，原 kernel/完整 cmdline 和 boot_completed=1。
显式绑定 serial 进入 fastboot，经 wrapper 核 product=MSM8960 后，仅 RAM boot 一次固定 stock，
SHA `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
Sending/Booting OKAY（0.214/0.016 秒），新 Android boot ID `9aecb5ff-739f-4da2-b8d3-70906bd1931e`；
身份、原 kernel/完整 cmdline、boot_completed=1 全部通过。
累计约 54 次 RAM boot；截至本节 prl2 候选尚未 dispatch。
证据 `prl2-round-{initial-android,stock-dispatch,stock-android}.json` 及 product/fastboot 日志仅在 out。
无提权或分区写；提交保留本地，不 push。
