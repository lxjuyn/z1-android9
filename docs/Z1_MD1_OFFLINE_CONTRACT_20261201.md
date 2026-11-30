# Z1 MD1 离线接口核验（2026-12-01）

本轮新增 `scripts/diag/z1_md1_contract.py` 和 15 个宿主测试。工具能拒绝不兼容的
CHECK_HEADER、核验指定原厂内核的资源、计算并检查假设的内存布局。它只读本地文件，
不调用设备节点、不输出设备写入命令、不启动 MD1。所有 JSON 明确标记
`ready_to_start_modem: false`。这不是可上板的 modem 驱动。

## 来源与可信度

原厂 kernel 的 SHA256 必须为
`3128816c91314be52586f45a592a1f642c8a80baabae3c08d19b451c755b2500`。
使用现有 `z1_stock_ccci_symbols.py` 解开 kallsyms，并对 ARM 指令、数据表做核验，
未知内核在读取固定偏移之前即被拒绝。符号虚拟基址为 `0xc0008000`。

同平台参考源码固定为
[Intelinsidecom MT6572 BSP ee6267f09b04b5ac837a105ea288029cf9a86912](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/tree/ee6267f09b04b5ac837a105ea288029cf9a86912)。
它是另一台 MT6572 设备的 BSP；只有与 Z1 原厂二进制交叉吻合的结论才列为已证。
下载文件 URL、SHA256、大小见本地 `mainline_recon/fuquan_audit_20261130/md1_refs/sources.json`。
GitHub recursive tree 有截断，不能据未列出的路径断言文件不存在。

FuQuan 的 Z1 bootloader 固定于
[bcadfd8cd03107752f4814cc2ce6cffa11c9d34c](https://github.com/FuQuan233/android_bootloader_jiabo_z1/tree/bcadfd8cd03107752f4814cc2ce6cffa11c9d34c)。
`j72_z1/ProjectConfig.mk` 继承 `pe900s`；后者选择 3G、`MTK_MD1_SUPPORT=3`，
原厂实际固件却是 2G。**不能把这份参考配置直接当成本机已烧录 DFO。**
参考配置把 `MD1_SIZE` 交给 `chkMDSize.pl` 求值，SMEM 默认 2 MiB；生成值与设备
运行时实际 ATAG/DFO 都仍未取得。来源记录在同目录 `fuquan-sources.json`。

## 本轮新增的原厂二进制证据

| 项目 | 本机原厂已证值 | 取证位置 |
|---|---|---|
| INFRACFG | `0x10001000` | `ccci_mach_init` 在 `0xc09266fc..0xc0926748` 绑定虚拟 `0xf0001000`，结合 map_desc |
| MCUCFG | `0x10200000` | 同函数绑定 `0xf0200000`；map_desc `0xf0170000 -> 0x10170000` 覆盖 1 MiB |
| MD bank0 ROM/RW | `0x10001300`, `0x10001304` | `set_md_rom_rw_mem_remap` 的两个 STR |
| MD bank4 SMEM | `0x10001308`, `0x1000130c` | `set_md_smem_remap` 的两个 STR |
| AP bank4 SMEM | `0x10200200`, `0x10200204` | `set_ap_smem_remap`；原厂第二个寄存器写两遍 |
| boot slave vector | `0x20190000`，值 `0` | `md_init` 的 ioremap 入参，`let_md_go` 的写入 |
| boot slave key | `0x2019379c`，值 `0x3567c766` | 同上 |
| boot slave enable | `0x20195488`，值 `0xa3b66175` | 同上 |
| MD WDT | `0x20050000`，disable 值 `0x2208` | `md_init` / `let_md_go` |
| MD1 电源域 | `SPM + 0x284 = 0x10006284` | `syss[SYS_MD1] @ 0xc095fc24` |
| 电源状态 / SRAM | status mask `1`，SRAM PDN `0x100`，SRAM ACK `0` | 同一数据表 |
| 总线保护 | mask `0x780`，INFRACFG `+0x220/+0x228` | 同表及 `md_power_on` / 通用 power 函数 |
| 原厂 CCCI SMEM 实际使用量 | `0x1c4000 = 1,851,392 B` | `ccci_alloc_smem @ 0xc0546fec` 的条件 MOV |

旧证据 AP CCIF `0x1000c000`、SPI 75，MD WDT SPI 120 继续成立。
IRQ 107/152 是原厂 GIC INTID，迁入 DTS 的 SPI 编号须减 32，不能原样填。

源码对照：
[CCCI 寄存器及 header 定义](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/blob/ee6267f09b04b5ac837a105ea288029cf9a86912/mediatek/platform/mt6572/kernel/drivers/dual_ccci/include/ccci_platform.h)、
[CCCI 启停和 remap](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/blob/ee6267f09b04b5ac837a105ea288029cf9a86912/mediatek/platform/mt6572/kernel/drivers/dual_ccci/src/ccci_platform.c)。

## 电源路径不能照抄错函数

原厂 `md_power_on()` 调用 `enable_subsys_locked()`，通过 SYS_MD1 的 ops 表
`0xc0960b38` 指向 `general_sys_enable_op @ 0xc003a2a0` /
`general_sys_disable_op @ 0xc003a288`，再进入
`spm_mtcmos_ctrl_general_locked @ 0xc0039c08`。
它不是参考树中独立的 `spm_mtcmos_ctrl_mdsys1()`。

通用函数先写 SPM project key，然后处理两级 power ACK、SRAM、isolation、reset、
clock gating 和 bus protection。上电时有一次额外的 CLK_DIS 置位/清位顺序，
原厂 `0xc0039ed4..0xc0039f38` 可核验。关机/飞行模式与异常 reset 对 bus protection
是否启用的策略也不同，不能把保护掩码无条件清零。
参见 [原始时钟管理器](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/blob/ee6267f09b04b5ac837a105ea288029cf9a86912/mediatek/platform/mt6572/kernel/core/mt_clkmgr.c)。

现主线 `fork_linux/drivers/pmdomain/mediatek/mt6572-pm-domains.h` 只有 DIS/MFG/CONN，
尚无 MD1 电源域。本轮没有添加 DTS 消费者或任何可自动触发上电的节点。

## 固件 header 与内存契约

工厂 `/etc/firmware/modem_1_2g_n.img`：2,399,148 B，SHA256
`5264c9c2b567189bedd49c3ff03ebe13664c2e8e09349db8f6d3d9483b1ee4f6`。
尾部 188 B 为 CHECK_HEADER v2：platform `MT6572_S00`，product 2，image_type 1，
bind_sys_id 1，mem_size 8 MiB；md_img_size `0x249a0c = 2,398,732 B`。
因此载荷末尾至 header 之前还有 228 B，不能要求 `md_img_size + 188 == 文件长度`。
`reserved_info=0x7c0000` 保留为不解释的原始字段，不能冒充已确认的可用 RAM。

严格检查工具要求结构版本、尾部位置、平台、绑定和长度一致；它比历史 loader 对缺失
header 的兼容策略更保守。它**不验证签名**，也不能证明固件已启动。

原厂 DFO 把 MD 和 SMEM 大小分别向上取整到 2 MiB，总预留基址对齐 32 MiB。
在有效启用 MD1、但大小缺失时，fallback 是 MD 22 MiB + SMEM 2 MiB。
编译进内核的 DFO 初值不是运行时结果；实际基址由 `arm_memblock_steal()` 返回。
`mem_size=8 MiB` 是固件最低要求，与 fallback、运行时保留内存是三个概念。

原厂每个 bank 仅映射第一项，其余项写 `0x4f`，指向无效地址 `0x4e000000`。
bit0 是 enable，地址低 25 bit 不进入 remap，因此有效窗口为 32 MiB。
MD 端先减 EMI base `0x80000000`，AP 端使用物理地址；不能共用同一个数值。
SMEM 在保留基址加 MD 大小处，给 modem 的地址是 `0x40000000 + MD大小`。
示例 22+2 MiB 仍在同一 32 MiB 窗口，SMEM 的 modem 地址为 `0x41600000`。
计算器拒绝跨窗口、容量不足、越界、不对齐及与调用者给出的占用区域重叠。
这不是可接受任意大小的通用 MTK remap 实现。

## 本地复现

在适配工程仓运行（无需连接设备）：

```sh
python3 -m unittest discover -s tests -p test_z1_md1_contract.py -v
python3 scripts/diag/z1_md1_contract.py kernel /path/to/stock_kernel.bin
python3 scripts/diag/z1_md1_contract.py firmware /private/path/to/modem_1_2g_n.img
```

下例 **0x90000000 纯属算术测试值，不能拿来修改 Z1 DTS**：

```sh
python3 scripts/diag/z1_md1_contract.py layout \
  --base 0x90000000 --md-size 0x1600000 --smem-size 0x200000 \
  --required 0x800000 --ram-start 0x80000000 --ram-size 0x40000000
```

`--occupied ranges.json` 可传入 `[[起始物理地址, 字节数], ...]` 检查冲突。
没有提供冲突列表、或列表不完整时，工具不能证明候选位置安全。
原厂 blob、设备 NVRAM、IMEI 和私有日志不进入 git；验证输出仅含上述公开资源和摘要。

## 未完成及下一阶段

1. 取得同一次原厂启动的 DFO/ATAG、MD/SMEM 预留基址和大小、完整 AP RAM 占用图，
   并与当前内核 reserved-memory 对照。当前仍无可提交的实际预留基址。
2. 完成 EMI MPU 权限、MD1 电源域、时钟/reset 集成，保留停止/失败回滚路径与超时。
3. 核对原厂 CCCI 握手/共享内存结构和通道 ABI，恢复最小异常、文件系统/RPC 服务，
   再讨论 Android Radio HAL。仅知道 CCIF 地址不等于完整 modem 驱动。
4. 电源恢复后先做只读取证；本轮没有板上 MD 启动、SIM 注册、通话或数据网络成功记录。

`ro.radio.noril=yes` 和现有系统/启动镜像保持原样，避免在没有 Radio HAL 时重启 Phone。
