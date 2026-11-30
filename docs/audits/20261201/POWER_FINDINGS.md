> 证据目录说明：本报告引用的本地 `*_refs/`、探针及日志相对路径，均位于工作区 `mainline_recon/fuquan_audit_20261130/`；这些原始材料未全部随公共 Git 仓库发布。

# Z1 电池与充电源码独立审计

审计时间：2026-12-01；审计者：`audit_power`。本次仅只读源码/已有日志，并编译临时宿主机探针；没有改驱动、没有串口命令、没有刷写。

## 1. 基准和证据边界

- 本地内核：`4e88ac1a44be3539e34c480d93d9e91b8fa53f12`，文件指纹见同目录 `POWER_LOCAL_STATE.json`。板上本轮 #178 已包含 WDT 强制写、LK 充电保持、HV_EN 位修复以及低压 UI 修复；包含补丁不等于对应场景已经实机通过。
- FuQuan 内核固定版本：`990c5fc2207f0c787fdff75d38ef3c1003768fd9`。引用前缀为 <https://github.com/FuQuan233/android_kernel_aic_a1260/blob/990c5fc2207f0c787fdff75d38ef3c1003768fd9/>；完整本地副本和来源清单在 `power_refs/`。
- 主要参考文件：[mt6323-charger.c](https://github.com/FuQuan233/android_kernel_aic_a1260/blob/990c5fc2207f0c787fdff75d38ef3c1003768fd9/drivers/power/supply/mt6323-charger.c)、[mt6323-battery.h](https://github.com/FuQuan233/android_kernel_aic_a1260/blob/990c5fc2207f0c787fdff75d38ef3c1003768fd9/drivers/power/supply/mt6323-battery.h)。这些是另一套实现，板型/电池/限流参数仍须核对，不能视为无缺陷的现成替换件。
- #178 的 `mainline_recon/z1_boot_mainline_20261130_232635.log:863–869` 为 `online=0`、`CHR_CON0=0x0001`、OCV 4046 mV、BATSNS 3476 mV、UI seed 77%。因此这一轮不构成在线充电保持/WDT 周期的板测。
- RTC 年份、RTC 写保护、纯电池电源键由主审另查，本报告不覆盖这些文件的完整正确性。

## 2. 明确存在的缺陷和功能缺口

### PWR-01 / P1：温度读数是假值，充电温度分支也无法拒绝可读的过冷/过热值

**确定性源码缺陷；目前板上也使用这条路径。**

- 本地 `generic-adc-battery.c:397–410` 无论实际 NTC 电压、断路、短路，都返回 `TEMP=250`（25.0°C），不访问温度通道。
- `z1_charger.c:572–587` 把 0..500 内值归为 `Z1_TEMP_OK`，所有范围外值归为 `Z1_TEMP_UNCALIBRATED`。
- `z1_charger.c:671–697` 两类都继续到使能/喂狗；不存在“温度可读但确实过热/过冷 → 拒充”的状态。以后单独补 NTC 换算仍不能修好整个门禁：例如 60°C 会被标作“未标定”继续充电。
- 有一个正确分支：若 battery `TEMP` 查询真的返回错误，`NO_SENSOR` 会停止/不启动充电（672–682）。不能把它说成所有温度错误都放行。但固定 250 让实际 NTC 故障无法进入此分支。
- 宿主机临时探针直接抽取生产 `z1_charger_temp_check()` 编译运行：`-100 → 2`、`250 → 0`、`600 → 2`、`1337000 → 2`，0 和 2 均放行；查询错误 `-EIO → 1` 才拒充。编译与运行成功。
- FuQuan `mt6323-charger.c:293–320` 读取 NTC、拒绝端点异常、换算后检查冷热；不是依赖一个看起来合理的常量。

**修复方向**：先核实 NTC 接线/ADC 通道和分压网络，独立完成单位转换；把“未标定”“读取失败”“过冷”“过热”明确分开。对外暴露真实温度或错误，不伪造 25°C。保护边界须板测，不能把参考的 5..40°C 直接当作当前电池规格。

### PWR-02 / P1：没有充满判定、充电终止/再充电和充电时限状态机

**确定性缺失；不能由此宣称已经发生过充。**

- `z1_charger.c:645–715` 的常规策略只有在线检测、温度接口与使能/心跳，没有 ISENSE 电流衰减判定、充满状态或充电计时。
- `z1_charger.c:729–740` 永远只给 `DISCHARGING / CHARGING / NOT_CHARGING`，无法返回 `FULL`。
- `generic-adc-battery.c:457–466` 在 Z1 OAM 模式直接转发 USB 的 STATUS，故电池 STATUS 同样不会变为 FULL；可选 charged GPIO 也不用于这条 OAM 分支。
- `z1_battery_ui.h:93–104` 明确不以插线认定充满，这是正确防误报，但目前没有真正充满信号接替。`z1_battery_profile.h:16–24` 的原厂曲线顶部为 4278 mV，4200 mV 查表只得约 94%。当前 CV 设定为 4.2 V（charger:147、447–450）。
- 直接使用生产 OAM/UI 头文件的宿主机探针：从 50% 开始，连续 24 小时每 10 秒输入 4200 mV，最终 `raw_soc=94, UI=94, lookup=94`。这证明存在“正常达 CV 却没有充满/100% 收敛路径”的具体输入，不是声称所有真实充电都只能到 94%。模型、内阻、负载等会改变真实输入。
- FuQuan charger:334–390 有持续电流衰减判满，468–500 有 FULL/再充电/总时限/CV 时限；battery.h:175–181 仅在已经确认 full 后平滑到 100%。

**修复方向**：补经过标定的电流/电压终止条件、明确 FULL 与 recharge 迟滞和时限；同步 status、health、UI。不要简单把 4.2 V 或插线直接映射 100%，也不要为了碰到原厂曲线 4278 mV 抬高充电电压。

### PWR-03 / P1：软件充电故障状态不完整，硬件切断可能被常规重启使能反复尝试

**确定性代码覆盖缺口；实际故障是否已触发未知。**

- 本地初始化有硬件 CV、VBAT_OV、VCDT_HV_EN、BATON 和 4 秒 WDT，不能说“没有任何充电保护”。
- 但常规 `z1_charger_apply()` 不读 `VBAT_OV_DET`、`VCDT_HV_DET`、`BATON_UNDET`，也不拿 BATSNS 校验是否处于可充区间。`chan_batsns` 主要只用于 USB 拔出日志（262–304）。`generic-adc-battery.c:385–390` 无条件 `PRESENT=1`。
- `z1_charger_heartbeat():623–630` 只要 CHR_EN/CSDAC_EN 不齐就设置 `disable_pending`；下一次正常 online 轮询先清理再重新 enable（652、699–710），没有故障锁存/解除条件。若硬件因真实 OV/BATON 等故障清了使能，驱动不能区分这种情况与一次喂狗丢失。
- FuQuan charger:282–323 明确检查 battery present、输入过压、峰值 VBAT、ADC 合法性；其 `voltage_fault` 保持到 USB 拔出。本地“焊接电池”设计说明降低了可拆电池场景概率，但不能替代故障检测。

**修复方向**：在保留既有硬件保护的前提下加故障采样和有限恢复策略，记录导致 stop/retry 的实际寄存器；根据故障类型决定是否锁存、延迟恢复或等待拔线。无需先改电流/电压阈值。

## 3. 需要核实的硬件映射和运行条件

### PWR-04 / P2：NTC 通道与参考 Z1 不同，当前“BAT_TEMP”命名不能当作接线证据

- 本地 `mt6572-z1.dts:366–369` 把温度接到 `MT6323_AUXADC_BAT_TEMP`；`mt6323-auxadc.c:74` 实为请求 channel 2 / ADC5。
- FuQuan charger:293 用 channel 5 / ADC3；其 battery.h:40–60 用 10 kΩ NTC、16.9 kΩ 上拉、27 kΩ 下拉模型。
- 本地 ADC 表 :77 将 channel 5 / ADC3 命名 BATON1；名称是芯片通道名，不足以否决板级该通道接 NTC 的可能。
- 确定的是两套映射不同、当前温度路径没有标定；还不能仅凭差异判定本地 channel 2 必错。禁止直接把参考热敏曲线套在旧 ADC5 读数上。

**验收**：同时只读记录 ADC3/ADC5 原始码和处理值，并在已知环境温度下对照电阻/分压实际测量；确认开短路判据后再接充电门禁。

### PWR-05 / P2：WDT 的写触发已修正，但调度与休眠保障尚未闭环

- 当前四处 WR/FLAG_WR 使用 `regmap_write_bits`，能强制发送总线写；这一修复正确，参考 charger:225–236 也这样做。
- 本地 `z1_charger.c:176,534–567,791–803` 使用 2 秒普通 `system_wq` delayed_work 喂 4 秒 PMIC 充电 WDT。延迟工作是下界调度，不保证实际间隔小于 4 秒；忙等/长时间停调度仍可造成充电被硬件切断。
- 本地无 `dev_pm_ops`、没有 charger wakeup source，也没有对 CHRDET IRQ 设置 wake。`CONFIG_SUSPEND=y`。如果之后开放系统休眠，将无法仅靠这个 worker 保证充电连续。
- **当前反证**：实际 #178 boot 提取的 `init.z1.rc:93–100` 常驻 `z1diag` wake lock；运行日志 1331–1333 看到 init 访问 wake_lock，SELinux 为 permissive。未看到这一轮进入 suspend 的证据。故“缺 charger suspend 实现”目前是解除防休眠措施后才可能暴露的问题，不能解释这次 180 秒复位。
- FuQuan charger:271–278 在线 `pm_stay_awake`，suspend:772–790 重新检查 CHRDET、在线拒绝 suspend，离线清理再设置唤醒中断。
- **不能混淆**：此处是 PMIC *充电* WDT，其设计效果是关充电。没有证据证明它直接请求 SoC reset。若断充叠加电源异常导致 VSYS 变化，那仍须独立电气证据。

**验收**：记录实际每次喂狗时间差、CHR_CON0/13/15/故障寄存器；分别在运行负载和允许休眠后检查充电连续性。当前启动只有 supplied=0，不能算此项通过。

### PWR-06 / P2：电量故障观测不足；采样连续失败会保留旧电量，休眠耗电没有建模

- `generic-adc-battery.c:173–188` 每轮 15 次（初始化 5 次）BATSNS 采样，任何一个错误/越界都会放弃整轮；309–312 清除低压连续计数，只打 `dev_dbg`，保留旧 last_capacity。
- 当前 `.config:7170–7171` 关闭 DYNAMIC_DEBUG；没有可见的逐轮 mv/失败/low_sweeps 计数，不能凭一次 root 读到 3416 mV 就断言“四轮 <=3450 mV 算法没执行”。单次实时读数不同于整轮平均值，也不同于连续四轮。
- 连续错误场景下 UI 可以无限停留在旧值，没有失效时间或显式 UNKNOWN/遥测健康信息；这是观测与降级缺口，不应通过遇到任意一次错误就强制 0% 修复。
- `gab_suspend():691–695` 取消 OAM；resume:711 重设 sample time，睡眠时段不积分。FuQuan battery resume 有独立睡眠补偿；当前常驻唤醒暂时遮住这一问题。以后去掉 wake lock、做省电时必须一起处理。

### PWR-07 / 待标定：OCV/BATSNS 差异不能直接归因为真实压降，启动/重启 SOC 仍非完成验收

- BATSNS 换算在本地 `mt6323-auxadc.c:201–211` 为 `raw * 7200 / 32768`；FuQuan charger:154、245 相同。ADC8 latch 本地 :178–179 带 +8 mV，FuQuan charger:398 起也是 wakeup OCV +8。未发现“BATSNS 少乘 4”之类简单单位错误。
- ADC8 是锁存历史样本，本地没有检查 ready 位/锁存发生时间，只检查数值区间（165–185）。`z1_battery_seed.h:13–19` 插线时再减 200 mV；该固定偏移仍需当前硬件条件验证。
- 正常/充电 boot mode 下保留有效 RTC SOC（seed.h:44–47）；这是连续性策略，不能据此识别物理换电/陈旧状态。低压 UI 算法已加四次确认，但没有自动证明启动 seed 精确。
- #178 上 4046 mV 与 3476 mV 的差值可以用于设计实验，不能当作同一时刻电池开路与带载压差，更不能直接换算内阻或判定电池损坏。

## 4. 本轮没有推翻的既有修复

| 修复 | 本轮复核结果 | 仍缺的验收 |
|---|---|---|
| CHRWDT WR/FLAG_WR 改强制写 | 当前 source 与参考同类操作，避免 update_bits 读值不变跳过触发 | 真硬件写回/持续喂狗间隔 |
| 在线且 CHR_EN+CSDAC_EN 已有时保持 LK 供电 | charger:590–615 不再先无条件断充；失败仍进入清理 | #178 这轮 online=0，未测活跃 LK 交接 |
| VCDT_HV_EN 改 CHR_CON0[0] | 与固定参考定义/设置一致；没有继续误写 CON1[0] | 实际阈值/故障状态读回 |
| 部分失败清理 | disable 读回主开关关断后才去停 WDT；错误保留 pending，避免盲目声明停止 | 总线故障/PMIC行为板测 |
| OAM 带余数积分、低压四轮上限 | 当前生产头文件已包含，不应继续描述成旧版“每轮仅掉1%” | 连续采样记录、真实电量与临界电压对照 |
| RTC SOC 写返回值检查 | `nvmem_cell_write()` 在当前内核确实返回写入长度（nvmem/core.c:1791、1803–1805）；本地期待1字节正确 | RTC硬件锁保护与跨重启值另审 |

## 5. 已完成验证和下一步顺序

- 复用主审完整宿主机回归结果：`host-regression.log` 为 **295 passed, 3 skipped in 141.21s**。三个跳过是缺少固定 Android probe、历史 factory/candidate 镜像、物化 writev BT 模块。不能把宿主机全绿当作真实充电/复位根因已经解决。
- 本组另编译直接抽取生产函数/头文件的临时 C 探针，验证了所有可读越界温度仍被放行，以及 4200 mV/24小时 OAM 94% 的明确输入。临时目录随运行清理，没有修改生产源。
- 优先级：先补充可见采样/故障/喂狗观测和 NTC 接线标定 → 修正真实冷热门禁 → 完成充满/超时/故障状态机 → 做插拔与 LK 交接、正常充电/离线充电验收 → 再解除常驻 wake lock 并补休眠/电量补偿。
- 目前设备无稳定外部供电，本组没有任何主动硬件实验。突然复位与冷电源键打不开的最终因果链仍未被本次源码比较证明；不能以上述任何一项单独宣布“黑屏已修好”。
