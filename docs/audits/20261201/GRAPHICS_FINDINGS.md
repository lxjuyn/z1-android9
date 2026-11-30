> 证据目录说明：本报告引用的本地 `*_refs/`、探针及日志相对路径，均位于工作区 `mainline_recon/fuquan_audit_20261130/`；这些原始材料未全部随公共 Git 仓库发布。

# Z1 图形、背光、频率和温控专项审计

时间：2026-12-01；审计对象：fork_linux main `4e88ac1a4`、z1a9_gpt `b71ba61` 时的源码与实际刷入 #178 boot。只读源码、日志和离线函数验证，没有设备写操作，没有源码修补。

## 证据基线

- 实际 boot：`out/r7_boot_hotfix_20261130/boot.img` SHA256 `eee33a8babca3b24035cd42fe07c3d0a0be370d97370fd4c4415e43e7af2d268`。
- 从该 boot 反解的 DTB：`audio_refs/current_boot/appended.dtb` SHA256 `b442ecc61d48835b0c74d3cb2102f95e735836009258f929fdda69c2d4113a3c`；可读文本 `graphics_refs/current_178_appended.dts`。以下配置结论依照这个 DTB，不拿源码树内候选 DT 代替已刷配置。
- 本地 thermal 源码 SHA256 `7dcdd65fb6b91a5f3028688765544a99348d3d7a15ac44417ddffe6f358feb9b`，git 历史显示从导入提交 `37818733b` 后未改。
- 参考内核：[FuQuan233 固定提交 990c5fc](https://github.com/FuQuan233/android_kernel_aic_a1260/tree/990c5fc2207f0c787fdff75d38ef3c1003768fd9)，文件原始地址与 SHA 在 `graphics_refs/SOURCES.json`。
- 参考是另一套内核/Android 和显示路径；并非一份可整体套到当前 Android 9 的已验收补丁。

## 确定缺陷 G1：MT6572 校准有效位检查被控制流绕过

位置：`fork_linux/drivers/thermal/mediatek/auxadc_thermal.c:1157–1194`，宏定义 `154–159`，默认值与错误处理 `1285–1337`。

1. `ver == 0` 或 `ver == 1` 已进入前两个 if 分支，后面的 `else if (ver > 1 || !calibrate)` 不会执行。即使有效位为0，函数也继续导入 efuse 内容并返回成功。
2. ver1 分支读的是 `ADC_CALI_EN_MT6572_VER0`（bit31），应该对应本文件已经定义的 VER1 bit24。该错误目前被第1点遮住：单独修控制流、不修位选择，会拒绝合法 ver1 数据或接受非法数据。
3. 未知版本在返回 `-EINVAL` 前已经覆盖 `adc_ge`。上层打印“using default calibration values”却没有恢复这个被覆盖的字段。因此未知版本不是完整回退到默认校准。

独立重现：从生产 C 文件原样提取 `mtk_thermal_extract_efuse_mt6572`、相关宏和 `raw_to_mcelsius_v1_5`，用最小数据结构在宿主 gcc 执行（未改生产代码）。结果：

```text
case0: buf={0,0}, version0/valid0 -> return=0, ge=0, oe=0, degc=0, vts0=0
case1: version1/valid0, otherwise plausible data -> return=0
case2: version2 -> return=-22, ge=0 (原默认512), oe=512, degc=40
```

FuQuan 的 [MT6572 efuse 提取函数](https://github.com/FuQuan233/android_kernel_aic_a1260/blob/990c5fc2207f0c787fdff75d38ef3c1003768fd9/drivers/thermal/mediatek/auxadc_thermal.c#L1083) 先按版本检查正确有效位，再修改字段。当前源码的控制流问题可独立证明，不依赖参考作者是否做过实机验证。

影响与边界：校准为空、未烧录或版本异常时可误报温度，进而错误降频或漏掉过热。实际这块 Z1 的8字节 efuse 尚未取回，故不能断言当前卡顿已经由此触发。

修复方向：先完整解析到局部结构，检查版本/有效位/范围成功后一次提交；失败保持所有默认值。宿主用 valid0/1、ver0/1/unknown、ID/slope边界覆盖；上板同时记录原始 efuse、raw ADC、转换温度与外部温度变化。

## 确定缺陷 G2：ABB 校准写入位置与实际读取索引不一致

- `auxadc_thermal.c:255–256,483–500`：bank sensor 数组是 `{0,1}`，vts index 数组是 `{VTS1,VTSABB}`，其中 `VTSABB=5`。
- `1174–1180`：ABB 的 efuse 值写入 `mt->vts[5]`。
- `950–954`：转换传入 bank sensor 值1。
- `838`：转换直接取 `mt->vts[sensno]`，即 `vts[1]`；该值保留默认260，未使用 ABB 的校准值。

实际源码提取重现：构造合法 ver0，TS1=260、ABB=320、raw=3500，转换 index1 输出34600m°C，使用同一公式且正确校准index5输出42500m°C，相差7.9°C。这个数字是可重现的示例，不是现场实测温度。

影响：bank温度取两个传感器的最大值，ABB误差可能改变温控动作；偏高或偏低取决于真实校准值。修复不能只把bank sensor编号从1改成5，因为硬件mux与数组索引也使用传感器号，应明确分离物理sensor index与校准vts index。

FuQuan 的 MT6572 配置只启用一个MCU传感器（参考thermal `554–566`），所以没有用“第二传感器通过”证明当前ABB通路正确；是否应保留ABB需要对照MT6572 BSP与实机raw数据。

## 温控的另外两项缺口 G3（确定行为，现场影响未证）

1. 本地 `raw_to_mcelsius_v1_5:832–833` 对raw0返回0°C，后续 `mtk_thermal_temp_is_valid` 认为0°C有效。采样未就绪/失效时会假装获得低温，尤其两个读数都为0时；参考 MT6572 专用转换返回invalid，并在全invalid时给 `-EAGAIN`。应该明确“无有效采样”的语义，避免错误撤销降频。
2. 本地 MT6572 复用v1_5转换常数1528，而参考有MT6572专用公式、系数165；本地ID清零时仍会使用slope字段，参考保持slope0。这是应与原厂BSP校准公式核对的差异，不能仅凭不同认定参考值就是本板正确值。还需验证MT6572控制器初始化、sensor mux和APMIXED buffer状态；本地配置无buffer ctl字段，因此依赖之前启动固件状态。

## 这些温控代码确实处于 #178 生效路径

- #178 DT `current_178_appended.dts:379–390` compatible为`mediatek,mt6572-thermal`，nvmem指向校准区0x174/8；内核 `.config:2831` `CONFIG_MTK_THERMAL=y`。
- 匹配 `auxadc_thermal.c:1359–1360` 选择MT6572配置；`1493–1495`选择上述v1_5公式。
- DT `114–167` CPU被动/active/hot/critical门限分别为57/67/87/107°C；CPU cooling配置生效，`.config:2822` `CONFIG_CPU_FREQ_THERMAL=y`。
- 最新串口没有连续温度/冷却状态/efuse样本。`thermal_sys: No trip points found for thermal id=0` 不能直接判CPU zone丢失：DT另有无trip的PMIC VTS zone。

## G4：当前高频策略与参考不同，需要受控验证，尚不是已证明复位根因

真实 #178 配置和串口：

| 项目 | 当前运行策略 | FuQuan Z1 参考 |
| --- | --- | --- |
| CPU OPP | 598/806/1001MHz为1.15V；1209/1300MHz为1.25V | 598/806/1001MHz，不写独立电压vote，保留firmware电压 |
| CPU governor | schedutil，floor806MHz、ceiling1300MHz，rate_limit_us2000 | 不能以参考配置代替本板实测 |
| GPU | 26/416MHz表，performance固定416MHz；无mali独立regulator vote | DTS保留共享VPROC策略 |
| 温控 | CPU57°C开始被动限制 | 参考CPU75°C被动限制 |

证据：当前 DT `16–57,64–88,466–474,940–949`；实际boot脚本 `audio_refs/current_boot/z1stage_boot.sh:674–748`；新串口 `z1_boot_mainline_20261130_232635.log:1631–1633` 已读回 CPU1300000 和 GPU416000000。参考 [Z1 OPP段](https://github.com/FuQuan233/android_kernel_aic_a1260/blob/990c5fc2207f0c787fdff75d38ef3c1003768fd9/arch/arm/boot/dts/mediatek/mt6572-jiabo-z1.dts#L67)。

共享VPROC意味着CPU DVFS改变GPU实际供电，即使GPU频率没变；本地没有GPU对应电压约束。高频/高电压带来的功耗和热负载是需要控制的变量，不能据此声称1300MHz或1.25V已经造成硬复位，也不能直接照抄参考调压。优先在可靠外部供电恢复后，把CPU上限1001MHz作为一次单变量对照，同时记录regulator读回、GPU频率、热区与复位；保持保护门限，不通过抬温控阈值掩盖错误温度。

此外当前 `.config:2823` 禁用DEVFREQ_THERMAL，GPU无cooling map，performance锁频缺少GPU独立温控降频策略。CPU thermal仍在，不能说整机无热保护。

## G5：滑动亮度黑屏包含已修的量化错误，也包含未解释的整机复位

已确认并修复的量化链：lights HAL把Android luminance乘max_brightness再整除255，旧PWM max=6使1..42变0。当前 `z1a9_gpt/drivers/z1_pwm1_backlight/z1_pwm1_backlight.c:21–26,47–56,193–198` max=255，任何正亮度至少保留一个原厂FIFO脉冲；没有增加原厂最大占空比。

本轮复跑 `python3 z1a9_gpt/scripts/tests/test_z1_pwm1_brightness.py`：3种FIFO×256亮度值、限定MMIO写范围、OFF/wake均PASS（1个测试）。#178实际读回max255/brightness102已有串口root证据，修复确实进入运行路径，但尚未获得设备上滑动全程与灭屏唤醒验收。

独立问题：22:26历史日志在亮度节点访问附近直接重新进Preloader；“低亮度变0”只解释背光熄灭，解释不了Preloader重启。不能把两者合并宣布已修。当前driver保留LK PWM频率/数据上限；FuQuan采用通用pwm-backlight/24µs周期，两种实现差异不足以证明本地MMIO写错。

## G6：HWC已换件，卡顿仍缺配对帧时间验收

- 旧库曾有NDK `__ndk1` 与系统libc++ ABI不匹配，热推后又被旧ramdisk覆盖；这些问题和修复记录在 `z1a9_gpt/docs/Z1_RESUME_AUDIT_20261130.md`。
- 新 #178 root读回vendor HWC SHA `e72f4905e06cd94b63f502a74bd22389df48a1734db6a5125f7e3525a414f976`、composer service running。尚无该轮进程maps+可见桌面配对gfxinfo验收，文件hash或service状态不能证明流畅度。
- 当前 `z1hwc2.cpp:939–1006` 为生命周期正确性使用私有scanout copy：每帧mmap、DMA_BUF_SYNC、memcpy、munmap；这是真实CPU/带宽成本。不能只为“零拷贝”删掉这条保护，需先用现有copy_wall/copy_cpu/fence/vsync统计量化瓶颈。
- `689–762` vsync已使用relative sequence1，未发现旧sequence0忙循环；不要重复修一个当前不存在的bug。
- 11/22蓝牙进程重启风暴曾有A/B因果证据，但用户现称蓝牙页恢复且版本已改变，不能拿那份旧日志当今天的唯一卡顿原因。14:37日志确有Mesa26.1.1/Mali400与映射证据，不能默认现在全部SwiftShader软件渲染。

验收：固定电源、CPU/GPU策略、当前页面可见状态；同时取composer maps/版本、gfxinfo framestats、SF/HWC fence与copy/vsync计数、CPU负载、I/O等待、热区和cooling状态、蓝牙/其他进程崩溃计数。单个FPS平均值不能分辨复制、等待GPU、温控与后台崩溃。

## 结论与实施边界

本轮新增可离线证明的是温控G1/G2、无有效raw的G3语义缺口；G4是明确存在的配置/功耗变量，G5/G6有已修部分和未实机验收部分。没有证据将自发复位归因到单一图形/温控缺陷。建议先修确定性校准错误并建立不访问硬件的回归，再在供电恢复后取得原始温度/频率/帧时间证据。板子目前不具备受控供电条件，不应为验证卡顿反复触发高负载。

## 宿主重现材料

持久C重现：`mainline_recon/fuquan_audit_20261130/graphics_refs/thermal_repro.c`；输出 `graphics_refs/thermal_repro.log`。从当前生产源码原样抽取两函数与相关宏，文件头记录kernel版号/source SHA256。测试只用合成efuse，不代表已读到本板efuse。可独立运行：

```sh
cc -Wall -Wextra -O2 mainline_recon/fuquan_audit_20261130/graphics_refs/thermal_repro.c -o /tmp/z1_thermal_repro
/tmp/z1_thermal_repro
```

后续修复应把这些故障用例纳入正式测试，并断言正确行为而非维持错误结果。本轮没有修改生产源码或现有工程测试。
