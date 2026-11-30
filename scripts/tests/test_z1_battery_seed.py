#!/usr/bin/env python3
"""Compile and run the Z1 RTC SOC seeding policy on the host."""

import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest


SUPPLY = Path(__file__).resolve().parents[3] / "fork_linux/drivers/power/supply"

HARNESS = r"""
#include <assert.h>
#include "z1_battery_oam.h"
#include "z1_battery_seed.h"

int main(void)
{
	const struct z1_oam_point points[] = {
		{ 4200, 0, 100 },
		{ 3900, 40, 200 },
		{ 3800, 40, 250 },
		{ 3400, 100, 300 },
	};
	const struct z1_oam_profile profile = { points, 4 };
	struct z1_oam_state state = {};

	/* Raw ADC8 calibration and valid OCV never depend on boot BATSNS. */
	assert(z1_battery_boot_ocv_mv(4080, true) == 3880);
	assert(z1_battery_boot_ocv_mv(3880, false) == 3880);
	assert(z1_battery_boot_ocv_mv(3400, false) == 3400);
	assert(z1_battery_boot_ocv_mv(4350, false) == 4350);
	assert(z1_battery_boot_ocv_mv(4351, false) == -1);
	assert(z1_battery_boot_ocv_mv(4451, true) == -1);
	assert(z1_battery_boot_ocv_mv(4450, true) == 4250);
	assert(z1_battery_boot_ocv_mv(0, true) == -1);
	assert(z1_battery_boot_ocv_mv(907, false) == -1);
	assert(z1_battery_boot_ocv_mv(7207, false) == -1);
	assert(z1_battery_boot_ocv_mv(2999, false) == -1);
	for (int mode = 0; mode <= 9; mode++) {
		/* Cold-load sag does not veto an independent valid OCV. */
		assert(z1_battery_seed_soc(60, -1, 3538, true, 3880, mode) == 60);
		/* Same retained59 survives charge boost and restart sag. */
		assert(z1_battery_seed_soc(100, 59, 4290, true, -1, mode) == 59);
		assert(z1_battery_seed_soc(0, 59, 3461, true, -1, mode) == 59);
		assert(z1_battery_seed_soc(2, 59, 3582, true, -1, mode) == 59);
		assert(z1_battery_seed_soc(0, 59, 3461, false, 3880, mode) == 59);
	}
	for (int byte = -1; byte <= 255; byte++) {
		int expected = byte >= 1 && byte <= 100 ? byte : 60;
		assert(z1_battery_seed_soc(60, byte, 3538, true, 3880, 0) == expected);
	}
	/* No claimed reset-cause information in NORMAL/KPOC mode. */
	assert(z1_battery_seed_soc(100, 2, 4280, false, 4280, 0) == 2);
	/* On unknown paths, independently agreeing unplugged samples detect
	 * a grossly inconsistent retained value; a loaded sample cannot. */
	assert(z1_battery_seed_soc(100, 2, 4280, false, 4280, -1) == 100);
	assert(z1_battery_seed_soc(0, 90, 3300, false, 3300, -1) == 0);
	assert(z1_battery_seed_soc(60, 2, 3538, false, 3880, -1) == 2);
	assert(z1_battery_seed_soc(100, 2, 4290, true, 4290, -1) == 2);
	assert(z1_battery_seed_soc(0, 59, 3461, false, -1, -1) == 59);
	for (int soc = -1; soc <= 101; soc++) {
		assert(z1_battery_persist_soc(soc, false) == -1);
		int expected = soc < 0 || soc > 100 ? -1 : (soc ? soc : 1);
		assert(z1_battery_persist_soc(soc, true) == expected);
	}
	/* One boot transient must not fill a thirty-observation low window. */
	struct z1_battery_ui ui = {};
	assert(z1_battery_ui_update(&ui, 59, 3300, true) == 59);
	for (int i = 0; i < 40; i++)
		assert(z1_battery_ui_update(&ui, 59, 3800, true) == 59);
	ui = (struct z1_battery_ui){};
	for (int i = 0; i < Z1_UI_LOW_CONFIRM_SWEEPS - 1; i++)
		assert(z1_battery_ui_update(&ui, 59, 3300, false) == 59);
	assert(z1_battery_ui_update(&ui, 59, 3300, false) == 0);
	for (int i = 0; i < 100; i++)
		z1_battery_ui_update(&ui, 0, 3300, false);
	assert(ui.capacity == 0);
	ui = (struct z1_battery_ui){};
	for (int i = 0; i < 100; i++)
		assert(z1_battery_ui_update(&ui, 100, 4280, true) == 100);


	/* A seed of 66 must not remain high through minutes of actual low
	 * voltage. Four independent ten-second sweeps span >=30 seconds.
	 * USB presence cannot suppress a critically low live terminal.
	 */
	for (int supplied = 0; supplied <= 1; supplied++) {
		for (int mv = 3400; mv <= 3450; mv += 50) {
			ui = (struct z1_battery_ui){};
			for (int i = 0; i < Z1_UI_LOW_CONFIRM_SWEEPS - 1; i++)
				assert(z1_battery_ui_update(&ui, 66, mv, supplied) == 66);
			int low = mv == 3400 ? 0 : 1;
			assert(z1_battery_ui_update(&ui, 66, mv, supplied) == low);
			for (int i = 0; i < 24; i++)
				assert(z1_battery_ui_update(&ui, 66, mv, supplied) == low);
			/* One high reading, including charger boost, cannot release. */
			assert(z1_battery_ui_update(&ui, 66, 4200, true) == low);
			assert(z1_battery_ui_update(&ui, 66, mv, true) == low);
			for (int i = 0; i < Z1_UI_LOW_CONFIRM_SWEEPS; i++)
				assert(z1_battery_ui_update(&ui, 66, 3800, true) == low);
			/* Recover one point at a time, never the stale 66% seed. */
			int before = ui.capacity;
			for (int i = 0; i < 20; i++) {
				int after = z1_battery_ui_update(&ui, 66, 3800, true);
				assert(after >= before && after <= before + 1);
				assert(after < 10);
				before = after;
			}
		}
	}
	/* Failed ADC/supply reads break confirmation; repeated successful
	 * low sweeps following the failure must start their own interval.
	 */
	ui = (struct z1_battery_ui){};
	for (int i = 0; i < Z1_UI_LOW_CONFIRM_SWEEPS - 1; i++)
		assert(z1_battery_ui_update(&ui, 66, 3330, false) == 66);
	z1_battery_ui_sample_failed(&ui);
	for (int i = 0; i < Z1_UI_LOW_CONFIRM_SWEEPS - 1; i++)
		assert(z1_battery_ui_update(&ui, 66, 3330, false) == 66);
	assert(z1_battery_ui_update(&ui, 66, 3330, false) == 0);
	/* 3401 is low but not critical, 3451 is above the low threshold. */
	for (int mv = 3401; mv <= 3451; mv += 50) {
		ui = (struct z1_battery_ui){};
		for (int i = 0; i < 40; i++)
			z1_battery_ui_update(&ui, 66, mv, false);
		assert(ui.capacity == (mv == 3401 ? 1 : 66));
	}

	assert(z1_oam_init(&state, &profile, 3800));
	assert(state.d0 == 40 && state.d5 == 40 && state.r1_mohms == 250);
	assert(z1_oam_init_soc(&state, &profile, 3800, 61));
	assert(state.d0 == 39 && state.d1 == 39 && state.d2 == 39);
	assert(state.d3 == 39 && state.d4 == 39 && state.d5 == 39);
	assert(state.r1_mohms == 250 && state.r2_mohms == 250);
	assert(state.ocv1_mv == state.ocv2_mv && state.ocv1_mv == 3908);
	assert(!z1_oam_init_soc(&state, &profile, 3800, -1));
	assert(!z1_oam_init_soc(&state, &profile, 3800, 101));
	assert(state.d0 == 39 && state.d5 == 39);
	return 0;
}
"""


class Z1BatterySeedTest(unittest.TestCase):
    def test_host_vectors(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "z1_battery_seed"
            compiler = shlex.split(os.environ.get("CC", "cc"))
            subprocess.run(
                [*compiler, "-std=c11", "-Wall", "-Wextra", "-Werror",
                 "-I", str(SUPPLY), "-x", "c", "-", "-o", str(binary)],
                input=HARNESS,
                text=True,
                check=True,
            )
            subprocess.run([binary], check=True)


if __name__ == "__main__":
    unittest.main()
