# Z1 只读维护 boot 最终二进制集成独立审查

时间：2026-12-02。结论：**OFFLINE_BINARY_INTEGRATION_PASS_NOT_BOARD_TESTED**。
在本报告范围内没有发现二进制集成 blocker。没有运行设备、串口、ADB、下载器、挂载、
fsck、修复或编译；没有修改任何输入源码、镜像或库。新增文件仅为本目录审查脚本与证据。

独立脚本 `audit_boot.py` 只使用 Python 标准库 struct/zlib/ELF/FDT/newc 解析，
未导入项目 builder、打包器或解包 helper。检查 system 内容时只运行不带 `-w` 的
debugfs cat/stat，将结果保留在内存或本审查目录。执行命令：

```sh
python3 mainline_recon/maintenance_final_audit_20261202/audit_boot.py
```

结果见 `audit.log`、`results.json`。assertions 是结构检查条数，不是同数量独立测试用例。

## 输入与结论范围

| 对象 | SHA256 |
| --- | --- |
| 原 #178 `out/r7_boot_hotfix_20261130/boot.img` | `eee33a8babca3b24035cd42fe07c3d0a0be370d97370fd4c4415e43e7af2d268` |
| 维护 `out/z1_fs_maintenance_20261201/package/boot.img` | `4d9f80fda13826b1e48124e2dd03ed0966ca09aed733e6e6e470f6b1fe077427` |
| 已审维护 ELF `out/fs_maintenance_init_20261201_193633/z1_maintenance_init.arm` | `b81f7e7545d8ba50fa097c3c4e264174660556d153a93b1df31bd6ab05a32d73` |
| 当前已刷 system 的源镜像 `out/z1_next_candidates_20261202/system_soundfix.img` | `64f7912217a619476d539e4e76f8a92a24db616670f00330632c08c527b6fee1` |

以上均由本轮实际读取文件计算，不依靠文件名或仅相信 manifest。system 源镜像匹配不等于
本轮重新读回了设备分区；历史设备刷写证据仍应参考对应刷写日志。

程序逻辑、BLKROSET 与只读 mount 约束的既有独立审查为
`mainline_recon/live_validation_20261201_182629/maintenance-review.md`。
本报告补它明确未覆盖的最终 boot 集成，并重新核对新 system 中的 shell 依赖。
未重新运行该报告的 host/ASAN/QEMU 程序测试，也没有把其测试宣称为板验。

## Android / MTK / zImage 边界

维护镜像 6,234,112 B，小于 bootimg 6,291,456 B 上限，余量 57,344 B。
Android magic 正确、page=2048、无 second、无独立 DT 区；镜像总长与各段对齐计算完全一致，
kernel/ramdisk 尾部 padding 均为零。Android v0 ID 用两个原始 MTK 段及空 second 的长度
独立重新计算 SHA1，旧/新两包都匹配。

| 项 | 原 #178 | 维护包 |
| --- | ---: | ---: |
| Android kernel_size | 4,343,428 | 4,343,428 |
| MTK KERNEL body | 4,342,916 | 4,342,916 |
| Android ramdisk_size | 1,860,857 | 1,886,737 |
| MTK ROOTFS gzip body | 1,860,345 | 1,886,225 |
| ARM zImage | 4,321,792 | 4,321,792 |
| appended DTB | 21,124 | 21,124 |

两个 MTK 段都有正确 magic、KERNEL/ROOTFS 名称和“body长度+512=Android段长度”。
KERNEL 头与 zImage 原字节不变；zImage SHA 为
`a349c3dde4685ec58d17f96982cbe7c96e0af08db2b5fec472b6ccbad0c3e952`。
ARM 头 magic=0x016f2818、start=0、length=4321792，正好在其末尾紧接 FDT magic，
没有误把独立 DT 当 appended DT。MTK ROOTFS 头仅长度字段变化。
Android header 除 ramdisk_size 和 ID 外完全保持旧包字节，加载地址等均未改变。

`package/zImage`、`appended.dtb`、`rootfs.bin` 与本轮从 boot 内独立提取的字节逐件相同。
`rollback.boot.img` 与原 #178 完整逐字节相同。它仅是已知基线回退件，不代表稳定验收版。

## DT 差异、RAM 与入口

FDT v17 的结构、字符串和 reservation 块均有边界检查。节点/属性集合、顺序及所有
属性字节都保留，唯一不同是 `/chosen/linux,initrd-end`：

- 旧值 `0x842c62f9`；新值 `0x842cc811`。
- 把维护 DT 的这四个字节恢复为旧值后，整个 DTB 与旧包精确相同；不只是 DTS 文本相似。
- initrd-start 固定 `0x84100000`，新 end-start=1,886,225，精确等于新 MTK ROOTFS gzip body。
- DTB 新 SHA 为 `cc3936330d2b9c823b7cc7ffca45d86ee25fba38107ed6f98d359c632a21cb2c`。

该范围完整落在 DT 宣告的 `0x80000000..0xc0000000` 1GiB RAM 中。
memreserve map 不变且不重叠；还独立核对三个静态 reserved-memory：CONNSYS
`0xbe000000+1MiB`、ramoops `0xbe200000+1MiB`、framebuffer `0xbf400000+12MiB`，
均未重叠。原 eMMC 1-bit/25MHz、充电/RTC/显示配置等属性因全字节逆差检查而保持。
这些是 DT 的静态边界验证，不等于现场测过 LK 实际加载或 ARM 动态内存布局。

实际有效的 DT bootargs 保留唯一 `rdinit=/sbin/z1_charge_ui`，以及
`console=ttyS0,921600n8`。Android boot header 中的历史 cmdline 也原样保留；
本审查遵从本设备已证实的 DT bootargs 启动链，不将 header 内的 rdinit 当实际入口。

## gzip / cpio / PID1

两个 ROOTFS 都是完整单 gzip stream，无未消费数据或额外流。newc 92条记录（含 trailer）
的名称、顺序不变，每条有界且 padding 为零，名称唯一且无绝对路径/向上遍历。
只有 `sbin/z1_charge_ui` 内容变化；它除 filesize 外的所有 newc 数值 metadata 均保持。
其余每条 record 的原始 header/name/padding/payload 字节精确相同。

新记录 390,300 B，内容与已审 ELF 字节相同；mode=`0100755`、uid/gid=0/0、nlink=1，
不是缺 S_IFREG 的坏类型或仅保留权限位。原 Android `init` 仍保留原字节，
但不再是 DT rdinit 选中的程序。

ELF 为 ARM ELF32 little-endian、ET_EXEC、flags=0x05000400、entry=0x109d5，
entry 落在可执行 PT_LOAD 段；没有 PT_INTERP、PT_DYNAMIC 或动态库依赖。
由此不存在先依赖 system 动态链接器才能启动维护 PID1 的集成缺口。
结合既有源码审查，成功作为 PID1 执行后的自动路径保持 Android 停止、p5/p6不挂载、
p4块级只读后ro+noload，错误进入HOLD。这里不替代板上“真正成为PID1并接受命令”的验证。

## 新 system 的 shell / linker 依赖

本轮对新声音页 system 的七个文件逐件 debugfs cat，与原审查对应 QEMU guest
`out/z1_recovery_20261112_233945/android_shell_check/root/system/` 逐字节相同。
同时独立解析 ARM ELF PT_INTERP、DT_NEEDED 并闭合依赖；没有只依赖旧大镜像的结论。

| system 路径 | bytes | SHA256 |
| --- | ---: | --- |
| /bin/sh | 236208 | `77fe8e17219ddd2b8387df84fdede19b30ecf705491a47b66224cb57782d6fe8` |
| /bin/linker | 1158396 | `5c5fe06f27863ab09033eeb8c569920e629135967ed53a4917075e911622653f` |
| /lib/libc.so | 846112 | `aaf22ecf77cfc7d1a24f3a7e959332c93dd9856e6d2b20d173a12d15b5c2378c` |
| /lib/libdl.so | 5976 | `0d49919e90a65a66778c871bb9cc80714481acc2c0b96346a619c485f605eedd` |
| /lib/libc++.so | 636332 | `f39a96786eb89e3b8a1a2e5f4c148aec84e4c005030a9a1f47fd3ab3b3d3cffd` |
| /lib/libm.so | 140780 | `56d38deffcb7de421cf8c74907128f95b6e626dd76027343c70d5d3815e7a184` |
| /lib/ld-android.so | 5448 | `18b959130068718e14b8aa1e8b6fe59f5a9378cc11ff65965134ce4d4521f982` |

shell解释器精确为 `/system/bin/linker`，NEEDED为libc++、libc、libm、libdl，
其递归依赖限于表中五个库；linker无DT_NEEDED。七件inode都为regular、owner0；
sh/linker为0755。两可执行文件group为2000（shell），这不是错误，不要求其group必须0。
完整inode原输出保存在 `system-shell-inode-stats.json`。本报告未验证每个外部shell工具，
也没有执行新system的板端shell或重新运行QEMU交互会话。

## 板级与后续操作边界

此包仍是未板验维护候选，使用原 #178 内核，不含后续 MMC/充电/thermal修复；
它也不包含新声音页/HWC“稳定运行已验收”的保证。
实际启动还须确认：串口波特率/控制终端、BLKROSET支持及mount输出、p4/p5/p6现场身份、
system可读且linker运行、HOLD输出、shell命令和退出重生、充电连续性。
READY仅说明setup完成，需看到提示符并完成只读命令才算交互通过。

程序提供root shell，操作者仍能主动写盘；它约束自动路径，不是权限隔离沙箱。
data/cache未挂载不等于已做好数据备份。近期journal replay/fsck已改变12月1日故障盘状态，
后续导出只能标注当前状态；本审查没有授权或执行任何恢复写、journal replay或格式化。
本报告不给新内核、普通Android候选、提高充电电流、改写PMIC/RTC或文件系统修复放行。
