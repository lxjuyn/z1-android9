"""Run against Z1_DESKTOP, Z1_QMAX_TREE and the patched Z1_CHARGE_TESTS."""
import os
from pathlib import Path
import sys
import unittest
import tempfile
import subprocess

import test_z1_desktop as desk


@unittest.skipUnless(os.getenv('Z1_DESKTOP'), 'need packaged boot directory')
class Unplug(unittest.TestCase):
    image = 'boot.img'
    run_loop = desk.Desktop.run_loop

    def test_stream_exit_keeps_snapshots(self):
        log = (Path(os.environ['Z1_DESKTOP'])/'z1_logpersist.sh').read_text()
        block = log[log.index('        if [ -n "$writer" ]'):log.index('        if [ "$(stat -c %s "state.')]
        with tempfile.TemporaryDirectory() as tmp:
            script = """
slot=0
(exit 7) &
writer=$!
sleep 0.1
for i in 1 2; do
""" + block + """
echo snapshot >> state.0
done
"""
            subprocess.run(['sh','-c',script], cwd=tmp, check=True)
            self.assertEqual((Path(tmp)/'state.0').read_text().splitlines(),
                             ['log stream exited rc=7','snapshot','snapshot'])

    def test_budget_required(self):
        for cap in ('', '598000', '806000', '1001000', '13000000', '1300000'):
            with self.subTest(cap=cap):
                seq = [('desktop','charging',3950000)]*10
                samples = [(f'pmic_mc=38000 cpu_mc=44000 charge_ms={i*2000} esr_grade=good '
                            f'two_wire=0 cs_code=14 cpu_budget_khz={cap}',245)
                           for i in range(1,11)]
                values = self.run_loop(seq, samples=samples)
                if cap == '1300000':
                    self.assertEqual([v[0] for v in values],
                                     [806000]*2+[1001000]*3+[1209000]*2+[1300000]*3)
                else:
                    self.assertLessEqual(max(v[0] for v in values), 1001000)

    @unittest.skipUnless(os.getenv('Z1_CHARGE_TESTS') and os.getenv('Z1_QMAX_TREE'), 'need harness')
    def test_limits(self):
        sys.path.insert(0, os.environ['Z1_CHARGE_TESTS'])
        try:
            from test_z1_charger_safety_latch import CASES, build_harness, run_harness
        finally:
            sys.path.pop(0)
        p = Path(os.environ['Z1_QMAX_TREE'])/'drivers/power/supply/z1_charger.c'
        code = build_harness(p.read_text()).split('\nstatic void test_enable_success')[0]
        code += CASES.split('static void confirm_unplug')[0]
        run_harness(code+r"""
int main(void) {
    struct z1_charger c;
    setup_charge(&c);
    c.cable_irq = 73;
    z1_charger_update(&c);
    CHECK(c.charging && c.cpu_req.value==1001000);
    c.session.esr_grade = Z1_ESR_GOOD;
    c.paused_mv = 3900;
    c.paused_at = 1;
    c.sample.batsns_mv = 3950;
    c.sample.pmic_mc = 35000;
    c.sample.cpu_mc = 41000;
    CHECK(z1_cpu_budget(&c,true,2)==1300000);
    CHECK(z1_cpu_budget(&c,false,2)==1001000);
    CHECK(z1_cpu_budget(&c,true,212)==1001000);
#define DENY(field, v) do { struct z1_charger x=c; x.field=v; CHECK(z1_cpu_budget(&x,true,2)<=1001000); } while (0)
    DENY(paused_mv,3849); DENY(sample.batsns_mv,3700); DENY(sample.temp_decic,350);
    DENY(cable_irq,0); DENY(sample.two_wire_fallback,1); DENY(sample.valid,0);
    DENY(sample.pmic_mc,48000); DENY(sample.cpu_mc,55000); DENY(fault_latched,1);
    DENY(last_error,-EIO); DENY(disable_pending,1); DENY(decision,Z1_RELAX);
    DENY(session.esr_grade,Z1_ESR_AGED);
    qos_error=-EIO;
    z1_cpu_cap(&c,1300000);
    CHECK(c.cpu_cap==1001000);
    qos_error=0;
    z1_cpu_cap(&c,1300000);
    CHECK(c.cpu_req.value==1300000);
    map.regs[MT6323_CHR_CON0] &= ~BIT(5);
    CHECK(z1_charger_update(&c));
    assert_stopped(&c);
    CHECK(c.cpu_req.value==598000 && !c.paused_mv);
    CHECK(z1_cpu_budget(&c,false,9)==598000);
    CHECK(z1_cpu_budget(&c,false,10)==806000);
    CHECK(z1_cpu_budget(&c,false,16)==1001000);
    map.regs[MT6323_CHR_CON0] |= BIT(5);
    mock_time_ms=1500;
    z1_charger_update(&c);
    CHECK(c.cpu_req.value==598000);
    CHECK(z1_cpu_budget(&c,true,16)==1001000);
    return 0;
}
""", driver_dir=p.parent)
