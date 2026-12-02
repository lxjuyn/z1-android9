# CPU-only 早期限频最终包独立结构审查

2026-12-02；结论：**575629b5候选二进制集成离线通过，尚未板验。**
原70440b41候选因独立源码审查发现读取退出码处理问题已撤回，见
`PACKAGE_REVIEW_70440b41_SUPERSEDED.md`；不得把其结构检查记录当作可用候选放行。
本报告仅针对下面这份新SHA，不能沿用旧stage或旧initrd-end。

## 固定输入与独立方法

| 对象 | SHA256 / 字节 |
| --- | --- |
| 新boot `out/z1_cpu_earlycap_20261202_211703/package/boot.img` | `575629b59614b9497bbb5ef6dd53208c8abfbb8e35c00d007b60872074b9b10f`；6215680 B |
| 基线boot `out/z1_next_candidates_20261202/B_hwc_fast_power_mitigation_chargerfix/boot.img` | `7d9276a81b4c399cc4803c0b2d15a35facd133807cde9627ecdb6cc9718bff87`；6213632 B |
| 新stage源码及封存输入 | `3f9abfb620dcb3214202fd8b7ef7c7571a99cd990610c4ea1e58094a33159343` |

脚本 `audit_cpu_boot.py` 使用本审查者自己的 `maintenance_final_audit_20261202/audit_boot.py`
独立解析函数，不调用项目builder/helper。解析Android/MTK头、gzip、新c/newc、FDT及ARM头；
额外从zImage中搜索实际有效XZ流并解压，提取数字编号的Linux banner。
新脚本没有重建或修改任何镜像，没有设备/串口/下载器/挂载/修复操作。

执行命令及结果：

```sh
python3 mainline_recon/early_policy_20261202/audit_cpu_boot.py \
  out/z1_cpu_earlycap_20261202_211703/package \
  --boot-sha 575629b59614b9497bbb5ef6dd53208c8abfbb8e35c00d007b60872074b9b10f \
  --stage-sha 3f9abfb620dcb3214202fd8b7ef7c7571a99cd990610c4ea1e58094a33159343 \
  --initrd-end 0x842c7039 --check-working-source
```

结果 `package-review-575629b59614.json`、`package-review-575629b59614.log`。
原始结构断言条数不能当作同数量独立测试用例。

## 确认不变与唯一变化

- 新boot6215680 B，小于6291456 B上限，余75776 B。Android page2048、无second/独立DT区；
  Android/MTK长度、section padding、旧/新Android SHA1 ID独立复算均通过。
- 新旧MTK KERNEL头与zImage逐字节相同，zImage SHA为
  `b87aa908965ba7273404f1578b19c2ab8a6d04f2ad02e3cceb0dff5baebbf8b4`。
  从有效XZ流解压得到 **7.0.0-rc7-z1+ #181 SMP Wed Dec 2 18:01:43 CST 2026** banner，
  确认没有以#178替代基线，也没有偷偷重编换内核。
- FDT节点/属性/顺序、memreserve保持，唯一属性变化为 `/chosen/linux,initrd-end`，
  #181的0x842c6d19变为 **0x842c7039**。恢复这四个字节即得到原#181 DTB的精确字节。
  新DTB SHA为 `96130616abd62d55949aea388190c9270e433d39795afcead496c7e30d5a13ad`。
  原chosen bootargs、GPU/PM/充电DT、eMMC配置等其余属性都原样保持。
- initrd-start仍0x84100000，新end-start精确等于新MTK ROOTFS gzip body。
  ROOTFS头除了长度字段不变，gzip完整单流，记录没有截断。
- cpio92条记录（含trailer）名称/顺序不变；**只替换 `z1stage_boot.sh`**。
  每条metadata除替换记录的filesize外完全相同；stage为普通文件0100755、uid/gid0/0、nlink1。
  新stage分别与包外inputs封存件、当前工作区源码逐字节相同，SHA匹配表中值。
- 未改cpio记录不只是内容相同，完整raw header/name/padding/payload也逐字节相同。
  HWC `ce2bbadb…`、audio `0a2c5eaf…`、pm_guard `9a063a67…`、init.z1.rc、fstab.z1、
  Android init和sbin/z1_charge_ui均明确逐件比对；详细完整SHA保留在JSON的preserved_records。
- 对stage内部也做了范围检查：新增早期CPU函数前原prefix不变；storage到后期CPU段之间
  仅增加一次early_cpu_cap调用；**GPU策略开始至整个文件末尾的字节与#181完全相同**。
  变化收敛在新增CPU函数/调用及后期CPU策略块，而非只凭“只改一个脚本”宣称单变量。
- `package/zImage`、appended.dtb、rootfs.bin分别与boot反解件相同。
  **rollback.boot.img精确等于#181基线**，不是#178或原厂boot；实际刷写脚本仍须传对第三参数。

## 放行边界

本报告只给最终包的二进制集成离线通过。父会话报告同版55项生产路径宿主回归和独立源码
审查通过、旧partial-read出口问题已修；这部分由对应源码审查/测试证据负责，本审查未重跑。
源码通过与本报告的精确载荷匹配共同组成离线门禁，仍不代表板上策略已执行或复位已修。

新策略最早在stage --storage-only进入；**init mount_all/fs_mgr及之前阶段没有因此获得CPU cap**。
GPU、PM、蓝牙、充电、晚期pm_guard和当前system没有随本包改变；不能把它称为完整功耗策略修复。
需要板端在stage标记、后期策略、bootanim/BT之前读回min/max/governor，确认后续没有覆写；
再在相同供电/负载下对照#181。即使复位暂时消失，也不能据此直接判定UVLO或真实电源轨电压。

/data既往错误及其数据保全要求不因本结构审查取消。此包是正常Android试验包，
会继续走原本的journal/fsck/stage写入路径；它不是只读维护环境。是否使用、实际监听时机、
下载线协调、回退和数据保全由父会话按当前设备事实处理。
