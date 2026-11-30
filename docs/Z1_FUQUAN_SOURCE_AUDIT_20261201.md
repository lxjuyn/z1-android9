# Z1 源码交叉审计与 GPS / MD1 支线进展（2026-12-01）

本轮对照用户指定的 FuQuan233 项目、原厂 MT6572 BSP、原厂二进制、实际已刷 #178 boot 及串口记录，复核电池/充电、RTC/按键、声音设置/音频、图形/温控、无线和存储。六份专项报告列在文末。结论是：仍有多项可以由源码或真实函数测试证明的缺陷；“突然黑屏进入 Preloader”和“纯电池关机后首次按键无法开机”的最终因果链尚未闭合。

报告不把宿主测试、离线编译、文件上传和板上功能验收混为一谈，也不保证已找出全部潜在问题。用户当前没有可靠外部供电，本轮没有串口写操作、设备重启、刷机或在线修复文件系统。

## 1. 版本、证据与项目结构

| 对象 | 本轮核实的基准 |
|---|---|
| 当前内核源码 | `fork_linux`，`4e88ac1a44be3539e34c480d93d9e91b8fa53f12` |
| 适配工程审计起点 | `z1a9_gpt`，`b71ba61`，另有既有未提交改动；不能把所有 dirty 算成本轮工作 |
| 已刷 boot | `out/r7_boot_hotfix_20261130/boot.img`，6,207,488 B，SHA256 `eee33a8babca3b24035cd42fe07c3d0a0be370d97370fd4c4415e43e7af2d268` |
| boot 内实际 DTB | SHA256 `b442ecc61d48835b0c74d3cb2102f95e735836009258f929fdda69c2d4113a3c` |
| R7 system 基线 | 943,718,400 B，SHA256 `6033cd5419d2d5ebd038118b7b6067f8889b3ba508efdfd1e16abf53e8ae5d22`；后续热改文件须另查板上哈希 |
| 最新已分析启动 | `mainline_recon/z1_boot_mainline_20261130_232635.log`，内核 #178 |
| FuQuan 内核 | [`990c5fc2207f0c787fdff75d38ef3c1003768fd9`](https://github.com/FuQuan233/android_kernel_aic_a1260/tree/990c5fc2207f0c787fdff75d38ef3c1003768fd9) |
| FuQuan Z1 设备树 | [`4441f8e041d3499d53c94bf49efacdef42a0a6d1`](https://github.com/FuQuan233/android_device_jiabo_z1/tree/4441f8e041d3499d53c94bf49efacdef42a0a6d1) |
| FuQuan bootloader | [`bcadfd8cd03107752f4814cc2ce6cffa11c9d34c`](https://github.com/FuQuan233/android_bootloader_jiabo_z1/tree/bcadfd8cd03107752f4814cc2ce6cffa11c9d34c) |
| 补充 MT6572 BSP | [`Intelinsidecom ee6267f09b04b5ac837a105ea288029cf9a86912`](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/tree/ee6267f09b04b5ac837a105ea288029cf9a86912) |

工作区根目录为 `/home/lxj/claude/6572`。本地证据集中在 `mainline_recon/fuquan_audit_20261130/`：固定下载源、源码散列、真实 boot 解包文件、宿主 C 探针和日志均在此；`REFERENCE_VERIFICATION.json` 核对的 111 条 SHA256 清单记录与 47 条 Git blob SHA1 记录全部匹配（条目可重复，不代表 111 个独立文件）。原厂 blob、NVRAM、账号凭据及完整私人日志不随本报告进入 git。

工程主要边界如下：

- `fork_linux/`：内核、PMIC/RTC/充电/ADC、MSDC、ASoC、DRM/Lima、DTS；变更内建驱动需要新 boot，并核对依赖模块 ABI。
- `z1a9_gpt/scripts/z1deploy/`：Settings smali、补丁/镜像构建、UART 投递、阶段化部署；`scripts/r5g_audio/` 是音频 HAL、路由及其 ARM/QEMU 验证。
- `z1a9_gpt/scripts/btgps/gps/abi_adapter/`：Android 9 与原厂 Android 4.4 GPS ABI 桥、候选构建器、离线测试及本轮独立进程探针。
- `out/r7_gnss_md1_audit/source/`：独立 Git worktree，分支 `side/r7-gnss-md1-inventory`；MD1 取证工具在此推进，不直接启用活跃 DTS 的 modem。
- `out/`、`bridge_backups/products/`：构建和可追溯产物。900 MiB system 完整包在 HDD 的 `z1-archive/r7-comprehensive-20261129/`；不为只改一个 APK 或工具而反复复制/刷写整份 system。

参考项目与当前 Android 9 的内核版本、分区、显示栈和用户空间不同。FuQuan 音频树并没有一份可直接替换的 MT6572/MT6323 驱动；其 Z1 配置还存在与本机原厂 2G 固件不一致的 3G 继承项。不能整体覆盖 DTS、GPIO、GPT、充电参数或音频驱动。

## 2. 问题清单：确定缺陷与现场根因分开

P1 表示应优先修复或阻止误部署的工程缺陷；不表示已证明它引起此次复位。

| 领域 | 已证明的问题 | 当前完成度与下一步 |
|---|---|---|
| 声音设置，P1 | 板上最后核验的 Settings 仍有 `AudioSwitchPreferenceController.findActiveDevice(int)` 的寄存器类型合并错误，引发 VerifyError | 修正 APK 和 6,366 B 增量补丁已生成；投递中断，安装/页面验收未完成 |
| 音频路由，P1 | HAL 对独占耳机输出没有关闭外放开关；听筒请求没有打开对应听筒 route；standby 恢复旧 HP 快照可覆盖后来的路由 | 实际生产 HAL 的 ARM/QEMU 桩复现；待明确路由所有权并修复，非已证起播复位原因 |
| 物理耳机检测，P1 | 当前 MFD/DT/jack 链未接通；加载 accdet 模块不等于声卡收到插拔事件 | 软件 HP pin 状态不能替代物理插孔状态，也不能据此宣称耳机增益保护已生效；待确认 Z1 实际接线后补齐事件链 |
| 录音策略 | 源码的 attached mic、输入 flag、路由方向已修，R7 基线 system 仍是旧 XML；#178 stage 不替换该文件 | 缺板上新策略哈希及实际录音验收；需小文件部署和服务加载验证 |
| 电池温度/充电，P1 | 电池 TEMP 固定 25°C；即使将来接入真实 TEMP，当前 charger 也把可读的过冷/过热当作“未标定”放行 | 真实函数故障输入已复现；先确认 NTC 通道/分压，再修温度状态分类，不能伪造温度继续验收 |
| 充满/再充电，P1 | 没有 FULL、终止电流、再充电迟滞、总时限/CV 时限状态机 | 实际 OAM/UI 模型在指定 4.2 V 输入下长期停 94%；不能靠提高 CV 或插线强制 100% 修补 |
| 充电故障，P1 | 缺 OV/BATON 软件故障锁存；硬件清使能后可能被普通心跳再次尝试开启 | 既有硬件保护仍存在；需采样故障状态并设计有界恢复，不可声称已经过充 |
| 电量可观测性 | 单次采样失败能放弃整轮并清连续低压计数；持续失败保留旧 UI，缺样本年龄/健康信息 | 四轮低压 UI 补丁已在 #178；单次 3.416 V 读数不能证明四轮条件成立或补丁无效 |
| RTC，P1 | 硬件 1968 年基准与 Linux `tm_year` 混用；RTC core 范围折返不能代替 +68 年 | 实际 RTC/日历函数重现跨固件时间和既有闹钟错误；待 MT6323 专用修复 |
| RTC FG | 使用 [15:8] 而不是 BSP 的 [14:8]，可能误读并清 bit15 | 实际函数重现；当前板 bit15 状态未知，不宣称这是电量虚高根因 |
| 长按电源键 | DT 的数值 5 被当作两位编码，截为 1；BSP 定义编码 1 对应 11 秒 | 此项属于运行时长按复位时长，与真正断电态首次按键唤醒不同 |
| 温控，P1 | MT6572 efuse 有效位检查被 if/else 绕过；ver1 用错有效位；未知版本部分覆盖默认值 | 实际函数重现；尚缺本板真实 efuse/raw 温度，不直接认定卡顿根因 |
| ABB 温控，P1 | 校准写 `vts[5]`，转换取 `vts[1]`；raw0 被当作有效 0°C | 修索引时必须同步修默认初始化：当前默认只初始化槽 0/1，不能将未校准槽 5 的零值引入转换 |
| 高频/功耗 | 当前 CPU 上限 1300 MHz、GPU 416 MHz 固定，CPU/GPU 共享 VPROC，GPU 无独立降温调频策略 | 属需受控 A/B 的变量，未证明 1.25 V 或高频导致复位；不通过抬温控门限掩盖错误温度 |
| WMT，P1 | 实际 R7 `co_clock_flag=1` 上电没有取得 VCN28 引用，关机却按非共时钟路径 disable | 实际模块、源码、配置、宿主重现和日志吻合；regulator core 拒绝不平衡 disable，不等于已经切掉电源轨 |
| WMT 错误处理 | probe 可保留 ERR_PTR/NULL 后成功返回；电源/时钟失败与软件状态未完整回滚 | 待按每条电源轨的所有权与失败阶段修补，保留现有 PSM 生命周期修复 |
| eMMC，P1 | reset/FIFO/clock 无界轮询；reset 可从 hard IRQ 进入；timeout worker 和命令完成仍有生命周期缺口 | 现有数据 DMA 修复不能覆盖；须把有界恢复与 DMA 停止/请求唯一完成权一起设计 |
| system 恢复，P1 | #178 `/system` 不干净卸载后跳过 e2fsck，仍 RW、无 journal 挂载 | 已有日志证据；需不依赖被检查 system 的离线检查路线，不在线对已挂载分区做写入式 fsck |
| data/cache | 实际 #178 已检查并有 `e2fsck rc=0`；stage 因旧 dmesg recovery 标记再次检查 | 原缺口已覆盖；重复 gate 共耗时 5.77 s，不是持续低帧率证据 |

另外仍有需验证的接口缺口：部分 codec regmap 错误未向上返回；AFE 最后流停止后功耗收束不完整；解除当前常驻 wakelock 前须补 charger suspend/WDT 调度保障和电池睡眠耗电处理。详见专项报告，不能全部归为同一个重启原因。

充电温度修复还须覆盖 LK 交接例外：`bat_psy` 尚未注册时，`apply()` 在温度查询前提前返回；若 LK 已开启充电，会继续心跳维持，且没有等待总时限。它与“TEMP 查询返回错误后停充”是不同分支。必须明确 battery probe 永久失败时的状态和供电交接策略，不能将尚未测温视为测温通过，也不能遗漏这一分支。此项为源码边界，不是现场复位定因，见[独立交叉复核](audits/20261201/BASEBAND_CROSS_REVIEW.md)。

## 3. 已修、已部署、尚未验收

此前 Gemini/Codex 的工作和本轮审计不是同一批修改。版本事实与交接见 [恢复审计](Z1_RESUME_AUDIT_20261130.md)、[充电寄存器审计](Z1_CHARGER_REGISTER_AUDIT_20261130.md)、[冷开机按键审计](Z1_COLD_POWER_KEY_AUDIT_20261130.md)。本轮不重复宣称这些修复由本轮新增。

- #178 已包含 codec 双工保留 VCM、AFE 停流同步 IRQ、连续低压 UI、充电 WDT 强制写、LK 已使能充电交接、HV_EN 寄存器位修复。boot 已写入并回读；在线充电、真实起播、冷关机开机仍未完成验收。
- HWC 与 PWM 的修正文件已有部署证据。PWM 255 级量化修复覆盖“滑到低亮度输出变零”的软件问题，但不能据此解释整机进入 Preloader。HWC 文件在板不等于已证明进程映射了它，更不等于帧率达标。
- Settings 构造函数 `.registers` 修正曾部署；另一处 AudioSwitch 控制器 VerifyError 后来才修。板上最后核验 APK SHA256 为 `a9f8d0c286bf0ca40928ff4c42adeed238099da71aaa3b3cc6898b5035f3bda4`；待部署修正版为 `a738dd209e3acbf929d8c4c34c2080c83afac3cc93849baf812b8641dbaf7af3`，不能写“声音页已经恢复”。
- 音频寄存器普通/高音量/耳机值 `0x5514 / 0x7714 / 0x2214` 与原厂路径的比对是寄存器证据，不是声压级、失真、温升或听感等同的证据。
- 小文件串口投递已增加小写十六进制路径，避免旧串口大小写/回显问题；传输、哈希、替换、加载、功能测试仍是五个独立步骤。
- #178 ramdisk 的 `z1stage_boot.sh` 每次冷启动会将内嵌 payload 写回三个 HAL 加载路径和两枚音频模块。仅热替换 system 中这些文件，重启后可能被旧 payload 覆盖；持久化音频修复必须同时处理 stage 的载荷或覆盖规则，并核对冷启动后的实际文件/加载哈希。此约束不要求每轮重刷完整 system，详见[音频专项](audits/20261201/AUDIO_UI_FINDINGS.md)。

## 4. 最新掉电与冷开机：哪些话不能再当成结论

#178 最新日志记录 `online=0`、启动 OCV 4046 mV、BATSNS 3476 mV、seed 77%；约 151.95 s 又读取到 3416 mV、UI 76。最后 Linux 记录约 180.346 s，随后 PWRAP/Preloader、`RGU STA: 0` 和关机。没有捕获到能定因的 kernel panic，也没有一条完整的 Android 正常关机链。

ADC8 是锁存样本，BATSNS 是另一时刻的转换；两者差值不能直接当作同一时刻的开路/带载压差，不能据此计算内阻或宣布电池损坏。充电 WDT 的直接行为是断充，不是已经证明的 SoC reset 来源。反过来，某次 Settings 前台 PCM 曾 RUNNING，也不能排除特定音频启动阶段的软件问题。

纯电池关机后首次按电源无反应仍需完整取证。FuQuan MT6323 的 poweroff 文件与本地写 `0x4300` 的实现相同；BSP `0x4309` 的 PWREN 是闹钟相关位，不能简化为“电源键使能”。长按编码错误、Linux 运行时按键边沿、RTC 写保护依赖均有独立验证需求，但没有一项现在可替代冷关机→首次真实按键→Preloader 取样的证据。

## 5. GPS 与基带支线的实际交付

GPS 新增独立进程 `gps-init-probe`，将 HAL load/open/interface/init/position-mode/start/stop/cleanup/close 分段标记；父进程限制运行时间并采集阻塞线程状态。它不向 system_server 注册 GNSS 服务，避免用框架同步调用反复制造 watchdog。新的 Android ARM/QEMU 用例覆盖永久阻塞、回调线程、失败返回、信号与收尾；真实 R7 原厂 ELF 链仅完成 load 阶段验证。实际 init/start、卫星/NMEA/定位与框架接入仍待上板；不能写成 GPS 已经修复。

GPS 候选构建器补齐选定 system 的验证传递和首次启动门禁，保持 GNSS rc/VINTF 的受控状态。产物在 `bridge_backups/products/products_gps_advance_20261201_010532/`，热部署只需约 16 KiB 探针及后续经过核验的小文件，不重刷 system。HAL 的 open/close 可能有厂商副作用，杀进程不能保证回滚 WMT/GPS 硬件状态；每次板测都需检查资源状态。

GPS 本轮已将 17 个文件一起提交：`review_files.txt` 中 15 个新增/改写文件，加两份经过审查的配套既有 prep 改动；生产 `gps_adapter.c` 未改。提交 `b09d468027a229c5c919a63d8b67a3e506dd27c1` 已推至 `work/driver-recovery-20261110-215207`，远端提交号一致。最后补齐 debugfs `Type: regular` 检查，用真实 16 MiB ext4 证明内容/权限/属主/标签相同但缺文件类型位的 inode 会被拒绝。最终相关打包测试 **7/7**、探针 **20/20 ARM/QEMU**、既有 GPS 回归 **24+11+11** 均通过；完整 900 MiB 出包和真实 HAL init/start 未执行。最终探针 **16,332 B**，SHA256 `1dd14946cec23ebb3ffc3d9ccaaf20503b103038d9b9cc64342c41c152ae6d97`。详细过程见 [GPS 支线交接](audits/20261201/GPS_ADVANCE.md)。

MD1 新增只读 `z1_md1_contract.py`、15 项测试和[离线接口文档](https://github.com/lxjuyn/z1-android9/blob/e7aca684ee0efafe3ad0f27099bb9628a13d6ca2/docs/Z1_MD1_OFFLINE_CONTRACT_20261201.md)，提交 `e7aca684ee0efafe3ad0f27099bb9628a13d6ca2` 已推至 `side/r7-gnss-md1-inventory`。工具核验指定原厂内核散列及真实指令、CHECK_HEADER v2、remap 和假设内存布局；拒绝越界/重叠/不兼容输入。

原厂实证包括 CCIF/SPI、MD boot slave 寄存器、MD1 通用电源路径、实际 SMEM 使用 `0x1c4000`、固件最低要求 8 MiB 和缺失 DFO 时的 22+2 MiB fallback。最低要求不等于实际保留内存；运行时 DFO/基址仍未知。所有工具输出保留 `ready_to_start_modem=false`，没有启动 modem、SIM 注册或通话成功记录，`ro.radio.noril=yes` 保留。归档 `bridge_backups/products/products_md1_contract_20261201_011034/`。

## 6. 验证结果与后续顺序

审计起点的原有四目录宿主回归及 UART 相关测试：**295 passed，3 skipped**，日志 `host-regression.log`，完成于 2026-11-30 23:43。它早于随后 GPS 新增和最后一轮构建器修订，不是包含这些修改的最终全树回归。跳过项缺固定 Android 蓝牙探针、factory/candidate NVRAM 镜像或物化的 writev 蓝牙模块；不是板测通过。另复核实际 DMA 完成函数 49,152 组合及边界项，测试中的 recover_hw 是桩，不能覆盖无界 reset。

GPS 探针、候选选择/门禁、prep、二进制接口及 ARM/QEMU 回归另有独立记录；以最终修订对应的日志和源文件快照为准，不与上述 295 项混算。真实原厂 HAL 的验证仍限于加载，没有真实 init/start 板测。MD1 工具的 15 项离线测试也不代表 modem 已启动。

RTC、温控、充电和音频探针均针对实际生产函数/源文件；证据输出与源文件散列在各专项目录。音频错误路由测试出现的预期失败是缺陷重现，不能和回归成功数混写。

下一轮应先做可离线证明的修复和故障注入，再进行受控上板：

1. 完成 Settings 既有小补丁的接收哈希、原文件备份、替换后哈希和声音页打开/音量模式验收；先核实实际 board APK，避免错误基线打补丁。
2. 对 RTC 年份/FG、温控校准/默认索引、HAL 路由、WMT 引用所有权分别做最小修复；保留失败路径和实际函数回归。不要将这些补丁合称“突然复位已解决”。
3. MMC 把有界等待、DMA 静止确认和请求生命周期一并设计，不在 DMA 可能活动时释放缓冲区；相关变更主要进入 boot，无需同步重刷 system。
4. 供电可用后先记录电源/充电接法和同一时刻读数，再做声音、亮度、CPU 上限的单变量对照；记录温度/频率/SurfaceFlinger 时间线与 Preloader 首行。NTC/终止电流和充电保护另做标定。
5. 恢复环境离线检查 system；保持原分区布局。boot 仅余 83,968 B，不能直接塞入大体积动态 e2fsck 及库。优先小文件热部署和明确回滚，不用每次 900 MiB system 刷写替代功能验证。

## 专项与支线报告

以下副本可随源码仓传递；其中提到的 `*_refs/`、日志和探针路径，以工作区 `mainline_recon/fuquan_audit_20261130/` 为证据根目录，并非都随公共 git 发布。

- [电池与充电](audits/20261201/POWER_FINDINGS.md)
- [RTC 与电源键](audits/20261201/RTC_KEYS_FINDINGS.md)
- [声音设置与音频](audits/20261201/AUDIO_UI_FINDINGS.md)
- [图形、背光与温控](audits/20261201/GRAPHICS_FINDINGS.md)
- [WMT、蓝牙与无线电源](audits/20261201/RADIO_FINDINGS.md)
- [eMMC 与文件系统](audits/20261201/STORAGE_FINDINGS.md)
- [GPS 支线推进与验证边界](audits/20261201/GPS_ADVANCE.md)
- [MD1 离线接口推进](audits/20261201/BASEBAND_ADVANCE.md)
- [温控、充电与 RTC 独立交叉复核](audits/20261201/BASEBAND_CROSS_REVIEW.md)
