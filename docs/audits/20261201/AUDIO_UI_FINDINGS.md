> 证据目录说明：本报告引用的本地 `*_refs/`、探针及日志相对路径，均位于工作区 `mainline_recon/fuquan_audit_20261130/`；这些原始材料未全部随公共 Git 仓库发布。

# Z1 音频与 Settings 专项源码审计

审计时间：2026-12-01 00:55，接续 11-30 固定源码取证。范围：当前 Android 9 Settings、primary HAL、MT6572 AFE、MT6323 codec、耳机检测、部署链。只读生产代码；未连接/写板、未改 kernel/HAL/APK。下列缺陷不是“自动复位最终根因”清单，离线测试不替代上板验收。

## 1. 参考资料能证明什么

- FuQuan kernel 固定 `990c5fc2207f0c787fdff75d38ef3c1003768fd9`；device 固定 `4441f8e041d3499d53c94bf49efacdef42a0a6d1`；bootloader 固定 `bcadfd8cd03107752f4814cc2ce6cffa11c9d34c`。本地下载 URL/哈希见 `audio_refs/download_manifest.json`。
- 完整 sound 子树 API 列表 `audio_refs/sound_subtree.json` 共 3105 项、`truncated=false`，没有路径含 mt6572/mt6323 的驱动；实际音频实现是 MT6580/MT6350/A1260。Z1 defconfig 和 Android17 fragment 未提供相应 Z1 音频驱动使能。因此不能把该仓音频代码当作已验证的 MT6572/MT6323 金标准。
- [FuQuan Z1 DTS](https://github.com/FuQuan233/android_kernel_aic_a1260/blob/990c5fc2207f0c787fdff75d38ef3c1003768fd9/arch/arm/boot/dts/mediatek/mt6572-jiabo-z1.dts#L19) 19–35 行给出 GPIO140 外放与 GPIO135/EV_SW/SW_HEADPHONE_INSERT 检测；这是可对照的板级线索，不是本机接线实测。
- [FuQuan device 音频策略](https://github.com/FuQuan233/android_device_jiabo_z1/blob/4441f8e041d3499d53c94bf49efacdef42a0a6d1/rootdir/audio_policy_configuration.xml) 使用 version7/HAL3/AIDL 路线，不能直接替换当前 Android9/HIDL2/legacy primary XML。可以借鉴显式 attached microphone、正确输入 route 方向和耳机设备枚举。

## 2. 当前真实产物与部署边界

| 项目 | 已知状态 |
|---|---|
| 当前 boot | `out/r7_boot_hotfix_20261130/boot.img`；内核 #178，HEAD4e88ac1a4；boot 已刷写读回通过 |
| ramdisk primary HAL | `3fc2d96e91d57ff6ddeef7374700f16f4e74de926c85249bb96620a0f7c7c435`，与当前 tracked HAL 成品相同 |
| ramdisk AFE KO | `1be1ffce3af22339c1bf28a5fce50fe36d96ab786ccf0dadaf7fec3e0efb56ef` |
| ramdisk codec KO | `50534e2db9079daa11097743e2466aeaca5901767d785f4b303fc467d84037dc` |
| 板上 Settings 最近读回 | `a9f8d0c286bf0ca40928ff4c42adeed238099da71aaa3b3cc6898b5035f3bda4`，只有 constructor 修复，声音页另一处 VerifyError 仍在 |
| 主机新 Settings | `a738dd209e3acbf929d8c4c34c2080c83afac3cc93849baf812b8641dbaf7af3`，主机修复验证过、未安装 |
| 音频策略 | 出货 system 仍旧 SHA954d41…；最新源码 SHA41d4d0…；未取得后续板上新策略 SHA，不能声称已部署 |

`audio_refs/current_boot/records.json` 为真实 boot 反解记录。`current_boot/z1stage_boot.sh:565–575,598–600` 每次启动从 ramdisk 写入三条 HAL 加载路径和两枚音频 KO；因此仅热换 system 对应件会在冷启被覆盖，须同修 stage 活跃覆盖机制或下一次 boot 携带它们。该脚本没有 primary policy 更新项。#178 日志 `z1_boot_mainline_20261130_232635.log:1650–1914` 的 16 modules/0 failures 仅证明模块装载，不能证明 jack probe 或声学输出。

## 3. 已确认的问题

### A1 — P1：Settings 音频页 ART 校验失败仍在板上，修复待热部署

证据：`mainline_recon/z1_boot_mainline_20261130_143730.log:12044,12078`，`AudioSwitchPreferenceController.findActiveDevice(int)` v4 Conflict/Integer；MediaOutput 控制器类无法加载。当前板上基底 SHA 已在 #178 root 预检核对；后续 6366B patch 上传中设备复位，未执行安装。

根因：旧 null guard 把已覆写为 profile 引用的 p1/v4 重新合流到仍需原 integer stream 的分支。与 `Z1SpeakerVolumePreference.smali:7` 的 `.registers 3→4` 构造函数修复独立。

修复已在 `scripts/z1deploy/speaker_settings/fix_audio_switch.py:75–98`、对应源码补丁完成；4 项 DEX 回归通过，目标APK可重现且签名/zipalign通过。详情 `scripts/z1deploy/speaker_settings/SOUND_PAGE_FIX_20261130.md`。后续只传 6366B patch、板上对已知基底重建并核对目标 SHA、原子替换、重启 Settings；不需重刷 system。验收：重复进入/退出声音页、蓝牙页、切普通/高音量，无 VerifyError，焦点真正停留声音页。

### A2 — P1：耳机自动检测链未接通，现有增益防护不能等价为物理耳机保护

证据：真实 `appended.dtb` `/sound` 只有 compatible/speaker-enable-gpios/mediatek,platform/mediatek,audio-codec/status，缺 `mediatek,accdet`。本地 `fork_linux/arch/arm/boot/dts/mediatek/mt6572-z1.dts:322–329` 同样缺；`mt6323.dtsi` 无 ACCDET 节点；`drivers/mfd/mt6397-core.c:126–180` MT6323 cells 无 accdet child。`sound/soc/mediatek/common/mtk-soundcard-driver.c:247–263` 只有存在 phandle 才赋 accdet；机器驱动 `mt6572-mt6323.c:123–124` 无 accdet 时直接成功返回、不创建 Headphone Jack。

触发/影响：物理耳机插拔没有当前 ALSA jack 路径更新 Headphone/Speaker pin；`mt6323-accdet.ko insmod OK` 只注册了驱动，不能当检测工作。HAL `audio_primary_z1_poc.c:407–415` 与 codec `mt6323.c:233–253` 检查的是软件 pin 状态，并非对真实插头的独立测量。若 framework 仍选择 Speaker，不能保证插入耳机时及时退出 speaker gain。

参考 DTS 给 GPIO135 switch 路线；须先按原厂源码/板上 gpio 取证确认电平，再完整连接 input/Android route/外放开关，或完善 PMIC ACCDET 的 DT/MFD/IRQ。不要仅加空 phandle 或按参考强制引脚。验收涵盖带/不带麦耳机、开机前已插、连续插拔、播放中插拔、待机插拔，验证 input 事件、Android 设备、DAPM/GPIO140 与增益读回。

### A3 — P1：HAL 只切增益和 Headphone pin，没有实现独占外放/耳机/听筒路由

源码：`audio_primary_z1_poc.c:243–281` 将所有非“恰好 Speaker”的 device 归为 mode2，设置 Headphone Switch，却从不操作 Speaker Switch 或 Earpiece Route Switch；`scripts/r8_audio/z1_audio_route.sh:27–35` 启动默认 Speaker Route=1、Speaker Switch=1。机器驱动 `mt6572-mt6323.c:30–44,63–68` 外放端点才控制 GPIO140。策略却对外宣告 Earpiece/WiredHeadset/WiredHeadphones（`stock/primary_audio_policy_configuration.xml:21–33`）。

独立 ARM/QEMU 契约探针复现（生产 HAL 源码未改）：

- exclusive EARPIECE：函数返回成功，Speaker Switch=1、Headphone Switch=1、Earpiece Route=0；独占路由契约 3 断言失败。
- exclusive WIRED_HEADPHONE：函数返回成功，Speaker Switch 仍为1；应关闭外放的断言失败。

说明：Z1 外放本来经 HP Driver，共享 HP Driver 是正常设计；不能拿 HP Driver 有电判断错误。这里缺陷是独占耳机/听筒请求未关闭外放 endpoint/GPIO140，且 Earpiece route 根本没有启用。Speaker Gain/Boost 归零只能降低增益，不能代替关闭外放。

证据 `audio_refs/route_audit.log`；完整原源码/头文件/探针/命令/ARM可执行文件在 `bridge_backups/products/products_audio_route_audit_20261201_005326/`。这是离线控制流复现，实际漏声仍待板测。修复方向：显式设备集合→独占/组合路由矩阵，先静音旧通路再按次序开新通路；硬件不存在的听筒不要在策略广告为可用。验收必须检查 GPIO140/DAPM 与实听，不能只检查PCM数据没被 boost。

### A4 — P2：standby 按旧快照恢复 Headphone pin，会覆盖更新的插拔事件

源码 `audio_primary_z1_poc.c:259,217–239,288–295` 在第一次输出保存 pin，standby 不区分外部更新便写回 saved_headphone。

离线复现：开始 Speaker 播放时保存 HP=0；模拟外部 jack 插入将 HP改为1；standby 后 HP恢复0，契约失败。证据同 `route_audit.log` 的 audit-stale-pin。由于A2当前未接通，这不是已有真实jack竞态日志；是接通检测后会暴露的确定控制流问题，外部tinymix也可触发。

修复应明确 route 所有者：真实插拔状态不应由输出流结束时旧快照回写。须一起审查失败回滚与切换，避免只修standby但错误恢复路径仍反向覆盖。

### A5 — P1部署缺口：录音策略源码修复未进入已刷 system/boot

只读 debugfs 提取 `r7-comprehensive-20261129/system.img:/vendor/etc/primary_audio_policy_configuration.xml`，1790B，SHA `954d41f1838921c3fd4d75ad9660b1c63204806021208afe9cf815cb84424f37`。归档为 `audio_refs/primary_audio_policy.shipped.xml`。14:37现场日志 `10741–10743` 读到相同 SHA。

旧策略缺 attached Built-In Mic，包含无效 `AUDIO_INPUT_FLAG_PRIMARY`，把输入 route 写成 sink=Built-In Mic/sources=primary input，方向反。源码提交6ae5279的当前XML已修，SHA `41d4d0e4b074f30053bc73c19affd77f21c53f7a027f559127bda3c77131e2cb`；boot-only更新没有复制XML。22:26/#178日志没找到新版策略读回；所以应写“部署未证实，出货镜像确定仍旧”，不可由未找到日志推断绝无任何未记录热写。

修复方向：单独热传约1.8KiB XML，核对正在使用的 include 路径、SHA/属主/模式/标签，受控重启 audio 消费者。验收 `dumpsys media.audio_policy` 实际输入设备/route，录音启动、非全零、静音/解除静音，分别先录后播、先播后录及各自停止。无需900MiB system重刷。

### A6 — P2：AFE空闲关断/时钟生命周期未完成

源码 `mt6572-afe-pcm.c:905–908` probe 即 `devm_clk_get_enabled`；无 runtime PM/suspend/shutdown回调。`346–367` prepare打开DL SRC/I2S/共享ADDA/AFE；STOP `517–524` 只关DL1 memif和IRQ，AWB STOP `485–494`只关UL SRC/AWB/IRQ，hw_free `459–468`只清AWB连接；共享AFE、DL SRC、I2S没有“最后一个用户退出”清理。

这是源码确定的电源管理缺口，可能增加静置/播放后耗电；没有测得增加多少，也不能直接解释当前180秒复位。不能简单在任意STOP关共享时钟，否则会破坏duplex/FM。应建DL1/AWB/FM共享用户计数与顺序，先离线验证、再比较冷启动未放音/放音结束/录音结束的时钟与耗流。

### A7 — P2错误路径：若PMIC访问失败，部分codec事件仍报告成功并留下逻辑活动状态

`mt6323.c:440–503` MIC event 忽略 regmap 和 `mt6323_top_trigger()` 结果并设 mic_pwr；`149–165` 时钟事件、`196–226` DAC事件也吞错误。与 downlink NEWIF `169–187`、HP event `272–309` 检错/回滚不一致。

触发：PMIC wrapper/regmap返回错误。此时DAPM认为阶段成功，后续可在部分上电状态工作；不是已观测本机该访问失败，不能把它升级为复位根因。修复应逐段检查结果、恢复已改寄存器/状态，故障注入验证上电/下电每一步返回失败时不误报活动。

## 4. 已修项及仍不能作出的结论

- #178 包含 codec playback stop保留mic VCM（2564180f5）及AFE sync_stop/synchronize_irq（44f9f8a20）。后者离线生产callback竞争测试通过。不能解释成所有音频起播复位已修。
- `mt6323_top_trigger` bit0→bit8 已和原厂反汇编核对；无证据支持盲回退为0x0303。
- Z1路由走 HP Driver→GPIO140，内部Class-D未串入当前Z1端点；不要把两个扬声器架构混起来。
- 当前普通模式 AUDTOP_CON5 PGA0x5500（完整值通常0x5514），高音量0x7700（0x7714），耳机0x2200（0x2214）。HAL数字增益高模式最大1.25倍并按block限峰。匹配寄存器与数字数据不等于原厂实测声压/失真一致；Settings当前摘要“已对齐原厂响度”比实际验收证据更强，应在声学比较前修正文案或明确标为目标设置。
- 14:37日志 `488–496` 曾有 pcm0p RUNNING/hw_ptr830880。它反证“每次打开PCM必复位”；不证明出声/增益正确。新#178无正常完成启动即180秒复位，故不能仍只归因Unlock.ogg。
- `pcm-step-arm` 已编；目前没有完整、可归因的 open/hw/sw/prepare/write/start/stop 对照实测。后续供电恢复再做，先静音、不接高音量对照，把复位边界与硬件供电记录一起取得。

## 5. 验证记录及测试覆盖缺口

本地前序审计保存：`audio_refs/settings_validation.log` 4/4 PASS；`audio_refs/hal_host_validation.log` 策略5例+17个HAL ARM mock场景=18/18组 PASS；`audio_refs/afe_lifetime_validation.log` 生产AFE STOP/IRQ barrier PASS。这些测试没有全链耳机输入/真实外放开关场景。

本轮新增**审计复现探针**：`audio_refs/route_audit.log`，3场景预期失败共5条契约断言。它不是修改后的绿色回归套件：EARPIECE与WIRED输出隔离及外部pin事件保持缺失确实被现有mock绿测遗漏。归档内 `COMMANDS.txt` 可复跑；源HAL快照SHA与生产源码一致。未改任何生产源码/镜像。

## 6. 建议修复顺序

1. 电源恢复后先采集供电/复位证据，使板能稳定完成启动；本审计没有把供电判断为已确定根因。
2. 热装6KiB Settings补丁并核SHA；热装正确primary XML。分别验证页面和录音，不混成“一次上传即都通过”。
3. 接通并验证物理jack事件，再同时完成HAL路由所有权/外放隔离/快照恢复修复，增加真正端点状态测试。
4. 在可重复测试基础上验证普通/高音量实际寄存器、GPIO与听感；进行PCM分阶段与duplex测试。
5. 完成AFE空闲电源生命周期和PMIC错误回滚，比较稳定性与耗流。内核内建改动走boot-only；HAL/脚本/XML/Settings优先小文件热迭代并保证冷启持久化。
