#!/usr/bin/env bash
# Offline build only: no device nodes, image mutations or flashing.
set -euo pipefail
REPO=$(cd -- "$(dirname -- "$0")/../.." && pwd)
WORKSPACE=$(cd -- "$REPO/.." && pwd)
BASE=${Z1_CONNSYS_BASE:-$WORKSPACE/bridge_backups/products/products_r7_wmt_nested_psm_20261125_163525.vx97bRpm/source.tar.gz}
KERNEL=${KERNEL_DIR:-$WORKSPACE/fork_linux}
DEST=${1:?Usage: build_combined.sh NEW_OUTPUT_DIRECTORY}
mkdir -p -- "$DEST"
DEST=$(cd -- "$DEST" && pwd)
[[ ! -e "$DEST/source" ]] || { echo 'Refusing to overwrite existing source tree' >&2; exit 1; }
printf '%s  %s\n' c13efc3fa76127c49c8db0335794256e99ec6a93f0bf8a3d62e7f7f5934813af "$BASE" | sha256sum -c -
[[ -s "$KERNEL/Module.symvers" ]] || { echo 'A complete kernel Module.symvers is required' >&2; exit 1; }
[[ $(cat "$KERNEL/include/config/kernel.release") == 7.0.0-rc7-z1+ ]] || exit 1
mkdir -- "$DEST/source"
tar xzf "$BASE" -C "$DEST/source" --strip-components=1
for change in compat_wakeup_osal_c.diff compat_wakeup_osal_h.diff \
    compat_wakeup_wmt_plat_alps.diff emi_base_0xbe080000.diff; do
    diff="$REPO/wifi/conn_soc_wmt_emi/$change"
    src=$(sed -n '1s/^--- \([^[:space:]]*\).*/\1/p' "$diff")
    patch --batch --fuzz=0 "$DEST/source/${src%.orig}" "$diff"
done
for diff in \
    "$REPO/wifi/conn_soc_psm/0001-defer-nested-psm-enable.patch" \
    "$REPO/scripts/btgps/bt/patches/0001-btif-rx-vfifo-current-wrap.patch" \
    "$REPO/bluetooth/conn_soc_patches/0002-stpbt-coalesce-h4-writev-r7.patch" \
    "$REPO/wifi/conn_soc_psm/0002-guard-psm-exchange-and-operation-lifetime.patch"; do
    patch --batch --fuzz=0 -d "$DEST/source" -p1 -i "$diff"
done
python3 "$REPO/wifi/conn_soc_psm/test_defer_psm.py" "$DEST/source" | tee "$DEST/host-tests.log"
make -C "$KERNEL" ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- \
    M="$DEST/source/btif" modules > "$DEST/btif-build.log" 2>&1
make -C "$KERNEL" ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- \
    M="$DEST/source/conn_soc" KBUILD_EXTRA_SYMBOLS="$DEST/source/btif/Module.symvers" \
    modules > "$DEST/conn-build.log" 2>&1
for entry in btif/mtk_btif_drv conn_soc/mtk_stp_wmt_soc \
    conn_soc/mtk_stp_bt_soc conn_soc/mtk_wmt_wifi_soc; do
    name=${entry##*/}
    arm-linux-gnueabihf-strip --strip-debug -o "$DEST/$name.ko" "$DEST/source/$entry.ko"
    [[ $(modinfo -F vermagic "$DEST/$name.ko") == '7.0.0-rc7-z1+ SMP mod_unload ARMv7 p2v8 ' ]] || exit 1
    modinfo "$DEST/$name.ko" >> "$DEST/modules.modinfo"
done
[[ $(modinfo -F depends "$DEST/mtk_stp_wmt_soc.ko") == mtk_btif_drv ]] || exit 1
[[ $(modinfo -F depends "$DEST/mtk_stp_bt_soc.ko") == mtk_stp_wmt_soc ]] || exit 1
[[ $(modinfo -F depends "$DEST/mtk_wmt_wifi_soc.ko") == mtk_stp_wmt_soc ]] || exit 1
cp -- "$KERNEL/.config" "$DEST/kernel.config"
cp -- "$KERNEL/Module.symvers" "$DEST/kernel.symvers"
cp -- "$DEST/source/btif/Module.symvers" "$DEST/btif.Module.symvers"
cp -- "$DEST/source/conn_soc/Module.symvers" "$DEST/mtk_stp_wmt_soc.Module.symvers"
git -C "$KERNEL" rev-parse HEAD > "$DEST/kernel-commit.txt"
(cd -- "$DEST" && sha256sum ./*.ko ./*.symvers kernel.config > SHA256SUMS)
echo "Offline combined radio build and dependency checks passed: $DEST"
