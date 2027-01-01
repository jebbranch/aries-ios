# aries-ios 执行记录（编年史）

> **入口关系**：本文件只记「什么时候、上机/提交了什么、结果如何」（镜像 SHA-256、boot ID、累计 RAM boot 次数、手动恢复核验序列）。当前状态与下一步见 [README.md「当前状态」](../README.md#当前状态)；操作守则与结论级事实见 [AGENTS.md](../AGENTS.md)；各专题判据、证据链与未验证边界见 [README.md「目录」](../README.md#目录) 中对应 `docs/` 文档（各段末尾均有直达链接）。
>
> 本文件从原 `AGENTS.md` §5 迁出，只追加，不改写旧记录。镜像与 boot ID 只与同轮记录配对，不跨轮借用；「手动恢复」的 Android boot ID 不是候选自报。

## 2026-12-28 · RAM 载体、iOS 入口与 post-MMU

- RAM 正对照与 4 KiB A32 链式探针均通过 `fastboot boot` 启动原 Android，核验 `/proc/cmdline` 标记、Linux `3.4.113` 与 `sys.boot_completed=1`；详见 [aries-ram-probe.md](aries-ram-probe.md)。
- relocated A32/ATAG staging 探针以 RAM-only 镜像运行一次并返回 stock zImage；详见 [aries-staging-probe.md](aries-staging-probe.md)。
- 入口 v3 在 serial `433a63de` 上执行 iOS 10.3.4 A32 kernelcache 入口和初始页表写入；读取/比较高向量 PTE `0x854093c0 == 0x84004412` 后写出 `aries.xnu=pt1`，返回 Android 并达到 `sys.boot_completed=1`。入口探针细节与 v1/v2 过程见 [aries-xnu-entry-probe.md](aries-xnu-entry-probe.md)。
- post-MMU 探针 MMU v1 两轮、v2 一轮均未产生 status。修正 v2 回调物理续行后的 **MMU v3**（SHA-256 `6eb4e3679d5582af2a072618d845ff88c529ed84052562477830c05dc5161115`）在同一 serial 先过 stock 正对照，再写出 `aries.xnu=mm1`；kernel boot ID `ee9c3f08-738d-4263-8da8-a2e7c86604d9` 随后达到 `sys.boot_completed=1`。详见 [aries-xnu-mmu-probe.md](aries-xnu-mmu-probe.md)。

## 2026-12-29 · 机身显示与 XNU console v1–v4

- 获准只读复制的 4 MiB 本机 ABOOT SHA-256 为 `fe8d8bb01f7716b39706219df72603c46a0edc0da727865911ddc0448327c3b6`；Mi-Two 分支设置 `0x89100000` / 720×1280 / RGB888 / row 2160，刷新为 MDP `0x0510000c=1` 后 DSI `0x04700090=1`。独立 stock control（SHA-256 `b65d1dcb…3b20016`）的 checker 已由用户确认，boot ID `01f04119-f2ba-4357-92f2-21c64102b4b6` 随后达到 Android `sys.boot_completed=1`。详见 [aries-aboot-display.md](aries-aboot-display.md)。
- **Console v1**（SHA-256 `a9e95be04e6aa223f7f949a52764d97b3a6fe872568895c266ad156f763248f1`）：同轮 stock 对照 boot ID `81b4a892-af89-47bd-9394-5fcf2be68765`；候选显示三个阶段标签（`ARIES XNU 10` / `MMU ACTIVE` / `ARM_INIT 800D6151`），第四行未出现。ADB 未枚举，用户手动重启，随后核验 Android boot ID `fa4f6136-c95c-4320-8188-a8ec2d28fde3`；该 boot ID 属于手动恢复，不是候选自报。此轮后累计约 21 次 RAM boot。
- **Console v2**（marker `aries.xnu_console=con2`，SHA-256 `888a964916d56dc9ecb099bf2054b7f51993a9e93382941858fab0ba732f8539`）：同轮 stock boot ID `92ab0e28-344e-4ba1-a8ff-ce807dfcec56` 达 `sys.boot_completed=1` 后启动；用户确认四行显示至 guarded Thumb `arm_init` entry hook（`ARM_INIT ENTERED`），画面在 `0x800d6158` 续行之前生成。ADB 未枚举，用户手动重启恢复；累计约 23 次 RAM boot。
- **Console v3**（marker `aries.xnu_console=con3`，SHA-256 `2c2471b9fdb90af3a5c7c665452014d6579d5eacb67ace09268b2d6a3982b7eb`）：同轮 stock boot ID `b5b6faa4-8559-4e4d-aaba-82a5714064c7` 达 `sys.boot_completed=1` 后启动；第五阶段画面证明首个平台相关调用返回至 `0x800d61ae`（`ARM_INIT RESUMED`）。后续字节审计发现 v3 跳板把 pinned `movt r0,#0x2f` 错复现为 `#0x2f00`，且恢复 APSR 后执行了改写 N/Z 的 `movs r0,r0` 填充指令；第五行在它们之前，因此不证明续行。
- **Console v4**（marker `aries.xnu_console=con4`，SHA-256 `e7c74375ebdb526a5a59dca7f64f20ba3fdf8979036c9b93605b68a23ce299ad`）：在 stock boot ID `2bfd9680-5c7c-4c7c-96d3-a4f40fcd423f` 达到 `sys.boot_completed=1` 后启动；用户确认 `ARM STATE`，证明到达 `0x800d63e2` renderer，画面在 MOV replay/续行之前。用户报告此后无可见进展并手动重启；重启 Android boot ID `8258c3ff-1172-419f-89d9-75fb97e0e6e5` 达 `sys.boot_completed=1`，属于手动恢复，不是 candidate self-report。
- **Console v4 第二轮**：在 stock boot ID `3acad688-747a-4c5a-88c6-5f2f91dfa06f` 达 `sys.boot_completed=1` 后再次显示 `ARM STATE`；用户随后手动重启到 Android，boot ID `204acb7e-402a-4c63-865f-cdc5acd1d4f4` 达 `sys.boot_completed=1`。两轮均无 panic 报告，Android ID 均为手动重启结果；截至 v4 两轮累计约 29 次 RAM boot。Console v1/v2 后 Android 均由用户手动重启恢复；v3/v4 candidate self-report 均未取得。此后完成整体 ARM-init/平台初始化静态审计，不再逐调用添加屏幕停点。完整链见 [aries-xnu-console.md](aries-xnu-console.md)。

## 2026-12-30 · 异常自报 und1–und3 / exc1–exc3 与 timebase 定位

- **und1**（SHA-256 `7e4062cd0b789e232025aa796b9100e1a5bf38052fe55d87b0415b357f58fd05`）：在 stock 对照 boot ID `3764371a-43c6-4704-bf6a-47d048995500` 启动完成后经 `MSM8960` guard RAM boot。用户读到 UDF、PC `84000560`、EXC LR `84000564`、CPSR `80000193`、FSR/FAR N/A；冻结 CPSR 预期是 `800001D3`，差 `0x40`（FIQ mask），**不得事后改为完整通过**。独立复核未找到保存/格式化清 F 位或 9/D 混淆；本机 F 位写权限/控制仍未确认。此轮后累计约 31 次 RAM boot。
- **und2 / exc2 离线准备**：第二版 und2（SHA-256 `456c2271531466e6ea5e2deb5c16746fa84b7e692eb9d22331fe53602d2a9c71`）/ exc2（SHA-256 `4ecff4a0b62e4753e4ab9723250f4b5ba98dfe3de07db5c2a1ae0b48646128cb`）已过 45 项离线测试。
- **und2 上机轮**：本轮 stock 对照后，und2 通过六行真机冻结自测（PRE/CPSR 均 `80000193`、PC `84000574` / EXC LR `84000578`、FSR/FAR N/A）。用户手动恢复 Android，boot ID `462c769d-9b8d-4666-80f0-82f3fb8cd3f7` 达 `sys.boot_completed=1`，serial `433a63de`。
- **续接轮 stock**：经相同 serial/product guard 返回 OKAY，但 Android USB 暂以 `0123456789ABCDEF` 占位序列号枚举；未向占位序列号发送 shell/reboot 命令。用户拔插 USB 后恢复 `433a63de`，核验 `aries`、两种 serial、新 boot ID `49368d25-6659-484f-962f-3953d855c36e` 和 `sys.boot_completed=1`，本轮 stock 对照通过；随后 und2 经相同 serial/product guard RAM boot，Sending/Booting OKAY，用户完整确认六行符合冻结判据。用户手动恢复后的 `aries` / `433a63de`、新 boot ID `33188156-bdb6-49f8-8af5-3f7072edd472` 及启动完成已核验；这不是候选自行返回。
- **exc2 真实路径**：随后 exc2 经相同 serial/product guard RAM boot，Sending/Booting OKAY，取得真实 **PANIC**：PC `80026D80`、caller LR `800DE88B`、CPSR `800000B3`、FSR/FAR N/A。新冻结判据为 UDF PRE 与 CPSR 逐位相同、PC `84000574` / EXC LR `84000578`、FSR/FAR N/A；快照由 UDF 紧前 MRS 写 record+44。同版 BL `0x800de886` 精确对应 LR，指向 `0x800de7d0` helper 的 invalid timebase constant 分支；这证明 v4 hook 已续行并执行 `0x800d6420` 调用，实际分子/分母当时未捕获。用户手动恢复后已核验 `aries` / `433a63de`、新 boot ID `a21d112b-a9aa-4830-9864-7e2f7da824bb` 及 `sys.boot_completed=1`；累计约 34 次 RAM boot，真实路径 exc1 未启动。独立 reporter 的紧急栈/可写状态位于已知 framebuffer 尾页，显示 VA `90000000` 避开初始 identity 清理；无自然异常的 HANG 尚无独立 watchdog。
- **und3 / exc3 离线准备与冻结判据**：`--exception-registers` 增加原始 R0/R1/R2，不解引用寄存器值；und3 SHA-256 `60e48bd61e98738a07b70d87367224c2c10038d446150480df130948beeb836e`，exc3 SHA-256 `f555fbad411a785c6a0e5430defb16d927735637e440f45adf1b54a38a4ff23f`。60 项离线测试通过、无 skip，候选复建字节相同。冻结 und3 为九行：PRE=CPSR 逐位一致、PC `8400058C`、EXC LR `84000590`、FSR/FAR N/A、R0 `01234567` / R1 `89ABCDEF` / R2 `13579BDF`。exc3 loader 与 exc2 相同、无故意 UDF，变化仅在报告页，输入和 timebase guard 不变。
- **und3 / exc3 上机轮**：已核验 `aries` / 两种 serial `433a63de`、stock 新 boot ID `39bb36fb-c322-49c8-b330-809ed5f3113b`、`sys.boot_completed=1` 和原内核版本。随后 und3 经相同 serial/product guard RAM boot，Sending/Booting OKAY；用户九行完整抄录全部符合冻结判据（PRE/CPSR 均 `80000193`，其余含三组寄存器值均匹配），und3 自测通过；此时累计约 36 次 RAM boot。用户手动恢复后的 `aries` / `433a63de`、新 boot ID `c7626d1c-b6e1-4af8-9ddc-a4d8cf090ee1` 与启动完成均已核验（不是候选自行返回）。随后 exc3 经相同 guard RAM boot，Sending/Booting OKAY，实际完整九行为 PANIC / PC `80026D80` / LR `800DE88B` / CPSR `800000B3` / FSR、FAR N/A / R0 `80399293` / R1 `00000000` / R2 `00000001`。同版 BL、fmt 与参数布局均对应，故本轮真实分子/分母为 `0/1`；用户手动恢复后 `aries` / 两种 serial `433a63de`、新 boot ID `e295ebe6-6757-4b48-bb43-bbc0a70c6472` 和启动完成已核验，不是候选自行返回。累计约 **37 次 RAM boot**；异常候选已发起 5 次。详见 [aries-xnu-exception.md](aries-xnu-exception.md)；timebase 频率契约见 [aries-xnu-timebase.md](aries-xnu-timebase.md)，同机 timer/ABOOT 交接审计见 [aries-timer-handoff.md](aries-timer-handoff.md)。
- **启动输入与后续 panic 离线审计**：固定源零 DeviceTree 模型中 `PE_init_platform` 返回且 `initialized=1`，但 timebase 分子仍零；随后 `0/1` 精确复现 `_panic` 与 caller LR `800DE88B`。该离线模型原先不是实测；后续 exc3 已独立显示对应真实 R1/R2=`0/1`，不能倒填成 exc2 当时已显示的字段。`arm_init` bounded CFG 列出六处直接 panic 条件，不进入 callees、不排除完整启动失败；IT 条件续行、间接 PC 写入和范围边界均有测试。详见 [aries-xnu-boot-inputs.md](aries-xnu-boot-inputs.md)。

- **续接后的 clock 契约审计基线**：固定 kernelcache 的五种合成 ADT 场景与六组 timebase 算术重放通过，69 项离线测试全部通过；普通 Python 工具语法、shell 语法及 ARMv7/Krait 交叉编译通过。完整树的合成 `6750000/1` 能令 helper 返回，但原版微秒除数截为 `6`；缺项时的 `24000000` 是软件 fallback，不是 Aries 实测。固定 ABOOT 在 kernel handoff 前关闭/清理 DGT；已保存的 Android `gp_timer` 读数属于 Android 初始化后状态。保留尚未接入 builder 的 `XNU_GENERIC_TIMER_PROBE` 汇编草稿作为后续代码基线，该标志默认关闭，尚无新候选或硬件结论；下一步补齐只读 CNTFRQ/CNTPCT 诊断、屏幕判据及有界仿真。审计摘要 `out/boot-probe/clock-contract-resume-audit.json`，测试日志 `out/boot-probe/resume-baseline-tests.log`；本步未访问设备，累计仍约 **37 次 RAM boot**。详见 [aries-xnu-timebase.md](aries-xnu-timebase.md)、[aries-timer-handoff.md](aries-timer-handoff.md)。
- **cnt1 离线候选与上机前冻结**：新增独立 `--generic-timer-probe`，marker 完整字符串 `aries.xnu_timer=cnt1`，镜像 SHA-256 `987ea91060a344670d691056ff421f34402d1730081955bb3c56a67a2d3d6feb`。三读 PC `84000364/8400037C/840003A4`，主动完成 UDF PC/LR `840003C0/840003C4`；PRE=CPSR 逐位相同，完成时原始 R0 为 CNTFRQ、R2:R1 为模 2^64 样本差；读失败按精确 PC 区分。77 项测试全过、无 skip，真实有界循环及合成故障报告、产物复建/保留/inspect、交叉编译、语法/反汇编和 kernelcache/输入审计通过；旧候选逐字节不变。用户确认可观察屏幕，计划先运行独立 stock 对照再运行 cnt1；截至本条未访问设备、没有新 boot ID，累计仍约 **37 次 RAM boot**。冻结判据与命令见 [aries-xnu-timebase.md](aries-xnu-timebase.md)。

- **cnt1 同轮 stock 已发起、USB 身份待恢复**：上机前核验仍为 `aries/MI 2S`、两种 serial `433a63de`、boot ID `e295ebe6-6757-4b48-bb43-bbc0a70c6472`、启动完成和原 kernel/cmdline；product=`MSM8960` guard 后发送上述固定 SHA 的 stock，Sending/Booting OKAY，累计约 **38 次 RAM boot**。Android USB 暂枚举为占位 serial `0123456789ABCDEF`，未向该 serial 发送 shell/reboot 等命令；尚未取得目标 serial 下新 boot ID 和启动完成，不能判定 stock 正对照通过。已请用户确认 Android 并拔插 USB，cnt1 未发起、不重发镜像。日志 `out/boot-probe/cnt1-round-stock-fastboot.log`、`cnt1-round-stock-dispatch.json`。

- **cnt1 本轮 stock 正对照通过**：用户确认 Android 并重新拔插 USB 后，仅以 `adb -s 433a63de` 核验 `aries/MI 2S`、两种 serial `433a63de`、新 boot ID `c8212ba2-2c94-413e-8730-7805cfb48007`、`sys.boot_completed=1`，kernel 与完整 cmdline 均与上机前相同。本轮 stock gate 完成；此前占位枚举未被当作身份核验，也未重发 stock。记录 `out/boot-probe/cnt1-round-stock-android.json`；累计仍约 **38 次 RAM boot**，下一步按已冻结判据运行一次 cnt1。

- **cnt1 已 RAM boot，九行实测待确认**：本轮 stock gate 完成后，再核验 `aries`、两种 serial `433a63de`、boot ID `c8212ba2-2c94-413e-8730-7805cfb48007` 和 `sys.boot_completed=1`；cnt1 SHA、marker、唯一 UDF 及实际 prefix 地址报告均与冻结值一致。经 product=`MSM8960` guard 仅发送一次 `fastboot -s 433a63de boot out/boot-probe/aries-xnu-timer-cnt1.img`，Sending/Booting OKAY。累计约 **39 次 RAM boot**。当前只确认 ABOOT 接受，等待用户九行抄录，不判定计数器读取成功/失败、不自动重启或重发。记录 `out/boot-probe/cnt1-round-candidate-fastboot.log`、`cnt1-round-candidate-dispatch.json`；屏幕结论与手动恢复另记。

- **cnt1 九行完成判据通过，未观测计数变化**：用户完整九行 `UDF PRE=60000193 / PC=840003C0 / EXC LR=840003C4 / CPSR=60000193 / FSR,FAR=N/A / R0=FF75AD8F / R1=00000000 / R2=00000000`，全部符合预先冻结的主动完成判据。三条读取指令到达报告点，CNTFRQ 原始值为 `FF75AD8F`，两次 CNTPCT 模差为零；未证明可用时钟、Hz 或计数永久停机。已保存 `out/boot-probe/cnt1-round-observation.json`，未重发候选。用户正在长按电源手动恢复 Android，身份/新 boot ID/启动完成待核验；累计仍约 **39 次 RAM boot**。详见 [aries-xnu-timebase.md](aries-xnu-timebase.md)。

- **cnt1 手动恢复核验与推进方式调整**：用户长按电源恢复后，目标 `aries/MI 2S`、两种 serial `433a63de`、新 boot ID `3fa96138-2659-4242-b944-de40ca4a9904`、`sys.boot_completed=1` 及原 kernel/cmdline 均核验通过，记录 `out/boot-probe/cnt1-round-recovery-android.json`。不是候选自行返回，未增加 RAM boot，累计约 **39 次**。独立实际镜像/报告器复核未发现 R0 污染或差值清零。用户指出轮次过碎；77 项自动测试实际约 3.5 秒，后续减少低信息量打点轮，下一目标提升为离线收敛最小 MSM clock provider 后进行有界功能验证，必要原始状态与终止报告集中输出；保留现有设备红线及开机前验证要求。


## 2026-12-30 · dgt1 最小 DGT clock provider

- **完整功能候选已实现，尚未上机**：唯一 marker `aries.xnu_timer=dgt1`，镜像 SHA-256 `8d3df2806ab07a1513928881c6c0e7c2c2facc5beeafcda31fe0d991f9b621e3`，27,858,944 bytes。固定 stock SHA-256 `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff` 与源 kernelcache SHA-256 `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`。一次候选合并 DGT local 配置/global COUNT、raw32→u64→逻辑 tick×4、CPUData clockread、原 `mach_absolute_time`、原 timebase helper 返回及微秒消费者逆算，集中报告 21 行，在 parser 与中断依赖前终止。冻结实现和成功/错误判据见 [aries-xnu-dgt-provider.md](aries-xnu-dgt-provider.md)。
- **产物与静态验证**：独立复建逐字节一致；inspect 的 v0/page/地址/ID/padding 正确，stock kernel、section padding、ramdisk 与原 cmdline 保留；Python/shell 语法、ARMv7/Krait 交叉编译、provider 汇编/反汇编与无 relocation、三项固定固件审计通过，独立审阅无代码阻塞项。证据 `out/boot-probe/dgt1-final-artifact-verification.json` 及 `dgt1-*-audit.json`。最终指令测试与真实固件调用链验收另记于下，不将此前旧镜像重放借作最终结果。
- **设备边界**：本条尚未访问设备，累计仍约 39 次 RAM boot，没有本轮新 boot ID。用户已确认现在方便观察，后续在本地验收与判据提交后执行独立 stock 对照和一次 dgt1；恢复仍长按电源，必要时 Vol Down + Power。cnt1 的最近恢复 ID 不充当本轮 stock 或候选结果。

- **最终离线验收通过**：96 项测试（DGT 19 项）/5.540 秒全过、无 skip；最终镜像真实固件调用链重放普通/回绕两例到达 `DGT1=0/STATE=6/READS=3`，逆算余数分别 26/4 ticks，无 CNTPCT fallback。JSON 精确绑定本条最终镜像 SHA，原 helper/dispatch/microtime 代码区域与固定源逐字节一致，未沿用旧镜像重放。日志 `out/boot-probe/dgt1-final-tests.log`、`dgt1-provider-firmware-integration.json`。判据和实现提交后才进入本轮设备操作。

- **dgt1 同轮 stock 已发起**：`dc757c5` 提交完整候选与冻结判据后，核验目标 `aries/MI 2S`、两种 serial `433a63de`、boot ID `3fa96138-2659-4242-b944-de40ca4a9904`、启动完成及原 kernel/cmdline。wrapper product=`MSM8960` 后，仅 RAM boot 一次已知 stock（上述固定 SHA），Sending/Booting OKAY；累计约 **40 次 RAM boot**。尚待新 boot ID / Android 启动完成核验，不以 OKAY 判定 stock 对照通过，dgt1 尚未发起。证据 `out/boot-probe/dgt1-round-initial-android.json`、`dgt1-round-stock-fastboot.log`、`dgt1-round-stock-dispatch.json`。

- **dgt1 同轮 stock 对照通过**：上述一次 stock 启动后，绑定 serial 核验 `aries`、两种 serial `433a63de`、新 boot ID `7184f6c1-fa06-49d3-8578-bc5e56029206`、`sys.boot_completed=1`，kernel 与完整 cmdline 均和本轮初始状态相同。证据 `out/boot-probe/dgt1-round-stock-android.json`；累计仍约 40 次 RAM boot。dgt1 尚未发起。

- **dgt1 已 RAM boot，屏幕报告待确认**：再次核验 stock 的同一 boot ID、身份与启动完成，复核最终 SHA `8d3df2806ab07a1513928881c6c0e7c2c2facc5beeafcda31fe0d991f9b621e3`、完整 marker `aries.xnu_timer=dgt1` 及绑定最终 SHA 的固件重放；wrapper product=`MSM8960` 后，仅执行一次 `fastboot -s 433a63de boot out/boot-probe/aries-xnu-clock-dgt1.img`，Sending/Booting OKAY。累计约 **41 次 RAM boot**。目前仅确认 ABOOT 接受，等待实际 21 行/异常/停点画面，不判定 timer/helper 通过，不自动重发或重启。证据 `out/boot-probe/dgt1-round-candidate-fastboot.log`、`dgt1-round-candidate-dispatch.json`；没有本轮候选自报或恢复 boot ID。


- **dgt1 真机功能闭环通过**：用户完整照片 21 行为 `DGT1=00000000 / STATE=00000006 / STATUS=00000001 / ENABLE=00000001 / DIV=00000003 / RAW A=00000017 / RAW B=000003E4 / RAW LA=0000001C / RAW LB=000003E9 / TICK AL=00000038 / AH=00000000 / BL=00000F6C / BH=00000000 / SEC D=019BFCC0 / USEC D=0000001B / NS N=000003E8 / NS D=0000001B / TIME S=00000000 / TIME US=00000097 / RETURN=800D6424 / READS=00000003`。全部满足上机前冻结判据；STATUS bit2=0，raw 差 973、tick 差 3892=973×4，微秒值为十进制 151。确认受限 DGT 配置/计数/CPUData/u64 单位、原 helper 真实返回与微秒消费者闭环；第三样本逆算由 STATE6/error0 证明内部通过，原始第三样本未显示。候选 SHA 与上述本轮 dispatch 不变。照片本地 `out/boot-probe/dgt1-round-screen.png` SHA-256 `c77fda50cb0a26da030175a359d2457b21d12de0a795b88246553ef5cc6b7300`，转录/算术核对 `dgt1-round-observation.json`。独立频率、长期单调性、FIQ/中断/decrementer、SMP/睡眠及完整 arm_init 仍未验证。详见 [dgt1 专题](aries-xnu-dgt-provider.md)。
- **dgt1 用户手动恢复已核验**：用户告知设备正在重启后，root 仅以绑定 serial 的普通只读 ADB 核验 `aries/MI 2S`、两种 serial `433a63de`、新 boot ID `c89e7a21-af41-47c2-af29-3b7aeca73e32`、`sys.boot_completed=1`、原内核 `3.4.113-perf-gd0a163f` 及完整原 cmdline。证据 `out/boot-probe/dgt1-round-recovery-android.json`；这是用户手动恢复，不是候选自行返回。未重发镜像、未提权、无分区写命令，累计仍约 **41 次 RAM boot**。

## vm1 · 原参数解析与早期 VM 初始化候选

- 用户授权连续 RAM-only 推进、可直接启动并拍摄屏幕，涉及 userland 写入前再确认；仍保留本地提交，不推送。设备红线不变。
- 候选 marker `aries.xnu_vm=vm1`，SHA-256 `28187ca17a2ae21929e1f7c9c201c0417f2fe2a909f6a2618142ece27b07a70b`，27,863,040 字节。透明续行 dgt helper 验收与原空输入 parser，预建并保留双追加页 ROX，到 `800D8710` 集中检查实际页表、映射、内存和 clockread；此点早于后续 timer enable。实现与冻结 21 行判据见 [vm1 专题](aries-xnu-vm-bootstrap.md)。
- 上机前全量 103 项测试无 skip 通过；语法、交叉编译、无 relocation/反汇编与固定固件审计通过。15 项产物保留/ID/padding/确定性检查全过，旧 dgt1 模式复建逐字节不变。
- 最终 SHA 原路径主机重放 372,433 条指令，到报告入口 `813F5A00`，`VM1=0/STATE=8`、两页 PTE=`853F4612/853F5612`、AVAIL=`85445000`，其余字段全符；原 `7FC0` 将高向量 PTE 保护为 `84004612`。双页无运行时写入，精确五次 DGT 写与两次既有显示刷新，未触达禁止 timer/平台入口。主机 CP14/15、PAR、IT workaround 和 MMU/cache 限制均记于专题与审计输出，不当作硬件通过。
- **本条为准备记录，尚无 vm1 设备操作或真机结论，累计仍约 41 次 RAM boot。** 最后已核验 Android boot ID 仍属于上一 dgt1 轮，不借作本轮 stock gate。
- **vm1 同轮 stock 已 dispatch，身份 gate 待拔插 USB**：实现与判据本地提交 `c0f16b8` 后，核原 Android 身份/启动完成/boot ID `c89e7a21-af41-47c2-af29-3b7aeca73e32`，经 serial/product guard 仅 RAM boot 一次固定 SHA stock，Sending/Booting OKAY，累计约 42 次。随后 USB 以历史占位 serial `0123456789ABCDEF` 枚举 `mk_aries/MI_2S/aries`，未向其发 shell/reboot；本轮新 boot ID/启动完成尚未核验，vm1 候选未启动。已请用户确认 Android 并拔插 USB，不重发 stock。证据 `out/boot-probe/vm1-round-stock-{dispatch.json,fastboot.log,usb-pending.json}`。
- **vm1 stock gate 已通过**：用户确认进入 Android 并拔插 USB 后，普通只读 ADB 核验 `aries/MI 2S`、两种 serial=`433a63de`、新 boot ID `5a6610bf-71f4-4af6-9b0f-2f2ecf49e331`、`sys.boot_completed=1`、原 kernel/cmdline。未重发 stock，累计仍约 42 次。最终 SHA vm1 另经真实 formatter/renderer 的两组 21 行字符串与逐像素验收通过；未改镜像，尚无 vm1 真机结果。
- **vm1 dispatch，等待现场照片**：本轮 stock gate 后再次核验目标身份、同一 boot ID 与启动完成，最终 SHA 镜像经 wrapper product=`MSM8960` 仅 RAM boot 一次，Sending/Booting OKAY，累计约 43 次。仅 ABOOT 接受，尚无实际集中报告，不宣称 VM 通过；已请用户保留画面拍照，未自动重发/重启。证据 `out/boot-probe/vm1-round-candidate-{fastboot.log,dispatch.json}`。
- **vm1 真机通过**：用户完整照片 21 行全部满足上机前冻结判据：`VM1=0/STATE=8/PC=800D8710/TTE=8540406A`，双追加页 PTE=`853F4612/853F5612`，timer/display/high 映射、G V/P/MEM/TOP、`AVAIL=85445000/CLOCK=813F4700/DGT1=0/HELPER=6` 全符。证明固定空输入原 parser/早期 VM 路径到点及实际映射/内存/callback 通过；不泛化为完整 arm_init、中断、ADT、驱动或用户态。完整转录见 [vm1 专题](aries-xnu-vm-bootstrap.md)，照片本地 SHA-256 `47d55e67ffa38a39550c2d060bc20d55d4401a464202cbd6ab6f6a7d6f19a28c`，`vm1-round-observation.json` 逐字段校验通过；照片/固件不入库。
- **vm1 手动恢复通过**：用户主动重启后，普通只读 ADB 核验 `aries/MI 2S`、两种 serial=`433a63de`、新 boot ID `0515e53d-6cdb-4faf-b915-5563dfb20fc2`、启动完成 `1`、原 kernel/cmdline。证据 `out/boot-probe/vm1-round-recovery-android.json`；非候选自行返回，无重发镜像，累计仍约 43 次。用户另授权已知占位 serial 在核硬件身份后使用，已写 AGENTS.md §1（本地提交 `6a77aa0`），不扩大提权/写入权限。

## irq1 · CPU0 decrementer、IRQ17 与早期日志

- **离线基线**：本地提交 `71b4b65` 完成独立timer callback与IRQ exclusion，117项测试通过；本步不操作设备。
- **最终功能候选**：marker `aries.xnu_clock=irq1`，SHA-256 `95b4f141b869a7a5a73c8f4b03d08df3ed363bf7d908d3f1347a003197d00a55`，27,887,616 bytes。固定stock/kernelcache SHA与vm1相同。六ROX+两RWXN页，原callback installer、原deadline consumer、新DGT get/set、IRQ17 handler/真实token EOI/异常返回、三条ARIES标签与21行报告，冻结判据及MMIO范围见 [board clock专题](aries-xnu-board-clock.md)。
- **收敛边界**：整镜重放发现原idle helper把gPhysBase当VA后映射到PA0；直接把输入当PA又会覆盖prefix/bootargs/跳板。候选guarded省略 `800D8714 cpu_machine_idle_init`。原 `8786` 后空ADT使EntropyData consumer panic，需要64字节但取得0；最终hook前移 `800D8786`，不合成entropy、不宣称到879C或完整arm_init。这两次失败均为离线发现，未新增真机轮次。
- **最终离线闭环**：137项测试、语法/ARMv7交叉编译/固定固件审计通过；16项产物/确定性/stock保留检查全过，旧dgt1/vm1复建逐字节一致。最终SHA主机重放3,174,120条模型指令，六原installer store、两次原timer_resync（非stub）与两次模拟IRQ17均通过；末态IRQ1=0/STATE3/IRQS2/EOIS2/MASKED2，八PTE与代码页保持、DGT/GIC/显示写和81字符日志全符。负向原字节护栏、两组实际21行栅格报告也通过；Q缺字已在上机前修好。模型CP/MMU/cache/IRQ局限见专题，不能代替真机判据。
- **设备边界**：本条尚无irq1设备操作、无新boot ID，累计仍约43次 RAM boot。用户已授权连续RAM-only推进；先提交冻结实现和判据，再由root独占进行身份核验、同轮stock和一次irq1。长按电源恢复，必要时Vol Down+Power或扣电池；不自动重发，无分区写命令，不推送。
- **irq1同轮stock通过**：实现和冻结判据先本地提交 `bbb9a69`，目标aries/msm8960/MI 2S及serial均433a63de，初始boot ID `0515e53d-6cdb-4faf-b915-5563dfb20fc2`。wrapper product=MSM8960后仅RAM boot一次固定SHA stock，Sending/Booting OKAY；随后新boot ID `a94fa5a6-3d0b-49b0-a957-7fa6d2320c4e`、boot_completed=1、原kernel/完整cmdline/身份全符。证据 `irq1-round-initial-android.json`、`irq1-round-stock-{dispatch,android}.json`、stock product/fastboot日志。累计约44次；irq1尚未dispatch，无本轮候选自报。
- **irq1单次dispatch，屏幕待验**：stock记录提交 `2509e04` 后，重新核同一stock boot ID/cmdline、最终镜像SHA和三份最终离线通过报告；显式绑定目标ADB，进fastboot后固定433a63de并由wrapper核product=MSM8960。仅RAM boot一次最终SHA `95b4f141b869a7a5a73c8f4b03d08df3ed363bf7d908d3f1347a003197d00a55` 的irq1；Sending/Booting均OKAY（0.856/0.058秒），累计约45次。证据 `irq1-round-candidate-dispatch.json`、`irq1-round-candidate-{product,fastboot}.log`。只确认ABOOT接受；本轮屏幕/真实IRQ及日志结果待冻结21行判据验收，手动恢复与新boot ID待核，不自动重发或重启，无分区写命令。
- **irq1真机失败与恢复核验**：完整照片 `IRQ1=4/STATE=0/IRQS=EOIS=0`，READS=3、CPU CTL=DISTCTL=1、PRIOR=CONFIG=0，其余0；21行转录及解释见专题。setup读回guard失败，仍有enable-bank隔离、SGI priority或IRQ17 priority整字读零三类分支，具体地址/实际读回未记录，不能猜安全视图或宣称真实IRQ/持续日志通过。照片SHA `736a71cefe2cbddbddeb2e273ee3dbf262a298aa1727523d5968543cdeae65aa`，原图与observation仅放out。用户手动重启后，新boot ID `b3b8cad4-85e4-4195-8b00-3cabaf0eed3f`、433a63de身份、原kernel/完整cmdline及boot_completed=1全符；证据 `irq1-round-recovery-android.json`。未自动重发或重启，累计仍约45次，无分区写命令，不推送。

## irq2 · GIC setup 失败现场诊断

- **候选与冻结边界**：SHA `55cad7217608efe340b5bbed3e421a635a57ffee6c5162e0137ef1cc77c97c76`，27,887,616 bytes，唯一header marker `aries.xnu_clock=irq2`。只增加error4五字段packet及条件报告；GIC原比较条件/访问顺序不变，handler/COMPLETE逐字节保持，具体判据见 [irq2专题](aries-xnu-board-clock-irq2.md)。本条准备阶段无irq2设备操作，无新boot ID，累计仍约45次；不推送。
- **irq2离线通过**：141项单测、语法/ARMv7交叉编译/无relocation及固定固件审计通过；17项产物/确定性检查、五组实际报告栅格重放全过。最终镜像完整原consumer重放通过；与irq1成功及七个定向setup失败的逐笔MMIO读写顺序一致，五字段packet来源/guardPC/谓词精确，无新增MMIO读取。证据 `irq2-board-replay.json`、`irq2-independent-trace-comparison.json` 与专题列出的其他out报告。
- **irq2同轮stock通过**：实现与冻结判据先提交 `8488af6`，初始Android boot ID `b3b8cad4-85e4-4195-8b00-3cabaf0eed3f`，aries/msm8960/MI 2S及三种serial均433a63de。wrapper核product=MSM8960后，仅RAM boot一次SHA `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff` 的stock；Sending/Booting均OKAY（0.213/0.016秒）。新boot ID `119d3189-ed0a-4d81-a4d0-e200f15e4d3a`、boot_completed=1、身份、原kernel及完整cmdline全部匹配；证据 `irq2-round-initial-android.json`、`irq2-round-stock-{dispatch,android}.json` 与product/fastboot日志。累计约46次；irq2候选尚未dispatch，无本轮候选自报。
- **irq2单次dispatch，屏幕待验**：stock gate记录提交 `fb86085` 后，再核同一stock boot ID/cmdline、最终候选SHA及三份绑定同SHA的离线通过报告；显式ADB进入fastboot，固定433a63de并经wrapper product=MSM8960 guard，仅RAM boot一次上述irq2。Sending/Booting均OKAY（0.856/0.058秒），累计约47次。证据 `irq2-round-candidate-dispatch.json`、`irq2-round-candidate-{product,fastboot}.log`。目前只确认ABOOT接受，完整21行报告/五字段现场及手动恢复待验；不自动重发或重启，无提权或分区写命令，不推送。
- **irq2精确诊断与手动恢复**：完整21行照片为 `IRQ1=4/STATE=0/IRQS=EOIS=0`；FAIL AT=`813F7138`、MMIO=`0200040C`、GOT=`0000F0F0`、EXPECT=`F0F0F0F0`、MASK=`FFFFFFFF`，冻结谓词自洽，具体为第四个SGI priority word guard。前三word及enable-bank隔离已通过；未进入IRQ17 priority/config/PMR或真实deadline/IRQ，不推断安全分类或永久不可写。照片SHA `8d6c9fc6bb16f567b4ea297826249c5d70bd0e578763849f49d052e6c007341d`，完整字段与边界见 [irq2专题](aries-xnu-board-clock-irq2.md)；照片/observation仅放out。用户手动重启后，新boot ID `b0f244d4-3c88-4fc4-977a-03f89745d1fb`、aries/msm8960/MI 2S及三种serial433a63de、原kernel/完整cmdline和boot_completed=1均通过；`irq2-round-recovery-android.json`为手动恢复，不是候选自行返回。未重发或自动重启，累计仍约47次，无分区写命令，不推送。
- **SGI14/15契约离线复核**：installed Linux/ABOOT均有覆盖14/15的A0 priority写入，但没有F0精确读回校验；Linux正常IPI分派仅1..7，通用接收仍对所有ID<16作EOI后分派，不能证明14/15不会投递。来源与实际地址见irq2专题。尚无两个00的访问契约或放宽guard依据；本步未改代码/判据、未操作设备，累计仍约47次。
- **I/1可读性修正**：用户反馈后，单独修改后续board模式I字模顶部18→7E，I/1由1个源像素差增至5个；1的肩部/底座、0的斜线与O保持。八种编译配置均通过：非board四页逐字节不变，board四页只偏移868一字节差，无relocation；真实renderer旧新各四次像素匹配，141项全量单测通过（12.025秒）。对照预览与JSON/log仅放out，详见irq2专题；本轮冻结镜像/报告SHA未变，没有新设备操作或新镜像，累计仍约47次，不推送。

## irq3最小诊断冻结：写前原值与已有状态快照

基线 `f8390c4`，承接irq2的 `0200040C=0000F0F0` 失败；没有放宽F0 guard。
仅在四个SGI priority写之前新增一次对齐读取保存 `902A2494`，
`IRQ1=4/STATE=0` 报告保留原五字段，追加PRE SGI及既有ENAB/PEND/ACTIVE快照，
明确其时间不同。新guard地址随两条指令移动为SGI7140/IRQprio7170/config7190/PMR71C0，
隔离70FC保持。handler/COMPLETE/fail逐字节保持，字体沿用已提交I顶部横杠。

最终镜像SHA `e62f43c42c69efd0bdd5e4f8d15ebf4f509d15da869c056909a95100d2942f9e`，
27,887,616 bytes；marker `aries.xnu_clock=irq3` / `aries.xnu_irq=irq3`。
全量142项测试、17项产物检查、五组真实报告栅格及原consumer整镜重放
3,174,141条指令通过；初次整镜模型因新增读无输入主动拒绝，补显式合成pre值及采样顺序判据后通过，
不改变真实镜像或guard。语法/交叉编译、无relocation、固定kernelcache/启动输入/clock审计通过。
固定irq2/irq3最终镜像十场景独立setup对照也通过，仅到达SGI阶段多一次写前读，原写序/拒绝状态保持。
详见[irq3专题](aries-xnu-board-clock-irq3.md)。

本条冻结时无新增设备操作，boot ID仍以上轮手动恢复 `b0f244d4-3c88-4fc4-977a-03f89745d1fb` 为最近证据，
尚未本轮live核验；累计仍约47次RAM boot，未push。日志自然输出另行核查，
现有三条ARIES状态不算XNU自发启动日志，完整arm_init与真实IRQ尚未验收。

## irq3同轮stock正对照：Android恢复核验通过

实现/判据提交 `4be216c` 后，root独占核验当前Android身份和上轮boot ID，
显式绑定433a63de，经MSM8960 product guard仅RAM boot一次固定stock。
SHA `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`；
Sending/Booting OKAY（0.214/0.016秒），新boot ID `74e1b784-47ef-440c-a714-0ef3f1b8ccc8`。
aries/msm8960/MI 2S、三种serial433a63de、原kernel/完整cmdline与boot_completed=1全通过。
累计约48次；irq3候选未dispatch，详见[irq3专题](aries-xnu-board-clock-irq3.md)。无提权/分区写，未push。

## irq3真机写前/写后诊断与手动恢复

- stock记录提交 `5e0b0ed` 后，仅RAM boot一次最终irq3 SHA `e62f43c42c69efd0bdd5e4f8d15ebf4f509d15da869c056909a95100d2942f9e`；固定433a63de并经MSM8960 product guard，Sending/Booting OKAY（0.855/0.058秒）。累计约49次RAM boot。本次交接读取现有dispatch记录，没有重复启动。
- 照片21行 `IRQ1=4/STATE=0/IRQS=EOIS=0`，五字段为 `FAIL AT=813F7140/MMIO=0200040C/GOT=0000F0F0/EXPECT=F0F0F0F0/MASK=FFFFFFFF`，与冻结判据自洽。新增 `PRE SGI=0000A0A0/ENAB=00023FFF/PEND=80040000/ACTIVE=0`；完整转录与采样时间边界见[irq3专题](aries-xnu-board-clock-irq3.md)。本轮SGI12/13可见值由A0变F0，14/15两次均00；仍不证明RAZ/WI、安全归属或可放行，不改变guard。真实deadline/IRQ未进入验收。
- 照片SHA `6efa7bd031ba784725586fde64e19c678ee7b8e83f0ba0b95a9bd1ba53265f0c`，照片与observation仅放out。用户手动重启后，交接会话普通只读ADB核验新boot ID `a46619c3-7297-4dc6-b432-dabc08fb6a0d`，aries/msm8960/MI 2S及三种serial433a63de、原kernel/完整cmdline与boot_completed=1全部匹配；`irq3-round-recovery-android.json`为手动恢复证据，不是候选自行返回。
- 无自动重发/重启、无提权或分区写、未push。累计仍约49次。下一步离线核查SGI14/15访问契约，并独立推进原XNU自然日志可达性；三条ARIES状态仍不算自然启动日志。

## plg1离线冻结：真实panic文本经原formatter到屏幕sink的软件闭环通过

基线 `d8f62f8` 后，独立实现 `aries.xnu_log=plg1`，回到exc3已真机捕获的
timebase invalid constant panic，不放宽irq3的GIC guard。
候选SHA-256 `cbd62d19692f5307608ddc7c8e4559b4f6a4090f64d94e271adee6dcc5b9b64c`，
stock SHA-256 `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。

153项测试、脚本语法、Krait交叉编译/汇编与无relocation检查通过；
独立产物检查27项及确定性复建通过，stock kernel/padding/ramdisk/header预期字段保持。
最终镜像原helper合成0/1重放22项通过，原panic实参/formatter/sink123字节/
完整可见像素/原九行报告和限定显示写均符合冻结判据；仪器两种负向验证通过。
初始DATA映射为privileged RW、可执行section，并未走VM的最终页级权限设置；manifest已修正。

这是主机软件验证，不是完整arm_init或面板/IRQ证据；
原PANIC九行及下方原文本和完成标签须独立真机验收，详见[plg1专题](aries-xnu-panic-log.md)。
本条尚未dispatch，累计仍约49次RAM boot；最近手动恢复boot ID
`a46619c3-7297-4dc6-b432-dabc08fb6a0d`。没有重复irq3，没有提权/分区写/推送。

## plg1同轮stock：正常Android自报通过

冻结提交 `e711fcc` 后，root独占设备，初始boot ID
`a46619c3-7297-4dc6-b432-dabc08fb6a0d` 与已归档手动恢复一致。
绑定serial433a63de并核MSM8960，仅RAM boot一次固定stock，
SHA `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`；Sending/Booting OKAY（0.213/0.016秒）。
新boot ID `5d2b0be0-6f2a-4260-ac29-044640341f53`，设备身份/三种serial、
原kernel/完整cmdline及boot_completed=1全符，累计约50次RAM boot。
plg1候选尚未dispatch，见[专题](aries-xnu-panic-log.md)。无提权/分区写/推送。

## plg1单次RAM dispatch：ABOOT接受，真实文本画面待核

同轮stock通过并提交 `08c93b0` 后，root重新核验身份及dispatch前Android
boot ID `5d2b0be0-6f2a-4260-ac29-044640341f53`，serial433a63de/product MSM8960。
候选SHA `cbd62d19692f5307608ddc7c8e4559b4f6a4090f64d94e271adee6dcc5b9b64c`，
仅RAM boot一次，Sending/Booting OKAY（0.855/0.057秒），累计约51次RAM boot。
无本轮iOS侧boot ID、屏幕结果或恢复证据，不能据此判日志成功；
下一步先收完整画面，再手动恢复核验，详见[plg1专题](aries-xnu-panic-log.md)。
无自动重发、提权、flash/erase或其他分区写命令，未push。

## plg1真机固定panic文本通过，用户手动恢复Android已核验

- 沿用唯一候选dispatch，镜像SHA-256 `cbd62d19692f5307608ddc7c8e4559b4f6a4090f64d94e271adee6dcc5b9b64c`，累计约51次RAM boot。本次仅采集照片和只读恢复报告，未新增boot或请求重启。
- 原照片SHA-256 `57b5c9ed4206e86d2303cfdf9ccffbbe23a04403d8a3cd1edb46936685ec8bf3`；九行PANIC的PC/LR/CPSR=`80026D80/800DE88B/800000B3`、FSR/FAR=N/A、R0/R1/R2=`80399293/0/1`全部清楚；下方前置标签、原文本 `"rtclock timebase_callback: invalid constant 0 / 1"` 及formatter返回标签完整。root与独立审阅逐字段核对，冻结九行+三行判据全部通过，见[plg1专题](aries-xnu-panic-log.md)。照片/observation仅留out。
- 用户报告设备已重启；只读 `recovery-report` 核验新boot ID `0c1a0a96-018b-43ea-9f7d-ada39eb4bd82`，aries/msm8960/MI 2S及三种serial433a63de、原kernel/完整cmdline和boot_completed=1全部匹配。该证据为手动恢复，不是候选自行返回。
- 新结论仅为固定真实panic的原format/捕获实参→原formatter→screen sink真机闭环，不证明正常启动滚屏、完整printf/arm_init或IRQ。照片不直接读取STATE内部状态与计数。vm1的功能边界仍为800D8710，irq3原guard保持；后续离线核查原生正常日志调用点。无提权/分区写，未push。

## 正常日志离线观测：固定vm1模型未进入五个具名入口，原printf另用callback

基线 `f31d307` 后，仅给既有VM审计新增执行PC观测，不改镜像、模型、停止或通过判据。
原vm1 SHA `28187ca17a2ae21929e1f7c9c201c0417f2fe2a909f6a2618142ece27b07a70b`
重放372,433条指令通过，printf/vprintf/kprintf/conslog/原formatter五入口及PA别名均0次；
删除新增观测字段后与旧报告完整相等。两项主机内存尾跳变异精确命中printf的VA/PA，
无BL调用记录，仍在未建模CP指令处停止且不通过，验证观测不依赖调用形式。

同版字节进一步确认printf/vprintf选择 `8003111D`，不同于plg1显式选用的
conslog `80031161`。已修正early_log注释/manifest的过宽来源描述，执行字节不变；
尚未建立正常自然日志验收目标，不据五入口0次宣称真机或完整路径无日志。
153项测试、Python语法和固定源审计通过；plg1复建与已冻结SHA
`cbd62d19692f5307608ddc7c8e4559b4f6a4090f64d94e271adee6dcc5b9b64c`逐字节相同。
验证与限制见[正常日志专题](aries-xnu-natural-log.md)。

本步无设备操作，无新增镜像dispatch；累计仍约51次RAM boot。
最近恢复boot ID仍为已归档的 `0c1a0a96-018b-43ea-9f7d-ada39eb4bd82`，
本步未重新live核验，不把旧恢复记录当本轮采集。用户选择保留本地、继续研究；未push。

## irq4前置审查：一次raw DSCR观察设计收敛，尚未实现

独立核对固定installed Linux的五处DSCR MRC与公开GIC条件代码后，
未找到能把bit18直接作为当前Krait安全状态分类或GIC放行条件的充分证据。
下一候选可仅在既有TYPER/PMR采样后、首笔GIC写之前读一次raw DSCR，
以raw+done区分零与未采样，保持全部原guard和GIC MMIO；本地UNDEF应由原reporter
保留准确PC/LR/SPSR/R0-R2，不跳过/重试。详见[irq3后续设计](aries-xnu-board-clock-irq3.md#irq4前置离线审查仅设计一次raw-dscr观察)。
尚无irq4实现、镜像SHA、冻结PC或设备dispatch；没有新增RAM boot，累计仍约51次。
最近恢复boot ID仍仅引用已归档 `0c1a0a96-018b-43ea-9f7d-ada39eb4bd82`，本步未live采集。未push。

## 原printf有界审计：原gate空串返回，非空输出在console/OS-log边界止步

固定14G61与同一vm1 SHA输入下，新增可复放 `tools/audit_xnu_printf.py`。
12项集中检查满足所限定的观察结果：NULL与原gate=0的空串可返回；
非空原callback在 `800C022A→800BFC60` 前停止；仅替代callback后，原gate=0
在OS-log `8030F770→8002F39C` 前停止。明确标记的host collector+synthetic gate=1
可返回103字节，但不能证明screen sink、原OS-log或自然日志。
空串最大栈992字节，gate=1对照192字节；计数快返回、caller保存与未展开依赖
详见[正常日志专题](aries-xnu-natural-log.md#完整printf的有界审计空串返回非空路径仍有未展开依赖)。
正式工具与原离线报告JSON完整相同；Python语法、9项CLI/输入保护验证通过。

所有新增状态均为vm1主机末端快照及独立wrapper实例的观察，不倒填为真机字段。
本步无新probe、设备操作或RAM boot，累计仍约51次；最近恢复boot ID仍为旧归档
`0c1a0a96-018b-43ea-9f7d-ada39eb4bd82`，未live重采。全部提交保留本地，未push。

## 非空printf继续有界展开：console静默返回，OS-log literal写入原msgbuf

在两个分开主机实例中保持原gate=0。原console实例通过真实callback `800BFA9B`
处理103字符，ready/ops均0，实际为静默返回；在 `8003110C` 调OS-log之前停止，
16,564步、最大栈288字节，计数/console lock归零，无新MMIO/CP写。
另一个首路callback由host collector接管的实例执行原OS-log formatter/callback，
103字节写入原msgbuf，index0→67；原lock和计数归零后，在 `802980D8` 首指令前停止。
后者7,349步、最大栈1,168字节，九项扩展检查及坏对象零写负向验证通过。
两个实例尚未联合验证，非空完整wrapper仍未返回；不把msgbuf或静默返回当屏幕日志。
详见[正常日志后续展开](aries-xnu-natural-log.md#后续有界展开原console静默返回原os-log写入msgbuf)。

仍沿用固定14G61 SHA `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`
与vm1 SHA `28187ca17a2ae21929e1f7c9c201c0417f2fe2a909f6a2618142ece27b07a70b`。
本步无新镜像或设备操作，累计约51次RAM boot不变；最近Android恢复仍仅是归档
`0c1a0a96-018b-43ea-9f7d-ada39eb4bd82`，未重新live核验。未push。


## 原console与OS-log联合literal完整返回：调用者范围明确

固定14G61与vm1原SHA下，新增 `tools/audit_xnu_printf_literal.py`，
原gate=0、无collector，一次联合实例23,134步完成原printf/console/OS-log并返回0。
最大栈1,168字节；103字节原文严格经原callback写入原msgbuf，count和两锁归零，
SP/LR、R4–R8/R10–R11、D0–D31/FPSCR/FPEXC与IRQ/FIQ mask/mode恢复；R9原样报告改变。
完整返回只覆盖映像外synthetic LR=`82FFF001`；映像内synthetic caller负向在
`8030F8B8` 未审编码区前停止，不当成自然调用点证据。
七用例18检查、未知call/区域独立停止边界、9项CLI保护、153项单测、语法、ARMv7编译
及固定kernelcache审计通过。条件call负向自检发现并修复IT内停止延迟：持久stop latch
使未知body零指令/零数据读写，而非只写stop标签。完整边界和screen-only后续设计见
[正常日志专题](aries-xnu-natural-log.md#联合原console与os-log受限literal完整返回)。

本步只改主机工具/文档与CI路径，没有生成新镜像或设备操作；累计仍约51次RAM boot。
最近Android恢复boot ID仍为归档 `0c1a0a96-018b-43ea-9f7d-ada39eb4bd82`，未live重采。
磁盘满期间仅删除3份经SHA确认逐字节相同的可再生构建副本，固定原图、固件、报告均保留；
另一份hash不等的副本原样保留。用户指定全部保留本地，未push。


## prl1离线候选：原printf、屏幕回调与原OS-log联合通过

基线 `a39454b` 后实现独立 `aries.xnu_log=prl1`，不启board/GIC，不续行后续arm_init。
候选SHA-256 `97f7fcdb7ed21244bdf2f9546efa3389520c25a49dad54ecfecf19ba7189fd35`，
27,887,616字节；原stock/kernelcache输入固定不变。独立复建逐字节相同，35项产物检查、
171项单测、Python/bash语法、ARMv7编译/反汇编/无relocation及固定kernelcache审计通过。
旧vm1/plg1/irq3重建各自与冻结镜像字节完全相同。仅新模式保留六ROX和两RW/XN页。

最终镜像单实例从原Thumb `800D6151` 经原VM、controller、原printf/formatter、
实际screen callback与原gate=0 OS-log至终止报告 `813F7138`；27/27正向检查通过，
3,830,567条执行指令，原printf实测R0=`8039142C`、LR=`813F62A4`，
两个callback各103字节、msgbuf103笔单字节写入，PRL1=4/PASS=1。
正文两行、独立来源标签与20行报告的整屏像素匹配参考；controller最深栈1496字节，
完整约定现场、8KiB预算/canary、scratch/代码页、DGT和四对显示刷新序列均符。
禁用实际PUTC/禁用controller的主机内存变异分别得到status87/0且PASS=0并到达报告，
九项CLI输入覆盖保护通过。判据与模型边界完整记在[prl1专题](aries-xnu-printf-log.md)。

联调纠正了veneer后保存帧的A32 CPSR判据（93，不能要求原Thumb的B3）；
独立review发现原报告标签Y缺字，改用已有字形标签，并新增非空字符实际字形检查。
一次构建CLI输出未同步配对manifest被SHA门正确拒绝，随后重新构建并核配对；
不把这些临时构建或拒绝记录当设备失败。全套最终检查均针对上述97f7镜像。

本步尚无设备操作/dispatch，累计RAM boot仍约51次。最近Android恢复boot ID仍仅引用归档
`0c1a0a96-018b-43ea-9f7d-ada39eb4bd82`，未live重采。prl1是适配层主动显示，
不改变自然日志未证明、P2早期入口或irq3原guard结论；用户要求全部保留本地，未push。

## prl1 同轮 stock 正对照：Android 核验通过

实现/冻结判据提交 `ed2c9f2` 后，root 显式绑定 `433a63de`，
核 aries/msm8960/MI 2S 与三种 serial；经 MSM8960 product guard，
仅 RAM boot 一次 stock SHA
`fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
Sending/Booting OKAY（0.214/0.016 秒），新 Android boot ID
`11aaad24-66ff-47d5-ba36-e44da9f67e9f`，身份、原 kernel/完整 cmdline、boot_completed=1 全符。
累计约 52 次，prl1 候选尚未 dispatch；恢复路径已确认，无提权/分区写。
详见 [prl1 专题](aries-xnu-printf-log.md)，证据仅在 out，提交保留本地不 push。

## prl1 单次 RAM dispatch：ABOOT 接受，画面和恢复待核验

stock 核验提交 `5a9a66a` 后，root 复核 boot ID `11aaad24-66ff-47d5-ba36-e44da9f67e9f`
及身份/完整 cmdline，绑定 `433a63de`，经 MSM8960 product guard，
仅 RAM boot 一次候选 SHA
`97f7fcdb7ed21244bdf2f9546efa3389520c25a49dad54ecfecf19ba7189fd35`。
Sending/Booting OKAY（0.855/0.057 秒，总计 0.918 秒），累计约 53 次 RAM boot。
当前只有 ABOOT 接受证据，照片 23 行与手动恢复 Android 均待核验；未判成功。
不自动重复启动；本轮无提权/分区写，提交保留本地不 push。
详见 [prl1 专题](aries-xnu-printf-log.md)，原始 dispatch/product/fastboot 日志仅在 out。

## prl1 真机失败归档：controller 全零，用户手动恢复通过

唯一候选 SHA `97f7fcdb7ed21244bdf2f9546efa3389520c25a49dad54ecfecf19ba7189fd35`
的照片显示 PASS/PRL1/RETURN/CHARS/MAGIC 及其他 controller 报告字段全零，
VM1=0/VMSTATE=8/PC=800D8710，原版本正文未出现，**未通过冻结判据**。
照片 SHA `86d24b7004e60b6368641d37cf931891d8c1f87914ae46e9e404b57ac0c7d874`。
raw 入口 CPSR/MPIDR 未采样；CPSR F=1 guard 与历史 F=0 是待验证候选，未定因、不放宽 guard。
用户手动恢复新 Android boot ID `520353c2-1c17-4b4e-92da-7c53cdae38a0`，身份、原 kernel/完整 cmdline
及 boot_completed=1 全通过；首次等待窗口未完成后仅只读复查，未重复 boot。
累计仍约 53 次；完整判读见 [prl1 专题](aries-xnu-printf-log.md)，证据仅在 out。

## prl2 入口诊断离线通过，原 guard 保持

承接 prl1 全零controller现场，新增可选私栈入口 raw CPSR/MPIDR、拒绝stage和cookie，
原 DF/D3、CPU0 guard 与28个PASS检查不变，无新增CP访问。候选 SHA
`c2cbd3b07ca8ddb8fac518f3f4d8dfd581c70e641561dec53e57dd9394e283dc`。
178项单测、30项联合正向/四项负向及21项产物检查通过；旧prl1整像字节不变。
尚未设备dispatch，累计约53次；判据见 [prl2专题](aries-xnu-printf-entry.md)，提交本地不push。


## prl2 同轮 stock 正对照：Android 启动与身份核验通过

冻结实现/判据提交 `1aabe45` 后，root 核初始 boot ID
`520353c2-1c17-4b4e-92da-7c53cdae38a0`，显式绑定433a63de，经MSM8960 product guard
仅 RAM boot 一次固定 stock，SHA
`fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
Sending/Booting OKAY（0.214/0.016秒），新 boot ID `9aecb5ff-739f-4da2-b8d3-70906bd1931e`；
aries/msm8960/MI 2S、三种serial433a63de、原kernel/完整cmdline与boot_completed=1全符。
累计约54次RAM boot；候选尚未dispatch。证据与边界见[prl2专题](aries-xnu-printf-entry.md)。
无提权/分区写，不push。


## prl2 真机：首 guard 的 F=0 拒绝已定位，用户手动恢复核验通过

同轮stock通过并提交 `7a3eba5` 后，仅RAM boot一次候选 SHA
`c2cbd3b07ca8ddb8fac518f3f4d8dfd581c70e641561dec53e57dd9394e283dc`，
Sending/Booting OKAY（0.855/0.057秒）。照片SHA
`c68dfea07788c6e880543277627c2c145b92999aa57f4d8f80b506a2fa6d3dde`，
VM1=0/VMSTATE=8/PC=800D8710，原controller20行其余全零，正文未显示；
新增 E CPSR=60000193 / MPIDR=FFFFFFFF / STAGE=2 / E MAGIC=32474944，
符合冻结判读：本轮controller首CPSR guard因F=0拒绝，MPIDR未读、printf未调用。
入口诊断完成，printf功能未通过；不倒填prl1、不推断SCR/NMFI/FIQ安全性，不放宽guard。
用户手动恢复新boot ID `58cb60cc-64fe-44e6-94bf-940fba7097e4`，身份、原kernel/完整cmdline与
boot_completed=1全符。累计约55次，未重复dispatch；详细24行及证据见[prl2专题](aries-xnu-printf-entry.md)。
无提权/分区写，不push。


## prl3 离线完成：既有 SCTLR 采样与 26 行诊断，原功能 guard 保持

基线 `e2ff094` 后有界审查最终 prl2 字节：最后 SCTLR 写为 `(read & ~2) | 30003C05`，
mask不动bit27；原FIQ若按静态初始化链进入，会在首个未审callee前切SVC并写当前栈，
尚无支持放宽F前提的完整契约。prl3仅在既有84000520 MRC后保存r4和cookie，
无新增CP访问，原controller指令/28个功能PASS保持，新增两行只作诊断。候选SHA
`361290fabf8e74eadbdc91132d52ec1324d714b4e42a0301aab512f8ae9c905e`，27,887,616字节。
185项单测、36项最终像联合正向/四项负向和30项产物检查通过；原prl1/prl2整像字节不变。
联合重放先独立执行七指令采样块，再恢复CPU context走原arm_init；不执行两片段之间完整prefix，
不模拟NMFI对F位的硬件写限制。26行冻结判读、布局和全部边界见[prl3专题](aries-xnu-printf-sctlr.md)。
尚无设备操作或dispatch，累计仍约55次，最近恢复boot ID仍引用prl2归档
`58cb60cc-64fe-44e6-94bf-940fba7097e4`，未在本步live重采。
下一轮先同轮stock56，再仅一次候选57；全部提交本地，不push。


## prl3 同轮 stock：Android 身份与完整启动核验通过

冻结实现提交 `a4653a0` 后，root核初始boot ID `58cb60cc-64fe-44e6-94bf-940fba7097e4`
及完整目标身份，经绑定433a63de和MSM8960 product guard，仅RAM boot一次固定stock，SHA
`fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
Sending/Booting OKAY（0.214/0.016秒），新Android boot ID
`ee3c1295-56b8-48be-8fcd-98698e808f4a`；aries/msm8960/MI 2S、三种serial433a63de、
原kernel/完整cmdline与boot_completed=1全符。累计约56次，候选尚未dispatch；
[专题记录](aries-xnu-printf-sctlr.md#同轮-stock-正对照通过)及原始日志已保存，无提权/分区写，不push。


## prl3 单次 RAM dispatch：ABOOT 接受，26 行照片与恢复待核验

stock核验提交 `17bfa48` 后，root复核boot ID `ee3c1295-56b8-48be-8fcd-98698e808f4a`
及身份/完整cmdline，经绑定433a63de和MSM8960 product guard，仅RAM boot一次候选SHA
`361290fabf8e74eadbdc91132d52ec1324d714b4e42a0301aab512f8ae9c905e`。
Sending/Booting OKAY（0.855/0.058秒，总计0.919秒），累计约57次。
目前只有ABOOT接受证据，26行屏幕判读及用户手动恢复Android待核验；未判成功，不自动重发。
[专题记录](aries-xnu-printf-sctlr.md#单次候选-ram-dispatchaboot-接受照片与恢复待核验)及
原始dispatch/product/fastboot日志已保存，无提权/分区写，不push。


## prl3 真机：SCTLR/入口诊断完成，NMFI观测为0，printf功能未通过

唯一候选SHA `361290fabf8e74eadbdc91132d52ec1324d714b4e42a0301aab512f8ae9c905e`
照片SHA `c73affdb683685cb8df92c54740732ae1aee6d0636a1e056a1fff00c4910e915`，26行清楚，
VM1=0/VMSTATE=8/PC800D8710、其余原controller字段全零、原version正文未显示。
E CPSR60000193/MPIDR FFFFFFFF/STAGE2/E MAGIC32474944，与原首guard因F0拒绝自洽；
printf未调用。SCTLR30C5787D/S MAGIC334C5443通过冻结raw TE/EE/V/TRE检查，
确认本次既有post-MMU读取所见NMFI bit27=0；不由此推出SCR.FW、F0原因或FIQ安全性，
不倒填历史，不放宽guard。完整26行与边界见[prl3专题](aries-xnu-printf-sctlr.md)。
用户正在手动重启，两次只读等待均未取得目标ADB报告，绑定两种授权ADB serial及fastboot433a63de均未发现目标，恢复核验继续；未发重启/boot命令。
本步累计仍约57次，原始照片/字段仅在out，提交保留本地，不push。

用户随后澄清此前忘了重启、现在正在启动；此前未枚举样本属于尚未完成手动重启的等待，
不是Android恢复失败证据。恢复核验按这次手动重启继续，只读等待、不新增RAM boot。


这次用户手动恢复Android核验通过：新boot ID `2112e360-78f4-4735-8db9-b223c1690969`，
三种serial433a63de、aries/msm8960/MI 2S、原kernel/完整cmdline与boot_completed=1全符。
不是候选自行返回；恢复等待/照片均未新增RAM boot，累计仍约57次，未重发，不push。


## prl3 后续离线：FIQ 首 callee 有界核清，独立捕获仍在设计

基线 `5d44174` 后只读比较固定源与最终prl3：80007754..779C的76字节完全一致，
19条leaf只保存FPSCR与D0..D31；八字节对齐SVC SP下保存区几何容纳于0x168（360）字节帧，
不证明真实异步栈可写/独占。审计停于返回地址80005C30，后续FPSCR/TTBR0/CONTEXTIDR
及完整返回仍未认证。下一步独立FIQ终止捕获需另审banked现场、私有record/栈、嵌套失败和字形；
当前guard保持，尚未实现或构建新候选，合成入口也不证明真实投递。
详见[prl3后续审查](aries-xnu-printf-sctlr.md#后续离线收口原-fiq-首-callee-与独立捕获的设计边界)。
无设备操作，最近已核Android boot ID仍为2112e360-78f4-4735-8db9-b223c1690969，
累计仍约57次RAM boot；文档核对通过，原始审计证据仅在out，不push。

## host1 离线：无栈FIQ raw捕获模型通过，真机接入仍未实现

基线 `2659d9a` 后实现独立 `aries.xnu_fiq=host1` 主机模型，未接入builder/高向量。
code/record只用模拟地址，43条主体/172字节，halt另1条；4KiB section SHA-256
`335ac547bc02e82e8c86cb731501a993294dd208952456b149578600088162c2`。
合法FIQ入口捕获raw CPSR/SPSR_FIQ/LR_FIQ及共享r0-r2，成功精确9写，
不访栈/CPUData/MMIO，不调用printf，不切SVC或返回；SP_FIQ为scratch，非FIQ调用不在保持保证内。
15项专项/全量200项单测通过，覆盖银行哨兵、变化GPR、字段/写集/canary、缺cookie/陈旧commit、
权限/搬移及38个边界的部分记录/合成FIQ重入；同时保留首次claim前第二SVC写入者可完成、
漏payload STR仍可有完成cookie两类反例，不把普通latch当原子首次记录。
Python/bash语法、Krait C交叉编译、模型反汇编/无relocation和固定kernelcache审计通过。

私有record映射/生命周期、高向量guard、有限显示与真实FIQ路由仍待独立验证，原printf F guard保持。
没有设备命令、boot镜像SHA或新boot ID；累计仍约57次，最近已核Android boot ID仍为
`2112e360-78f4-4735-8db9-b223c1690969`（本轮未重新采集）。
测试/反汇编/摘要仅在out，结论见[host1专题](aries-xnu-fiq-capture-model.md)，提交保留本地，不push。

## fiq1 离线冻结：合成 FIQ 向量/raw/有限显示，等待本轮对照

基线 `ef7c65d` 后新增独立 `aries.xnu_fiq=fiq1`，不调用printf、不推进arm_init，
不写DGT/GIC/SCR，不请求F mask。injector主动切FIQ mode并构造SPSR/LR，再跳真实高向量+1C。
单页VA813F4000/PA853F4000，私有+C60..D00为64B record/32B行缓冲/64B绘图栈；
不使用原64B入口帧，draw后检查低24B栈及双record canary。
冻结完整17行及全字段关系，详见[fiq1专题](aries-xnu-fiq-selftest.md)。

镜像 SHA-256 `0d629f2e124d2bf4e554cf9e99dc5de8017f03dc51fd7326736341cf5d24f829`，
27,858,944 B；模块页SHA `9d8f90a4c89ee488a9f9553a8332074a1a3880453936042dcede28b3432ab287`。
12项模块/4项接入专项、全量216项单测、精确镜像10项联合正向/8项负向及37项产物检查通过；
独立像素参考、六raw STR漏写、最终draw后canary损坏的敏感性检查通过。
Python/bash语法、Krait编译、反汇编/无relocation、固定kernelcache审计与inspect通过；
原prl3整像SHA不变，prefix CP访问序列27项不变。

尚未发本轮stock/candidate设备命令，无新boot ID；累计仍约57次。
合成入口不证明硬件FIQ投递、首次事件、嵌套或异步安全，printf F guard保持；提交保留本地，不push。


## fiq1 上机前身份门：Mi 2S 未枚举，本轮零启动

离线实现已本地提交 `d03708e`，最终host-only validation通过。
首次只读枚举仅见非目标marble；目标433a63de的ADB get-state失败、fastboot devices为空。
未采得新Android boot ID，未发reboot/boot，也未产生stock/candidate dispatch。
本轮新增0次RAM boot，累计仍约57次；等待Mi 2S连接/进入Android后再继续。
本次只是连接门阻塞，不是fiq1执行结果；最近历史恢复boot ID保持，不当作本轮新采样。


## fiq1 同轮 stock：Android 身份与新 boot ID 验收通过（约58次）

连接门恢复后初始目标433a63de/aries/msm8960/MI 2S、boot_completed=1均符，
初始boot ID仍2112e360-78f4-4735-8db9-b223c1690969。
固定stock SHA `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`
仅RAM boot一次；显式fastboot serial433a63de并先核MSM8960，Sending/Booting OKAY（0.214/0.015秒）。
新Android boot ID `03d4e2fa-fe5a-4d90-b706-c835ebb94712`、原kernel/完整cmdline与boot_completed=1通过。
重枚举transport0123456789ABCDEF，最小身份核验确认ro.serialno/ro.boot.serialno及cmdline硬件serial均433a63de，
aries/msm8960/MI 2S均符；按占位例外显式绑定。
本轮stock记录绑定候选SHA `0d629f2e124d2bf4e554cf9e99dc5de8017f03dc51fd7326736341cf5d24f829`。
累计约58次；候选尚未dispatch，未重试或push。


## fiq1 候选唯一一次 RAM boot：ABOOT 接受，屏幕判定待定（约59次）

同轮stock提交 `eee8fe8` 后，全部镜像/源hash及本地判据重新通过；
使用已核验占位ADB transport重启目标到fastboot，固定serial433a63de、先核MSM8960。
候选SHA `0d629f2e124d2bf4e554cf9e99dc5de8017f03dc51fd7326736341cf5d24f829`
仅boot一次，Sending/Booting OKAY（0.854/0.058秒），总0.921秒。
前置stock Android boot ID为03d4e2fa-fe5a-4d90-b706-c835ebb94712；累计约59次。
当前只确认ABOOT接受，17行照片/功能判定及用户手动恢复后的新boot ID均待核；
未重发、未flash/erase、未push。设备画面保留，不从无ADB枚举推断入口成功。


## fiq1 真机17行通过，用户手动恢复Android验收通过（仍约59次）

照片SHA `3c8dfec7ac6fca39efb810d79951f1b46e44e258a20223fb3c33f0243b6bb32d`，
两次独立人工判读一致。CPSR60000091、SPSR/PRE60000093、LR813F43F0、
R0/R1/R2=01234567/89ABCDEF/13579BDF、SP803E6FB0；
ARM31415146/FIX31545346/CAN A=A55A3CC3/CAN B=5AA5C33C，
ERROR0/STATE2/COMMIT31514946/PASS1，首行FIQ TEST，全部17行符合冻结判据。
本次A0/F0，PREmode13/T0/I1；不能倒填主机样本60000193。
镜像仍为唯一候选SHA `0d629f2e124d2bf4e554cf9e99dc5de8017f03dc51fd7326736341cf5d24f829`。

用户正在手动重启时只读等待采集，恢复新boot ID
`c8d4ec0d-4a6b-4759-970e-0a968d567b85`，区别于本轮初始与stock。
transport/ro.serialno/ro.boot.serialno及cmdline硬件serial均433a63de；
aries/msm8960/MI 2S、原kernel、完整cmdline与boot_completed=1全符。
不是候选自返；照片/恢复采集无新boot命令，累计仍约59次。无flash/erase/提权/重发，保留本地不push。
只证明合成FIQ向量/raw/有限显示，不证明硬件投递、首次事件/嵌套/异步安全或原FIQ链/返回，
printf F guard保持，完整arm_init/真实IRQ/调度与用户态边界不变。


## fiq1 后续只读审查：直接接入 prl3 存在页冲突与协议缺口

真机结论 `c1ef2d2` 后核源码：fiq1固定813F4000页与prl3 DGT同页，
VM显式验clockread813F4700；固定PRE/LR/GPR的合成协议不适用于真实FIQ。
C60..D00静态写集未见必然冲突，但异步arm后生命周期、部分初始化和同bank重入仍缺证；
串行recapture不等于preclaim/BUSY/绘图内重入。
后续仅离线收敛VMendpoint到controller原F0 guard拒绝返回窗口，保持guard，不进入printf。
详见[fiq1后续审查](aries-xnu-fiq-selftest.md#后续只读收口不能直接拼入-prl3)。
无代码/镜像变更、无新boot命令，累计仍约59次，最近已核恢复Android boot ID
c8d4ec0d-4a6b-4759-970e-0a968d567b85；不push。


## prl3 F0窗口与独立raw输入联结完成（纯离线，仍约59次）

基线 `015bbf5`。新增两个主机审计工具及16项专项测试，不修改builder、
设备汇编、原F guard或已有镜像。固定prl3 SHA
`361290fabf8e74eadbdc91132d52ec1324d714b4e42a0301aab512f8ae9c905e`，
由原joint replay到达VM成功点后，在813F57D0明确提供synthetic F0，
观察至813F57F4（exclusive；尚未copy诊断或恢复VM帧）。
32条动态指令、25次精确caller-stack写、16次读；controller完整上下文保持，
17项检查全过。该路径不进入printf/logger INIT，无CP15、页表或高向量数据访问，
候选私有区C60..D00无写；实际boot-table/high-vector模型字节前后一致。

32个API快照输入独立host1 fixture，160组raw输入、1216处逐capture边界的
合成FIQ重入拒绝、192处六STR漏写及32处preclaim第二SVC写入者反例均满足判据。
字段初值逐项取反，不能用完成cookie替代完整字段和写集；普通latch不能保护首次事件。
无联合向量/MMU/renderer、设备代码页分配或generation/arm/disarm生命周期证明。
26个窗口API CPSR含非零ITSTATE，原MRS却不含；两种观察原样保留，
独立Unicorn2.1.4最小主机复现确认可出现这种差异，尚未追到原replay首个产生点，
不推断Krait硬件状态或FIQ安全。

全量232项单测、16项最终专项、Python/bash语法、Krait交叉编译与Mach-O V7检查、
固定kernelcache审计、prl3镜像inspect通过；原prl3、fiq1及kernelcache SHA均复核不变。
window JSON SHA `aa6f2f015c405053d15afcd94ef3c6b6c20feebc0f82ceca0dd21b7c525d6364`；
capture JSON SHA `713eb57a6a7682609f202a781b749aa73386cbb80b29773a5e0bf0d4b36b4e08`，
彼此来源绑定核验通过；完整结果仅在out，元数据及复现入口见[窗口专题](aries-xnu-fiq-window.md)。
本轮无设备命令、新boot ID、恢复采集或RAM boot，累计仍约59次；
最近恢复事实引用上节，未冒充本轮重新核验。保持本地，不push。

## fw1有界raw窗口：最终离线候选冻结，尚无本轮设备结果

基线 `7f760c0`，固定prl3重建并只改三处分支、FIQ向量/veneer/字模及复用的两页。
候选 `aries.xnu_fiq=fw1` SHA-256
`e1e5b095000807bdce21497f8ab07ccc11f105116e6710f0f3ba449efd66cf28`。
code/templates SHA分别为
`0d04bea5916674b00917664830bfdeb750993ccbacf789e6ac2fa8b0c9ea183a` /
`310bffdf03d297dacefbcdda01dbac5db67c3a9931ff134b374902a682380955`。
沿用固定stock `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`
及kernelcache `bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46`。

fresh gate来自镜像自带零页；arm/finish显式管理有界窗口，原F guard保持，F1截断stage5，
两分支均不进入原printf。最终镜像同实例三变体F0 RETURN/F1失败/合成raw分别24/17/22检查通过，
F0 active区41个动态边界另经最终vector/capture逐例验精确10次写；不将模型入口当作硬件FIQ。
243项单测（含11项专项）、18项产物检查、Python/bash语法、Krait C交叉编译/Mach-O V7、
汇编反汇编/无relocation、原kernelcache审计与镜像inspect全部通过。
原VM唯一预期PTE更新限定为 `800D7FC0: [814093C0]=84004612`。

[23行RETURN及RAW分支判据](aries-xnu-fiq-window-device.md)已在上机前冻结；
普通latch不证明首次事件，零raw漏STR仍可能通过逐值读回/cookie的反例保留。
证据 `fw1-{build,joint-audit,artifact-checks,local-preflight}.json`、全量/专项日志均仅存out。
本条无设备命令、新boot ID或本轮恢复核验，累计仍约59次；
后续预算同轮stock一次（约第60次）及候选一次（约第61次），不自动重试。
只做RAM boot，保持本地，不push。

## fw1同轮stock正对照：Android新boot ID核验通过

冻结实现/判据 `266bc24` 后，root显式绑定433a63de并核对aries/msm8960/MI 2S、
原kernel/完整cmdline及boot_completed=1，经MSM8960 product guard仅RAM boot一次固定stock。
SHA `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`，
Sending/Booting OKAY（0.214/0.016秒）；新boot ID `ff15961c-84a6-4320-aeec-347413079fb0`。
三种serial433a63de、硬件身份、原kernel/完整cmdline与boot_completed=1全部通过。
累计约60次；fw1候选未dispatch，详见[fw1专题](aries-xnu-fiq-window-device.md)。
证据仅在out，无提权/分区写，保持本地不push。

## fw1单次候选：真机23行RETURN全部通过

同轮stock记录 `ee844ff` 后，重核身份/stock boot ID/完整cmdline与全部预检，
经MSM8960 product guard仅RAM boot一次候选，Sending/Booting OKAY（0.977/0.057秒）。
SHA `e1e5b095000807bdce21497f8ab07ccc11f105116e6710f0f3ba449efd66cf28`，累计约61次。
用户完整照片SHA `2d2a41df4b9332202d3e9ecf87dd5b31ecf5f70bcfc01c329b6c8ecfe5f67e1c`，
照片及转录仅在out。23行全部通过：[fw1专题](aries-xnu-fiq-window-device.md)保留完整转录；
VM1/VMSTATE/PC=0/8/800D8710，stage2，PRE=E CPSR=60000193，SP803E6F00，
MPIDR/E MAGIC=FFFFFFFF/32474944，六raw0，COOKIE31574641/GATE0，
CAN A/B=A55A3CC3/5AA5C33C，ERROR0/STATE4/COMMIT31574652。
root与独立核对相符，本次有界RETURN功能通过；不证明无FIQ/硬件投递或printf可放行。
用户手动恢复及新Android核验尚待，不记作候选自行返回。无提权/分区写，不push。

## fw1用户手动恢复核验：本轮闭环

照片结果提交 `fae56b4` 后，用户确认重启；root只读核验新Android boot ID
`998d3ae3-7a28-4c7f-a91e-89a331bdad86`，与本轮初始及stock均不同。
aries/msm8960/MI 2S、transport/ro.serialno/bootserial与cmdline硬件serial433a63de、
原kernel `3.4.113-perf-gd0a163f`、完整cmdline逐字一致和boot_completed=1全部通过。
证据 `fw1-round-recovery-android.json` 仅在out；记为用户手动恢复，不记候选自行返回。
[fw1专题](aries-xnu-fiq-window-device.md)已同步本次23行通过与恢复边界，
累计仍约61次RAM boot，无提权/分区写/重发，全部提交保留本地。

## rf1 独立前提采样通过上机前验证

从基线 `9fe4603` 重建固定 fw1 后，生成 `aries.xnu_read=rf1`。
候选 SHA-256 为 `d377b1331ef4f81524763448db6b88342d660fb64d9879edb84239f48203c899`。
旧 controller 页与 F guard 保持，独立读取原 printf 的部分调用前提，停止在 vm1 边界。
本轮没有调用日志后端。[32 行判据和拒绝分支](aries-xnu-printf-readiness.md)已冻结。

251 项单测、19 项产物检查、14 组主机重放及 281 个窗口内边界的合成捕获检查均通过。
首次全量测试的两处测试代码问题修正后再跑全量通过。Python 和 shell 语法、
Krait 编译/反汇编、固定 kernelcache 审计、镜像 inspect 及源码摘要核验通过。
本条仍累计约 61 次 RAM boot，尚未操作设备。预算为同轮 stock 和候选各一次。

## rf1 同轮 stock 正对照通过

实现与判据提交 `1998059`。开机前再次核验 aries / msm8960 / MI 2S，初始 boot ID
`998d3ae3-7a28-4c7f-a91e-89a331bdad86` 与 fw1 手动恢复一致。
执行 `adb -s 433a63de reboot bootloader`，经 `tools/fastboot-aries-getvar.sh product`
确认 MSM8960 后，只执行一次 `fastboot -s 433a63de boot out/boot-probe/installed-android-boot.img`。
stock SHA-256 为 `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
Sending 和 Booting 分别为 0.214 秒和 0.016 秒，均返回 OKAY。累计约 62 次 RAM boot。

Android 新 boot ID 为 `705f381c-3e2a-4f9b-8dfc-3a7c4d10494f`。
设备身份、transport 和各 serial、完整 cmdline、内核 `3.4.113-perf-gd0a163f`
及 `sys.boot_completed=1` 全部通过。证据保存在本地 `out/boot-probe/rf1-round-stock-*`。
本条只记录正对照，候选尚未发送。

## rf1 单次候选通过真机 32 行判据

正对照记录 `42cc2be` 后，核对 stock boot ID `705f381c-3e2a-4f9b-8dfc-3a7c4d10494f`、
目标身份和完整 cmdline。执行 `adb -s 433a63de reboot bootloader`，经
`tools/fastboot-aries-getvar.sh product` 确认 `MSM8960`，仅执行一次
`fastboot -s 433a63de boot out/boot-probe/aries-xnu-read-rf1.img`。
镜像 SHA-256 为 `d377b1331ef4f81524763448db6b88342d660fb64d9879edb84239f48203c899`，
Sending 和 Booting 分别为 0.855 秒和 0.058 秒，均返回 OKAY。累计约 63 次 RAM boot。

用户照片 SHA-256 为 `6ca495fa1354cd8133a76e33ef8276b5224eaf19d3a7258525cfbf4c3667f940`。
本地 `rf1-round-photo.json` 和候选发送记录绑定同一镜像 SHA 及同一 stock boot ID。
[完整 32 行转录和判读](aries-xnu-printf-readiness.md#真机照片与判读)均符合冻结判据。
观察器正常结束，`ERROR=0`、`DONE=31524459`，本轮采样前提全部通过。
仍停在 `800D8710`，未调用 printf 或 INIT，未验证硬件 FIQ。

## rf1 手动恢复后 Android 核验通过

[真机照片](aries-xnu-printf-readiness.md#真机照片与判读)归档于 `90c3e9e`。
拍屏后采集的 `out/boot-probe/rf1-round-recovery-android.json` 记录了新 boot ID
`3e5cb9a1-5ee4-4209-898e-25280ac39156`。初始、stock 和恢复三份 Android 报告的 boot ID 互异。
`aries / msm8960 / MI 2S`、transport、ro.serialno、boot serial 和 cmdline 硬件序列号
均匹配目标 `433a63de`。内核 `3.4.113-perf-gd0a163f` 和完整 cmdline 与初始及 stock 逐字一致，
无候选 marker，`sys.boot_completed=1`。按手动重启恢复记账，不能计为候选自行返回。
续接会话复核已有照片及日志，未重发镜像，累计仍约 63 次 RAM boot。

## rf1 照片与默认主机模型的两处差异可独立复现

以 `0d60891` 为基线，固定原镜像和 `90c3e9e` 的照片转录，分别替换主机入口 SP 和
controller 读取的 MPIDR。只改变其中一项就只消除对应一行差异，两项共同输入后 32 行相符。
[四组重放](aries-xnu-printf-readiness.md#拍屏后的主机对照)的窗口均为 281 个边界和 68 次写入。
本次只做主机对照，未改变上机前判据或镜像，累计仍约 63 次 RAM boot。

## prl3 日志与 rf1 观察器无法按现有布局共存

基线 `d5cc38f`。固定 prl3 和 rf1 镜像的回调补丁相同，目标 `813F8100` 在 rf1 已落入
capture 内部。另在独立日志实例中执行 INIT，记录数据页 1024 次清零及一次 MAGIC 写入。
若复用 rf1 的地址，gate 和 23 个采样字段都会被覆盖。详见[代码和数据对照](aries-xnu-printf-readiness.md#日志后端与观察器的两处冲突)。
四项新增测试在内的 255 项本地单测全部通过。上机前的 251 项记录不变。
没有更改镜像或放宽 guard，未操作设备，累计仍约 63 次 RAM boot。

## SL1 前的本地镜像清理

清理前有 51 个 Android 启动镜像。按用户要求移除 48 个旧镜像及 5 个中间文件，保留
installed Android、rf1 回归输入和 SL1 候选。原始 boot 分区、ABOOT 备份、照片和日志不变。
移除前用本机差分或原厂内核解包逐项恢复并逐字节比对，原件共 1,387,042,819 字节。
本地清单在 `out/sl1-image-archive/index.json`。如需重放某份历史记录，可使用
`python3 out/sl1-image-archive/restore.py <清单内相对out的路径>`，校验 SHA-256 后独占创建文件。
差分和私有镜像仅留在忽略目录。未操作设备，累计仍约 63 次 RAM boot。

## SL1 代码和数据隔离后可装入原有八页

代码基线 d2bbca6。候选 SHA-256 为 1d9f7d0504f16ef775139e80f45ecc94a4f0fe78bbde22655703576270091651。
默认 rf1 重建逐字节不变。SL1 的 28 项产物核验和 6 项独立测试通过。
最初按整行连续写入的测试在字节 30 失败，改用实际逐字绘制顺序后，两行的 69,120 次写入地址完全相符。
[专题](aries-xnu-screen-sink.md)记录了新布局和失败路径。未操作设备，累计仍约 63 次 RAM boot。

## SL1 上机判据冻结

实现 01184f2。固定候选 SHA-256 为 1d9f7d0504f16ef775139e80f45ecc94a4f0fe78bbde22655703576270091651。
265 项单测、28 项产物检查、21 组联合重放（627 项检查）和 693 个不同 PC 首次出现时的合成捕获均通过。
嵌套拒绝在关闭 gate 前撤销 COMMIT 的写入已按精确地址单列，镜像未改。原厂和候选均未发送。
[上机前判据](aries-xnu-screen-sink.md#冻结画面)区分 RETURN、采样通过和后端通过。累计仍约 63 次。

## SL1 同轮原厂 RAM 正对照通过

判据提交 6dd2d64。初始 Android boot ID 为 3e5cb9a1-5ee4-4209-898e-25280ac39156，
设备 aries / msm8960 / MI 2S，transport、ro.serialno、boot 和 cmdline 硬件序列号均为 433a63de。
通过 tools/fastboot-aries-getvar.sh product 核得 MSM8960 后，仅执行一次
`fastboot -s 433a63de boot out/boot-probe/installed-android-boot.img`。
SHA-256 为 fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff，Sending 0.214 秒、
Booting 0.015 秒，均 OKAY。累计约 64 次 RAM boot。
首个只读等待窗口已看到新 boot ID d9d50e16-a47b-428f-bda5-18d3ea63680d，尚无完成值。
随后只读复核同一 boot ID 的 sys.boot_completed=1，完整 cmdline、身份、内核 3.4.113-perf-gd0a163f
与初始相同。未重发，绑定候选 1d9f7d0504f16ef775139e80f45ecc94a4f0fe78bbde22655703576270091651。

## SL1 真机 103 字节原版本串显示和回读通过

同轮原厂验收提交 9df4d7c。重新核实 d9d50e16-a47b-428f-bda5-18d3ea63680d、目标身份及完整 cmdline，
通过 tools/fastboot-aries-getvar.sh product 核对 MSM8960 后，仅一次
`fastboot -s 433a63de boot out/boot-probe/aries-xnu-sink-sl1.img`。
镜像 SHA-256 为 1d9f7d0504f16ef775139e80f45ecc94a4f0fe78bbde22655703576270091651。
Sending 0.856 秒、Booting 0.056 秒均 OKAY，累计约 65 次 RAM boot。
用户照片 SHA-256 为 9692b27f2fb1b08d981419eb154bd83741bf8f0701dbcdd08006de31eb3f106e。
[照片判读](aries-xnu-screen-sink.md#真机照片判读)完整 40 行报告和 72+31 字节正文通过，
STEP=6、SENT=MATCH=CHARS=0x67、WRAPS=1、DRAWS=2、L ERR=0、L DONE=314B4E53。
未调用原 printf 或推进到 800D8714。画面未重绘区域仍可见早期字样和底部 FASTBOOT 图案。

## SL1 拍屏后手动恢复 Android 已核验

真机结果提交 53c9c69。用户手动重启后，只读核对恢复 boot ID 为 02bd4f27-a7c0-4ddb-9d53-e98763f1fad5，
与初始 3e5cb9a1-5ee4-4209-898e-25280ac39156 及 stock d9d50e16-a47b-428f-bda5-18d3ea63680d 均不同。
三份报告的 aries / msm8960 / MI 2S 身份、transport / ro.serialno / boot / cmdline serial 433a63de、
原内核 3.4.113-perf-gd0a163f、完整 cmdline 均相同，sys.boot_completed=1，未带候选 marker。
手动恢复不计作候选自行返回，累计仍约 65 次 RAM boot。详见[恢复验收](aries-xnu-screen-sink.md#手动恢复验收)。

## AI1 主线可行性试验，未上机

基线 c978e84。主机结合最小 chosen 输入与非活动低向量副本，原 800D8714、800D8786、
800D879C 和 800DBA0C 可走到 8003CD14。试验用了主机寄存器调整，全 RAM 写 hook
另复现 IT 返回异常。需要独立产物重放，详见 [AI1](aries-xnu-arm-init.md)。
本步设备操作零次，累计仍约 65 次 RAM boot。

## AI1 首版被离线共享页检查否决

实现基线 38ab4c5。首版 SHA-256 为 7ab26889a9852a3814f178eb465f4e23dff0b978718768033f0530f4eaffa1af。
274 项单测与 22 项产物检查通过，独立映射高向量时的 20 组重放也通过。
[共享高向量复核](aries-xnu-arm-init.md#第一版镜像未通过共享高向量检查)发现原 VM 会覆盖异常报告器的两条指令。
未上机，累计约 65 次 RAM boot。

## AI1 修正版通过上机前离线检查

基线 2e126f3。新镜像 SHA-256 为 10a5dac264c6e296f1de41658a3bd2c09899742b2ea0ef07632aab8cbc9b0177。
保留两个 lowGlo 原写，报告器从 +468 跳到 +500。280 项测试、23 项产物检查、20 组共 509 项重放通过。
两组输入故障可经原 panic 走完六行报告，主组到 8003CD14 后完成顶部 32 行报告像素检查。
Python、shell、Krait 交叉编译、八个汇编单元无重定位反汇编、五项固件审计、
原厂与候选 inspect 和两种编译方式的镜像复建均通过。详见 [冻结判据](aries-xnu-arm-init.md#上机前冻结判据)。
本步未操作设备，累计仍约 65 次 RAM boot。

## AI1 原厂对照通过

冻结提交 3e0cbbf。首次 USB 检查未见目标，未对其他设备执行指令。目标重新枚举后，初始
Android boot ID 02bd4f27-a7c0-4ddb-9d53-e98763f1fad5 与 SL1 手动恢复记录一致。
核验 `adb -s 433a63de` 身份和原完整 cmdline 后执行 `adb -s 433a63de reboot bootloader`，
经 `bash tools/fastboot-aries-getvar.sh product` 确认 MSM8960，仅一次
`fastboot -s 433a63de boot out/boot-probe/installed-android-boot.img`。
原厂 SHA-256 为 fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff。
Sending 0.214 秒、Booting 0.016 秒均 OKAY。新 boot ID 为 1b703852-97f8-4f7a-80b8-10d4302c89b0。
复核 aries / msm8960 / MI 2S、transport / ro.serialno / boot / cmdline serial 均为 433a63de，
完整 cmdline 与原内核 3.4.113-perf-gd0a163f 不变，sys.boot_completed=1。
本轮仅放行 [AI1 修正版](aries-xnu-arm-init.md#上机前冻结判据) 10a5dac2…c9b0177。
累计约 66 次 RAM boot。

## AI1 修正版已发送，等待真机报告

原厂对照提交 c445930。重新核对目标与 Android boot ID 1b703852-97f8-4f7a-80b8-10d4302c89b0，
显式绑定 `adb -s 433a63de reboot bootloader`，通过 `bash tools/fastboot-aries-getvar.sh product`
复核 MSM8960，执行一次 `fastboot -s 433a63de boot out/boot-probe/aries-xnu-init-ai1.img`。
镜像 SHA-256 为 10a5dac264c6e296f1de41658a3bd2c09899742b2ea0ef07632aab8cbc9b0177。
Sending 0.855 秒、Booting 0.057 秒均 OKAY，总计 0.921 秒，累计约 67 次 RAM boot。
目前只确认 ABOOT 接受该镜像。[冻结判据](aries-xnu-arm-init.md#上机前冻结判据)尚待照片核对，
未重复发送，手动恢复未核验。

## AI1 外的后续主机探索归档

目标重新连接前，使用主机内存副本和独立测试输入，观察到 91 次原早期映射调用与返回，
以及 vm_mem_bootstrap done 至 clock_init 的标签。补充合成时钟样本后在 80008058 分派前主动停止。
详见 [后续边界](aries-xnu-arm-init.md#候选以外的主机探索)。未改变已发镜像、判据或真机结论，累计仍约 67 次 RAM boot。

## AI1 真机越过 arm_init 尾段，进入 kernel_bootstrap 前段

冻结判据 3e0cbbf，原厂对照 c445930，修正版发送 ae7c407。
镜像 SHA-256 为 10a5dac264c6e296f1de41658a3bd2c09899742b2ea0ef07632aab8cbc9b0177。
同轮原厂 boot ID 1b703852-97f8-4f7a-80b8-10d4302c89b0 与候选发送前记录相符。
用户照片 SHA-256 为 6553ae0cf779877c97ca8459ca21fbc118952fee11b6627beccb8cf1fe77e60c。
[32 行报告](aries-xnu-arm-init.md#真机照片判读)标题、27 项固定值及 4 项关系全部通过。
ERROR=0、STAGE=8，ARM LR=800D87A1、MACH LR=800DBA11，803E6F40−803E6E80=C0，
LABEL=80392F7A、LAST LR=8003CC8F、CPSR=60000193、COMMIT=3149414B。
确认受限 CPU0 到 8003CD14，尚未执行该处的标签调用或后续内存启动。本次照片核验未新增启动，累计约 67 次 RAM boot。

## AI1 拍屏后 Android 恢复通过

照片验收提交 cb19700。显式绑定 `adb -s 433a63de` 两次只读采集，恢复 boot ID
871c78aa-96f8-4a85-97eb-d55b24be3e3c 与初始 02bd4f27-a7c0-4ddb-9d53-e98763f1fad5
和原厂对照 1b703852-97f8-4f7a-80b8-10d4302c89b0 均不同。
三次 aries / msm8960 / MI 2S、transport / ro.serialno / boot / cmdline serial 433a63de、
原内核 3.4.113-perf-gd0a163f 和完整 cmdline 均相符，sys.boot_completed=1，
无 AI1 输入标记。重启方式未独立观察，不计作 AI1 自动返回。没有再次发送镜像，累计约 67 次 RAM boot。

## MB1 先行离线对照

基线 f81097f。原 14G61 的 91 个早期映射后，页描述符队列初始 7008 项，
到 8003EDF2 时剩 7000 项。随机偏移的零值和上界影响分配地址。
[全 RAM 写跟踪](aries-xnu-vm-mem-bootstrap.md#主机对照与被否决的模型) 会干扰 Thumb 返回，
原指令组与定向写跟踪组均到达预定端点。仅主机探索，未接触设备，累计仍约 67 次 RAM boot。

## MB1 首版离线否决

基线 4b9c27c。SHA-256 为 c995e5fd56125b611dd6f9261f41593a5478cea64e50abb38c0d9ed1a2371a7e。
名义 54 组 1458 项通过，额外 [TTBR0 反例](aries-xnu-vm-mem-bootstrap.md#首版实现与被否决的校验)
证明相同 16 KiB 基址掩码会漏检低地址表偏移。该版不能上机，未访问设备，累计约 67 次 RAM boot。

## MB1 修正版已完成离线验收，真机待测

基线 3375877。修正版 `aries.xnu_mem=mb1` SHA-256
`81d0b7647e80a7023737e989980a3008efe56f5ecacf29148a30296d2ae34450`。
原厂对照源仍为 `fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff`。
更正 TTBR0 4 KiB 掩码，保留 TTBR1 16 KiB，已复现两种早期与两种末段拒绝。
293 项单测、28 项产物检查、61 组 1606 项联合检查通过，旧 AI1 20 组 509 项回归通过。
同实例原生 IT 主组确认 91 个早期映射、7008 页入队、末段 7000 页留队，
原 vm_mem_bootstrap done 标签调用后到 8003EDF2，完整 32 行报告像素匹配。
[修正版与上机前冻结判据](aries-xnu-vm-mem-bootstrap.md#上机前冻结判据) 已记录。
首版镜像已删除。设备断开期间仅离线工作，无设备查询、启动或新 boot ID，累计仍约 67 次 RAM boot。

## MB1 同轮原厂 RAM 对照通过

冻结提交 0cb0db9。恢复工作前重新核验 118 个源码/文档与 43 个产物校验和，全部匹配；
293 项单测、Python/shell 语法、Krait 交叉编译、28 项产物复建检查及双像 inspect 通过。
显式绑定 `adb -s 433a63de` 核对初始 Android boot ID
871c78aa-96f8-4a85-97eb-d55b24be3e3c，与 AI1 恢复记录一致。
核验 aries / msm8960 / MI 2S、transport / ro.serialno / boot / cmdline serial 均为 433a63de，
原内核 3.4.113-perf-gd0a163f、完整 cmdline 及 sys.boot_completed=1 全符。
经 `adb -s 433a63de reboot bootloader` 和 `bash tools/fastboot-aries-getvar.sh product`
核对 MSM8960，仅执行一次 `fastboot -s 433a63de boot out/boot-probe/installed-android-boot.img`。
原厂 SHA-256 为 fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff，
Sending 0.214 秒、Booting 0.016 秒均 OKAY，总计 0.231 秒。
新 boot ID 为 5002d8f1-e799-4093-951b-65efad702d19，与初始会话不同，
身份、全部 serial、原内核、完整 cmdline 与启动完成状态全部核验通过。
该正对照仅对应冻结 MB1 候选 81d0b7647e80a7023737e989980a3008efe56f5ecacf29148a30296d2ae34450。
候选尚未发送，累计约 68 次 RAM boot；没有分区刷写或提权操作。

## MB1 修正版已发送，等待真机报告

同轮原厂正对照提交 605fe7f。再次只读核验 Android boot ID
5002d8f1-e799-4093-951b-65efad702d19、aries / msm8960 / MI 2S、全部 serial、
原内核、完整 cmdline 与原厂记录一致。冻结镜像 SHA-256 仍为
81d0b7647e80a7023737e989980a3008efe56f5ecacf29148a30296d2ae34450。
经 `adb -s 433a63de reboot bootloader`，由白名单脚本再次核 product=MSM8960，
只执行一次 `fastboot -s 433a63de boot out/boot-probe/aries-xnu-mem-mb1.img`。
Sending 0.855 秒、Booting 0.058 秒均 OKAY，总计 0.919 秒，累计约 69 次 RAM boot。
发送前已独占落盘一次性 dispatch intent，未重发，也未重新生成启动输入。
当前仅确认 ABOOT 接收。[冻结的 32 行判据](aries-xnu-vm-mem-bootstrap.md#上机前冻结判据)
仍待照片验收，Android 恢复尚未核验，不能据 OKAY 更新真机功能边界。

## MB1 照片确认首次队列第一项链接检查拒绝

接续 d231e8f 的同一次 RAM boot，候选 SHA-256 仍为
81d0b7647e80a7023737e989980a3008efe56f5ecacf29148a30296d2ae34450，
照片 SHA-256 为 29d861855bbf6d186db2ef91f8fc19a016fbc164d50d30a48ad8133fe06c7644。
完整 32 行经两次独立图像核对及原 parser/冻结检查，结果 ERROR=4F、STAGE=3、BAD SLOT=1、COMMIT=0，
未通过完整判据。INIT=8，ARM/KERN SP=803E6F40/803E6E80；RETURNS/PTES=5B，
FIRST/LAST PTE=85445413/8549F413，边界/lowGlo/数组/规模与 FREE A=1B60、WIRE A=14A0 均已检查。
在首次快照的首个描述符 +0 链接比较拒绝：固定条件 [C0016000]=80435A74，
比较 PC 813F8E00、失败分支 813F8E08；实际读值未保存，不能确定根因。
LINKS A=0 与所有后续零字段是未完成或未采样，不能视为真实计数/状态零；没有到达 8003EDF2。
详见 [MB1 照片判读](aries-xnu-vm-mem-bootstrap.md#真机照片判读)。
照片、转录、检查结果保存在 out/boot-probe/mb1。本次判读不新增 RAM boot，累计仍约 69 次。
用户报告已手动恢复 Android 并连接 USB。重新通过 293 项单测、Python/shell 语法、Krait 交叉编译、
候选 inspect 与冻结完整性检查后，以 adb -s 433a63de 只读核验。
新 boot ID eb195014-6e51-4983-a643-a5e8fe34033a，与初始及原厂对照均不同；
aries / msm8960 / MI 2S、全部 serial 433a63de、原内核 3.4.113-perf-gd0a163f、
完整 cmdline 和 sys.boot_completed=1 均通过，候选 marker 未残留。
out/boot-probe/mb1-round-recovery-android.json 已独占保存恢复记录。这是用户手动恢复，非候选自行返回。
无重发、无刷分区或提权，累计仍约 69 次 RAM boot。

## MB1 离线分桶反例确认两桶检查前提不足

承接 0f90eee 的失败现场。原 MB1 镜像 SHA-256 仍为
81d0b7647e80a7023737e989980a3008efe56f5ecacf29148a30296d2ae34450，未修改或重建。
同版原指令从 cache geometry 计算分桶数、mask 与 refill，按 PPN 与 mask 选择队列；
旧主机 fixture 的两次 CCSIDR 读取固定为同一合成值，旧 oracle 和设备 checker 共用两桶前提。
仅改变 selector2 的主机合成 CCSIDR，1/4 桶在首项 +4 报 50/3/slot1；
64/128 桶在首项 +0 复现 4F/3/slot1，actual=80435B74、expected=80435A74。
四组原代码构造的全部 7,008 项队列与描述符均自洽，91 次映射和全部 PTE 检查通过；
原设备 checker 随后拒绝且 COMMIT=0，未续行。完整输入、原指令和精确比较见
[分桶反例专题](aries-xnu-vm-mem-bootstrap.md#队列分桶输入的离线反例)。

296 项单测、MB1 全量 65 组 1,702 项检查和 AI1 20 组 509 项回归全部通过。
跨会话收尾另重跑 16 项 MB1 针对性测试与最终源码的 5 组 177 项定向重放，均通过；
Python/shell 语法、Krait ARMv7 交叉编译、原 kernelcache 审计与既有镜像 inspect 通过。
验证产物为 out/boot-probe/mb1/cache-color-{tests.log,full-regression.json,
ai1-regression.json,counterexamples.json}，独立复核确认同版机器码与报告一致。
这证明检查前提不足，不能证明真机当轮的分桶数或根因，也不能倒填真机未采样的 actual。
下一步应以新候选保存精确失败元组和原代码已有 geometry/mask globals，保留原比较和终止行为。
本步仅离线审计，未访问设备、未生成新候选或一次性启动输入，也无新 boot ID。
恢复核验沿用上一节记录 eb195014-6e51-4983-a643-a5e8fe34033a；累计仍约 69 次 RAM boot。

## MB2 离线验收完成，保留原比较并冻结失败现场诊断

实现 checkpoint 为 3d9e627，MB2 输入标记为完整字符串 `aries.xnu_mem=mb2`。
独立候选 SHA-256 为 04f04f2dd5f440bbb2019c1af3462ecade284faf3e019e2f725026b6deec87ad，
原厂对照源仍为 fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff。
在原 31 字状态后追加三个原 XNU globals、完成标记与失败比较五元组/完成标记，共 42 行。
原 813F8E00/813F8E1C 比较与错误码、失败终止均保持；先保存已有寄存器操作数，
不重读失败内存、不跟随链接、不新增 CP15、GIC 或计时器操作。

313 项单测、最终像 65 组/1,989 项联合检查、28 项产物及逐字节复建检查全部通过。
独立重跑 MB2 的 17 项针对性测试通过。原生 IT 主组、42 行像素与清屏边界、精确捕获写集、
中段/末段失败和 1/4/64/128 桶反例均符合预期；原 guard 继续拒绝多桶反例，COMMIT=0。
AI1 20 组/509 项、MB1 65 组/1,702 项回归通过，旧整像 SHA 和逐字节复建保持。
补齐了仅 MB2 使用的 Y 字形，并修正主机 COMMIT 索引、下屏长度和清屏三指令访问预算。
Python/shell 语法、Krait C 交叉编译、相关汇编反汇编/无 relocation、kernelcache 审计和 inspect 通过。
详细 SHA、布局与判据见 [MB2 专题](aries-xnu-vm-mem-diagnostic.md#离线验收与本轮冻结)，
本地产物位于 out/boot-probe/mb2，固件、镜像和一次性输入均不提交。

本步未访问设备、未发送候选或重发 MB1，累计仍约 69 次 RAM boot。
无新 boot ID，本轮恢复尚未核验；上次 MB1 手动恢复记录为 eb195014-6e51-4983-a643-a5e8fe34033a。
下一步先重新核对恢复路径与身份，进行本轮原厂 RAM 对照和一次 MB2，再分别验收失败诊断、
完整 VM 功能和用户手动恢复；不把主机结果当作真机现场。

## MB2 冻结后连接检查：ADB 空列表，未执行设备启动

离线冻结提交为 0f7c1c6。跨会话再次完成 313 项全量单测（125.496 秒）、28 项复建、
kernelcache 审计、inspect 与语法/交叉编译检查，均通过。
118 个源码及 41 个本地产物已记录校验和，预检摘要 SHA-256 为
1776b6163150fd3533e9ca5598f60108519d62929b6ba2c249120a6b3de8340f。
独立一次性 MB2 记录器先通过本地 validation，随后唯一设备命令
`adb -s 433a63de devices -l` 返回空设备列表，按身份门停止。
未进行目标属性采样、reboot、fastboot 查询或原厂/候选 RAM boot，未生成 dispatch intent。
连接阻塞写入 out/boot-probe/mb2/connection-blocked.json，候选 SHA 与一次性输入未改。
无新 boot ID、本轮恢复未核验，累计仍约 69 次；最近历史恢复仍为
eb195014-6e51-4983-a643-a5e8fe34033a，不能替代本轮重核。
待目标连接后继续原计划：身份/完整 Android 基线 → 同轮 stock → 一次 MB2 → 42 行照片 → 手动恢复核验。

## MB2 同轮原厂 RAM 对照通过

承接 ab4dacf。用户连接目标后，再核冻结预检 118 个源码/41 个产物和候选 SHA，全部匹配；
Python/shell 语法与 Krait C 交叉编译通过，313 项单测和既有联合检查记录保持有效。
以 adb -s 433a63de 核对 aries / msm8960 / MI 2S、全部 serial 433a63de、
原内核 3.4.113-perf-gd0a163f、完整 cmdline、sys.boot_completed=1；
初始 Android boot ID 仍为 eb195014-6e51-4983-a643-a5e8fe34033a，与最近恢复记录相同。
恢复路径已复核，随后独占落盘 stock dispatch intent，经绑定 ADB 重启 bootloader，
白名单脚本核 product=MSM8960，只执行一次
`fastboot -s 433a63de boot out/boot-probe/installed-android-boot.img`。
原厂 SHA-256 为 fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff，
Sending 0.213 秒、Booting 0.016 秒均 OKAY，总计 0.232 秒。
新 boot ID 40a8b6f1-c387-4cfa-8ef1-ded9e260b048；设备身份、全部 serial、原内核、
完整 cmdline 和启动完成状态均通过，候选 marker 未残留。
正对照明确绑定 MB2 SHA 04f04f2dd5f440bbb2019c1af3462ecade284faf3e019e2f725026b6deec87ad。
out/boot-probe/mb2-round-* 已保存初始与原厂报告/发送日志，累计约 70 次 RAM boot。
候选尚未发送，本轮 MB2 真机功能与手动恢复仍未验收；没有刷分区或提权。

## MB2 仅 RAM boot 一次，ABOOT 接收、照片待判读

承接原厂对照提交 9c32497。再次核验冻结镜像/源码/产物、Android boot ID
40a8b6f1-c387-4cfa-8ef1-ded9e260b048、身份、原内核和完整 cmdline 一致。
独占落盘一次性 candidate dispatch intent，经 adb -s 433a63de reboot bootloader，
白名单脚本核 product=MSM8960，仅执行一次
`fastboot -s 433a63de boot out/boot-probe/aries-xnu-mem-mb2.img`。
候选 SHA-256 为 04f04f2dd5f440bbb2019c1af3462ecade284faf3e019e2f725026b6deec87ad，
Sending 0.858 秒、Booting 0.058 秒均 OKAY，总计 0.925 秒，累计约 71 次 RAM boot。
用户已提供照片，尚待冻结 42 行判据验收；ABOOT 接收不改变真机功能边界。
本轮手动恢复未核验，未重发或重新生成输入；无刷分区或提权。

## MB2 照片完成失败诊断：首项拒绝来自 64 桶运行时与两桶检查前提不符

接续 ecc2932 的同一次 RAM boot，镜像 SHA-256 为
04f04f2dd5f440bbb2019c1af3462ecade284faf3e019e2f725026b6deec87ad，
原照片 SHA-256 为 fa9c14a0486c9475fde845d78bfde26f2bc45766b69d784ede2251ba6682e670。
两次独立读图的标题+41字段完全一致，冻结 parser 和失败诊断 13 项全部通过；完整 VM 判据未通过。
原 ERROR=4F/STAGE=3/BAD SLOT=1/COMMIT=0，INIT=8、ARM/KERN SP=803E6F40/803E6E80，
RETURNS/PTES=5B、FIRST/LAST PTE=85445413/8549F413、FREE A/WIRE A=1B60/14A0。
新增 GEOMETRY=40/MASK=3F/REFILL=100/SNAP DONE=32504D53，
FAIL PC=813F8E00/FAIL VA=C0016000/ACTUAL=80435B74/EXPECT=80435A74，
FAIL SLOT=1/FAIL DONE=32444D56，五元组与原失败分支完整自洽。

首 PPN=854A0，原队列选择 `854A0&3F=20`，`80435A74+20×8=80435B74` 与 actual 一致；
旧两桶预期按 `854A0&1=0` 得 80435A74。本轮首项拒绝已定位为检查前提与运行时分桶不符，
不把 globals 当原始 CCSIDR，不倒填 MB1 当轮现场，也不证明全部实际 7,008 项队列自洽。
原停止保留，未进入 B 点或 8003EDF2；后续零字段为未完成/未进入/未采样，不能定因。
原图、转正图、完整转录和检查结果保存在 out/boot-probe/mb2/device-*，照片和判读无新增 boot。
累计仍约 71 次 RAM boot。已告知用户可手动重启，本轮恢复尚未核验，无新增 Android boot ID。
下一步先核恢复，后续动态分桶 checker 须独立离线验证完整队列与损坏拒绝后再做新候选，禁止重发 MB2。

## MB2 拍屏后用户手动恢复 Android 已核验

承接 378483d。用户明确报告手动重启后，先单独重验本轮冻结 validation，
118 个源码/41 个产物、冻结文档及复建/联合检查记录全部匹配；shell 语法与 Krait ARMv7 C 交叉编译通过。
随后仅运行一次性记录器 recovery-report，以 adb -s 433a63de 只读核对：
aries / msm8960 / MI 2S，transport、ro.serialno、ro.boot.serialno 和 cmdline serial 均为 433a63de；
sys.boot_completed=1，原内核 3.4.113-perf-gd0a163f、完整 cmdline 与本轮初始及 stock 一致，无候选 marker。
新 Android boot ID 为 87d25946-a136-4e92-b0c4-a6e0819fcd04，不同于初始
eb195014-6e51-4983-a643-a5e8fe34033a 与 stock 对照 40a8b6f1-c387-4cfa-8ef1-ded9e260b048。
恢复方法记录为用户手动重启，不称候选自行返回。

MB2 SHA-256 仍为 04f04f2dd5f440bbb2019c1af3462ecade284faf3e019e2f725026b6deec87ad，
同轮 stock SHA-256 为 fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff。
两者各仅 RAM boot 一次；本次没有 reboot、fastboot 或新 RAM boot，累计仍约 71 次。
证据为 out/boot-probe/mb2-round-recovery-android.json、mb2/recovery-checks.json，
device-screen-checks.json 已关联恢复记录；未重发候选、未重建输入、未提权或刷分区。
本轮 stock、13 项失败诊断与手动恢复均通过，完整 VM 未通过；保留首项 4F/3/slot1/COMMIT0。
后续独立离线验证动态分桶完整队列检查器及损坏拒绝，再考虑新一轮 stock/候选。

## 动态分桶独立离线验收：完整 A/B 队列通过，发现 B 点批量取页前提

接续 88b0c85；本步只读既有 MB2 镜像
04f04f2dd5f440bbb2019c1af3462ecade284faf3e019e2f725026b6deec87ad。
新增有界 Python 快照检查器，以页号/状态重建所有 free 双向链接与活动桶哨兵，
不跟随捕获指针。主机研究明确跳过 A 点旧两桶观察器、重建被覆盖的 MOVW，
原分配器继续到 B 点 8003EDF2 后停止；不执行旧 terminal，不生成 VM 完成 cookie。

selector2 合成 geometry 为 1/2/4/8/16/32/64/128/0/256 的十组均验收完整 A/B 快照。
原指令确认 refill=4×桶数，固定六页消耗下 1 桶需两批、其余一批，
且本 fixture 未触发 free/reserve 限制，总移除量才为 max(8,4×桶数)。
64 桶 B 点为 6752 free／250 held／6 used，used 下标 6944..6949；
旧固定两桶的“末八页”前提同样不足。此处均为主机合成输入结果，不能倒填真机 B 点。

331 项单测通过（142.969 秒）；新研究 10 组／590 项联合及快照检查、
788 个复制快照损坏拒绝通过。AI1 20 组／509 项、MB1 65 组／1702 项、
MB2 65 组／1989 项全量回归通过，旧整像 SHA 与默认判据保持。
Python 编译、shell 语法、Krait ARMv7 C 交叉编译、kernelcache 审计与 MB2 inspect 通过。
证据位于 out/boot-probe/mb2/queue-study-*，方法、原地址及适用边界见
[动态队列专题](aries-xnu-vm-page-queue.md)。README、MB1/MB2 专题与 AGENTS 同步结论。

无设备命令、新镜像、新一次性输入或 RAM boot，累计仍约 71 次，无新 boot ID。
最近恢复仍为用户手动重启后的已核验 Android 87d25946-a136-4e92-b0c4-a6e0819fcd04，
不是本步新测量。未实现设备 A32 替换观察器，真机完整 VM 未通过；
下一步先独立验收新的动态 A32 检查器与失败保存，再设计新候选，不重发 MB2。

## MB3 动态分桶页队列检查器离线验收与候选冻结

承接 3cc9abd 的运行时分桶主机研究。本步实现设备端 MB3 动态 A32 检查器并完成离线验收与候选冻结；
未访问设备、未重发 MB2、未生成新 boot ID，累计仍约 71 次 RAM boot，最近恢复仍为上一节已核验的
用户手动重启 Android `87d25946-a136-4e92-b0c4-a6e0819fcd04`，不是本步新测量。
本步末尾唯一设备命令为 `adb -s 433a63de devices -l`，返回空设备列表，按身份门停手，
记录于 out/boot-probe/mb3/connection-blocked.json；未执行属性采样、reboot、fastboot 查询或任何 RAM boot。

实现：新增 tools/vm_mem_dynamic.py（42 字段/43 行报告契约、geometry 合约、10 组合法 geometry、
17 组损坏注入规格、模板与页面装配）；shim/aries_xnu_board_timer.S 在原有空洞 813F6000+0x680..0xBCB
加入 XNU_VM_MEM_DYN 动态检查器主体与 16 个逐站捕获桩；shim/aries_xnu_vm_mem.S 仅增加动态接入分支，
将 mb_terminal 的固定“末八项”循环移出 MB3 路径并跳转 813F6680；报告渲染器按 DYN 画 43 行，
字库条件复用 MB2 字形集合。MB3 在 A/B 快照按运行时 geometry 推导 max(8,4×COLORS) 批量，
单遍检查全部 7,008 描述符状态、free 固定字、按 (PPN+index)&MASK 的 free 前驱/后继与活动桶头哨兵、
计数，使用私有尾部暂存 FIRST/LAST/WORK；读仅限 STATE、暂存、描述符数组、活动桶头与固定字表，
写仅限 STATE 与暂存，不写描述符/队头/页表，不新增 CP15/GIC/计时器/MMIO 访问。
错误码 79/80/84..89 的每个可达 CMP 保存 FAIL PC/VA/ACTUAL/EXPECT/FAIL SLOT（=BAD SLOT）与
FAIL DONE=33444D56，SNAP DONE=33504D53；不重读失败地址、不跟随观测指针，保持原错误报告门与终止。
空桶哨兵与 used 单独计数在固定计数下不可达，仅防御性保留。

最终候选 SHA-256 为 f6f1561d3e9b0d51e058f9422eb7d839d8fe92b8733164c9520c0378980f52d5
（27,887,616 字节，输入标记 aries.xnu_mem=mb3，标题 MB3 DYNAMIC QUEUE CHECK，43 行），
同轮原厂对照源仍为 fd2ff865c1c5d781f417c2e8f1707d13992db1ded5ad20c67a7dd950d1ae64ff，
固定原 kernelcache 为 bbc90ec2bd9ce1cc43c6a98b47d39348d63443b5d6c22293f23a1f43bebe4b46。
页面 SHA-256：计时器页 1d717af734acfafa2e56677a19122ec1737cd0074e84750b287ac13e963bc189、
arm_init 控制页 61e7a7f548ae78ec45f651313f112c6aeb6d4eb34d83755c56d3a59ddfa8e90e、
合并报告/VM 页 58b64fc9353ac2c8987008fbdb756d05279945ee74ab8fd2feded4d95c5ad263、
模板页 9a9a13128612818ea668fc22601ae36c464c41f01b46a92f97681909d7bbc754。

验收：345 项全量单测通过（175.651 秒；新增 MB3 合约 7、控制器 4、审计模型 3 项），
AI1/MB1/MB2 与页队列研究全部回归通过；MB1/MB2 旧镜像 --verify 逐字节重建通过，SHA 仍为
81d0b7647e80a7023737e989980a3008efe56f5ecacf29148a30296d2ae34450 与
04f04f2dd5f440bbb2019c1af3462ecade284faf3e019e2f725026b6deec87ad。
真实汇编控制器测试以固件无关 Unicorn 执行计时器页检查器，覆盖 10 种 geometry×A/B 共 20 次快照、
2 组稀疏状态和全部 17 组损坏规格：读/写地址上界、STATE 精确写入偏移集合、描述符与队头零写入、
FAIL PC 反汇编为 cmp r0,r1、操作数一致及几何采样器仅三次读取均通过。
最终像整像联合重放 27 组（10 组合法 geometry：原始 2 桶及合成 0/1/4/8/16/32/64/128/256；
17 组损坏注入覆盖 84/85/86/87/79/80/88/89）共 1,363 项检查全部通过：43 行逐像素绘制与 832 行清屏、
字段与实时独立快照一致、全部损坏按预期错误/阶段/CMP PC/原始操作数进入原错误报告门且无续行。
构建器 28 项检查（含同输入逐字节复建、原 stock kernel/ramdisk/padding、九个 hook、原调用体、一次性输入、
共享高向量/lowGlo、模板与渲染）通过；四个相关汇编单元 0 R_ARM 重定位；
Python/shell 语法、Krait ARMv7 C 交叉编译、kernelcache 审计与镜像 inspect 通过。
证据位于 out/boot-probe/mb3/（tests.log、host-regression.json/log、build-verify.log、inspect.json、
kernelcache-audit.json、preflight.log、preflight-summary.json、汇编 .o/.dis、connection-blocked.json）；
README、AGENTS 与 docs/aries-xnu-vm-mem-dynamic.md 已同步。

边界：本步仅离线候选与判据冻结，真机仍停在 MB2 的 4F/3/slot1/COMMIT0 拒绝；MB3 未上机，不能宣称
真机通过、越过 8003EDF2、完整 vm_mem_bootstrap 或正常启动。下一步待目标连接并正常开机后，
先只读核对身份与完整 Android 基线，再做同轮原厂 RAM 对照、仅一次 MB3 RAM boot、完整 43 行照片判读、
用户手动重启后的 Android 恢复核验；不重发 MB2，不生成复用输入。
