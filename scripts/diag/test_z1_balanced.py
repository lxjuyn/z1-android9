"""Power transitions on the actual kernel policy and packaged Android shell."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

from test_z1_reset_trials import GUEST
from z1_balanced_build import RECOVERY


class Balanced(unittest.TestCase):
    @unittest.skipUnless(os.getenv('Z1_CHARGE_TESTS') and os.getenv('Z1_QMAX_TREE'), 'need harness')
    def test_limits(self):
        sys.path.insert(0, os.environ['Z1_CHARGE_TESTS'])
        try:
            from test_z1_charger_safety_latch import CASES, build_harness, run_harness
        finally:
            sys.path.pop(0)
        p = Path(os.environ['Z1_QMAX_TREE']) / 'drivers/power/supply/z1_charger.c'
        code = build_harness(p.read_text()).split('\nstatic void test_enable_success')[0]
        code += CASES.split('static void confirm_unplug')[0]
        run_harness(code+r"""
static void tick(struct z1_charger *c, int mv, int cap) {
    mock_time_ms+=500;
    batsns.mv=isense.mv=mv;
    z1_charger_update(c);
    assert_stopped(c);
    CHECK(c->cpu_req.value==cap);
}
int main(void) {
    struct z1_charger c;
    setup_charge(&c);
    z1_charger_update(&c);
    map.regs[MT6323_CHR_CON0] &= ~BIT(5);
    tick(&c,3900,598000);
    for(int j=1;j<=5;j++) tick(&c,3900,j<3?598000:j<5?806000:1001000);
    tick(&c,3590,598000);
    setup_charge(&c);
    z1_charger_update(&c);
    batsns.mv=3755; isense.mv=3917; mock_time_ms+=500;
    z1_charger_update(&c);
    CHECK(c.decision==Z1_OVERCURRENT);
    int starts=master_enables();
    for(int j=0;j<12;j++) tick(&c,3590,598000);
    for(int j=1;j<=9;j++) tick(&c,3780,j<9?598000:806000);
    CHECK(c.fault_latched && master_enables()==starts);
    CHECK(z1_charger_health(&c)==POWER_SUPPLY_HEALTH_OVERCURRENT);
    cpu.mc=56000;
    tick(&c,3780,598000);
    cpu.mc=35000;
    for(int j=1;j<=9;j++) tick(&c,3780,j<9?598000:806000);
    tick(&c,3590,598000);
    CHECK(c.fault_latched && master_enables()==starts);
    return 0;
}
""", driver_dir=p.parent)

    @unittest.skipUnless(os.getenv('Z1_DESKTOP'), 'need image')
    def test_shell_gate(self):
        text = (Path(os.environ['Z1_DESKTOP'])/'z1_pm_guard.sh').read_text()
        mask = "0x10" if "faults=0x10 error=0 last_policy=overcurrent" in text else "0x8"
        gate = RECOVERY.replace("faults=0x8", "faults=" + mask)
        self.assertIn(gate, text)
        cmd = r"""
_source=fault _valid=1 _health='Over current' _phase=desktop _vbat=3780000
for _vbat in 3780000 3590000; do
    for cap in 598000 806000 1300000; do
        _max=598000 _poll=50
        _diag="mode=protect calibrated=1 online=1 charging=0 pending=0 faults=0x8 error=0 last_policy=overcurrent target_mv=4050 cpu_budget_khz=$cap trim_ok=0"
""" + gate + """
        echo $_max/$_poll
    done
done
"""
        cmd = cmd.replace("faults=0x8", "faults=" + mask)
        res = subprocess.check_output(['unshare','-Urpf','--mount-proc','qemu-arm',
                                      '-L',GUEST,GUEST/'system/bin/sh','-c',cmd],
                                      text=True,timeout=10)
        self.assertEqual(res.splitlines(), ['598000/50','806000/15']+['598000/50']*4)
