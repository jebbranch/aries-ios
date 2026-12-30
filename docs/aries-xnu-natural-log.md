# 固定14G61：正常日志的可达性与输出契约

承接[plg1](aries-xnu-panic-log.md)真机固定panic文本显示。当前尚未选定
可直接验收的正常原始启动日志调用点；不能把适配层主动输出算作正常启动滚屏。
本页先记录已完成的离线观测，功能已通过边界仍是vm1的 `800D8710`。

## 固定输入与直接入口观测

kernelcache为iPhone5,1 / iOS 10.3.4 / 14G61，SHA-256：
`bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`。
使用原vm1镜像，SHA-256：
`28187ca17a2ae21929e1f7c9c201c0417f2fe2a909f6a2618142ece27b07a70b`。
本步不修改镜像，不增加设备轮次。

`tools/audit_xnu_vm_bootstrap.py` 原来只记录BL/BLX的operand，不能用来
排除寄存器间接调用或B/BX尾调用。现增加逐条执行PC的入口观测，
同时统计既有共享backing的VA与 `+04000000` PA别名；总计数不截断，
命中现场最多保留64项。地址已与固定Mach-O的五个Thumb符号逐项核对。

| 原始入口 | VA | 本次VA命中 | 本次PA别名命中 |
|---|---|---:|---:|
| `_printf` | `800310B2` | 0 | 0 |
| `_vprintf` | `800311B4` | 0 | 0 |
| `_kprintf` | `8036FD38` | 0 | 0 |
| `_conslog_putc` | `80031160` | 0 | 0 |
| `__doprnt_log` | `80030788` | 0 | 0 |

重放从 `800D6150` 开始，372,433条指令，通过 `800D8710` 的验收后，
在 `813F5A00` 的vm1报告入口停止，原通过判据全部满足。
删除新增的 `log_entry_observations` 字段后，输出与旧
`vm1-final-firmware-replay.json` 完整JSON相等；没有改变模型、停止条件或通过判据。

这只证明**本次固定输入、既有合成模型的路径没有进入表中五个入口**。
不覆盖函数内部入口、其他日志接口、未执行分支、后续启动或真机的日志行为。
原CP14/CP15、计数器、地址转换及显示等待的模型限制全部保留。

仪器自检只在主机内存中分别把起点改为无link的B.W尾跳、远距LDR PC尾跳，
目标为 `_printf` VA及PA别名。两种情况各精确命中对应入口一次，旧BL/BLX记录均为空，
并在未建模的TPIDRPRW读取处停止、保持 `passed=false`。两组各六项检查通过；
修改后的内存容器ID正确，没有保存或发送修改镜像。这不构成完整wrapper测试。

复现入口观测：

```bash
python3 tools/audit_xnu_vm_bootstrap.py \
  firmware/extracted/kernelcache.iphone5.macho \
  --image out/boot-probe/aries-xnu-vm-vm1.img \
  --manifest out/boot-probe/aries-xnu-vm-vm1.json \
  -o out/boot-probe/vm1-log-entry-observation.json
```

## 当前原始调用点证据的限制

原 `arm_init=800D6150..800D881F` 的bounded CFG有103处直接调用，
没有指向表中五个入口的直接调用；CFG不展开callee，不能代替上述执行观测。
整个text的半字BL/BLX候选扫描也不能当作完整调用图，可能混入literal并漏掉尾跳。

不同版本 `xnu-4903` 的 `kprintf initialized`、`Serial mode specified: %08X`
字符串不在固定14G61中，不能照参考源码补写后称为原生日志。
固定固件保留 `_version=8039142C` 的Darwin版本文本，但未证明其在当前已达范围自然打印。
`800E087C` 保留的printf属于VFP百万次故障计数诊断，未证明是启动目标，不制造故障触发。

## 原printf与plg1的callback不同

固定字节显示 `_printf` 在 `800310E0..800310E8` 通过
`MOVW #0x31 / MOVT #0 / ADD r2,pc` 得到callback=`8003111D`；
`_vprintf` 在 `800311D4..800311DC` 通过 `FFFF:FF3D + 800311E0`
也得到同一Thumb callback。两者分别调用原formatter，不互相调用。
该callback在 `8003111C`，有到原console路径 `800BFFE8` 的尾跳。

plg1和board状态输出则由shim显式把 `80031161` 的conslog入口交给formatter，
再由该入口的替换接入screen sink。因此，现有conslog hook不会自动接管原
printf/vprintf输出；已修正 `tools/early_log.py` 原先过宽的注释和manifest来源描述，
不改变任何已冻结镜像的执行字节。kprintf另从 `PE_kputc` 指针槽 `80456B18`
取得callback，也需独立审计。

完整printf/vprintf还读取 `p15 c13,c0,#4`，即TPIDRPRW，访问thread+`5A0`，
调用恢复helper `800DA14E`，并可能进入OS-log路径。不能仅凭formatter可用
就主动放行这些依赖，也不能直接把全局gate置1后称为原始正常路径通过。

本地证据为 `vm1-log-entry-observation.json`、`natural-log-observer-selfcheck.json`、
`natural-log-full-tests.log` 及固定kernelcache审计，仅留out。153项单测与Python语法检查通过；
修正manifest描述后复建plg1，镜像逐字节等于已冻结产物，SHA仍为
`cbd62d19692f5307608ddc7c8e4559b4f6a4090f64d94e271adee6dcc5b9b64c`。
完整wrapper有界审计见下一节。当前不为滚屏新增标签或重建缺失日志，irq3原guard保持。

## 完整printf的有界审计：空串返回，非空路径仍有未展开依赖

可复放脚本为 `tools/audit_xnu_printf.py`。先无改动运行vm1模型，在
`800D8710` 只读保存内存与SP/CPSR；之后在独立实例还原旧模型改成NOP的CP指令，
逐字节校验formatter/callback/helper/OS-log区域，再运行原printf字节。
TPIDRPRW由hook显式建模，部分用例用host collector替代实际callback，
只有明确标记的敏感性对照把gate设1；没有生成或发送新镜像。

vm1末端的**主机**状态为CPSR=`600001F3`、SP=`803E1F80`、
current_thread=`804090F0`、thread+`5A0`=0、thread+`59C`=`803EA000`、
CPUData+`38`=0、printf gate `80402E70`=0。它们不是vm1真机画面的新增字段。
原helper `800DA14E` 在n>1或I=1时只递减计数返回；
n=1/I=0还可能涉及CPUData pending、TTBR/CONTEXTIDR及未展开callee `80022A84`，
不能解除IRQ屏蔽后沿用快返回结论。

| 主机用例 | 原样保留与明确替代 | 有界结果 |
|---|---|---|
| NULL format | 原callback、原gate=0 | 返回0，无非栈写，栈40字节 |
| 非NULL空字符串 | 原callback、原gate=0 | 原formatter/helper/OS-log空串早退后返回，计数0→1→0，最大栈992字节，没有可见字符 |
| 原version非空文本 | 原callback、原gate=0 | 首字符经 `8003111C→800BFFE8`，在 `800C022A→800BFC60` 调用前止步，原console深层依赖未展开 |
| 同一非空文本 | 仅以host collector替代callback，原gate=0 | 原formatter产生103字节，随后进入OS-log，在 `8030F770→8002F39C` 前止步；最大栈992字节 |
| 同一非空文本的敏感性对照 | host collector、synthetic gate=1 | 返回0，103字节符合固定源，计数0→1→0、SP/LR/D0..31/R4..12恢复，最大栈192字节；只覆盖排除OS-log的受限模式 |

原gate=0的OS-log先取得 `80407BA4` 的lock，并使thread计数再次为1；
审计在深层callee前主动暂停，不能把这个暂停状态解释成锁泄漏或计数泄漏。
空串完成也不能证明非空formatter/buffer/callback、日志对象或长期服务可用。
空串用例可见R9改变，原wrapper的R0..R3/条件码也不是通用保持契约；
适配层若主动调用，必须明确保存自己的完整现场并核定真实栈预算。

12项集中检查全部满足预先限定的观察结果；它们包含“到边界停止”，
不是12项完整printf功能通过。主机collector与gate=1对照不构成screen sink、
原gate=0的非空输出或自然日志可达性证据。脚本语法、9项CLI/路径保护验证通过，
包括输入及硬链接覆盖拒绝、失败检查返回非零；正式工具与原离线报告JSON完整相同。
复现：

```bash
python3 tools/audit_xnu_printf.py \
  firmware/extracted/kernelcache.iphone5.macho \
  --image out/boot-probe/aries-xnu-vm-vm1.img \
  --manifest out/boot-probe/aries-xnu-vm-vm1.json \
  -o out/boot-probe/printf-wrapper-tracked-replay.json
```

以上是正式五用例工具保留的初始停点。后续两项有界展开见下一节；
正常自然启动日志还另外需要原始调用点及其到达证据，当前未设定可上机日志目标。

## 后续有界展开：原console静默返回，原OS-log写入msgbuf

沿上述两个停点分别建立独立主机实例，固定源、vm1镜像、IRQ屏蔽状态与原gate=0不变。
以下**不是一次联合完整wrapper重放**，不能把两份局部结果拼成完整返回证据。
尚未执行的下一边界为OS-log中的 `8030F78C→802980D8`。

### 原console分支

放行原 `800BFC60` 后，`800BFD66` 从表 `803D5C30`、index槽 `803EA878`
取到真实callback=`800BFA9B`。固定源index=1，vm1原路径在 `800C418A` 写0；
callback的ready byte `80454C24` 与ops指针 `80454C28` 源值和vm1模型值均为0，
vm1过程中没有写它们。原callback只在ready=1时走输出分支，本次从 `800BFAD0`
直接返回，未解引用ops、未输出可见字符。

扩展实例原样处理103个字符，逐字符释放console lock `80436950`，
在原printf即将调用OS-log的 `8003110C` 停止。16,564步、最大调用深度4，
最大栈288字节；停止时thread计数和console lock均0，无新MMIO或CP写。
这证明该固定模型下的**静默返回分支**，不证明串口、屏幕或ready=1的硬件输出。
每条实际执行指令均与固定源核对，未以NOP或假返回越过callee。

固定源保留 `_serial_init=8036FEAE`，原 `arm_init` 在 `800D84C6` 含直接调用，
故当前应写“本模型未建立可用串口后端”，不能写“从未调用初始化”。
其成功分支涉及CP14 DCC或Apple UART MMIO；本轮未执行这些硬件路径，
console index的切换也不等于后端初始化成功。

### 原OS-log literal分支

另一实例仍只用host collector替代首路printf callback，保留原gate=0，
展开原formatter `8002F39C` 及其实际callback=`802986BD`。
固定version文本没有 `%`，仅覆盖literal路径，不覆盖格式说明符/表驱动分支。

原msgbuf已由固定源静态初始化：global `803F8F50→803F8F28`，
结构为magic=`00063061`、size=`00001000`、两个index=0、buffer=`80450E3C`。
不合成对象；每次callback进入前核对pointer/magic/size/indices/buffer及stack context。
103字节与固定源一致地写入 `80450E3C..80450EA2`，write index由0到 `67`，
没有wrap，不追加NUL或换行。随后原代码释放OS-log lock `80407BA4`，helper使计数归零。

在下一callee `802980D8` 的首条指令执行前停止：count=0、lock=0、
CPSR=`600001F3`，但wrapper尚未退栈/返回。此实例7,349个code-hook步，
上限500,000，最大栈1,168字节；已执行非栈写只涉及thread计数、lock、msgbuf index和buffer，
无新CP写、MMIO或未映射访问，不覆盖未执行callee。

Unicorn对IT内条件BL的 `emu_stop` 有延迟，本次除source处的停止请求外，
还在未知callee入口执行前转到专用主机停止哨兵；它不返回caller、不伪造callee结果。
权威报告核对未知body未进入指令集合且无该PC发出的内存写，不能使用早期延迟停止的探索输出。
九项扩展检查通过；独立负向实例把msgbuf pointer设0后，在首callback入口的对象guard停止，
buffer零写入、未返回，证明仪器不通过补齐对象来制造结果。

一次性扩展脚本/详细结果仅留out：
`audit_printf_console_callback_expanded.py`、`printf-console-callback-expanded.json`、
`audit_printf_oslog_expanded.py`、`printf-oslog-expanded-replay.json`。
它们均是离线研究，没有生成新probe、改gate/ready、放宽irq3 guard或新增设备启动。

下一步若坚持原gate的非空完整wrapper，需先审计 `802980D8` 和其后剩余分支，
再联合验证原console+原OS-log的返回与现场恢复。屏幕接入则需独立验证实际callback的
sink适配；原console静默返回和内存msgbuf写入均不能代替真机滚屏或自然日志可达性。
