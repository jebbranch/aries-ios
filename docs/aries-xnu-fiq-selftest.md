# fiq1：合成 FIQ 向量、raw 捕获与有限显示自测

本轮基线 `ef7c65d`。这是独立的 `aries.xnu_fiq=fiq1` RAM-only 终止自测，
不继续 `arm_init`，不调用 printf，不配置 DGT/GIC，不请求改变 F mask，不写 SCR。
它用 `CPS #0x11` 主动切入 FIQ mode，显式构造 SPSR_FIQ/LR_FIQ，
再跳实际高向量 `FFFF001C`。**不是硬件 FIQ 投递或异常返回测试。**

## 布局与生命周期

固定 kernelcache SHA-256 为
`bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`；
stock 为 `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
原 flat 从 `80001000` 开始、长 `13F3000`，追加唯一 4 KiB 自测页
VA `813F4000` / PA `853F4000`，止于 `853F5000`，在原 bootstrap tables 前。
post-MMU prefix 在进入自测前额外核对原 L1[813]=`85310402`，
继续使用既有显示、高向量与 PRRR/NMRR guards，不增加 CP 访问。
模块入口为 `813F4000`，injector 为 `813F4200`。

高向量 +1C 的固定源字节 `6cf08fe2` 经 guard 后才替换，跳 +1C0 veneer，
再 LDR PC 到追加页。IRQ +18 和其余原始向量保持；现有 UND/ABT/panic reporter 保留。
字体 G/K/W/Q 与 `FFFF01A0` format、`FFFF01B0` draw ABI 仅按新宏显式启用；
不启用 DGT/BOARD 模式。

私有存储使用已映射 framebuffer 最后一页，原模板复制152 words止于 `902A2C60`：

| 区间（右端不含） | 用途 |
|---|---|
| `902A2C60..902A2CA0` | 64 B record |
| `902A2CA0..902A2CC0` | 32 B 行缓冲 |
| `902A2CC0..902A2D00` | 64 B FIQ 绘图栈 |
| `902A2D00..902A3000` | 原 UND/ABT/panic 三份预留栈 |

不再创建旧的64 B入口帧。raw捕获前只用FIQ banked r8-r13作scratch；
先读raw CPSR/SPSR/LR，再保存共享r0-r2，随后从record重读验收。
绘图阶段会改共享寄存器，不承诺恢复，也不尝试返回。
renderer一次push40 B，低24 B栈canary在每次draw后检查，最后PASS行之后也检查；
record双canary同时检查。损坏则失效commit/PASS，并用首行 `FIQ FAIL` 覆盖来源标签。

injector显式初始化完整record、buffer与64 B栈，不依赖framebuffer初值；
记录初始化前实际SVC CPSR与SP。record依次为：cookie、state、commit、raw CPSR、
raw SPSR、raw LR、r0、r1、r2、PRE、PRE SP、fixture、PASS、ERROR、canary A/B。
成功state=2，失败state=3；cookie/commit是协议字段，不能单独证明完整或首次事件。

## 上机前冻结的画面判据

一次候选启动，只看本轮完整17行；所有固定字段及关系同时成立才通过。
旧画面、缺行、黑屏、仅ABOOT OKAY、仅PASS=1均不能判成功。

| 行 | 标签 | 冻结判据 |
|---|---|---|
| 1 | `FIQ TEST` | 完整可读，不能是 `FIQ FAIL` |
| 2 | `CPSR` | 等于 `(PRE & ~0000001F) \| 00000011`，F按实际，不固定F=1 |
| 3 | `SPSR` | 与PRE逐bit相同；由injector构造，不称硬件保存 |
| 4 | `LR` | `813F43F0`，是合成fixture地址 |
| 5–7 | `R0/R1/R2` | `01234567` / `89ABCDEF` / `13579BDF` |
| 8 | `PRE` | 原始进入injector的A32 SVC CPSR，mode=13、T=0、I=1 |
| 9 | `SP` | 原始SVC SP，本轮记录原值；SP未被解引用，不作FIQ栈 |
| 10 | `ARM` | `31415146` |
| 11 | `FIX` | `31545346` |
| 12–13 | `CAN A/CAN B` | `A55A3CC3` / `5AA5C33C` |
| 14 | `ERROR` | `00000000` |
| 15 | `STATE` | `00000002` |
| 16 | `COMMIT` | `31514946` |
| 17 | `PASS` | `00000001`，且首行仍为FIQ TEST |

报告行按31字符空格补齐，避免旧banner尾部混入。所有draw执行真实formatter/renderer，
最终复用已验证的MDP/DSI刷新序列，然后自旋停机。不走WFI，也没有通用HANG watchdog。
拍照时先保留现场；核完照片后由用户手动重启，再核对新Android boot ID、身份、完整cmdline、
原kernel及boot_completed=1。恢复不是候选自行返回。

## 可复现构建与验证边界

```bash
/tmp/aries-timer-test-venv/bin/python tools/build_kernel_mmu_probe.py \
  out/boot-probe/installed-android-boot.img firmware/extracted/kernelcache.iphone5.macho \
  --screen-profile out/display-research/aboot-command-profile.json \
  --xnu-console --xnu-exception-report --exception-registers --fiq-self-test \
  -o out/boot-probe/aries-xnu-fiq1.img
```

`tests/test_xnu_fiq_selftest.py` 验实际injector→高向量→capture→原format/draw→halt，
结合独立像素参考、写集/canary及禁用关键写入的负向检查。
`tests/test_xnu_fiq_integration.py` 验缺前提/冲突模式拒绝、FIQ原字节guard、IRQ保持及Q字形。
主机模拟缩短屏幕刷新等待；不模拟硬件中断路由、F写权限、MMU/cache或总线完成。

设备前另核最终镜像的源字节白名单、追加页、原kernel/ramdisk/padding/cmdline、确定性、
反汇编/无relocation、语法、全量单测和固定kernelcache审计。须同轮stock对照通过后才运行一次候选。

即使真机通过，也仅建立本次合成入口的代码/存储/有限显示证据。
真实FIQ路由、首次事件所有权、嵌套、异步写入安全、原FIQ链及异常返回仍未验证；
printf F guard保持。设备实测结果与精确镜像SHA在下节及chronology同步记录。

## 本轮离线冻结结果（设备前）

镜像 SHA-256 `0d629f2e124d2bf4e554cf9e99dc5de8017f03dc51fd7326736341cf5d24f829`，
27,858,944 B；模块页 SHA-256
`9d8f90a4c89ee488a9f9553a8332074a1a3880453936042dcede28b3432ab287`。
12项模块专项、4项接入专项及全量216项测试通过；精确镜像10项联合正向/8项负向全部通过，
17行实际draw输入和独立全可见framebuffer像素参考完全一致。
六条raw STR分别禁用均使成功失效；最终PASS行之后破坏栈canary也会显示FIQ FAIL。

37项产物检查全部通过：固定源白名单外字节不变、单追加页、其他向量和IRQ保持、
源/目标/ramdisk/tables不重叠、scratch隔离、所有字符字形、原kernel/ramdisk/padding/cmdline保持、
确定性及旧prl3整像SHA保持。prefix CP访问序列27项未增加。
Python/bash语法、Krait交叉编译、汇编反汇编/无relocation、固定kernelcache审计和镜像inspect通过。
证据位于 `out/boot-probe/fiq1-{build,artifact-checks,joint-replay,local-preflight}.json`
及 `fiq1-full-tests.log`，不提交二进制/设备私有数据。

离线结果不改变真机功能边界。设备前计数仍约57次，尚未执行本轮stock或候选。


## 上机前连接检查：目标未枚举，未发送启动

实现提交 `d03708e` 后，最终host-only dispatch验证通过。
首次只读ADB枚举仅有非目标marble；`adb -s 433a63de get-state`返回目标不存在，
`fastboot -s 433a63de devices`为空，未取得本轮Android身份/boot ID。
因此停在初始身份门，未发送reboot/boot，未生成stock或candidate dispatch记录；
本轮新增RAM boot为0，累计仍约57次。待目标USB连接并进入Android后继续同轮stock对照。
这不是候选运行失败，也不推翻历史恢复核验。未触碰另一台设备；无需当前拍屏。


## 同轮 stock 对照已通过

用户确认Android/USB已连接后，重新取得目标初始身份：transport/ro.serialno/硬件serial均433a63de，
aries/msm8960/MI 2S、boot_completed=1，初始boot ID仍为
`2112e360-78f4-4735-8db9-b223c1690969`。最终host-only validation及全部source hash再次通过。
只启动一次固定stock镜像，product wrapper核对MSM8960；Sending/Booting OKAY（0.214/0.015秒）。
新Android boot ID `03d4e2fa-fe5a-4d90-b706-c835ebb94712`，完整cmdline与初始相同、原kernel
`3.4.113-perf-gd0a163f`、boot_completed=1全部通过。
本次transport为0123456789ABCDEF，但ro.serialno/ro.boot.serialno及cmdline硬件serial均433a63de，
并已重新核验aries/msm8960/MI 2S；按AGENTS §1占位例外继续绑定该transport。
stock证据绑定本候选SHA `0d629f2e124d2bf4e554cf9e99dc5de8017f03dc51fd7326736341cf5d24f829`。
累计约58次RAM boot，候选尚未启动。


## fiq1 唯一一次 RAM 启动：ABOOT 接受，屏幕待验收

同轮stock结果提交 `eee8fe8` 后，runner重新核对目标身份、stock boot ID与完整cmdline、
候选SHA、216测试/37产物/10正向8负向以及全部源文件hash。
显式fastboot `-s 433a63de`，先经wrapper核MSM8960，再唯一一次boot固定候选：
SHA `0d629f2e124d2bf4e554cf9e99dc5de8017f03dc51fd7326736341cf5d24f829`。
Sending/Booting均OKAY（0.854/0.058秒），总0.921秒，累计约59次RAM boot。
这只证明ABOOT接受镜像，不证明合成FIQ入口、capture、绘图或17行功能判据通过。
当前等待本轮完整屏幕照片；先保留现场，不重发。照片验收后再由用户手动恢复Android并核验。
尚无本轮候选后Android boot ID，也没有把stock boot ID当作候选输出。


## 真机结论：17行全部通过，手动恢复已核验

本轮照片SHA-256：
`3c8dfec7ac6fca39efb810d79951f1b46e44e258a20223fb3c33f0243b6bb32d`。
仅旋转本地副本用于判读，未将照片/二进制提交仓库；两次独立人工读图一致。
照片对应本轮唯一候选SHA `0d629f2e124d2bf4e554cf9e99dc5de8017f03dc51fd7326736341cf5d24f829`。

```text
FIQ TEST
CPSR: 60000091
SPSR: 60000093
LR: 813F43F0
R0: 01234567
R1: 89ABCDEF
R2: 13579BDF
PRE: 60000093
SP: 803E6FB0
ARM: 31415146
FIX: 31545346
CAN A: A55A3CC3
CAN B: 5AA5C33C
ERROR: 00000000
STATE: 00000002
COMMIT: 31514946
PASS: 00000001
```

PRE为A32 SVC（mode13/T0/I1），本次A=0/F=0；CPSR仅把mode13换为11，
SPSR与PRE逐bit相同；LR、六项raw、协议字段、双canary和首尾来源/完成标签均符合冻结关系。
**17行功能判据全部通过。** 本次PRE不是主机样本或prl3的60000193，不按历史补值；
SP原样记录803E6FB0，它只在injector中读取作数据，不是被打断的真实SVC上下文或FIQ栈。
照片与合成fixture原始值均已保存到本地 `fiq1-screen-verdict.json`；该JSON是人工读图转录，
不冒充直接内存采集。

用户说明正在重启后，root只读采集到新Android boot ID
`c8d4ec0d-4a6b-4759-970e-0a968d567b85`；transport、ro.serialno、ro.boot.serialno及cmdline
硬件serial均433a63de，aries/msm8960/MI 2S、原kernel `3.4.113-perf-gd0a163f`、
完整cmdline与本轮初始/stock相同、boot_completed=1全部通过。
这是用户手动恢复，不是候选自行返回；本轮没有新增boot命令或自动重试。
照片/恢复采集均不增加RAM boot，累计仍约59次。

结论只覆盖本次post-MMU窗口下主动CPS切mode、真实向量接入、raw记录/读回和有限显示。
不证明硬件FIQ投递、原始异常入口/返回、首次事件、嵌套或后续VM窗口存活；
也不解释A/F状态的原因，不放宽printf F guard。后续接入printf窗口须单独审查，不能直接复用此固定fixture。


## 后续只读收口：不能直接拼入 prl3

真机结论提交 `c1ef2d2` 后，只读核对当前代码，未新增设备命令/候选：

- 地址硬冲突：本模块固定页813F4000..5000在prl3由DGT占用；
  `shim/aries_xnu_vm_bootstrap.S:217`还要求clockread=813F4700。
  入口、表、字串、veneer及VM保留/保护范围需整体另审，不能直接叠加两个选项。
- 本轮PRE相等、固定LR与r0-r2是injector协议；真实FIQ的SPSR/LR及raw寄存器应原样记录，
  不能套用“entry只换mode”的本轮公式，也不能将fixture PASS改名当真实投递证据。
- 当前capture先保存raw，后validate（`shim/aries_xnu_fiq_selftest.S:29`起）；
  report会重置同一FIQ栈。已通过的串行recapture不覆盖preclaim/BUSY/draw内的同bank重入。
  真实异步接入需另定义未arm、部分初始化、嵌套失败、窗口结束及有效commit的语义。
- C60..D00已审静态写集未见必然冲突：printf INIT保留framebuffer末页
  （`shim/aries_xnu_early_log.S:62`起），现有模板也在record之前结束。
  这只支持几何选择，不能代替arm后继续执行期间的所有权/异常接管证明。
- prl3真机F0路径目前到controller首guard拒绝便返回；
  `shim/aries_xnu_printf_log.S:46`起的guard保持，不能用本轮捕获工具的存在放行printf。

下一步限定为离线审查“VM endpoint验收完成→controller原F0 guard拒绝并返回”的最小窗口，
先列机器码/写集/PTE与私有区归属，再考虑逐窗口指令和逐捕获/绘图指令边界的raw-only重入模型。
不重复fiq1固定自测、不进入printf；是否扩展到真实异步捕获需由该证据决定。
有界审查明细仅在 `out/boot-probe/fiq1-next-window-review.md`，本节保存可重查结论。

该建议的第一步现已完成为[prl3 F0最小窗口离线实验](aries-xnu-fiq-window.md)：
32条动态指令和25次精确栈写已绑定原镜像；各边界数据另接独立host1完成捕获与反例检查。
这不是fiq1拼接、新设备向量接入或真实异步捕获，原guard保持。
新raw-only生命周期及联合显示仍待另审；无新增RAM boot。
