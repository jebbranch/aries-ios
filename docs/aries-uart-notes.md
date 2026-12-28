# Mi-Two 图纸中的 AP UART 与耳机口复用

## 本轮结论与范围

用户提供的 `pcb/图/` 足够做原理图级追线，已把 AP 调试串口收敛到 **APQ8064 GPIO82/83 → U708 模拟开关 → J700 耳机座**。公开 Aries Linux 的 GPIO 配置和 UART 注册代码独立支持这条路线：GPIO62 选择耳机/UART，GPIO82/83 对应 GSBI7，参考树将 GSBI7 注册成 `ttyHSL0`。

这是 **Mi-Two 图纸和公开参考源码中的电路/软件映射**。尚未核实用户 Mi 2S 的 PCB 修订、U708 实装、电源/电平、ABOOT 交接时 GPIO62/82/83 的状态，以及插头触点对应关系；没有捕获实机 UART 输出。本轮没有 ADB、fastboot、设备重启或引脚写入，也没有修改探针/内核代码。

## 输入文件与读图方法

五份 PDF 均为扫描图片，无文字层。用 PyMuPDF 读取页树和原始图面，整页总览定位后按区域放大核线；本机 OCR 只用来定位，不作为连接判据。渲染、裁图、OCR 和公开源码副本在本地 `out/pcb-pdf/`，不提交购买的 PDF/PCB 或图面。

| 文件（位于 `pcb/图/`） | 实际页数 | 字节数 | SHA-256 |
| --- | ---: | ---: | --- |
| 原理图.pdf | 7 | 17,058,095 | `6e258d6f89ebf74501deab760606f8d8b6bab82ac0879b55c1ab7f488ef4a3d7` |
| 主板图.pdf | 2 | 2,206,591 | `8fc0d3f897ac33d2ea27649a3146667b9daf237bb3a26e08512c62b9a2715fb0` |
| 拆解图.pdf | 1 | 658,973 | `a9b2c83da18857d1c345d5173494ea124ac907f51335be59e1dc08eccaa6992a` |
| 位号图A.pdf | 1 | 80,256 | `49311ce6d70fa20b4ccebe2c7e64d547d724bc809bbd8759fbbae743635467ff` |
| 位号图B.pdf | 1 | 862,027 | `b0e5a4053b5691da4f9cbca51c43b5296eb93925baccd16c7cb28a2c2ec0aee3` |

原理图一张 PDF 长页拼接多张逻辑 sheet。下文同时给 PDF 页码与 sheet 标题/编号，避免把 PDF 第 3 页误当逻辑 sheet 3。

## 板型证据

- 原理图 PDF 第 3 页的 AP GPIO sheet 标题为 `MSM8960 (2 OF 7) - GPIO`，U800-3 的器件标为 `APQ8064`，项目标题为 `MI-TWO`，逻辑 sheet 12。不要因为沿用的 MSM8960 sheet 标题否认器件标注，也不要把 MI-TWO 扩大成已匹配 Mi 2S 实板。
- 位号图 A/B 分别明确写 `3501M2P4000 TOP LAYER`、`3501M2P4000 BOTTOM LAYER`。它们提供同一板代码的位号位置，没有铜箔走线或 netlist。
- 拆解图第 1 页写 `Mi2 EXPLODE DRAWING`、项目 `XM02`、零件号 `90-00014-000-00`；不是 Mi 2S 型号证明。
- 主板图第 2 页明确区分 U800 应用处理器、U5000 基带处理器，并标出 J700 耳机接口。照片有助于机械定位，不能证明测试点导通或本机 PCB 修订。

## AP 调试口：GPIO82/83 与 U708

原理图 PDF 第 3 页最上方 GPIO sheet（sheet 12）可直接读到：

| APQ8064 U800-3 | 球位 | 网名/去向 |
| --- | --- | --- |
| GPIO_82 | U20 | `DEBUG_UART_TXD`，跨页引用 `<2C25,3C25>` |
| GPIO_83 | B22 | `DEBUG_UART_RXD`，跨页引用 `<2C25,3C25>` |
| GPIO_62 | AR3 | `SWITCH_EN`，跨页引用 `<2C25>` |

PDF 第 5 页的 `AUDIO`（逻辑 sheet 25）给出了真实的开关和连接器路径：

| AP 信号 | U708（ISL54062）侧 | 公共端网名 | J700 方向 |
| --- | --- | --- | --- |
| `DEBUG_UART_TXD` | NO0 / pin 5 | COM0 / pin 4 → `HPH_RN` | 经 L710 到 J700 schematic pin 5 |
| `DEBUG_UART_RXD` | NO1 / pin 8 | COM1 / pin 9 → `HPH_LP` | 经 L711 到 J700 schematic pin 2 |
| `SWITCH_EN` | IN0 / pin 6、IN1 / pin 7 | 同时选择两组开关 | 选择极性由下述软件注释交叉支持 |

U708 的另一组 NC 端走音频侧；电源标 `VREG_S4_1P8`，pin 1 接地。J700 schematic pin 1 画出接地。这里的 **schematic pin 编号不是插头的 Tip/Ring/Sleeve 编号**，尚未建立物理触点表。图面电源名也不等于已经测定用户设备串口电平或确认某款 USB 转串口适配器兼容。

可复核的本地裁图（均取自原始扫描，不增加分辨率信息）：

- `out/pcb-pdf/sch03-ap-uart.png`：AP GPIO 与球位；原图约 x=650–1510、y=70–630。
- `out/pcb-pdf/sch05-audio-whole.png`：完整 AUDIO sheet；原图 y=2380–3440。
- `out/pcb-pdf/sch05-u708-netlabels.png`：U708、NO/COM 和 UART/HPH 网名。
- `out/pcb-pdf/sch05-j700-actual.png`：J700、L710/L711 与 HPH 网名；原图约 x=1220–1685、y=2430–2620。

## 不要把基带 UART 当成 AP UART

PDF 第 6 页的 `MDM9215M : GPIO & ANALOG IO`（sheet 29）里，U5000-4 GPIO_10（E14）和 GPIO_11（E13）分别连到 `UART_RX`、`UART_TX` 单针符号。位号图 B 在 U5000 附近也有同名标注。

AUDIO sheet 25 还画有 `DEBUG_UART_TXD → 选配串联位 → UART_TX` 和 `DEBUG_UART_RXD → 选配串联位 → UART_RX`。局部图复核位号为 R798/R799，两者均标 `NM`、封装 `0201`，不能按已安装导通处理。这说明两组网在图纸中有**选配互连意图**，不支持把它们无条件视作同一节点，也不构成实板焊接依据。

因此此前 PADS 预览的独立 `UART_RX/TX` placement、其附近 TP809/TP610/TP805，不能作为 AP console 的接线依据。新图纸没有把这些邻近 TP 变成已证 AP UART。AP 的优先核对路线应转到 `DEBUG_UART_*` 与 U708/J700；也没有证据需要装上或短接上述 NM 选配位。

## 与公开 Linux 参考交叉核对

来源为 [XKYMKXY/android_kernel_xiaomi_msm8960 的 lineage-18.1](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/tree/lineage-18.1)。这是软件参考，不是对本机已安装内核/ABOOT 状态的读取。

1. [`board-aries-gpiomux.c:1351`](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/blob/lineage-18.1/arch/arm/mach-msm/board-aries-gpiomux.c#L1351) 明确注释 GPIO62：`Switch between HS and UART: HIGH->UART, LOW->HS`；与 sheet 12 的 `SWITCH_EN`、sheet 25 U708 控制线匹配。
2. 同文件 1377–1380 将 GPIO82/83 标作 `GSBI7 UART2 TX/RX`，分别使用 function 2 / function 1；388–398 定义对应配置。1397–1401 的 `machine_is_mitwo() || machine_is_apq8064_mtp()` 分支安装 `mitwo_gpio_configs` 后返回，不能用其他评估板配置替代这条实际参考分支。
3. `CONFIG_MSM_UART_HS_USE_HS` 会改变 GPIO82/83 和 GPIO62 的配置：1371–1375 把两个 UART 引脚设为 GPIO；1284–1291 选择控制脚的上下拉。下文补充了后续提取到的 installed kernel 宏值，但仍无 ABOOT/引脚状态证据，不能仅凭 `console=ttyHSL0` 断言早期耳机口已经输出 UART，更不能把上下拉配置当作 ABOOT 的驱动输出状态。
4. [`devices-8064.c:594–619`](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/blob/lineage-18.1/arch/arm/mach-msm/devices-8064.c#L594) 把 GSBI7 资源绑定到 `msm_serial_hsl`，`.id=0`。该文件 60/68 行给出 GSBI7 `0x16600000`、UART7DM 为其 `+0x40000`，即 `0x16640000`。这与此前单独的 MSM8960 debug 宏 `0x16440000`、GSBI1 `0x12450000` 有别；本轮没有读写这些 MMIO 地址。
5. [`msm_serial_hs_lite.c:158–165`](https://github.com/XKYMKXY/android_kernel_xiaomi_msm8960/blob/lineage-18.1/drivers/tty/serial/msm_serial_hs_lite.c#L158) 在没有 platform-data line override 时用 `pdev->id` 选 line；1388 取该 port，1364 的设备名为 `ttyHSL`。结合参考 board tree 未见给 GSBI7 增加 line override，可把该参考映射收敛为 GSBI7 → `ttyHSL0`。这支持已有 stock cmdline 线索，不等于当前二进制或其物理输出已验证。

后续从保存的 installed stock boot 解出的 IKCONFIG 已确认 **`CONFIG_MSM_UART_HS_USE_HS=y`**，见 [aries-display-handoff.md](aries-display-handoff.md)。该构建宏不再未知；当前 GPIO/ABOOT 交接状态、线电平和物理输出仍未验证，不能由宏值直接推断。

本轮经 `ghproxy.net` 获取的前两个源文件，按 Git blob 公式计算的 ID 与此前本地 GitHub tree 条目一致。副本仅存 `out/pcb-pdf/`：

| 文件 | Git blob ID | SHA-256 |
| --- | --- | --- |
| board-aries-gpiomux.c | `9a5fb77bac4949a3022d0649ce7c5051d00434e8` | `54efd5b9842ee1b7b12bf6b233eda7c1fcb3c23bb6a4758acee8e23069a97e5a` |
| devices-8064.c | `6e4a0d19bfe299440937a9a152d096849f3fdf08` | `7df840a4737fc6c01702e432548acee83547b1c0fbd11117479a844972b7980a` |
| msm_serial_hs_lite.c | `7793acecaab15fdc3d68e65b011d4437fa4cc3a9` | `b70bf7fb27af069c7876f5a85d78ef2b0e8c4b60bde57985c2e1a938a31d9a45` |

## 下一步判据

图纸级路线已经明确，不需要继续按字符串邻近度猜 AP 测试点。下一阶段依次补：

1. **实板对应关系**：核对本机 PCB 标识、耳机区 U708/周边器件是否符合 `3501M2P4000` 这套资料。未完成前保留 Mi 2/Mi 2S 差异边界。
2. **机械与电气关系**：确认 J700 图纸 pin 2/5/1 分别落在哪些插头触点，确认 GND 和实际信号电平；先取得被动测量/导通证据，再形成接线表。此文不提供已验证插头接线图。
3. **软件及交接状态**：在已提取的 `CONFIG_MSM_UART_HS_USE_HS=y` 基础上，继续核对实际 line/resource、GPIO62/82/83 pinmux，以及 ABOOT 交接时 GSBI7 时钟/复位/波特率状态；必要的未来 RAM 初始化须独立审计。不能因 Linux 后期能初始化，就假设 XNU shim 已继承可用 UART。
4. **通道验收**：在已知会执行的 stock/独立 RAM 路径捕获可重复串口字节后，再把它用于跨 MMU/异常现场的持续观测，随后推进 Thumb `arm_init`。本轮不改变 `mm1` 的结论边界，也不增加返回 Android 的微检查点。
