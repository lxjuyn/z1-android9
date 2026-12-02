# Z1 串口迭代：早期CPU候选与小文件修复（2026-12-02 21:20）

本篇接续 [Gemini核查与交接](Z1_GEMINI_REVIEW_HANDOFF_20261202.md)。用户继续要求修复开机卡顿、自动关机及其余bug。**这些用户现象尚未验收通过。** 本轮完成三项源码修复、离线验证和候选打包；没有刷boot/system，没有向设备部署热修复。

## 实机通道现状

- 20:58:52启动唯一CH340 capture：`mainline_recon/z1_boot_mainline_20261202_205852.log`，921600，1800秒，脚本PID74290、exec session23309。本篇只描述观测时状态，过期后必须查进程/文件结尾，不能沿用PID/task号当存活证据。
- 20:59一次直接console只读frame无完整回执，未上传/data、未投递rootd。21:18:11–14适配器掉线重连，再做一次只读探测仍无回执；日志仅capture元数据，无Z1内核或shell输出。不能据此确定设备开关机状态。
- 21:15:15以root启动`mtk.py printgpt`，共享`/tmp/z1flash.lock`，900秒期限；exec session76140，实际后端PID91499。仅查询分区表，无erase/write/fsck命令。21:19观测仍在等待Preloader，未识别设备、未取得表。闲等`Handshake failed,retrying`不是已发生写盘失败。
- 手工接线状态问题已向用户发出，尚未取得具体状态。先起监听后通知接线的偏好仍有效；下载线用主板后置USB，串口线保持。当前监听是只读查询，不是刷写。

## 已提交、已推送的小修复

| 提交 | 修复 | 验证与边界 |
| --- | --- | --- |
| 00f6c51 | `scripts/gpugate/z1_gpu_watch.sh`仅lima_errs：零匹配不再产生两行0；读取失败/错误输出返回单行数值，避免daemon算术退出 | Host和同款Android mksh/QEMU共22项通过，无skip；旧版同套测试跑红。读取失败返回0只是接口兜底，不证明GPU无错误。trip/标记/重启/GPU策略未改 |
| 919bb89 | 刷写结果解析器区分初始化闲等重试与DA/I/O后的故障；支持本机真实`Preloader`独立行及LIB格式；同步根tools与仓内scripts | 两处各33项：32通过、1项可选历史硬件日志缺失skip；旧版16处断言失败。仅mock和真实日志格式化测试，未实际擦写 |
| 4241543 | stage最早storage入口施加CPU上限1001000，后期CPU块不再恢复1300000；所有相关新策略读/回读检查命令退出码 | 55项通过，含Android mksh语法与行为、部分有效输出但read失败故障；不写GPU/PM/充电/BT。上限实验不能当UVLO根因修复 |

适配仓分支 `work/driver-recovery-20261110-215207`；内核仍d9567e659，本轮没有修改内核。其余历史脏文件保留，不能整树add/reset。

GPU watch小文件包：`out/gpu_watch_hotfix_20261202_210701/`，含原件回退和manifest；目标`/system/bin/z1_gpu_watch.sh`。源镜像中旧SHA `0acc7199dd55b3f154c29b9ecc29689cf7d7282f502abcc6892b71e215dd342e`，修订SHA `37afd5201c991f01ad0adec07f491a422584361df1b056839a3e64904db81451`。尚未部署；不能拿源镜像旧SHA代替现场读回。实际热更新须先确认root与挂载健康、核旧SHA、保存回退及元数据、同目录原子替换，再明确重启z1_gpu_watch。

## 最终CPU-only候选

`out/z1_cpu_earlycap_20261202_211703/package/boot.img`

- 6215680 B，距6MiB上限75776 B；SHA256 `575629b59614b9497bbb5ef6dd53208c8abfbb8e35c00d007b60872074b9b10f`。
- 基线是已刷#181 `7d9276a81b4c399cc4803c0b2d15a35facd133807cde9627ecdb6cc9718bff87`；**内核编号仍#181**，不能靠banner区分新旧。
- cpio仅替换`z1stage_boot.sh`，最终SHA `3f9abfb620dcb3214202fd8b7ef7c7571a99cd990610c4ea1e58094a33159343`，类型/权限/属主保留。DT唯一变化initrd-end为`0x842c7039`。
- CPU早期仅降低max，保留当时min/governor；已有更低max不提升，失败明确标记，不声称已保护。后期原806000 min/schedutil/2000意图保留，max不超过1001000。
- **时间边界：在stage自己的prepare_fs及后续post-fs radio/bootanim等动作前；不覆盖此前init mount_all内部fsck或内核阶段。** `storage_ready=1`不等于`z1stage.cpu_early=ready`，早期cap失败不会阻止原storage流程。
- GPU块及文件末尾与基线逐字节不变；HWC/audio/charger/rc/fstab/晚期pm_guard都不变。#181原有晚期B脚本仍可能在boot_completed后改GPU，实验必须与同#181对照，不宣称整轮GPU恒定。
- rollback.boot.img精确等于#181，属于已知有问题的回退件，不称稳定版。若后续刷写，必须明确传此第三参数，不能再把实际回原厂与包内回#181混为一谈。

builder双构建逐字节一致；独立struct/zlib/newc/FDT/ARM/XZ解析通过，未使用builder解析器。代码review与包review均离线通过，**未刷、未板验，不保证消除卡顿或复位**。system仍为已刷64f79122…，本候选不需要再刷system；GPU watch修复不在此boot里，保持单变量。

此前 `out/z1_cpu_earlycap_20261202_211115/` 的70440b41…包已撤回，见WITHDRAWN.json。独立审查发现读命令可输出正确值但返回非零仍被标ready，已在新3f9代码修复并以旧版红/新版绿复核。另修测试fixture未替换绝对/sys路径的隔离缺口。旧产物保留取证，不能部署。

## 维护与数据保全

只读维护boot `out/z1_fs_maintenance_20261201/package/boot.img` 已补齐最终独立二进制报告 `mainline_recon/maintenance_final_audit_20261202/REPORT.md`；无集成blocker，仍未板验。它使用旧#178内核，自动不启动Android、不挂data/cache、不修复；新system的sh/linker七件依赖已重新提取匹配。维护程序提供root shell，不是权限沙箱。

12月1日/data错误仍未闭环；后续启动已多次回放journal/fsck，不能再声称保留了当时原盘。当前尚未导出已核验的完整p6。先在现机分区表/容量与ext4几何配对后保全当前状态；故障再现时先存现场，不在挂载data上写fsck、强制remount或格式化。CPU候选是正常Android包，仍会执行原journal/fsck/stage路径，不替代只读维护。

## 下一步实机验收

1. 取得设备状态/串口回显或下载连接，先只读核boot_id、uname、挂载/emergency_ro、供电与实际库SHA。当前无回显不是已知系统健康。
2. 若可以在健康Android中热测，复用 `scripts/diag/z1_cpu_cap_20261201.sh` 的同boot恢复机制；其默认状态目录在data，不能在data异常时直接用。选择/dev内tmpfs仍需核真实挂载与root，不能跳过检查。
3. 若需要从启动阶段对照，使用最终575629b5候选；先完成数据保全/回退准备，先起唯一下载监听再通知用户接线。反解/源审查通过不等于已经部署。
4. 核 `[cpu-early: ready]`、`z1stage.cpu_early`与实际max/min/governor，确认在radio/bootanim前和后续均未被覆写。再看是否稳定越过boot_completed及多次解锁/开应用；发生复位保留精确时间边界，不只看最后一行判因。
5. 稳定后验声音页可见控件与高音量、HWC帧时间/CPU/copy_skipped、亮度与开关屏、充电/电池/冷开机。TF/GPS/基带未实机验收事项继续保留。

原始证据：`mainline_recon/live_iteration_20261202/`、`early_policy_20261202/`、`flash_parser_phase_20261202/`；备份与关键产物按各目录ARCHIVE_PATH保存。最新候选路径提示 `out/Z1_CPU_EARLY_CANDIDATE_LATEST.txt` 仅作定位，不能替代manifest、review和实际SHA。
