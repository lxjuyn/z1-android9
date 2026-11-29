"""Exercise production stock-profile OAM convergence and charge integration."""

import os
from pathlib import Path
import shlex
import subprocess
import tempfile


SUPPLY = Path(__file__).resolve().parents[3] / "fork_linux/drivers/power/supply"
HARNESS = r"""
#include <assert.h>
#include <stdio.h>
#include "z1_battery_profile.h"
#include "z1_battery_ui.h"

static void integrate(void)
{
	int car, rem;
	for (int sign = -1; sign <= 1; sign += 2) {
		car = rem = 0;
		for (int i = 0; i < 3600; i++)
			car = z1_oam_accumulate(car, sign, 1, &rem);
		assert(car == sign && rem == 0);
		car = rem = 0;
		for (int i = 0; i < 360; i++)
			car = z1_oam_accumulate(car, sign, 10, &rem);
		assert(car == sign && rem == 0);
	}
	car = rem = 0;
	car = z1_oam_accumulate(car, 1, 3599, &rem);
	assert(car == 0 && rem == 3599);
	car = z1_oam_accumulate(car, -1, 3599, &rem);
	assert(car == 0 && rem == 0);
	car = z1_oam_accumulate(car, -1, 3601, &rem);
	assert(car == -1 && rem == -1);
	car = z1_oam_accumulate(car, 1, 1, &rem);
	assert(car == -1 && rem == 0);
	car = z1_oam_accumulate(car, 1, 3600, &rem);
	assert(car == 0 && rem == 0);
	rem = 3599;
	assert(z1_oam_accumulate(INT_MAX, INT_MAX, 60, &rem) == INT_MAX);
	assert(rem == 0);
	rem = -3599;
	assert(z1_oam_accumulate(INT_MIN, INT_MIN, 60, &rem) == INT_MIN);
	assert(rem == 0);
	rem = 0;
	assert(z1_oam_accumulate(INT_MAX, -360, 10, &rem) == INT_MAX - 1);
	assert(z1_oam_accumulate(INT_MIN, 360, 10, &rem) == INT_MIN + 1);
}

static void trajectory(int voltage, int seed, int target)
{
	struct z1_oam_state state = {};
	struct z1_battery_ui ui = {};
	int initial_mv = z1_oam_ocv_from_dod(&z1_oam_stock_profile, 100 - seed);
	int capacity;
	assert(z1_oam_init_soc(&state, &z1_oam_stock_profile, initial_mv, seed));
	capacity = z1_battery_ui_update(&ui, seed, voltage, voltage >= 4200);
	assert(capacity == seed);
	for (int sweep = 0; sweep < 1080; sweep++) {
		int previous = state.d5;
		assert(z1_oam_update(&state, &z1_oam_stock_profile, voltage, 10));
		assert(state.d5 >= 0 && state.d5 <= 100);
		assert(state.d5 - previous >= -1 && state.d5 - previous <= 1);
		assert(state.car1_remainder > -3600 && state.car1_remainder < 3600);
		assert(state.car2_remainder > -3600 && state.car2_remainder < 3600);
		capacity = z1_battery_ui_update(&ui, 100 - state.d5, voltage, voltage >= 4200);
		assert(capacity >= 0 && capacity <= 100);
	}
	printf("voltage=%d seed=%d raw=%d ui=%d target=%d\n",
	       voltage, seed, 100 - state.d5, capacity, target);
	assert(100 - state.d5 == target);
	assert(capacity == target);
}

int main(void)
{
	const int seeds[] = { 1, 59, 100 };
	integrate();
	assert(100 - z1_oam_by_voltage(&z1_oam_stock_profile, 4200, false) == 94);
	for (unsigned int i = 0; i < sizeof(seeds) / sizeof(seeds[0]); i++) {
		trajectory(4278, seeds[i], 100);
		trajectory(4200, seeds[i], 94);
		trajectory(3538, seeds[i], 1);
		trajectory(3400, seeds[i], 0);
	}
	return 0;
}
"""


def test_production_oam_convergence_and_integration():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / "linux").mkdir()
        (root / "linux/array_size.h").write_text(
            "#define ARRAY_SIZE(x) (sizeof(x) / sizeof((x)[0]))\n"
        )
        binary = root / "oam"
        compiler = shlex.split(os.environ.get("CC", "cc"))
        subprocess.run(
            [*compiler, "-std=c11", "-Wall", "-Wextra", "-Werror",
             "-fsanitize=undefined", "-fno-sanitize-recover=all",
             "-I", str(root), "-I", str(SUPPLY), "-x", "c", "-", "-o", str(binary)],
            input=HARNESS, text=True, check=True,
        )
        subprocess.run([binary], check=True)
