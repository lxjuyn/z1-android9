# Z1 charger register audit and remaining battery work (2026-11-30)

This report separates source/host verification from board charging measurements. No board charge current, calibrated battery temperature, or hardware-reset root cause is established by these changes.

## Verified source defects repaired

1. **Charger watchdog triggers must be written, even with unchanged readback.** `z1_charger_hw_init()` and `z1_charger_feed_wdt()` used `regmap_update_bits()` for CHRWDT WR/FLAG_WR. Linux regmap elides the physical write when the requested bits equal their readback. The vendor `pmic_config_interface()` always performs the read/modify/write. The fix uses `regmap_write_bits()` for these four trigger sites, retaining the existing enable, timeout, and protection values. The host mock now models write elision and counts actual writes. A latched-high readback test fails on the old code and passes after the fix. Whether this PMIC's trigger readback stays high in this device's live state still needs board evidence.
2. **The VCDT overvoltage-enable register was mapped incorrectly.** The old driver wrote `CHR_CON1[0]`, but the vendor implementation writes `CHR_CON0[0]`. `CHR_CON1[3:0]` is the low-voltage threshold; writing its bit 0 changed the threshold while failing to explicitly enable HV protection. The fix uses `CHR_CON0[0]` and leaves all threshold fields unchanged. The old local vendor-reference README inherited the same error and has been corrected. Tests enumerate all 256 low-byte values of CON1, preserve active/inactive master state, and require HV_EN to be set in CON0. The pre-fix driver fails this behavioral test.
3. **Inherited LK charging was cut during probe.** The Gemini patch, now reviewed separately, refreshes the full hardware setup, 4.2V CV, 450mA setpoint, 4.3V battery OV protection and watchdog without clearing already-active CHR_EN/CSDAC_EN. It does not merely accept the LK bits as proof of valid setpoints. Offline, half-enabled, unreadable, or failed-critical-refresh cases take the complete disable path. An active handoff is fed while the battery power_supply is still registering. Fault injection covers each refresh operation; only failure of the final optional CSDAC diagnostic read is nonfatal.
4. Initialize the probe snapshot before a failed register read can pass it by value.

Changes 1/4 are the independent kernel commit `2c0806239`, with test commit `8053c47`. The separately reviewed handoff is kernel `112c481f0`, test `58d0bfd`. The register-map correction is a separate subsequent commit; use repository history and product manifests for its final ID.

## Primary references

- [Exact vendor upmu_common.c](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/blob/main/mediatek/platform/mt6572/kernel/drivers/power/upmu_common.c): `upmu_set_rg_vcdt_hv_en`, lines 9–18, writes CHR_CON0; `upmu_set_rg_vcdt_lv_vth`, lines 125–134, writes CHR_CON1. `upmu_set_rg_chrwdt_wr` and `upmu_set_rg_chrwdt_flag_wr` identify their trigger targets.
- [Exact vendor PMIC read/modify/write implementation](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/blob/main/mediatek/platform/mt6572/kernel/drivers/power/pmic_mt6323.c): `pmic_config_interface`, beginning at line 1282, writes through pwrap after the masked merge even if the value is unchanged.
- [Vendor charging sequence](https://github.com/Intelinsidecom/kernel_ckt72_w_kk-mt6572/blob/main/mediatek/platform/mt6572/kernel/drivers/power/charging_hw_pmic.c): hardware init, enable, watchdog-reset functions. Matching local files are under `mainline_recon/vendor_ref_mt6323_charger/`.
- [Linux regmap implementation](https://kernel.googlesource.com/pub/scm/linux/kernel/git/tobin/leaks/+/refs/heads/leaks-next/drivers/base/regmap/regmap.c): `_regmap_update_bits()` checks force-write or changed value. The actual compiled local implementation at `fork_linux/drivers/base/regmap/regmap.c` has the same relevant behavior.

Downloaded vendor sources and their checksums are archived with the new kernel products; the URLs are source provenance, not instructions to execute downloaded code.

## STATUS, ONLINE and battery percentage: what they establish

- USB ONLINE/PRESENT uses the live read-only CHRDET comparator in CHR_CON0[5], with cached fallback on a read error. This proves detected external input, not successful charging, not charger current capability, and not positive net battery current.
- USB STATUS reports CHARGING only when input is present, software setup completed, cleanup is not pending, and both hardware master bits read back enabled. Hardware-cleared bits or pending cleanup report NOT_CHARGING; loss of input reports DISCHARGING. Generic ADC battery mirrors this supplier status for the Z1 OAM path. Existing tests exercise detection, watchdog-cleared bits and cache/error paths. No code here converts ONLINE alone into FULL.
- The 450mA value in the log is a programmed current limit. There is no measured net current channel in the current battery DT. A running device can consume some or all of the input current; a CHARGING status cannot prove the stored charge is increasing.
- Battery temperature remains a fixed 250 (25.0C) placeholder. The existing temperature code also permits out-of-range raw readings as uncalibrated under hardware rails. Neither behavior establishes a working calibrated thermal gate. This round does not invent an NTC curve or relax current/voltage/protection limits.
- USB voltage_now is the AUXADC VCDT-divider tap, not calibrated VBUS. Battery voltage_now is BATSNS. Do not compare the former directly to 5V or infer battery sag from LK VBAT versus BATSNS without accounting for the different sample times/latches.
- The existing OAM seed retains RTC continuity on normal/KPOC boot and applies the vendor 200mV charger offset to ADC8. ADC8 is a latch and may be stale; loaded BATSNS is a different observation. The sustained-low-voltage UI patch (`16b9b8860`) bounds how long a high retained/OCV estimate can conceal fresh low terminal voltage. It does not repair weak batteries, guarantee exact state of charge, or validate the actual ADC8 charging-offset calibration.

## Host verification and product boundary

Run `python3 z1a9_gpt/scripts/tests/test_z1_charger_faults.py`: 21 state/fault groups pass, including 26 enable fault points, four watchdog-feed fault points, all critical handoff refresh faults, the latched-trigger regression and CON1 threshold preservation. The corresponding tests against archived pre-fix source fail for the intended reasons. ARM `dtbs zImage modules` builds must be checked in the referenced product build log.

The driver is built in (`CONFIG_CHARGER_Z1_MT6323=y`), so these fixes require a new boot image; copying a module cannot change the live charger. The full 900MiB system does not need reflashing for these built-in fixes. Keep the known board DT/bootargs/MMC/PWM configuration when repacking, recompute initrd-end, and verify actual boot contents. New kernel products include codec/AFE repairs and the sustained-low-voltage UI code already present in HEAD.

## Board acceptance still required

1. Cold battery and powered KPOC handoff: verify the new kernel build identity; require the preservation message only for a complete live LK state, with no momentary master disable.
2. Monitor CHRDET, both master bits, CHRWDT registers, STATUS and BATSNS across idle/load, USB unplug/replug and sleep/resume. Confirm no repeated four-second charge loss or unexpected re-enable cycling.
3. Compare CHARGING status and programmed setpoint with an independent current measurement or a correctly calibrated ISENSE/BATSNS current path. Observe battery terminal voltage over a meaningful interval at controlled load.
4. Verify sustained-low-voltage UI behavior, gradual recovery, warm reboot RTC continuity and low-voltage shutdown independently of audio/reset tests.
5. Calibrate the battery NTC and ADC8 charging offset before claiming calibrated temperature, exact SOC or full-charge termination. Do not increase charging current or disable hardware protections merely to mask reset symptoms.
6. Audio-start/unlock hardware reset remains a separate unresolved acceptance item; successful host tests and charger repair do not prove its cause.
