# Z1 primary HAL 路由候选（2026-12-01，待上板）

本轮只处理 `scripts/r5g_audio/audio_primary_z1_poc.c` 的路由缺陷与对应测试。没有连接设备、热更新、刷写或改变内核/Settings/音频策略。不能据此声称解锁复位、物理耳机检测、声压或失真已经修复。

## 成品与证据

- 汇总归档：`bridge_backups/products/products_audio_route_candidate_20261201_014119/`。
- 候选：`audio.primary.mt6572.so`，13,776 bytes，SHA256 `0a2c5eaf2d39763f63ab46fc37624ff95c0a31b84986a2bc0c5996e8b428a338`。
- 源码 SHA256：`cf0d476a616f84aa164e44499a76e5f13a5c13f500b1d076f9b14639400c0463`。
- 正式 `build_r5g.sh` 与独立测试构建的候选逐字节相同；tracked `libaudio.primary.z1.so`、`poc_r5g.o` 同步更新。正式构建立即另存 `products_audio_loudness_20261201_014100_3gzeTy/`。
- 改前源码/二进制/测试备份：`bridge_backups/audio_route_pre_20261201_012955/`。
- 汇总目录含生产源码、头文件、测试、可部署库、ELF 检查、红绿对比、运行日志、`audio-route.patch` 与 `SHA256SUMS`。

## 修复行为

| Android 请求 | Speaker Switch / Speaker Route | Headphone Switch | Earpiece Route | 增益 |
|---|---|---|---|---|
| Speaker | 1 / 1 | 0 | 0 | 普通或高音量 |
| Wired headset / headphone | 0 / 0 | 1 | 0 | 无外放增强 |
| Earpiece | 0 / 0 | 0 | 1 | 无外放增强 |
| 显式组合 | 按 Speaker 位 | 按 wired 位 | 按 Earpiece 位 | 只要非独占 Speaker 就无外放增强 |
| NONE / DEFAULT | 1 / 1 | 0 | 0 | 普通模式默认外放 |
| 未实现设备位（如 A2DP） | 尝试全部关闭 | 尝试关闭 | 尝试关闭 | 返回 ENOTSUP，不暗转外放 |

核对 `fork_linux/sound/soc/mediatek/mt6572/mt6572-mt6323.c` 和 `sound/soc/codecs/mt6323.c`：Z1 外放从 `HP Driver → Speaker Route → Speaker` 取信号，GPIO140 归 Speaker endpoint 控制。Headphone Switch 是独立插孔端点。选择 Speaker 时关闭 Headphone endpoint 不会移除外放所需的 HP Driver 路径。

切换先关闭 Speaker endpoint，再清高增益、数字静音、切换目标 route，最后打开 Speaker endpoint。保留现有 codec 普通 `0x5514`、高音量 `0x7714`、耳机 `0x2214` 选择机制及高音量 PCM 限峰，不改变 codec 寄存器实现。听筒 route 的软件状态可验证，不等于板上存在可听的独立听筒。

HAL 在每个 audio device 实例内只允许一个活跃 primary 输出拥有 mixer。另一输出返回 EBUSY，其 standby 不改变拥有者的通路；正常捕获路径保持不变。独立审查补出的失败占用问题也已处理：PCM、mixer 和待清理状态全部释放后立即归还所有权，另一流可以接管；未清理完的 gain 状态仍保留所有权，防止不同流交错修改 mixer。

第一次起播或 Android 请求变更时配置路由；同一活跃请求的后续 PCM block、单独高音量属性变化不反复写 endpoint。更新的外部 headphone/speaker 状态可以抑制外放增强。standby 不写任何 endpoint，也不恢复旧外放 gain/boost。数字音量只在读值仍等于 HAL 最后写值时恢复本次接管前的值；后来改过的值保留。待机后再次起播重新接管并应用当前 Android 请求，即使 devices 数值没变。

失败时逐个尝试关闭所有输出端点和增强，停止 PCM，向框架报告错误。清理失败保留待重试状态，禁止继续提交 PCM；后续成功后可恢复。没有“把旧 Speaker=1/Boost=1 快照回写”的失败回滚。如果 mixer/硬件本身持续拒绝写入，无法保证每个物理开关都成功关闭；PCM 关闭与错误报告仍执行。

## 离线验收

- `tests/run_tests.sh`：22/22 组 PASS，含已有播放/录音/mute/恢复/PCM 全范围测试，以及路由矩阵、外部事件与待机、并发所有权与失败流接管。策略静态测试使用工作区已有修复，本轮未修改 `test_capability_policy.py`。
- 故障注入覆盖全部 7 个必需控制缺失、4 类读取失败、完整高音量切换的每一次部分写失败、外放关闭连续失败、boost 清理持续失败与恢复；失败期间无 PCM 提交。
- 原审计三场景的断言未改：exclusive Earpiece、exclusive Wired、外部 headphone 更新后 standby。只给 mock 补上新实现需要的 Speaker Route 控制。原 HAL 共 5 条断言失败；候选三个场景全部通过。记录在 `audit-red-green/run.log`。
- 独立审查另外构造 `owner-failed-open`：首轮实现失败、修复后同一 harness 通过；最终源码再次通过该冻结 harness。记录见 `owner-crossreview/`。NONE/DEFAULT 的 routing callback 与 write 均保持普通增益，测试在 callback 返回后、写入 PCM 前立即断言。
- 真实 Android 9 linker/libc/libtinyalsa 加载候选，在三个实际加载路径的 ARM QEMU 中全部通过 `test_deployed_hal.c`。宿主 PID 大于 65535 时 bionic 不能运行，使用独立 PID namespace 后通过；这不是实机播放测试。

复跑（工作区根目录）：

```sh
bash z1a9_gpt/scripts/r5g_audio/tests/run_tests.sh \
  --link-libs "$PWD/bridge_backups/products/products_audio_route_linklibs_20261201_013350"
unshare --user --map-root-user --pid --fork \
  bash z1a9_gpt/scripts/r5g_audio/tests/run_deployed_arm_qemu.sh \
  /media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive/r7-comprehensive-20261129/system.img \
  "$PWD/bridge_backups/products/products_audio_route_candidate_20261201_014119/audio.primary.mt6572.so"
```

第二条仅从旧 system 只读提取运行库，把新 HAL 放进临时 QEMU guest；无需构建或写入 900 MiB system。

## 明天上板边界与验收顺序

1. 核对新库实际加载路径和 SHA。#178 ramdisk 的 `z1stage_boot.sh` 每次启动覆盖三个 HAL 路径，因此只热换 system 文件不能保证冷启持久化。新 boot 应同步 ramdisk 内的 `z1_audio.primary.mt6572.so`；此项由总装候选负责，本轮没有修改 stage。
2. 先普通模式、低 Android 音量验证 Speaker、wired、earpiece 的 mixer/DAPM/GPIO140 状态；独占 wired/earpiece 时外放必须关闭。重复 route 切换、待机/恢复、先录后播与先播后录，观察日志及复位情况。
3. 确认 Settings 页修复已部署后再比较普通/高音量；需要寄存器与实际输出证据。源码保留原厂 PGA 数值不等于响度验收通过。
4. 物理 jack 检测链目前没有接通；本 HAL 依赖 Android 请求及软件 endpoint，不可声明插耳机自动保护通过。外部进程与 HAL 的 ALSA 多次 ioctl 不是原子事务；条件式增益释放也不解决 ABA 事件或任意并发 tinymix 写。正式检测接通后必须另测播放中插拔、待机插拔、开机前已插以及 framework 通知时序。

只保留这一份有确证修复和回归证据的 HAL 候选；原 HAL 备份作为回退，不额外生成没有依据的增益替代版本。
