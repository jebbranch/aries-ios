# MB1 观察通用 VM 内存启动

本轮从 [AI1 的真机端点](aries-xnu-arm-init.md#真机照片判读) 继续。基线 f81097f。
目标是执行 14G61 在 kernel_bootstrap 内的 vm_mem_bootstrap，保留前后标签调用，
在 8003EDF2 的 cs_init 标签调用前停止。只研究受限 CPU0 的 48 MiB 启动窗口。
不进入 cs_init、vm_mem_init、调度、时钟 deadline 或真实 IRQ。修正版已完成一次真机测试，
首次队列检查拒绝，见[照片判读](#真机照片判读)；下面的完整路径成功均为离线证据。

## 从原指令确定可检查的副作用

固定源、stock 与 AI1 三份本地输入已重核 SHA。名称参考 xnu-4903.270.47 的
osfmk/kern/startup.c、vm/vm_init.c、vm/vm_resident.c、vm/vm_map.c 和 arm/lowglobals.h。
地址、大小、队列次序和字段值来自 14G61 本身。不同版本的布局不能互换。
8003CD14 和 8003EDE4 的 BL 都调用 802580CE，它只向栈复制最多 16 字节的标签。
这两次调用之间包含内联代码，没有观察到一个独立的 vm_mem_bootstrap 返回帧。

| 14G61 位置 | 测试输入重放观察 |
|---|---|
| 8003D31C / 33C / 362 | 800AD2E8 的三次申请为 1000、6000、6000，返回 C0000000、C0001000、C0007000 |
| 8003D426 / 44C / 614 | 另三次为 8000、1000、44700，返回 C000D000、C0015000、C0016000 |
| 800AD398 / 39C | 91 次调用 800CDB1C 并返回，R0 为 0。C0000000..C005AFFF 对应 85445000..8549FFFF |
| 8003D606..614 | 除数 1028 即每页 1000 加描述符 28。1B60 个描述符占 44700 字节，末尾向上取整至 C005B000 |
| 8003D6B4..6C6 | 80004100 加 3C4、3C8、3D0 写 C0016000、C005A700、854A0。保留 AI1 的共享向量空洞 |
| 8003D694 / 708 / 720 | 游标 80437E5C 由 854A0000 走到 87000000。80435FD0 与 804351A4 均为 1B60 |
| 8003D820..87C | 空参数未走可选填充。写队列状态 3，以物理页号与运行时 mask 选择队列并按索引递增头插；本次两桶合成输入下为 80435A74 或 80435A7C，见[后续反例](#队列分桶输入的离线反例) |
| 8003D92A..92E | 虚拟边界 C005B000 / FFFEF000。80435FC8 空闲 1B60，80456044 与 80435FCC 初始固定页 14A0，合计 3000 页 |
| 8003E4AA..B6 | 原 early_random 结果保留低 9 位。后续分配地址随输入变化，应核算关系 |
| 8003E53C / 8003EDD8 | 80437548 低字节置 1。80435038 写入的页对齐 VA 与 R5、栈 +50 一致 |
| 8003EDE4..EDF2 | 先调用 vm_mem_bootstrap done 标签，再准备 cs_init 的 R0=80392F8B。LR=800DC7CD 来自复制 helper 内层 BL |

页描述符位于 [C0016000,C005A700)。物理页号由 854A0 加索引得到，
数组内不能把 +28 当作单独的物理页号字段，它已经落入下一项。
预留的 91 页与 7008 个被管理页不重叠。页初始化后共有 7008 项处于 00030000；
到 8003EDF2，前 7000 项仍在两个队列内，随后 2 项为 00040000，末 6 项为 00010001。
此时 80456044 为 14A6，80435FCC 为 144E，80435FD4 为 9。
后两个量已改变，不能把末端计数都当作启动瞬间的快照，也不能假定末端空闲数与
80456044 两者之和仍等于全部物理页。需要在两个时间点分别验收。

## 主机对照与被否决的模型

在独立内存副本恢复 AI1 截断的 BL，换用测试输入、合成时钟和共享物理页。
空白内存和 85445000 起的非零内存对照均到达 8003EDF2。另在主机把 8003E4AE
入口值分别设为 0、1、1FF，80435038 得到 C1AFE000、C1AFF000、C1CFD000。
空闲页计数均由 1B60 变为 1B58。端点地址关系可用
C1AFE000 + (80429DC4 处的页数 × 1000) 检查，不在屏幕披露随机偏移或虚拟地址。
这些主机对照没有修改镜像，也不能用于判定真机成功。

Unicorn 2.1.4 的全地址写跟踪在 8009A69A 的 ITE GT 后造成偏差。
取 GT 时，8009A69C 写入后 8009A6A4 处 API 的 CPSR 带有 IT 位。
8009A6A8 后跳过 8009A6AA 的 POP，8009A6AE 处 SP 少 C、LR 仍指向数据，
8009A02E 返回后取指 C00069F0。只排除前 13 个映射页仍会在后续遇到 panic。
原始组和缩小范围的独立组都可到达终点。保留原生 IT 主组，
另用 AI1 的 7 处主机专用条件分支，仅追踪必要的写区、页表、游标和页描述符。
不把该模拟器现象当成 Krait 故障，不把主机改写装入候选。

## 首版实现与被否决的校验

基线 4b9c27c。首版输入标记为 `aries.xnu_mem=mb1`。整像 SHA-256
`c995e5fd56125b611dd6f9261f41593a5478cea64e50abb38c0d9ed1a2371a7e`。
该版被否决，不能上机。以下为保留复核依据的离线记录。

MB1 保留 6 个 ROX、2 个 RW/XN 页和一次性输入流程。前 5 个跳板与 AI1 相同。
将原终点提前到 8003CD0A 的 MOVW，保存 64 字节寄存器帧，核对刚写入的规模、
R0=5A20、两层调用者、SP 和输入消费，恢复上下文并补执行 MOVW。
8003CD14 的 BL 原样执行。另在 800AD39C 检查 91 次返回并补执行 LDR.W，
8003D93E 检查首次队列并补执行 MOVW。8003EDF2 终止在尚未调用 cs_init 的位置。
跳板分别在 80000EB8、EC0、EC8、ED0。没有修改 800AD398 的 BL、
初始 6 次申请、原标签 helper、早期随机数消费者或队列更新指令。

813F8000 报告页在 +100 终止。+200 起合并新控制器，装配后逐字节检查两部分无重叠。
初次安排跳板时 +380、+600 分别超出 4、20 字节，已移到 +3A0、+640。
原始 31 字段在 813FB200，单行缓冲在 +300，新报告在 +400，模板独占 813F9000。
重放发现原 early_random 入口 800C7EC6 及其内部 800C80C6 在前段和后段共各执行 9 次，
按返回地址记录 1+8 次，不重复消费启动输入。CPUData 所在页已含首次输入副本，
取消额外重叠的写 hook，保留逐字单次写检查。

首版 28 项产物检查与 54 组 1458 项联合检查通过，包括 6 项申请、91 对映射、
原生 IT、独立写跟踪、非零 RAM、完整队列、报告逐像素比较和晚期分配失败的 panic。
但在终点单独改变模型 TTBR0 到 8540506A、8540606A，两个对照都仍产生通过标记，
同时软件页表遍历已无法翻译显示寄存器 0510000C。主机独立映射的 MMIO 不能自证其可达性。
TTBCR.N=2 对应 1 GiB 的低地址区，1024 个四字节 L1 项，TTBR0 基址按 4 KiB 截断。
TTBR1 仍按 16 KiB 截断。两者都使用 FFFFC000 会漏掉 TTBR0 的位 12、13。
参考 osfmk/arm/proc_reg.h 的 TTBCR_N_1GB_TTB0 和实际短描述符遍历。
这两个模型输入不说明真机的 TTBR0 错误，也不改变历史照片的原始读数和当时判据。

## 修正版离线验收

以 3375877 为基线。仅 MB1 模式在早期 VM 和后续检查中分别按 4 KiB、16 KiB
核对 TTBR0、TTBR1 基址，要求 TTBCR=2。早期掩码指令在 813F545C，
后续在 813F8960。例外报告和旧 AI1 镜像未改动。MB1 先核对 85404000
活动表和 C00 的 L1 项 85443001，后者指向 81443000 线性别名处的 PTE。
具体保护范围如下。

- 进入时核对初始游标和边界、两个零计数以及前 92 个空 PTE。
  每个早期映射返回必须为 0，R6、两个计数、物理游标和当前 PTE 均须与索引对应，
  下一项仍应为零。第 1 与第 91 项分别为 85445413、8549F413。
- A 点在 8003D93E，B 点在 8003EDF2。两次均重新核对页表、91 个 RW/XN 小页、
  首个后继空项、静态区、5 个 lowGlo 字及页数。根据已核对的固定地址线性检查
  每个空闲项的前后链接、+1C 与 +24 及两组队首和队尾，绝不解引用所读链表指针。
  两次分别核对 7008 和 7000 个节点。B 点另核最后 8 项的 +1C 状态。
  HELD、USED 分别记录上述 2 项、6 项的匹配数，不能据名字推断完整页生命周期。
- B 点另查 R0、LR、两层保存的 LR、栈帧和保护字关系。
  PMAP 取 80437548 低字节；PAGER=1 要求页数偏移小于 512，
  80435038、R5、原栈 +50 同时等于计算值。实际随机值和保护字不出现在报告中。
  终点由固定跳板、完整原调用序列、现场与副作用共同定位，没有独立的硬件 PC 采样。
- 报告依赖的可见性检查覆盖显示、计时、高向量以及 6 个 ROX 和 2 个 RW/XN 保留页。
  MB1 失败出口也在绘制前复查。若发现基址或显示路径异常，直接停住。
  早期对照停在 813F59F4，末段及错误报告复查停在 813F8FF4，均无末次刷新。

本地输入和修正版只保存在忽略目录中。已删除被否决的首版镜像，保留其离线记录。

| 文件 | SHA-256 |
|---|---|
| firmware/extracted/kernelcache.iphone5.macho | `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46` |
| out/boot-probe/installed-android-boot.img | `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff` |
| out/boot-probe/aries-xnu-mem-mb1.img | `81d0b7647e80a7023737e989980a3008efe56f5ecacf29148a30296d2ae34450` |

候选 27,887,616 字节，权限 0600。两像均为 Android v0、页长 2048、base 80200000，
kernel / ramdisk / tags 分别为 80208000、82200000、80200100。原厂 kernel、ramdisk、
段填充和原参数逐字节保留，仅追加输入标记 `aries.xnu_mem=mb1`。
沿用 AI1 的私有 64 字节一次性输入、清零和不打印策略。本轮仅可验证同一份候选。
构建新轮需新文件名与新输入并重新冻结整像 SHA，不能用同一输入再次上机。

```bash
python3 tools/build_arm_init_probe.py out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  --screen-profile out/display-research/aboot-command-profile.json \
  --vm-mem-bootstrap --verify out/boot-probe/aries-xnu-mem-mb1.img
python3 tools/aries_bootimg.py inspect out/boot-probe/aries-xnu-mem-mb1.img
python3 tools/audit_xnu_arm_init.py out/boot-probe/aries-xnu-mem-mb1.img \
  --vm-mem-bootstrap --output out/boot-probe/mb1/recheck.json
```

- 293 项单测、Python 和两个 shell 脚本语法、Krait 交叉编译、9 个汇编单元无重定位、
  原 kernelcache 及 4 项启动专项审计通过。默认 xcrun 对 iOS 目标给出 macOS sysroot 提示，
  显式 iphoneos SDK 复编后两份 Thumb 反汇编一致。
- 28 项产物检查包含同输入重建、原始调用体、23 处标签 BL、9 处跳板、字体、拷贝和清零。
  旧 AI1 字节及 SHA 未改变，20 组 509 项回归通过。
- 最终像 61 组共 1606 项联合检查通过。8 组正向覆盖原生 IT 主路径、定向写跟踪、
  F0、另一初始 SP、原始时钟回绕、8540A000..86FFFFFF 的非零内存以及两端偏移。
  53 组负向包括页表权限、返回值、计数、链表首尾和中段、状态、失效旧标记、
  四次 TTBR0 单比特偏移、缺失显示映射和错误报告再次检查。
- 原生 IT 组自 800D6150 起执行 5,083,446 个主机指令回调，到 813F8100。
  23 个标签调用均返回，6 次申请、91 对映射输入与输出、93 次新增上下文恢复、
  97 个动态别名均核对。另查 31 个新增固定地址的 TPIDRPRW 读取与
  3 个新表寄存器读取。主机按短描述符核对动态页的 413、寄存器恒等映射及绘制区域。
  主路径有 17 次外设读、9 次写，后者为 5 次 DGT 写及首尾两组显示刷新。
  模拟的第 46 次映射失败、链表中段损坏和末段状态被改均按指定位置拒绝并通过像素检查。
  在 8003ED58 合成非零返回，原路径于 800419C8 调 panic，6 行报告经 5 处 lowGlo 更新后仍可执行。
- 主机模型沿用 AI1 的合成 CPU、计时与寄存器，固定延时循环仅执行最后一轮。
  定向写跟踪组的 7 处条件分支替换仅在内存模型内，未写进候选。
  此处不能验证硬件权限、TLB 或缓存一致性、真实 FIQ、异步异常安全或持续运行。
  没有跳过 irq3 的检查来验证 IRQ，也没有启用原 CNTV。

## 上机前冻结判据

尚无 MB1 真机结论。用户暂时断开连接，本轮离线新增 0 次 RAM 启动。
下一轮先重新核验身份、恢复路径、镜像 SHA 与本地预检，再分别进行同轮原厂正对照和
候选各一次 RAM 启动。原厂需新 boot ID、完整启动参数、原内核、身份和启动完成状态。
不得用 AI1 的原厂对照替代。候选停屏，拍完整上半屏，从标题到 COMMIT 共 32 行。
重启后另核新 Android 会话。ABOOT 接收、输入标记、只见旧横幅或 Android 恢复都不算通过。

下面是**主机 F0 样例**，仅三项以关系为准。标题、顺序和其他 28 个字段全部须逐项匹配。
ARM SP 必须在 803E1000..803E7000 且按 16 字节对齐，KERN SP 必须比 ARM SP 小 C0。
CPSR 与 000003BF 按位与得 00000193，F 位不限。不能只看 COMMIT。
转录可用 tools/vm_mem_bootstrap.py 的 parse_screen 与 screen_checks 复核。

```text
MB1 VM MEM BOOTSTRAP
ERROR:    00000000
STAGE:    00000006
INIT:     00000008
ARM SP:   803E6F40
KERN SP:  803E6E80
START PA: 85445000
RETURNS:  0000005B
FIRST PTE:85445413
LAST PTE: 8549F413
NEXT VA:  C005B000
CURSOR:   87000000
PAGES VA: C0016000
END VA:   C005A700
FIRST PPN:000854A0
COUNT:    00001B60
FREE A:   00001B60
WIRE A:   000014A0
LINKS A:  00001B60
FREE B:   00001B58
WIRE B:   000014A6
LINKS B:  00001B58
HELD:     00000002
USED:     00000006
PMAP:     00000001
PAGER:    00000001
PTES:     0000005B
LABEL:    80392F8B
LAST LR:  800DC7CD
CPSR:     60000193
BAD SLOT: 00000000
COMMIT:   31424D56
```

进度值 1 为初始空表通过，2 为第 91 次返回通过，3 为首次快照检查中，
4 为首次队列通过，5 为末段快照检查中，6 为最终检查通过。BAD SLOT 在逐项错误时
从 1 起算。最后 8 项用局部序号 1..8，队首或队尾失败时保留该轮遍历总数。
屏幕数值为十六进制。下表 ERROR 范围也按十六进制列出。

| ERROR | 定位 |
|---|---|
| 01..29 | 前置 AI 检查，1E 在本轮检查 8003CD0A 的 R0、LR 和状态 |
| 2A..2D | INIT、初始物理和虚拟边界或空 PTE |
| 2E..35 | 返回顺序、pmap 结果、CPU 状态、计数、VA、游标、PTE 或相邻项 |
| 36..38 | 首次快照入口、初始空闲数或固定页数 |
| 39..40 | 终点参数、栈和保护字、阶段、末端计数、PMAP 或 PAGER |
| 41..42 | 非空闲 8 项状态、旧完成字或终点状态 |
| 45 | C00 的 L1 表项 |
| 47..4E | VA / PA 边界、lowGlo、数组与页数、重读 PTE 或相邻项 |
| 4F..52 | 两向链接、空闲项状态或队首尾 |

43、44、46、53 属于无法信任绘制路径的停止条件，不预期能显示错误码。
若出现 VM1 前置失败、PANIC、UND 或 ABT，拍下全部现场，按未通过处理。
停留在旧画面不能据此定位为某个具体分支。没有通用 HANG 看门狗。

## 本轮原厂 RAM 对照已通过

冻结提交 0cb0db9 后，用户重新连接设备，本轮恢复前核验 118 个源码/文档与 43 个产物的
校验和，均与冻结快照相符。293 项单测、Python/shell 语法、Krait 交叉编译、
28 项产物复建检查和双像 inspect 重新通过。镜像和一次性输入未更改。

初始 Android boot ID 为 871c78aa-96f8-4a85-97eb-d55b24be3e3c，
与 AI1 的恢复会话一致。显式绑定 433a63de 完成身份核验后重启进入 fastboot，
白名单脚本核 product=MSM8960，仅 RAM 启动一次原厂对照。
原厂镜像 SHA-256 为 fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff；
Sending/Booting 为 0.214/0.016 秒，均 OKAY。
新 Android boot ID 为 5002d8f1-e799-4093-951b-65efad702d19。
aries / msm8960 / MI 2S、transport / ro.serialno / boot / cmdline serial 433a63de、
原内核 3.4.113-perf-gd0a163f、完整 cmdline 与 sys.boot_completed=1 全部吻合。

记录位于 out/boot-probe/mb1-round-initial-android.json、mb1-round-stock-dispatch.json、
mb1-round-stock-android.json 及配对 product/fastboot 日志。候选尚未发送，
累计约 68 次 RAM boot。本轮仅放行上述冻结修正版一次，不复用 AI1 的原厂对照。

## 修正版已发送，等待真机报告

同轮原厂正对照提交 605fe7f 后，再次核对设备身份、全部 serial、原内核、完整启动参数，
Android boot ID 仍为 5002d8f1-e799-4093-951b-65efad702d19。
镜像 SHA-256、源码与产物哈希、本轮预检及冻结判据再次核验通过。
显式绑定 `adb -s 433a63de reboot bootloader`，经白名单脚本核 product=MSM8960，
仅执行一次 `fastboot -s 433a63de boot out/boot-probe/aries-xnu-mem-mb1.img`。
SHA-256 为 81d0b7647e80a7023737e989980a3008efe56f5ecacf29148a30296d2ae34450，
Sending/Booting 为 0.855/0.058 秒，均 OKAY，总计 0.919 秒。

本次新增 1 次候选 RAM boot，累计约 69 次。out/boot-probe/mb1-round-candidate-dispatch.json
及配对 product/fastboot 日志保存本次记录。一次性 intent 在重启前独占落盘；
无论画面如何，都不能重复发送同一镜像或复用本次启动输入。
目前只证明 ABOOT 接收，等待标题到 COMMIT 的完整 32 行照片。
ERROR、STAGE、映射/队列计数和全部关系必须逐项核对，不能只看完成标记。
Android 恢复尚未核验，已验证的真机边界仍为 AI1 的 8003CD14。

## 真机照片判读

本节续接已发送记录，不新增设备启动。原照片 SHA-256 为
29d861855bbf6d186db2ef91f8fc19a016fbc164d50d30a48ad8133fe06c7644，
对应候选 SHA-256 81d0b7647e80a7023737e989980a3008efe56f5ecacf29148a30296d2ae34450。
照片原件、转正图、经两次独立图像核对的完整转录和机器检查分别保存在
out/boot-probe/mb1/device-photo.jpg、device-screen.png、device-transcription.txt 和 device-verdict.json。
转录经原有 parse_screen / screen_checks 检查，完整验收未通过，未修改冻结条件。

```text
MB1 VM MEM BOOTSTRAP
ERROR:    0000004F
STAGE:    00000003
INIT:     00000008
ARM SP:   803E6F40
KERN SP:  803E6E80
START PA: 85445000
RETURNS:  0000005B
FIRST PTE:85445413
LAST PTE: 8549F413
NEXT VA:  C005B000
CURSOR:   87000000
PAGES VA: C0016000
END VA:   C005A700
FIRST PPN:000854A0
COUNT:    00001B60
FREE A:   00001B60
WIRE A:   000014A0
LINKS A:  00000000
FREE B:   00000000
WIRE B:   00000000
LINKS B:  00000000
HELD:     00000000
USED:     00000000
PMAP:     00000000
PAGER:    00000000
PTES:     0000005B
LABEL:    00000000
LAST LR:  00000000
CPSR:     00000000
BAD SLOT: 00000001
COMMIT:   00000000
```

ERROR=4F 对应唯一的 decimal 79 检查。最终镜像在 813F8DFC 读 [R5]，
813F8E00 比较 R0 与 R2，813F8E04 在不等时把 R0 改成 4F，813F8E08 跳失败出口。
BAD SLOT=1 时 R5=C0016000、R2=80435A74，即第一个页描述符 +0 的链接必须指向该队列哨兵。
实际读值在写错误码时被覆盖，照片没有保存它，不能按主机模型补填。

STAGE=3 在 8003D93E 跳到的首次快照入口设置。能到上述失败分支说明前置 INIT=8、
91 次原映射调用返回及逐次 PTE 检查已通过；首次快照还完成了活动表、显示/计时/高向量与
保留页映射、内存边界、lowGlo、页描述符数组和规模检查，重读全部 91 项 PTE 与后继零项。
FREE A=1B60、WIRE A=14A0 是已校验后保存的计数，栈差为 C0。
它们不能代替 7008 项链接的逐项验收。

首项 +4、+1C/+24、余下条目和队首尾尚未检查；LINKS A 只有整轮成功返回才写入。
所有 B 点、HELD/USED、PMAP/PAGER、LABEL、LAST LR 和 CPSR 都尚未到采样位置，
照片中的零不代表这些实际值为零。COMMIT=0 与失败出口一致。
本次没有完成首次队列，更没有到达 8003EDF2 或执行 cs_init，不能称 vm_mem_bootstrap 真机通过。
当前证据不能区分原队列结果、检查器假设、缓存/地址可见性等原因，也不是原 XNU panic 的证据。

手动恢复已核验，见下一节；下一步离线重新检查同版原队列插入指令、分桶输入和 checker 条件。
如需新的设备诊断，应先保存精确失败地址、实际值、预期值和相关上下文，保持原比较与终止行为，
使用新镜像名、新一次性输入和同轮原厂对照。不得重发本轮镜像、放宽 guard 或回填历史 raw 值。

## 拍屏后 Android 恢复核验

用户手动恢复 Android 并连接 USB 后，本轮先重新通过 293 项单测、Python/shell 语法、
Krait 交叉编译、候选 inspect 与冻结完整性检查，再运行本轮记录器的 recovery-report 只读采集。
显式绑定 adb -s 433a63de，得到新 boot ID eb195014-6e51-4983-a643-a5e8fe34033a，
与初始 871c78aa-96f8-4a85-97eb-d55b24be3e3c 及原厂对照
5002d8f1-e799-4093-951b-65efad702d19 均不同。
aries / msm8960 / MI 2S、transport / ro.serialno / ro.boot.serialno / cmdline serial 均为 433a63de，
原内核 3.4.113-perf-gd0a163f、完整 cmdline 与初始记录相同，sys.boot_completed=1，候选 marker 未残留。
恢复记录为 out/boot-probe/mb1-round-recovery-android.json，复核日志为 mb1/photo-recovery-preflight-*。
这是用户手动重启后的正常 Android 会话，不是候选自行返回或 VM 完整成功的证据。
本轮没有再次发送镜像、生成输入、提权或写分区，累计 RAM boot 仍约 69 次。

## 队列分桶输入的离线反例

承接结果提交 0f90eee。本步保持已发送镜像及冻结判据不变，检查原队列为何可能不满足
固定的两桶比较。结论是：两桶依赖已被原指令重放证明，但真机当轮是否由此失败仍不能确认。

同版 14G61 的输入与消费者如下。地址和指令均核对本地固定源及 MB1 镜像，
不从其他版本源码推定布局。

| 原指令位置 | 输入与结果 |
|---|---|
| 800D56DC | 读取 CLIDR；本主机 fixture 固定为 0A200023，L2 类型为 4 |
| 800D56E2 / 56EA | 写 CSSELR=0，再读取 CCSIDR；原 fixture 为 F00FE01A |
| 800D5744 / 574C | 写 CSSELR=2，再读取 CCSIDR；CLIDR 的 L2 类型为 2 或 4 时执行此分支 |
| 800D5750..579E | 从 selector2 的 CCSIDR 计算每行字节数与 sets；把 `(line_bytes × sets) >> 12` 写到 804351AC |
| 8003D250..292 | 读取 804351AC；零值取默认 32，上限 128，要求为二次幂；把 colors−1 写 80436098，把 colors×4 写 804351B0 |
| 8003D792 / D852..87C | 读取 mask，以 `PPN & mask` 选择 `80435A74 + color × 8`，执行原头插指令 |

旧重放按 CP 寄存器 key 始终返回同一个 CCSIDR，没有区分上述两个 selector。
F00FE01A 为 64 字节行、128 sets、4 ways，得到 `64 × 128 / 4096 = 2` 桶。
ways 不参与这里的每路容量计算。旧独立 oracle 和设备 checker 分别实现了两桶，
但两者共用了这个未独立约束的前提；其相互吻合不能证明真机也使用两桶。

现有 `audit_xnu_arm_init.py` 新增四个明确命名的离线反例：只在原 MRC 读取
selector2 时替换合成返回值，selector0 仍为 F00FE01A，CLIDR 和其余输入不变。
不写 geometry globals、不改页链接，也不改候选代码。原代码继续构造全部队列。
新增观察器按实际 mask+1 生成独立全图，并在比较指令执行前读取已装入 R0/R2 的值，
不改变寄存器或比较结果。原设备 checker 的两桶判断保持原样。

| selector2 合成 CCSIDR | 桶数 | 首描述符 +0 | 首描述符 +4 | 原 MB1 结果 |
|---|---:|---|---|---|
| F007E01A | 1 | 80435A74 | C0016028 | ERROR=50 / STAGE=3 / SLOT=1 |
| F00FE01A | 2 | 80435A74 | C0016050 | 原主机完整路径通过 |
| F01FE01A | 4 | 80435A74 | C00160A0 | ERROR=50 / STAGE=3 / SLOT=1 |
| F1FFE01A | 64 | 80435B74 | C0016A00 | ERROR=4F / STAGE=3 / SLOT=1 |
| F3FFE01A | 128 | 80435B74 | C0017400 | ERROR=4F / STAGE=3 / SLOT=1 |

四个反例的 91 次原映射返回、全部 91 项 PTE 和全部 7,008 项原始队列链接、
描述符状态均通过独立检查；旧 checker 随后拒绝且不续行，COMMIT=0。
1/4 桶在 813F8E1C 的 +4 比较失败，固定预期 C0016050；
64/128 桶在 813F8E00 的 +0 比较失败，固定预期 80435A74。
首个 PPN 为 854A0，对 3F 和 7F 掩码都得到 20，故两个反例都指向
`80435A74 + 20 × 8 = 80435B74`；首次链接本身也无法区分 64 与 128 桶。

这些数值全部属于合成主机输入。真机照片没有保存 selector2 CCSIDR、804351AC、
80436098 或失败时的 actual，不能把 80435B74 倒填进当轮报告，
不能将反例等同于 Krait 缓存测量、真实缓存一致性验证或已确定根因。
本步未制作或发送新候选，未重新生成启动输入，未访问设备；累计仍约 69 次 RAM boot，
恢复核验仍引用上一节的既有记录，没有新增 boot ID。

复现时使用已安装 requirements-ci.txt 依赖的 Python，原像仍为
81d0b7647e80a7023737e989980a3008efe56f5ecacf29148a30296d2ae34450：

```bash
python3 tools/audit_xnu_arm_init.py out/boot-probe/aries-xnu-mem-mb1.img \
  --vm-mem-bootstrap --variant original \
  --variant 'cache colors 1' --variant 'cache colors 4' \
  --variant 'cache colors 64' --variant 'cache colors 128' \
  --output out/boot-probe/mb1/cache-color-counterexamples.json
```

该报告保存两个 selector 的实际主机读序列、原代码写出的 geometry/mask/refill、
全图检查结果及首次失败的精确比较地址、actual、expected 和 slot。

本步验证已完成：296 项单测通过；MB1 全量 65 组、1,702 项检查与 AI1 回归
20 组、509 项检查全部通过。五组分桶定向重放共 177 项检查通过，报告已用最终源码重跑，
包含按 mask+1 读取的 colors 字段。本轮另重跑 MB1 的 16 项针对性单测，并复核上述全量报告
全部布尔检查及其绑定镜像 SHA；结果均通过。Python 编译、shell 语法、Krait ARMv7
交叉编译、原 kernelcache 审计和既有 MB1 镜像 inspect 均通过。
本地日志为 out/boot-probe/mb1/cache-color-tests.log，完整报告为同目录
cache-color-full-regression.json、cache-color-ai1-regression.json 与
cache-color-counterexamples.json。两次独立只读复核确认队列 oracle、同版原指令、
CCSIDR 解码、失败比较元组和文档一致，设备代码及原比较均未修改。

后续设备诊断应在覆写错误码前保存上述失败元组，并读取原 XNU 已写出的 geometry/mask globals；
保持原比较和失败终止行为，使用新候选名、新一次性输入和同轮原厂对照。
不通过放宽两桶 guard 来把这次 MB1 改判为成功。

## 后续 MB2 真机首链接诊断

独立 MB2 候选经本轮 stock 正对照后仅 RAM boot 一次，完整 42 行照片的失败诊断 13 项通过。
其本轮 globals 为 geometry=40、mask=3F、refill=100；原比较 PC=813F8E00、VA=C0016000，
actual=80435B74、expected=80435A74、slot=1，两完成标记均正确。
原队列选择 `854A0 & 3F=20`，队列头 `80435A74+20×8=80435B74`，与 actual 一致；
本次首项拒绝已定位为运行时分桶与旧两桶检查前提不符。此结果不倒填 MB1 当轮未采样的 actual，
也未完成整张真机队列检查、B 点或 8003EDF2。照片、判据与完整边界见
[MB2 真机照片判读](aries-xnu-vm-mem-diagnostic.md#真机照片判读)；累计约 71 次。
[MB2 拍屏后手动恢复 Android 已核验](aries-xnu-vm-mem-diagnostic.md#拍屏后-android-恢复核验)，
身份、新 boot ID、原内核、完整启动参数和启动完成状态均通过，不将恢复改判为 VM 成功。

## 后续动态分桶离线验收

[独立队列专题](aries-xnu-vm-page-queue.md)已完成 Python 完整快照检查及 10 组合成 geometry 的原代码 A/B 重放。
原分配器的 refill 是桶数四倍，旧固定两桶还影响 B 点状态范围：本次六页消耗路径中，
64 桶为 6752 free／250 held／6 used，而非 7000／2／6，used 也不是固定末六项。
本 fixture 总移除量 max(8,4×桶数) 受本次请求序列及 free/reserve 条件约束，不能作为通用分配公式。
331 项单测、新研究 590 项检查和 788 个复制快照负向用例、旧 AI1/MB1/MB2 全量回归均通过。
主机显式跳过 A 点旧观察器并在 B 点停止；未实现新设备 A32 checker，未访问设备或新增 RAM boot。
MB1/MB2 真机边界保持，累计仍约 71 次；后续须独立验收新的有界 A32 实现及失败终止。
