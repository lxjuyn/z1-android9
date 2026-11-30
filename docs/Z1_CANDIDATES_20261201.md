# Z1 离线候选与下一轮统一验证交接（2026-12-01）

本轮按“先做，多做几份可能的东西，明天统一验证”完成离线修复、交叉审查、构建与打包。**本轮没有串口下发、热安装、刷机或重启设备。以下都是待上板候选，不是实机验收报告。**

总目录：`out/z1_candidates_20261201/`。入口 `README.md`，完整哈希与机器可读列表在 `SHA256SUMS`、`manifest.json`。最终完整归档：`bridge_backups/products/products_z1_candidates_final_20261201/`。不含 system.img，也不需要为每个试验重刷 system。

## 1. 当前基线与工程结构

| 路径 | 作用及本轮处理 |
|---|---|
| `fork_linux/` | 主线内核源码；main 已提交 RTC、thermal 两项修复 |
| `z1a9_gpt/` | Android 适配、HAL、Settings 修补器、串口工具和测试；保持现有工作分支 |
| `out/z1_candidates_20261201/kernel-source/` | 独立构建工作树，起点 `4e88ac1a4`；没有在主源码树 clean 或覆盖旧编译产物 |
| `out/z1_candidates_20261201/packages/` | 7 份 boot，每份都有输入哈希、回滚 boot、manifest 和 SHA256SUMS |
| `out/z1_candidates_20261201/hot/` | Settings、音频 HAL、录音策略、诊断工具、GPS 探针小包 |
| `mainline_recon/`、`bridge_backups/products/` | 实机历史日志与离线取证/构建/审查归档 |
| `out/r7_gnss_md1_audit/source/` | MD1 单独支线；不能直接整体合并到 Android 主工作树 |

上次实际刷入的是 `out/r7_boot_hotfix_20261130/boot.img`，内核 #178，SHA256 `eee33a8babca3b24035cd42fe07c3d0a0be370d97370fd4c4415e43e7af2d268`。旧 system 仍为 R7 综合包，SHA256 `6033cd5419d2d5ebd038118b7b6067f8889b3ba508efdfd1e16abf53e8ae5d22`。旧现场 Settings SHA 为 `a9f8d0c286bf0ca40928ff4c42adeed238099da71aaa3b3cc6898b5035f3bda4`；明天必须重读，不能把旧记录当作当前值。

此前 Gemini/GPT 的工作包括声音页补丁、充电 WDT 强制写、LK 已开充电的接管、充电 HV 位修正、AFE IRQ 生命周期、录放双工 VCM、低压 UI 确认和背光 max=255。部分已进 #178，部分仅在主机。本轮基于实际 #178 反解和源码审计继续收口；不能用“源码有修复”代替“板上运行并通过”。既有未提交的稳定性/背光/旧打包脚本仍保留，未整批混入提交。

完整问题依据见 [源码审计](Z1_FUQUAN_SOURCE_AUDIT_20261201.md)；参考 FuQuan 的源码已固定提交并核过文件哈希。本轮没有另换参考版本或整体照搬另一设备驱动。

## 2. 七份 boot 的唯一改动与用途

目录均相对 `out/z1_candidates_20261201/packages/`：

| 目录 | 改动 | boot SHA256 |
|---|---|---|
| `00_shipped_control` | 已刷 #178 原样保存，已知问题仍存在 | `eee33a8babca3b24035cd42fe07c3d0a0be370d97370fd4c4415e43e7af2d268` |
| `01_rebuilt_control` | 同一内核起点/配置重新全编，#179 构建标识；用于区分构建差异 | `35c4d2cd0fc67121160247eb9aa94b04959b9f4887bb9c60d38e1247337817bb` |
| `02_rtc` | 相对 01 只修 RTC 年份与 FG 位域 | `dd2ba8f9ba9885b2a5c738a4ba014d57da7c090412d5b733eab5a02396065ed9` |
| `03_thermal` | 相对 01 只修 MT6572 校准有效位、ABB 索引及无效采样 | `760a6eb99359b9582d35d1c9313acb0ecfc0c5e2468771cb769cafed528a362d` |
| `04_rtc_thermal` | 02、03 的组合；原 #178 ramdisk 不变 | `014f8ffb16a8117f757685975da80937e79492db8ecdb0e0dc8704983a6216a4` |
| `05_audio_only` | 原 #178 内核＋最终音频 HAL；便于单独比较音频 | `2f7e759048367708065570d5e9b6e17072dbbcb321f289ebecb39326c133e1e7` |
| `06_rtc_thermal_audio` | 04＋最终音频 HAL；收敛后的组合候选 | `fcebb5d08f97252594231d5a59c485b3ad4bece2aaf0ae3c89dd3167cf4bca84` |

01 为 6,203,392 B，其余 6,207,488 B，均小于 6,291,456 B，最小余量 83,968 B。每份 `rollback.boot.img` 都是 #178 原样件；它是版本回退件，**不是已证明供电/冷启动稳定的版本**。

01–04 保留 #178 的 DTB/rootfs 字节。05–06 仅替换 ramdisk 的 `z1_audio.primary.mt6572.so`，并把 `/chosen/linux,initrd-end` 改为 `0x842c651a`；未动 stage、HWC、背光、供电、OPP 或温控阈值。两个音频包的 ramdisk 与 DTB 完全一致。

构建器每份重复构建并逐字节比对。独立审查没有调用构建器：另解析 Android/MTK/zImage/FDT/newc、重算 boot ID、逐记录比较内容和元数据，7 份全部通过。记录：`products_boot_packages_crossreview_20261201_0150/`。`superseded/` 中早期音频包仅留取证，已移出最终候选清单。

## 3. 修复内容及证据边界

- **RTC，`4ad15fbd8`**：MT6323 原厂硬件年份以 1968 为零点，驱动按 +68 转成 `rtc_time`，时间/闹钟统一；避免 core 默认范围折返。FG 只更新 `[14:8]`，保留 bit15。10 组边界日期、51,200 组 FG 组合及故障注入通过；独立 Python 日历 oracle 穷举 1968–2095 的 46,752 天。Linux 公共 RTC API 仍拒绝 1970 年前日期。**以前已写错的年份无法自动识别迁移**，须先读原始字段再可信校时；没有修改 BBPU/解锁序列或冷电源键逻辑。
- **温控，`4070f9498`**：ver0/ver1 有效位先判定，未知/无效 efuse 保持完整默认值；物理 ABB sensor1 使用正确校准槽5，默认值同步映射；raw0 不再假报 0°C，全无效返回 `-EAGAIN`。真实函数测试及 7 个错误变体检验通过。未改转换公式、硬件 mux、OPP 或保护阈值；真实 efuse、ABB 通道和卡顿因果仍待板测。
- **音频，`8fd5106`**：独占耳机/听筒请求关闭外放；standby 不恢复旧 endpoint/boost；失败完全清理后释放输出所有权，未清理完保持独占；DEFAULT/NONE 回调与 write 一致使用普通模式。普通/高音量/耳机 `0x5514/0x7714/0x2214` 机制保留。22 组 ARM/QEMU、原 3 场景红绿对比、独立错误接管以及三条真实 Android 加载路径全部通过。**不代表物理插孔检测、音量、失真或解锁复位验收通过**。详见 [音频候选](Z1_AUDIO_ROUTE_CANDIDATE_20261201.md)。
- **Settings**：此前确定的 ART VerifyError 补丁继续使用，本轮补可回滚的小包安装工具；不会因为 APK 能签名就宣称页面已打开。7 项真实文件/故障用例通过；设备同款 ARM `z1_b32` 在 Android QEMU 中重建 APK，结果与预期完全一致。chown/SELinux 宿主测试使用桩，设备上另验。
- **诊断工具，`a41b69b`**：只读快照与 CPU max=1001000 kHz 的 apply/status/restore；保存原 min/max/governor 和 boot_id，拒跨启动/检测到的外部变化，支持中断恢复。11 项真实 shell 测试＋4 项独立补测通过。不改 GPU、调压或温控阈值；sysfs 无原子 CAS，快照也不保证所有 sysfs 访问的总 deadline。

所有内核变体完成 `zImage dtbs modules` 构建。432 个模块和 Module.symvers 与重编对照逐字节一致，配置 SHA `0d31559b2c51f4d43287228203d9298def39f5bd7c00b02544bc3f953b0119f7`；版本保持 `7.0.0-rc7-z1+`，未设置 LOCALVERSION。

一次广域宿主回归：`pytest -rs tests wifi/conn_soc_psm scripts/tests scripts/r5g_audio/tests scripts/z1deploy/speaker_settings` 为 **293 passed, 3 skipped**。该次收集时 installer 为4项，后续修订已单独重跑最终7项；新诊断工具另跑11项，不能把这些计数直接相加称为一次全树结果。3个跳过分别缺固定 Android BT probe、历史 factory/candidate 镜像、物化 writev 模块。记录：`host-regression.log`。既有录音策略静态断言也已按已提交 `6ae5279` 修复收口为 `777650c`。

## 4. 小包与热更新安排

### `hot/settings`：先修声音页

UART 只需补丁 6,366 B、安装脚本；`z1_b32` 如板上已有正确件可复用。期望 helper SHA `5572f6b4ca9299122cc76e3180b9ee4b9bf89f729f444fbc5c12e389d3b1c8d7`。默认板端 helper 路径 `/data/local/tmp/z1stage/z1_b32`，APK `/system/priv-app/Settings/Settings.apk`。

新 APK SHA `a738dd209e3acbf929d8c4c34c2080c83afac3cc93849baf812b8641dbaf7af3`，49,697,541 B。补丁基底是**原 APK＋解出的原 classes.dex 拼接**，不能直接对 APK 使用补丁。安装器逐项校验基底、DEX、拼接基底、补丁、新 APK 哈希。

上传到独立 `/data/local/tmp/z1stage/soundfix/`，root 明确执行：

```sh
sh /data/local/tmp/z1stage/soundfix/install_sound_fix.sh status
sh /data/local/tmp/z1stage/soundfix/install_sound_fix.sh prepare
# 检查准备回执、system 挂载和余量后，再执行 apply。
sh /data/local/tmp/z1stage/soundfix/install_sound_fix.sh apply
am force-stop com.android.settings
am start -a android.settings.SOUND_SETTINGS
# 需要撤回时：
sh /data/local/tmp/z1stage/soundfix/install_sound_fix.sh rollback
```

prepare 需要 data 至少192 MiB可用，原子替换要求 APK 所在分区至少56 MiB可用。脚本不自动 remount、不重启系统。安装时系统须可写；保留原属主0:0、0644和实际 SELinux label，同目录新文件验证后才 rename。原 APK 与状态放在 staging 的 `state/`；保留到验收结束。rollback 不依赖新候选缓存仍存在。成功安装后重读 live hash，再观察声音页与 crash 日志；“文件传输完成”不等于“已安装/已加载”。

### `hot/audio`、`hot/capture_policy`

HAL 13,776 B，SHA `0a2c5eaf2d39763f63ab46fc37624ff95c0a31b84986a2bc0c5996e8b428a338`。包含从实际 #178 rootfs 提取的回滚 HAL。三个别名都列在 manifest；先核对 live 三份旧哈希和进程 maps，再备份/同目录原子替换、保留权限和标签，确认实际 HAL 宿主服务后重启对应服务及 audioserver，最后检查新库映射和播放。**仅复制库不会替换进程中已加载的旧库。**

#178 和 00–04 的 stage 每次开机覆盖这三个别名；05/06 已同步 ramdisk，冷启才能保留新 HAL。录音 XML 是此前 `6ae5279` 已提交但旧 system 未集成的修复，单独包带从旧 system 提取的回滚件；另作策略重载试验，不与声音页 VerifyError 测试混为一步。

### `hot/diagnostics`、`hot/gps_probe`、`md1_offline`

先采快照，再在相同页面、供电、GPU 策略下比较 CPU cap，结束 restore。不要在两个样本间同时改音频/亮度/充电线，然后声称某个变量有因果效果。温度属性仍可能含固定25°C，不能作为电池 NTC 已好的证据。

GPS 保持 framework GNSS gate，先用独立进程 `load` 探针，审查后才分开运行 `init` / `start`。有超时不等于 vendor 硬件状态已复原；init 所启动的 mnld 不属于探针子进程。探针及详细限制随包，不输出坐标，不宣称定位成功。

MD1 本轮携带既有离线资源/固件契约结果，支线提交 `e7aca684`；尚无可加载的完整 CCCI/RIL 方案。不能用“离线验了固件头/地址”声称基带启动、SIM、语音或数据可用，不写 NVRAM。

## 5. 明天建议执行次序

1. 先启动唯一串口抓取，核实当前 boot、APK/HAL 哈希、供电/电池读数及可用空间；保存新基线。先分清背光熄灭、Android 崩溃和 Preloader 重启。
2. 优先 Settings 小补丁，验证声音页可打开；保存 before/after 页面与 crash 证据。暂不同时测试高音量和极低亮度。
3. 相同场景采帧时间/快照，必要时仅改变 CPU cap；恢复后再试音频 HAL 路由。先普通模式低系统音量，记录 mixer/DAPM/实际输出，再比较高模式。
4. 小包通过后可直接测试06组合 boot，验证冷启持久化、RTC、温度和长时间运行。**不要求依次刷完7个包**；若组合失败，再按02/03/05回退隔离。01仅用于排除重编差异。
5. 刷 boot 时遵守既有流程：先起 `tools/flash_with_retry.sh`，再通知用户插下载线/触发握手；严格读回。正常启动拔PC下载线、UART保留。异常后先留日志和回滚，不重复整包system写入。
6. 稳定后分别进行充电/拔充电、纯电池冷开机、RTC跨重启、亮度正值/灭屏唤醒，再做GPS分阶段。每次记录候选ID、输入哈希、boot_id、动作和结果。

## 6. 没有解决或没有完全验证的问题

| 问题 | 当前边界/下一项证据 |
|---|---|
| 自发关机/瞬时 Preloader、直接电源键冷启失败 | 根因未证；本轮未动LK/Preloader/BBPU。需要复位前电源/按键/RTC现场，不能把锁存OCV与当前BATSNS差值直接当电气压降 |
| 电池/充电检测 | NTC接线及标定、越界温度门禁、充满/再充/超时/故障状态机、在线喂狗与睡眠、采样失败可见性仍不完整；未提高充电电流或CV来试错 |
| 亮度滑动黑屏 | #178已含正亮度不量化成0；整机重启与背光熄灭必须分辨，尚无完整板测通过 |
| 卡顿/低刷新 | 已有新HWC仍需进程maps＋帧时间、copy/fence/vsync、温控/负载配对；温度修复不等于已证明卡顿根因 |
| 物理耳机检测 | DTS/MFD/声卡通知链未完整接通；HAL软件路由修复不能代替插孔检测 |
| WMT VCN28 | 已证实关闭了未取得引用的rail，仍待按实际部署源码修所有权/错误展开；本轮未混入无线模块候选 |
| eMMC | reset/clock无限轮询和请求生命周期等审计项尚待专门修复；当前候选没动这些驱动 |
| GPS/基带 | 仅诊断/离线契约推进，尚无实机功能验收 |

本轮固态盘尚有约39 GiB；机械盘仅约2 GiB。构建与新包都留固态，未移动频繁读写的编译树到机械盘，也未再复制900 MiB system镜像。
