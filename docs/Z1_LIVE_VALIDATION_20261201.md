# Z1 串口热更新验证（2026-12-01，进行中）

用户已恢复任务并明确授权自行串口调试/热更新/迭代，设备接充电器，之后由用户停止操作。旧暂停交接是历史快照；本记录描述恢复后的实机变化。

## 现场与证据

唯一UART capture：`mainline_recon/z1_boot_mainline_20261201_163529.log`；详细请求与回读材料：`mainline_recon/live_validation_20261201_163644/`。CH340 by-id，921600；主机镜像标注不是设备hash读回证据。实际Linux banner仍#178。此轮没有刷boot/system。

开始时先捕获离线充电→按键软件重启→Android完成启动，后续又有早期充电模式重启。用户说明曾人工按键/插电，因此不能把这些全记作自发复位；独立分段在 `independent-reset-review.md`。随后约定用户不再操作。

root现场：Settings仍为 `a9f8d0c286bf0ca40928ff4c42adeed238099da71aaa3b3cc6898b5035f3bda4`；旧HAL三别名均 `3fc2d96e91d57ff6ddeef7374700f16f4e74de926c85249bb96620a0f7c7c435`。rootd可用。基线电池状态Charging、USB online1，读取一次电池4207000uV/92%，TEMP250仍是假定值。Android日期落在10月，与主机12月不同，关联日志以boot段/uptime/请求receipt为准。

旧z1push长脚本校验失败，未dispatch该失败请求。转用 `scripts/z1deploy/z1_uart_hex.py`，逐块hex+SHA校验。有些回执因UART插入字符/内核日志而解析失败，已通过只读od回收结果，不能盲重放有副作用的命令。当前工具反复读取旧out.txt会放大UART流量，另有窄范围改进在验证。

## 声音页与安装器实机缺陷

旧APK打开声音页，crash buffer实测：`AudioSwitchPreferenceController.findActiveDevice(int)` 在[0x39] v4 Conflict，导致MediaOutputPreferenceController类校验失败。这与原6KiB补丁针对的错误吻合；不是靠改smali构造函数寄存器就已经解决的另一个问题。

封存安装器的 `hash()` 与Android mksh R56默认别名碰撞。现场 `alias hash` 为 `\builtin alias -t`，`h=$(hash filename)`为空，而同样定义为file_sha256会运行。旧status因此能输出sha为空仍exit0，prepare则拒绝旧APK并未改live文件。不能将空值误记为APK已经损坏，也没有证据把这个空值直接归咎awk。

修复 `scripts/z1deploy/speaker_settings/install_sound_fix.sh`：函数/调用改file_sha256，校验工具返回与64位hex，status获取失败会退出；去掉hash/label/space的awk依赖；原子替换空间按完整源文件ceilKiB+4096计算。新增真实文件故障测试，Bash共10项通过；同款Android mksh SHA固定的QEMU测试4项通过，覆盖默认alias、状态、错误、空间与变量作用域。heredoc需可写TMPDIR，板端显式用 `/data/local/tmp/z1stage`。

另观察到snapshot的复杂HWC awk解析真的SIGSEGV，crash buffer有awk_execute堆栈。这是独立问题，不能用它解释hash别名问题，也不能把它当SurfaceFlinger本身崩溃。

## 已发生的热更新与回退

staging：`/data/local/tmp/z1stage/soundfix-20261201-live/`。

- `Settings.soundfix.z1pt` SHA已读回，helper SHA为5572f6b4…；最新版安装器以 `install_sound_fix_v2.sh` 单独上传，保留封存脚本。
- prepare成功，已备份原APK到 `state/original.apk`，生成 `state/candidate.apk`，SHA精确为 `a738dd209e3acbf929d8c4c34c2080c83afac3cc93849baf812b8641dbaf7af3`。
- `/system`报告56504KiB可用，inode尚余54867。真实同目录copy仍报ENOSPC；临时件被trap清理，原磁盘APK未替换，已恢复system只读。df读数不能代替真正写入成功，原因仍待查。
- 采用临时bind挂载已校验candidate到 `/system/priv-app/Settings/Settings.apk`。源文件设0:0、0644、system_file；root回读live新SHA及元数据通过，shell独立回读新SHA也通过。这不是持久落盘安装，重启将回到旧APK。
- force-stop后重新打开声音页，`ResumedActivity`已为 `Settings$SoundSettingsActivity`，新清空的crash buffer当次无VerifyError；尚在进行可见性、多次开关与音量模式验证。

bind试验撤回（与后续其他改动分开）：先停止Settings，再以root执行 `umount /system/priv-app/Settings/Settings.apk`，读回旧SHA，重新打开Settings。不要对bind目标执行旧installer的rollback来替换底层文件；此阶段底层文件根本未变。`state/original.apk`和candidate都需保留到验收结束。正常重启也会撤销该挂载，但本轮不为此盲重启。

## 卡顿初始快照与未完成项

uptime696秒快照：load1=0.23，可用内存708924KiB，CPU约154%/200% idle，CPU cooling state0，CPU thermal读50200m°C；当前I/O PSI avg10为0，但avg300 some6.96/full4.32，累计I/O等待明显。属于启动阶段I/O影响线索，不能据此宣称唯一根因或卡顿已修。

CPU当前min806/max1300MHz，GPU performance416MHz。旧#178 thermal尚未用上一轮新候选，温度值仍需按校准边界看待。后台有WMT/BT reset/retry活动；不在基线尚未配对时同时改radio/CPU/HAL。

待完成：声音页可见控件/反复打开/模式切换；帧统计与受控滑动；区分启动编译与稳态渲染/IO；处理复杂awk诊断崩溃；系统原子安装空间问题及持久化；音频HAL/真实物理耳机与音量；充电/电池/冷开机/TF/基带等旧交接事项继续保留未完成状态。


## 17:07后续：解锁期间再次复位，当前需重新进入Android

在用户已明确停止操作的阶段，发送wm dismiss-keyguard、等待2秒、读取焦点、uiautomator dump。日志19631行仍显示StatusBar，1408.868秒出现IUsbRestrict请求，1408.951秒最后binder消息后即PWRAP/Preloader（19669行），RGU STA0。无可完成的请求receipt，未获取UI XML。不能声称声音页已经完成可见/开关实测，也不能把最新复位归咎某个最后打印的binder或Trust接口。

这是本轮在供电/用户动作已说明后由软件发起解锁的失败样本，仍有解锁音效、GPU/UI负载、供电等候选因果。新boot回离线充电mode8，LK充电保持逻辑仍出现；此时无Android shell，已请求一次实体电源键转正常启动。此前Settings bind已随复位撤销，底层APK仍旧版，state原件/candidate留在data。

下一轮最小对照：待正常Android服务就绪，先记录并关闭lockscreen_sounds_enabled（保留原值），保持其它软件/频率/供电不变，再做同样解锁。不能同时切HAL、CPUcap与亮度再声称音效因果。若静音仍复位，优先补渲染/电源边界；若稳定再单独比对音频运行阶段。当前真实物理电池端电压未测，不用OCV差值推导UVLO。


## 主机串口结果通道修订（尚待新轮实机请求）

`z1_uart_hex.py` 已改成轮询有界首行receipt/末尾完成状态，不再反复回传旧out.txt；完成后固定文件inode，以一次hex回读并校验前后SHA、实际字节SHA及receipt/trailer。保留一次dispatch、严格marker和默认等待，超时仍不重放。21项真实PTY回归通过，含大旧结果、w字节损坏、4MiB边界、结果/捕获变更与截断。归档 `bridge_backups/products/products_uart_root_receipt_20261201_171316`。此时设备仍在离线充电，新版本尚未执行设备请求，勿记为板测通过。


## HWC快照过滤修订与新小包

仅将 `scripts/diag/z1_snapshot_20261201.sh` 的SurfaceFlinger复杂awk过滤改为POSIX shell+grep，严格字段白名单/单metrics行/数字字符串；其余proc采集和CPUcap策略未动。19项实际shell测试通过（含长64位数、错误字段、隐私、复杂awk禁用与真实8秒timeout），新脚本SHA `0534a03a605f15175c6faac0dd5d00038dfd4ee5f9750b34149bf2c2f7c1fe1c`。尚未上传运行，旧data中的snapshot仍是旧版。

新版小包：`out/z1_live_hotfix_20261201_171542`；副本 `bridge_backups/products/products_z1_live_hotfix_20261201_171542`。它包含修订工具、同一Settings差分与helper、当前状态及下一轮静音对照/恢复脚本。两份音效脚本仅本机准备，未发到板，锁屏音效值还未改变；也没有改变HAL、CPU策略或亮度。旧封存包不覆盖。
