"""Replay the Dec 15 16:01 latch and check the packaged art overlay."""
import os
from pathlib import Path
import sys
import unittest

import test_z1_stock_gauge
from z1_interactive import cpio, contents, split_boot


class Sense(unittest.TestCase):
    @unittest.skipUnless(os.getenv('Z1_QMAX_TREE'), 'need patched tree')
    def test_recovery(self):
        test_z1_stock_gauge.Gauge().check(r"""
int main(void) {
    struct z1_soc_check c={0};
    struct z1_battery_ui ui={0};
    assert(!z1_step_soc(&c,&ui,0,3356,true));
    for(int i=0;i<3;i++) assert(!z1_step_soc(&c,&ui,3,3550,true));
    assert(!z1_step_soc(&c,&ui,3,3490,true));
    for(int i=0;i<3;i++) assert(!z1_step_soc(&c,&ui,3,3550,true));
    assert(z1_step_soc(&c,&ui,3,3550,true)==1);
    for(int i=0;i<4;i++) z1_step_soc(&c,&ui,3,3356,true);
    assert(ui.zero_confirmed && ui.capacity==0);
    for(int i=0;i<10;i++) assert(!z1_step_soc(&c,&ui,0,3550,true));
}
""")

    @unittest.skipUnless(os.getenv('Z1_CHARGE_TESTS') and os.getenv('Z1_QMAX_TREE'), 'need harness')
    def test_latched(self):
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
    union power_supply_propval val;
    setup_charge(&c);
    z1_charger_update(&c);
    CHECK(c.charging);
    batsns.mv=z1_median3(3801,3734,3755);
    isense.mv=z1_median3(3884,3917,3943);
    mock_time_ms+=500;
    z1_charger_update(&c);
    assert_stopped(&c);
    CHECK(c.decision==Z1_OVERCURRENT && c.off_checks==3);
    int starts=master_enables();
    batsns.mv=isense.mv=3560;
    for(unsigned int k=0;k<6;k++){
        mock_time_ms+=500;
        z1_charger_update(&c);
        assert_stopped(&c);
        CHECK(c.fault_latched && c.sample.batsns_mv==3755 && c.sample.isense_mv==3917);
        CHECK(c.off_checks==(k<3?2-k:0));
        CHECK(z1_charger_get_property(c.psy,POWER_SUPPLY_PROP_CURRENT_NOW,&val)==-ENODATA);
        CHECK(master_enables()==starts);
    }
    return 0;
}
""", driver_dir=p.parent)

    @unittest.skipUnless(os.getenv('Z1_DESKTOP'), 'need package')
    def test_overlay(self):
        image = (Path(os.environ['Z1_DESKTOP']) / 'boot.img').read_bytes()
        f = contents(*cpio(split_boot(image)[-1]))
        self.assertNotIn(b'ctl.restart', f['z1artwatch'])
        self.assertIn(b'z1_art_overlay', f['z1artwatch'])
        self.assertIn(b'service z1_art_overlay ', f['init.z1.rc'])
        self.assertIn(b'frame posted and layer submitted', f['z1overlay.dex'])
        self.assertIn(b'Z1Starting', f['z1start.dex'])
