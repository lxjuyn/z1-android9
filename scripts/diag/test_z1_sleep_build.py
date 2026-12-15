"""Offline regression for release timing and conditional Z1 s2idle."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from z1_sleep_build import IDLE
from z1_prepare_recovery_boot import cpio, contents, split_boot

HERE = Path(__file__).resolve().parent


def compile_run(code):
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp)/'test'
        subprocess.run(['cc','-Wall','-Werror','-I',HERE,'-x','c','-','-o',exe],
                       input=code,text=True,check=True)
        subprocess.run([exe],check=True)


class SleepBuild(unittest.TestCase):
    def test_compiler_ages(self):
        compile_run(r'''
#include "z1_art_watch.c"
#include <assert.h>
#define STAT(name, state, birth) "41 (" name ") " state " 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 " birth " 0 0"
int main(void) {
    const char *first = STAT("dex2oat", "S", "300");
    const char *second = STAT("dex2oatd", "R", "390");
    assert(!old_compiler(first, 399, 100));
    assert(!old_compiler(first, 400, 100));
    assert(old_compiler(first, 401, 100));
    assert(!old_compiler(second, 401, 100));
    assert(old_compiler(second, 491, 100));
    assert(!old_compiler(STAT("dex2oat", "Z", "30"), 500, 100));
    assert(!old_compiler(STAT("dex2oat_aux", "S", "30"), 500, 100));
    assert(!old_compiler("321 (dex2oat) S 0", 500, 100));
}
''')

    def test_alarm(self):
        compile_run(r'''
#define main probe_main
#include "z1_sleep_probe.c"
#undef main
#include <assert.h>
int main(void) {
    assert(extend_window(true,true,0,1,0,0,11800,12100,12));
    assert(!extend_window(true,false,0,1,0,0,11800,12100,12));
    assert(!extend_window(false,true,0,1,0,0,11800,12100,12));
    assert(!extend_window(true,true,0,0,0,0,11800,12100,12));
    assert(!extend_window(true,true,0,1,0,1,11800,12100,12));
    assert(!extend_window(true,true,0,1,0,0,400,12100,12));
    assert(!extend_window(true,true,0,1,0,0,16000,16100,12));
}
''')

    def test_schedule(self):
        script = IDLE + '''
setprop() { echo "$i $*"; }
_display=blank _ac_online=0 _source=battery _healthy=1 _offline_low=0 _vbat=3900000
i=0
while [ "$i" -lt 100 ]; do
    i=$((i+1))
    case "$i" in
        12) _display=active ;; 13) _display=blank ;;
        20) _ac_online=1 ;; 40) _ac_online=0 ;;
        48) _vbat=3799999 ;; 50) _vbat=3800000 ;;
    esac
    schedule_idle
done
'''
        self.assertEqual(subprocess.check_output(['sh','-c',script],text=True),
                         '65 ctl.start z1_sleep_probe\n')

    @unittest.skipUnless(os.getenv('Z1_CHARGE_TESTS') and os.getenv('Z1_QMAX_TREE'), 'need test kernel')
    def test_charger_veto(self):
        sys.path.insert(0, os.environ['Z1_CHARGE_TESTS'])
        try:
            from test_z1_charger_faults import build_harness, run_harness
        finally:
            sys.path.pop(0)
        p = Path(os.environ['Z1_QMAX_TREE'])/'drivers/power/supply/z1_charger.c'
        s = p.read_text()
        h = build_harness(s).split('\nstatic void test_enable_success')[0]
        h += s[s.index('static bool z1_suspend_idle'):s.index('static int z1_charger_suspend')]
        run_harness(h+r'''
int main(void) {
    struct z1_charger c = { .cable_irq = 73 };
    CHECK(z1_suspend_idle(&c, 0));
    CHECK(!z1_suspend_idle(&c, BIT(5)));
    CHECK(!z1_suspend_idle(&c, Z1_CHR_CON0_CHR_EN));
    CHECK(!z1_suspend_idle(&c, Z1_CHR_CON0_CSDAC_EN));
#define VETO(field) c.field = 1; CHECK(!z1_suspend_idle(&c, 0)); c.field = 0
    VETO(online); VETO(charging); VETO(disable_pending); VETO(last_error);
    VETO(stopping); VETO(fault_latched); VETO(have_wdt_timestamp);
    c.cable_irq = 0;
    CHECK(!z1_suspend_idle(&c, 0));
}
''', driver_dir=p.parent)

    @unittest.skipUnless(os.getenv('Z1_DESKTOP'), 'need package')
    def test_packed(self):
        root = Path(os.environ['Z1_DESKTOP'])
        raw = (root/'boot.img').read_bytes()
        files = contents(*cpio(split_boot(raw)[-1]))
        self.assertIn(b'exec /z1artwatch',files['z1_art_select.sh'])
        self.assertIn(b'dex2oat',files['z1artwatch'])
        self.assertIn(IDLE.encode(),files['z1_pm_guard.sh'])
        self.assertIn(b'init.svc.z1_sleep_probe=stopped\n    write /sys/power/wake_lock z1diag',files['init.z1.rc'])
