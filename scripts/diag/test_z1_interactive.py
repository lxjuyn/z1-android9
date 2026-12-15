"""Offline checks. Set Z1_DESKTOP, Z1_QMAX_TREE and Z1_CHARGE_TESTS."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent


class Interactive(unittest.TestCase):
    @unittest.skipUnless(os.getenv('Z1_CHARGE_TESTS') and os.getenv('Z1_QMAX_TREE'), 'need driver harness')
    def test_faults_and_limit(self):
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
    struct z1_charger chg;
    int diffs[] = {-4, -40, 0, 10, 27, 28, 40};
    for (int i=0; i<7; i++) {
        setup_charge(&chg);
        z1_charger_apply(&chg, true);
        isense.mv = batsns.mv + diffs[i];
        for (int t=0; t<5; t++) {
            mock_time_ms += 500;
            z1_charger_apply(&chg, true);
            CHECK(chg.charging && !chg.fault_latched);
            CHECK(chg.applied_cs_code == Z1_CS_VTH_200MA);
            CHECK(z1_effective_cs_code(&chg.session) == Z1_CS_VTH_200MA);
        }
    }
    int fault[][2] = {{3630,3944},{3682,3906},{3800,3941},{3800,3659}};
    for (int i=0; i<4; i++) {
        setup_charge(&chg);
        z1_charger_apply(&chg, true);
        batsns.mv = fault[i][0];
        isense.mv = fault[i][1];
        mock_time_ms += 500;
        z1_charger_apply(&chg, true);
        assert_stopped(&chg);
        CHECK(chg.decision == Z1_OVERCURRENT && chg.fault_latched);
        CHECK(chg.diag_bat[2]==batsns.mv && chg.diag_is[2]==isense.mv);
        isense.mv = batsns.mv + 40;
        z1_charger_apply(&chg, true);
        assert_stopped(&chg);
    }
    return 0;
}
""", driver_dir=p.parent)

    @unittest.skipUnless(os.getenv('Z1_DESKTOP'), 'need output directory')
    def test_blank_and_recovery(self):
        script = (Path(os.environ['Z1_DESKTOP'])/'z1_pm_guard.sh').read_text()
        code = script[script.index('screen_budget()'):script.index('# Run inside')]
        with tempfile.TemporaryDirectory() as d:
            src = code.replace('/sys/', d+'/sys/')
            gate = Path(d)/'sys/class/leds/lcd-backlight/display_blank'
            touch = Path(d)/'sys/module/z1_cst836u/parameters/poll_ms'
            gpu = Path(d)/'sys/class/devfreq/13010000.gpu/device/power/autosuspend_delay_ms'
            for path, value in [(gate,0),(touch,10),(gpu,5000)]:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(str(value)+'\n')
            src += """
checked_write() { echo "$2" > "$1"; }
log() { :; }
_off_ticks=0 _last_display=active _phase=desktop
for state in 0 1 1 0 1 1 unknown; do
    echo "$state" > "$1"
    _max=1001000 _poll=15
    screen_budget
    echo "$_display $(cat "$2") $(cat "$3")"
done
"""
            lines = subprocess.check_output(['sh','-ec',src,'test',gate,touch,gpu], text=True).splitlines()
            on, off = 'active 10 5000','blank 60 1000'
            self.assertEqual(lines,[on,on,off,on,on,off,on])

    def test_repair_display(self):
        # Use a local child process. No block devices, framebuffer or mounts.
        src = (HERE/'z1_data_check.c').read_text()
        body = src[src.index('static int repair('):src.index('int main(')]
        body = body[:body.index('    if (screen)')] + '    return rc;\n}\n'
        body = body.replace('execl(TOOL, TOOL, "-f", "-p", DEV, (char *)NULL);',
                            'usleep(delay); _exit(result);')
        code = '''
#include <errno.h>
#include <assert.h>
#include <unistd.h>
#include <sys/wait.h>
#define TOOL "/bin/sh"
#define BLOCK 8
static int shown, delay, result;
static void show(void) { shown++; }
''' + body + '''
int main(void) {
    result=1; delay=10000; assert(repair()==1 && !shown);
    result=8; assert(repair()==8 && !shown);
    result=0; delay=1800000; assert(repair()==0 && shown==1);
}
'''
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d)/'check'
            subprocess.run(['cc','-Wall','-Werror','-x','c','-','-o',exe],input=code,text=True,check=True)
            subprocess.run([exe],check=True,timeout=8)
