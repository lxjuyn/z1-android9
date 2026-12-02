# Z1 暂停交接（2026-12-01）

> **2026-12-02最新接手入口：** [Gemini核查与交接](Z1_GEMINI_REVIEW_HANDOFF_20261202.md)。后续已刷#181及声音页system，MMC/电池/充电草稿已有提交；本篇的#178/未提交/暂停描述均是旧快照，支线方向仍可参考。

> **恢复状态更新：** 用户于2026-12-01下午恢复串口实机验证。本文暂停状态属于此前快照；最新设备变化与临时Settings挂载见 [实机验证记录](Z1_LIVE_VALIDATION_20261201.md)。旧封存安装器有Android mksh的hash别名冲突，执行前使用仓库修订版并按现场状态选择prepare/撤回。

> **路径约定与阅读顺序：** `fork_linux/`、`out/`、`mainline_recon/`、`bridge_backups/` 均相对工作区根 `/home/lxj/claude/6572`；裸写的 `docs/`、适配 `scripts/`、`tests/`、`wifi/` 均相对 `z1a9_gpt/`。先看本篇的“本轮保存状态”，再看所接支线；不要一次读完所有旧日志。配套机器索引为 `docs/manifests/Z1_STOP_HANDOFF_STATE_20261201.json`，仅描述暂停状态，不是部署授权或自动执行清单。

> **三分钟恢复摘要：** 当前待处理源码为未验证WIP；最后已知设备#178未被本轮改变；上一轮七份boot已离线封存；本轮没有新增可刷boot。先完成充电/MMC/WMT/电池草稿的测试和review，再做TF。Settings小补丁和已有HAL候选可等用户恢复板测后先验证。复位/冷开机/电池标定/GPS/基带仍未闭环。

用户明确要求：额度将尽，停止新增工作并快速收尾。本轮没有访问设备、没有刷写 boot/system，没有把未验证修改发布为镜像。恢复须以本文与本地文件为准。

## 会话与上一轮成品

重启后工具实际提供 101 个并发名额（含主代理）；旧代理未自动恢复。本轮实际成功启动超过 4 个代理，分配充电、MMC、WMT、电池、TF 和参考 PM 审查。用户要求停止后已通知全部收尾。

上一轮已验证候选仍在 `out/z1_candidates_20261201/`，封存归档 `bridge_backups/products/products_z1_candidates_final_20261201/`，说明 `docs/Z1_CANDIDATES_20261201.md`。这些是离线候选，不是本轮上板验证。现板仍按最后已知 #178 记录，未重读设备确认。

## 本轮保存状态：严禁把 WIP 当可刷版本

| 支线 | 落盘内容与已有验证 | 未完成 |
| --- | --- | --- |
| 充电 | `fork_linux/drivers/power/supply/z1_charger.c`，`scripts/tests/test_z1_charger_faults.py`、`test_z1_charger_safety_latch.py`；代理报告旧测试21组（34个启用故障点）、新测试9组通过 | 内核编译、完整回归、最终独立评审、打包与上板均未做 |
| MMC | `fork_linux/drivers/mmc/host/mtk-sd.c`：有限等待、请求串行化、DMA仍忙时保留映射、收窄eMMC特例；仅 diff --check | 编译/实际行为测试未做；`mmc_lifetime.py` 仍旧桩，未适配 reset_error，不能直接用来宣称通过 |
| 电池 | `generic-adc-battery.c`：GPIO/IRQ原错误返回、OAM采样失败/恢复观测；`test_z1_battery_sample_errors.py` | 测试未执行，未编译。当前DTS无charged GPIO，不能把该错误处理缺陷归因现板复位 |
| WMT | `out/z1_wmt_power_20261201/work/source/conn_soc/` 三份草稿及 `wifi/conn_soc_psm/test_wmt_power.py`；BTIF-only编译通过 | WMT本身未验证；GPIO函数前向声明、测试桩缩进待处理，上层状态测试未写。详见 STOP_HANDOFF.txt |
| TF 挂载 | `scripts/storage/z1_prepare_tf_fstab.py`、`tests/test_z1_prepare_tf_fstab.py` 已保存 | 未测试、未运行、未应用 |
| TF boot | `out/z1_tf_candidate_20261201/base.dtb`、`base.dts` 为原#178提取件，设计在 handoff.json | builder、修改后DTB、boot均未制作 |

以上代码均保持未提交状态，未混入已验证候选。早于本轮的其他脏文件也保持原状，不要 blanket git add。

## TF 卡关键新证据

实际Z1原厂 `out/forensic/stock_kernel.bin` SHA256 `3128816c91314be52586f45a592a1f642c8a80baabae3c08d19b451c755b2500`。

代理取证：MMC1 为 0x11130000，GIC SPI27，4位总线；GPIO91–96 mode1；VMC 与 VMCH 均 3.3V。CD 已知 MC1_INS/EINT18 active-low，但具体GPIO未定，不能猜。证据位于 `mainline_recon/tf_offline_20261201/`。候选计划采用轮询检测、禁1.8V、25MHz，最终引脚/寄存器证据需再独立复核。

现驱动 board-wide `z1_direct_cid` 会把TF也走eMMC特殊处理：跳过vmmc/vqmmc、特殊pinctrl、CMD1预热。MMC草稿正修窄此条件，未验证前不要仅启用DT status。正常路径还要求 `state_uhs`，即使禁1.8V，也要提供有效状态。

实际#178 fstab 无 removable 项，SHA256 `529753c44e37e46e0a5e611f9a22801c5071cf17c934a67ccd614eedfc1655e1`。VFAT已启用，exFAT未启用。原厂存在 `mtk-msdc.1` 的 `voldmanaged=sdcard1:auto`。

AOSP Pie vold 不把 fstab 的 ro 标志作为 PublicVolume 只读保证，可能运行修复性 fsck、RW挂载并建 LOST.DIR。第一轮只枚举：保持原fstab字节不变，不自动挂载/格式化/修复TF。参考源码语义不等于部署二进制已实测。

## 最新 FuQuan 参考与显示线索

参考 commit `cbedf1eea231726d575c229276ae3537026c2427`（相对 `990c5fc2207f0c787fdff75d38ef3c1003768fd9`）：https://github.com/FuQuan233/android_kernel_aic_a1260/commit/cbedf1eea231726d575c229276ae3537026c2427 。

本地走 Mediatek KMS，参考走独立 LK scanout host；电源域编号也不同（本地 DIS=1/CONN=3，参考 DISP=3/CONN=1），禁止照抄DT。SRAM ACK实现存在证据冲突，不能凭不同就判本地错。#178 有持续 wake_lock 且没有已见 suspend entry，休眠补丁不能直接解释滑亮度时复位。

只读审查发现本地 `mtk_dsi.c` keep路径可能在完整关停/再启时重复取clock引用、无效pixel-format早退未回退refcount；未修、未行为测试，不能称为当前黑屏根因。报告 `mainline_recon/fuquan_pm_delta_20261201/`。

## 恢复顺序

1. 先读本交接、各 STOP_HANDOFF/handoff.json、git diff；不要把未提交草稿当成完成修复。
2. 补齐MMC与WMT已知未完成项，跑实际C行为测试与独立review；核查充电的BATON检测器初始化边界及完整生产流程。
3. 根已创建 `out/z1_offline_fixes_20261201/kernel-source`，detached基线4070f9498，仅复制基准.config；没有复制本轮草稿、没有开始内核编译。基准配置SHA `0d31559b2c51f4d43287228203d9298def39f5bd7c00b02544bc3f953b0119f7`。旧WMT外编所用KDIR为另一棵 `out/z1_candidates_20261201/kernel-source`，勿混。
4. 验证通过后再分项提交/推送、重编/归档、制作独立boot；保留上一轮已封存产物不覆盖，避免system整刷。
5. 所有设备动作等待用户恢复并协调；电池/冷启动/关机/亮度/音频/真实TF读写/GPS/基带尚未全部解决。

## 凭据与规则读取

旧 CLAUDE.md 含凭据，本轮子代理自行脱敏漏掉一种格式，曾在工具输出中泄露；已告知用户撤销/轮换。不要复述或复制到公开仓库。继续工作只读取 `/tmp/z1_claude_rules_sanitized_20261201.txt` 完整脱敏副本；Git输出须过滤remote URL中的userinfo。

## WIP 备份

`/home/lxj/claude/6572/bridge_backups/session_stop_20261201_020449`

备份含两仓状态、binary diff、本轮关键草稿副本与 SHA256SUMS；它是暂停快照，不是通过验证的发布包。

最终报告：TF 原厂取证 `mainline_recon/tf_offline_20261201/stock_wiring/REPORT.md`（原厂SHA校验脚本通过、39件材料封存）；PM `mainline_recon/fuquan_pm_delta_20261201/PM_DELTA_REVIEW.md`。用户停止要求下全部下属已收尾或中断。


## 给接手模型的工作导航（用户要求补充，仍处于暂停）

本节是已有证据的整理及下一步建议，不表示执行过这些验证。只有用户恢复任务后才继续；不能因为本文列了命令/方案就自动接设备。优先完成可证实的小修复，再扩展支线，避免把所有假设塞入一个不可归因的镜像。

### 先花几分钟恢复准确现场

- 工作根目录 `/home/lxj/claude/6572` 本身不是统一Git仓；内核在 `fork_linux`，适配在 `z1a9_gpt`。历史 `a9_wt`、临时工作树、原厂归档不是当前源码的替代品。脚本在根 tools 下可能不受Git管理。
- 先读规则脱敏副本、本交接、`docs/Z1_CANDIDATES_20261201.md`、`docs/Z1_FUQUAN_SOURCE_AUDIT_20261201.md`；按主题读 `docs/audits/20261201/` 的 POWER/RTC_KEYS/AUDIO_UI/GRAPHICS/RADIO/STORAGE_FINDINGS、GPS_ADVANCE、BASEBAND_ADVANCE、BASEBAND_CROSS_REVIEW。
- 对两仓分别做 status/diff/log，核对暂停快照。最近已提交内核为 `4070f9498`（RTC/thermal修复在内）；本轮MMC/充电/电池草稿还未提交。适配的收尾文档提交不意味着草稿完成。
- 先查当前代理、编译进程与串口占用；重启会话不会自动恢复代理。101并发是这次runtime报告的容量，不是必须开满，也不是下次的保证。让每个代理独占一个文件范围，交叉审查只读，避免全树make并发改同一树。
- 不得整树 reset/clean 或 blanket add。旧脏文件包括11月的ART、稳定性、蓝牙、锁屏脚本及 repair builder；这些不是本轮修复的证据，不能顺手提交。
- 当前SSD尚有空间，HDD此前接近满。不要为检查一个文件复制900MiB system；用只读 debugfs 定点提取。暂停快照含原始草稿和diff，不是可以直接发布的镜像。

### 版本基线与减少 system 刷写的方法

最后已知上板boot是 `out/r7_boot_hotfix_20261130/boot.img`（#178，6207488字节），SHA256 `eee33a8babca3b24035cd42fe07c3d0a0be370d97370fd4c4415e43e7af2d268`。内嵌DTB SHA256 `b442ecc61d48835b0c74d3cb2102f95e735836009258f929fdda69c2d4113a3c`，initrd-end `0x842c62f9`。该版本有用户报告的问题，只是比对/回退基线，不能称为稳定版。

system 在 `/media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive/r7-comprehensive-20261129/system.img`，943718400字节，SHA256 `6033cd5419d2d5ebd038118b7b6067f8889b3ba508efdfd1e16abf53e8ae5d22`。这份离线镜像不能自动代表后来热推过的设备文件，恢复后要读回实际加载路径及哈希。

已有七份boot候选：00原#178、01同配置重编对照、02 RTC、03 thermal、04 RTC+thermal、05音频HAL、06 RTC+thermal+HAL。每份manifest给出确切hash、变化集合与回退件；先用对照再做单变量测试。不要只凭文件名判断内容。

现成热更新材料在 `out/z1_candidates_20261201/hot/{settings,audio,capture_policy,diagnostics,gps_probe}`。可优先热推小文件验证：Settings差分约6KiB、HAL约14KiB。内核内建驱动仍需boot更新，不能靠复制源码或在运行中随意换有依赖的模块生效。

打包必须以实际#178提取的DTB/ramdisk为基准；源码DTS的eMMC频率与已刷DTB不同（50MHz对25MHz）。现 `scripts/z1_build_boot_candidate.py` 仅允许预定cpio替换及initrd-end变化；TF需要独立、精确白名单的DT变更工具，不能直接放宽旧工具吞掉其他差异。6MiB上限、MTK512B头、appended-DTB、cpio类型/权限/顺序、initrd-end均要回读。`LOCALVERSION` 不得从make命令行覆盖；改ABI须重编依赖模块。

### 优先级一：完成正在编辑的三个核心修复

**充电：**先独立复核新逻辑及生产调用顺序，再编译。RGS输入OV=CON0[7]、电池OV=CON6[6]、BATON=CON7[12]；不能拿旧CHRSTATUS注释猜故障位。必须保留已读出的阳性故障，即便后续寄存器读失败；总线错误不能伪造拔线；只有可靠CHRDET=0才能清锁存。BATON检测器未开时不能把读数当真实电池存在/缺失。正常LK已充电接管要不断充；故障停充失败保留watchdog armed但不续喂，防止延长异常充电。检查启用重试会不会重新越过硬件停充，检查remove/suspend/读错路径。

当前温度属性仍固定250，修了“越界温度拒充”不等于真实NTC完成。还缺可靠满充/终止/再充与休眠行为验证。4.2V时UI不到100%不能靠抬高充电电压解决；不要未经标定变更CV/CC/NTC参数。喂狗间隔、实际CHRDET与充电状态必须分别观察，online不等于正在有效充电。

**MMC：**优先把现有270行草稿读懂并补测试，不要直接全树编过就交付。独立review建议的关键不变量：request_lock先于host->lock；IRQ先取请求锁再读/ACK事件；timeout在锁内核当前阶段deadline；完成回调在锁外（HSQ可能同步重入）；旧请求A事件不能落到新请求B；DMA_STOP清零不等于DMA_CFG_STS空闲。停止和reset都失败且DMA仍活动时不能unmap或归还请求，要明确不可恢复边界。覆盖IRQ/timeout/submit交错、旧timer晚到、reset/FIFO/CKSTB卡死、DMA停不下来及HSQ重入。

TF启用前另单测eMMC特例仅落到正确非可移除mmc0，既保留原CMD1预热又不误伤mmc1。历史宿主测试把锁/恢复mock掉，并不能证明新并发方案安全。修改测试桩后应证明旧版至少在对应故障下失败、新版通过。

**WMT：**工作副本不是fork树内同名旧驱动；必须从实际部署来源 `bridge_backups/products/products_bt_wmt_mmc_fix_20261129/wireless/source/conn_soc` 追patch链。旧草稿曾错误匹配前向声明，误删dispatch表和约260行；已恢复后重做，但必须对基线diff确认没有残留大段丢失。先修前向声明/测试fixture，再验证供电所有权与上层状态，最后生成可重现patch与构建hook。

co_clock=1 core对VCN28的所有权应与FM/GPS引用计数分离，不能用一个bool吞掉合法多个用户；失败按实际已取得资源回滚，失败后还能重试清理。VCN18可选set_mode只容忍约定的-EPERM/-EINVAL，不吞IO错。probe错误指针、regmap、IRQ获取/释放都要故障注入。成功后才置power状态，reset错误上抛；“BTIF-only编译通过”绝不是WMT模块编译通过。历史日志 `unbalanced disables for vcn28` 有真实证据，但不自动等于所有蓝牙/复位问题根因。

### 优先级二：TF 从硬件枚举走到 Android 挂载

原厂证据详见 `stock_wiring/REPORT.md`、`evidence.json`、`verify_stock_wiring.py`。除已有控制器/引脚/供电证据，CLK下拉、CMD/DAT上拉；原厂drive raw4可由当前pinctrl参数12复现，不能把参数名当示波器量出的实际电流。CD具体引脚仍未知，不能从共享EINT18猜脚。

建议分两阶段：第一份boot只加MMC1 3.3V/25MHz/4bit与必要pin states、broken-cd轮询、no-1-8-v，保留fstab和eMMC配置；观察mmc host/card/CID/CSD/容量/错误计数，读卡而不写。若无法枚举，按供电→pinmux→400kHz识别阶段→CMD响应→数据CRC分层定位，不同时调整电压、频率、总线宽度。

第二阶段才添加vold配置；匹配真实block uevent DEVPATH，而非 `/dev/block/mmcblk1` 或 `/sys/...`。核对fstab优先级（odm/vendor/root及DT），排除其他fstab覆盖。普通vold挂载会写卡/可能修复文件系统，不能称只读。exFAT是另一件未做的支持工作，先用已知VFAT卡检验基础链路。不得自动格式化用户卡。

### 优先级三：音频页、音频复位、耳机与卡顿

**Settings音频页：**历史`.registers 3`覆写this有独立修复，但不要以为修构造就结束；仍需加载真实APK、打开页面、切高音量、退出再进检查持久化与系统摘要。已备 `scripts/z1deploy/speaker_settings/install_sound_fix.sh`，默认status、prepare/apply/rollback分开，校验旧APK/差分/新APK和签名，保护owner/mode/SELinux与空间。目标新APK SHA `a738dd209e3acbf929d8c4c34c2080c83afac3cc93849baf812b8641dbaf7af3`；离线重构通过不等于页面实机已开。不要清空用户数据来掩盖类验证异常。

**HAL与路由：**上一轮最终HAL SHA `0a2c5eaf2d39763f63ab46fc37624ff95c0a31b84986a2bc0c5996e8b428a338`，有QEMU生产函数测试；修了扬声器路由/待机增益恢复/输出所有权等。热推后必须核对实际audio service加载路径并重启对应宿主才能生效；ramdisk的 `z1stage_boot.sh` 会在开机覆盖HAL/模块，不能把临时热推误记为跨重启持久化。05/06候选才把新HAL写入启动载荷。

**解锁/播放复位：**已有静音关闭锁屏音效后不复位、tinyplay起播触发复位的历史证据，但后续日志亦见PCM RUNNING和无Android音频的离线充电复位。不能再宣布唯一真凶必是音频或必是电池。分段工具 `bridge_backups/products/products_pcm_step_20261130_135900/pcm-step-arm` 可划分open/hw/sw/prepare/write/start/stop，先确认工具与输出标记，再在受控供电下做单变量测试。不要盲回退已与原厂反汇编吻合的TOP trigger位操作。

**耳机：**HAL路由测试不等于物理jack事件通路完成。FuQuan GPIO135 active-high SW_HEADPHONE_INSERT 是线索，须与本机原厂/实际输入事件核对再移植，别猜GPIO并直接加节点。

**卡顿：**分开测冷启动dexopt、稳定桌面帧率、CPU频率/温控、内存回收、MMC IO延迟与GPU等待。不能只凭“60Hz模式”判断实际帧率，也不能用固定CPU最大频率掩盖温控/供电问题。已有hot/diagnostics的只读快照和可恢复CPU cap工具可做A/B；cap只降频不改电压/热阈值且保存原值。SurfaceFlinger latency、线程CPU、I/O、dmesg/lima、真实温度一起对时。

### 电池、自动关机和冷开机：仍需证据，避免重复误判

- 用户现象包括：纯电池按电源无法开机，插充电后可按键开机；解锁后黑屏，有时自动进Preloader。应拆成“Linux运行中复位”“正常poweroff后冷启”“充电模式转正常启动”三条时间线。
- `RGU STA: 0`、无panic、突然Preloader只说明这次日志未见常规panic或特定WDT原因，不能单独证明UVLO、音频或某一寄存器是根因。串口日志中断也可能是抓包断连，需结合boot计数/主机时间。
- LK boot OCV/充电端电压与运行时BATSNS并非同一时刻同一种测量。不要把数值相减就写成已测内阻/瞬态压降；需明确供电接法、实际电池端带载电压及时间同步。宿舍断电不能靠代码代替稳定供电条件。
- 历史z1_charger probe先无条件停充是可靠线索，但现代码已修LK接管；先确认待测镜像包含哪版，不要反复给旧问题打同样补丁。纯冷开机涉及preloader/RTC/PMIC留存态，Linux运行时电源键能工作不代表关机后按键链路已修。
- RTC已做epoch/FG字段保护候选；BBPU `0x4300` 与参考一致，不能凭 `0x4309` 多PWREN就宣称它是电源键开机使能。长按秒数的硬件编码也需核对。可比较正常关机前、无法冷启后插电的原厂/主线寄存器与启动原因，避免写猜测值破坏可恢复性。
- 电池新观测代码只提高采样失败可见性，不补真实NTC、休眠耗电积分、满充判定或Qmax标定。长时间采样空白后的恢复不能捏造电量积分；IIO失败不要直接报0%触发系统关机。

### 显示/亮度/休眠：可先做的小修与暂不做的大改

阅读 `PM_DELTA_REVIEW.md`、`display_refs/DISPLAY_REVIEW.md`、`clock_refs/SOURCES.json`。先离线复现DSI完整disable/enable下clock引用是否累积、无效pixel-format是否漏refcount回滚，分别修错误路径；要保留固件handoff需要的常驻引用，不能为了“平衡”就把运行中的LK显示钟关掉。

上板区分正亮度拖动、拖到0、灭屏/唤醒和真实系统suspend四种操作；把背光PWM、panel/DSI状态、clock/genpd使用计数与UART时间对齐。当前HWC ON/OFF可能仅改背光，完整DSI循环的静态缺陷不自动解释每次亮度滑动。FuQuan整套DISP下电依赖clock、SMI、PHY、panel恢复，当前域ID不同，不能只拷DTS或去掉ignore_unused。未知ACK语义应查原厂机器码/受控观测后再改。

### GPS 与基带支线：已到哪里，怎样继续

GPS已有分阶段/限时probe（hot/gps_probe，历史 `products_gps_advance_20261201_010532`），QEMU故障路径通过；未证明真实定位成功。load/init/start有真实厂商副作用，mnld可能另起外部进程，超时结束probe不保证外部服务全停；恢复设备测试前核对服务清理。不要把库可加载当GNSS HAL已注册或已有fix。先补WMT电源引用，再逐阶段看stpgps、mnld、配置/固件和接口注册。

基带只有原厂CCCI/CCIF资源盘点、符号解析和元数据自测，没有启动MD1、通话或数据功能。独立分支 `side/r7-gnss-md1-inventory`，历史HEAD `e7aca684ee0efafe3ad0f27099bb9628a13d6ca2`，工作区 `out/r7_gnss_md1_audit/source`。不要把这棵源树整合覆盖主工作区。下一步是继续核实固件/共享内存/保留区/中断/电源复位序列和userspace协议依赖；未证实资源前不得盲写modem寄存器或上传未知固件。

### 测试、归档与交付约定

- 优先真实生产函数故障注入，旧源码红绿对照，再目标编译；不要为了让测试过而把失败变skip。宿主测试不能证明PMIC/时钟电气时序，QEMU不能证明实机电源稳定。
- 上一轮广回归曾为293 passed/3 skipped，属于当时快照，不能引用为当前未提交草稿的通过结果。跳过原因是缺特定历史产物，不是自动通过。
- 主机pytest如未安装，可定位 `/home/lxj/.cache/uv/archive-v0/` 的pytest/pluggy/packaging/iniconfig/pygments并组合PYTHONPATH；不要直接认定pytest不存在而不跑。Android ARM QEMU若因宿主PID超65535触发bionic限制，已有 user+PID namespace 方案，详见上一轮验证材料。
- 编译前确认没有别的代理在同树make；新建工作树与固定配置可做隔离，验证输出release仍为 `7.0.0-rc7-z1+`，检查模块依赖/Module.symvers而非只看文件名。产物立刻归档；新的源码、配置、命令、日志、SHA都应入manifest。
- 下次报告使用“已改未测 / 宿主通过 / 编译通过 / 已打包未刷 / 上板通过”分别标记。对用户仍应明确：全部bug没有修完，TF/GPS/基带也没有实机验收。先交付具体可验证的小结果，不再以大段推测替代修复。


## 可直接接手的执行清单与证据索引

### 一、源树与候选的正确配对

| 实验问题 | 比较对 | 固定的其他变量 |
| --- | --- | --- |
| 重编本身是否改变行为 | 01 对 00 | 实际DTB/rootfs不变，注意内核构建标识改变 |
| RTC变化 | 02 对 01 | 相同重编基线、配置、ramdisk |
| thermal变化 | 03 对 01 | 不同时改CPU cap、保护门限或供电 |
| HAL变化（原内核） | 05 对 00 | 二者均使用原#178内核；05不能拿01作为纯HAL对照 |
| HAL变化（组合内核） | 06 对 04 | RTC/thermal内核相同，HAL及所需initrd-end变化 |
| 新的MMC/充电/WMT等 | 新建单项包对明确基线 | 本轮还没有这些已验收包，不能套旧七包的名称 |

七包构建的内核起点是 `4e88ac1a44be3539e34c480d93d9e91b8fa53f12`；当前源码HEAD `4070f9498` 已含RTC与thermal，直接make当前HEAD无法重现01/02/03各自的变量集合。恢复旧变体请依据原manifest、源文件hash及构建归档，别靠git日期猜。

构建最终boot再验尺寸：01余量88,064字节，其余旧包仅83,968字节。新内建修复、DT节点和ramdisk增加都可能吃掉这点余量；模块单文件变小也不代表boot一定更小。不得通过截断文件、塞进同样6MiB的recovery或删除关键保护来过尺寸闸。

离线验证材料入口：`out/z1_candidates_20261201/validation.json`、`host-regression.log`、`verification/boot-review-result.json`。旧审计中的295/3与候选报告293/3属于不同快照/收集范围，不能挑大数当当前全绿；最终安装器7项、HAL22组/Android路径3组也是独立运行，不能直接加成一个总数。

### 二、任务拆分与完成标准

| 可独立交给代理的范围 | 必须交回的材料 | 进入下一阶段条件 |
| --- | --- | --- |
| charger最终代码review | 每条故障分支/锁存清除/BATON检测器/停充失败WDT行为的证据；真实C注入日志 | 宿主通过且目标编译通过，仍标未上板 |
| MMC request lifetime | 锁序、每个完成出口、旧IRQ/旧timer交错、DMA未停边界、HSQ重入测试 | 唯一完成且不提前unmap；最坏等待有界；TF与eMMC判据分别通过 |
| 电池采样错误 | 首错/重复错/变码/恢复/无成功样本/长间隔测试，GPIO延期探测保持 | 不因错误虚构0%/健康温度，不把恢复日志当补积分 |
| WMT底层/上层/测试 | 完整patch链、失败资源余额、引用计数、状态重试、构建日志 | 实际WMT模块成功，不只BTIF；旧草稿无删表残留 |
| TF DT与打包 | 基于实际#178的精确FDT差分、原厂pin证据、唯一新增控制器 | 新内核已含特例修正；原fstab不变；首轮只枚举 |
| DSI计数修复 | poweron错误出口与多次完整关启的真实函数测试 | 保留LK需要的常驻引用，不改未知MMIO/电源域 |
| 实机执行与串口 | 唯一读者、串行命令、现场文件hash、动作时间线、回退结果 | 与用户协调供电/接线；任何传输/回执不确定先取证 |

同文件不得由两个写代理同时编辑。主代理做最终diff与构建集成，review代理只读。局部测试通过立即归档，不必等待所有支线齐活才保存；但是未完成的草稿不能为了“已push”冒充发布版本。

### 三、离线恢复命令参考（本次仅写入文档，没有执行这些测试）

在工作区根目录，先核状态与输入；以下命令不访问串口：

```sh
cd /home/lxj/claude/6572
git -C fork_linux status --short
git -C fork_linux diff --stat
git -C z1a9_gpt status --short
cat out/Z1_STOP_LATEST.txt
python3 mainline_recon/tf_offline_20261201/stock_wiring/verify_stock_wiring.py out/forensic/stock_kernel.bin
```

准备好pytest环境后，可先对明确支线运行，分别保存日志与退出码：

```sh
cd /home/lxj/claude/6572/z1a9_gpt
python3 -m pytest -q scripts/tests/test_z1_charger_faults.py scripts/tests/test_z1_charger_safety_latch.py
python3 -m pytest -q scripts/tests/test_z1_battery_sample_errors.py
python3 -m pytest -q tests/test_z1_prepare_tf_fstab.py
```

MMC的 `fork_linux/tools/testing/selftests/mt6572/mmc_lifetime.py` 已知尚未适配新字段，WMT测试也有未完成fixture，先修测试和实现再运行；不要见测试报编译错就删断言。以上各命令不是“已保证能过”的承诺。先单项再一次相关广回归；不反复跑无关全树测试耗时。

编译新内核的工作树是 `out/z1_offline_fixes_20261201/kernel-source`，当前只有基线和.config，没有本轮草稿。不能在这里直接make就以为新修复已进去。复制前固定待验源码hash，复制后逐项回读，按 `build-baseline.json` 固定build标识；make `ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- zImage dtbs modules`，不设LOCALVERSION。旧全量构建已经验证过的源树/产物不得make clean。

### 四、串口热更新最容易错的环节

1. 抓包脚本是 `z1a9_gpt/scripts/z1_capture_mainline.sh`，根目录同名可能是历史同步副本；先核内容/哈希再选。它使用by-id固定设备、锁文件防并发、断线续写；镜像参数只是主机标注，不是从设备读回的版本证明。
2. `z1push.sh` 只写串口，从 `Z1LOG` 的追加日志查回执。抓包应是唯一读者；不要另起cat/python串口reader分走数据。使用实际确认的by-id设置Z1DEV，避免tty编号重用；CH340 921600，C3桥主机line coding 115200/UART端921600，不要混用。
3. 该工具默认普通console用户uid2000，root命令经z1_rootd投递。`--cmd`退出0只表示收到结束标记，仍须检查 `CMD_RC`；`--rootcmd`需要本次回执且 `###RC=0 ###DONE`。不把主机工具exit0等同于设备子命令成功。
4. 多次命令共享staging的cmd.sh/out.txt，必须串行、唯一token并核对当前请求。超时先查是否已执行、是否新boot、rootd是否存活；不要自动重复一次可能已生效的写入/重启。
5. 热推顺序是本机hash→上传临时件→设备临时件hash→备份live→保留元数据原子替换→live回读→激活服务→观察功能。任何一步失败都不能跳到“安装完成”。不要在输出噪声中把回显的命令内容误认为它的执行结果。
6. Settings installer的默认status可先核状态；prepare有192MiB data余量要求，apply目标分区需56MiB。脚本不会自动remount或重启。HAL有三个路径，实际目标见 `hot/audio/manifest.json`；先核谁被进程加载，别只改一个没被用的别名。
7. 只重启必要服务也可能导致前台或系统行为变化，必须留before/after日志；整机重启后stage会覆盖旧HAL，需再次读hash。验证持久化要用包含载荷的05/06或后续明确新boot，不能默默再次热推掩盖覆盖。

### 五、故障分流与验收矩阵

| 现象 | 首先区分/收集 | 不足以支持结论的证据 | 验收标准 |
| --- | --- | --- | --- |
| 音频页打不开 | Activity启动结果、crash/ART VerifyError、live APK hash | APK签名通过/脚本退出0 | 页面反复进入退出、普通/高模式切换、摘要同步与重启后保持 |
| 亮度一滑黑屏 | UART是否继续、uptime/boot_id是否换、Preloader是否出现、亮度是否为0 | 仅肉眼黑屏或仅max_brightness255 | 正亮度全区间、0/OFF、唤醒分别验证，无额外复位 |
| 自动关机 | 系统shutdown记录、panic/pstore、Preloader启动原因、供电动作时间 | RGU STA0、OCV减BATSNS、最后一条碰巧是音频log | 明确可重复触发与消除条件，跨正常/离线充电/纯电池场景 |
| 很卡/刷新低 | 同时取帧间隔、CPU/IO/热区、HWC copy/fence/vsync与后台崩溃 | 显示mode60Hz或一个平均FPS | 同场景对照，长尾帧与负载变化可解释，无功能退化 |
| 充电检测不准 | CHRDET、master实际状态、WDT间隔、IIO成功样本/年龄 | online=1或TEMP250 | 插拔/LK接管/故障切断/恢复与实际供电一致 |
| TF不识别 | mmc1 probe→400kHz识别→卡信息→数据错误分层 | 出现sdcard进程（可能只是内部FUSE） | 首先只读枚举容量/CID正确，再单独做授权挂载/读写/插拔 |
| 纯电池冷启失败 | 真正关机状态、按键事件路径、插电后的启动原因/RTC保存态 | Linux里KEY_POWER正常或休眠能唤醒 | 不插下载线的真实关机后重复冷启；插充电与纯电池分别记录 |

不要预设某次Preloader由硬件欠压、SoC watchdog、充电watchdog或音频唯一触发；充电watchdog设计上先影响充电，是否间接引发VSYS异常是另一个需要测量的链条。现阶段不应通过禁保护、提高CV/电流/温控阈值来“验证稳定性”。

### 六、日志选读路线与历史结论纠偏

这些文件本轮已确认仍在本地；各文件可能跨多次boot，先按Linux banner/Preloader分段，避免把两次启动的电压/uptime拼在一起：

| 日志 | 值得定位的证据/用途 |
| --- | --- |
| `mainline_recon/z1_boot_mainline_20261123_184337.log` | 旧#169 tinyplay/解锁音效隔离；作为历史触发证据，不替代#178现场 |
| `mainline_recon/z1_boot_mainline_20261130_134743.log` | #175启动/桌面附近复位、低电UI、电源与VCN28告警；关注实际采样序列 |
| `mainline_recon/z1_boot_mainline_20261130_140301.log` | 解锁后Preloader、后续充电模式；分开正常Android与charger启动 |
| `mainline_recon/z1_boot_mainline_20261130_143730.log` | 已见PCM RUNNING、system_server退出、离线充电复位等不同阶段，推翻“每次只能是首次播放”的过强归因 |
| `mainline_recon/z1_boot_mainline_20261130_232635.log` | 最后已知#178，验证真实DT/背光/HWC/频率/在线状态；没有已确认系统suspend |

对二进制夹杂UART日志用 `rg -a -n`，关键词限定文件、限定输出，避免扫描大型单行GitHub JSON/所有镜像。记录主机抓包时间、连接编号和内核uptime；捕获开始晚不等于设备之前无错误。pstore为空不能排除突然掉电或尚未保存的故障。

Gemini/GPT历史工作复盘优先 `docs/Z1_RESUME_AUDIT_20261130.md` 和实际#178反解：已修改源码、已编模块、已入包、已写板、已运行是五种不同状态。旧长对话里“全部修复/彻底解决”需以文件hash与实机证据重新判定，不继承结论措辞。旧温控审计描述未修代码，后续4070f9498已修；旧电池每轮1%描述也不能覆盖已合的四轮低压确认。

### 七、给下一模型的可复制起始任务

> 工作区是 `/home/lxj/claude/6572`。先读脱敏规则与 `z1a9_gpt/docs/Z1_STOP_HANDOFF_20261201.md`、配套状态JSON。用户此前要求暂停；只有明确恢复后才执行修复。不要改旧封存包或整树清理。读取两仓status/diff与WIP备份，先确认源文件hash。恢复离线时优先完成charger/MMC/WMT/电池未验证草稿，按实际函数测试、独立review、ARM编译、单项候选顺序推进；TF先枚举保持fstab不变。设备可用时先小包修Settings音频页并确认实际加载，再单变量查音频/亮度/卡顿/供电。不要把参考FuQuan代码直接替换本地架构，也不要声称所有bug已修。报告每项证据等级、未完成边界和下一次最小可判实验。

配套JSON记录关键源码和脚本的当前SHA、最后已知设备基线、已封存候选入口及未完成项；若与文件不一致，说明交接后有人继续编辑，应先看diff，不得用JSON覆盖现文件。


## 本地交接材料包（用于转交，不是刷机包）

`bridge_backups/products/products_z1_pause_handoff_20261201_021458`，同名 `.tar.gz` 为便携副本。包含本文、机器索引、13份当前WIP源码/测试副本、既有暂停diff、TF/PM报告及旧候选manifest/验证索引；不含boot/system镜像，也不代表WIP通过验证。包内 `SHA256SUMS` 可核完整性，`README.txt` 标明禁止直接部署。

GitHub只推送文档与状态索引，未上传本地日志、WIP代码或材料包。新模型若不共享此工作区，须由用户提供材料包/所需日志；仅克隆公开仓库不能假定拿到了本文所列的本地未提交代码。包不包括完整串口日志与原厂内核，后续需要时按原路径/hash另取。
