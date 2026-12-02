# Z1：Gemini 工作核查与接手文档（2026-12-02）

> 后续进展（21:20）：GPU计数、刷写判定与CPU早期策略已有新提交；CPU候选已离线审查但未刷，实机症状仍未验收。最新入口见 [串口迭代记录](Z1_LIVE_ITERATION_20261202.md)，本文继续保留Gemini核查时快照。

本轮用户要求先交接，再核对 Gemini 实际做了什么、发现了什么。本文按 **2026-12-02 20:46–21:00 CST 的本地源码、产物、历史刷写记录与串口日志**整理；不是新一轮设备测试。工作区根为 `/home/lxj/claude/6572`。本轮仅只读审查、宿主回归和文档落盘，没有向串口发送命令、刷机或修驱动。

## 先读这八条

1. **最后有刷写和启动证据的是 #181 与声音页 system。** 旧 #178/“所有候选未刷”交接已经过期。#181 boot 写入后完整读分区，比对目标长度6213632 B一致；system 19块、943718400 B全部读回一致。
2. **#181 不是验收通过版本。** 两个正常 Android 启动段均未见 boot_completed；有外部供电的一段最后至211.165s，纯电池一段最后至96.485s，随后重新进入 Preloader。
3. **Gemini 修复了 #180 引入的早期软件锁存断充回归。** #181 已实测恢复 LK 充电交接，但后续复位仍在，不能写成充电/自动关机全部修好。
4. **“启动早期限峰”还未实现、未生成新包。** 当前 #181 的 stage 仍在约30–33s设置 CPU max1300000/min806000、GPU performance416MHz；降频 pm_guard 仍要等 boot_completed，所以本轮没执行到。
5. **“所有复位都是 PMIC 欠压”不成立为已证结论。** 同一日志明确软件 Power down 后也出现 RGU STA0/PL P ON；这些签名不能唯一定位 UVLO。供电问题仍需受控对照和测量。
6. **声音页新 APK 已进入实际刷写的 system。** 宿主反解确认SHA、文件类型、权限与标签；但 #181 未稳定开机，尚未完成声音页可见控件、高音量开关及真实音量验收。
7. **12月1日 /data 的 PA错误是真的，问题尚未闭环。** 后续启动已经回放journal并多次fsck，原故障瞬间的盘状态已改变；新导出件只能称“当前状态”。没有确认保留完整故障后p6原件。
8. **本次检查时没有活跃抓包、刷写或内核编译进程。** CH340 by-id在位，仅说明USB-UART适配器在，不证明Z1已开机。最后capture于19:03:31正常结束；旧task号不是活进程证据。

## 项目与代码结构

Z1为MT6572、双核Cortex-A7、1GiB RAM、4GiB eMMC的听力设备；目标是主线7.0-rc7运行Android 9。固定规则书 `CLAUDE.md` 含历史凭据，读取时先脱敏，禁止复制到公开交接或工具输出。当前脱敏副本 `/tmp/z1_claude_rules_sanitized_20261202.txt` 会随主机清理消失，缺失时在进程内重新脱敏，不能假设旧/tmp文件一直存在。

| 环节 | 当前工作位置 / 用途 |
| --- | --- |
| 内核 | `fork_linux/`，分支main；充电/电池在drivers/power/supply，MMC在drivers/mmc/host/mtk-sd.c，RTC/thermal/codec/AFE及DTS同树 |
| Android适配仓 | `z1a9_gpt/`，分支work/driver-recovery-20261110-215207；不是工作区根Git |
| 启动集成 | `z1a9_gpt/scripts/z1deploy/z1stage_boot.sh`、rootdir rc；**实际boot里的rc与工作副本有差异，反解实际包作基线** |
| 图形/声音 | scripts/z1hwc2/z1hwc2.cpp；scripts/r5g_audio及speaker_settings；脚本/库可能由ramdisk启动时覆盖system/vendor |
| 确定性boot构建 | scripts/z1_build_boot_candidate.py + z1_prepare_recovery_boot.py；输入pins固定SHA，构建后反解；现builder仅允许指定cpio替换和DT initrd-end变更 |
| 主机设备工具 | 根tools/flash_with_retry.sh、z1_chunked_flash.py、flash_result_parser.sh；**根tools不受这两仓Git管理** |
| 串口 | scripts/z1_capture_mainline.sh；交互优先scripts/z1deploy/z1_uart_hex.py，单写者/共享只读capture/命令只投递一次 |
| 数据与证据 | out/、mainline_recon/、bridge_backups/products/；大冷归档在/media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive/ |

构建约束：bootimg仅6291456 B；MTK头各512 B，DTB须append到zImage；实际bootargs由DT提供，LK不转发boot头cmdline。ramdisk字节变化必须重新配对initrd-end。禁止make命令行设置LOCALVERSION；固定release为 `7.0.0-rc7-z1+`。相同vermagic不证明结构体/符号ABI一致，改ABI仍须重编依赖模块。

## Gemini 实际完成的代码与产物

### Git核对

审查开始时内核HEAD `d9567e659f4dd471c0e5c4c0e46ac65bbb487caf`，工作区干净；相对本地origin/main领先4提交（这不是已实时fetch的远端证明）：

| 提交 | 实际内容 / 验证边界 |
| --- | --- |
| 3399c3757 | 将既有MMC WIP定稿入库：有界reset/clock等待、DMA未停保留请求/映射、请求生命周期与remove排空；含28项生产函数宿主测试。不能由此宣称它就是PA损坏根因 |
| a1f67089f | 保存电池采样失败/恢复观测和GPIO错误处理；用显式s64修宿主sign-compare。不是NTC/Qmax/满充校准完成 |
| df7fa6948 | 合入充电故障锁存和WDT gap观测；div_u64修ARM `__aeabi_uldivmod`链接问题。**该版在#180带来CON6锁存断充回归** |
| d9567e659 | #181修复：不再仅因CON6[6]永久锁电池过压、不再永久锁HW_STOP，调整enable前检查；保留硬件CV/OV配置，加入heartbeat单样本BATSNS高压停充判据 |

适配仓代码HEAD `67b2de686ad7d8b6e8e39516f9b6f69f03437279`；相对本地origin分支领先2提交：

- `8f9bf08`：HWC普通帧NONBLOCK、有限EBUSY重试/同步回退、空damage且缓存身份一致时复用拷贝槽；同步MMC/充电宿主mock。
- `67b2de6`：对应#181的充电故障与恢复回归。没有修改stage/rc把限频前移。

本次交接提交后的HEAD与实际推送结果另见 `out/Z1_GEMINI_HANDOFF_DELIVERY_20261202.json`；不要把这里的审查前快照当最终远端状态。保留适配仓其他历史脏文件；禁止git add .、reset --hard或clean整树。

### 镜像与库的正确身份

下表SHA在本轮重新读取文件计算；产物存在不等于当前设备读回。

| 对象 | 路径（工作区相对） | 字节 / SHA256 |
| --- | --- | --- |
| 已刷#181 boot | out/z1_next_candidates_20261202/B_hwc_fast_power_mitigation_chargerfix/boot.img | 6213632；`7d9276a81b4c399cc4803c0b2d15a35facd133807cde9627ecdb6cc9718bff87` |
| 已刷声音页system | out/z1_next_candidates_20261202/system_soundfix.img | 943718400；`64f7912217a619476d539e4e76f8a92a24db616670f00330632c08c527b6fee1` |
| 未刷只读维护boot | out/z1_fs_maintenance_20261201/package/boot.img | 6234112；`4d9f80fda13826b1e48124e2dd03ed0966ca09aed733e6e6e470f6b1fe077427` |
| 旧#178回退件 | out/r7_boot_hotfix_20261130/boot.img | 6207488；`eee33a8babca3b24035cd42fe07c3d0a0be370d97370fd4c4415e43e7af2d268` |
| 新HWC | z1a9_gpt/scripts/z1hwc2/out/hwcomposer.z1.so | 162048；`ce2bbadb0e2616c608e4e4194f1438a274b343210cd8c7e384c6068d149e59a7` |
| 新音频HAL | bridge_backups/products/products_audio_route_candidate_20261201_014119/audio.primary.mt6572.so | `0a2c5eaf2d39763f63ab46fc37624ff95c0a31b84986a2bc0c5996e8b428a338` |
| 新Settings（system内反解） | /priv-app/Settings/Settings.apk | 49697541；`a738dd209e3acbf929d8c4c34c2080c83afac3cc93849baf812b8641dbaf7af3` |

#181 zImage为 `b87aa908965ba7273404f1578b19c2ab8a6d04f2ad02e3cceb0dff5baebbf8b4`，归档 `bridge_backups/products/products_kernel_chargerfix_20261202_180219/`；boot另存 `boot_B_chargerfix_181_20261202_180233.img`。HWC归档 `products_hwc_nonblock_cache_20261201_204916/`。原00–06候选及12/1 A/B保留历史实验用途；#180 A/B带有已经现场证实的断充回归，不能作为新推荐。

#181构建manifest仍是HOST_VERIFIED_NOT_FLASHED/board_tested:false，描述构建时状态，不否认后续刷写。其system_image_written:false仅代表这个boot builder没写system；真实system写入来自独立刷机命令。不要改封存二进制来“同步状态”。

### 刷写事实与启动结果

`mainline_recon/flash_boot181_sys_soundfix_20261202.log`：root执行；第一次擦除明明打印Formatted却被保守拒绝，**实际写回并验证的是原厂 `1/boot.img`**，不是聊天概述的#178。第二次写目标并读回前6213632 B一致；19块system写/读全部成功。独立复查38份传输日志、result及state通过。包内rollback文件与真正脚本第三参数是两回事。

`mainline_recon/z1_boot_mainline_20261202_180331.log`：

| 启动段 | 行号 / 观察 |
| --- | --- |
| #181离线充电1 | Linux477；CON6告警后仍保留LK供电682–685；约0.858s之后回Preloader，后续有powerKey=1，人工边界不明 |
| #181 Android，外部供电 | Linux1314；1519–1527保持充电/BATSNS4344mV；2207–2208仍1300/806MHz+GPU416/performance；2602–2603到211.164/211.165s BT_open/vcn18告警后回Preloader；无boot_completed |
| #181离线充电2 | Linux3225；3482 CHRDET下降，3485 chargeUI稳定拔线请求，3487明确Power down；不能统称无日志瞬时欠压 |
| #181 Android，纯电池 | Linux4011；4220 BATSNS3633mV，4757心跳3330000uV；5324在53.370s起bootanim，5325最后96.485s；后续Preloader及Unknown boot/pl_power_off |

以上“最后输出”仅是时间边界，不是精确硬件掉电时刻。整份日志没有新HWC帧率验收或声音页完整操作，也没有证明当前供电连接。最后capture结尾5444–5446确认19:03:31结束；本轮未重新读设备。

## Gemini 找对的地方与说过头的地方

### 确定存在且仍待修的早期策略错误

从#181独立反解得到stage34418 B、SHA `3b0f12a04d4f8d8dc062759eff65128a04acafb138c20970815415719f122600`，与当前源码一致。stage688–745仍写高频；实际包init.z1.rc83–85才在boot_completed启动pm_guard。新包只替换HWC、audio和pm_guard三条cpio，未替换stage/init。**最后一轮只是调研，没有“早期限峰新版已经可刷”的产物。**

pm_guard还只写CPU max、不处理stage拉高的min；仅写autosuspend_delay而未验证power/control；stage等待boot_completed写动画0.5与pm_guard默认1.0竞争。但没有写control=auto不代表实际control一定是on，须检查内核默认与板端。降低CPU OPP也不直接证明实测共享电源轨被保证在1.15V。

### HWC改进有实现，卡顿根因/收益没有验收

新HWC确实NONBLOCK，仍保留OUT_FENCE和上一提交完成等待；不是ASYNC撕裂提交，也没有取消同步义务。空损缓存有身份/fence/几何检查。#181实机stage日志2113/2161/2213证明新库部署；缺copy_skipped命中率、稳态帧时间/CPU、拖影/陈旧帧和开关屏压力测试。

旧快照同一累计窗口present=10338、commit=10338、copy_calls=10351，device_only_frames=10338、client_frames=0。约4.99ms/present的copy和9.47ms/commit wall是均摊线索；不能说该样本每帧都复制client target及全部device，也不能相加就证明每帧60Hz deadline被占满或掉帧原因唯一。commit wall等待不是等量CPU消耗。

### 充电修复有效范围与新增风险

#180 `172936.log:1905–1911` 明确CON6=0043被锁fault0x2→handoff失败→停充；#181对应保留handoff，有窄范围修复实证。硬件4.2V CV/4.3V OV仍在，不能说所有保护被删除。

但当前z1_charger.c747–753所谓sustained高压仅单样本：CON6置位且BATSNS成功且>=4.45V才暂停；ADC失败跳过该判据，重新enable没有同门禁，后续轮询可再开，没有连续时长/恢复迟滞闭环。需独立复审故障/恢复语义，不能把它当完整电池安全策略。poll仍普通system_wq；highpri尚未实现，也不是实时保证。TEMP=250仍是假定25°C，不能当电芯实际温度。

### 欠压、BT浪涌、内阻数值仍是待证假设

有低电读数、突然Preloader与BT_open时间关联，供电值得优先排查。但3487明确软件Power down之后3533/3539同样RGU0/PL P ON，足以反驳这些标记唯一证明UVLO。OCV与BATSNS是不同时间/条件，不能直接推出0.9–1Ω内阻；450mA是配置的充电CC档，不是实测USB或电池净电流。缺电池触点/VSYS波形、配对电流与受控开关负载结果，不应宣称物理根因已经定案或据此直接提高CC。

### /data、分区警告与元数据

12/1日志182629的4864–4865、4884记录PA free7/pa_free15、journal abort、emergency_ro。这不是应用崩溃，也不证明物理eMMC坏；MMC宿主通过不等于PA故障已解决。#181有journal replay及两套fsck，rc0只是当次检查结果；stage日志“REPAIR”是分支标签，不证明每次真的修了错误。后续启动已改变原现场。

p6 `size 4292549119 extends beyond EOD`单位是扇区；原厂EBR1第二项本来就是0xffdb19ff，内核core.c549–563按容量截断。该警告不是新刷坏分区的独立证据。下一步应现场配对PMT/MBR/EBR、Linux LBA/容量与ext4几何；不要混用scatter与旧PMT硬编码，亦不要为了消警告先重分区。

## 尚未完成的问题清单

| 主题 | 当前可认定状态 | 接手要补什么 |
| --- | --- | --- |
| 稳定启动/自动复位 | #181仍复位，根因未隔离 | 连续遥测；分开早期限频、radio启动、GPU PM及外部供电对照 |
| 声音页 | 新APK已刷入，元数据/内容离线复核通过 | 稳定进Android后页面可见、多次打开、高音量持久化及摘要/真实播放 |
| 音量/耳机 | 新HAL部署，有宿主回归 | 加载路径与重启宿主、物理jack事件、普通/高音量及削波温升；PCM分段工具仍可用 |
| 卡顿 | HWC优化已安装，无收益验收 | 冷启动与稳态分开，SF/HWC fence/CPU/IO PSI/MMC延迟对齐，不靠降低动画冒充提升 |
| 亮度滑动黑屏 | 255级PWM已在旧boot链；用户现象未闭环 | 正亮度滑动、0亮度、blank/unblank、真实suspend四组分开；核背光、面板/DSI状态 |
| 电池/充电 | 窄范围handoff修复已生效 | 4.45V判据/ADC失败/恢复迟滞、WDT gap、CHRDET毛刺、NTC、FULL/安全超时、Qmax |
| 冷关机按键开机 | RTC修复已进入新内核，不等于冷启修好 | 正常关机→纯电池冷启 vs 插充电→按键，保留RTC/PMIC启动原因；不猜BBPU位 |
| /data完整性 | 历史错误，新日志短窗口无重报 | 先保全当前原始数据，再在副本检查；若复现先保存新故障现场 |
| GPU watch | grep -c无匹配产生两行0，算术路径可退出 | 修当前脚本并测试0/1/多匹配；子进程退出不是整机复位证据 |
| WMT/蓝牙电源 | 新内核未等于新WMT草稿完成 | out/z1_wmt_power_20261201/STOP_HANDOFF.txt仍未完成；vcn28引用所有权/失败回滚测试、WMT本体编译 |
| TF | 原厂MMC1/引脚/3.3V取证，设计草稿 | 无TF新DTB/boot，fstab未应用；先只枚举/读卡，再处理vold，禁止猜CD GPIO/格式化 |
| GPS | 分阶段probe及离线路径 | WMT/GPS节点/厂商服务清理、HAL注册与真实定位，未有fix验收 |
| 基带 | 原厂CCCI/CCIF/固件资源盘点 | 没有MD1上电、通话或数据；独立支线别覆盖主树，不盲写未知寄存器 |

支线的更详尽方向保留在 `Z1_STOP_HANDOFF_20261201.md` 后半部分及 `docs/audits/20261201/`。其中旧HEAD、“WIP全未提交”“设备仍#178”等暂停快照需按本篇覆盖。

## 给接手模型的具体顺序

1. **恢复当前事实。** 读本篇和三份独立报告；两仓status/diff/log；检查真实进程，不沿用task号；先查看by-id与供电条件。用户的约定是：需要下载线时先起监听再通知接线。CH340波特率921600；只起一个capture和一个writer。
2. **保全数据并建立可恢复现场。** 维护包尚未板验，沿用原#178内核、替换chargeUI为静态PID1：p4块级BLKROSET/GET后ro,noload，p5/p6不挂载，不自动fsck/修复/格式化。正式使用前补最终包审查/现场依赖检查；主机先只读查询PMT再导出当前usrdata，校验身份、全长、ext4几何、传输日志及SHA。不要把新导出叫12/1故障原件。不要对已挂载data运行修复fsck或强制remount rw。
3. **以实际#181 cpio为唯一基线修启动策略。** 保存stage/init/fstab原字节，明确CPU governor/min/max和GPU策略所有写者及执行点；前移后必须在最终包反解看见变化、在bootanim/BT之前读回实际节点。CPU1001/598MHz、GPU ondemand等是待验证配置，不是已证明最优或保证不复位的结论。一次试验保持其它变量可比。
4. **先关掉实在的软件盲点。** 修watch双零、动画写竞争、heartbeat被停后关键窗口无遥测、源/运行工具副本分裂；增加同轴时间线及错误处理。WDT工作队列、充电阈值和VCN18 mode变更须各自有验证，不把所有建议直接拼成“全修复”包。
5. **核充电策略再构建小boot。** 保留硬件CV/OV，补enable/heartbeat/ADC失败及恢复故障测试，ARM整链接通过；核DT白名单与cpio变化、initrd-end、6MiB和实际rollback第三参数。不要把vermagic匹配等同ABI评审。
6. **以boot为主要迭代载体。** 当前system声音页已刷并读回，不需因早期策略或内核再刷900MiB system。稳定开机后小文件先临时bind/热推并核hash/宿主重启；data有错时停热推，单次派发失败不盲重放。验收后再决定持久部署。
7. **验收必须落到现象。** 连续冷/热启动越过boot_completed，接电/纯电池、解锁/开应用、亮度/灭屏唤醒、声音页/音量、BT开关分别记录；新HWC统计copy_skipped、commit/fence、CPU及稳态帧率。只有对应范围实测通过才标已修，不能把宿主绿替代板级结论。

本篇不是立即刷写新镜像的通知。当前没有已经审过的“早期限峰新版”，也没有本轮启动监听。

## 本轮复验与证据入口

本轮重新运行：MMC 28项通过；充电生产函数21组、锁存/恢复9组通过；HWC fence/缓存59项通过；当前tools刷写脚本26项中25通过、1项因可选历史硬件日志缺失跳过。system镜像 `e2fsck -fn` rc0；从新system读回Settings为regular、0644、0:0、system_file且SHA正确。**未重跑Gemini声称的全部大回归，也没有新板测。**

- 核查原始报告：`mainline_recon/gemini_review_20261202/{power-review,flash-live-review,stage-hwc-review}.md`；仓内副本见 `audits/20261202/`。
- 宿主本轮日志：同目录 `mmc-host-recheck.log`、`charger-host-recheck.log`、`charger-latch-recheck.log`、`hwc-fence-recheck/test.log`、`system-fsck-readonly.log`。
- 原始刷写与串口：`mainline_recon/flash_boot181_sys_soundfix_20261202.log`、`z1_boot_mainline_20261202_172936.log`、`z1_boot_mainline_20261202_180331.log`。行号按LF，避免CR被splitlines拆开导致错位。
- 前一轮实时与维护/MMC审查：`mainline_recon/live_validation_20261201_182629/`；当前目录未找到此前口头承诺的package-review.md与raw-backup-preflight.md，不能当报告已存盘。maintenance-review.md、mmc-review.md存在。
- 旧活跃验证记录：`Z1_LIVE_VALIDATION_20261201.md`，其中bind成功仅属于当时临时试验；当前持久system状态按本篇。

联网交叉参考：[Linux ext4挂载选项](https://docs.kernel.org/admin-guide/ext4.html)明确普通ro仍可能回放journal；[e2fsck维护手册](https://man7.org/linux/man-pages/man8/e2fsck.8.html)说明挂载中检查/修复的限制；[Linux KMS文档](https://docs.kernel.org/gpu/drm-kms.html)用于核对提交与fence语义。它们说明接口行为，不能替代Z1电源测量或实机验收。
