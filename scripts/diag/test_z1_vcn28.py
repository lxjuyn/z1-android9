"""Run with Z1_WMT_SOURCE pointing at patched wireless_rebuild/source."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


@unittest.skipUnless(os.getenv('Z1_WMT_SOURCE'), 'needs the isolated WMT source tree')
class Vcn28(unittest.TestCase):
    def setUp(self):
        self.mt = Path(os.environ['Z1_WMT_SOURCE'])/'conn_soc/mt6572'
        self.src = (self.mt/'mtk_wcn_consys_hw.c').read_text()

    def test_clock_mode(self):
        plat = (self.mt/'wmt_plat_alps.c').read_text()
        for op in ['pwr_on', 'pwr_off', 'rst']:
            self.assertIn('mtk_wcn_consys_hw_' + op + '(gCoClockFlag)', plat)
        ctrl = self.src.split('INT32 mtk_wcn_consys_hw_reg_ctrl(')[1].split('\n}')[0]
        self.assertNotIn('mtk_wcn_consys_hw_reg_ctrl(0, 0)', self.src)
        self.assertEqual(self.src.count('mtk_wcn_consys_hw_reg_ctrl(0, co_clock_type)'), 2)
        self.assertEqual(ctrl.count('if (co_clock_type)'), 2)
        for mode, region in zip(['true', 'false'], ctrl.split('if (co_clock_type)')[1:]):
            self.assertIn('vcn28_vote(true, ' + mode + ')', region.split('} else {')[1])
        self.assertIn('return vcn28_vote(false, !!enable);', self.src)

    def test_votes(self):
        begin = self.src.index('static DEFINE_MUTEX(vcn28_lock)')
        end = self.src.index('\n}', begin)+2
        code = r"""
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
#include <pthread.h>
#define DEFINE_MUTEX(x) pthread_mutex_t x = PTHREAD_MUTEX_INITIALIZER
#define mutex_lock pthread_mutex_lock
#define mutex_unlock pthread_mutex_unlock
#define IS_ERR_OR_NULL(x) (!(x))
static int level, fail, valid = 1;
static int *reg_VCN28 = &valid;
static int regulator_set_voltage(int *r, int lo, int hi) {
    assert(*r && lo==2800000 && hi==lo);
    return fail == 1 ? -EIO : 0;
}
static int regulator_enable(int *r) {
    assert(*r);
    if (fail==2) return -EIO;
    level++;
    return 0;
}
static int regulator_disable(int *r) {
    assert(*r && level>0);
    if (fail==3) return -EIO;
    level--;
    return 0;
}
""" + self.src[begin:end] + r"""
static void *stress(void *arg) {
    bool core = arg != NULL;
    for (int i=0; i<10000; i++) {
        assert(!vcn28_vote(core, true));
        assert(!vcn28_vote(core, false));
    }
    return NULL;
}
int main(void) {
    reg_VCN28=NULL;
    assert(vcn28_vote(true,true)==-ENODEV);
    reg_VCN28=&valid;
    for(fail=1;fail<=2;fail++){
        assert(vcn28_vote(true,true)==-EIO && !level);
        assert(!vcn28_vote(true,false) && !level);
    }
    fail=0;
    assert(!vcn28_vote(false,true) && level==1);
    assert(!vcn28_vote(true,false) && level==1);
    assert(!vcn28_vote(false,true) && level==2);
    assert(!vcn28_vote(true,true) && level==3);
    assert(!vcn28_vote(true,true) && level==3);
    assert(!vcn28_vote(false,false) && level==2);
    assert(!vcn28_vote(false,false) && level==1);
    assert(!vcn28_vote(false,false) && level==1);
    fail=3;
    assert(vcn28_vote(true,false)==-EIO && level==1 && vcn28_core==1);
    fail=0;
    assert(!vcn28_vote(true,false) && !level);
    assert(!vcn28_vote(true,false) && !level);
    pthread_t t[3];
    for(int i=0;i<3;i++)
        assert(!pthread_create(&t[i], NULL, stress, i ? NULL : &valid));
    for(int i=0;i<3;i++) assert(!pthread_join(t[i],NULL));
    assert(!level && !vcn28_core && !vcn28_aux);
}
"""
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d)/'votes'
            subprocess.run(['cc', '-pthread', '-Werror', '-Wall', '-Wextra',
                            '-x', 'c', '-', '-o', exe], input=code, text=True, check=True)
            subprocess.run([exe], timeout=10, check=True)


if __name__ == '__main__':
    unittest.main()
