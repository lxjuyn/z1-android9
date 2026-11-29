# Z1 电池、RTC SOC、启动 OCV 与充电器竞态修复报告

日期：2026-11-29。平台：MT6572 + MT6323，Linux 7.0-rc7 + Android 9。

## 结论与验证边界

已修复可由源码、原厂二进制和日志确认的 OCV 误拒、RTC 种子误拒、重启前保存缺口、拔线诊断探针顺序问题，以及长期仿真新发现的 OAM 电量停滞。28 项 pytest 全通过；4 个指定 ARM 对象和 dtbs 编译成功，无编译 warning/error；两个仓库 diff --check 通过。kernel.release 仍为 `7.0.0-rc7-z1+`。

**没有连接真机、访问真机串口、执行刷机、生成或替换 boot.img，也没有完成板级验收。** 没有修改 sound/mmc、Bluetooth、音频工具、APK/smali 或已有 `pre_fix_20261129_173530` 备份。开始时 sound/mmc 和项目仓已有其他任务的改动，保持原状，未纳入提交。

不能把以下事项误报为已解决：正常启动前换电池的可靠识别、ADC8 在所有复位类型下的新鲜度、RTC 供电域实际掉电保持、4.2V CV 下真实充满终止与 100% 的标定。这些缺少独立硬件信息；本报告列出具体原因与上板判据。

内核提交：`b68aa8744`（main，power: fix Z1 restart SOC retention and OAM convergence）。按项目要求尝试 `git push origin main`，失败于 `Could not resolve host: github.com`，退出128；本机提交已完成，远端上传未完成。没有更改 remote 或凭据。

## 一、原厂及历史证据核对

### 1. 原厂身份、表与寄存器

从 `1/boot.img` 中真实 XZ 起点 `0x4534` 解压得到 10,191,300 字节；`0x444c` 是不能解压的偶然签名。与 `out/forensic/stock_kernel.bin` 逐字节一致，SHA256：

`3128816c91314be52586f45a592a1f642c8a80baabae3c08d19b451c755b2500`。

运行 `python3 z1a9_gpt/scripts/diag/z1_stock_battery_profile.py out/forensic/stock_kernel.bin --anchors-only` 输出 `stock gauge anchors verified`。

- DOD 表 `0xc097bc94`、R 表 `0xc097cc94`，当前 128 个三元组逐项匹配：4278mV/DOD0/R202mΩ 到 3533mV/DOD100/R368mΩ。原厂各温度桶表内容一致。
- `0xc036ea04/0xc036ea0c` 取得温度/Qmax；`0xc036d1e0` 强制25°C；对应 Qmax=800mAh。没有证据支持将它改为模板的2000mAh。
- `0xc04d735c` 读 PMIC `0x724` 的 ADC8，mask `0x7fff`，不发新 ADC request；`0xc04d9958` 及 `0xc09ad210` 对应 `raw*7200/32768 + 8mV`。
- `mainline_recon/vendor_ref_mt6323_charger/upmu_hw.h:2942-2945` 将它命名为 `OUT_WAKEUP_PCHR`：15位数据、bit15 ready。**不是12位ADC**；`0x0fff` 约907mV，真正全数据位饱和是 `0x7fff`，约7207mV。
- 原厂 `0xc036e9c0/0xc036e9cc` 检测 charger 后减200mV。`0xc036eb94/0xc036ebcc` 的30%/假100%启发式位于供电分支。本次保留原厂换算与200mV校正，修正不适用于主线启动负载的 SOC 差值否决。
- RTC getter/setter `0xc039a4d0/0xc039a514`；`0xc052d054/0xc052d124` 使用 RTC_AL_HOU `0x801c` 高字节；`0xc052cf78` 通过 WRTGR `0x803c` 提交。`0xc0373094/0xc03730a0`、`0xc0373348/0xc037334c` 保存 UI，最低存1。
- OAM 电流由 `(模型OCV-BATSNS)/R_bat` 推算，不是经过标定的 ISENSE/R_sense 实测电流，也不是硬件库仑计。R_sense、VCORE 参数不能直接塞进现有模型来宣称电流已校准；本轮未改电压轨或其他子系统。

精确 Z1 原厂二进制已足以确定本轮参数，未用 los14/其他机型配置覆盖本机证据。

### 2. 日志引用纠正

当前 `mainline_recon/z1_boot_mainline_20261124_234037.log` 是62520字节、224个LF行，无OAM。用户引用的835/3507/4375行，实际在 `mainline_recon/z1_boot_mainline_20261125_163705.log`。

清洗方法：Python `read_bytes().replace(b'\0', b'').decode(...).split('\n')`。不用 `splitlines()`，因为后者还会把CR分行而改变这里的行号。

| 11/25日志行号 | 现象 |
|---|---|
| 835 | mode0 / boot_reason4；BATSNS3461mV，旧算法播种0% |
| 3507 | mode8 / boot_reason1；boot-ocv-corrected3877mV，BATSNS3759mV，59% |
| 3553 | 请求 `z1-charger-normal` |
| 4375 | mode0 / boot_reason4；BATSNS3582mV，退回2% |
| 6870 | corrected3883mV，BATSNS3738mV，60% |
| 7759 | BATSNS3538mV，退回1% |

这些启动使用 `#174 Wed Nov 25 15:39:45`。虽然069719d5/28afc469在15:41提交，代码在提交前已参与构建：日志能成功用BOOT_OCV并读到LK模式，不能仅按commit时间说它们未合入。

关键反证：`git show 28afc469:drivers/power/supply/generic-adc-battery.c` 的旧分支在 supplied 且 OCV 读取失败/无效时直接返回，不可能打印成功的 `seeded from batsns`。所以这些回退说明**读到了数值有效的ADC8，然后被差值/假满电软件条件否决**，不能归因于LK已清零寄存器。旧日志没打印原始ADC8，不能继续推断它是否新鲜。

`e2fb9ccb4` 的RTC支持尚未进入 #174。该提交时间17:17，新的独特日志为 `Z1 OAM seed %d%%: ... RTC %d`。HDD `build-z1-rtc.MJlnXX/src/` 与修改前的消费端/种子/AUXADC一致；候选对象构建为 `#1 Wed Nov 25 17:14:30`，不是板上#174。候选 battery.o SHA256 `5a5e7353545bb8fbf05bd18cbc6df17965e5cd2751d8bb90da61ed830be63275`；RTC.o `6a8978c836b7de8889cc58f72db6b0911667aa3095fe77243f80e07a1e7474df`。

### 3. 历史会话与模式语义

核对了 `/home/lxj/.codex/sessions/2026/11/25/` 中相关电池会话。16:58:22会话第345条明确承认差值39/BATSNS3450方案仍会拒绝59→2；它是历史实现选择，不能当成板级正确性证据。13:53、14:40、16:52会话分别记录原厂表/Qmax、UI阈值与RTC mock验证，均未证明RTC候选已刷写。

**模式0=NORMAL_BOOT，8=KERNEL_POWER_OFF_CHARGING_BOOT，9=LOW_POWER_OFF_CHARGING_BOOT。它们不是热/冷复位原因。** 本日志中 charger-normal 确实经boot_reason4到mode0，USB上电经reason1到mode8；但普通按键开机同样可能是mode0。

## 二、逐文件修改及理由

| 文件（相对fork_linux） | 修复 |
|---|---|
| drivers/power/supply/generic-adc-battery.c | 删除以加载中的BATSNS SOC差否定OCV的逻辑；无效OCV仍可恢复RTC；读取LK模式；错误supplier不当作放电样本；终端样本限制2500..4450mV；加入重启notifier及shutdown/remove排空工作并强制保存缓存UI；使用USB真实STATUS；外部通知/IRQ/resume在停止后不重排工作 |
| drivers/power/supply/z1_battery_seed.h | 分离OCV物理范围/校正与RTC连续性；RTC有效1..100；NORMAL/KPOC不因充高/压降拒RTC；未知模式仅在未供电、OCV和BATSNS相差≤100mV且SOC差>40时作保守不一致判断；持久化拒未知/不可靠UI，0按原厂存1 |
| drivers/power/supply/z1_battery_ui.h | 启动平均使用真实观测，不复制一个低压样本充满30槽；至少3个成功扫样才作低压降档；随后保持30点移动平均与3450/3400mV阈值；移除仅因插电将100先改99的多余路径 |
| drivers/power/supply/z1_battery_oam.h | 两路积分保留有符号小数余量，消除10s周期低于36mA时的积分死区；D5仍每7轮最多变化1%，但直接向补偿DOD收敛，不再受近零推算电流符号阻断 |
| drivers/power/supply/z1_charger.c | 首轮立即轮询；电池首次注册通知促使立即重试；ready/stopping防抢跑和退出重排，避免USB/电池通知反馈环；USB STATUS检查实际master位；拔线读battery失败时直接回退BATSNS ADC，释放临时引用；失败明确输出unavailable |
| drivers/iio/adc/mt6323-auxadc.c | 互斥读取ADC8锁存，不触发新转换或改写锁存；保留15位/7200/+8换算，拒绝2500..4450mV之外值 |
| drivers/rtc/rtc-mt6397.c | RTC零字节读为ENODATA、禁止写零；保留原厂高字节ABI与低字节/闹钟保护 |
| arch/arm/boot/dts/mediatek/mt6572-z1.dts | 源DT默认选择Z1 OAM兼容串并连接boot-ocv/rtc-fg；charger增加独立batsns通道；静态Qmax由2000mAh模板改为原厂模型800mAh；不改显示/触摸/音频节点 |

源DT之前仍只有adc-battery兼容串，OAM只由专用打包脚本对既有DTB后处理启用。本轮将源树的直接dtbs构建也接入OAM，防止“编译了修复却仍跑旧电压表”。已有打包工具若复用旧镜像的DTB，并不会自动获得新的batsns/RTC/OAM节点；后续制包必须显式使用并回读本轮新DTB。本次没有改动范围之外的打包脚本。

### RTC持久化的具体保障

- 使用blocking reboot notifier，在设备shutdown之前写入，覆盖restart/restart2/poweroff/halt正常内核重启链；charger UI的RESTART2自然经过该路径，无需改GUI。
- 先设置stopping，再同步取消OAM和状态工作，最后保存已经发布的平滑UI。**不在重启瞬间重新读ADC**，避免关机瞬态电压覆盖好值。
- 周期写仅在值变更时进行；重启/关机强制重写，即便等于缓存也提交硬件。写失败不更新缓存，后续可重试。
- 可靠OCV/有效RTC种子可以保存；只靠BATSNS回退时至少取得3次成功扫样才允许写入；未知/越界容量不会写。
- RTC provider原来已经有共享互斥、保留闹钟低字节、WRTGR提交、CBUSY等待和完整读回验证；这部分不是“只有软件缓存”的空实现。测试也注入这些步骤的失败。
- 仅有一个原厂FG字节，0作无效，1..100作值域校验。没有独立checksum/电池身份/时间戳。未擅占未验证spare位，也未用bit7编码破坏原厂/LK兼容性。值域校验不能检测恰好落入1..100的损坏。
- panic/emergency_restart或直接断电不保证运行普通notifier；周期写是此时最后的尽力状态，不将它误称为掉电原子保存。

### OCV选择与不可辨识性

ADC层先拒空、复位值、满数据位饱和及不可能电压。种子层对原始2500..4450mV范围再应用原厂USB减200mV，最终OCV需3000..4350mV。测试明确区分：**原始4080→校正3880**（供电）和**原始3880→3880**（无供电）。

校正后3880mV/60%不会再被3538mV/1%的启动压降否定。RTC59也不会因4290mV充高、3461/3582mV压降，或OCV读失败而失效。供电状态是实际CHRDET，充电状态则单独查STATUS；两者不再混为一谈。OAM电流仍由模型推算，不人为把“插USB”强行当成净充电方向。

但在合理区间里的陈旧ADC8和真正静置OCV可能数值相同。RTC59 + mode0 + 加载中的3461mV也可同时出现在热重启与换电池后启动；**没有物理上能从这几个数唯一判别的规则**。本实现选择NORMAL/KPOC连续性优先，明确接受此取舍；未知模式的双电压判断仍是保守启发式，不能冒称电池身份验证。真正可靠的换电池识别仍需独立复位/电池移除证据或受控休眠OCV。

## 三、测试与编译

执行环境使用题给五个uv缓存目录组成PYTHONPATH，命令为：

```sh
python3 -m pytest -q \
 z1a9_gpt/scripts/tests/test_z1_battery_seed.py \
 z1a9_gpt/scripts/tests/test_z1_charger_faults.py \
 z1a9_gpt/scripts/tests/test_z1_rtc_fg.py \
 z1a9_gpt/scripts/tests/test_z1_battery_persistence.py \
 z1a9_gpt/scripts/tests/test_z1_battery_start.py \
 z1a9_gpt/scripts/tests/test_z1_battery_oam.py \
 z1a9_gpt/tests/test_z1_battery_sample.py
```

结果：**28 passed in 2.92s，退出0**。C测试使用`-Wall -Wextra -Werror`；OAM长期仿真另外启用UBSan且禁止恢复。

- seed：冷启压降、NORMAL/KPOC热重启、充高、无效字节、异常OCV边界、未知模式换电池候选与不可辨识反例、UI真实低压确认/恢复/零界限。
- charger：18组C测试，含26个enable和4个watchdog故障点，生产STATUS、ADC回退、引用释放、probe/停止/通知边界。
- RTC/ADC：直接提取生产函数，全部256字节、25600组高字节SOC/低字节保持、读写/trigger/poll/readback失败，以及65536种ADC原始输入。
- persistence：直接提取生产save/flush/reboot；强制重写、缓存跳过、短写/错误重试、可靠性界限、0存1、先取消两个work再写；测试不提供重启ADC读取stub，防意外重采样。
- start：直接调用生产gab_z1_oam_start并使用真实128点表，验证不仅头文件而是实际启动选择链。
- OAM：12条三小时轨迹（seed1/59/100 × 4278/4200/3538/3400mV），最终raw/UI分别100/94/1/0；每步D5变化≤1。正负0.1mA持续3600秒、不同扫样周期、反转抵消和INT饱和/恢复均通过。
- sampler/analyzer：增加59%保留值在3759→4290→3461→3582mV轨迹的原样记录用例，不从瞬时电压发明SOC。

未改`health/charge_ui/z1_charge_ui.cpp`及display/--sample代码。额外用`c++ -std=c++17 -Os -Wall -Wextra -Werror`构建现有`test_charge_ui.cpp`，宿主回归输出 `charge screen, LK boot modes, USB removal and power-key policy passed`。没有重新产出Android UI ELF。

最终ARM构建（退出0，四个CC和Z1 DTC均实际执行）：

```sh
make -C fork_linux ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- -j4 \
 drivers/power/supply/generic-adc-battery.o \
 drivers/power/supply/z1_charger.o \
 drivers/iio/adc/mt6323-auxadc.o \
 drivers/rtc/rtc-mt6397.o dtbs
```

日志 `/tmp/codex_battery_build.log`、`/tmp/codex_battery_tests.log`。编译无warning/error，两仓diff --check退出0。配置未改、未设置LOCALVERSION；`include/config/kernel.release`读回`7.0.0-rc7-z1+`。涉及的结构仅为电池驱动私有状态，没有修改导出内核ABI或外部模块。

## 四、归档和复现资料

改前备份：`bridge_backups/pre_fix_battery_20261129/`，按相对路径保存，已有文件不覆盖。既有 `bridge_backups/pre_fix_20261129_173530/` 未写入。

最终归档：`bridge_backups/products/products_battery_fix_final_20261129_175957/`，含四个.o、Z1 DTB、配置、kernel.release、SHA256SUMS、构建/测试日志及详细取证说明。

| 最终产物 | SHA256 |
|---|---|
| generic-adc-battery.o | 7a58c7761a63f7b1fb02bb83d686f8bb8a68a953e5c146fd369012908c4a5d48 |
| z1_charger.o | d4f23812f52520f0aa0594b197794762ba1bbcee1e6f84b474228a0fb39978b7 |
| mt6323-auxadc.o | 07e0fb09d69cac7dcf44980c5b5d01f14a3e786d6553046217cf03959131b5fa |
| rtc-mt6397.o | 070a747ae18680666c387b749d4528c714db670024e7c0d612f2035861eb144b |
| mt6572-z1.dtb | d16feeeca7d18ebd6ce58d8349b8afba7d34fd8a625ff872c984dfcc9693e30b |

新增/更新的项目文件：`scripts/tests/test_z1_battery_seed.py`、`test_z1_charger_faults.py`、`test_z1_rtc_fg.py`、`test_z1_battery_persistence.py`、`test_z1_battery_start.py`、`test_z1_battery_oam.py`，以及`tests/test_z1_battery_sample.py`和本报告。

## 五、仍待板级验证及已知限制

1. 记录完整复位矩阵：拔USB按键启动、插USB关机充电、charger-normal、Android reboot/poweroff、真实断电重启。新seed日志同时给出原始boot-OCV、校正来源、BATSNS、RTC、LK模式。观察59/60%跨重启连续性，不能拿旧#174替代新代码验收。
2. 在重启前后读取RTC_AL_HOU高字节及低字节，验证WRTGR后值实际进入保持域、LK是否修改、供电中断后如何清零；确认闹钟保持正常。正常重启保存错误会明确报警，不静默声称成功。
3. 已知真实换电池/RTC失电与热重启分别测试；NORMAL/KPOC下无法仅凭当前信号可靠区分换电池。本轮保证无效字节失效和合理保留值不被瞬时电压误杀，不能保证所有陈旧但合法值被识别。
4. 拔线时battery未注册/ADC失败/正常注册分别核对日志；不得再把`-ENODEV`打印成真实0uV。独立batsns回退需使用本轮DTB；旧DT仍可工作但失败会输出unavailable。
5. 用实际CHR_EN/CSDAC_EN和电池端电压/电流核对启动前几秒：ONLINE反映线缆、STATUS反映实际使能；缺温度读数时仍禁止充电。原有硬件CV4.2V、OV4.3V、450mA、4s watchdog以及KPOC策略未放宽。
6. **真实充满仍是独立标定缺口**：原厂OCV表的满点4278mV，而当前CV4.2V，模型静态4200mV最终94%。本轮修复算法卡死，但没有伪造4.2V即100，也没有提高CV。需要可靠终止状态/实测充电电流及本机电池特性后，才能定义真实100%和FULL；未验证的CV比较位不能冒充终止信号。
7. TEMP仍是现有固定250（25°C），不是实测温度；原厂也有强制25°C gauge路径，这不证明本机充电软件温控已标定。需要NTC实测表。本轮没有把温度占位当作新温控修复。
8. 长期模型测试证明数值收敛与积分正确，不证明实际SOC精度；Qmax800是原厂模型参数，电池老化/实际容量、负载内阻、挂起期间能量变化仍需实测校准。resume丢弃无法由单个电压代表的长时间间隔策略保留，不能声称休眠电量已测准。
9. 下一次制包须重新链接内核并使用本轮DTB，检查6MB、appended-DTB、initrd边界和最终运行对象。这里只编译了用户要求的对象/DTB，现有zImage/boot.img不自动包含本轮修复。

报告同时保存为 `/tmp/codex_battery_report.md` 与 `z1a9_gpt/docs/Z1_BATTERY_FIX_20261129.md`。
