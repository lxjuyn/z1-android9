> 证据目录说明：本报告引用的本地 `*_refs/`、探针及日志相对路径，均位于工作区 `mainline_recon/fuquan_audit_20261130/`；这些原始材料未全部随公共 Git 仓库发布。

# Z1 eMMC / 存储错误路径专项审计（2026-12-01）

本轮只读生产源码、已刷 boot 文件和既有串口日志；未访问设备、未刷写、未挂载或修补任何镜像。新增本报告及 `storage_refs/current_boot/` 中的原样 ramdisk 文本证据。没有把宿主回归通过写成硬件错误路径已经验证。

## 审计基线

- 本地内核：`fork_linux` HEAD `4e88ac1a44be3539e34c480d93d9e91b8fa53f12`。下文内核行号均指该工作树的 `drivers/mmc/host/mtk-sd.c`，除非另注明。
- 实际已刷 #178 boot：`out/r7_boot_hotfix_20261130/boot.img`，6,207,488 字节，SHA256 `eee33a8babca3b24035cd42fe07c3d0a0be370d97370fd4c4415e43e7af2d268`。用现有 `z1_prepare_recovery_boot.py` 的解析函数从 boot 文件提取，不靠源码目录推断板上 fstab。提取文件及哈希见 `storage_refs/current_boot/manifest.json`。
- 实机证据：`mainline_recon/z1_boot_mainline_20261130_232635.log`。本文“LF”指这个文件的物理行号。未捕获更晚设备状态，不能据此声称当前数据分区仍然损坏或永久健康。
- FuQuan 对照：[kernel 固定提交 990c5fc](https://github.com/FuQuan233/android_kernel_aic_a1260/blob/990c5fc2207f0c787fdff75d38ef3c1003768fd9/drivers/mmc/host/mtk-sd.c)，本地副本 `integration_refs/kernel/drivers/mmc/host/mtk-sd.c`。设备仓固定提交为 `4441f8e041d3499d53c94bf49efacdef42a0a6d1`，来源索引见 `REFERENCE_INDEX.json`。

## 结论与优先级

| 编号 | 结论 | 证据等级 | 优先级 |
|---|---|---|---|
| S1 | MSDC reset/FIFO/clock 三处无限等待仍在，reset 可在 hard IRQ 错误恢复中进入 | 源码确定；未证明板上这次复位进入了该路径 | P1 |
| S2 | 软件 timeout worker 缺请求生命周期保护，command completion 也缺请求/命令身份匹配 | 源码确定的并发缺口；实际触发概率与板上复现未定 | P1，和 S1 一起设计 |
| S3 | #178 的 `/system` 不干净卸载后跳过 e2fsck，随后仍以无 journal 的 ext4 挂为 RW | 本次板上日志直接证实；不等于已有实际元数据损坏 | P1，热更新前先补独立校验路线 |
| S4 | `/data` 检查已装入实际 boot 且已经执行，不能再报告为“没有 check” | 实际 boot 与板上日志双证实 | 已覆盖原缺口；保留测试 |
| S5 | `/data`、`/cache` 在 fs_mgr 检查后又被 stage 重复检查一次 | 本次板上日志与触发代码吻合 | P3，启动耗时优化；不是桌面低刷新率根因证据 |

## S1：20 ms DMA 停止保护之后仍可无限卡死

`msdc_reset_hw()` 第 799–812 行，reset 位轮询第 804 行、FIFO clear 位轮询第 807–808 行，`timeout_us` 都是 0。`include/linux/iopoll.h:73,85–119` 明确规定 0 为永不超时；`__expired` 带 `__timeout_us` 条件，寄存器位不翻转就不会退出。这不是“立即超时”。

硬中断调用链已独立核实：

```text
devm_request_irq(msdc_irq)，3976–3977，非 threaded IRQ
  -> msdc_irq，1987–2055
     -> msdc_cmd_done，2043
        -> msdc_auto_cmd_done / msdc_recover_hw，1441 / 1512
     -> msdc_data_xfer_done，2045
        -> DMA STOP / DMA inactive 各最多 20 ms，1756–1766
        -> msdc_recover_hw，1783
           -> msdc_reset_hw，822
              -> MSDC_CFG_RST / FIFOCS_CLR 无限轮询
```

第 1999–2010 行只在读取/清中断及保存 mrq/cmd/data 快照时持 `host->lock`；第 1736–1748 行的数据完成所有权检查也在 DMA 停止及 reset 前释放锁。因此准确问题是 **hard IRQ 内无限等待**，不能误写成这里“持自旋锁无限等待”。外层 IRQ 最多 1000 轮只约束外层，无法截断嵌套轮询。

5 秒 `req_timeout` 同样不是后备保证：该工作项不能抢占同 CPU 的 hard IRQ，且 completion 已将 `host->data` 或 `host->cmd` 清空；另一个 CPU 上的 timeout 也没有能力使已卡死的 reset 返回。`msdc_request_done:1411–1412` 的二次恢复也调用同一无界 helper。

另一个无界点是 `msdc_set_mclk:1167` 对 CKSTB 的等待。此时 `MSDC_INTEN` 已在 1100–1101 保存并清除；无限等待既不返回错误，也到不了 1174 的恢复中断。这是时钟配置调用链的阻塞风险，不必宣称它必在 hard IRQ 内发生。

FuQuan 对照为 `mt6572_compat.poll_timeout_us=20000`（535–540），reset/FIFO 使用 1 us 间隔和有限超时（769–785），CKSTB 失败恢复 INTEN 并返回（1101–1106）。但其 reset 仍是 `void`，失败只打印后继续，不能直接复制后声称整个请求恢复安全；本地 `msdc_set_mclk` 已是 `int`，对照树的返回类型也不一致。

修复应限定合适 compatible，为 reset/FIFO/clock 定义有界等待与返回错误，明确失败后停止新请求、完成原请求以及 DMA 内存释放顺序。**不能仅把 0 改成 20000 后，无论 DMA 是否仍活动都 unmap/free buffer**。本地 `msdc_request_done:1422–1424` 会释放数据映射并通知上层；控制器未确认静止时必须有经过验证的隔离/复位策略。

这证明可导致 I/O 卡死的代码暴露面，未证明 #178 的瞬间进入 Preloader 由它触发。当前审阅日志中没有匹配的 DMA timeout/CRC 错误现场，不能用源码差异替代复位证据。

## S2：Nov 29 数据 completion 修复没有覆盖命令和软件超时所有权

11 月 29 日 `f615aecec` 保留了有价值的修复：数据完成第 1737 行在锁内比较 `host->data == data && host->mrq == mrq`；第 1743–1746 行先撤销数据所有权并屏蔽数据 IRQ；第 1768–1771 行合并 late error；第 1777–1795 行避免完成位掩盖 DMA/CRC/STOP 错误。这些不能回退。

剩余缺口：

1. `msdc_request_timeout:1883–1896` 反复直接读取 `host->mrq/cmd/data`，在 `if` 与随后 `->cmd->opcode`、`->blocks` 解引用之间没有锁或生命周期保证。
2. `msdc_request_done:1404` 使用 `cancel_delayed_work()`，不会等待已经运行的 worker。第 1419 行清空 `host->mrq`，第 1424 行把请求交回 MMC core。因此 worker 先看到非空指针、再被完成 IRQ 打断、恢复后重新解引用空指针/已交还请求，是源码允许的交错。
3. `msdc_cmd_done:1438–1443` 在获得命令所有权之前先读写 `mrq->sbc`，甚至会调用 reset；第 1450–1453 行只检验 `host->cmd` 是否非空，未核对传入 `cmd` 和 `mrq` 身份。迟来的旧超时/旧快照不应撤销新命令所有权。数据路径的身份检查不能保护 worker 进入函数之前的日志解引用，也不能替代命令路径检查。
4. `msdc_start_command:1580–1582` 与 `msdc_start_data:1320–1323` 会更新活动对象并重排同一个 delayed_work。仅补 `READ_ONCE` 或仅取一次局部指针，不能给旧请求延长生命，也不能区分前后命令代次。

修复方向：统一 IRQ 与 timeout 的请求/阶段所有权，锁内验证身份并取得唯一完成权；在取得所有权之前不解引用可能已经归还的对象。给 timeout 明确的目标代次和完成协调，必要时由统一工作项做恢复。不可在 hard IRQ 中直接换成 `cancel_delayed_work_sync()`，也不能从当前 timeout 工作项同步取消自身。需覆盖 CMD、SBC、STOP、DATA 阶段，不只覆盖数据函数。

当前 boot 明确 `mtk_sd.z1_disable_emmc_hsq=1`（LF689），驱动确认 eMMC HSQ disabled（LF871）；上述普通 IRQ/timeout 风险不依赖 HSQ。不要拿启用 HSQ 时的重入场景冒充本轮设备运行状态。

## S3 / S4：实际 #178 文件系统检查情况

实际 boot 的 `fstab.z1` 已原样提取：

```text
/dev/block/mmcblk0p4 /system ext4 rw,noatime wait
/dev/block/mmcblk0p5 /cache  ext4 noatime,nosuid,nodev wait
/dev/block/mmcblk0p6 /data   ext4 noatime,nosuid,nodev wait,check
```

文件开头“尚不加 check”的老注释已经过时，但实际 `/data` 条目是 `wait,check`，不能只读注释。`init.z1.rc:6–11` 在 `mount_all` 后执行 `--storage-only`，并等待 `sys.z1.storage_ready=1`，然后才放行 post-fs/post-fs-data。实际 stage 脚本第 286 行的检查对象只有 `/data` 和 `/cache`。

`/data` 原缺口已经覆盖：

- LF1134–1140：不干净卸载、journal replay，随后卸载。
- LF1141–1154：实际运行 `/system/bin/e2fsck` 并完成 Pass 1–5。
- LF1156–1157：成功 RW 挂载。
- LF1273–1280：stage 再次卸载检查，**明确 `e2fsck rc=0`**，重新核实 RW 挂载；LF1286–1288 放行 storage gate。

`/cache` 同样有完整检查和 stage `rc=0`（LF1116–1132、1281–1284）。没有依据把 11 月 5 日 `ext4_free_inode: bit already cleared` 或旧 `Aborting journal` 说成 #178 当前持续发生的问题。检查成功只描述该次启动时点，不保证之后突然断电无影响。

`/system` 则有直接证实的缺口：

- LF1097：`was not cleanly shutdown`。
- LF1099–1103：未检查告警，临时挂载后又卸载。
- LF1104：`Not running /system/bin/e2fsck ... (executable not in system image)`。
- LF1105–1107：再次告警，然后 **r/w without journal** 挂载成功。

同一启动稍后对 cache/data 成功执行了该绝对路径，故不能据 LF1104 误判打包器遗漏 e2fsck。结合先卸载 `/system` 再执行 `/system/bin/e2fsck`，强烈支持“检查程序依赖正在检查的分区”的启动依赖问题。stage 使用 `/system/bin/sh` 和 `/system/bin/e2fsck`，目前也没有检查 system 的分支，不能直接把 system 加进这个循环就修好依赖。

无 journal 的 RW system 在持续热更新、意外断电场景下缺少 journal replay 保障；“不干净卸载”本身不等于已经损坏，更不是 eMMC 介质坏块证据。建议先建立不依赖被检查 system 的离线/恢复环境检查路线，再考虑 system 默认只读、短时间受控更新或已校验的 data overlay。boot 只有 6 MiB，上述 boot 仅余 83,968 字节；不能把大体积动态 e2fsck 及依赖直接塞入 ramdisk。

FuQuan 的 fstab 使用 by-name 分区、只读 EROFS system、独立 vendor 以及 userdata check；其 boot 分区配置亦与本项目不同。它能作为只读系统设计参考，不能原样覆盖现有 MBR/EBR、900 MiB ext4 system 与 6 MiB boot 布局。LF978 的 p6 超出设备末尾截断告警应独立核对旧 MBR 的末分区约定，不能仅凭该告警认定文件系统已经损坏，更不能擅自照抄 GPT 重新分区。

## S5：重复 fsck 是可测的启动开销，尚不能解释运行时低帧率

提取出的 stage 脚本 `fs_needs_repair:197–200` 只要整个 dmesg 中存在当前分区的 `recovery complete` 就要求再修复。它未区分“journal replay 之后 fs_mgr 已成功检查并重挂载”的顺序。因此上面的 fs_mgr 检查完成后，stage 仍对两分区运行 `e2fsck -f -y`。

LF1287 记录 storage-only 共 5.77 秒；这包括 shell、检查、挂载与属性等待，不能把全部时间精确归为重复 fsck，也不能把它解释成启动后持续低刷新率。优化应让检查结果按同一次 mount/check 代次可追踪，保留失败时不放行写入的机制，不能简单删掉检查。

## 本轮验证及缺少的测试

重新执行 `z1a9_gpt/tests/test_z1_mtk_sd_dma.py` 中现有 `test_actual_completion_error_matrix()`：**49,152 组合加边界项通过**。系统 Python 没安装 pytest，故通过 `importlib` 导入原测试函数、`TemporaryDirectory` 传入其 `tmp_path`，调用原测试自身的 C 编译和断言；不是改写简化测试。

该测试从实际驱动提取 `msdc_data_xfer_done`，但用立即返回的桩替代 `msdc_recover_hw`，自旋锁也为宿主无操作桩。因此它验证数据错误矩阵、重复/陈旧数据完成，不验证 S1 reset 卡死、S2 真 IRQ/worker 竞争。全套已有 295 passed / 3 skipped 也不能自动覆盖这些遗漏。

建议后续按此顺序验证：

1. 先在宿主 MMIO 故障注入中覆盖 reset 不清、FIFO 不清、CKSTB 不起、DMA stop 不清；验证有限返回、错误上报、没有继续写新命令、没有活动 DMA 期间释放缓冲区。
2. 同步建立 IRQ / timeout 交错测试：worker 读状态时 IRQ 完成、旧命令完成与新命令开始、CMD→DATA→STOP 转换、重复 timeout；要求一次完成、无旧指针解引用，且恢复的目标请求没有串代。
3. 保留现有 49,152 组合矩阵；合入后重编 kernel/依赖模块并核对 vermagic、boot 尺寸。MMC 本体修复是 boot 变更，不需要因该修复重刷 900 MiB system。
4. 供电和设备恢复可用后，先只读取板上挂载、分区边界、错误统计与实际生效镜像信息；再在独立恢复环境中检查未挂载 system。先保留镜像或分区证据，再决定是否修复；不在线对已挂载文件系统跑写入式 fsck。
5. 在受控供电下做读取/临时文件校验及正常重启；收集 eMMC 错误和 fsck 退出状态。是否覆盖到异常掉电恢复，要单独给出实测证据，不能用一次正常启动代替。

本轮没有修改生产代码，也没有完成上述新故障注入或板上验证。报告中的 S1、S2 是待修代码问题；S3 是已观察到的恢复覆盖缺口；S4 是已核实生效的既有修复。
