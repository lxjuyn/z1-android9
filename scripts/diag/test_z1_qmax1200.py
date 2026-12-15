"""Run against the patched isolated Linux tree via Z1_QMAX_TREE."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


@unittest.skipUnless(os.environ.get('Z1_QMAX_TREE'), 'set Z1_QMAX_TREE to the 1200 mAh build')
class StockCapacity(unittest.TestCase):
    def setUp(self):
        self.supply = Path(os.environ['Z1_QMAX_TREE']) / 'drivers/power/supply'

    def test_charge_units(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'capacity'
            subprocess.run(['cc', '-std=c11', '-I', self.supply, '-x', 'c', '-', '-o', exe],
                           check=True, text=True, input=r"""
#include <assert.h>
#include "z1_battery_oam.h"
int main(void) {
    assert(Z1_OAM_QMAX_MAH == 1200);
    for (int sign = -1; sign <= 1; sign += 2) {
        int rem = 0, car = 0;
        for (int i=0; i<360; ++i)
            car = z1_oam_accumulate(car, sign*1200, 10, &rem);
        assert(rem == 0 && car == sign*1200);
        assert(z1_oam_dod_from_car(50, car) == 50 + sign*10);
        assert(z1_oam_dod_from_car(50, car*10) == (sign > 0 ? 100 : 0));
    }
}
""")
            subprocess.run([exe], check=True)

    def test_raw_convergence(self):
        # Test the estimator independently of the UI's charging floor.
        with tempfile.TemporaryDirectory() as tmp:
            inc = Path(tmp) / 'linux'
            inc.mkdir()
            (inc / 'array_size.h').write_text('#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))\n')
            exe = Path(tmp) / 'trajectory'
            subprocess.run(['cc', '-std=c11', '-I', tmp, '-I', self.supply,
                            '-x', 'c', '-', '-o', exe], check=True, text=True, input=r"""
#include <assert.h>
#include "z1_battery_profile.h"
int main(void) {
    const int seeds[] = {1, 59, 100};
    const int mv[] = {4278, 4200, 3538, 3400};
    const int expected[] = {100, 94, 1, 0};
    for (int i = 0; i < 3; ++i) {
        int start = z1_oam_ocv_from_dod(&z1_oam_stock_profile, 100 - seeds[i]);
        for (int j = 0; j < 4; ++j) {
            struct z1_oam_state s = {0};
            assert(z1_oam_init_soc(&s, &z1_oam_stock_profile, start, seeds[i]));
            for (int t = 0; t < 1080; ++t) {
                int prev = s.d5;
                assert(z1_oam_update(&s, &z1_oam_stock_profile, mv[j], 10));
                assert(s.d5 >= 0 && s.d5 <= 100 && s.d5 >= prev-1 && s.d5 <= prev+1);
            }
            assert(100 - s.d5 == expected[j]);
        }
    }
}
""")
            subprocess.run([exe], check=True)


if __name__ == '__main__':
    unittest.main()
