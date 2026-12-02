# Gemini 充电变更与复位归因复核（2026-12-02）

范围：只读核对本地源码、两份串口日志与已有厂商参考；不操作设备，不改驱动，不构建，不执行测试或 Git 提交。以下行号按原文件 LF 分行（与 `rg -a -n`、`nl -ba` 一致），不可用把 CR 也拆行的 `str.splitlines()`重定位。

固定输入：

| 对象 | SHA256 / commit |
|---|---|
| 当前内核 HEAD | `d9567e659f4dd471c0e5c4c0e46ac65bbb487caf` |
| 当前 z1_charger.c | `b443aee6df32d374b5e905d61da65fb5f2c7cc912c2585fc14fc5f5768f526c6` |
| `mainline_recon/z1_boot_mainline_20261202_172936.log` | `bd5e78c3ab7e9d154d2bc82c04f0bca1e2514932a17141278d54c916bad1e73b` |
| `mainline_recon/z1_boot_mainline_20261202_180331.log` | `ffaea78fcdd441479df9e7464684db5d7c11c643391b76dbc90a4165028ff5bd` |

## 1. 已证实：#180 引入了 CON6 锁存断充回归；“所有后续复位都因此发生”未证实

`df7fa6948` 版本的 `z1_charger_check_faults()`（该提交文件240–241行）看到 CON6[6] 就置 `Z1_FAULT_BATTERY_OV`，仅成功检测拔线才清除。其 `z1_charger_enable()` 478–481行在 hw_init 之前调用该检测，交接失败再由 probe_handoff 关闭充电。

日志 `172936.log` 1905–1911行实测 #180 正常 Android 启动：CON0=007b、CON6=0043 → fault0x2 → handoff failed → charging DISABLED → BATSNS3309mV。4587–4593行另一次 CON6=0041 后也出现同一断充路径，BATSNS3539mV。故软件改变实际断充有直接证据。

不过，CON6=0043 已带4.3V门限配置，仍触发旧锁存，说明“只调整初始化先后”并不足以说明/处理全部现象。OCV与BATSNS在不同采样条件下取得，不能把两者差直接当作同一瞬间VSYS下降量。其后35s/53s的启动复位与断充之间有时间间隔，尚无掉电瞬间实测波形。

## 2. 已证实：#181 恢复早期充电交接；它同时改变了保护策略，仍有待验证边界

`d9567e659` 对应当前 `drivers/power/supply/z1_charger.c`：

- 227–269行：CON6[6]改为告警，不再软件锁存电池过压；输入过压与已启用BATON的电池缺失仍锁存。
- 480–500行：enable先拒绝已有锁存/CON0输入过压，然后hw_init；553–580行在写主使能前及读回中继续检查故障。
- 421–427、528–545行：硬件VBAT_OV_EN、4.3V门限、HWCV、4.2V CV与450mA设定仍保留。厂商参考 `mainline_recon/vendor_ref_mt6323_charger/charging_hw_pmic.c` 551–555、621–629行相符；`upmu_hw.h` 446–453行确认CON6 bit0使能、bits1–3门限、bit6状态。
- 730–740行：硬件清除CHR_EN不再直到拔线永久锁存，改为本轮停充；后续policy可重新使能。

`180331.log` 1519–1527行已实测告警后仍 `preserving active LK charger handoff`，BATSNS4344mV，说明早期回归的窄范围修复已上板生效。它不是“全部充电/掉电已修好”：同次正常启动仍在211.165s最后输出后重新进入Preloader。

新增4.45V软件判据（当前747–753行）需要重点交接：它仅在已充电heartbeat里、CON6[6]且BATSNS读取成功且>=4450000时停止；读ADC失败会跳过该分支继续喂狗，重新enable也没有同样的BATSNS门禁；“sustained”日志实际只检查一次采样，没有持续时长/连续样本或恢复迟滞。停充后后续轮询又可enable。以上为代码直接行为，不等于已证明硬件保护失效；但不能把它写成完成了持续过压、ADC故障和恢复抖动验证的安全策略。

## 3. 已有反证：RGU STA0 / PL P ON 不能单独证明 UVLO

`180331.log` 3481–3487行明确记录：CHRDET变0 → charge UI确认稳定拔线 → `reboot: Power down`。下一段Preloader在3533、3539–3540行同样显示 `RGU STA: 0`、`PL P ON`、`WDT does not trigger reboot`。这种签名也能出现在明确软件请求关机之后。

因此，这些字段支持“该次Preloader没有报告RGU看门狗触发”，结合突然回Preloader可支持冷启动式复位线索；不能唯一确定欠压、哪个电源轨下降或电池内阻。没有panic打印也不能单独排除所有软件/驱动故障。写交接时必须区分明确软件关机、明确软件normalboot重启和无退出日志的突然复位。

## 4. 供电不足是待测假设；450mA、0.9–1Ω和OCV下降不是闭环功耗测量

450mA是当前代码写入的充电CC档位（z1_charger.c 543–545行），不是已经实测的USB输入电流、整机电流或电池净电流。`180331.log` 1967行在正常boot20.78s读voltage4148000；下一次boot的初始OCV4211→3992mV（1527与3438行）跨了复位和LK过程，也不是同条件连续测量，不能单靠它证明整轮充电入不敷出。

纯电池boot确有低读数：4220行 BATSNS3633mV；4757行uptime20.33s为3330000uV。它们支持负载下电压偏低的疑点，但缺同一瞬间电池触点/VSYS波形、充放电电流及ADC校准。没有配对ΔV/ΔI测量就不能给出0.9–1.0Ω内阻数值，不能断言已量到UVLO门限。也不能据此直接提高充电电流档位。

## 5. 早期限峰漏进生效窗口已证实；CPU/GPU共轨峰流因果仍未闭环

当前DTS的CPU OPP在 `mt6572-z1.dts` 884–890行声明高两档1.25V，cpu0/1在894–899行接vproc。536–548行注释记录了原厂GPU表/BUCK_VPROC线索；Lima的optional mali regulator缺失只证明驱动未获得独立调压句柄，本身不是板级供电连接测量。CPU限频至1001MHz会选择较低CPU OPP，但不能只凭scaling_max_freq就称共享轨实际已被保证在1.15V，应回读实际regulator/频率。

候选B的 `out/z1_next_candidates_20261201/artifacts/z1_pm_guard_power_mitigation.sh` 2行说明runs once at boot_completed；19–39行只在执行时修改max/GPU governor/autosuspend。`180331.log` 2207–2208、4978–4980行仍实测早期CPU上限1300000、下限806000，GPU performance/416MHz。因此“限峰仅在boot_completed后生效，未保护前面启动阶段”有代码和实机双证据；不是仅靠推测。

211.164663s的BT_open及211.165663s的vcn18告警紧接复位（2602–2604行）是关联边界，尚不能证明一定由BT电流浪涌触发，更不能把 `mode operation not allowed` 当电压实测。应在相同供电/相同软件下，分开对照早期限频、蓝牙自动启动与GPU runtime PM，保留实际读回，不要一次改多个变量再声称单一根因。

## 6. 仍未完成的充电与复位验收

当前poll_work在z1_charger.c 938行仍用schedule_delayed_work，battery notifier在971行仍用system_wq；未核见新的highpri实现。2秒软件轮询和4秒硬件CHRWDT下有调度裕量问题待测，不能把“移到highpri”当成已经完成或保证4秒内的实时承诺。心跳gap统计在272–280行，但本轮缺复位前连续记录。TEMP仍由generic-adc-battery.c 437–449行固定返回250，不能称有实测电芯温度保护。

首要接手动作是保留数据/故障证据并恢复连续的只读电压、充电状态、WDT gap观测；核实当前实际boot与B的阶段策略。进入写盘或新一轮刷写前保留有效回退与/data状态。只有在受控A/B及电源测量支持后，才能把“抑制某负载后复位消失”提升为根因结论。当前报告既不放行提高CC、跳过过压保护，也不宣称硬件或软件任何单侧已经免责。
