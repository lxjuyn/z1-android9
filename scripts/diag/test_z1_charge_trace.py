"""Exercise the charge trace through the actual driver C and a simulated PMIC."""
import os
from pathlib import Path
import sys
import unittest


@unittest.skipUnless(os.getenv('Z1_CHARGE_TESTS') and os.getenv('Z1_QMAX_TREE'), 'need harness')
class ChargeTrace(unittest.TestCase):
    def test_trip(self):
        sys.path.insert(0, os.environ['Z1_CHARGE_TESTS'])
        try:
            from test_z1_charger_safety_latch import CASES, build_harness, run_harness
        finally:
            sys.path.pop(0)
        p = Path(os.environ['Z1_QMAX_TREE']) / 'drivers/power/supply/z1_charger.c'
        code = build_harness(p.read_text()).split('\nstatic void test_enable_success')[0]
        code += CASES.split('static void confirm_unplug')[0]
        run_harness(code+r"""
int main(void) {
    struct z1_charger c;
    setup_charge(&c);
    CHECK(z1_cs_code_to_ma(12)==450 && z1_cs_code_to_ma(14)==200);
    CHECK(z1_cs_code_to_ma(15)==70 && z1_cs_code_to_ma(-1)==-EINVAL);
    z1_charger_update(&c);
    CHECK(c.charging && c.verified_cs==14 && !c.trace_count);
    for(int i=0;i<8;i++) {
        mock_time_ms+=500;
        batsns.mv=3750+i;
        isense.mv=batsns.mv+20;
        z1_charger_update(&c);
        CHECK(c.charging && c.applied_cs_code==14 && c.verified_cs==14);
    }
    mock_time_ms+=500;
    batsns.mv=3755;
    isense.mv=3917;
    z1_charger_update(&c);
    assert_stopped(&c);
    CHECK(c.decision==Z1_OVERCURRENT && c.trace_count==5 && c.trace_pos==4);
    CHECK(c.recent[4].ms==3500 && c.recent[4].bat==3754);
    CHECK(c.recent[3].ms==5500 && c.recent[3].sense==3917);
    CHECK(c.recent[3].verified==14 && c.recent[3].request==-1);
    CHECK(c.recent[0].request==13 || c.recent[1].request==13 || c.recent[2].request==13);
    for(int i=0;i<3;i++) {
        mock_time_ms+=500;
        isense.mv=batsns.mv;
        z1_charger_update(&c);
        assert_stopped(&c);
        CHECK(c.trace_pos==4 && c.recent[3].sense==3917 && c.fault_latched);
    }
    return 0;
}
""", driver_dir=p.parent)
