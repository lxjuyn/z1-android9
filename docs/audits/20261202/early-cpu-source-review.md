# CPU-only stage 早期限频独立审查

审查日期：2026-12-02。范围是下述哈希固定的 stage 与对应行为测试（接手时未提交，主会话可随后入库），
不操作 Z1、不修改实现、不构建/刷写镜像、不提交 Git。
补充复现只在临时普通文件上执行提取的生产函数/CPU片段。

**结论：最终冻结版本可进入离线候选打包，未发现遗留的新增阻塞项。**
这不是目标设备启动、供电、温度或性能验收；放行只限下述文件哈希。

| 输入 | SHA256 |
| --- | --- |
| 当前 scripts/z1deploy/z1stage_boot.sh | `3f9abfb620dcb3214202fd8b7ef7c7571a99cd990610c4ea1e58094a33159343` |
| 当前 scripts/z1deploy/test_z1stage_boot.py | `a908e6da3fca2a64f3e4c242562e506569ef6b45b106426f8065cb3b6493ddb1` |
| 适配提交919bb89中的旧stage / #181 实际stage | `3b0f12a04d4f8d8dc062759eff65128a04acafb138c20970815415719f122600` |

最后写报告前再次核对两文件及 implementation-evidence.json，哈希一致。
后续若修改实现或测试，须重新核验，不能沿用本报告放行。

## 1. 修改范围与实际生效阶段

- 新增 `CPU_CAP_KHZ=1001000` 与 `early_cpu_cap()`，stage279–336；
  只在默认/`--storage-only` 分支、storage_ready置0及 `prepare_fs()` 前调用（342–347）。
- 实际 #181 的 `packed/init.z1.rc:6–11` 先 `mount_all /fstab.z1`，再exec
  `z1stage_boot.sh --storage-only`。因此新cap在 **stage自己的fsck前**，
  并不在init mount_all内的fs_mgr fsck前；也未覆盖更早的LK/内核启动窗口。
- `packed/init.z1.rc:36–40` 的post-fs-data再执行 `--skip-storage`。
  本轮没有修改这两段init。后续打包须保证确实使用这份两阶段rc，
  不能只把stage文件放进另一个未知调用顺序的ramdisk就声称时序相同。
- 独立按字节还原新helper/call并替换回旧CPU块后，整个stage与提交919bb89中的旧版逐字节相同。
  从原GPU注释起至文件末尾的共同SHA为
  `38260fa41fe978682e243a1615c77cfffe0fef9261c259e94023306d25dba759`。
  GPU/PM/充电/BT、存储修复与安装策略没有被此CPU窄修改写。

“仅CPU max变化”指相对旧stage的策略差异：早期helper只写max，
保留当时floor/governor；后段依然会执行原有806MHz floor、schedutil和2000us
rate-limit策略，而非整个脚本从此不再写min/governor。

## 2. early helper 的门禁与副作用

285–294先确认cpufreq目录和1,001,000kHz档位可见；缺节点/不支持会标
unavailable/unsupported，返回1且不写频率。296–313检查原min/max/governor读取状态，
拒绝空串、非数字、超长数、min<=0、min>max或min>cap。

314–321使用 `min(读到的原max, 1001000)`，原max更低时不写max。
只向 `cpu0/cpufreq/scaling_max_freq` 写入；没有新增voltage/regulator、GPU、
runtime PM、充电器或 `/data` 文件写入，没有新增sleep/等待循环。
观测性副作用是既有set_prop/log通道。原cap写失败返回1，不宣称ready。

323–328读取三项实际值并同时核对cat退出状态与内容；max不等于目标、
floor/governor发生变化或读失败均不ready。
成功标记仅说明该次读回窗口：它不锁住其它actor，也不能保证未来无人再写策略。
“不提升更低上限”是对已读策略快照的行为，不是跨进程原子CAS承诺。

调用点的 `early_cpu_cap || :` 是明确的尽力而为：cap失败后存储gate仍继续。
因此不能把storage_ready=1或最终stage ready当成cap一定已生效；板测必须另外读
`z1stage.cpu_early`及实际频率节点。若max写成功而后续读回失败，它可能已经变为1001MHz，
但仍标failed；实现没有为了回滚而提高上限，这一点符合当前窄修边界。

## 3. 后段不会恢复1300MHz，失败读值不再引发写策略

749–765保留原806MHz/schedutil支持检查，使用当前max与cap中的较小值。
读取失败、空/非法/超长max转为0，`>=806000`门禁阻止全部后续CPU写入。
原有更低max（如806MHz）保持，不会被写回1300MHz；更低于806MHz时不强行抬高
以迁就原floor。成功路径仍核对三项读回状态与值后才标cpufreq ready。

本窄修不修订原rate-limit功能与其观测性日志，也不证明该值是最佳性能设置。
GPU performance416MHz仍与#181一致，不能把本候选描述为同时启用了GPU ondemand或5s PM策略。

## 4. 审查发现并已关闭的两个缺口

### 正确输出文字不能代替成功读取

第一版冻结 `f5fb7ae...` 的early三项readback和late原max/readback只比较
`$(cat ...)`的字符串，忽略cat非零退出。评审在临时文件上用真实生产片段复现：
cat输出匹配的1001000后返回5，early仍标ready；late读取原1300000后返回5，
仍改max/min/governor并标ready；late读回同样会误ready。

作者补退出状态门禁，并用 `readback-old-red.log` 对旧版跑3个测试方法、7个故障点，
全部产生预期失败。最终3f9版本关闭该问题。

评审另在Host dash与同款Android mksh/QEMU各独立复现三条故障路径，结果一致：

| 注入点：正确文本同时rc5 | early/late返回 | ready | fake max结果 |
| --- | --- | --- | --- |
| early写后读回max | 1 | 无 | 1001000（已写，但不确认ready） |
| late原max读取 | 0（外层继续） | 无，cpufreq failed | 1300000（无CPU写） |
| late写后读回max | 0（外层继续） | 无，cpufreq failed | 1001000（不虚报成功） |

Android runner为 `unshare --user --map-root-user --pid --fork qemu-arm -L
out/z1_recovery_20261112_233945/android_shell_check/root <同目录>/system/bin/sh -c <片段>`；
shell SHA固定为 `77fe8e17219ddd2b8387df84fdede19b30ecf705491a47b66224cb57782d6fe8`。
所有文件目标均为临时普通文件；不向主机或Z1的CPU/PM节点写入。

### 行为测试不得落到主机真实sysfs

初版frequency fixture只替换CPUF和GPU路径，却遗留两条真实host
`/sys/devices/system/cpu/cpufreq/.../schedutil/rate_limit_us`。有写权限时测试有副作用风险。
最终测试324–327已将两条路径映射临时目录，并断言片段无 `/sys/`；
486还核对fake rate_limit_us确实被原有代码写为2000。缺口已关闭，生产策略未因此改变。

## 5. 测试覆盖与剩余边界

复核 `new-green-final.log`：最终55项通过，13.046秒，无skip。
与本修改相关的测试实际执行生产函数/分支，覆盖：

- 整个storage-only脚本证明cap ready日志在storage gate与stage e2fsck前；
  缺cpufreq仍显式报告unavailable且原存储流程正常。
- 原更低max、缺广告档位、空/非法/超长/不可读原策略、写失败、并发governor变化。
- early成功后再跑后段仍保持cap；后段读取失败/畸形值不写CPU。
- 七个“匹配文本+读取rc8”故障点；Android mksh的全脚本语法检查，
  两条正常early路径及一条读回错误路径。

这些测试不是只检查源码字符串，但仍是普通文件/命令stub模型；
不模拟真实cpufreq QoS、热管理竞态、电压转换、电源峰流或系统服务负载。
评审没有把旧的52项绿当作最终门禁，也未重跑整套55项；
独立复现与最终测试日志/源码交叉核实构成本次结论。

打包者仍须在新目录固定3f9/a908输入并反解确认早期调用、后段cap、原init时序、
GPU/其余cpio及DT变化白名单；旧f5fb候选不得混用本报告。
板上还须在bootanim/BT前读回真实policy，确认持续越过boot_completed及稳定性，
然后再评价它对复位、启动时间和稳态帧率的作用。现阶段不声称根因或实机修复已完成。
