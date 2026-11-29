# Z1 R7 综合修复打包交付说明（2026-11-29）

## 1. 基线与源码基准

- **基线 `boot.img`**：`bridge_backups/products/products_r7_charger_hwc_bt_cold_20261125_161743.OvsOMl3U/boot.img`
  - `sha256`: `55805c2445c1d1df397f705dd7e83ec3162983b10504262f7b318e48f65f4f80`（保留 `z1_charge_ui`、`hwcomposer.z1.so`、PWM1 背光、eMMC 25MHz、`mtk_sd.z1_disable_emmc_hsq=1`）
- **基线 `system.img`**：`/media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive/r7-cold-wmt-offline-20261125_165459-gW6GEUuj/system.img`
  - `sha256`: `770ac115fde76a29f3a6fc420fde6949bd1e7b439d178314a71fb87b804b3e39`
- **内核树 `fork_linux`**（分支 `main`，HEAD `4d00f1dc84f8808ac92e1f38cf5bf396ed03be0d`）：
  - `b68aa8744`：`power: fix Z1 restart SOC retention and OAM convergence`
  - `f615aecec`：`mmc: mtk-sd: reject failed MT6572 eMMC DMA completions`
  - `4d00f1dc8`：`ASoC: mt6323: align Z1 speaker PGA with stock 0x5514 and boost 0x7714`
- **配置/补丁仓 `z1a9_gpt`**（分支 `work/driver-recovery-20261110-215207`，打包时基准 `fca928b25d47246275d2821d2747a7b02ef1b63c`）：
  - `f452a57`：电池冷启/热重启 OAM 与 RTC-FG 回归测试及分析报告 `docs/Z1_BATTERY_FIX_20261129.md`
  - `edb833b`：CONNSYS WMT PSM/超时生命周期补丁、BT 特征页与 HIDL Close 兼容修复、`mtk-sd.c` 单测及报告 `docs/Z1_BT_WMT_MMC_FIX_20261129.md`
  - `fca928b`：音频响度 HAL/音量表/路由修复、Settings BT/Print/Sound/WifiDisplay 与 SystemUI `ShadowKeyDrawable` 空指针修复及报告 `docs/Z1_AUDIO_LOUDNESS_FIX_20261129.md`

## 2. 产物路径与校验值

受工作盘 `/dev/sdb3` 原先仅剩 `<1 GB` 可用空间限制（随后已将 `out/` 与 `bridge_backups/` 内 504 项不常读写的冷历史产物迁移至 `/media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive/ssd-cold-20261129/`，`bridge_backups_misc` `3.2G`、`bridge_backups_products` `23G`、`out` `22G`，释放 `/dev/sdb3` 至 `45G` 可用），镜像产物按历史大包约定分置如下（均不含软链接，各自目录内 `SHA256SUMS` 独立自洽）：

| 位置 | 用途 | 核心内容 |
|---|---|---|
| `/media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive/r7-comprehensive-20261129/` | **完整自包含刷机包** | `boot.img` + **`system.img`** + `rollback.boot.img` + `MT6572_Z1_CHARGE_BOOT_ONLY_scatter.txt` + `zImage` + `mt6572-z1-unified.dtb` + `modules/` + `userspace/` + `manifest.json` + `e2fsck.log` + `SHA256SUMS` + `PACKAGE_NOTE.md` |
| `/home/lxj/claude/6572/out/r7_comprehensive_20261129/` | 工作区 `boot.img` 与校验清单目录 | 同上（不含 900 MiB `system.img`，避免写满 `/dev/sdb3`） |
| `/home/lxj/claude/6572/bridge_backups/products/products_r7_comprehensive_20261129/` | 产物归档备份 | 与工作区 `out/r7_comprehensive_20261129/` 完全一致的离线归档 |

关键产物校验值：

- `boot.img`：`6,207,488` bytes（上限 `6,291,456` bytes，余量 `83,968` bytes）
  - `sha256`: `0de8a97ebbd15d7dab2e25418863cb6398b38cbdd3f9d81294274b040f78847d`
  - 内核 `zImage`：`4,321,792` bytes，vermagic `7.0.0-rc7-z1+ SMP mod_unload ARMv7 p2v8`，`sha256`: `d277eb9bc9eea334b3cbd0320aec45d776cbc11802d3743f1c8c3c7f45c6e494`
  - `mt6572-z1-unified.dtb`：`21,124` bytes，`sha256`: `11fb998ac747e689f59263d5806ffecded86836036f76374801537d52aa1fd6d`
  - ramdisk：`1,860,116` bytes，`linux,initrd-end = 0x842c6014`（`= 0x84100000 + 1859604`），已同步 `z1_snd-soc-mt6323.ko`、`z1_mt6572-afe-pcm.ko`、`z1_audio.primary.mt6572.so`、`z1_libbt-vendor.so`
- `system.img`：`943,718,400` bytes，`e2fsck -fn` 通过（`rc=0`，`2728/57600` 文件）
  - `sha256`: `6033cd5419d2d5ebd038118b7b6067f8889b3ba508efdfd1e16abf53e8ae5d22`
  - 共替换并经 `debugfs` 权限/属主（`0/0`）/SELinux 上下文及内容回读验证 27 项文件：
    - `/priv-app/Settings/Settings.apk`（`46,756,812 B`，`sha256=b747d81adc45ec4b88b925bf79ab269723e3888454e3e94d50c89f15f85a9c10`，回读后复验 `zipalign -c 4` + `apksigner verify` 证书 `c8a2e9bc...`）
    - `/priv-app/SystemUI/SystemUI.apk`（`17,573,131 B`，`sha256=159161428764707fa3f268737c77cd81bf73be3bfb2209f070ba44fb53a36b93`，同上复验）
    - 音频 HAL / 脚本 / 策略 XML：`audio.primary.{mt6572,default}.so` & `libaudio.primary.default.so`（`13,628 B`，`3fc2d96e...`）、`z1_audio_route.sh`（`0755`）、`default_volume_tables.xml` & `audio_policy_volumes.xml`（`u:object_r:vendor_configs_file:s0`）
    - 蓝牙用户态与初始化门控：`vendor/lib/libbt-vendor.so`（`4cfb5e0a...`）、`/lib/libbluetooth.so`（`9f77a003...`）、`vendor/lib/hw/android.hardware.bluetooth@1.0-impl.so`（`b423399c...`）、`/bin/z1_linux7_radio_init.sh`（`ddca3668...`）
    - 11 个音频 `.ko`（`/lib/modules/*.ko`，均 strip 并校验 `vermagic=7.0.0-rc7-z1+ SMP mod_unload ARMv7 p2v8`）与 4 个无线 `.ko`（`/lib/modules/z1-radio/*.ko`，严格依赖及 SHA 与门控匹配）

## 3. 安全刷写与回滚命令（须人工在主板直连 USB 口按开机时机操作）

> 注意：不要接在 USB Hub 上；先运行刷写脚本等待 preloader/BROM 窗口，再按设备开机键；刷完拔掉下载线再正常开机（保留 C3 桥串口线）。

```bash
cd /home/lxj/claude/6572

# 1) 刷写 bootimg（内置自动重试 + 失败自动回滚到 rollback.boot.img）
tools/flash_with_retry.sh bootimg \
  /home/lxj/claude/6572/out/r7_comprehensive_20261129/boot.img \
  /home/lxj/claude/6572/out/r7_comprehensive_20261129/rollback.boot.img \
  8

# 2) 分块校验刷写 android (system.img)
tools/z1_flash_chunked.sh android \
  /media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive/r7-comprehensive-20261129/system.img
```

**回滚命令**（仅 `bootimg` 回滚，如连同 `system.img` 一起回滚则分别回刷基线镜像）：

```bash
cd /home/lxj/claude/6572
tools/flash_with_retry.sh bootimg \
  /home/lxj/claude/6572/out/r7_comprehensive_20261129/rollback.boot.img \
  /home/lxj/claude/6572/1/boot.img \
  8

tools/z1_flash_chunked.sh android \
  /media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive/r7-cold-wmt-offline-20261125_165459-gW6GEUuj/system.img
```

## 4. 离线已验证范围与实机待验证清单

**本机/仿真已验证**：
- `fork_linux` ARMv7 全量 `zImage dtbs modules` 零错误编过，`boot.img` 与基线 DTB 经 `dtc` diff 确认仅新增预期电源/battery/charger/rtc-fg/OPP 与 `initrd-end` 差异，PWM1 背光与 eMMC 25MHz/HSQ 关闭配置完整保留；
- 用户态与主机构建/仿真测试全部复跑通过：`libbt-vendor` 宿主机 `run_host.sh` 11/11 用例普通模式与 `ASAN` 均 `failed=0`；`scripts/r5g_audio/tests/run_tests.sh`（含 `hal_contract_test` 与 ARM QEMU `test_deployed_hal`）全部 PASS；与本次修复相关的重点 `pytest` 回归（`test_mt6323_capture_clock.py` 6/6、`test_z1_battery_*`、`test_z1_charger_faults.py`、`test_z1_rtc_fg.py`、`test_capability_policy.py` 5/5、`test_z1_audio_loudness_policy.py`、`test_z1_audio_speaker_gain.py`、`test_z1_bt_features_binary.py`、`test_z1_mtk_sd_dma.py`、`test_radio_sha_gate.py`、`wifi/conn_soc_psm/*` 与 `test_z1_stpbt_writev.py`）运行 `30 passed, 4 skipped`（跳过均因冷历史包已迁走或不在本地）；`tests` / `wifi/conn_soc_psm` / `scripts/tests` / `scripts/r5g_audio/tests` 4 目录全扫运行 `260 passed, 6 skipped, 1 failed`（唯一失败 `test_z1_adaptation_system.py::test_production_policy_real_roundtrip` 系 11 月中旬 `bf2b849` 加入录音策略与旧校验脚本 `"playback only"` 断言之间的历史遗留冲突）。
- 最终 `system.img` 全部 27 项路径、模式、属主、SELinux label、`e2fsck -fn` 与 `Settings.apk` / `SystemUI.apk` 解包复签校验全部通过。

**仍须上板实机验证项（本机未接入目标硬件，切勿当作已完成）**：
1. 扬声器响度对比原厂：普通模式与高音量模式实听声压级（SPL）、热机持续播放是否过热/破音/触发 PMIC 保护、耳机插拔 ACCDET 交接。
2. 电池与充放电：`z1_charge_ui` 离线充电显示、冷启大电流跌压下 `boot-ocv`、热重启保留 `rtc_soc`、拔插充电器瞬间 `z1_charger` 无 `-ENODEV`/掉电跳变、4.2V 满充截止、`OUT_WAKEUP_PCHR` ADC8 实测校准。
3. 设置与系统稳定性：连续点按 设置 -> 已连接设备 / 蓝牙偏好 / 连接详情 / 文件传输 / 打印 / 投屏 与 SystemUI 导航/通知交互，确认零 ANR/Crash。
4. 蓝牙 / WMT / eMMC 并发压测：冷启动开启蓝牙配对与传输、并发 Wi-Fi/BT 共存开关机、`pm_suspend`/唤醒后 WMT PSM 恢复及长时读写 eMMC DMA 错误恢复稳定性。
