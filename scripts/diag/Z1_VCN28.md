# Z1 MT6572 无线 VCN28 引用修复

12 月 15 日 16:01 串口记录在 212.296934 和 235.094056 秒出现 vcn28 引用不平衡。堆栈的 mtk_wcn_consys_hw_reg_ctrl+0x268/0x2e4 与 11 月 29 日 WMT 模块中 regulator_disable 调用返回位置一致。system 的 WMT_SOC.cfg 选择 co_clock_flag=1，核心上电时不申请 VCN28，但旧关机路径硬传 0，错误释放共用句柄。补丁使开、关、复位均使用 gCoClockFlag，并用互斥锁将核心和 FM/GPS 的引用分开。只记录已成功的使能，关闭失败时保留引用。

## 本机复现

从项目根目录执行。需要原有无线源码归档、BTIF 符号表、已准备好的 ARM 内核编译树和交叉工具链。以下步骤仅在新目录构建外部模块。将 G 指向补丁及测试所在目录。

```bash
set -eu
G="$PWD/z1a9_gpt/scripts/diag"
D="$PWD/bridge_backups/products/products_bt_wmt_mmc_fix_20261129/final_verification/wireless_rebuild"
K="$PWD/out/z1_qmax1200_20261215_112553/linux"
O=$(mktemp -d "$PWD/out/z1_vcn28_replay_XXXXXX")
cp -a "$D/source" "$O/"
M="$O/source/conn_soc"
build_wmt() {
    make -C "$K" ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- M="$M" clean
    make -j5 -C "$K" ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- M="$M" \
        KCFLAGS="-fmacro-prefix-map=$K=$PWD/fork_linux" \
        KBUILD_EXTRA_SYMBOLS="$O/source/btif/Module.symvers" mtk_stp_wmt_soc.ko
    arm-linux-gnueabihf-strip --strip-debug -o "$O/$1" "$M/mtk_stp_wmt_soc.ko"
    sha256sum "$O/$1"
}
build_wmt baseline.ko
cmp "$D/mtk_stp_wmt_soc.ko" "$O/baseline.ko"
patch -d "$O/source" -p1 <"$G/z1_vcn28.patch"
Z1_WMT_SOURCE="$O/source" python3 "$G/test_z1_vcn28.py" -v
build_wmt mtk_stp_wmt_soc.ko
modinfo "$O/mtk_stp_wmt_soc.ko"
```

内核头文件路径会进入模块只读数据，命令中映射为原编译路径。此次复现基线 SHA256 为 d25d9af3d6af23ddbfc580f2edb49aa5147573f97adad8b02970f77b72ae8fad。修复版 SHA256 为 7076884543862001a98e272bf7bbea7ad3faaf8170a70dfc1d9042db059308f1，两次独立编译结果相同。vermagic 为 7.0.0-rc7-z1+ SMP mod_unload ARMv7 p2v8，未定义符号集与旧模块一致。旧编译警告仍在，按位置归一化比较未新增警告。

测试覆盖时钟模式传递、实际 C 引用函数的重复开关、独立引用、模拟调压与使能和禁用失败及三线程并发。未上板，不能由此推断解决整机复位。安装时需同步替换 system 内的模块及加载脚本校验值。实机应复测 Wi-Fi、蓝牙、FM/GPS 开关、休眠唤醒及无线共用，核查 VCN28 警告是否消失。
