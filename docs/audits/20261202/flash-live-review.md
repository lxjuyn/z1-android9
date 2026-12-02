# Gemini 刷写与 #181 实机日志独立复核

核查时间：2026-12-02 20:46–20:50 CST。只读检查现有日志、产物清单、分块传输记录、原厂分区表备份与内核分区代码；未操作设备、未启动串口/刷机、未修改源码或提交 Git。

## 1. boot 与 system 确实已刷，旧交接的“仅离线未刷”已过期

主证据 `mainline_recon/flash_boot181_sys_soundfix_20261202.log`：

- 第1行确认刷写进程 uid=0。第4行目标为 #181 boot，6213632 B。
- 第15–18行：第一次预擦除打印 `Formatted sector 84992 with sector count 12288`，却被脚本以 `rc=0, 已连接或状态未知` 判为失败。
- **实际回滚文件是 `1/boot.img`（原厂）**，见第5、18、22行，随后读回前6291456 B一致。不是聊天里概述的“先回滚 #178”；包内 rollback.boot.img 与实际这次脚本第三参数不可混淆。
- 第二次写入完成后，第52–54行记录完整分区读取，前 **6213632 B** 与目标镜像相同。这证明目标镜像长度内逐字节一致；不应额外称剩余分区尾部也与目标“整包”比对过。
- 第56–59行固定 system_soundfix 及其 SHA；第60–97行，19块均首次传输即读回一致；第98–99行最终成功，总计 **943718400 B**，SHA256 `64f7912217a619476d539e4e76f8a92a24db616670f00330632c08c527b6fee1`。

交叉证据：root权限目录 `mainline_recon/flash_chunks/20261202_180502_write_b0ec_wss/` 有38份传输日志（19写+19读）及 manifest/result。此次用现有 `tools/z1_chunked_flash.py::transfer_succeeded` 对38份日志逐件严格重解析，全部通过；manifest 固定 android offset=0x4340000、size=943718400、上述整包SHA；`result.json` 为 `ok:true, verified_bytes:943718400`，状态文件 `complete:true, verified_count:19`。这是对历史刷写记录的复核，不是本轮重新读设备。

boot 产物：`out/z1_next_candidates_20261202/B_hwc_fast_power_mitigation_chargerfix/boot.img`，SHA256 `7d9276a81b4c399cc4803c0b2d15a35facd133807cde9627ecdb6cc9718bff87`。目录 manifest 仍写 `HOST_VERIFIED_NOT_FLASHED / board_tested:false / system_image_written:false`：它是构建时状态，**没有随之后实际刷写更新**。此处 system_image_written 只能描述该 boot builder 未写 system，不能用于否认后面的独立 system 刷写。

## 2. #181 已在设备执行，充电交接行为改善，但未证明正常开机完成

下列行号都指 `mainline_recon/z1_boot_mainline_20261202_180331.log`（5446行，最后捕获时间19:03:31）。前19行是开始抓包时前一轮系统的离线充电拔线关机尾巴，不算新的 #181 启动。

| 段 | 证据 | 已证事实 / 终点 |
|---|---|---|
| 新启动1，离线充电 | Linux #181：477；LK mode8/OAM：689；charger PID1：698 | 682–685：CON6=0043，充电 ENABLED 并保留 LK handoff，BATSNS4343mV。到858ms附近后串口转 Preloader759；后续powerKey=1（762–763）。无充分证据分辨该早期切换是否人工按键，不能一律称自发掉电。 |
| 新启动2，Android，外部供电 | Linux #181：1314；LK mode0/OAM supplied1：1527 | 1519–1522保留充电，BATSNS4344mV。正常走过stage、bootanim，最后 Android 行为是211.164663s BT_open（2602）与211.165663s vcn18告警（2603），随后 Preloader2634。没有 boot_completed 记录。 |
| 新启动3，离线充电 | Linux #181：3225；LK mode8：3438 | 3430–3433仍保留充电。13.398s记录CHRDET变0（3482），charge UI明确请求关机（3485），16.811s `reboot: Power down`（3487）。这是可见的软件关机路径，不应归入“全部均瞬时UVLO”。物理线是否真拔由用户说明，软件只看到了CHRDET下降。 |
| 新启动4，Android，纯电池 | Linux #181：4011；initial online0：4214；LK mode0/supplied0/OAM：4220 | 充电未接，BATSNS3633mV。53.370678s启动bootanim（5324）；**最后内核时间是96.485395s**（5325），随后 Preloader5356，最终 `[PLFM] Unknown boot! / [RTC] pl_power_off`（5417–5418）。不能说“53.37s刚起bootanim立刻复位”。 |

本文件没有 `sys.boot_completed`、成功执行的 `z1_pm_guard`/`z1pm`标记、kernel panic或Oops。没有panic输出本身不能定位断电根因，也不能排除未捕获的其它故障。第二段最后打印BT_open及vcn18告警只能确定时间相关性，不能独立证明BT浪涌或UVLO。

#180对照 `z1_boot_mainline_20261202_172936.log`：1905–1911显示CON6=0043被锁存fault0x2并关闭handoff、BATSNS3309mV；#181上表对应保留handoff。可认定**早期充电行为改变且现场日志吻合修复方向**，不能据此宣布剩余开机复位已解决。#180该Android段的最后内核时间为36.186755s（2920），不是聊天所写的35.35s。

## 3. 限峰候选确实没有保护启动期

#181实机第2207–2208行（32.95–33.30s）：CPU ceiling1300000/floor806000、GPU performance416MHz；纯电池段4978–4980再次相同。故包名/experiment中“CPU<=1001MHz、simple_ondemand”不能当已从冷启生效。该日志未到boot_completed、也未见pm guard成功标记。

HWC/音频文件部署则有实证：2113/2161/2213确认 hwcomposer 为 `ce2bbadb0e2616c608e4e4194f1438a274b343210cd8c7e384c6068d149e59a7`，2166–2173确认audio HAL `0a2c5eaf2d39763f63ab46fc37624ff95c0a31b84986a2bc0c5996e8b428a338` 安装至三个目标。仅证明文件部署，不是稳定性、声音页可见控件或新HWC稳态性能验收。

## 4. `/data`目前仍不能写成“已完全修好”，原故障现场已被后续恢复改变

12/1故障有原始证据：`z1_boot_mainline_20261201_182629.log:4864–4865` 为PA计数错误与journal abort，4884含 `emergency_ro`。

#181第二段：p6先在11.166s完成journal recovery（1704），再运行fs_mgr e2fsck（1709–1722）；stage又以“journal replay -> REPAIR”路径检查（1842–1846），rc=0并验证RW。p5也通过同类流程（1850–1854）。纯电池段4620–4627同样rc=0/RW。**日志里的REPAIR是stage分支名称；rc=0本身不代表修复了错误，更不证明未来不会再次损坏。** 本份 #181 日志没有新的EXT4-fs error/emergency_ro，但观察窗口未达到稳定开机。

这说明12/1的故障后原盘状态已被多次journal replay、fsck及stage写入改变。现在再导出的只能是现状态，不能再标成12/1故障瞬间原件。此次按文件名搜索out/bridge_backups，未找到可认定完整故障p6导出的镜像；这不等于穷尽检查了所有历史文件。交接应继续要求在进一步修改前保全当前数据；若重现错误，先保全新故障现场再自动恢复。不要对已挂载data运行修复fsck或强制remount,rw。

## 5. p6 `extends beyond EOD, truncated` 是原厂表几何边界问题，不能独立当新损坏证据

警告在#181四段都出现（725、1658、3474、4347），其size为4292549119个扇区，即 **0xffdb19ff**，不是字节。

独立只读解析仓内原厂备份 `1/MBR` 与 `1/EBR1` 的前512B（均55aa）：

- MBR扩展分区：start=0x400、sectors=0xffffffff；system项start=0x1ba00、sectors=0x1c2000。
- EBR1第二项：type0x83、start=0x24e600、sectors=**0xffdb19ff**，恰与警告完全一致；0x24e600+0xffdb19ff=0xffffffff。

本地 `fork_linux/block/partitions/core.c:549–563` 会在from+size超过设备容量时，令新block分区size=capacity−from；不会按这个超大宣称长度创建越界block设备。故该警告可由已有原厂EBR长度直接解释，不足以证明最近刷写损坏分区、物理eMMC坏或PA错误就是此处导致。

这也不是“无需再查”的结论：PMT/DA偏移、Linux逻辑LBA、设备容量和ext4超级块几何仍须现场配对，不能混用历史scatter与PMT范围。日志e2fsck报告646336块，若4KiB/block则为0x9dcc0000 B；块大小仍应由超级块确认。本次未改分区表。

## 6. 当前进程与未完成事项

20:46–20:50只读ps未发现实际运行的mtk.py、flash_with_retry、z1_chunked_flash或z1_capture_mainline（过滤掉本检查命令自身）。#181捕获文件结尾明确 `capture_end=2026-12-02T19:03:31+08:00 / script_exit_status=0`（5444、5446）。因此聊天“后台串口仍在运行”已经过期；不能沿用旧task号当活跃进程。CH340 by-id节点在20:46存在，只证明USB-UART适配器在位，不证明Z1已通电或当前运行状态。

Gemini已实际完成：#180/#181出包；#181+声音页system刷入并历史读回验证；#181充电交接改善日志、HWC/音频部署证据。

尚未完成：稳定越过boot_completed、冷启/纯电池/接电对照、早期频率限峰真正生效、声音页可见控件与高音量对比、HWC帧率收益、复位根因隔离、当前p6数据保全及新错误复现观察。维护boot仍未见刷写或板验日志。最终“全同步早期限峰新版”截至本审查未从所查产物中获得新的已刷证据。
