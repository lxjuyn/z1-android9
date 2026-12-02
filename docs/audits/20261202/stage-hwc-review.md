# Gemini HWC / 启动策略交接核查（2026-12-02）

审查范围：只读当前源码、Git、#181 boot 内容及已有串口日志；未操作设备、未构建、未运行性能测试、未提交 Git。本报告不判断 PMIC 复位的物理根因。

## 可写入交接的八项结论

1. **Gemini 的 HWC 改动确实已提交并编成候选。** `z1a9_gpt` 的 `8f9bf082f5efd40cf66e2e4907286e05ad13be59`（2026-12-01 20:49:55）改了 HWC 主实现、fence 测试及部分驱动 mock；后续 `67b2de686ad7d8b6e8e39516f9b6f69f03437279` 只改充电测试，没有修改早期启动策略。当前 `scripts/z1hwc2/z1hwc2.cpp` SHA256 为 `918a73933caecf13b47398505c19131439a960bdffc50fb4287a7aa2502863d0`，与 `bridge_backups/products/products_hwc_nonblock_cache_20261201_204916/manifest.txt:34` 相同。候选 HWC 为 162048 B，SHA256 `ce2bbadb0e2616c608e4e4194f1438a274b343210cd8c7e384c6068d149e59a7`。

2. **NONBLOCK / 空损区域缓存是具体实现，不能称作已完成“卡顿根治”。** `z1hwc2.cpp:1457` 的 `commit_with_fence()` 保持 modeset 同步；普通提交添加 `DRM_MODE_ATOMIC_NONBLOCK`，最多四次 `-EBUSY` 500us 重试后一次同步回退。`:1570` 起判断仅单个 `[0,0,0,0]` rect 为空损区域，`:1591` 和 `:1603` 验证缓存句柄/fd/几何/格式，`:2018`、`:2062` 与 `:2090` 维护 damage、acquire fence 与脏状态，`:2811`、`:2902` 计 `copy_skipped`。Git 中有针对这些生产函数的 mock 回归，本轮未重新运行这些测试；用户贴出的 10/22/59/15 通过数不能替代本次板测。

3. **新 HWC 已被 #181 实机安装，但性能验收还没有。** `mainline_recon/z1_boot_mainline_20261202_180331.log:2113` seed 新 SHA，`:2161` 安装到 `/vendor/lib/hw/hwcomposer.z1.so`，`:2213` identity 报同 SHA，第二轮 `:4892` / `:4985` 再次确认。日志中没有 `copy_skipped`、新一轮 `z1hwc2_metrics` 或帧率/稳态 CPU 数据，不能证明实际跳过比例、异步提交耗时或卡顿改善程度。旧版累计 commit/copy 均值是优化动机，不等于已经定位全部卡顿来源；也不能只把两个均值相加就声称整个 60Hz 预算被固定占满。

4. **最关键的“早期限频前移”尚未实现到当前源码或 #181 包。** 独立用 Python `struct` 解 Android/MTK 长度、`gzip` 解 ROOTFS、手动解析 newc（没有导入 builder helper），从 `out/z1_next_candidates_20261202/B_hwc_fast_power_mitigation_chargerfix/boot.img` 反解出：

   | cpio 记录 | bytes | SHA256 |
   |---|---:|---|
   | `z1stage_boot.sh` | 34418 | `3b0f12a04d4f8d8dc062759eff65128a04acafb138c20970815415719f122600` |
   | `init.z1.rc` | 7070 | `dc08c8279e9c48dbc2996f40e4608d232dc9d87b85686ef27c4fbbc750812288` |
   | `z1_pm_guard.sh` | 3371 | `9a063a67d6ac9a8398fad2816fbfe89ef415287379435e213aab286388c44b33` |

   包中的 stage 与当前 `scripts/z1deploy/z1stage_boot.sh` 逐字节相同；其 `:688–745` 仍将 CPU max/min 写为 1300000/806000、GPU 写为 performance/416000000。包内 `init.z1.rc:83–85` 仍只在 `sys.boot_completed=1` 后启动 `/z1_pm_guard.sh`。当前 #181 manifest `:17–20` 也只列 HWC、audio HAL、pm_guard 三条 cpio 替换，没有 stage/init。`out/z1_next_candidates_20261202/` 目前只有这份 18:02 的 #181 包，没有可证明的“早期策略修复后新包”。

5. **上述时机问题有实机证据，但“提前降频就必不复位”尚无对照。** #181 日志 `:2207–2208` 在 32.95–33.30s，及 `:4978–4980` 在 30.32–30.68s 明确读回 CPU max1300000/min806000、GPU performance416MHz。整份日志没有 `[z1pm]`，也没有 `sys.boot_completed=1`，因此本轮不能称“降频方案已经生效并失败”；应称它尚未跑到执行点。后续候选若前移，需要从最终 boot 反解并在 bootanim/BT 前读回实际节点，才有资格做因果对照。

6. **pm_guard 三项缺口及动画竞争仍在。** 包内 pm_guard 与 `out/z1_next_candidates_20261201/artifacts/z1_pm_guard_power_mitigation.sh` 逐字节相同：`:19–25` 只设置 CPU max，不改变 stage 拉高的 min；`:34–39` 仅写 autosuspend_delay_ms，没有写 runtime-PM `control`；`:46–50` 默认动画 1.0，与 stage `:662–671` 的 boot_completed 后动画0.5后台任务竞争。注意，“必须额外写 control=auto 才能 runtime suspend”不能只靠脚本缺该写断言，仍需核实际内核默认状态和板端 `power/control`；当前能确定的是脚本未显式设置或验证它，非证明实际默认一定为 on。

7. **GPU watch 双零是现存脚本 bug；未修，且不能据此归因整机掉电。** `scripts/gpugate/z1_gpu_watch.sh:108–111` 的 `grep -c ... || echo 0` 在无匹配时输出 `0\n0`，`:134` 存入 base，`:163` 用于算术，POLL=5。#181 日志 `:2450–2451`、`:5214–5215` 确实出现 baseline=0 后孤立0；`:2522`、`:5272` 对应 daemon status1。当前工作区文件未改、mtime 仍 11/08，Git没有新修复。现有输出与算术错误路径相符，但没有现场错误堆栈；不能把这个子进程退出写成整机复位根因。stage `:652–655` 仍停止 heartbeat 等八项诊断服务，后续 action 又重启部分，关键窗口遥测连续性仍待整理。

8. **Gemini 候选说明存在陈旧/错误元数据，接手要看实际证据。** #181 manifest 的 `HOST_VERIFIED_NOT_FLASHED`、`board_tested:false` 是构建时快照，已不能描述后续安装日志；应由刷写报告与启动记录另标实际状态，不直接改历史构建事实。`out/z1_next_candidates_20261201/README.md:6` 还写了一条错误的维护 boot 完整 SHA（虽前缀相同）；本轮实际维护 boot SHA 为 `4d9f80fda13826b1e48124e2dd03ed0966ca09aed733e6e6e470f6b1fe077427`。后续须按实际文件与封存 SHA 核对，不复制该 README 的错误全长值。包中 init7070B 与 `z1a9_gpt/rootdir/init.z1.rc` 的工作副本也不同；要统一基线前先保存真实 cpio，不直接以源码副本覆盖。

## 当前交接边界

## HWC 累计均值的证据边界（补核）

原始数据来自同一份 `mainline_recon/live_validation_20261201_182629/mute-locksound-and-snapshot-recovered.raw:81–107`，版本为 `2026-11-23-r25-wake`、opened_ms=42604。present_calls/ok 和 commit_calls/ok 均10338、错误0；copy_calls却是10351，copy_wall_ns=51587224647，copy_cpu_ns=51571844966，commit_wall_ns=97919903333。其均值分别约4.984ms/次copy、9.472ms/次commit；按10338次present均摊copy是约4.990ms，总计约14.462ms/present。

这些数确实是同一次dump的累计计数，并非凭空拼接，但不提供逐帧分布、deadline miss、稳态窗口、CPU/GPU生产阶段或实际面板vrefresh。尤其该样本 `device_only_frames=10338`、`client_frames=0`，不能拿它证明“每帧同时复制client_target和全部DEVICE图层”。同步commit的等待时间也不是CPU计算时间；相加后的wall均值不能直接推导“14.5/16.67已经占满帧预算，所以卡顿根因已确定”。需新旧同场景差分采样、p95/p99帧时间/丢帧与CPU，再判断获益。

NONBLOCK不是 `DRM_MODE_PAGE_FLIP_ASYNC`：当前代码没有启用ASYNC flag，依旧通过OUT_FENCE_PTR和 `z1_present_display():2744` 的 `complete_commit(h,100)` 在重用/改写scanout前等待上帧完成，`:3043–3076` 保留fence与资源生命周期。不能把它描述成取消同步保护或必然消除所有vblank等待；实际收益尚未板验。

另核运行副本分裂：`tools/flash_result_parser.sh:8` 已新增preloader空等白名单，而 `z1a9_gpt/scripts/flash_result_parser.sh` 从该行开始不同，后者mtime仍11/30。本报告只记录差异，没有修改或同步这两个文件。

已做：HWC NONBLOCK/空损缓存代码、相关回归代码和编译产物；Candidate A/B 和 #181 构建；#181 HWC SHA 实机安装证据。

未做完：早期限峰实际实现/出包；新 HWC 受控帧时间/CPU/画面正确性与缓存命中率验收；gpu_watch 双零修复；动画与诊断服务时序统一；错误 README SHA、历史 manifest 与现机状态的交接澄清。

建议接手先从实际 #181 ramdisk 出发构建唯一版本源，修复并反解验证早期策略，同时保留原策略对照。需先按主会话的数据保全计划处理既往 `/data` emergency_ro。不要用新一轮整机复位末行或未执行过的 pm_guard 解释物理原因；供电归因与充电寄存器边界由独立 power 审查另核。
