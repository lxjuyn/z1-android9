"""Exercise real Z1 driver code against the staged PMIC harness."""
import os
from pathlib import Path
import sys
import unittest


@unittest.skipUnless(os.getenv("Z1_CHARGE_TESTS") and os.getenv("Z1_QMAX_TREE"), "need harness")
class OcPause(unittest.TestCase):
    def test_pause(self):
        sys.path.insert(0, os.environ["Z1_CHARGE_TESTS"])
        try:
            from test_z1_charger_safety_latch import CASES, build_harness, run_harness
        finally:
            sys.path.pop(0)
        p = Path(os.environ["Z1_QMAX_TREE"]) / "drivers/power/supply/z1_charger.c"
        src = build_harness(p.read_text()).split("\nstatic void test_enable_success")[0]
        src += CASES.split("static void confirm_unplug")[0]
        key = "int ret = iio_read_channel_processed(a, av);"
        self.assertEqual(src.count(key), 1)
        src = src.replace("#define MAX_OPERATIONS 256", "#define MAX_OPERATIONS 4096")
        src = src.replace("static int iio_read_channel_processed_pair(",
                          "static int replay;\nstatic int iio_read_channel_processed_pair(")
        src = src.replace(key, r"""
    if (replay) {
        const int mv[][2] = {{3672,3747},{3600,3743},{3587,3751}};
        *av = mv[replay-1][0];
        *bv = mv[replay-1][1];
        replay = replay == 3 ? 0 : replay+1;
        return 0;
    }
""" + key)
        run_harness(src+r"""
static void poll_oc(struct z1_charger *c, int n) {
    while (n--) {
        mock_time_ms+=500;
        z1_charger_update(c);
    }
}
static void first_trip(struct z1_charger *c) {
    setup_charge(c);
    z1_charger_update(c);
    CHECK(c->charging && c->verified_cs==14);
    replay=1;
    poll_oc(c,1);
    assert_stopped(c);
    CHECK(c->oc.candidate && c->fault_latched==Z1_FAULT_OC_PAUSE);
    CHECK(c->sample.batsns_mv==3600 && c->sample.isense_mv==3747);
    batsns.mv=isense.mv=3600;
}
int main(void) {
    struct z1_charger c;
    first_trip(&c);
    u64 charged=c.session.charge_ms;
    /* Actual post-stop samples. Neither 0.5 s nor 1 s warrants restarting. */
    batsns.mv=3295; isense.mv=3335;
    poll_oc(&c,1);
    assert_stopped(&c);
    batsns.mv=3384; isense.mv=3415;
    poll_oc(&c,1);
    assert_stopped(&c);
    batsns.mv=3415; isense.mv=3423;
    poll_oc(&c,1);
    CHECK(!c.oc.since && master_enables()==1);
    batsns.mv=isense.mv=3600;
    poll_oc(&c,60);
    assert_stopped(&c);
    CHECK(master_enables()==1);
    poll_oc(&c,1);
    CHECK(c.charging && c.oc.retried && !c.fault_latched && master_enables()==2);
    CHECK(c.session.charge_ms==charged && c.verified_cs==15);
    CHECK((map.regs[MT6323_CHR_CON4]&15)==15);
    isense.mv=3620;
    poll_oc(&c,12);
    CHECK(c.charging && c.verified_cs==15);
    replay=1;
    poll_oc(&c,1);
    isense.mv=3600;
    poll_oc(&c,70);
    assert_stopped(&c);
    CHECK(master_enables()==2 && !c.oc.candidate);
    map.regs[MT6323_CHR_CON0]&=~BIT(5);
    poll_oc(&c,5);
    CHECK(!c.oc.retried && !c.fault_latched);
    for(int k=0;k<9;k++) {
        first_trip(&c);
        poll_oc(&c,59);
        switch(k) {
        case 0: map.regs[MT6323_CHR_CON0]|=Z1_CHR_CON0_VCDT_HV_DET; break;
        case 1: map.regs[MT6323_CHR_CON6]|=Z1_CHR_CON6_VBAT_OV_DET; break;
        case 2: map.fault_at=map.operation_count; break;
        case 3: isense.mv+=10; break;
        case 4: cpu.mc=60000; break;
        case 5: mock_time_ms+=60000; break;
        case 6: baton.error=-EIO; break;
        case 7: c.session.charge_ms=21600000; break;
        case 8: batsns.mv=isense.mv=3300; break;
        }
        poll_oc(&c,4);
        assert_stopped(&c);
        CHECK(master_enables()==1);
    }
    for(int d=-160;d<=160;d+=320) {
        setup_charge(&c);
        z1_charger_update(&c);
        isense.mv=batsns.mv+d;
        poll_oc(&c,1);
        isense.mv=batsns.mv;
        poll_oc(&c,70);
        assert_stopped(&c);
        CHECK(!c.oc.candidate && master_enables()==1);
    }
    return 0;
}
""", driver_dir=p.parent)
