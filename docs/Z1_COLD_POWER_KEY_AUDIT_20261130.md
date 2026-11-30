# Z1 cold power-key / charger-dependent startup audit — 2026-11-30

Scope: read-only source and historical-log comparison. No kernel changes, builds, serial writes, reboot, or flashing were performed by this audit. User observation: after shutdown, battery-only power-key startup fails, whereas connecting a charger first permits startup. This distinction is real evidence but does not by itself identify a specific RTC bit or prove a weak battery.

## Repositories checked

- [FuQuan233/android_bootloader_jiabo_z1](https://github.com/FuQuan233/android_bootloader_jiabo_z1), pinned tree/commit `bcadfd8cd03107752f4814cc2ce6cffa11c9d34c`. Its README identifies j72_z1/MT6572 and supplies Preloader/LK board configuration and PMT/GPT builds. This is directly relevant to Z1 boot policy; it is not proof that the source is byte-identical to this board's 2022 Preloader.
- [FuQuan233/android_kernel_aic_a1260](https://github.com/FuQuan233/android_kernel_aic_a1260/tree/kernel-6.18), branch `kernel-6.18`, commit `990c5fc2207f0c787fdff75d38ef3c1003768fd9`; despite its repository name, it contains `arch/arm/boot/dts/mediatek/mt6572-jiabo-z1.dts` and MT6323 drivers. The relevant source snapshots were downloaded on 2026-11-30 into `/tmp/fuquan_z1_kernel/`.
- [FuQuan233/android_device_jiabo_z1](https://github.com/FuQuan233/android_device_jiabo_z1/tree/lineage-24.0), tree/commit `4441f8e041d3499d53c94bf49efacdef42a0a6d1`, branch `lineage-24.0`. Android device configuration is useful context but does not execute before Preloader or when PMIC power is genuinely off.

## What the bootloader actually decides

[Preloader platform.c](https://github.com/FuQuan233/android_bootloader_jiabo_z1/blob/bcadfd8cd03107752f4814cc2ce6cffa11c9d34c/mediatek/platform/mt6572/preloader/src/drivers/platform.c#L392) checks, in order: RTC boot status, WDT reset/bypass reason, live power key (`mtk_detect_key(8)`), USB/charger presence, and the enabled RTC two-second reboot condition. If none qualifies, it prints `Unknown boot!` and explicitly calls `pl_power_off()` (local downloaded source lines392–443; web-rendered line positions differ).

[mtk_key.c](https://github.com/FuQuan233/android_bootloader_jiabo_z1/blob/bcadfd8cd03107752f4814cc2ce6cffa11c9d34c/mediatek/platform/mt6572/preloader/src/drivers/mtk_key.c#L263) maps power-key code8 to `pmic_detect_powerkey()`. [mtk_pmic_6323.c](https://github.com/FuQuan233/android_bootloader_jiabo_z1/blob/bcadfd8cd03107752f4814cc2ce6cffa11c9d34c/mediatek/platform/mt6572/preloader/src/drivers/mtk_pmic_6323.c#L531) reads the live CHRSTATUS PWRKEY_DEB bit: one means released, zero means pressed. This is not Linux's input IRQ state. The debug `powerKey` printed during PMIC init and the later boot-policy sample occur at different times, separated by RTC setup/calibration. A short key pulse that has ended by the second sample can fail that policy check.

The same platform source's `usb_accessory_in()` enables a 450mA charging setpoint as early as possible specifically to sustain low-battery startup, and USB presence itself provides an accepted boot reason. Thus charger-first startup changes **both supply conditions and boot policy**. Its success alone cannot distinguish those causes. The board-specific `mediatek/custom/j72_z1/lk/power_off.c:31–42` calls RTC power-down, then continuously checks charger presence and resets when a charger appears; the LK KPOC policy separately accepts a currently pressed key or WDT bypass as a reason to enter normal boot. This provides a concrete charger-first escape path without proving the battery-only key path is electrically broken.

## BBPU, power-off and two-second state

- Local `fork_linux/drivers/power/reset/mt6323-poweroff.c:31` writes `RTC_BBPU_KEY` alone, then WRTGR. FuQuan's MT6323 file is byte-identical (SHA256 `7ce333b601878e3a2a9aa60c2b3d0f9509b7aff49738ce9bffab168af1d402da`). Therefore that repository provides no different MT6323 implementation to copy as an already-proven fix.
- Vendor [Preloader mt_rtc.c:635–644](https://github.com/FuQuan233/android_bootloader_jiabo_z1/blob/bcadfd8cd03107752f4814cc2ce6cffa11c9d34c/mediatek/platform/mt6572/preloader/src/drivers/mt_rtc.c#L635) and [LK mt_rtc.c:102–111](https://github.com/FuQuan233/android_bootloader_jiabo_z1/blob/bcadfd8cd03107752f4814cc2ce6cffa11c9d34c/mediatek/platform/mt6572/lk/mt_rtc.c#L102) unlock RTC write protection and power down using KEY|AUTO|PWREN (`0x4309`), with BBPU bit2 clear. The local kernel uses KEY-only (`0x4300`). This is a genuine source difference worth a **controlled** shutdown experiment; it is not proof that adding AUTO/PWREN repairs power-key cold start.
- The vendor header defines PWREN as permitting alarm to assert BBPU; AUTO drops BBPU when external reset goes low. Those definitions do not state that PWREN directly enables the physical power key. Do not rename PWREN as “power-key enable” in a patch or report.
- FuQuan's additional RTC power-off helper in `drivers/rtc/rtc-mt6397.c:138–179` does perform an explicit unlock, clock-user handling and KEY|AUTO|PWREN, but registration is controlled by PMIC match data and its caller is **MT6350**, not this MT6323. It must not be copied to Z1 merely because both use RTC BBPU.
- Vendor RTC two-second logic (`mt_rtc.c:958–1011`) snapshots enabled mode/status, clears the status, and suppresses this automatic reboot interpretation after IPO-shutdown PDN2 bit7. This is separate from live power-key detection. Existing logs contain calibration/status diagnostics but do not establish that a stale two-second flag caused the reported cold-start failure.

## Runtime key bugs are separate

FuQuan's [mtk-pmic-keys.c](https://github.com/FuQuan233/android_kernel_aic_a1260/blob/kernel-6.18/drivers/input/keyboard/mtk-pmic-keys.c) adds `toggle_intsel=true` for MT6323, initializes the selector for the next press, and selects the opposite transition after each observed pressed/released event. Local `fork_linux/drivers/input/keyboard/mtk-pmic-keys.c:205–225` reads/reports state without toggling INTSEL; setup at236–245 fixes the selector to1. This is a concrete candidate for missing runtime press/release transitions or key-state imbalance and should be tested as such. It cannot execute when the SoC is genuinely off and cannot by itself explain absence of all Preloader output.

Local board DTS sets `power-off-time-sec=<5>` (`mt6572-z1.dts:606`), while the driver directly shifts the value into the two-bit MT6323 reset-time field (`mtk-pmic-keys.c:170–176`, mask bits9:8). The resulting encoded field is1, not literal5. This source/ABI mismatch deserves a separately scoped fix using the documented MT6323 encoding/seconds mapping; it controls **long-press reset**, not cold power-on acceptance. Do not claim the current device implements a verified five-second power-off.

The FuQuan Z1 DTS uses PMIC EINT16 LEVEL_HIGH, the same effective polarity as the current local board declaration. A stale local comment claims LEVEL_LOW; the external reference does not support changing polarity as a cold-start fix.

## Existing board evidence and its limits

LF line numbers below use `rg -an`; avoid Python `splitlines()` because CRs in these logs change displayed line counts.

- `mainline_recon/z1_boot_mainline_20261130_134743.log:44,114,116` records Press followed by Power-key boot. At749 input was absent (`CHR_CON0=0x0001 online=0`), and755 records supplied0. This proves battery-only key boot was possible in that earlier session. It does not contradict the user's current reproducible post-shutdown observation, and it does not prove current battery condition is adequate.
- That session's755 BATSNS3468mV, then1272 voltage3330000uV, provides evidence of severe loaded voltage drop. It does not measure present off-state voltage/current.
- `mainline_recon/z1_boot_mainline_20261130_222658.log:5379–5382` and13875–13879 show released key, Unknown boot and Preloader power-off. These establish boot-policy rejection for those particular reset passes. They occur following resets; **do not treat a released key after a reset as proof that the first deliberate power-key press was missed**.
- No current controlled shutdown/next battery-only button attempt has yet captured the full sequence from Linux `reboot: Power down` through the first subsequent PMIC/Preloader sample. That evidence is needed before attributing the user observation to BBPU, key timing or battery sag.

## Minimal next experiment and candidate repair paths

Keep CH340 capture running before any hardware change; one operator/writer only. First capture a controlled normal shutdown and its final kernel messages. With the computer download cable absent, attempt battery-only startup while recording the initial key press until the first Preloader key/boot-reason output. Then compare charger-first under the same key timing. Do not repeatedly hard-reset an active filesystem to run this test.

Classify the **first** attempt:

| First observable stage | Implication | Repair/evidence path |
| --- | --- | --- |
| No Preloader/UART output at all | PMIC power-on/hold, battery/contact path, or UART visibility; Linux input IRQs cannot run | Confirm UART remains connected; compare terminal battery voltage/VSYS during press and PMIC power-on/reset state. Audit preceding actual shutdown BBPU/unlock operation; consider one isolated board-gated vendor-compatible power-off candidate only with rollback/recovery available. |
| Preloader starts, then live key reads released and Unknown boot | SoC did power on; boot reason was rejected | Hold until the *later* boot-policy sample and correlate key voltage/debounce. If required, propose a narrow latched/qualified key-start or bounded acceptance-window change in a reviewable bootloader candidate, retaining USB/download/recovery policy. Do not blanket-force all unknown boots to normal. |
| Preloader/LK detects key but low battery/drop/repeated reset follows | Key wake works; supply/load or LK low-battery policy remains | Compare loaded voltage, battery path and charger early-current behavior. Charge/battery repairs and controlled load testing take priority over altering input handling or bypassing thresholds. |
| Linux is already running/suspended, key press/release events fail | Runtime PMIC IRQ/INTSEL/wake path | Test and port scoped MT6323 INTSEL toggling and validate long-press encoding; verify input events and wake separately from true shutdown startup. |

No kernel/bootloader source was changed in this audit. The already-built #178 charger candidate addresses a separate known cut-charge/startup problem and does not contain a claimed cold-power-key fix.
