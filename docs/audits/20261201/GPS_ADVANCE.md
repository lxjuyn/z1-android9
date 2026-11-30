> 最终记录：包含 regular 文件类型闸修订和 7 项相关测试；证据目录位于工作区 `mainline_recon/fuquan_audit_20261130/`。

# GPS 支线推进与交接 — 2026-12-01

状态：**离线工具和回归已完成；真实 HAL 初始化阻塞根因、实机定位未完成。**

本轮没有使用串口、启动板上服务、刷写 boot/system，或生成新的 900 MiB
system.img。用户当前没有可靠外部供电；GNSS 的 init rc / VINTF 门禁保持不变。

## 本轮接手时的状态与证据

主工程 `z1a9_gpt` 的 GPS 相关未提交改动原有四个文件：

- `scripts/btgps/gps/abi_adapter/build_offline_candidate.py`
- `scripts/btgps/gps/test_gps_scripts.py`
- `scripts/btgps/gps/z1_gps_prep.sh.patched`
- `scripts/ramdisk_v9/z1_gps_prep.sh`

这些内容先备份到
`bridge_backups/gps_advance_pre_20261201_010532/`，包括 GPS 源码副本和
`preexisting.patch`。没有丢弃既有改动，最后两个 prep 文件本轮没有改写。
两份 prep SHA256 都为
`bb06dc708ee73ff906dbc3fbd643d38d7b18fef6c0ac0904d29235837590ff34`。

对照侧树 `out/r7_gnss_md1_audit/source` 的
`67180cebb7d3377e71cf5fc42af20abda48c96b9`，主树已包含部分相同功能，但缺少
下述校验和门禁修复。文件差异不能证明这些未提交改动归属于哪个模型。

依据主树 `docs/Z1_GPS_OFFLINE_20261119.md`、侧树
`docs/R7_GNSS_MD1_20261123.md` 和现有源码：

1. 工厂 Android 4.4 GPS callback 表为 44 字节，UTC 回调在 0x20，线程创建
   在 0x24；Android 9 两者相反。现有 `gps_adapter.c` 已转换布局，并屏蔽尚未
   适配的厂商扩展。此次没有改变这个生产适配器。
2. 既有测试只有模拟 callback 顺序和原厂 ELF 加载，未调用真实原厂 init。
3. 历史 watchdog 位于 `IGnss::setCallback`。联网取回 AOSP
   `android-9.0.0_r61/gnss/1.0/default/Gnss.cpp`，第 424 行确认
   setCallback 同步调用 legacy init。原文件已存本轮产物目录；仅靠这一点仍
   不能判断阻塞来自 Binder 回调、mnld/socket、还是内核 I/O。
4. wrapper 没有互斥锁，不能凭空归因为“wrapper 持锁回调自锁”。本轮没有
   引入线程超时后直接返回的包装，那会留下仍在运行的 vendor worker 及状态。

源码出处：[AOSP Pie Gnss.cpp](https://android.googlesource.com/platform/hardware/interfaces/+/android-9.0.0_r61/gnss/1.0/default/Gnss.cpp#424)。

## 已完成的具体工作

### 1. 独立进程初始化诊断工具

新增 `scripts/btgps/gps/abi_adapter/gps_init_probe.c`、`build_probe.sh` 和
`GPS_INIT_PROBE.md`，实际编译出 Android ARM PIE：

- 文件：`bridge_backups/products/products_gps_advance_20261201_010532/gps-init-probe`
- 大小：**16,332 字节**
- SHA256：`1dd14946cec23ebb3ffc3d9ccaaf20503b103038d9b9cc64342c41c152ae6d97`
- 小文件部署包：同目录 `hotdeploy/`（二进制、操作说明、SHA256SUMS）。

探针默认只 load，不调用 init。显式 `--stage init` 测初始化与清理；
`--stage start` 继续 standalone mode、start、短暂等待、stop、cleanup。
所有可能阻塞的阶段均在隔离子进程，父进程控制整个调用链总期限。标记覆盖
dlopen/open/interface/init/position_mode/start/hold/stop/cleanup/close。

超时采集子进程最多 64 个线程的 comm/wchan/syscall/kernel stack；采集本身
也在独立 helper，300 ms 截止并最多再等 100 ms 回收被杀 helper。随后杀掉
本探针进程组，最多等待 500 ms 回收；
仍处于不可中断 I/O 时明确报告 unreaped，绝不宣称已停止。SIGINT/SIGTERM
会收尾子进程。失败 init 不假定 cleanup 安全；不 dlclose 正被未知 vendor
线程使用的代码。回调是真实 pthread，日志不记录位置坐标或原始 NMEA。

这使下一次上板能把“init 没返回”定位到具体边界，而不用把同一次实验接入
system_server，且只需串口传约 16 KiB 文件，不刷 system。

### 2. 补齐侧树已有、主树缺失的 GPS 改动

从 `67180ce` 核对并带回以下功能及对应测试：

- `build_offline_candidate.py` 的 callback QEMU 校验实际使用本次选定的
  `base_system`，不再悄悄测试固定旧 R5 镜像。
- `prepare_init_rc.py` 去除已识别旧镜像里的自动 GPS prep action，接受
  R7 已门禁输入，遇到未知自动 prep 形式明确拒绝，保留 disabled/oneshot mnld。
- 修正独立 worktree 的 scripts/header/workspace 路径来源。
- service 第一次启动尚无 `init.svc.mnld` 属性不是立即失败；对应测试现在
  同时覆盖“ctl.start 被拒绝”和“请求被接收但服务并不存在”，两者都不能报 ready。
- 文档不再建议未经隔离验证就刷包并启用 GNSS，改为明确离线产物边界。

### 3. GPS 镜像回读补文件类型闸（独立审查后追加）

`debugfs_verify()` 原来只核对内容 hash、权限、属主和 SELinux xattr，缺少
`Type: regular` 检查。按照项目坑 10，debugfs 的 mode 参数覆盖整个 i_mode，
写成 `0644` 会清除普通文件类型位；内容读回和权限检查仍能通过。

本轮先备份当前 builder 和测试到
`bridge_backups/gps_filetype_pre_20261201_011820/`，再新增独立普通文件类型
检查。对应回归直接创建临时 **16 MiB ext4**，使用真实 mke2fs/debugfs 对同一
inode 依次设置 `0100644` 和 `0644`：两次 payload 逐字节一致、权限 0644、
属主 0/0、SELinux xattr 相同；前者通过，后者被 file type mismatch 拒绝。
临时镜像随测试删除，没有复制或改写 900 MiB system。

没有执行整包打包器。本轮对打包器的验证是分支和 init rc 转换回归，不能
替代未来实际出包后的 boot/system 内容回读和 e2fsck。

## 已完成测试及实证边界

选定 R7 system：
`/media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive/r7-comprehensive-20261129/system.img`，
943,718,400 字节，SHA256
`6033cd5419d2d5ebd038118b7b6067f8889b3ba508efdfd1e16abf53e8ae5d22`。
本轮重新读取校验 SHA，并只提取少量运行库用于 QEMU。

| 检查 | 结果 | 证明范围 |
|---|---|---|
| `test_probe_qemu.py` | **20/20 PASS** | Android ARM 新探针、真实 pthread 回调、7 个阻塞边界、错误返回、信号死亡、外部 SIGTERM、真实 R7 原厂 ELF load-only |
| `test_candidate_selection.py` + `test_prepare_init_rc.py` | **7/7 PASS，追加后 0.209 s** | 选定系统送入 ABI 测试、GPS 自动 prep 门禁转换、真实 ext4 文件类型反例 |
| `test_gps_scripts.py` | **24/24 PASS，131.219 s** | 两份 prep 及 GPS 加载/状态检查故障场景 |
| `test_init_rc_patch.py` | **11/11 PASS** | init rc 补丁契约 |
| `test_gps_binary_contract.py` | **11/11 PASS** | 原厂二进制及接口契约 |
| `run_arm_qemu.sh` | **PASS** | Android 9 callback 表转换到工厂布局 |
| `run_actual_hal_qemu.sh` | **PASS** | R7 真正 adapter 和工厂 HAL 依赖加载，不调用真实 init |
| `run_host.sh` | **PASS** | ARM glibc/QEMU callback 转换 |
| Android NDK 编译 | **PASS，Wall/Wextra/Werror** | probe 与现有 adapter 均编译成功 |
| GPS 范围 `git diff --check` | **PASS** | 无空白差错 |

新探针阻塞故障配置为 500 ms，两轮总退出实测约 0.55–0.62 s，测试同时确认
目标子进程 `/proc/<pid>` 不再存在。worker hang 场景采到至少两个线程。
初次 QEMU 运行暴露主机 PID >65535 不适配旧 bionic 的限制，测试已放入
PID namespace 并在同一 namespace 检查 /proc；不是修改生产库避开错误。

主要完整测试日志位于产物目录 `probe_qemu.log`、`callback_arm_android.log`、
`factory_elf_load.log`、`callback_arm_glibc.log`、`packager_regressions.log`。
`packager_inode_guard.log` 是追加文件类型闸后 7 项测试的终端结果记录；
旧 `packager_regressions.log` 保留追加前 6 项测试原始输出。
`existing_regressions.log` 是三项旧脚本已执行后从终端结果记录的摘要，不冒充
完整原始输出。另有 `manifest.json`、`test_results.json`、源文件快照、
`gps_scoped.diff`、`review_files.txt` 和 `SHA256SUMS`。

## 未完成项和限制

- **真实 init / start 是否返回未测；原始 watchdog 根因未修复。** 本探针的本地
  回调绕过 Binder，因此 init 成功只能缩小范围，不能直接放行 framework。
- UTC 和 wakelock 回调仅观察，不做 NTP/time injection 或真实持锁；设备必须
  保持唤醒进行短测试。若卡在 UTC 请求之后，要考虑这个实验差异。
- helper 的 /proc 访问可能被 DAC/SELinux 拒绝，会记录 errno；QEMU 的线程
  证据是模拟进程，不是板上内核栈。
- 原厂 init 可能通过 ctl.start 请求 init 启动 mnld。mnld 不是 probe 子进程，
  不会被 supervisor 清除。杀进程不保证释放已打开的 WMT/GPS 硬件资源；
  调用 setsid/setpgid 逃离进程组的 vendor 子进程也不在回收保证范围内。
  驱动、硬件和 daemon 状态应在实验后恢复。
- load 虽不调用 legacy init，也不显式启动 mnld，但仍执行 vendor 的
  open/get_interface/close，可能有副作用，不能标成绝对纯读操作。
- STP 流量、卫星、天线、NMEA、独立定位、framework 回调仍需板上验证；不把
  模块加载、daemon 存活或 exit 0 当成定位成功。
- 未修改 md1/CCCI、音频、充电、显示，未生成或刷写任何镜像。

## 下一代理直接继续

1. 供电恢复、主线程允许设备操作后，复用唯一 UART 抓包，传
   `hotdeploy/gps-init-probe` 到 `/data/local/tmp/z1stage/` 并用现有 z1push
   做 SHA 回读。先运行 `--stage load`，命令见 `GPS_INIT_PROBE.md`。
2. 保持 GNSS framework 注册关闭，检查没有其他 GPS client、transport 与
   mnld 契约可用后，再单独运行 `--stage init --timeout-ms 10000`。
3. 保存 phase 日志和超时线程栈；判断卡在同步回调、socket/daemon、还是
   kernel I/O，再对症改代码。init 通过后才测 start，不直接启用 HIDL 服务。
4. 定位协议和 framework 均验证后才讨论真实卫星验收与最终小文件合入。

主线程已审查 `review_files.txt` 的 **15 个本轮改动文件**，并将两份配套的已有
GPS prep/ramdisk prep 一起提交，共 **17 个文件**。提交
`b09d468027a229c5c919a63d8b67a3e506dd27c1` 已推送到
`work/driver-recovery-20261110-215207`，远端 HEAD 已核验一致。没有混入其他 dirty
源码；生产 `gps_adapter.c` 与本轮前逐字节一致。
