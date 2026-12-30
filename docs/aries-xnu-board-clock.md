# CPU0 board clock / IRQ：离线实现进行中

本步承接已真机通过的 `vm1`（`800D8710`），目标是在 `800D879C` 的
`kernel_bootstrap` 调用前完成 CPU0 callback 安装、原 deadline consumer、
两次分别重装的 DGT PPI17 IRQ，以及持续早期屏幕日志的集中验收。
**尚未生成最终候选，未做本轮设备操作；累计 RAM boot 仍约 43 次。**

## 已完成的离线子步骤

`tools/board_timer.py` 与 `shim/aries_xnu_board_timer.S` 提供独立的 4 KiB
callback 页（VA/PA `813F6000/853F6000`）。固定原版 `803D20B4` 指向
`803EA2B8`，该对象 `+20..34` 六个原始零字全部有 guard；仅写入
clockread/get/set 三个指针，让原 `800D874C..8766` 负责 CPUData 安装。
FIQ handler 与硬件寄存器二元组保持零，不伪装 Apple FIQ 契约。

- get/set 使用 local COUNT 与 MATCH；clockread 仍使用 global COUNT。
- 逻辑单位仍为 raw x4。正的 signed interval 向上除以四，非正数按立即到期，
  最小 raw delta 13；写 MATCH 后要求至少 10 raw ticks 的余量，最多四次重试。
- get 保留 signed 到期语义，乘四溢出时饱和到 int32。
- 不重置 COUNT、不写 CLEAR/ENABLE/CLK_CTL，保留已建立的 DGT epoch。
- DGT clockread 的独立 `XNU_BOARD_CLOCK` 模式在首个硬件样本到 epoch 更新完成
  之间保存并屏蔽 IRQ，最后恢复调用者 I；不假定 FIQ mask 可写。
- 所有失败必须接入集成报告；独立页默认的旧 DGT 报告不显示 board 错误，
  不能把该默认路径作为最终候选。

现有环境 `/tmp/aries-timer-test-venv/bin/python` 全量 **117 项测试通过**，
包含九项 decrementer 用例、IRQ exclusion 与旧模式保持检查。对本地固定
kernelcache 的六字 guard 及原安装指令已独立核验。以上仅是离线软件证据，
不证明 GIC 可访问、中断投递、真实 MATCH 余量或长期时钟服务。

## 集成约束与待验收边界

原 `800D8782` 的 `BLX 80007FC8` 会直接写 CNTV/CNTKCTL，必须替换；
旧 `vm1` 仅保留 `[813F4000,813F6000)` 两页，不能直接续行新增代码页。
集成必须同时处理原 timer-enable 调用、静态 IRQ vector、独立 IRQ stack、
各追加页 ROX/RWNX、实际 source-table 安装与失败报告。

同机 installed Linux 与 ABOOT 二进制确认 distributor/CPU interface 为
`02000000/02002000`，DGT 为 **PPI17 上升沿**，不是电平 ACK/CLEAR 模型。
只用实际 IAR token EOI；mask、clear pending 与 EOI 各自有不同语义。
不修改 group/security 分类，不从 SVC 或 CTLR=1 推断安全世界/FIQ 路由。
继承的 enable/pending/active 状态必须显式检查、隔离或拒绝，不假定 ABOOT 清空。

审计输入：installed Linux SHA-256
`5a50c3142acde06b576b05ba8bf5df2cbfb4a9e973192a32b97a5d80060c18db`；
installed ABOOT SHA-256
`fe8d8bb01f7716b39706219df72603c46a0edc0da727865911ddc0448327c3b6`。
本地详证据在 `out/gic-research/gic-cpu0-contract.md`、
`installed-gic-contract.disasm` 与 `source-manifest.json`；固件和产物不入库。

屏幕 profile 只证明 `89100000` 起 `2A3000` bytes 的 framebuffer ownership。
即使 `902` section 映射更大，也不能在 `902A3000` 之后擅用内存。
集成拟将新增 scratch/IRQ stack 放入已知 XNU RAM 范围、bootstrap table
之前的追加数据页，并将它们与代码页分别设为 RWNX/ROX；最终地址和判据随
可构建候选冻结，在任何设备操作前写入本页。

完整 `arm_init`、kernel allocator/bootstrap、scheduler IRQ、Aries ADT、
独立频率校准、SMP、休眠、驱动与 userland 均不属于本步已验证事实。
