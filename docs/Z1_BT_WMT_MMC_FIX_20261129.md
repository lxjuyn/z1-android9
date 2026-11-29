# Z1 BT / WMT / MMC 修复与严格离线复验报告

日期：2026-11-29。平台：MT6572 + MT6323 + CONSYS，Linux 7.0-rc7 / Android 9。

## 最终状态与验证边界

本轮源码修复、离线二进制回补、宿主回归、ARM 编译、独立重建一致性核对均完成。未访问硬件、未刷写、未修改输入 system.img / boot.img；不把宿主通过等同于蓝牙/Wi-Fi 板级并发通过。所有最终成品集中在 `bridge_backups/products/products_bt_wmt_mmc_fix_20261129/`，根 `SHA256SUMS` 覆盖全部普通文件及子目录校验清单（排除自身），生成后逐项回读校验。

内核修复已独立提交 `f615aecec`，仅包含 `drivers/mmc/host/mtk-sd.c`。项目修改仅在当前 `work/driver-recovery-20261110-215207` 分支选择本轮路径提交；准确提交号及最终脏文件列表见归档 `final_verification/git-state.json`。原有 sound、音频、GPS、smali 等非本轮修改保留，未纳入本轮提交。重试内核 push 仍收到 `Could not resolve host: github.com`；外网失败不阻碍本地交付。

## 严格复验结果

最终轮 `final_verification/host-results.json` 中所有命令返回 0：

- `test_defer_psm.py`、`test_wmt_exchange.py`、`test_wmt_lifetime.py` 指向归档实际合并源码运行；提取实际 C 验证交换、引用计数、超时、取消、reset 和锁顺序。
- `libbt-vendor-mtk/tests/run_host.sh`：11 cases / 1077 assertions；cleanup failure 探针：12 cases / 1420 assertions；ASan/UBSan（`detect_leaks=0`）同样通过。默认 LeakSanitizer 的 ptrace 环境限制有单独记录，不宣称默认 LSan 通过。
- `test_z1_bt_*.py`、`test_z1_stpbt_writev.py`、`test_z1_mtk_sd_dma.py`、`test_radio_sha_gate.py` 合计 **20 passed in 33.31s**。使用要求的五段 uv PYTHONPATH，详见 `validation-summary.json`。QEMU 实际执行注入 ARM/Thumb 机器码，两个 ASLR 基址各 16,961 个 parser 场景、null/count-zero、6 个 controller 分支以及 HIDL close 路径通过。
- 要求的 `make -C fork_linux ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- drivers/mmc/host/mtk-sd.o` 返回 0，重建对象与归档逐字节一致。
- `build_combined.sh` 再次从固定原始 tar 解压、零 fuzz 应用全部补丁并严格 modpost，四模块与归档逐字节一致；没有设置 LOCALVERSION，也没有用 `KBUILD_MODPOST_WARN` 绕过符号问题。
- `build_candidate.sh` 最终再次用 NDK r26d / ARM API28 编译，vendor so 与归档逐字节一致，`--no-undefined`、ABI/readelf 检查通过。
- 两仓 `git diff --check` 及本轮 staged diff 检查通过。新增未跟踪代码通过显式暂存纳入检查。

必须准确区分警告：MMC 仅原有 `msdc_card_busy` 未使用警告；旧无线树 conn baseline/candidate 均 232 warnings，BTIF 均 10，归一化新增 warning=0。vendor 及新宿主 C 使用 `-Wall -Wextra -Werror`，无新增警告。不能把这写成整棵旧厂商树零 warning。

## 实机日志证据与 WMT 根因

两份日志去 NUL 后严格按 LF 拆行，完整清洗副本在 `binary_audit/`。11/25 文件共 7810 行，与提问中的文本行号不同：第二次 BT_open 在 5711，Wi-Fi own 失败在 5791–5811，20s WMT 超时 5865–5867，Whole chip reset 5885，重试 BT_open 成功 5936–5940，binder release 5943。该时序支持 Wi-Fi 已上线后开 BT 触发功能切换失败及整芯片重启；不能仅凭日志认定具体竞争分支。

源代码核查修正了一个关键假设：公共热 FUNC_ON/OFF 已有 DISABLE/ENABLE_PSM_MONITOR 包裹。问题在保护内部：未经确认的唤醒也向 STP 通知成功、policy-off 跳过真实唤醒、调用者 4s 超时后释放仍被 20s worker 使用的 op 并提前恢复 PSM、reset 当前 op 访问缺少引用保护、短功能回包缺状态可被零初始化误判成功。修复保留冷启动 defer，加入物理状态未知屏障、完整交换校验、caller/worker/reset 引用与 pending 计数、取消优先级、worker 外延迟恢复及 drain。禁止在 wmtd 中同步 disable 导致自等待。所有三个历史 PSM / BTIF wrap / STP write_iter 补丁均合入同一可复现源码及模块，完整锁序和测试详见附录。

## 两份实际磁盘镜像与原生崩溃核查

只读输入：

- `r7-cold-wmt-offline-20261125_165459-gW6GEUuj/system.img`，SHA256 `770ac115fde76a29f3a6fc420fde6949bd1e7b439d178314a71fb87b804b3e39`。
- `r7-core-wake-livegain-bt-cold-20261124_125023_UHqb0emT/boot.img`，SHA256 `9386a4ac5b8469466f967218f90534b472a58ee0fec35755f741421fadbab6db`。

归档公共前缀为 `/media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive/`。system 通过 debugfs 读取 `/lib/libbluetooth.so`（挂载后 `/system/lib/`）、`/vendor/lib/libbt-vendor.so`、HIDL impl 和 `/bin/z1_linux7_radio_init.sh`，保存 inode stat、ELF、反汇编与 SHA；文件类型均为 regular。boot.img 是 Android boot 容器，不是 ext4，不能假装 debugfs 可读取它；实际解包 MTK ROOTFS gzip/cpio 并核查载荷与安装脚本。

system 的 `libbluetooth.so` SHA `d49256ef3a4cd9e30a2e70d53ef2a2560c21c5d031830ae927cfdec00c6dc81f`，实际只有 `0x11260c` page<=1 临时硬帽及 `0x91084` optional offload 跳过，`0x1125c8` 仍是旧 fatal parser；未真正落入完整 parser/controller 源码容错。不能把现有源码 patch 当作镜像已经修好。

新增固定 SHA、固定布局的二进制回补工具 `patch_bluetooth_features.py`：在旧 parser 240B 区域放入 176B freestanding Thumb parser/helpers，挂接 `0x90f36` / `0x91068` controller 路径，EHABI 改 cantunwind。验证完整 16B event、opcode/status/page/容量/max，page0 清理全部 feature cache，后页失败缩至最后验证页，page0 失败返回 FUTURE_FAIL；不再硬帽 page<=1，成功 page2 可正常处理。每个非空 event 恰好释放一次，null 安全。无 ELF segment/dependency/relocation 变化，保留原 build-id，所以精确版本以 SHA 为准。它是源码逻辑的定点等价回补（不含诊断日志），不是声称已完整重编 Android 平台。

11/20 `initializationComplete(Status)` 的上层 CHECK 发生于真实 HCI 初始化失败，不能伪报 SUCCESS 绕过。另确认 HIDL 关闭存在空 unlink std::function 及未初始化 VendorInterface::Shutdown 的 abort 入口：`0x4a32` 的 `78b1→18b1` 跳到已有 Shutdown，`0x5e58` 的 `70b1→68b1` 跳到安全 return。`patch_bluetooth_hidl_close.py` 固定原 ELF SHA 和指令，检查并回补两条 16-bit CBZ 指令（实际仅两个低字节变化）；QEMU 执行实际整个 close/Shutdown，PLT 回调 mock，验证 before-init / failed-init / normal / repeated-close。源码 companion 在 `stock_patches/z1_bluetooth_close_guard__*.patch` 与 JSON，HAL 完整源码重建未进行，任意多线程 Initialize/Shutdown 并发仍未证明。BluetoothHci 分支参考来自 [LineageOS hardware/interfaces](https://raw.githubusercontent.com/LineageOS/android_hardware_interfaces/lineage-16.0/bluetooth/1.0/default/bluetooth_hci.cc)，没有把分支参考冒充固定提交源码。

11/25 的 binder release 单独不足以证明同一原生 abort，缺少对应 tombstone。此次交付关闭已确认空回调入口，不宣称消除所有可能 controller/vendor_interface 崩溃。

system 旧 vendor SHA `7230465af07f5f8322af15ef7147087647dd5deb05faab94889d1c01cfdec4ae`；boot 内 `z1_libbt-vendor.so` SHA `3b5eb59f7dca1776f0a969136dabd4fea743b8aa849447a9e3b27e04a164b9cb`，`z1stage_boot.sh:576` 会覆盖 `/system/vendor/lib/libbt-vendor.so`。后续统一打包必须同步替换 boot staging blob 与 system vendor，否则只改 system 会被旧文件覆盖。

## radio SHA 门禁与交付清单

原 radio 脚本 SHA `b9c5d010aeb7c27ea0f5c9723b3fb852321eff229579ec308cd8f6e68caa429e`，只允许旧 WMT `209a0022a1687fa5c36e913bfab0dc56ba0efbbd4323b86c4d70718278464cc0`。新 `make_radio_sha_gate.py` 对原脚本 SHA 与候选 vermagic 做强校验，离线生成新脚本、diff 和 JSON；三个 BT 模块在任何 insmod 前校验，WMT-WiFi 在原 optional wifi_ready 路径校验，保留原 WLAN SHA 门禁与 optional Wi-Fi 语义，不修改任何镜像。

后续统一打包应共同采用 `wireless/` 四模块、`vendor/libbt-vendor.so`、`binary_audit/libbluetooth.features.so`、`binary_audit/bluetooth-impl.close.so`、根 `z1_linux7_radio_init.sh`，并同步 boot staging vendor。输入镜像留原样。归档含完整源码、补丁链、原始/候选 ELF、反汇编、build/readelf/test 日志、kernel symvers/config、复建产物与各级 SHA256SUMS。

## 精确成品 SHA256

| 文件（相对归档根） | SHA256 |
| --- | --- |
| `wireless/mtk_stp_wmt_soc.ko` | `d25d9af3d6af23ddbfc580f2edb49aa5147573f97adad8b02970f77b72ae8fad` |
| `wireless/mtk_stp_bt_soc.ko` | `e48aac2dd6ea453df4cd194d827307c9e0236094b3b9cffc83fb64c9626a99ae` |
| `wireless/mtk_btif_drv.ko` | `a72b21df2173f210b04dc33583950ae0553c20de06366a877ca568f612724540` |
| `wireless/mtk_wmt_wifi_soc.ko` | `c8957c4a83063991ce1adfb654bc20a40da8898c6a278bf0de813c1a67de7cb4` |
| `vendor/libbt-vendor.so` | `4cfb5e0aa0a2ad28f62b75cad4ad34670c1e9822c602f29701897c11f6a10530` |
| `binary_audit/libbluetooth.features.so` | `9f77a003e3a3e2910012e78ac9e1b568991f148fb74913e01ab384c50d129f80` |
| `binary_audit/bluetooth-impl.close.so` | `b423399cb4c658d49f84535533fb3f502ae7820323227dc3a8e3813790cde4fe` |
| `z1_linux7_radio_init.sh` | `ddca366801861a6908ca9bf9c1b6638c8d04782322196ce0291bb14588b5614a` |
| `mmc/mtk-sd.o` | `e8d3a74c38c223a1ca7b773930a4a0e7b15f3fc18cec726d2ac6aba6ffa58a17` |
| `wireless/combined-source.tar.gz` | `3678cd1ac32a7f7dbfb7a918d9bf6f31685783ee87b3d4a7e3bc303daa8eb9c7` |

四模块 vermagic 均为 `7.0.0-rc7-z1+ SMP mod_unload ARMv7 p2v8`（modinfo 输出尾空格不改变语义）。WMT depends=mtk_btif_drv；STP-BT 与 WMT-WiFi depends=mtk_stp_wmt_soc；BTIF 无外部模块依赖。完整 kernel Module.symvers SHA `29f2fcaae983400f7230bc781ceca92819e7ff3484b274c5835ac4838202e5de`，BTIF 与 WMT 导出链严格 modpost 通过。

## 尚需板级验证

按任务约束未进行硬件验证。真实物理 wake 失败仍可能进入已有 STP 最多十次 2s polling；vendor 的 1s 恢复预算不能取消单次阻塞 20s 的内核 open。需要后续统一镜像后测试冷 BT、Wi-Fi 已开启首次 BT、多轮并发开关、reset 恢复、HIDL 服务死亡重连、scan/pair/reconnect、BLE deadline 与 eMMC 压力读写/MMIO 时序。MMC 原有无界 reset poll 等不在本轮证据充分的修复范围，详见附录。

以下为各子系统详细审计记录；其中“建议提交/交主代理”是子阶段状态，最终提交以本报告开头和 git-state.json 为准。


---

## 附录：WMT 详细记录

# WMT / PSM / BTIF / STP-BT engineering report — 2026-11-29

Scope: offline only. No device nodes accessed, no hardware/flashing, no image edits.
All repository edits are within the user-approved wireless patch/test paths. Existing
README and test were copied before editing into `bridge_backups/pre_fix_bt_mmc_20261129/z1a9_gpt/wifi/conn_soc_psm/`.

## Evidence and causal limits

`source.tar.gz` from `products_r7_wmt_nested_psm_20261125_163525.vx97bRpm`
is the original source, not already patched: its SHA is
`c13efc3fa76127c49c8db0335794256e99ec6a93f0bf8a3d62e7f7f5934813af`.
Contrary to the hypothesis that hot FUNC_ON/OFF has no PSM protection, its
`linux/pri/wmt_exp.c` already surrounds all public function-control operations
with `DISABLE_PSM_MONITOR` / `ENABLE_PSM_MONITOR`, and `core/wmt_lib.c`
already has `gPsOpBusy` and a policy mutex. Adding a synchronous disable in
wmtd would deadlock because PSM wake commands queue back to wmtd.

There are concrete failures underneath that protection:

1. `core/wmt_core.c:opfunc_pwr_sv` called `psm_cb(original_action)` after
   TX failure, short TX, RX failure, short RX or event mismatch. A failed
   WAKEUP/HOST_AWAKE therefore transitions STP INACT_ACT to ACT even when
   no wake reply was verified; `DISABLE_PSM_MONITOR` can falsely succeed.
   Error-parser control calls can even overwrite `ret` with zero. This is
   a source-proven way to send function-control into a sleeping chip.
2. Policy-off skipped the actual STP disable/wake solely because `gPsEnable=0`,
   although a policy value does not prove the physical chip is awake.
3. A synchronous operation's caller timeout (Wi-Fi has a 4s API timeout)
   unconditionally returned its operation to the free queue and resumed PSM,
   while wmtd can still be waiting the 20s RX timeout. Reset also signals
   before the worker finishes. This risks op reuse, PSM restart mid-command,
   reset signaling the wrong reused op, and later success overriding reset.
4. Function-control did not check actual TX/RX lengths. A short RX missing the
   status byte could look successful because the event struct was zeroed.

The supplied board log, stripped of NUL and split strictly on LF, shows second
BT_open at 5711, Wi-Fi driver-own failures around 5791–5811, WMT 20s timeout
5865–5867, reset 5885, next BT_open succeeds 5936–5940, binder release 5943.
These byte-file line counts differ from the prompt. It proves the observed
failure/recovery sequence; it does not alone prove which source race fired.
The patch fixes reproducible source defects but does not claim board coexistence
is now validated.

## Fix and locking

The existing cold-init deferral patch is retained. PSM exchange success now needs
complete TX/RX and matching event, otherwise callback is ROLL_BACK and return
is -EIO. A failed exchange records unknown physical state; function-control
refuses to transmit until a verified exchange or successful STP init clears it.
This covers a lost sleep ACK even if STP rolls back its software state to ACT.
A failed physical wake remains a failure; the fix does not manufacture success.

Private WMT op references track caller + queue/worker + reset snapshot. Caller
expiration drops only its reference. A pending-op count inhibits all policy
resume paths through final worker completion, including reset queue drain.
Reset pins current-op under a spinlock and cancellation has terminal precedence.
Pending old operations cause a new caller's DISABLE to return -EBUSY rather
than holding a policy lock while waiting on wmtd. PWR_SV bypasses the policy
mutex in enqueue, so synchronous disable/wake can execute. Deferred restoration
runs on workqueue, never synchronously in wmtd. Shutdown stops restoration then
drains queued ownership. Keep-awake failure retains its counted reference because
existing GPS and WLAN callers ignore the hold result and release unconditionally.

Lock order is caller psm_lock -> gPsPolicyLock -> STP disable/wake; the PSM/WMT
PWR_SV enqueue/callback path does not acquire policy lock. FUNC_ON/OFF worker
code never takes psm_lock. A new function request cannot synchronously wake
behind a previous still-owned function op (pending -> -EBUSY). A real pthread
regression holds policy mutex while a second thread enqueues/completes PWR_SV.

## Complete reproducible patch chain

`z1a9_gpt/wifi/conn_soc_psm/build_combined.sh` pins raw tar SHA, applies with
`--fuzz=0`, refuses overwriting existing output, runs tests and strict modpost:

1. `wifi/conn_soc_wmt_emi/compat_wakeup_osal_c.diff`
2. `wifi/conn_soc_wmt_emi/compat_wakeup_osal_h.diff`
3. `wifi/conn_soc_wmt_emi/compat_wakeup_wmt_plat_alps.diff`
4. `wifi/conn_soc_wmt_emi/emi_base_0xbe080000.diff`
5. `wifi/conn_soc_psm/0001-defer-nested-psm-enable.patch`
6. `scripts/btgps/bt/patches/0001-btif-rx-vfifo-current-wrap.patch`
7. `bluetooth/conn_soc_patches/0002-stpbt-coalesce-h4-writev-r7.patch`
8. `wifi/conn_soc_psm/0002-guard-psm-exchange-and-operation-lifetime.patch`

The original historical STP writev patch does not apply with zero fuzz to this
pinned archive because it contains later BT reset logging and mutex changes.
The new R7-context patch is semantically equivalent (iov_iter_count,
copy_from_iter_full, .write_iter) and preserves those newer changes. Historical
patches are not overwritten. New diffs use zero context to avoid treating patch
context spaces as whitespace errors in the containing git repository; input
archive SHA is pinned, and application plus source readback verifies exactness.

## Tests / builds

PASS: `python3 z1a9_gpt/wifi/conn_soc_psm/test_defer_psm.py bridge_backups/products/products_bt_wmt_mmc_fix_20261129/wireless/source`

This runs cold-start/deferred/standalone/reset/no-PSM policy checks, then:

- `test_wmt_lifetime.py`: extracted actual C operation refs/pending accounting,
  success, timeout, interrupted wait, reset early signal, reset queue drain,
  async enqueue, enqueue failure, coredump rejection, unguarded FUNC rejection,
  keep-awake policy, disable with policy off, hold failure reference semantics,
  reset pin lifetime/cancellation priority, pending -EBUSY, wake failure unlock,
  and pthread policy-lock/PWR_SV regression. `cc -pthread -Wall -Wextra -Werror`.
- `test_wmt_exchange.py`: actual full `opfunc_pwr_sv` and function-control C;
  three PSM actions, TX/short TX/RX/short RX/event mismatch/BTIF wake failure,
  parser returning zero after RX error, callback success vs rollback, unknown
  physical-state blocks TX, and function packet type/opcode/length/status errors.
  `cc -Wall -Wextra -Werror`.

PASS: ARM GCC 13.3.0, make ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf-;
first build btif, then conn_soc with KBUILD_EXTRA_SYMBOLS=btif/Module.symvers.
No LOCALVERSION override and no KBUILD_MODPOST_WARN bypass. Complete kernel
Module.symvers at fork_linux/Module.symvers has SHA
`29f2fcaae983400f7230bc781ceca92819e7ff3484b274c5835ac4838202e5de`;
it matches the pinned historical kernel.symvers. Strict modpost resolves all
kernel and BTIF/WMT exports. Four requested modules were built plus optional
GPS in the same conn_soc Kbuild. All four module vermagic are exactly
`7.0.0-rc7-z1+ SMP mod_unload ARMv7 p2v8 ` (modinfo trailing space).
Dependencies: WMT -> mtk_btif_drv; STP-BT -> mtk_stp_wmt_soc;
WMT-WiFi -> mtk_stp_wmt_soc; BTIF has no external module dependency.

PASS: second full raw extraction through build_combined.sh into
`wireless/reproduced`; all four --strip-debug modules byte-identical to first
build. CONNSYS baseline and full candidate each 232 warnings, normalized new 0;
BTIF baseline/candidate each 10, normalized new 0. Existing warnings include
undefined optional config macros, old missing prototypes and two existing
MODULE_DESCRIPTION modpost warnings. We do not claim a warning-free legacy tree.
`warning-comparison.json` and full baseline/candidate logs are archived.

## Deliverables and exact hashes

Archive directory:
`bridge_backups/products/products_bt_wmt_mmc_fix_20261129/wireless/`

| stripped module | SHA256 |
| --- | --- |
| mtk_stp_wmt_soc.ko | d25d9af3d6af23ddbfc580f2edb49aa5147573f97adad8b02970f77b72ae8fad |
| mtk_stp_bt_soc.ko | e48aac2dd6ea453df4cd194d827307c9e0236094b3b9cffc83fb64c9626a99ae |
| mtk_btif_drv.ko | a72b21df2173f210b04dc33583950ae0553c20de06366a877ca568f612724540 |
| mtk_wmt_wifi_soc.ko | c8957c4a83063991ce1adfb654bc20a40da8898c6a278bf0de813c1a67de7cb4 |

combined-source.tar.gz SHA:
`3678cd1ac32a7f7dbfb7a918d9bf6f31685783ee87b3d4a7e3bc303daa8eb9c7`.
Current source wmt_lib.c SHA:
`de5484f1654d611f30df30a546045341203107b6bba8bcbdacbc01f491b2d0f3`;
wmt_core.c:
`e2b70fe8902c6e623b3d8fd5eb2060a208e0aaacdf87f63206263f37f79c6b4c`;
osal.h:
`7c9bff59d96a9b4f72d02b387cd2767c0aa0cf36113791a34b2f82cdb2d4d628`.
Archive includes kernel config/commit/symbols, BTIF and WMT Module.symvers,
module modinfo, full source, builds/tests logs, reproducibility comparison.

The parent extracted `/bin/z1_linux7_radio_init.sh` read-only via debugfs from
r7-cold-wmt-offline/system.img: it accepts only old WMT SHA
209a0022a1687fa5c36e913bfab0dc56ba0efbbd4323b86c4d70718278464cc0.
The parent is supplying a separate gate candidate patch for the new hash;
the image was not modified and these modules must not be packaged with old gate.

## Original-system / historical comparisons and remaining limitations

Read historical Codex session
`2026/11/25/rollout-2026-11-25T15-14-33-01a2118e-6158-7170-8f2a-8bdea53a820e.jsonl`:
it explicitly recorded Wi-Fi already active in the historical failure, and
classified cold-init PSM restart as a candidate requiring board testing; it did
not prove the cold-only patch solved hot coexistence. A second 16:46 session was
searched but had no additional assistant conclusion. This confirms preserving
cold patch while extending coverage is justified, not a proven board fix.

File inventory under original `1/` and `los14/` found no separate factory WMT/
STP/BTIF kernel modules or matching source; LOS14 has vendor libbt-vendor.so,
libbluetoothdrv.so and libbluetooth_mtk.so. Therefore no invented factory-kernel
binary/source equivalence is claimed. Parent/vendor branch performs userspace
factory comparison. The raw pinned vendor CONNSYS source and preserved historical
patch/build logs are the source-level baseline used here.

Hardware remains untested by instruction. Persistent failure of the physical
wake still follows STP's existing up-to-ten 2s polls. Unconfirmed sleep blocks
function TX until a later verified PSM exchange/reset; this deliberately fails
closed instead of asserting awake. Wi-Fi AHB/FW-own and STP timers cannot be fully
validated by deterministic host mocks. Concurrent board toggles, actual timing,
reset recovery, HAL initialization deadline and Wi-Fi survival still require
one controlled board validation after unified image packaging.

---

## 附录：Vendor 详细记录

# libbt-vendor MT6572 离线审计与修复（2026-11-29）

## 结论与根因
当前 vendor adapter 的 factory mtk_bt_enable 失败分支盲等 2000ms 后只尝试一次 direct H4；非factory路径只针对 ENODEV 等2000ms并重试一次。EBUSY/EAGAIN/EIO（WMT reset/STP切换中可能出现）完全不恢复，且2s静态延迟挤占实测约4s BLE启动窗口。它不会修复内核20s WMT超时，必须与WMT修复统一装配。

修改 libbt-vendor-mtk.c，使 factory fallback 与 direct-only 共享恢复策略：立即 open，针对 ENODEV/EBUSY/EAGAIN/EIO 最多4次 total attempts，间隔250ms；首次 direct open 返回失败后起算1s CLOCK_MONOTONIC预算，后续阻塞open和EINTR均消耗预算；其他错误不重试。成功路径不睡眠。通常最大显式等待750ms，不再有盲等2s。若单次内核open本身20s阻塞，用户态不能取消它，预算并非 USERIAL_OPEN 的硬超时；超预算后不叠加下一次重试。

## 生命周期与回调契约审计
- factory成功时owner=FACTORY，disable拥有restore/close；direct成功时owner=DIRECT，仅close一次；fd=0有效，全部四槽同一fd但返回1；重复open填-1并拒绝覆盖已拥有fd。
- direct close即使EINTR也清除本地所有权（Linux close语义）；POWER_OFF/USERIAL_CLOSE/cleanup幂等，原有真实fd guard回收测试通过。
- factory disable负返回保持descriptor+driver+disable函数，cleanup先清callbacks；允许后续close/poweroff/cleanup重试，不在失败时卸载driver或raw-close。该既有改进予以保留。
- 重新核对归档反汇编：bridge_backups/bt_audit_20261110_205049/libbluetoothdrv.so.dis 中mtk_bt_disable 0x8aa-0x8bc内部handle为NULL直接return -1；0x8ca调用restore，0x8ce卸载库，0x8d2清handle并return0。libbluetooth_mtk.so.dis 中bt_restore 0xfdc调用BT_DeinitDevice，0xfe2调用close(fd)。因此不能把所有负返回当作已关闭，也不能无证据raw close。
- vendor_interface.cc:253-271先建立H4和watcher，再调用FW_CFG；我们的有效fd同步FW_CFG callback成功与此契约相符。FW_CFG证明transport已就绪，不等于HCI Reset/扫描/配对成功。无fd回调FAIL并返回-ENODEV。
- vendor_interface.cc:95-112的SCO/LPM/audio callbacks只记录结果；启动路径不调用SCO_CFG，故未实现SCO返回FAIL/-EOPNOTSUPP不会阻断HIDL初始化，不能伪报PCM/SCO已配置。
- HIDL关闭先LPM_DISABLE、停watcher、删除H4、USERIAL_CLOSE、POWER_OFF、cleanup、dlclose；LPM_SET_MODE同步成功是STP/WMT拥有睡眠唤醒的有效契约，不制造GPIO命令。
- 已知限制保留并明确：若factory persistently返回负值且HAL仍dlclose adapter，静态持有状态可能随unload丢失。无法用宿主synthetic错误证明实际factory内部handle能恢复；本补丁没有凭空声称修复该不可达/未观察异常。

## 测试
新增 recovery-matrix 对生产源码而非镜像模型作 GNU ld open/clock_gettime/nanosleep host-only包装，20组合：两种transport选择各测试立即成功、4种瞬时errno、混合到第4次成功、四次耗尽、EACCES永久错误、20s阻塞retry、EINTR/调度越过deadline。每次核查fd_array、FW_CFG、closed fd、计数和cleanup；factory fallback绝不调用disable释放direct fd。
run_host.sh: 11 cases / 1077 assertions，0 failures。
run_host.sh --probe-cleanup-failure: 12 cases / 1420 assertions，0 failures。
ASAN_OPTIONS=detect_leaks=0 SANITIZE=1 run_host.sh: 11 cases全部通过，无ASan/UBSan发现。默认LeakSanitizer因当前runtime ptrace sandbox不支持其线程检查而在进程退出时报fatal，未误报为通过，完整日志保留。fd泄漏另以真实匿名pipe/F_GETFD/counter/guard复用验证。
相关代码 host 与 NDK 均使用-Wall -Wextra -Werror，0 warning/0 error。针对这6文件的 git diff --check通过。

## 构建与精确产物
执行 scripts/btgps/bt/build_candidate.sh，ANDROID_NDK r26d 26.3.11579264，armv7a-linux-androideabi28-clang，ARMv7 API28，--no-undefined，RELRO/NOW。构建脚本metadata已同步新的恢复策略。
源码 SHA256: 230171f2f7e9aa8c8b8a89e81ee8d80cb02a426f1e8fdd0f9d30835da5220c03
libbt-vendor.so SHA256: 4cfb5e0aa0a2ad28f62b75cad4ad34670c1e9822c602f29701897c11f6a10530
两次独立构建的so SHA完全一致。
正式候选：bridge_backups/products/products_bt_wmt_mmc_fix_20261129/vendor/libbt-vendor.so
完整source/build/readelf/metadata归档：vendor/products_btvendor_independent_20261129_180832_wg3gTiHO/。
ELF32 ARM、Android note API28/r26d、16-byte BLUETOOTH_VENDOR_LIB_INTERFACE、SONAME、NEEDED仅liblog/libdl/libc均验证通过；无GLIBC/host loader/test-hook导出、无RPATH/RUNPATH/TEXTREL。
补丁：vendor/0001-bt-vendor-bounded-wmt-recovery.patch。
改前六文件保存在bridge_backups/pre_fix_bt_mmc_20261129/z1a9_gpt/对应路径；未修改任何镜像、未触碰硬件、未运行刷机脚本、未提交Git（交主代理整合）。

---

## 附录：MMC 详细记录

# MMC DMA 完成审查（2026-11-29，离线）

## 修改与依据

保留 `fork_linux/drivers/mmc/host/mtk-sd.c` 开始时已有的未提交 DMA 修复，改前原件已保存到 `bridge_backups/pre_fix_bt_mmc_20261129/fork_linux/drivers/mmc/host/mtk-sd.c`。未改 sound、power、iio、rtc、DTS，也未访问设备。

已有修复的关键价值：MT6572 eMMC 在 XFER_COMPL 与 CRC/DMA/timeout 同批出现时不再直接接受整个缓冲区；先屏蔽 data INTEN，停止 DMA 并等待 idle，然后读回/仅 W1C 数据完成状态，合并晚到错误；DMA STOP 或 DMA idle poll timeout 都必须以错误且零字节完成。旧成功分支只看 XFER_COMPL 和 stop->error，确实可把错误传输暴露为完整读成功，这能解释“上层收到坏页”的一种机制，但不能据此断言所有历史损坏皆由它导致。

本轮补齐：

1. `msdc_data_xfer_done` 的 stop-only 完成也必须先在 host->lock 下清空 host->data；此前通用 SD/SDIO stop-only 错误路径可以完成后遗留指针，存在重复完成风险。原已有 mrq/data 匹配校验保留。
2. timeout > DMA(-EIO) > CRC(-EILSEQ) 优先级之后，若 data->error 仍为 0 且 stop 有错误，传播 stop->error；不覆盖已有 data 错误。
3. MT6572 eMMC 成功条件增加 !data->error，避免已有错误又被字节数覆盖为成功。
4. `msdc_start_data` 的 INTEN 读改写与 DMA START 使用 host->lock，避免与 SDIO 中断屏蔽/确认路径的 INTEN RMW 丢更新。没有在 start_data 清空 INT，因为命令发送后、DMA 开始前的数据状态也可能是有效错误证据。

MMC 核本来就会检查 stop.error：`drivers/mmc/core/block.c:mmc_blk_rq_error`（约 1985 行）同时检查 sbc/cmd/stop/data。因此不能声称 stop-only 的 data.error=0 在 block 路径必然是假成功；补传播使 mmc_data 合约及原始请求调用者一致，并避免零字节但 data.error=0 的含混结果。

## IRQ、HSQ 与范围

- msdc_irq 在 host->lock 下读取 INT/INTEN，只确认已使能的位。因此在 eMMC owner 把数据中断屏蔽后，晚到数据错误保留到 DMA idle 后采样。最终读回仅确认 completion_events，不能吞 SDIO/CMD 状态。
- host->data=NULL 是完成所有权 claim，IRQ 与 timeout 的两个竞争调用只有一个可进入停止/下一阶段；测试覆盖重复调用和旧 mrq/data 快照。
- 非 MT6572 eMMC 原有 XFER_COMPL 优先约定保留；其 DMA timeout/混合完成事件语义本轮未扩大改变，测试明确验证。stop-only ownership 和错误传播是通用的纯软件一致性修复。
- msdc_data_xfer_next 继续在没有 SBC 且需要多块 stop 时发 stop，否则 request_done；没有改变 CMD23/CMD12 策略。
- request_done 既有恢复先于 mmc_hsq_finalize_request，正确：HSQ finalize 可同步拉起下一笔请求并重置 host->error；不可在 finalize 后再复位控制器。该已提交修复保留。
- 仍存在驱动原有的 `msdc_reset_hw` reset/FIFO 无界 poll（timeout=0）和 request_timeout 中的无锁前置日志/快照读取；本轮没有证据支持在 DMA 完成补丁中重写整个请求生命周期或硬件复位语义。宿主测试不能证明实际 MMIO 时序、DMA 一致性和控制器复位一定成功；需后续板级压力测试。

## 验证

- 新增 `z1a9_gpt/tests/test_z1_mtk_sd_dma.py`，直接提取实际 C `msdc_data_xfer_done` 及寄存器常量，用 cc -Wall -Wextra -Werror 编译运行 MMIO shim。覆盖 49,152 组初始/晚到六类事件、两种 poll timeout 组合、三类 stop 状态，另有无 stop、已有 error、SD/SDIO、重复和 stale request/data 边界；1 pytest passed。
- 负对照：同一测试指向改前备份实际 C，运行 SIGABRT(-6)，证明可以检测已有缺口；未改动备份。
- 执行要求的 `make -C /home/lxj/claude/6572/fork_linux ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- drivers/mmc/host/mtk-sd.o`：rc=0。仅原有 `msdc_card_busy defined but not used` warning；用同 Kbuild 保存命令独立编译改前备份（增加原目录 -I 以找到 cqhci.h）亦 rc=0 且同 warning，新增 warning=0。
- checkpatch：0 errors / 0 warnings。
- 两仓 git diff --check：通过。
- include/config/kernel.release = `7.0.0-rc7-z1+`，没有设置 LOCALVERSION。

## 产物与提交建议

归档子目录：`bridge_backups/products/products_bt_wmt_mmc_fix_20261129/mmc/`。包含对象、完整源码、基于 HEAD 的累积 patch、宿主测试及候选/基线编译日志。

- mtk-sd.o SHA256: `e8d3a74c38c223a1ca7b773930a4a0e7b15f3fc18cec726d2ac6aba6ffa58a17`
- mtk-sd.c SHA256: `475c486a62a1c8959d6db805d33ec100c814c1c90434ae552df6376a9825c9a3`

建议内核仅独立提交 drivers/mmc/host/mtk-sd.c，标题 `mmc: mtk-sd: reject failed MT6572 eMMC DMA completions`，正文注明 mixed IRQ/late errors/stop and idle timeouts、stop error propagation、0 新增 warning/宿主矩阵通过、板级尚未验证。z1a9_gpt 新增测试另仓提交。子代理按主代理要求未提交，避免夹带现存 sound 和其他无关改动。
