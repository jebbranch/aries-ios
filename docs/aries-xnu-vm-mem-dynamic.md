# MB3：运行时分桶页队列的设备端动态检查器

## 目的与边界

[MB2 真机判读](aries-xnu-vm-mem-diagnostic.md#真机照片判读)已把首次队列拒绝定位到
“运行时 64 桶，旧检查器固定两桶”的前提不符；[动态队列离线研究](aries-xnu-vm-page-queue.md)
又证明固定两桶不止错在首链接，B 点“末八页、2 held、6 used”同样依赖桶数。
本步据此实现并冻结新的 MB3 候选：在设备端按运行时 geometry 重建并验收全部 free 队列、
全部描述符状态与计数，同时为每个可达比较点保存原始 CMP 操作数，保持原失败终止与报告门。

MB3 仍是受限 CPU0、IRQ 屏蔽的 `vm_mem_bootstrap` 研究候选，不进入 `cs_init`、`vm_mem_init`、
调度、真实 IRQ、驱动或用户态。所有设备行为均由同版本 14G61 原指令、独立 Python 队列模型、
真实汇编的 Unicorn 控制器测试和最终镜像联合重放验收；**尚未上机**，不能把离线通过当作真机通过。
本步没有设备命令、新 boot ID 或 RAM boot；累计仍约 71 次，最近恢复仍为此前已核验的 MB2 手动重启
`87d25946-a136-4e92-b0c4-a6e0819fcd04`，不是本步新测量。

## 相对 MB2 的变化

- 输入标记 `aries.xnu_mem=mb3`，独立候选镜像与新 64 字节一次性输入；新标题
  `MB3 DYNAMIC QUEUE CHECK`，42 个字段、43 行（在原有 41 个字段后追加 `BATCH`）。
- 运行时 geometry：保留首次队列检查前对原 `804351AC`、`80436098`、`804351B0` 的三次只读采样，
  写入 `GEOMETRY/MASK/REFILL` 与 `SNAP DONE=33504D53`；`COLORS=min(GEOMETRY 或默认32,128)`，
  要求 `COLORS` 为 1..128 的二次幂、`MASK=COLORS-1`、`REFILL=4×COLORS`。
- 批量 `BATCH=max(8, 4×COLORS)`（`COLORS=1` 为 8，其余等于 REFILL），记录在新增字段 `BATCH`。
  在本次固定六页消耗、未触发 free/reserve 上限的路径中：
  A 点期望 `(free,held,used)=(7008,0,0)`；B 点期望 `(7008-BATCH, BATCH-6, 6)`。
  这不是分配器所有场景的通用公式。
- A 点保持 `FREE A=1B60 / WIRE A=14A0 / LINKS A=1B60`；B 点 `FREE B=LINKS B=7008-BATCH`、
  `WIRE B=14A6`、`HELD=BATCH-6`、`USED=6`。`0x804351A4` 与 `VM+0x10` 仍为总页数 7008。
- 错误码 42..78 的原前提检查保持；MB1/MB2 的固定两桶 79/80 语义在 MB3 被动态检查替代，
  81/82/65 不再出现在 MB3 成功路径。新增 84..89（见下）。成功 `COMMIT` 仍为 `31424D56`，
  判读必须结合 MB3 标题、输入标记、镜像 SHA、`SNAP DONE` 与零失败元组。
- 代码布局：`mb_terminal` 删除固定“末八项”循环，报告页后续函数随之前移；
  MB3 的三个 `mrc p15` 读取位于 `813F88FC/813F8900/813F8934`；终态提交写位于 `813F88D0`。
  动态检查器主体放在计时器页原有空洞 `813F6000+0x680..0xBCB`，不新增可执行页或内存映射；
  报告页 `mb_snapshot` 完成原表/PTE 前提后跳转到固定入口 `813F6680`。

## 布局与有界访问

STATE 仍为 `813FB400`，从 164 字节扩为 168 字节（42 字，`[813FB400,813FB4A8)`）；初始化清零全部 42 字，
不触碰 ADT 输入、INIT 状态、行缓冲或 canary。新增字段只在末尾追加：

| 字段 | STATE 偏移 | 来源或判读 |
|---|---|---|
| GEOMETRY / MASK / REFILL | 7C / 80 / 84 | 首次 STAGE=3 前对三个原 globals 的唯一采样 |
| SNAP DONE | 88 | 三项保存完成后写 `33504D53` |
| FAIL PC | 8C | 失败 CMP 指令地址（计时器页内固定常量） |
| FAIL VA | 90 | 被比较地址；寄存器/计数比较为 0 |
| ACTUAL / EXPECT | 94 / 98 | 失败 CMP 的两个原始操作数；不重读失败内存 |
| FAIL SLOT | 9C | 与 BAD SLOT 相同；描述符检查为一基下标，计数为 1/2/3，其余为 0 |
| FAIL DONE | A0 | 五项保存完成后写 `33444D56` |
| BATCH | A4 | 运行时 `max(8,4×COLORS)` |

私有暂存位于同一 RW/XN 数据页尾部，初始化不预填，只被检查器按当前 COLORS 清零与读写：
`813FB800` LAST[128]（每桶最后下标+1，0 为空）、`813FBA00` FIRST[128]、
`813FBC00` WORK（期望/实际计数、BATCH、COLORS、MASK、阶段）。

设备端检查器（`shim/aries_xnu_board_timer.S` 中 `XNU_VM_MEM_DYN` 段，真实入口 `813F6680`）
只做以下**有界**数据访问，绝不把捕获的链接或 payload 值当地址：

- 读：STATE 42 字；暂存区 `813FB800..813FBC28`；完整 7,008×40 字节描述符数组
  `C0016000..C005A6FF`；当前 COLORS 个活动队列头 `80435A74..80435A74+8×COLORS`；
  计时器页内 7 对 `(offset,expected)` 固定字表 `813F6E80..813F6EB8`。
- 写：仅 STATE 的 `74/A4`（A 点；B 点另写只读结果字段 `54/58`）与 WORK/LAST/FIRST 暂存区。
  不写描述符、队列头、页表、向量、代码或其他 RAM，不新增 CP15/GIC/计时器/MMIO 操作。
- 每个数组范围、桶数、下标和地址算术均由当前 runtime COLORS/MASK/固定常量推导；没有观测指针参与寻址。

## 检查算法

每次快照（A 点 `8003D93E` 之前、B 点 `8003EDF2` 之后）：

1. 校验 `GEOMETRY/MASK/REFILL` 合约并推导 COLORS/BATCH/阶段期望计数；
2. 清零 LAST/FIRST 的当前 COLORS 项；
3. 按描述符下标 0..7007 单遍扫描：
   - 状态字 `+28` 只允许 FREE=`00030000`、HELD=`00040000`、USED=`00010001`；
     依次比较 FREE、HELD，最后比较 USED，其他值报 86；同时累计 free/held，used 由总数相减；
   - FREE 项依次比较固定字表：`+8=0,+12=0,+16=FFFFFFFF,+20=FFFFFFFF,+24=0,+32=0,+36=1`（+28 已由状态比较确认），
     不符报 85；HELD/USED 的其他字段不验收，分配来源不在此 API 验收；
   - 由 `color=(854A0+index)&MASK` 选桶；用 LAST[color] 取同桶前一个 FREE 下标：
     首项校验 `node.word0==head`（报 79），非首项先校验前驱 `word1==当前节点地址`（报 80），
     再校验 `node.word0==前驱地址`（报 79）；所有比较值只作标量，不跟随；
     FIRST/LAST 记录当前桶首/尾下标；
4. 全数组扫描后先校验计数（free/held/used，对期望不符分别报 87，FAIL SLOT=1/2/3）；
5. 对每个活动桶 k=0..COLORS-1 收尾：
   - 末节点 `word1==head`（报 80，FAIL SLOT=末节点下标+1）；
   - `head.word0==末节点地址`（报 88，FAIL SLOT=0）；
   - `head.word1==首节点地址`（报 89，FAIL SLOT=0）；
   - 空桶分支要求 `head.word0==head.word1==head`（报 88/89）；本次固定计数下 free≥6496>128 个桶，
     每个桶必非空，故空桶分支与“used 计数单独不符”（free/held 正确时 used 必为 6）在该路径不可达，
     仅作为防御性代码保留，不声称已被设备路径覆盖；
6. 全通过后清零 BAD SLOT；B 快照把实际 HELD/USED 写入报告字段并返回 checked free 数给 LINKS B。
   任何失败均不清零 BAD SLOT、不写 COMMIT，直接进入原错误报告门；报告门仍先复查表/显示/向量映射。

## 失败保存

每个可达比较点有独立桩：`load32 FAIL_PC literal`、装入错误码、跳到共享捕获。
捕获只做寄存器与 STATE 写入：保存 `FAIL PC/VA/ACTUAL/EXPECT`，从 `STATE+74` 取 `FAIL SLOT`，
`dsb` 后写 `FAIL DONE`，再写 `ERROR`、清 `COMMIT`，跳到固定错误报告门 `813F8F00`。
不重新读取失败地址，不把 ACTUAL/EXPECT 当指针，不改变原比较之后的终止行为。

| 错误 | 可达位置（计时器页） | VA / ACTUAL / EXPECT 约定 | FAIL SLOT |
|---|---|---|---|
| 84 | `813F6708` 残差 / `813F671C` MASK / `813F6734` REFILL | 残差：VA=STATE+7C，ACTUAL=COLORS&(COLORS-1)≠0，EXPECT=0；MASK/REFILL：VA=STATE+80/84，ACTUAL=报告原值，EXPECT=COLORS-1/4×COLORS；BATCH=0 | 0 |
| 85 | `813F683C` | VA=描述符+表内偏移，ACTUAL=该字，EXPECT=固定表的对应值 | 描述符下标+1 |
| 86 | `813F6808` | VA=描述符+28，ACTUAL=非法状态，EXPECT=`00010001` | 描述符下标+1 |
| 87 | `813F694C/6968/6984` | VA=0，ACTUAL=实际计数，EXPECT=对应期望计数（free/held/used） | 1/2/3 |
| 79 | `813F6888` 首节点 / `813F68D8` 非首节点 | VA=节点 word0 地址；EXPECT=head 或前驱节点地址；ACTUAL=节点 word0 | 当前描述符下标+1 |
| 80 | `813F68BC` 前驱后继 / `813F6A14` 末节点后继 | 前者 VA=前驱+4，ACTUAL=前驱 word1，EXPECT=当前节点地址，SLOT=前驱下标+1；后者 VA=末节点+4，ACTUAL=末节点 word1，EXPECT=head，SLOT=末节点下标+1 | 同左 |
| 88 / 89 | `813F6A50/6AD0` 与 `813F6A78/6AFC`（另有不可达空桶 `69D0/69E0`） | VA=head 或 head+4；ACTUAL=该头字；EXPECT=末/首节点地址（均须对齐且颜色匹配） | 0 |

`FAIL PC` 是可执行 CMP 的真实地址（测试逐点用反汇编确认 `cmp r0,r1`），不是源码标签或估算值。

## 报告与冻结判据

报告标题 `MB3 DYNAMIC QUEUE CHECK`，43 行（标题+42 字段），单行 ≤31 字符，832 行清屏内正好容纳
（最后一行像素到 829）。原高向量绘图器、832 行清屏和下方未绘制区域保持；字体沿用 MB2 已加入的
字母集合（本报告不需要新字形）。判读分两种互斥结果：

1. **完整动态 VM 路径通过**：`ERROR=0`、`STAGE=6`、`COMMIT=31424D56`、
   `SNAP DONE=33504D53`、六个失败字段全零；`GEOMETRY` 按默认值/上限推出合法 COLORS，
   `MASK=COLORS-1`、`REFILL=4×COLORS`、`BATCH=max(8,4×COLORS)`；`FREE A=LINKS A=1B60`、
   `WIRE A=14A0`、`FREE B=LINKS B=7008-BATCH`、`WIRE B=14A6`、`HELD=BATCH-6`、`USED=6`；
   其余原 23 个固定/关系字段（SP 差 C0、SVC/IRQ mask、91 次返回/PTE、PMAP/PAGER 等）全部符合。
2. **失败捕获完成**：仅当 `ERROR∈{79,80,84..89}`、`STAGE∈{3,5}`、`COMMIT=0`、
   `SNAP DONE=33504D53`、`FAIL DONE=33444D56`、`BAD SLOT=FAIL SLOT`，且失败元组满足上表
   与对应阶段前提时才验收诊断；`ACTUAL≠EXPECT`。84 只应出现在 STAGE=3 且 BATCH=0；
   其余错误要求合约合法且 B 点的 FREE B 与 BATCH 一致。失败诊断通过与完整 VM 功能通过分开记录。
   非 84 的 42..78 前提失败不属于动态捕获，不能套用此判据。

判据已在实现中冻结；真机上机前不得根据照片再改判据或放宽方向。缺行、乱码、旧图残留或字段不全
不能补猜。成功后是否达到 `8003EDF2`/完整队列自洽需结合判据与照片；本候选不会越过该端点。

## 离线验收与本轮冻结

实现基线为 `3cc9abd`（上一步动态队列离线研究）。本轮新增 `tools/vm_mem_dynamic.py`（MB3 契约、
变体与模板）、`shim/aries_xnu_board_timer.S` 的 `XNU_VM_MEM_DYN` 动态检查器与捕获桩、
`shim/aries_xnu_vm_mem.S` 的动态接入分支、报告渲染器 43 行分支与字库条件，以及构建器和审计脚本的
`--vm-mem-dynamic` 路径。未改变 MB1/MB2 编译字节：旧整像 `--verify` 逐字节重建通过，
SHA 仍为 `81d0b7647e80a7023737e989980a3008efe56f5ecacf29148a30296d2ae34450`（MB1）与
`04f04f2dd5f440bbb2019c1af3462ecade284faf3e019e2f725026b6deec87ad`（MB2）。

本轮独立候选：

| 项目 | SHA-256 |
|---|---|
| `out/boot-probe/aries-xnu-mem-mb3.img`（27,887,616 字节） | `f6f1561d3e9b0d51e058f9422eb7d839d8fe92b8733164c9520c0378980f52d5` |
| 同轮原厂对照源 `installed-android-boot.img` | `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff` |
| 原 kernelcache（固定源） | `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46` |
| 计时器页（含动态检查器） | `1d717af734acfafa2e56677a19122ec1737cd0074e84750b287ac13e963bc189` |
| arm_init 控制页 | `61e7a7f548ae78ec45f651313f112c6aeb6d4eb34d83755c56d3a59ddfa8e90e` |
| 合并报告/VM 页 | `58b64fc9353ac2c8987008fbdb756d05279945ee74ab8fd2feded4d95c5ad263` |
| 模板页 | `9a9a13128612818ea668fc22601ae36c464c41f01b46a92f97681909d7bbc754` |

- **构建与产物**：`tools/build_arm_init_probe.py --vm-mem-dynamic` 的 28 项检查全部通过，
  含同输入逐字节复建、原 stock kernel/ramdisk/padding、九个 hook、原调用体、一次性 64 字节输入、
  共享高向量/lowGlo 保留、42 字段模板与 43 行渲染检查。镜像为 Android v0、页长 2048、
  base `80200000`、kernel `80208000`、ramdisk `82200000`、tags `80200100`；
  仅追加输入标记 `aries.xnu_mem=mb3`。`aries_bootimg.py inspect` 与
  `audit_arm_kernelcache.py` 通过。
- **全量单测**：345 项通过（175.651 秒；含新增 MB3 合约 7、控制器 4、审计模型 3 项），
  AI1/MB1/MB2 与页队列研究全部回归通过；MB1/MB2 旧候选逐字节复建通过。
- **控制器测试（真实汇编、独立固件）**：直接执行计时器页 `813F6680` 入口，覆盖 10 种合法
  geometry 的 A/B 共 20 次快照、2 组稀疏 free/held/used 状态以及全部 17 条损坏规格。
  观测确认：数据读只落在 STATE(42 字)、暂存区、描述符数组、活动桶头和 7 对固定字表；
  数据写只落在 STATE 与暂存区；成功时 STATE 写入偏移集合恰为 `{74,A4}`（A）或
  `{54,58,74,A4}`（B）；描述符数组与队列头逐字节不变；失败时 `FAIL PC` 反汇编为 `cmp r0,r1`，
  五个操作数与自由/计数模型一致，且不写失败内存、不做越界指针访问；几何采样器只读三个
  globals 并写 `7C/80/84/88`。
- **整像联合重放**：27 组、1,363 项检查全部通过。10 组合法 geometry 为原始默认 2 桶及合成
  `0/1/4/8/16/32/64/128/256`；每组都通过两次独立 `check_snapshot`、状态/计数/字表/链接/哨兵、
  报告字段与实时快照一致、43 行逐像素渲染和 832 行清屏。17 组损坏注入覆盖 84（残差/mask/refill）、
  85（A/B 固定字）、86（A/B 非法状态）、87（A free 与 B held）、79（首节点/后继）、
  80（前驱后继/末节点）、88/89（A/B head0/head1），全部返回预期错误码、阶段、CMP PC 与原始
  操作数，进入原错误报告门并绘制失败报告，均未续行到 `8003EDF2`/`cs_init`。
- **汇编与静态检查**：四个修改汇编单元（`aries_xnu_vm_mem.S`、`aries_xnu_board_timer.S`、
  `aries_xnu_arm_init_report.S`、`aries_xnu_arm_init.S`）以 MB3 宏汇编后无 `R_ARM_*` 重定位；
  Python `py_compile`、shell `bash -n`、Krait ARMv7 C 交叉编译、kernelcache 审计与镜像 inspect 均通过。
  本地证据位于 `out/boot-probe/mb3/` 的 `tests.log`、`host-regression.{json,log}`、
  `build-verify.log`、`inspect.json`、`kernelcache-audit.json`、`preflight.log`、
  汇编 `.o/.dis` 与 `connection-blocked.json`；不提交固件、镜像或输入。


## 验证与复现

在已安装 `requirements-ci.txt` 的 Python 环境中运行（本步使用已有
`/tmp/aries-timer-test-venv/bin/python`）：

```bash
python3 tools/build_arm_init_probe.py out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  --screen-profile out/display-research/aboot-command-profile.json \
  --vm-mem-dynamic -o out/boot-probe/aries-xnu-mem-mb3.img

python3 tools/build_arm_init_probe.py out/boot-probe/installed-android-boot.img \
  firmware/extracted/kernelcache.iphone5.macho \
  --screen-profile out/display-research/aboot-command-profile.json \
  --vm-mem-dynamic --verify out/boot-probe/aries-xnu-mem-mb3.img

python3 tools/audit_xnu_arm_init.py out/boot-probe/aries-xnu-mem-mb3.img \
  --vm-mem-dynamic --output out/boot-probe/mb3/host-regression.json
```

新建命令拒绝覆盖既有轮次；复核使用 `--verify`，不生成新输入。完整变异重放包含 10 组
合法 geometry（原始默认 2 桶 + 合成 0/1/4/8/16/32/64/128/256）与 17 组损坏注入；
恶意/损坏变体校验失败元组、无续行与原错误报告绘制。控制器测试直接执行真实汇编的
计时器页检查器，覆盖全部支持 geometry 的 A/B 快照、稀疏 free 状态、逐站失败捕获、
只读/只写地址上界与描述符零写入；其中空桶哨兵和 used 单独计数分支在固定计数下不可达，
只做防御性保留，不计入设备路径验收。

## 当前状态与下一步

离线候选 `f6f1561d3e9b0d51e058f9422eb7d839d8fe92b8733164c9520c0378980f52d5` 已冻结，
但**尚未访问设备**。本步末尾唯一设备命令为 `adb -s 433a63de devices -l`，返回空设备列表，
按身份门停手并写入 `out/boot-probe/mb3/connection-blocked.json`；未执行目标属性采样、reboot、
fastboot 查询、原厂或候选 RAM boot，未生成 dispatch intent。累计 RAM boot 仍约 71 次，
无新 boot ID；最近恢复仍为此前已核验的 MB2 用户手动重启 `87d25946-a136-4e92-b0c4-a6e0819fcd04`，
不能替代本轮恢复核验。

待目标连接并正常开机后，按既有顺序继续：重新只读核对身份与完整 Android 基线 →
同轮原厂 RAM 对照 → 仅一次 MB3 候选 RAM boot → 保存完整 43 行照片并按本节判据判读 →
用户手动重启 → 核验新 Android boot ID、身份、原内核、完整 cmdline 与 `sys.boot_completed=1`。
恢复路径先长按电源；必要时 Vol Down + Power 进 fastboot、Vol Up + Power 进 recovery，仍无响应再扣电池，
不连续盲试、不自动重发。真机报告出来前，MB3 只算离线候选，不宣称真机通过、正常滚屏或完整
`vm_mem_bootstrap` 成功；不重发 MB2 或复用其输入。
