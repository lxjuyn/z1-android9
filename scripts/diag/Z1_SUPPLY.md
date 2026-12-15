# Z1 供电和无线验证候选版

基线为 18622326 开头的 OC pause 版。配套 system 必须从 84e3c92c 开头的 900 MiB 原始镜像构建。仅电源版沿用旧 WMT 校验值。含无线修复的版本必须 boot 与 system 配套，不能交叉使用。两者均不包含 userdata。

## 本地重现

在 OC pause 对应内核源树的独立副本应用 z1_supply.patch，使用原配置按项目规范重编 ARM zImage。无线模块复现方法见 Z1_VCN28.md。运行前按本地路径设置 BASE、KERNEL、DEST，分别指向 OC pause 镜像、重编的 zImage 和不存在的输出目录。选配无线修复时还需 SYSTEM 和 MODULE。

```bash
G=z1a9_gpt/scripts/diag
export PYTHONPATH="z1a9_gpt/scripts:$G"
python3 "$G/z1_supply_build.py" "$BASE" "$KERNEL" "$DEST"
python3 "$G/z1_supply_build.py" "$BASE" "$KERNEL" "${DEST}_pair" "$SYSTEM" "$MODULE"
```

对测试用的 test_z1_charge_policy.py 独立副本应用 z1_supply_test.patch，更新首次静置的时间与安静窗口输入，保留内阻降额断言。指定 Z1_QMAX_TREE、Z1_CHARGE_TESTS、Z1_WMT_SOURCE、Z1_DESKTOP 分别指向内核树、模拟 PMIC 测试目录、WMT 的 source 目录和输出目录。执行 test_z1_supply、test_z1_vcn28 及原有驱动和启动回归。

## 验证边界

- 正常安全监测保持不变。过流复查仅在触发后启动。累计充电 150 秒且采样稳定才做首次断充估算。之后满足电压和采样条件才会按累计充电 180 秒复测。无有效阻抗不再每 9 秒重试。暂停充电不等于电池零电流。
- 供电在线但停充时不复用过期充电电压，不沿用上升中的电量修正。RTC 遗失、换电池及电池净电流准确性尚未实测。
- 桌面阶段故障停充、USB 在线且电压连续五次低于 3.35 V 时复核电压、停充状态、供电状态，再请求有序关机。需要验证接线关机进入充电界面的行为。恢复后仅连续两次健康充电才解除用户态故障限频，仍遵循内核预算。
- 检查无线开关时 VCN28 计数告警是否消失。串口 z1native-live 和 z1native-prev 只新增特定进程、信号和前五帧系统库信息。抓到早期崩溃时保留原始 tombstone。还不能确认异常复位、软件黑屏或过流测量问题已消除。
