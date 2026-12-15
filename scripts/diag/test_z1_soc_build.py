"""Exercise the actual kernel helpers and packaged shell with simulated readings."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_z1_reset_trials import GUEST
from z1_soc_build import SAG


class SocRecovery(unittest.TestCase):
    @unittest.skipUnless(os.getenv('Z1_QMAX_TREE'), 'need patched tree')
    def test_boot_trace(self):
        supply = Path(os.environ['Z1_QMAX_TREE'])/'drivers/power/supply'
        with tempfile.TemporaryDirectory() as tmp:
            inc = Path(tmp)/'linux'
            inc.mkdir()
            (inc/'array_size.h').write_text('#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))\n')
            exe = Path(tmp)/'soc'
            subprocess.run(['cc','-std=c11','-Wall','-Werror','-I',tmp,'-I',supply,
                            '-x','c','-','-o',exe], check=True,text=True,input=r"""
#include <assert.h>
#include "z1_soc_recovery.h"
int main(void) {
    const int mv[] = {3595,3663,3639,3625,3561,3639,3647,3652,3651};
    struct z1_soc_check c = {.boot_mv=3798};
    struct z1_battery_ui u = {.initialized=true, .capacity=3};
    int ref=0;
    for (int i=0; i<9; i++) {
        ref=z1_check_offline(&c,mv[i],3);
        if (i<8) assert(!ref);
    }
    assert(ref==3639 && !c.boot_mv);
    int target=100-z1_oam_by_voltage(&z1_oam_stock_profile,ref,false);
    assert(target==11);
    c.smoothing=true;
    for (int i=1; i<=4; i++)
        assert(z1_step_soc(&c,&u,target,3651,false)==3+i*2);
    assert(!c.smoothing);
    assert(z1_step_soc(&c,&u,48,3651,false)==11);
    for (int i=0; i<12; i++) assert(!z1_check_offline(&c,3950,3));
    c.boot_mv=3798;
    for (int i=0; i<12; i++) assert(!z1_check_offline(&c,i%2 ? 3750 : 3650,3));
    c.smoothing=true;
    assert(z1_step_soc(&c,&u,48,3651,false)<=13);
    c.smoothing=true;
    for (int i=0; i<4; i++) z1_step_soc(&c,&u,80,3380,false);
    assert(!c.smoothing && u.capacity==0 && u.zero_confirmed);
    u=(struct z1_battery_ui){.initialized=true,.capacity=70};
    c.smoothing=true;
    assert(z1_step_soc(&c,&u,40,3880,true)==68);
    assert(z1_step_soc(&c,&u,40,3880,true)==66);
    assert(z1_step_soc(&c,&u,90,3550,true)==66);
    assert(z1_step_soc(&c,&u,90,3750,true)==68);
    c=(struct z1_soc_check){.boot_mv=3798};
    for (int i=0; i<4; i++) assert(!z1_check_offline(&c,3650,95));
    for (int i=0; i<3; i++) assert(!z1_check_offline(&c,3770,95));
    assert(z1_check_offline(&c,3770,95)==3798);
}
""")
            subprocess.run([exe],check=True)

    @unittest.skipUnless(os.getenv('Z1_DESKTOP'), 'need package')
    def test_sag_mksh(self):
        guard = (Path(os.environ['Z1_DESKTOP'])/'z1_pm_guard.sh').read_text()
        self.assertIn(SAG,guard)
        code = SAG.replace('/sys/class/devfreq/13010000.gpu/max_freq','gpu') + """
log() { :; }
_valid=1 _source=battery
echo 416000000 >gpu
for _vbat in 3920000 3640000 3650000 3660000 3561000 3610000 3630000 3640000; do
    _max=1001000
    sag_budget
    read -r value <gpu
    echo "$_max/$value"
    if [ "$value" = 0 ]; then echo 416000000 >gpu; fi
done
echo 26000000 >gpu
for _vbat in 3500000 3650000 3650000; do sag_budget; done
read -r value <gpu
echo "$value"
"""
        with tempfile.TemporaryDirectory() as tmp:
            values = subprocess.check_output(['unshare','-Urpf','--mount-proc','qemu-arm',
                '-L',GUEST,GUEST/'system/bin/sh','-c',code],cwd=tmp,text=True,timeout=10)
        self.assertEqual(values.splitlines(), ['1001000/416000000']+['598000/26000000']*2+
                         ['1001000/0']+['598000/26000000']*3+['1001000/0','26000000'])
