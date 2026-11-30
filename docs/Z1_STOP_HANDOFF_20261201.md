# Z1 暂停交接（2026-12-01）

用户明确要求：额度将尽，停止新增工作并快速收尾。本轮没有访问设备、没有刷写 boot/system，没有把未验证修改发布为镜像。恢复须以本文与本地文件为准。

## 会话与上一轮成品

重启后工具实际提供 101 个并发名额（含主代理）；旧代理未自动恢复。本轮实际成功启动超过 4 个代理，分配充电、MMC、WMT、电池、TF 和参考 PM 审查。用户要求停止后已通知全部收尾。

上一轮已验证候选仍在 `out/z1_candidates_20261201/`，封存归档 `bridge_backups/products/products_z1_candidates_final_20261201/`，说明 `docs/Z1_CANDIDATES_20261201.md`。这些是离线候选，不是本轮上板验证。现板仍按最后已知 #178 记录，未重读设备确认。

## 本轮保存状态：严禁把 WIP 当可刷版本

| 支线 | 落盘内容与已有验证 | 未完成 |
| --- | --- | --- |
| 充电 | `fork_linux/drivers/power/supply/z1_charger.c`，`scripts/tests/test_z1_charger_faults.py`、`test_z1_charger_safety_latch.py`；代理报告旧测试21组（34个启用故障点）、新测试9组通过 | 内核编译、完整回归、最终独立评审、打包与上板均未做 |
| MMC | `fork_linux/drivers/mmc/host/mtk-sd.c`：有限等待、请求串行化、DMA仍忙时保留映射、收窄eMMC特例；仅 diff --check | 编译/实际行为测试未做；`mmc_lifetime.py` 仍旧桩，未适配 reset_error，不能直接用来宣称通过 |
| 电池 | `generic-adc-battery.c`：GPIO/IRQ原错误返回、OAM采样失败/恢复观测；`test_z1_battery_sample_errors.py` | 测试未执行，未编译。当前DTS无charged GPIO，不能把该错误处理缺陷归因现板复位 |
| WMT | `out/z1_wmt_power_20261201/work/source/conn_soc/` 三份草稿及 `wifi/conn_soc_psm/test_wmt_power.py`；BTIF-only编译通过 | WMT本身未验证；GPIO函数前向声明、测试桩缩进待处理，上层状态测试未写。详见 STOP_HANDOFF.txt |
| TF 挂载 | `scripts/storage/z1_prepare_tf_fstab.py`、`tests/test_z1_prepare_tf_fstab.py` 已保存 | 未测试、未运行、未应用 |
| TF boot | `out/z1_tf_candidate_20261201/base.dtb`、`base.dts` 为原#178提取件，设计在 handoff.json | builder、修改后DTB、boot均未制作 |

以上代码均保持未提交状态，未混入已验证候选。早于本轮的其他脏文件也保持原状，不要 blanket git add。

## TF 卡关键新证据

实际Z1原厂 `out/forensic/stock_kernel.bin` SHA256 `3128816c91314be52586f45a592a1f642c8a80baabae3c08d19b451c755b2500`。

代理取证：MMC1 为 0x11130000，GIC SPI27，4位总线；GPIO91–96 mode1；VMC 与 VMCH 均 3.3V。CD 已知 MC1_INS/EINT18 active-low，但具体GPIO未定，不能猜。证据位于 `mainline_recon/tf_offline_20261201/`。候选计划采用轮询检测、禁1.8V、25MHz，最终引脚/寄存器证据需再独立复核。

现驱动 board-wide `z1_direct_cid` 会把TF也走eMMC特殊处理：跳过vmmc/vqmmc、特殊pinctrl、CMD1预热。MMC草稿正修窄此条件，未验证前不要仅启用DT status。正常路径还要求 `state_uhs`，即使禁1.8V，也要提供有效状态。

实际#178 fstab 无 removable 项，SHA256 `529753c44e37e46e0a5e611f9a22801c5071cf17c934a67ccd614eedfc1655e1`。VFAT已启用，exFAT未启用。原厂存在 `mtk-msdc.1` 的 `voldmanaged=sdcard1:auto`。

AOSP Pie vold 不把 fstab 的 ro 标志作为 PublicVolume 只读保证，可能运行修复性 fsck、RW挂载并建 LOST.DIR。第一轮只枚举：保持原fstab字节不变，不自动挂载/格式化/修复TF。参考源码语义不等于部署二进制已实测。

## 最新 FuQuan 参考与显示线索

参考 commit `cbedf1eea231726d575c229276ae3537026c2427`（相对 `990c5fc2207f0c787fdff75d38ef3c1003768fd9`）：https://github.com/FuQuan233/android_kernel_aic_a1260/commit/cbedf1eea231726d575c229276ae3537026c2427 。

本地走 Mediatek KMS，参考走独立 LK scanout host；电源域编号也不同（本地 DIS=1/CONN=3，参考 DISP=3/CONN=1），禁止照抄DT。SRAM ACK实现存在证据冲突，不能凭不同就判本地错。#178 有持续 wake_lock 且没有已见 suspend entry，休眠补丁不能直接解释滑亮度时复位。

只读审查发现本地 `mtk_dsi.c` keep路径可能在完整关停/再启时重复取clock引用、无效pixel-format早退未回退refcount；未修、未行为测试，不能称为当前黑屏根因。报告 `mainline_recon/fuquan_pm_delta_20261201/`。

## 恢复顺序

1. 先读本交接、各 STOP_HANDOFF/handoff.json、git diff；不要把未提交草稿当成完成修复。
2. 补齐MMC与WMT已知未完成项，跑实际C行为测试与独立review；核查充电的BATON检测器初始化边界及完整生产流程。
3. 根已创建 `out/z1_offline_fixes_20261201/kernel-source`，detached基线4070f9498，仅复制基准.config；没有复制本轮草稿、没有开始内核编译。基准配置SHA `0d31559b2c51f4d43287228203d9298def39f5bd7c00b02544bc3f953b0119f7`。旧WMT外编所用KDIR为另一棵 `out/z1_candidates_20261201/kernel-source`，勿混。
4. 验证通过后再分项提交/推送、重编/归档、制作独立boot；保留上一轮已封存产物不覆盖，避免system整刷。
5. 所有设备动作等待用户恢复并协调；电池/冷启动/关机/亮度/音频/真实TF读写/GPS/基带尚未全部解决。

## 凭据与规则读取

旧 CLAUDE.md 含凭据，本轮子代理自行脱敏漏掉一种格式，曾在工具输出中泄露；已告知用户撤销/轮换。不要复述或复制到公开仓库。继续工作只读取 `/tmp/z1_claude_rules_sanitized_20261201.txt` 完整脱敏副本；Git输出须过滤remote URL中的userinfo。

## WIP 备份

`/home/lxj/claude/6572/bridge_backups/session_stop_20261201_020449`

备份含两仓状态、binary diff、本轮关键草稿副本与 SHA256SUMS；它是暂停快照，不是通过验证的发布包。

最终报告：TF 原厂取证 `mainline_recon/tf_offline_20261201/stock_wiring/REPORT.md`（原厂SHA校验脚本通过、39件材料封存）；PM `mainline_recon/fuquan_pm_delta_20261201/PM_DELTA_REVIEW.md`。用户停止要求下全部下属已收尾或中断。
