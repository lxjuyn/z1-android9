#!/usr/bin/env python3
"""Behavioral regressions against production MT6323 charger C, with bus faults.

The fixed RGS status bits are from vendor upmu_hw.h/upmu_common.c and
FuQuan233 android_kernel_aic_a1260 at 990c5fc2207f0c787fdff75d38ef3c1003768fd9.
Pass --charger-source to reproduce the failures against a saved pre-fix file.
"""

import argparse
from pathlib import Path

from test_z1_charger_faults import build_harness, run_harness


CASES = r'''
static void setup_charge(struct z1_charger *chg)
{
	reset_charger(chg);
	chg->online = true;
	chg->bat_psy = &battery;
	battery_present = 1;
	map.regs[MT6323_CHR_CON0] = BIT(5);
}

static void assert_stopped(struct z1_charger *chg)
{
	CHECK(!chg->charging);
	CHECK(!chg->disable_pending);
	CHECK(!(map.regs[MT6323_CHR_CON0] & (BIT(3) | BIT(4))));
}

static void test_temperature_bounds(void)
{
	const int bad[] = {-1, 501, -100, 1337000, INT_MIN, INT_MAX};
	const int good[] = {0, 1, 250, 499, 500};
	struct z1_charger chg;
	unsigned int i;
	for (i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
		setup_charge(&chg);
		battery_temp = bad[i];
		z1_charger_apply(&chg, true);
		assert_stopped(&chg);
		CHECK(count_operations(OP_UPDATE, MT6323_CHR_CON0) == 0);
		/* Same value must also stop an already-running charger. */
		chg.charging = true;
		map.regs[MT6323_CHR_CON0] |= BIT(3) | BIT(4);
		z1_charger_apply(&chg, true);
		assert_stopped(&chg);
	}
	for (i = 0; i < sizeof(good) / sizeof(good[0]); i++) {
		setup_charge(&chg);
		battery_temp = good[i];
		z1_charger_apply(&chg, true);
		CHECK(chg.charging);
	}
	puts("PASS TEMP-cold-hot-invalid-never-bypasses-range-gate");
}

static void test_rgs_faults_latched(void)
{
	const unsigned int regs[] = {MT6323_CHR_CON0, MT6323_CHR_CON7};
	const unsigned int bits[] = {BIT(7), BIT(12)};
	struct z1_charger chg;
	unsigned int i;
	int retry;
	for (i = 0; i < 2; i++) {
		setup_charge(&chg);
		map.regs[regs[i]] |= bits[i];
		z1_charger_apply(&chg, true);
		assert_stopped(&chg);
		/* A transient comparator clearing is not an unplug. */
		map.regs[regs[i]] &= ~bits[i];
		for (retry = 0; retry < 8; retry++) {
			z1_charger_apply(&chg, true);
			assert_stopped(&chg);
		}
		map.regs[MT6323_CHR_CON0] &= ~BIT(5);
		CHECK(z1_charger_update(&chg));
		map.regs[MT6323_CHR_CON0] |= BIT(5);
		z1_charger_update(&chg);
		CHECK(chg.charging);
	}
	/* CON6[VBAT_OV_DET] under high-ESR load (<4.45V) must not unplug-lock. */
	{
		setup_charge(&chg);
		map.regs[MT6323_CHR_CON6] |= BIT(6);
		battery_voltage = 4344000;
		adc_mv = 4344;
		z1_charger_apply(&chg, true);
		CHECK(chg.charging);
		CHECK(!chg.fault_latched);
		/* True runaway VBAT_OV_DET with BATSNS >= 4.45V stops active charge. */
		battery_voltage = 4500000;
		adc_mv = 4500;
		z1_charger_apply(&chg, true);
		assert_stopped(&chg);
		battery_voltage = 3582000;
		adc_mv = 3461;
	}
	puts("PASS RGS-input-OV-and-battery-absent-latch-and-CON6-BATSNS-guard");
}

static void test_hardware_stop_recovers_safely(void)
{
	struct z1_charger chg;
	setup_charge(&chg);
	z1_charger_apply(&chg, true);
	CHECK(chg.charging);
	map.regs[MT6323_CHR_CON0] &= ~BIT(4);
	z1_charger_apply(&chg, true);
	assert_stopped(&chg);
	CHECK(!chg.fault_latched);
	/* Next poll recovers charging if RGS_CHRDET stays online without hard faults. */
	z1_charger_apply(&chg, true);
	CHECK(chg.charging);

	/* Active LK handoff with stale CON6=0x0043 (VBAT_OV_DET before hw_init)
	 * must preserve active charging rather than locking out USB power.
	 */
	reset_charger(&chg);
	map.regs[MT6323_CHR_CON0] =
		BIT(Z1_CHR_CON0_RGS_CHRDET_SHIFT) |
		Z1_CHR_CON0_CSDAC_EN | Z1_CHR_CON0_CHR_EN;
	map.regs[MT6323_CHR_CON6] = 0x0043;
	chg.online = true;
	z1_charger_probe_handoff(&chg, 0, map.regs[MT6323_CHR_CON0]);
	CHECK(chg.charging);
	CHECK(!chg.fault_latched);
	puts("PASS hardware-stop-syncs-state-and-recovers-without-unplug-lockout");
}

static void test_detection_bus_error_stops_active_charge(void)
{
	struct z1_charger chg;
	setup_charge(&chg);
	z1_charger_apply(&chg, true);
	CHECK(chg.charging);
	map.operation_count = 0;
	map.fault_at = 0;
	z1_charger_update(&chg);
	assert_stopped(&chg);
	/* Unknown detection is not a false unplug or a fault-latch reset. */
	CHECK(chg.online);
	puts("PASS CHRDET-read-error-stops-active-charge-without-faking-unplug");
}


#ifdef Z1_HAS_SAFETY_LATCH
static void test_partial_fault_snapshot(void)
{
	struct z1_charger chg;
	unsigned int c0;
	int i;
	for (i = 0; i < 2; i++) {
		setup_charge(&chg);
		map.regs[MT6323_CHR_CON0] |= BIT(7);
		map.fault_at = i + 1;
		CHECK(z1_charger_check_faults(&chg, &c0) == -EIO);
		CHECK(chg.fault_latched & Z1_FAULT_INPUT_OV);
		map.regs[MT6323_CHR_CON0] &= ~BIT(7);
		z1_charger_apply(&chg, true);
		assert_stopped(&chg);
		/* A later detection-read error must not clear the known latch. */
		map.fault_at = map.operation_count;
		z1_charger_update(&chg);
		CHECK(chg.fault_latched & Z1_FAULT_INPUT_OV);
	}
	puts("PASS positive-fault-survives-later-status-and-CHRDET-read-errors");
}

static void test_enable_fault_race(void)
{
	struct z1_charger chg;
	int i, first_master = -1, last_setup = -1, master_writes;
	setup_charge(&chg);
	CHECK(z1_charger_enable(&chg) == 0);
	for (i = 0; i < map.operation_count; i++) {
		struct operation *op = &map.operations[i];
		if (op->kind == OP_UPDATE && op->reg == MT6323_CHR_CON10)
			last_setup = i;
		if (op->kind == OP_UPDATE && op->reg == MT6323_CHR_CON0 &&
		    op->mask == (BIT(3) | BIT(4))) first_master = i;
	}
	CHECK(last_setup > 0 && first_master > last_setup);
	for (i = 0; i < 3; i++) {
		int j;
		setup_charge(&chg);
		map.change_at = i == 0 ? last_setup : first_master + 1;
		map.change_reg = MT6323_CHR_CON0;
		map.change_set = i < 2 ? BIT(7) : 0;
		map.change_clear = i == 2 ? BIT(5) : 0;
		CHECK(z1_charger_enable(&chg) == (i < 2 ? -EPERM : -ENODEV));
		if (i < 2) CHECK(chg.fault_latched & Z1_FAULT_INPUT_OV);
		master_writes = 0;
		for (j = 0; j < map.operation_count; j++) {
			struct operation *op = &map.operations[j];
			if (op->kind == OP_UPDATE && op->reg == MT6323_CHR_CON0 &&
			    op->mask == (BIT(3) | BIT(4))) master_writes++;
		}
		CHECK(master_writes == (i == 0 ? 0 : 1));
	}
	puts("PASS faults-before-master-and-during-readback-prevent-retries");
}

static void test_fault_stop_failure_retains_watchdog(void)
{
	struct z1_charger chg;
	unsigned int c13_writes, c15_writes;
	int i;
	setup_charge(&chg);
	z1_charger_apply(&chg, true);
	CHECK(chg.charging);
	map.regs[MT6323_CHR_CON0] |= BIT(7);
	map.master_sticky_mask = BIT(3) | BIT(4);
	c13_writes = map.writes[MT6323_CHR_CON13];
	c15_writes = map.writes[MT6323_CHR_CON15];
	for (i = 0; i < 8; i++) {
		z1_charger_apply(&chg, true);
		CHECK(chg.disable_pending);
		CHECK(map.regs[MT6323_CHR_CON13] & BIT(4));
		CHECK(map.writes[MT6323_CHR_CON13] == c13_writes);
		CHECK(map.writes[MT6323_CHR_CON15] == c15_writes);
	}
	map.master_sticky_mask = 0;
	z1_charger_apply(&chg, true);
	assert_stopped(&chg);
	CHECK(chg.fault_latched & Z1_FAULT_INPUT_OV);
	puts("PASS failed-fault-stop-keeps-WDT-armed-without-refeeding");
}

static void test_baton_after_enable_and_temperature_block(void)
{
	struct z1_charger chg;
	unsigned int c0;
	setup_charge(&chg);
	/* Disabled detector must not create a false positive latch. */
	map.regs[MT6323_CHR_CON7] = BIT(12);
	CHECK(z1_charger_check_faults(&chg, &c0) == 0);
	CHECK(!chg.fault_latched);
	/* But detector is enabled and checked before master enable. */
	z1_charger_apply(&chg, true);
	assert_stopped(&chg);
	CHECK(chg.fault_latched & Z1_FAULT_BATTERY_ABSENT);
	setup_charge(&chg);
	battery_temp = 501;
	map.regs[MT6323_CHR_CON0] |= BIT(7);
	z1_charger_apply(&chg, true);
	assert_stopped(&chg);
	CHECK(chg.fault_latched & Z1_FAULT_INPUT_OV);
	puts("PASS BATON-after-init-before-master-and-faults-under-TEMP-block");
}

static void test_watchdog_gap_telemetry(void)
{
	struct z1_charger chg;
	setup_charge(&chg);
	mock_time_ms = 1000;
	CHECK(z1_charger_enable(&chg) == 0);
	CHECK(chg.have_wdt_timestamp && chg.last_wdt_ms == 1000);
	mock_time_ms = 3000;
	CHECK(z1_charger_feed_wdt(&chg) == 0);
	CHECK(chg.max_wdt_gap_ms == 2000);
	mock_time_ms = 6500;
	CHECK(z1_charger_feed_wdt(&chg) == 0);
	CHECK(chg.max_wdt_gap_ms == 3500);
	mock_time_ms = 7000;
	map.fault_at = map.operation_count + 1;
	CHECK(z1_charger_feed_wdt(&chg) == -EIO);
	CHECK(chg.last_wdt_ms == 6500);
	CHECK(z1_charger_disable(&chg) == 0);
	CHECK(!chg.have_wdt_timestamp);
	mock_time_ms = 100000;
	CHECK(z1_charger_enable(&chg) == 0);
	CHECK(chg.max_wdt_gap_ms == 3500);
	puts("PASS WDT-gap-counts-successful-feeds-only-no-offline-gap");
}
#endif

int main(int argc, char **argv)
{
	if (argc != 2) return 2;
	switch (atoi(argv[1])) {
	case 0: test_temperature_bounds(); break;
	case 1: test_rgs_faults_latched(); break;
	case 2: test_hardware_stop_recovers_safely(); break;
	case 3: test_detection_bus_error_stops_active_charge(); break;
#ifdef Z1_HAS_SAFETY_LATCH
	case 4: test_partial_fault_snapshot(); break;
	case 5: test_enable_fault_race(); break;
	case 6: test_fault_stop_failure_retains_watchdog(); break;
	case 7: test_baton_after_enable_and_temperature_block(); break;
	case 8: test_watchdog_gap_telemetry(); break;
#endif
	default: return 2;
	}
	return 0;
}
'''


def run_cases(source):
    harness = build_harness(source).split("\nstatic void test_enable_success", 1)[0]
    count = 9 if "static int z1_charger_check_faults(" in source else 4
    run_harness(harness + CASES, arguments=[str(i) for i in range(count)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--charger-source", type=Path, default=
                        Path(__file__).resolve().parents[3] /
                        "fork_linux/drivers/power/supply/z1_charger.c")
    run_cases(parser.parse_args().charger_source.read_text())


def test_safety_fault_latches():
    source = Path(__file__).resolve().parents[3] / "fork_linux/drivers/power/supply/z1_charger.c"
    run_cases(source.read_text())


if __name__ == "__main__":
    main()
