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

## 当前状态

正在完成离线实现与验收，尚未访问设备或发送候选。累计 RAM boot 仍约 69 次。
后续设备轮次必须先核恢复路径与目标身份，完成同轮原厂 RAM 对照，然后只发送一次 MB2。
