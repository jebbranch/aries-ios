# MB2：保存 MB1 页队列失败现场

## 目的与边界

基线 e6321b5 已用合成缓存输入证明：原 XNU 生成的队列有效时，固定两桶的 MB1 检查器
仍可能报 4F/3/slot1。真机 MB1 没有保存失败实际值和分桶参数，不能据主机反例确定根因。
MB2 只补这些观测，保留原比较、错误码及失败终止行为。

输入标记为完整字符串 `aries.xnu_mem=mb2`。它仍是启动头输入，不是执行成功证据。
MB2 使用独立镜像、独立 64 字节一次性输入与同轮原厂正对照，禁止重发旧 MB1 或复用其输入。
原 MB1 的真机结论仍为首次队列检查拒绝；本候选不能追溯修改那一轮的实际读值。

本轮 CPU0、IRQ 屏蔽、内存范围和原九个 hook 沿用 MB1。没有新增 CP15 读取、GIC 操作、
计时器 MMIO 或日志调用，也不继续执行原失败分支之后的内核初始化。
已有三个 globals 由原 XNU 写出，读取它们不等于新测得原始 CCSIDR，也不验证真实缓存一致性。
原 FIQ 向量停止策略保持，不据此主张异步安全。

## 观测与存储布局

代码与原 MB1 仍使用 813F6000..813F9FFF，数据使用已有 RW/XN 页 813FB000。
原 STATE=813FB400 的前 31 个字保持原字段含义；追加十个字，范围
`[813FB47C,813FB4A4)`。初始化清零全部 41 字，不触碰 ADT 输入、INIT 状态或行缓冲。
报告标题为 `MB2 VM QUEUE DIAGNOSTIC`，共 42 行，逐行使用原高向量绘图器。

| 新字段 | STATE 偏移 | 来源与判读 |
|---|---|---|
| GEOMETRY | 7C | 首次 STAGE=3 后读取原 804351AC |
| MASK | 80 | 同一采样流程读取原 80436098 |
| REFILL | 84 | 同一采样流程读取原 804351B0 |
| SNAP DONE | 88 | 三项保存完成后写 32504D53 |
| FAIL PC | 8C | 本次失败的原比较指令位置 |
| FAIL VA | 90 | 已检查范围内描述符地址，加被比较字段偏移 0 或 4 |
| ACTUAL | 94 | 比较前已加载的 R0，不重读失败内存 |
| EXPECT | 98 | 比较使用的 R2，不按采样 mask 修改原预期 |
| FAIL SLOT | 9C | 原 R3，一起保留到失败记录中 |
| FAIL DONE | A0 | 五项失败元组保存完成后写 32444D56 |

三个 globals 只在首次队列检查前采样一次。末段若失败，报告中的它们仍是首次采样值，
不能解释成末段重新测量。SNAP DONE 为零时，其前三项不能按已采样零值解释。
FAIL DONE 为零时，五个失败字段不能按真实零现场解释。

捕获分支在原 79/80 号错误覆盖 R0 前保存现场，再设置原错误码并进入原失败报告门。
成功比较不进入失败捕获，继续原检查。捕获代码不跟随 ACTUAL 或 EXPECT 作指针；
原显示前页表、向量、计时器和代码映射检查仍须通过。
成功路径的原 COMMIT 保留 MB1 的 31424D56；必须结合 MB2 标题、输入标记、镜像 SHA
与 SNAP DONE 判读，不能只凭旧 COMMIT 识别本轮候选。

## 上机前冻结判据

先保存全部 42 行原照片和逐行转录。判据分别验收：

1. **报告身份与完整性**：标题、41 个字段的顺序、每项八位十六进制全部齐全；
   与本轮镜像 SHA 配对。缺行、乱码或残留旧图均不能补猜。
2. **分桶采样完成**：SNAP DONE=32504D53。MASK+1 为 1..128 的二次幂，
   REFILL=4×(MASK+1)。GEOMETRY 按原代码的默认值及上限规则判读，
   不预先指定本机必须为两桶、64 桶或 128 桶。
3. **失败捕获完成**：仅当 ERROR=4F 或 50、STAGE=3 或 5、COMMIT=0，
   FAIL DONE=32444D56，且失败元组与原 BAD SLOT、描述符范围、比较字段和固定两桶预期
   均一致，才认定本次失败诊断完成。ACTUAL 必须不等于 EXPECT。
4. **完整原检查通过**：只有原 MB1 的 31 字完整成功判据全部通过，且分桶采样完成、
   五个失败字段及 FAIL DONE 均为零，才验收本候选的完整 VM 功能路径。
   失败诊断通过与完整 VM 功能通过分别记录。

STAGE=3 的 BAD SLOT 有效范围为 1..7008；STAGE=5 为 1..7000。
描述符地址为 C0016000+(slot−1)×40，50 号错误再加 4。
4F 比较该节点的前驱，50 比较后继；预期仍按原两桶队列计算。
其他错误照原语义记录，不把未捕获的故障强行纳入这两个分支。

若真机报告的 mask 和 ACTUAL 相互吻合，并能解释首链接与旧两桶预期的差异，
可确认该首项拒绝与运行时分桶前提有关；这仍不证明整张实际队列自洽，
也不自动允许改为动态分桶后继续启动。若不吻合，继续针对实测现场查因。

## 离线复现

依赖使用 requirements-ci.txt；本机已有环境为 /tmp/aries-timer-test-venv/bin/python3。
产物只写 out/，不提交镜像、输入、固件或私有设备数据。

```bash
python3 tools/build_arm_init_probe.py \
  out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  --screen-profile out/display-research/aboot-command-profile.json \
  --vm-mem-diagnostic -o out/boot-probe/aries-xnu-mem-mb2.img

python3 tools/audit_xnu_arm_init.py out/boot-probe/aries-xnu-mem-mb2.img \
  --vm-mem-diagnostic --output out/boot-probe/mb2/host-regression.json
```

新建命令拒绝覆盖既有轮次。复核既有候选使用同一构建器的 `--verify`，
不生成新的随机输入。上机前还须完成全量测试、语法与交叉编译、汇编反汇编及 relocation 检查、
逐字节复建、原 kernelcache 审计和镜像 inspect，并将本轮 SHA 与结果写入本节。

## 离线验收与本轮冻结

实现基线为 `3d9e627`。本轮独立候选 SHA-256：
`04f04f2dd5f440bbb2019c1af3462ecade284faf3e019e2f725026b6deec87ad`。
同轮原厂对照源 SHA-256：
`fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
未重新生成或复用 MB1 输入；复核使用 `--verify` 读取 MB2 自身已有输入并逐字节重建。

- 313 项单测全部通过；MB2 三文件另行独立重跑 17 项通过。
- MB2 最终像联合重放 65 组、1,989 项全部通过，包含实际 42 行绘图、832 行清屏、
  下方未绘制区域、原生 IT 主组、精确写集、提前失败与末段失败捕获。
  1/4/64/128 桶有效队列仍按原比较拒绝，新增诊断分别通过，未改成动态分桶检查。
- 28 项产物检查与逐字节复建通过：原 stock kernel/ramdisk/padding、九个 hook、
  原调用体、独占一次性输入、共享高向量和 lowGlo 保留区、布局及复制后清零均核对。
- AI1 回归 20 组/509 项、MB1 回归 65 组/1,702 项通过。二者逐字节复建通过，
  SHA 仍分别为 `10a5dac264c6e296f1de41658a3bd2c09899742b2ea0ef07632aab8cbc9b0177`
  和 `81d0b7647e80a7023737e989980a3008efe56f5ecacf29148a30296d2ae34450`。
- Python/shell 语法、Krait ARMv7 C 交叉编译、三个相关汇编对象的反汇编/无 relocation、
  原 kernelcache 审计与镜像 inspect 全部通过。

收尾修复仅补 MB2 专用 `Y` 字形，以及主机检查器的 COMMIT 字段定位、下半屏长度和
三条清屏循环指令的访问预算；旧 AI1/MB1 字库与镜像保持逐字节不变。
两处原比较 PC `813F8E00/813F8E1C`、成功路径、失败终止和无新增 CP15 访问均已复核。
证据保存在 `out/boot-probe/mb2/` 的 tests、host-regression、artifact/rebuild-verification、
assembly-preflight、inspect 和 kernelcache-audit 文件；这些仅为离线证据。

## 当前状态

离线验收已完成，42 行判据与本轮 SHA 已冻结；尚未访问设备或发送候选。
累计 RAM boot 仍约 69 次，沿用最近已核验的 MB1 手动恢复记录，不将它视作本轮恢复核验。
设备流程先重新只读核对身份与完整 Android 基线，再完成同轮原厂 RAM 对照，然后只发送一次 MB2。
停屏后先拍完整 42 行，用户手动重启后再核验新 Android boot ID、完整 cmdline、原内核和启动完成状态。
恢复路径为先长按电源；必要时 Vol Down + Power 进 fastboot、Vol Up + Power 进 recovery，
仍无响应再扣电池；不连续盲试、不自动重发。

## 冻结后连接检查：未枚举目标

冻结提交为 `0f7c1c6`。跨会话再次运行完整 313 项单测（125.496 秒）、
28 项逐字节复建、kernelcache 审计、inspect、Python/shell 语法和 Krait C 交叉编译，均通过。
118 个源码与 41 个本地产物校验和已保存，预检摘要 SHA-256 为
`1776b6163150fd3533e9ca5598f60108519d62929b6ba2c249120a6b3de8340f`。

一次 `adb -s 433a63de devices -l` 仅返回空设备列表；未进入属性/硬件身份查询，
也未执行 reboot、fastboot 查询、原厂或候选 RAM boot。当前尚无本轮身份、新 boot ID
或恢复核验，不能按未连接设备的历史记录继续。连接阻塞记录在
`out/boot-probe/mb2/connection-blocked.json`；本轮一次性记录器为
`out/boot-probe/mb2_device_round.py`，尚无 dispatch intent。
MB2 镜像和一次性输入保留不变，累计仍约 69 次 RAM boot。
待设备正常开机并连接 USB 后，先重核身份与完整 Android 基线，再做本轮原厂对照和一次候选；
不借用旧 MB1 对照或生成新的输入来绕过当前连接阻塞。

## 本轮原厂 RAM 对照已通过

用户连接设备后，先再次核验冻结预检的 118 个源码/41 个产物及文档、镜像 SHA，均匹配。
Python/shell 语法与 Krait ARMv7 C 交叉编译通过，既有 313 项单测与联合验收结果未变。
唯一目标 transport、ro.serialno、ro.boot.serialno 和 cmdline serial 均为 433a63de，
设备为 aries / msm8960 / MI 2S，初始 boot ID 为 eb195014-6e51-4983-a643-a5e8fe34033a；
原内核 3.4.113-perf-gd0a163f、完整 cmdline 和 sys.boot_completed=1 均与基线一致。
恢复路径仍按前述长按电源、fastboot/recovery 按键及必要时扣电池执行。

独占保存本轮 stock dispatch intent 后，经 `adb -s 433a63de reboot bootloader`，
由白名单脚本核验 product=MSM8960，只执行一次
`fastboot -s 433a63de boot out/boot-probe/installed-android-boot.img`。
原厂 SHA-256 仍为 fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff；
Sending 0.213 秒、Booting 0.016 秒均 OKAY，总计 0.232 秒。
新 Android boot ID 为 40a8b6f1-c387-4cfa-8ef1-ded9e260b048，与初始会话不同；
身份、全部 serial、原内核、完整 cmdline 及 sys.boot_completed=1 全部核验通过。
对照绑定本轮 MB2 SHA 04f04f2dd5f440bbb2019c1af3462ecade284faf3e019e2f725026b6deec87ad。
记录位于 `out/boot-probe/mb2-round-{initial-android,stock-dispatch,stock-android}.json`
及对应 product/fastboot 日志。累计约 70 次 RAM boot，MB2 尚未发送，本轮候选恢复未核验。

## MB2 已仅发送一次，照片待判读

原厂对照提交为 `9c32497`。再核冻结 validation、原厂 boot ID
40a8b6f1-c387-4cfa-8ef1-ded9e260b048、身份、原内核和完整 cmdline 一致后，
独占落盘 candidate dispatch intent，经绑定 ADB 重启 bootloader，白名单脚本核 product=MSM8960，
仅执行一次 `fastboot -s 433a63de boot out/boot-probe/aries-xnu-mem-mb2.img`。
SHA-256 仍为 04f04f2dd5f440bbb2019c1af3462ecade284faf3e019e2f725026b6deec87ad，
Sending 0.858 秒、Booting 0.058 秒均 OKAY，总计 0.925 秒，累计约 71 次 RAM boot。
未重发候选、未重新生成或复用输入。发送日志与 intent 保存于 out/boot-probe/mb2-round-candidate-*。
已收到用户照片；此处只确认 ABOOT 接收，42 行须另按冻结判据判读，本轮手动恢复尚未核验。

## 真机照片判读

对应 `ecc2932` 记录的同一次 MB2 RAM boot，镜像 SHA-256 仍为
04f04f2dd5f440bbb2019c1af3462ecade284faf3e019e2f725026b6deec87ad。
原照片 SHA-256 为 fa9c14a0486c9475fde845d78bfde26f2bc45766b69d784ede2251ba6682e670。
标题和 41 个字段共 42 行全部清晰，两次独立图像核对一致；冻结 parser 接受完整有序转录，
`diagnostic_checks` 的 13 项全部通过，`screen_checks` 的完整 VM 判据未通过。

| 项目 | 真机照片值 | 冻结判读 |
|---|---|---|
| ERROR / STAGE / BAD SLOT / COMMIT | 4F / 3 / 1 / 0 | 首次队列首项失败，保持原停止行为 |
| INIT / ARM SP / KERN SP | 8 / 803E6F40 / 803E6E80 | 原前提及栈差 C0 通过 |
| RETURNS / PTES | 5B / 5B | 91 次映射返回和首次快照 PTE 检查已完成 |
| FIRST / LAST PTE | 85445413 / 8549F413 | 原边界检查通过 |
| FIRST PPN / COUNT | 854A0 / 1B60 | 首页号与 7,008 项规模 |
| FREE A / WIRE A | 1B60 / 14A0 | 原首次计数检查通过 |
| GEOMETRY / MASK / REFILL | 40 / 3F / 100 | 三个已有 globals 对应 64 桶、mask 63、refill 256 |
| SNAP DONE | 32504D53 | 三项采样完成 |
| FAIL PC / FAIL VA | 813F8E00 / C0016000 | 原首描述符 +0 比较 |
| ACTUAL / EXPECT | 80435B74 / 80435A74 | 直接保存的比较操作数不等 |
| FAIL SLOT / FAIL DONE | 1 / 32444D56 | 五元组保存完整，与原 BAD SLOT 一致 |

其余原边界字段为 START PA=85445000、NEXT VA=C005B000、CURSOR=87000000、
PAGES VA=C0016000、END VA=C005A700。LINKS A 及后续 FREE B/WIRE B/LINKS B、
HELD/USED/PMAP/PAGER、LABEL/LAST LR/CPSR 均为零；它们是未完成/未进入或未采样，
不能视为后续真实状态为零，尤其 CPSR 行不能当作实际 CPSR=0。

同版本原代码按 `color=PPN & mask` 选择 `80435A74+color×8`。
本轮首项 `854A0 & 3F = 20`，故应选队列头 `80435A74+20×8 = 80435B74`，
与保存的 ACTUAL 完全一致；旧检查的两桶假设给出 `854A0 & 1=0`，故 EXPECT 为 80435A74。
这将本轮首项拒绝定位为运行时 64 桶与固定两桶检查前提不符，排除了将该首链接本身
仅因不等于旧预期就判为损坏的依据。它不能证明全部实际队列自洽，也不能追溯采样 MB1 当轮。
三个 globals 仍不等于原始 CCSIDR 读取或缓存一致性验证。

本轮诊断目标已完成，完整 VM 仍未通过：未完成 7,008 项队列检查，未进入 B 点，未到 8003EDF2。
后续应先在离线独立审查动态分桶检查器的完整队列/首尾关系、边界及损坏拒绝，
保留失败终止，再考虑新 marker、新输入和新一轮原厂对照；不能在本镜像中放宽 guard 后重发。
原图、转正图、完整转录与机器验收结果保存于 `out/boot-probe/mb2/device-photo-*`、
`device-screen.txt` 和 `device-screen-checks.json`。本次拍屏/判读无新增 RAM boot，累计仍约 71 次。
已告知用户可长按电源手动重启 Android；恢复尚未核验，不把 stock 对照或旧恢复记录当作本轮恢复。

## 拍屏后 Android 恢复核验

用户报告已手动重启后，先单独执行本轮记录器 `validate`，118 个源码与 41 个产物、
冻结文档、候选/原厂/原 kernelcache SHA、28 项复建与 65 组/1,989 项联合检查记录均保持匹配。
shell 语法和 Krait ARMv7 C 交叉编译通过；源码及镜像未改，无须重复已有 313 项单测。
随后仅执行 `recovery-report`，ADB 全程显式绑定 `-s 433a63de`，只读采样。

- transport、ro.serialno、ro.boot.serialno 与 cmdline 硬件 serial 均为 433a63de，
  设备仍为 aries / msm8960 / MI 2S。
- 新 Android boot ID 为 `87d25946-a136-4e92-b0c4-a6e0819fcd04`，不同于本轮初始
  `eb195014-6e51-4983-a643-a5e8fe34033a` 与 stock 对照 `40a8b6f1-c387-4cfa-8ef1-ded9e260b048`。
- `sys.boot_completed=1`，内核仍为 `3.4.113-perf-gd0a163f`，完整 `/proc/cmdline`
  与本轮初始及 stock 记录逐字一致，没有 `aries.xnu_mem=mb2` 或其他 XNU 探针标记。

恢复记录为 `out/boot-probe/mb2-round-recovery-android.json`，独立关系检查保存于
`out/boot-probe/mb2/recovery-checks.json`；`device-screen-checks.json` 已关联该恢复记录。
这是用户手动重启后的 Android 恢复，不是候选自行返回，也不改变 MB2 的诊断/完整 VM 判据。
候选 SHA-256 仍为 04f04f2dd5f440bbb2019c1af3462ecade284faf3e019e2f725026b6deec87ad，
本次无 reboot、fastboot 或新 RAM boot，累计仍约 71 次；候选只发送过一次，不复用输入。

本轮已收尾：stock 正对照、失败诊断和手动恢复均通过，完整 VM 未通过。
前文“当前状态”及“尚未核验”均为各阶段的历史快照，以本节收尾状态为准。
后续先独立离线验证按运行时 mask 分桶的完整队列检查器，包括首尾、边界与损坏拒绝；
通过后再设计新 marker、新输入和新一轮 stock/候选，不放宽本镜像 guard 或重发 MB2。

## 后续独立动态队列离线验收已完成

[动态队列专题](aries-xnu-vm-page-queue.md)记录 Python 检查器、主机显式干预和完整验证边界。
10 组合成 geometry 的原代码 A/B 完整快照通过；主机在 A 点独立验收后跳过旧两桶观察器，
重建 MOVW 并执行原路径，在 B 点 8003EDF2 停止，不生成 MB2 完成 cookie 或屏幕报告。
原指令确认 refill=4×桶数；本次固定六页消耗且未触发 reserve 限制，64 桶 B 点为
6752 free／250 held／6 used，旧“末八页”假设同样不能延用。
331 项单测、10 组／590 项检查及 788 个复制快照损坏拒绝全部通过，
既有 AI1 20 组／509 项、MB1 65 组／1702 项、MB2 65 组／1989 项全量回归通过。
本步未实现或验收设备 A32 替换观察器，未访问设备、改镜像、重建输入或重发 MB2。
累计仍约 71 次，无新 boot ID 或恢复测量，真机完整 VM 未通过的结论保持。
下一步独立验收动态 A32 实现的有界读写、运行时计数、全部队列和失败保存，再设计新候选。
