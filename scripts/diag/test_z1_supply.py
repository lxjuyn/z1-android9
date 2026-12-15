"""Check staged kernel + actual mksh and awk logic from the packaged boot."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from test_z1_reset_trials import GUEST
import test_z1_stock_gauge as gauge
import test_z1_desktop as desk


@unittest.skipUnless(os.getenv("Z1_DESKTOP"), "need packaged guard")
class Guard(unittest.TestCase):
    image = 'boot.img'
    run_loop = desk.Desktop.run_loop

    def test_fault_recovery(self):
        rows = self.run_loop([('desktop','fault',3750000)]*2 +
                             [('desktop','charging',3950000)]*6)
        self.assertEqual(rows[0][0],598000)
        self.assertEqual(rows[-1][0],1001000)
        self.assertFalse(self.shutdown)

    def test_guard(self):
        script = (Path(os.environ['Z1_DESKTOP'])/'z1_pm_guard.sh').read_text()
        script = script[script.index('read_battery()'):script.index('_usb=/sys/class/power_supply/usb')]
        cmd = r"""
_usb=. _battery=. _valid=1 _source=fault _ac_online=1 _offline_low=0
_critical_count=0 _low_count=0 _shutdown_sent=0
log() { :; }
standby_sample() { :; }
setprop() { echo "$tick $*"; }
echo 1 > online
echo 1 > present
echo 3300000 > voltage_now
echo "Not charging" > status
echo "mode=protect calibrated=1 online=1 charging=0 pending=0 faults=0x10 error=0 last_policy=overcurrent" > charge_diag
for tick in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
    _vbat=3300000
    case $tick in
        5) echo 3550000 > voltage_now ;;
        6) echo 3300000 > voltage_now ;;
        8) echo Charging > status ;;
        10) echo 'Not charging' > status ;;
        12) _vbat=3450000 ;;
    esac
    check_shutdown
done
exit 0
"""
        with tempfile.TemporaryDirectory() as tmp:
            r = subprocess.check_output(['unshare','-Urpf','--mount-proc','qemu-arm',
                '-L',GUEST,GUEST/'system/bin/sh','-c',script.replace('/system/bin/setprop','setprop')+cmd],
                cwd=tmp, text=True, timeout=10)
            self.assertEqual(r.strip(),'17 sys.powerctl shutdown,battery')

    def test_crash_summary(self):
        for name in ['z1_reset_probe.sh','z1_logpersist.sh']:
            src=(Path(os.environ['Z1_DESKTOP'])/name).read_text()
            part=src.split('trace_framework() {',1)[1].split('\n}',1)[0]
            data = """F/DEBUG ( 99): pid: 5, tid: 5, name: surfaceflinger  >>> /system/bin/surfaceflinger <<<
F/DEBUG ( 99): signal 11 (SIGSEGV), code 1
F/DEBUG ( 99):   #00 pc 0000abcd  /system/lib/libgui.so (fn)
F/DEBUG ( 99):   #01 pc 0000abce  /data/user/0/private.so
F/DEBUG ( 99):   #05 pc 0000abce  /system/lib/omitted.so
F/DEBUG ( 99): pid: 4, tid: 4, name: thirdparty >>> app <<<
F/DEBUG ( 99):   #00 pc 0000abcd  /system/lib/foreign.so
"""
            result = subprocess.check_output(['sh','-c','exec 3>&1\n'+part,'sh','live'],
                                             input=data,text=True)
            self.assertIn('SIGSEGV',result)
            self.assertIn('libgui.so',result)
            self.assertNotRegex(result,'private|omitted|foreign')


@unittest.skipUnless(os.getenv("Z1_QMAX_TREE"), "need kernel source")
class Supply(unittest.TestCase):
    check = gauge.Gauge.check

    def test_relax(self):
        self.check(r"""
int main(void) {
    struct z1_session s={0};
    struct z1_sample a={.valid=true,.quiet=true,.batsns_mv=3840,.isense_mv=3880,
                        .temp_decic=230,.cpu_mc=35000,.pmic_mc=30000,.vcdt_mv=540};
    int stops=0;
    for(u64 now=500; now<=360000; now+=500){
        bool on=!s.relaxing;
        enum z1_decision d=z1_evaluate(&s,&a,Z1_PROTECT,true,on,now);
        if (on && d==Z1_RELAX) {
            stops++;
            assert(now==(stops==1?150000:331000));
        }
        assert(d==Z1_RELAX || d==Z1_CHARGE);
    }
    assert(stops==2 && !s.dc_ir_mohm);
    s=(struct z1_session){0};
    a.quiet=false;
    for(u64 t=500;t<190000;t+=500)
        assert(z1_evaluate(&s,&a,Z1_PROTECT,true,true,t)==Z1_CHARGE);
    return 0;
}
""")

    def test_soc(self):
        self.check(r"""
int main(void) {
    struct z1_battery_ui u={.initialized=true,.capacity=12};
    struct z1_soc_check c={.smoothing=true};
    for(int k=0;k<60;k++)assert(z1_supply_step(&c,&u,70,3900,true,false)==12);
    assert(!c.smoothing);
    assert(z1_supply_step(&c,&u,70,3900,true,true)==14);
    for(int k=0;k<5;k++)z1_supply_step(&c,&u,20,3300,true,false);
    assert(u.capacity==0);
    return 0;
}
""")

    @unittest.skipUnless(os.getenv('Z1_CHARGE_TESTS'),'need harness')
    def test_stale_voltage(self):
        sys.path.insert(0,os.environ['Z1_CHARGE_TESTS'])
        try:
            from test_z1_charger_safety_latch import CASES, build_harness, run_harness
        finally:
            sys.path.pop(0)
        p=Path(os.environ['Z1_QMAX_TREE'])/'drivers/power/supply/z1_charger.c'
        src=build_harness(p.read_text()).split('\nstatic void test_enable_success')[0]
        src+=CASES.split('static void confirm_unplug')[0]
        run_harness(src+r"""
int main(void) {
    struct z1_charger c;
    union power_supply_propval v;
    setup_charge(&c);
    z1_charger_update(&c);
    mock_time_ms+=500;
    z1_charger_update(&c);
    CHECK(z1_charger_get_property(c.psy,POWER_SUPPLY_PROP_VOLTAGE_OCV,&v)==0);
    mock_time_ms+=1501;
    CHECK(z1_charger_get_property(c.psy,POWER_SUPPLY_PROP_VOLTAGE_OCV,&v)==-ENODATA);
    isense.mv=3970;
    z1_charger_update(&c);
    assert_stopped(&c);
    c.last_ocv_uv=4100000;
    c.ocv_sample_ms=mock_time_ms;
    CHECK(z1_charger_get_property(c.psy,POWER_SUPPLY_PROP_VOLTAGE_OCV,&v)==-ENODATA);
    return 0;
}
""",driver_dir=p.parent)
