# Z1 续接审计与热更新记录（2026-11-30）

本记录区分仓库源码、本机成品、设备实际运行版本。宿主机测试通过不等于上板问题已经解决。记录随本轮验证更新。

## 工程结构与当前基线

| 位置 | 职责与边界 |
| --- | --- |
| `fork_linux/` | Linux 7.0-rc7 内核仓，分支 main；ASoC、MMC、MT6323 充电/ADC/RTC、电源域、Lima、DTS。 |
| `z1a9_gpt/` | Android 9 适配仓，分支 work/driver-recovery-20261110-215207；HAL、Settings smali 补丁、驱动外编、ramdisk、构建/串口部署/测试。 |
| `a9_wt/` | 旧 A9 内核 worktree，不作为本轮当前内核构建树。 |
| `out/r7_comprehensive_20261129/` | 已刷基线的 boot、模块、APK、manifest 与回滚 boot；不是本轮所有修复的最新集合。 |
| `mainline_recon/` | 串口原始证据、构建与回归日志；日志可能含 NUL/CR，检索使用 `rg -a -n`。 |
| `bridge_backups/` | 改前备份与 `products/` 编译归档，不随意清理。 |
| HDD `z1-archive/` | 冷历史镜像、完整 system 包。SSD 当前约 44GiB 可用，HDD 仅约 5.7GiB；本轮避免再复制多份 900MiB system。 |

已刷基线 boot SHA256 `0de8a97ebbd15d7dab2e25418863cb6398b38cbdd3f9d81294274b040f78847d`，system SHA256 `6033cd5419d2d5ebd038118b7b6067f8889b3ba508efdfd1e16abf53e8ae5d22`。最新串口 `mainline_recon/z1_boot_mainline_20261130_222658.log` 的本次开机仍是内核 `#175 Sun Nov 29 19:03:04`，不能将今天内核源码的修复称为已运行。

实际启动链为 LK/ATAG → appended DTB 的 zImage → MTK ROOTFS ramdisk → Android system/data。控制台 CH340 by-id、921600；下载口和串口口是两个接口，不能混用。电脑下载线可使启动停在下载模式。

## Gemini / 之前 Codex 已做与尚未闭环的工作

1. 已做内核源码提交：`2564180f5` 双工录音 VCM 保持、`44f9f8a20` AFE IRQ 停流同步、`16b9b8860` 持续低压 UI 收敛。此前编译归档位于 `products_repair_kernel_20261130_140817/`，未刷入本次现场。
2. 已修 Settings 扬声器偏好构造函数 `.registers 3 → 4`，可复现成品 `products_ui_registerfix_20261130_135446/Settings.serial.apk` SHA256 `a9f8d0c286bf0ca40928ff4c42adeed238099da71aaa3b3cc6898b5035f3bda4`。22:26 串口记录其补丁已热安装，不能据此认定音量页已修好。
3. 已修输入音频策略：Built-In Mic attached、输入 flag 与 route 方向。另一个静态策略测试的未提交同步修改仍需与整个测试集一并检查。
4. 已编 `pcm-step-arm`（`products_pcm_step_20261130_135900/`），可在 open/hw/sw/prepare/write/start/stop 前后记录 kmsg。没有完成一次可证实根因的板级分阶段隔离。
5. HWC 下午修掉 NDK 与设备 libc++ ABI 不兼容，成品 `products_hwc_ndk_fix_20261130_152001/hwcomposer.z1.so`，SHA256 `e72f4905e06cd94b63f502a74bd22389df48a1734db6a5125f7e3525a414f976`。14:37 日志有实际 composer mmap 证据；22:26 新开机却被 ramdisk 的旧件 `5896e4f2…` 覆盖。工作副本在 `/data` 不代表已被加载。
6. Gemini 留下的 `z1_charger.c` probe handoff 修改、`z1stage_boot.sh` debugfs 前移、可靠回执的 `z1push.sh`、repair-only 打包器等尚有未提交状态；开始接手时已核对 git status，没有把其它历史 GPS/背光/manifest 改动一并当作本轮修复提交。
7. 冷数据迁移已经完成；无需重做。此前全扫有一项策略断言冲突，不能把旧报告的“全部通过”当作当前全套测试结论。

## 本轮发现的确定问题

### 声音页是另一处 DEX 校验失败

14:37 串口日志 `rg -a -n` 约 12044–12078：`AudioSwitchPreferenceController.findActiveDevice(int)` 在 `[0x39]` 的 v4 类型为 Conflict，调用要求 Integer。A2DP/Headset null 分支回落时，p1 已由 stream int 覆写为 profile 对象，后续再次把 p1 当 int。MediaOutput 控制器继承失败，导致整个声音页打不开。此问题独立于 speaker 构造函数的 locals 修复。

修复策略是 profile 不可用就返回 null，保留其它蓝牙 null 防护；通过验证旧 DEX 指令后仅改两处 branch offset 与 DEX 校验字段，避免整段重汇编改变无关指令。部署使用相对已知旧 APK + 解出 DEX 的 Z1PT 小补丁，完整 APK 必须先在主机验证签名、zipalign、目标 SHA，然后在板重建读回 SHA，再原子替换。

### HWC 修复缺少持久化/加载核验

启动脚本支持 `$STAGE/active/hwcomposer.z1.so` 及 `.hwcomposer.z1.so.pin`。pin 的内容是当前 ramdisk `/hwcomposer.z1.so` 的 SHA，不是新库 SHA，也不是 Linux boot_id。必须在同一 boot 基线下生成 pin，下一次新 boot 候选变化会使旧 pin 失效。

禁止原地覆盖 mmap 中的库；先同目录临时文件、模式/属主/标签、cmp，再 rename。文件更新后重启消费者并核对 `/proc/<composer_pid>/maps`。只给文件或 property 打上新版本不构成加载成功。

本轮已将 Gemini 的四个 HWC 源码/构建/测试文件独立提交并推送为 `bca19bc`；fence 53、copy 10、power 22、policy 15 场景通过，修复件通过设备库动态符号闭包，旧件被同一 gate 拒绝。板级流畅度仍待新一轮测量。

### 亮度操作附近发生整机复位

22:26 日志 `5283–5289`：uptime 2168.18–2168.214 秒，lights 服务访问真实 AP PWM1 的 max_brightness/brightness，随后 PWRAP、`Preloader Start`（5320）、`RGU STA: 0`（5335）、`pl_power_off`。这是时间关联，尚不能证明 PWM 寄存器写本身就是根因；permissive AVC 不能解释成权限阻止。

当前背光驱动是 `z1a9_gpt/drivers/z1_pwm1_backlight/`，不是旧文档中的 PMIC ISINK。核对控制器共享寄存器、FIFO 数据、零值量化、面板 blank gate 与实际供电；不要用猜测改 pinmux 或放宽电流。

23:12 主机见到 `0e8d:0003` 下载模式，尚未再见新的 Linux 日志。已请用户拔电脑下载线、留 CH340、纯充电器供电后按电源键，等待板级恢复。此时本轮未写新 boot/system/HWC/APK。

### 电池、充电不能标成完成

充电器检测 ONLINE、PMIC CHR_EN 读回、450mA 编程值、真实流入电池的电流是不同量；只读回 ONLINE/EN 不能证明充电能力。固定 TEMP250 不是真实温度证据。OCV、BATSNS 和 UI 平滑存在历史偏差；持续低压 UI 修复也尚未在板运行。

本轮另发现喂充电看门狗的触发位用 `regmap_update_bits`：位读回已为 1 时，regmap 可省略实际写入，而原厂每轮强制写。故障注入已重现并修为 force-write，构建和审计进行中。此修复不证明它是亮度/音频硬复位根因。充电电流、CV 与保护门限不因此放宽。

## 热更新路径与验收

主机使用仓库 `scripts/z1deploy/z1push.sh`，一个 capture reader、一个 writer。请求脚本先 SHA 校验，再单次 dispatch；请求专属 receipt、远端 `###RC` 都须核对，失去执行回执不重放有副作用的命令。Gemini `/tmp` / scratch 的子串 marker 传输器不能直接当可靠执行成功证据。

23:06 第一条只读命令成功：boot_completed=1、shell uid2000、rootd running。随后恢复 echo 后下一条命令不被正常解析，现场可见 `^M`。本轮将终端 normalize 加入 `-inlcr -igncr icrnl`，默认在请求之间保留 echo-free 模式；7 个 PTY 回归通过，仍需重新开机后的真实串口连续请求验证。

减少 system 刷写按修改范围执行：

- Settings：传几 KiB 的补丁，在板从已知基底重建、全 SHA 校验、平台签名验过后原子替换；仅重启 Settings，不清用户数据。
- HWC：约 160KiB 库，active/pin 持久化与消费者重载；确认真实 mmap 和配对滑动 framestats。
- 内建 charger/电池：热传 `.ko` 无效，必须构建/校验/归档并只更新约 6MiB boot；system 不必跟着全刷。
- ramdisk 的 HWC、音频 HAL、两个音频模块会覆盖 system 对应件。任何持久部署都必须检查其启动源，不能仅替换 system 后宣称冷启有效。

最终验收须包含：声音页多次开关和返回、蓝牙页回归、普通/高音量模式属性与 mixer 读回、实听（用户）；同一供电/频率条件下旧/新 HWC 配对滑动帧时间；亮度多档与屏幕灭/唤醒；充电插拔 ONLINE/status/电压趋势/PMIC记录；boot_id/内核版本/模块实际来源。未实测的项保持未完成。

## 官方交叉资料

- [AOSP HWC2 接口契约](https://android.googlesource.com/platform/hardware/libhardware/+/refs/heads/pie-dev/include/hardware/hwcomposer2.h)：fence 所有权与生命周期；本机缺符号来自实际 ELF/设备库校验。
- [Android NDK C++ runtime 文档](https://developer.android.com/ndk/guides/cpp-support)：NDK 与系统 C++ runtime 的区别，不能仅以链接成功判兼容。
- [Linux runtime PM 文档](https://www.kernel.org/doc/html/latest/power/runtime_pm.html)：power/control=on/auto 的诊断含义；不证明本机复位根因。

后续记录应在本文件追加实际部署时间、版本/SHA、请求 receipt 与回归结果，避免把候选和已运行版本再次混淆。

## 23:22 续记：恢复启动、最新候选与新增症状

- 用户进一步明确：**关机后接充电器再按电源键可以开机，纯电池直接按键不行**。这是独立的早期启动问题；正在按用户给出的 FuQuan233 GitHub 仓库对照 RTC/PMIC poweroff、Preloader boot reason。不能把它标成已由 Linux input 修复，也不能不经测量就断言电池损坏。
- 约 23:17 再次捕获启动：22:26 总日志 `6254` 行，`#175` 的离线充电在 `[0.548871] charging DISABLED (re` 打印中途直接复位回 PWRAP/Preloader。这增加了 probe 断充路径的现场证据，仍不是新补丁上板因果验收。
- 随后长按键进入正常 Android，多次 `#175` 启动反复；约 23:20 已到 bootanim，但串口请求在 heredoc 完成前超时，**没有 dispatch 根命令，也没有成功热装本轮 APK**。失去回执不能声称更新成功。
- 已完成候选 `out/r7_boot_hotfix_20261130/boot.img`，归档 `bridge_backups/products/products_r7_boot_hotfix_20261130/`。SHA256 `eee33a8babca3b24035cd42fe07c3d0a0be370d97370fd4c4415e43e7af2d268`，6,207,488 B，余 83,968 B。内核 `#178`、源提交 `4e88ac1a4`；新 zImage SHA `a349c3dde4685ec58d17f96982cbe7c96e0af08db2b5fec472b6ccbad0c3e952`。仅替换五个指定 ramdisk 文件与 zImage，base DTB 仅改 initrd-end 为 `0x842c62f9`。
- 独立解析检查 Android/MTK header、boot ID、zImage/FDT/gzip/newc、全部未修改记录原字节和修改项 metadata；三个 KO 的 vermagic 与 Module.symvers 导出闭包全部通过。候选的实际加载源也已核对。此 GO 限于候选构造，不包括开机/充电/亮度/音频的板测结论。
- 23:22 已启动 `tools/flash_with_retry.sh bootimg ... 3`，日志 `mainline_recon/flash_r7_boot_hotfix_20261130.log`，读回校验启用，等待用户接入下载线触发 BROM。未请求重刷 system。最终是否写入须查看该日志，不以“监听已启动”当“已刷成功”。
- Settings 小补丁 `out/settings_sound_fix_20261130/build_stored/Settings.soundfix.z1pt` 6,366 B，SHA `b871988baf4e47b0e952bed933f4778295e81395d4d4fbab47686bd54b3ecab4`；目标 APK SHA `a738dd209e3acbf929d8c4c34c2080c83afac3cc93849baf812b8641dbaf7af3`。基底、解出 DEX 和组合基底的完整校验门见 `scripts/z1deploy/speaker_settings/SOUND_PAGE_FIX_20261130.md`。
- 本轮已推送：Settings `97de56f`；HWC `bca19bc`；PWM1 255 范围 `9912687`；串口回执/终端规范化 `5b2d3e7`；debugfs 前移 `a4450fc`；boot-only 工具 `68b5eec`。内核充电三个提交 `2c0806239`、`112c481f0`、`4e88ac1a4`。详细充电限制见 `Z1_CHARGER_REGISTER_AUDIT_20261130.md`。

## 23:28 实际刷写与完整读回

第二次监听日志为 `mainline_recon/flash_r7_boot_hotfix_20261130_retry.log`。首次真正握手后 erase 返回 rc0/Formatted，但完整日志的失败判据使脚本先回滚；旧 boot 写入与读回均通过。第二次尝试已正确擦除并写入新 boot。主线程停止重复流程时读回尚在进行，随后单独执行只读全分区 dump，避免再次擦写。

`mainline_recon/readback_r7_boot_hotfix_20261130.log` 记录 rc0，读回 6,291,456 B；前 6,207,488 B 与新 boot **逐字节一致**（SHA `eee33a8b…`），完整分区 SHA `16ca9ec15451d35d7a2ef744b195bef04c4f4027a8d07184deea7e7971238e2d`。完整读回、日志及 `BOARD_FLASH_VERIFICATION.json` 已同步归档。**system 未刷写。** 此时状态为 `FLASH_READBACK_VERIFIED_BOOT_PENDING`，已通知用户拔电脑下载线，保留 UART 和普通充电器后启动。

原 capture 达到 3600 秒前已交接为新进程，后续唯一 UART capture 为 `mainline_recon/z1_boot_mainline_20261130_232635.log`（7200 秒）。后续设备版本以该日志的 Linux version 为准。

## 23:34 最终现场：新版本仍复位，用户宿舍停电

实际已启动 `#178 SMP Mon Nov 30 23:17:45`（新日志661行）。这是新 boot 已运行的证据，但不是全部问题验收。

- 初始 CHR_CON0=0x0001、online=0，所以本次是未检测外部输入的启动；正常走 disable 分支，不应拿它检验在线 LK handoff 是否保充。
- 本次 seed77%，OCV4046mV、BATSNS3476mV；151.95秒时串口 root 读到3416000uV、capacity76、USB online0/status Discharging。单次端压不是4轮连续后台低压均值，不能直接声称新收敛逻辑失效；但76%不能视为已校准的剩余可用电量。BATSNS/ADC8校准与真实带载能力均仍需验证。
- 28秒已看到 `/d/wakeup_sources` 可读、sw_sync权限666；34秒16个音频模块零失败装载。stage记录已从ramdisk更新两音频模块至新SHA。root实读PWM max_brightness=255、brightness102，以及/vendor HWC文件 SHA e72f…、composer service running。尚无实际亮度滑动、HWC maps/配对FPS或音量页成功打开的验收。
- 旧 uppercase/普通heredoc协议在真实板上的casefold/输入异常仍会失败；新增 `scripts/z1deploy/z1_uart_hex.py`（`2159c39`）用小写hex、逐块SHA、整行nonce和单次dispatch，已真实执行shell及root请求。root预检的APK是预期a9f8…基底，unzip和旧z1_b32可用且SHA吻合。
- 随后的6366B补丁上传在请求完成前失去回执。**没有开始APK安装，Settings仍旧版a9f8…；音量页修复仅主机验证，不得写成已在板修好。** 已停止且不重放失去回执的请求。
- 本次最后连续内核输出为 `[180.346106] soft_limit_in_bytes ...`，紧接PWRAP/Preloader，再见RGU STA0与Unknown boot/pl_power_off。没有正常Android关机、kernel panic或已完成boot_completed证据。该重启发生在正常系统服务/无线启动期；不能仍只认定解锁音频根因，也不能只凭端压断定电池损坏。
- 用户随后明确宿舍停电、无法接充电器。已停止所有刷写和负载测试，确认无mtk写进程或UART命令writer残留；仅保留被动capture。不要催反复纯电池开机。电源恢复后的优先项是供电受控A/B与电量校准/采样，再部署小APK补丁、验证页面与性能；无需重刷system。

交接结论：boot写入/读回以及新版本运行已证；若干源码缺陷已修并推送；**自发复位、纯电池冷按键启动、电池/充电校准和稳定性、音量页板验与滑动流畅度仍未完成。** 此处不把供电、驱动或硬件中的任意一项当作已证明的最终根因。
