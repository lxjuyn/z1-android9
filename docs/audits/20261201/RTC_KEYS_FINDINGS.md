> 证据目录说明：本报告引用的本地 `*_refs/`、探针及日志相对路径，均位于工作区 `mainline_recon/fuquan_audit_20261130/`；这些原始材料未全部随公共 Git 仓库发布。

# RTC 与电源键独立复核（2026-12-01）

范围：内核 `4e88ac1a44be3539e34c480d93d9e91b8fa53f12`，已刷 #178 的实际 appended DTB，以及固定版本 FuQuan/BSP 源码。未修改生产代码，未访问串口、设备寄存器、刷写或重启。本报告将已证明的软件契约错误与需要实机证明的行为分开。

## 复核结论

| ID | 级别 / 置信度 | 发现 | 与当前症状的边界 |
|---|---|---|---|
| RTC-1 | P1，源码及真实函数宿主重现 | MT6323 年份未按 BSP 的 1968 基准转换；RTC core 的范围折返不能代替 +68 年 | 影响系统时间、跨固件时间兼容和既有闹钟；未证明当前设备实际年份或突然复位由此导致 |
| RTC-2 | P2，源码及真实函数宿主重现 | RTC FG 使用8位掩码，侵占 BSP 保留的 AL_HOU bit15 | bit15为1时有效 SOC 会被拒绝，后续写SOC清保留位；未读到当前板上该位为1 |
| KEY-1 | P2，源码/实际DT/厂商编码三方一致 | DT 写5“秒”，驱动当2位原始编码，结果编码1；厂商对应11秒 | 长按硬复位时长不符合配置语义；与真正关机后最初按键唤醒不同 |
| RTC-3 | P2，条件风险 | 本地RTC写通路未显式解锁RTC_PROT，依赖固件留下解锁状态 | 历史FG写回成功是反证，不能说当前所有RTC写必失败 |
| KEY-2 | P2，待实机验证 | MT6323 INTSEL固定为1，未像参考实现那样切换下一按/抬边沿 | 可影响Linux运行时按键配对；SoC真正关机时此驱动不运行 |
| KEY-3 | 未定根因 | KEY-only关机与BSP KEY|AUTO|PWREN不同，但FuQuan的MT6323关机实现也与本地相同 | 不能据此宣称找到了纯电池冷开机失败的修复 |

## RTC-1：1968年基准与RTC core范围扩展混淆

本地 `fork_linux/drivers/rtc/rtc-mt6397.c:152,191,237,270–271` 将 TC_YEA / AL_YEA 直接作为 `tm_year` 读写。`tm_year` 的含义是自1900年起的年份；本地 probe369–372声明硬件1900–2027年，然后以1968-01-02作为扩展范围起点。

核心代码并不为此补68年：`drivers/rtc/class.c:301–333` 产生4039286400秒的整段范围偏移；`drivers/rtc/interface.c:38–43` 对1968-01-02之后的重叠区直接保留，之前的值加整段秒数。写入端61–64对1900–2027内日期不减偏移。于是Linux自身写入/读出可以貌似一致，但与BSP解释不一致。

固定FuQuan内核 `990c5fc2207f0c787fdff75d38ef3c1003768fd9` 的 [rtc-mt6397.c](https://github.com/FuQuan233/android_kernel_aic_a1260/blob/990c5fc2207f0c787fdff75d38ef3c1003768fd9/drivers/rtc/rtc-mt6397.c) 在222/264/310/346显式执行 +68 / −68，MT6323 match507–511指定该偏移；probe451–455同时改为1968–2095且关闭范围折返，不能只移植一半。FuQuan bootloader `bcadfd8cd03107752f4814cc2ce6cffa11c9d34c` 的 [LK RTC头](https://github.com/FuQuan233/android_bootloader_jiabo_z1/blob/bcadfd8cd03107752f4814cc2ce6cffa11c9d34c/mediatek/platform/mt6572/lk/include/platform/mt_rtc.h) 第86行定义1968；[LK RTC实现](https://github.com/FuQuan233/android_bootloader_jiabo_z1/blob/bcadfd8cd03107752f4814cc2ce6cffa11c9d34c/mediatek/platform/mt6572/lk/mt_rtc.c) 第157/193行按该基准解码/编码。

独立验证不是把草稿中的Python结论再抄一次。本目录 `rtc_refs/run_contract_probe.py` 每次抽取当前生产文件的原函数，包括 Linux `mktime64`、RTC转换、范围偏移，以及本地时间/闹钟/FG读写，使用宿主寄存器桩运行。实际结果：

| 例子 | 当前生产函数输出 |
|---|---|
| BSP2026-11-30，硬件年58 | Linux2086-11-29 |
| BSP2000-02-29，硬件年32 | Linux2060-02-28 |
| BSP2028-02-29，硬件年60 | Linux2088-02-28 |
| BSP2036-03-01，硬件年68 | Linux1968-03-01 |
| Linux写2026-11-30 | 硬件年126，BSP解释2094-11-30 |
| Linux写2026年闹钟 | AL_YEA126，仍是跨固件错误年份 |

闹钟还受到读取顺序影响：`interface.c:276–279,321–323,377–384` 在加offset前检查 `rtc_valid_tm`；有效BSP2026年闹钟返回 `tm_year=58`，而 `lib.c:177` 的校验要求至少70。因此启用的BSP既有闹钟会被视为无效，`class.c:412–414` 不能初始化它。这里指硬件既有闹钟的导入路径；常规 `rtc_read_alarm()` 在387–405返回内核软件timer，不可把两个接口混为一谈。

当前配置启用RTC_HCTOSYS/SYSTOHC，#178日志 `z1_boot_mainline_20261130_232635.log` LF830确认rtc0注册。但没有当前TC_YEA/AL_YEA原始值，不能宣称屏幕日期现在就是2086。候选修复应只对MT6323匹配数据应用BSP基准，同时验证普通时间、跨年、闰日、既有闹钟导入和与原厂固件互操作；不能只做Linux内部roundtrip。

## RTC-2：FG字段占用保留位

本地 `rtc-mt6397.c:22,63–65,92–95` 使用 `GENMASK(15,8)`。厂商 [mtk_rtc_common.c](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/blob/ee6267f09b04b5ac837a105ea288029cf9a86912/mediatek/kernel/drivers/rtc/mtk_rtc_common.c#L119) 119–122明确 FG是[14:8]、bit15保留；174–195调用FG接口。平台 [mtk_rtc_hal.c](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/blob/ee6267f09b04b5ac837a105ea288029cf9a86912/mediatek/platform/mt6572/kernel/drivers/rtc/mtk_rtc_hal.c#L218) 218–222也以FG mask解码；FuQuan新内核 `rtc-mt6397.c:22,57–60,85–88` 明确使用[14:8]并保留其它位。

真实本地函数的宿主重现：AL_HOU=`0xb217`表示 bit15=1、FG=50、hour=23。本地读出178，返回`-ENODATA`；写50后变成`0x3217`，小时保留但bit15被清掉。该行为证明字段所有权错误；保留位当前是否使用、当前板是否置位均未知，不将其当作已证明的电量虚高根因。

已正确的部分：本地set_alarm264–265按小时mask修改，保留FG高位；FG读/写与时间/闹钟持同一mutex；FG写后有WRTGR与读回比较。不要为缩窄掩码而回退这些保护。零值被本地当作无效SOC是另一项明确策略，不能仅因参考允许0就认定是bug。

## KEY-1：5被写成11秒编码

实际 `out/r7_boot_hotfix_20261130/appended.dtb` 中 `/soc/pwrap@1000f000/mt6323/mt6323keys` 为 `mediatek,long-press-mode=1`、`power-off-time-sec=5`，其来源是 `mt6323.dtsi:263–266` 与 `mt6572-z1.dts:605–609`。因此不能忽略继承的mode1、误说长按功能关闭。

本地 `mtk-pmic-keys.c:24,170–176,184–202` 将5左移8位，再由掩码0x0300截取，最后字段是1；同时保留power-key reset enable。厂商固定提交的 [Kconfig/Drivers](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/blob/ee6267f09b04b5ac837a105ea288029cf9a86912/mediatek/platform/mt6572/kernel/Kconfig/Drivers#L490) 490–495定义编码0/1/2/3分别对应8/11/14/5秒。故当前写入的是11秒编码，想要5秒应是编码3（最终应明确DT属性到底使用秒还是编码并处理兼容，而非草率只改数字）。FuQuan按键驱动本身也直接移位，不能认为拷贝其驱动会修复该DT值。

这控制**上电后的长按硬复位**，不是Linux关机过程、也不是断电态首次按键是否能唤醒PMIC。实机验收需计时观察并读回TOP_RST_MISC；本轮没有这样操作。

## RTC-3 / KEY-2 / KEY-3：保留为有依据的条件风险

1. **写保护**：本地RTC触发25–43和probe314–385没有RTC_PROT解锁；FuQuan MT6323 match `unlock=true`、probe420–430执行0x586a/0x9136并分别触发。BSP LK `mt_rtc.c:88–99` 有解锁/锁接口。若固件留下锁定态，本地普通时间/闹钟写缺少读回检测，可能报成功而硬件未变；FG写会读回报错。历史FG保存成功证明某些启动路径确实可写，所以这是对锁定状态的兼容缺口，不能据此推导本次复位。
2. **按键边沿**：本地 `mtk-pmic-keys.c:239–241`固定INTSEL=1，205–228只读报状态；FuQuan MT6323启用toggle_intsel，253–255先选按下，232–235按观察状态选择相反边沿。这是具体的运行时按/抬事件风险，需要读INTSEL、CHRSTATUS和input事件验证。直接对比软件控制流不证明所有硅片必须切换；不能当纯关机开不了机的已证根因。
3. **关机策略**：本地 `drivers/power/reset/mt6323-poweroff.c:31–32` 写0x4300。与FuQuan MT6323文件逐字节相同；BSP LK/PL使用解锁后0x4309。FuQuan另一套0x4309 helper匹配MT6350，不自动适用于MT6323。PWREN含义是闹钟拉起BBPU，不是“物理电源键使能”。详见现有 `z1a9_gpt/docs/Z1_COLD_POWER_KEY_AUDIT_20261130.md`；仍需记录Linux正常关机→首次真实按键→Preloader最初采样，不能用突然复位后已经松开的按键状态推断冷启动按键失效。

## 可复核产物与限制

- 宿主命令：`python3 mainline_recon/fuquan_audit_20261130/rtc_refs/run_contract_probe.py`。
- 输出：`rtc_refs/rtc_contract_probe.log`；原函数抽取C、二进制、源码SHA记录位于同目录。
- 已立即归档：`bridge_backups/products/products_rtc_contract_audit_20261201_0102/`，带SHA256SUMS。C编译有生产函数传`int *`给regmap_read的signedness警告；probe执行成功，未因警告改变生产函数。
- 新增厂商资料固定在 `ee6267f09b04b5ac837a105ea288029cf9a86912`；下载URL、Git blob和SHA256见 `rtc_refs/sources.json`。FuQuan主参考固定提交见同级`REFERENCE_INDEX.json`。
- 寄存器桩模拟的是地址/字段与RTC核心语义，没有模拟真实RTC写保护、晶振、上电保持或PMIC电气状态；因此没有证明冷开机失败或180秒突然复位的最终根因。
