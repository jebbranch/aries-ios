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
完整wrapper的有界依赖
审计另行补充。下一步先确定原console callback和OS-log的初始化前提，再选最小目标；
当前不为滚屏新增标签或重建缺失日志，irq3原guard保持。
