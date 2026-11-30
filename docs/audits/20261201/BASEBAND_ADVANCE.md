# MD1 基带支线实际推进交接 — 2026-12-01

> 提交状态：`e7aca684ee0efafe3ad0f27099bb9628a13d6ca2` 已推至 `side/r7-gnss-md1-inventory`，远端 HEAD 一致。以下路径均以 6572 工作区为根；源码在该独立 worktree。

已完成一套离线核验工具及测试，新增原厂二进制与同平台 BSP 交叉证据；没有碰设备、
没有运行 MD1、没有修改主线 DTS/系统镜像/noril/Radio HAL。设备没电并不阻塞这一批
离线工作，但实际 MD1 内存保留和板上启动仍待取证。

## 交付位置

- 独立工作树：`out/r7_gnss_md1_audit/source`
- 分支：`side/r7-gnss-md1-inventory`，本轮修改前 HEAD `67180ce`
- 新工具：`scripts/diag/z1_md1_contract.py`
- 新测试：`tests/test_z1_md1_contract.py`
- 完整接口文档：`docs/Z1_MD1_OFFLINE_CONTRACT_20261201.md`
- 备份：`bridge_backups/pre_md1_contract_20261201_010553/`
- 产物与摘要：`bridge_backups/products/products_md1_contract_20261201_011034/`
- 引用源码、反汇编：`mainline_recon/fuquan_audit_20261130/md1_refs/`

产物目录包含三份源码及现有符号提取器、15 测试日志、原厂固件元数据、原厂资源
JSON、8+2 / 22+2 MiB 的**假设**布局 JSON、原始参考 URL/哈希清单，SHA256SUMS
全部回读通过。不包含 modem blob、NVRAM、IMEI 或任何设备身份数据。

## 本次确认的新证据

| 接口 | 原厂 Z1 值 |
|---|---|
| MD1 ROM/RW remap | `0x10001300 / 0x10001304` |
| MD1 SMEM remap | `0x10001308 / 0x1000130c` |
| AP SMEM remap | `0x10200200 / 0x10200204` |
| remap 无效槽 | `0x4f`，无效地址 `0x4e000000`，首项窗口 32 MiB |
| boot vector | `0x20190000 <- 0` |
| boot key | `0x2019379c <- 0x3567c766` |
| boot enable | `0x20195488 <- 0xa3b66175` |
| MD watchdog disable | `0x20050000 <- 0x2208` |
| SYS_MD1 power control | `0x10006284`，status mask `1`，SRAM PDN `0x100`，ACK `0` |
| MD1 bus protection | `0x780`，INFRACFG `+0x220/+0x228` |
| CCCI shared-memory 实际使用量 | `0x1c4000`（1,851,392 B），在 2 MiB reservation 中 |

这些地址和值是**取证结果，不是本轮执行的硬件写操作**。脚本不提供寄存器写入能力。

原厂 power ops 表明确指向 `general_sys_enable_op` / `general_sys_disable_op`，
最终进入 `spm_mtcmos_ctrl_general_locked`；**不是** BSP 里另一个
`spm_mtcmos_ctrl_mdsys1()`。上电涉及两级 ACK、SRAM、isolation、reset、
一次额外的 CLK_DIS toggling 和 bus protection。现有主线 power-domain 表
只有 DIS/MFG/CONN，不能把现成 CONN 节点复用成 MD1。

## 两处新排除的误判

1. 原厂固件 2,399,148 B，header 188 B，md_img_size 2,398,732 B，中间存在 228 B
   padding；简单断言 `md_img_size + header == 文件长度` 会误拒绝真正原厂固件。
   检查器保留这个差异，且将 `reserved_info=0x7c0000` 当未知字段，不擅自解释为 RAM。
2. FuQuan Z1 `ProjectConfig.mk` 继承 `pe900s`；该配置写的是 3G / MD1_SUPPORT=3，
   而本机原厂为 2G header、MD1 bind1、8 MiB memory requirement。因此这份来源
   可以帮助解释代码流程，却不能替代本机已烧录 DFO。其 MD1_SIZE 还是构建脚本引用，
   并非可直接拿来填 DTS 的常量。

## 实际测试结果

- `python3 -m unittest discover -s tests -p test_z1_md1_contract.py -v`：15 PASS。
- `kernel` 子命令读取原厂 SHA256 已知的 stock_kernel.bin 成功。未知 SHA 在读固定偏移前拒绝。
- 从 `1/system.img` 用只读 debugfs 取出固件至进程内存，元数据核验成功；未新落盘 blob。
- 真实固件 SHA256：`5264c9c2b567189bedd49c3ff03ebe13664c2e8e09349db8f6d3d9483b1ee4f6`。
- 合法 8+2 / 22+2 MiB 算术例通过；不对齐、容量不足、跨 32 MiB 窗口、RAM 越界、
  重叠、非法/溢出 occupied 区间均被测试覆盖。
- `layout` CLI 与 Python API 的 22+2 MiB JSON 一致。
- 归档 SHA256SUMS 全通过；`git diff --check` 无错误。

通过检查的结果也始终 `ready_to_start_modem=false`，并保留未知运行时基址与大小。

## 下一阶段剩余工作

1. 取得原厂同次启动的 DFO/ATAG 与 reservation base/size，完整列出 AP 内存占用；
   本轮没找到可靠运行时基址，不能使用示例 `0x90000000`。
2. EMI MPU、主线 MD1 电源域/时钟/reset 仍未实现。启动寄存器已找齐不代表电源时序已完成。
3. CCCI 协议、共享内存运行时结构、FS/RPC/异常服务和 Android Radio HAL 未完成。
4. 没有 MD_READY、SIM 注册、通话或数据网络验证记录。保持 `ro.radio.noril=yes`，
   避免已知的 Phone 缺 Radio HAL 重启风暴。

## 一手来源

- [MT6572 CCCI 平台代码](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/blob/ee6267f09b04b5ac837a105ea288029cf9a86912/mediatek/platform/mt6572/kernel/drivers/dual_ccci/src/ccci_platform.c)
- [MT6572 CCCI header/寄存器定义](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/blob/ee6267f09b04b5ac837a105ea288029cf9a86912/mediatek/platform/mt6572/kernel/drivers/dual_ccci/include/ccci_platform.h)
- [MT6572 power ops](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/blob/ee6267f09b04b5ac837a105ea288029cf9a86912/mediatek/platform/mt6572/kernel/core/mt_clkmgr.c)
- [FuQuan Z1 配置继承](https://github.com/FuQuan233/android_bootloader_jiabo_z1/blob/bcadfd8cd03107752f4814cc2ce6cffa11c9d34c/mediatek/config/j72_z1/ProjectConfig.mk)
- [继承的 pe900s 配置](https://github.com/FuQuan233/android_bootloader_jiabo_z1/blob/bcadfd8cd03107752f4814cc2ce6cffa11c9d34c/mediatek/config/pe900s/ProjectConfig.mk)

提交状态：三份新文件经主代理 review 后已提交并推送：
`e7aca684ee0efafe3ad0f27099bb9628a13d6ca2`，远端
`refs/heads/side/r7-gnss-md1-inventory` 的 `git ls-remote` 与本地 HEAD 一致。
3文件凭据扫描无命中，diffcheck通过，独立工作树干净；没有改动活跃主仓现存脏文件。
后续独立 POWER / GRAPHICS / RTC 复核见 `BASEBAND_CROSS_REVIEW.md`。
