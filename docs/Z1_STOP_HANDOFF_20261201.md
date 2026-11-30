# Z1 暂停交接（2026-12-01）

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
