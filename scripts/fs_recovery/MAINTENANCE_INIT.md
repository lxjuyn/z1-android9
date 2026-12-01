# Z1 离线维护 PID1

本工具用于用户授权的文件系统恢复准备。它替换当前 boot ramdisk 中
`/sbin/z1_charge_ui` 的**单条普通文件记录**，沿用 DTS 的 `rdinit` 路径；
Android `/init` 永不启动。构建脚本只产出 ELF 与测试证据，不修改或刷写 boot。

维护 PID1 不运行 fsck、格式化、修复、Android 服务或硬件控制程序；不写充电器、
PMIC、GPIO、RTC、调频节点。内核已有充电驱动继续按自身状态运行。

## 构建与验证

在工作区根运行（目标输出目录必须不存在）：

```sh
bash z1a9_gpt/scripts/fs_recovery/build_maintenance_init.sh
```

交叉编译使用现有 `arm-linux-gnueabihf-gcc`：`-Os -static -s`
以及函数/数据节垃圾回收。ARM ELF 编出后立即归档至
`bridge_backups/products/products_fs_maintenance_init_<时间>/`；输出同时保存在
`out/fs_maintenance_init_<时间>/`，包含 SHA、尺寸、readelf、host 故障注入日志与 QEMU 日志。

host 测试直接包含生产 C，替换 mount/mknod/lstat/statfs/mkdir、sysfs 文件读取、
终端/session/exec/wait 等系统调用。既不会在主机真实挂载，也不会打开主机 tty。
构建脚本检查 host ELF 未解析符号，确认敏感调用没有漏出 stub；另外运行
ASAN+UBSAN。QEMU 只执行 `--help`、`--self-check` 与非 PID1 拒绝路径，
用 syscall trace 断言未进入 mount/mknod/exec/tty ioctl。`--self-check` 是无副作用
说明入口，不代表板级 PID1 验证；真实 setup 由 host 故障注入测试覆盖。

## 启动行为

1. 只允许 PID1 执行 setup；非 PID1 返回 2。未知 PID1 参数或任意初始化错误进入
   `HOLD`，持续保留 PID1 并收子进程，不执行 Android 或尝试读写挂载。
2. `/proc`、`/sys` 只读挂载；已有同类只读挂载可用。`/dev` 只接受可写
   devtmpfs/tmpfs，目录与节点均用 lstat 排除 symlink/错误类型。
3. 等待 `/sys/class/block/mmcblk0p{4,5,6}/{dev,partition}`，验证分区身份
   与 179:4/5/6，最多 100 次 200ms 延迟（约 20 秒，不计系统调用调度耗时）。
   元数据确认后才按需 mknod，并回读核对类型与设备号。已有正确节点复用，
   缺失/错误分区、创建失败或错误节点均停止。
4. system 挂载前，仅以 O_RDONLY|O_NOFOLLOW 打开 p4，fstat 再次验证 block 179:4，
   BLKROSET=1 后 BLKROGET 必须回读 1 并关闭 fd。此操作只改 p4 的内核块设备只读状态，
   不写任何块内容，也不改 p5/p6 状态。任一步失败均停止。它防止 ext4 即使
   ro+noload 仍可能尝试的 orphan cleanup 写入；如因此不能挂载则保留错误并 HOLD。
   每次读取 mountinfo 均拒绝 179:5、179:6 在任何路径的挂载，拒绝
   `/data`、`/cache` 及其下级挂载，拒绝 179:4 挂载到其他位置。
   `/system` 仅接受 179:4 ext4 `ro,noload`（内核显示别名 `norecovery` 亦可）。
   新挂载同时传入 `MS_RDONLY` 和 `noload`，禁止 journal replay。
5. `/dev/z1stage` 为 `nosuid,nodev` 可写 tmpfs，创建时上限 64MiB，已有挂载也核对
   tmpfs 类型及总块数不超过 64MiB。此处可放后续人工授权的工具；不自动执行它们。
6. 输出版本、内核、cmdline、分区表和 mountinfo，然后输出 `[z1maint] READY`。
   子进程 setsid，使用 ttyS0、`TIOCSCTTY(0)`、tcsetpgrp、dup2，执行
   `/system/bin/sh -i`。PATH 为 `/system/bin:/system/xbin`，HOME/TMPDIR 指向
   tmpfs，ENV 为 `/dev/null`，避免自动读入启动脚本。
7. PID1 收所有子进程；shell 正常/信号退出后约 1 秒重生，重生前复核全部五个挂载
   与 userdata/cache 未挂载。shell 或动态链接失败只返回失败并重试 shell，
   不回退 `/init`。终端波特率沿用内核，不写 termios/硬件寄存器。

## 验证边界

离线测试覆盖正常 setup、五个挂载点逐个失败、已有挂载接受/拒绝、userdata/cache
别名及嵌套路径、错误 mountinfo/重叠挂载、分区延迟及超时、错误 sysfs 身份、
mknod 失败/竞态、节点类型与设备号、p4 block-RO 的 open/fstat/设备身份/SET/GET/回读/close
失败及 mount 前执行顺序、stage 容量、shell session/tty/exec 失败、
shell 退出与孤儿收集。它们验证生产逻辑，不证明目标内核 mountinfo 的实际输出、
目标 system 动态链接环境、串口会话或充电状态已经板级通过。

这是 root shell，操作者能主动调用写盘命令或更改挂载；程序保证的是**自动启动路径**
不挂载 userdata/cache、不执行修复。它不会拦截人工命令，也不会持续强制重新卸载。
`/sys` 只读会拒绝 shell 对其写入，内核驱动本身仍可运行。

正式出 boot 前须独立审查并检查**当前 system** 的 sh/linker/依赖可用性；打包者须确认
仅替换目标 cpio 记录、保留正确普通文件类型位/执行权限、其他记录与 kernel 不变，
重新反解核对 ELF SHA，核对 MTK/Android 长度与 initrd 边界，且整包不超过 6MiB。
本目录不提供自动刷写或自动修复命令。
