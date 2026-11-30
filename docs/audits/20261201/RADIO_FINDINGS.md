> 证据目录说明：本报告引用的本地 `*_refs/`、探针及日志相对路径，均位于工作区 `mainline_recon/fuquan_audit_20261130/`；这些原始材料未全部随公共 Git 仓库发布。

# Z1 无线供电 / WMT 蓝牙专项审计（2026-12-01）

范围：只读核对 R7 无线模块、生产源码、既有板日志及固定版本 FuQuan 源码。没有修改生产源码、访问设备串口、刷写镜像或更改 NVRAM。结论区分已发生的告警、可离线重现的缺陷和仍待板验的后果；不将无线供电问题直接宣称为整机复位根因。

## 1. 实际产物与源码对应

- 系统基线：`/media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive/r7-comprehensive-20261129/system.img`。本轮用只读 `debugfs cat` 提取 `/lib/modules/z1-radio/mtk_stp_wmt_soc.ko`，374688 B，SHA256 `d25d9af3d6af23ddbfc580f2edb49aa5147573f97adad8b02970f77b72ae8fad`。与 `out/r7_comprehensive_20261129/modules/`、`products_bt_wmt_mmc_fix_20261129/wireless/` 同名件逐字节一致。
- 启动脚本 `out/r7_comprehensive_20261129/userspace/z1_linux7_radio_init.sh:6` 指定 `/system/lib/modules/z1-radio`；boot #178 的 `manifest.json:12–65` 只更新 HWC、stage、两件音频模块及 PWM1，没有替换 WMT 模块。以上证明当前发布组合仍含本次审计的实现；没有新增板上 `/proc` 哈希取证。
- 生产源码根（下文简称 **S**）：`bridge_backups/products/products_bt_wmt_mmc_fix_20261129/wireless/source/conn_soc/`。不能用 `fork_linux` 中更早的 generic connectivity 桩代码代替它。
- `z1a9_gpt/wifi/conn_soc_psm/build_combined.sh:6–29` 固定原始 archive SHA256 `c13efc3fa76127c49c8db0335794256e99ec6a93f0bf8a3d62e7f7f5934813af`，应用 wakeup/EMI、PSM、BTIF、writev 与 operation lifetime 补丁；31–45 行严格构建并检查 vermagic/依赖。既有产品的 `wireless/WMT_REPORT.md` 记录两次字节一致重编。
- 同一 system 镜像 `/etc/firmware/WMT_SOC.cfg` 为80 B，SHA256 `cea0a94b8a88e9c24e6835446ebc3106d7b100c3709ea98e8bb7368689c8a2b5`，第6行 **`co_clock_flag=1`**。不是凭旧工作副本猜测配置。

## 2. R1：上下电丢失 co-clock 模式，关掉本消费者未启用的 VCN28（P1，确定缺陷且有现场告警）

完整调用链：

1. `S/core/wmt_lib.c:263,325–329` 读取 WMT 配置，将 `co_clock_flag & 0x0f` 传给平台初始化。
2. `S/mt6572/wmt_plat_alps.c:305–322` 保存 `gCoClockFlag`，`442–458` 的 FUNC_ON 将该值传入 `mtk_wcn_consys_hw_pwr_on()`。
3. `S/mt6572/mtk_wcn_consys_hw.c:254–275`：co-clock 非零时只设 VCN28 软件控制，不对其 `regulator_enable()`；只有非 co-clock 分支取得该引用。
4. 同文件 `398–405` 的 `mtk_wcn_consys_hw_pwr_off()` 却固定调用 **`mtk_wcn_consys_hw_reg_ctrl(0, 0)`**。因此 `328–341` 无条件进入非 co-clock 关闭分支，对 VCN28 调用 `regulator_disable()`。

真实模块反汇编也验证此调用第二参数为0（`radio_refs/actual_module_poweroff.disasm.txt`：`mov r1,#0; mov r0,r1; bl ...reg_ctrl`）。从当前生产文件原样抽取 reg_ctrl/pwr_on/pwr_off，在计数型 regulator stub 上得到：

```text
co_clock=1: on_rc=0 off_rc=0 vcn28_enable=0 disable=1 underflow=1
co_clock=0: on_rc=0 off_rc=0 vcn28_enable=1 disable=1 underflow=0
```

现场 `mainline_recon/z1_boot_mainline_20261130_134743.log` 按 LF 编号1963行是 BT_close，1965–1966行是 `unbalanced disables for vcn28`，1978–1979行栈是 `regulator_disable -> mtk_wcn_consys_hw_reg_ctrl -> mtk_wcn_consys_hw_pwr_off`，1991行记录关 VCN28 失败。22:26日志3540–3541、3667–3668也再次记录该告警。由生产路径、真实镜像配置、模块反汇编、离线实验和现场栈相互支持，已能把原先“可能重复 off”的泛化描述收窄到**模式丢失造成的不配对关闭**。

修复方向：保持实际成功上电所用模式并对每个 rail 的成功 enable 建立所有权/回滚记录；pwr_off 按相同模式释放实际取得的引用。还需协调 `vcn28_ctrl:535–552` 的 FM/GPS 使用者，不能简单加一个跨使用者布尔量就吞掉合法嵌套引用。保留 regulator 告警，不能仅隐藏它。

边界：内核 regulator 层对零计数关闭会拒绝操作；该 WARN 本身不是“VCN28真的断掉”或“VSYS被拉塌”的证据，也不是用户黑屏复位的因果证明。

## 3. R2：probe 忽略必需资源失败，错误指针随后进入 regulator API（P1，错误路径确定缺陷）

`S/mt6572/mtk_wcn_consys_hw.c:150–168` 获取 VCN18/VCN28/VCN33_BT/VCN33_WIFI；`IS_ERR()` 后只记录错误，不返回、不清指针、不 defer，185行最终返回0。后续240行直接 `regulator_set_mode(reg_VCN18, ...)`，243行等使用 `if (reg_VCN18)` 只能排除 NULL，不能排除 ERR_PTR。

这不是 API 会替调用者处理的情形：实际 `fork_linux/drivers/regulator/core.c:3194–3196,3306–3308,5014–5016` 在 enable/disable/set_mode 入口直接取 `regulator->rdev`。因此例如获取返回 `ERR_PTR(-EPROBE_DEFER)` 后仍成功绑定，后续无线 on/off 就可解引用错误地址。当前已有正常获取并启动日志，所以这是**可触发的供应者延迟/失败路径缺陷**，不是声称当前每次开机都发生 Oops。

Pwrap资源同文件126–141的缺 phandle、未找到供应 platform_device 或无 regmap 路径也落入空标签后继续；后续263/267等直接使用 `pmic_regmap`。另外 `my_pdev` 和 runtime PM 在资源验证前已发布/启用，失败回滚也需要清理。pinctrl 在本板可选这一点是已有设计，不应将所有 pinctrl 缺失都改成必需失败。

修复方向：必需 regulator 失败使用原错误码退出（含 deferred probe）；Pwrap供应者未就绪正确 defer，缺必需属性返回EINVAL；在资源完整后发布全局状态并启用 runtime PM，失败时有对称清理。用 mocked probe 注入每种失败，确保不再发布成功状态、无错误指针 API 调用。

## 4. R3：电源/时钟失败被吞并，WMT 软件状态先改变且失败不回滚（P1，离线重现）

`S/mt6572/mtk_wcn_consys_hw.c:245–288` 的 set_voltage/regulator enable/reset/runtime-PM/clock 操作大多只记日志或完全忽略结果，355行总返回0。`mtk_wcn_consys_power_on():193–209` 是 void 包装，`pm_runtime_get_sync()` 错误不能向上传递；它还将任何非零值当失败打印，尽管 runtime-PM 正返回也可表示成功状态。

当前生产函数抽取实测：

```text
VCN18 enable failure: on_rc=0 vcn18_refs=0 vcn28_refs=1 subsequent_power_on=1
clock/reset failure: on_rc=0 reset_attempts=1 clock_attempts=1
```

即首条必要供电失败，代码仍继续其它供电/开域操作并宣称成功；失败退出没有按已完成步骤回滚。

上层 `S/core/wmt_ctrl.c:345–369` 用 test_and_clear/test_and_set **先**改 WMT_STAT_PWR 再调用平台。若平台终于正确返回失败，此处仍不会恢复原状态，下一次可能被“already on/off”直接跳过；`wmt_core.c:995–1006` 也无论关电成败强制写 POWER_OFF。故只修一个底层返回值还不完整，应一起设计“requested / acquired resources / completed transition”状态和失败重试。

`wmt_core.c:920–927` 的硬件上电重试条件还与后面的 STP初始化重试相反：前者 `if (0 == retry--)`，后者943行 `if (0 < retry--)`。现有底层多吞错误使其常不触发，需修复错误传播时一并校验 retry 初值/次数，不把遗留重试代码当可靠兜底。

边界：这能造成无线失败、卡在握手/重复恢复或内核错误；尚无本轮电源异常时的真实 return-code轨迹证明它触发了180s整机复位。

## 5. FuQuan 参考应按 MT6572 分支读

固定参考为 [platform.c @ 990c5fc](https://github.com/FuQuan233/android_kernel_aic_a1260/blob/990c5fc2207f0c787fdff75d38ef3c1003768fd9/drivers/misc/mediatek/mt6580-connectivity/platform.c)。本地快照 `integration_refs/kernel/drivers/misc/mediatek/mt6580-connectivity/platform.c`，有 MT6572 compatible（751行），不是仅因目录名就排除。

- 602–622行 MT6572资源获取会正确 defer、管理供应设备引用；666–671行 regulator错误直接退出。
- 380–394行统一 mutex 串行化平台开关并记录 `last_error`。
- **MT6572实际 rail路径**是287–329的 `mt6572_paldo_ctrl()`：成功写寄存器后才更新状态，318行幂等；332–345、362–366通过该函数关闭 MT6572rails。82–90的 `switch_ldo()` 主要供其它SoC分支，不应把它误写成 MT6572当前实际调用。
- 参考驱动对 MT6572采用直接PMIC寄存器与不同DT接口，当前工程使用 regulator/SCPSYS路径；不能整体复制，否则可能引入框架计数与直接写寄存器两种所有权冲突。应吸收其状态/错误传播设计，再对本板当前PMIC、共享rails和驱动所有权做窄补丁。

## 6. 已有 PSM / 超时修复本轮没有被否定

重新执行 `python3 z1a9_gpt/wifi/conn_soc_psm/test_defer_psm.py bridge_backups/products/products_bt_wmt_mmc_fix_20261129/wireless/source`，exit0：

- 实际 C 的 operation refs/pending，成功、超时、中断、reset、enqueue失败、async、policy、wake失败通过；
- PSM TX/短TX/RX/短RX/不匹配/BTIF故障通过；
- 嵌套上电、独立启动、reset和no-PSM策略检查通过。

现源码仍包含 `wmt_refs`、`gPsPendingOps`、reset cancellation优先级和未知物理睡眠态保护。发现底层供电问题不意味着这些已修复机制应撤销。测试不模拟所有真实regulator/clock失败，也不等于BT/Wi-Fi/GPS/FM同时运行、热开关或休眠已通过。

## 7. 证据文件与后续验收

`radio_refs/` 包含生产函数抽取的 `radio_power_probe.c`、运行结果、来源SHA、镜像WMT模块/配置提取、实际模块poweroff反汇编、既有PSM回归结果。归档 `bridge_backups/products/products_radio_power_audit_20261201_005658/`，带SHA256SUMS。探针断言的是**缺陷能重现**，不是修复通过；没有将模拟器当硬件供电测量。

后续窄修复的门槛：

1. probe对每一个 regulator/Pwrap/clock/reset依赖失败返回正确错误；不得对ERR_PTR调用API。
2. co-clock0/1分别测试成功on/off、重复调用、每阶段故障与rollback；VCN28实际引用归属与FM/GPS并发正确。
3. WMT_STAT_PWR/核心eDrvStatus在失败后可重试且不伪称成功；保留已有PSM lifetime回归。
4. 基于当前Module.symvers重编无线相关模块，严格modpost/vermagic/依赖闭包并归档；不必为了几个模块重刷900MiB system。
5. 供电可控时先单BT开关，再BT/Wi-Fi/相关FM/GPS组合；捕获regulator状态/实际返回码、无unbalanced disable、功能恢复与boot_id。避免在不稳定电源上做高负载共存实验。突然复位仍需同步PMIC/供电/串口证据定位。
