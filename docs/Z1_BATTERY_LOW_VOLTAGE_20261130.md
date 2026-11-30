# Z1 sustained low-voltage indication repair, 2026-11-30

The user reported the device appeared to run out of power while showing an incorrect battery estimate. `mainline_recon/z1_boot_mainline_20261130_134743.log` supplies the following independent observations:

- LK line425: VBAT3756mV before Linux.
- Linux line755: seed66%, latched ADC8=3939mV, fresh BATSNS3468mV, RTC=-61/ENODATA, unplugged.
- Line1272: fresh BATSNS3330mV at22.69s.
- Lines2020/2042: boot completed at238s. Kernel ends around248s and preloader returns; RGU STA0 and eventually `pl_power_off` (2294).

These observations plus the user's report support exhausted/weak supply investigation, but do not conclusively identify the reset source or precise chemical SOC. ADC8 is a wake-up latch, not a simultaneous live measurement. Stock kernel SHA/instruction anchors independently verify the register mapping, scaling/correction and RTC field. An in-range latch cannot prove freshness. The original stock low-voltage tracking cadence has not been independently established as one decrement per second; this repair does not claim to reproduce such a policy.

A definite software defect was reproducible without assuming ADC8 is broken: the old low-voltage UI path reduced its estimate by only one point per10s successful sweep. Starting at66%, even continuously critically low BATSNS needs about650s to reach1%, longer than the observed248s lifetime. A30-observation average can further delay a late voltage fall. Host behavior therefore permits a critically low battery to display tens of percent for minutes. The new preloader `new_spare0=0x2E00` numerically matches46, but its register mapping was not verified; it is not asserted to prove actual published CAPACITY46.

The fix preserves the boot seed/RTC policy and the existing3450/3400mV boundaries. Four consecutive fresh successful sweeps confirm low voltage (spanning at least30s at the driver's10s scheduling interval): <=3450mV limits UI to1%; <=3400mV confirms0%. This indication overrides a high retained/OCV estimate; it is a low-power indicator, not a calibrated coulomb-count measurement. Exposing0% can cause Android's normal low-battery shutdown; the previous code already allowed0 at3400mV, but could take many minutes to reach it. No separate forced-poweroff mechanism was added.

The confirmation counter operates on new BATSNS conversions, not cached readings: the driver requests15 conversions per runtime sweep through the IIO provider, whose RAW path toggles the request and polls ready for each conversion. Work schedules its next invocation10s after completion; CAPACITY sysfs reads return the last result without advancing the counter. Failed ADC/supplier reads, suspend, and gaps longer than60s break confirmation. An initial low sample or three samples across only20s do not trigger the clamp. Cable presence does not bypass low voltage, because cable detection is not proof of sufficient net charging current.

After confirmation, a transient high sample cannot restore the original high estimate. Four successful >3450mV sweeps confirm recovery; UI then rises at most one point per six sweeps rather than0/1→66 immediately. Confirmed critical0 remains0 while voltage stays low, including the3401..3450 band. The0/1 threshold distinction and RTC minimum-stored1 ABI remain explicit. Low/critical entry and recovery emit a BATSNS/UI diagnostic line.

Validation: seed production-header host test includes startup66, both USB states,3400/3401/3450/3451 boundaries, failed-read interruption, false recovery spikes, and gradual recovery. Existing production OAM integration/convergence, startup and persistence/reboot regressions passed. ARM generic-adc-battery.o compiled without warnings. These are offline checks; the new behavior has not been flashed or board-validated. No image was repacked and no device was operated during this work.
