"""Host replay of the actual driver seed function and power policy helpers."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

PRELUDE = r"""
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
typedef uint64_t u64;
#include "z1_soc_recovery.h"
#include "z1_battery_seed.h"
#include "z1_charge_policy.h"
#define Z1_OAM_START_SAMPLES 5
struct gab {
    int spread_mv, rtc_soc, boot_mode;
    bool seed_reliable;
    struct z1_oam_state oam;
    struct z1_soc_check check;
    struct z1_sleep_gauge sleep_gauge;
};
static int live, adc8, plugged, rtc;
#define dev_info(dev, ...) printf(__VA_ARGS__)
#define dev_warn_ratelimited(dev, ...) printf(__VA_ARGS__)
#define gab_z1_sample_vbat(g,n,v) (*(v)=live,0)
#define power_supply_am_i_supplied(p) plugged
#define iio_read_channel_processed(p,v) (*(v)=adc8,0)
#define gab_z1_read_rtc_soc(g) rtc
"""


@unittest.skipUnless(os.getenv('Z1_QMAX_TREE'), 'need patched Linux tree')
class Gauge(unittest.TestCase):
    def check(self, body):
        supply = Path(os.environ['Z1_QMAX_TREE']) / 'drivers/power/supply'
        driver = (supply / 'generic-adc-battery.c').read_text()
        seed = driver[driver.index('static int gab_z1_oam_start('):
                      driver.index('static void gab_z1_report_sweep(')]
        with tempfile.TemporaryDirectory() as tmp:
            inc = Path(tmp) / 'linux'
            inc.mkdir()
            (inc / 'array_size.h').write_text('#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))\n')
            exe = Path(tmp) / 'gauge'
            subprocess.run(['cc', '-std=c11', '-Wall', '-Werror', '-Wno-unused-function',
                            '-I', tmp, '-I', supply, '-x', 'c', '-', '-o', exe],
                           input=PRELUDE + seed + body, text=True, check=True)
            subprocess.run([exe], check=True)

    def test_seed(self):
        self.check(r"""
static int boot(int mv, int latch, int usb, int saved, int mode) {
    struct gab g={.boot_mode=mode};
    int b, p;
    live=mv; adc8=latch; plugged=usb; rtc=saved;
    assert(!gab_z1_oam_start(&g,&b,&p) && b==mv && p==usb);
    return 100-g.oam.d5;
}
int main(void) {
    assert(boot(3543,4210,1,-61,8)==1);
    assert(boot(3561,4210,1,1,0)==1);
    assert(boot(3661,3804,1,2,8)==2);
    assert(boot(3596,3783,0,2,0)==2);
    assert(boot(3582,0,0,59,0)==59);
    assert(boot(3380,4250,1,55,8)==55);
    assert(boot(3380,4250,1,-61,8)==0);
    struct z1_battery_ui u={0};
    for(int j=1;j<=4;j++)
        assert(z1_battery_ui_update(&u,55,3380,true)==(j<4?55:0));
    assert(boot(4200,4200,0,2,0)==2);
    assert(boot(4200,4200,0,2,-1)==94);
    assert(boot(4200,4400,1,2,8)==2);
}
""")

    def test_plugged_display(self):
        self.check(r"""
int main(void) {
    struct z1_battery_ui u={.capacity=100,.initialized=true};
    for(int j=0;j<80;j++)
        assert(z1_battery_ui_update(&u,94+j%2,4200,true)==100);
    for(int j=0;j<30;j++) assert(z1_battery_ui_update(&u,94,4200,true)==100);
    z1_battery_ui_sample_failed(&u);
    for(int j=0;j<30;j++) assert(z1_battery_ui_update(&u,94,4200,true)==100);
    assert(z1_battery_ui_update(&u,94,4200,true)==99);
}
""")

    def test_current(self):
        self.check(r"""
int main(void) {
    struct z1_window w={0};
    struct z1_sample a={.valid=true,.batsns_mv=3800,.isense_mv=3840,
                        .vcdt_mv=500,.temp_decic=240};
    struct z1_session s={0};
    int b[]={3800,3800,3800}, i[]={3840,3840,3840};
    for(int j=0;j<7;j++){
        i[1]=j<2?3760:j<4?3930:3840;
        z1_collect(&w,&a,b,i,true,500*j);
        assert(a.quiet==(j==6));
    }
    assert(a.avg_ma==200 && a.avg_mv==3800);
    a.isense_mv=3941;
    assert(z1_policy_step(&s,&a,Z1_PROTECT,true,true,3500)==Z1_OVERCURRENT);
    z1_collect(&w,&a,b,i,true,6000);
    assert(!a.quiet && w.n==3);
    z1_collect(&w,&a,b,b,false,6500);
    assert(!w.n && a.off_quiet);
}
""")

    def test_resistance(self):
        self.check(r"""
int main(void) {
    struct z1_session s={.quiet_on=true,.relax_on_mv=3900,.relax_on_ma=200,
                         .filtered_on_mv=3900,.filtered_on_ma=200};
    struct z1_sample off={.off_quiet=true,.batsns_mv=3850};
    for(int j=1;j<=3;j++) {
        s.relax_start=180000*j;
        z1_update_dc_ir(&s,&off,0,s.relax_start+1000);
        assert(s.confirmed_ir==(j==3?250:0));
        assert((s.esr_grade==Z1_ESR_GOOD)==(j==3));
    }
    off.batsns_mv=3594;
    s.relax_on_ma=s.filtered_on_ma=160;
    s.relax_start+=180000;
    z1_update_dc_ir(&s,&off,0,s.relax_start+1000);
    assert(s.dc_ir_mohm==1912 && !s.confirmed_ir && s.esr_grade==Z1_ESR_CRITICAL);
    off.off_quiet=false;
    z1_update_dc_ir(&s,&off,0,s.relax_start+1100);
    assert(!s.ir_count && !s.confirmed_ir);
}
""")

    def test_sleep(self):
        self.check(r"""
int main(void) {
    struct z1_sleep_gauge g={.last_latch=4100};
    for(int j=0;j<11;j++) assert(!z1_sleep_anchor(&g,300,4100,3700,10,false));
    assert(z1_sleep_anchor(&g,300,4100,3710,10,false)==3750);
    assert(!g.seconds);
    assert(!z1_sleep_anchor(&g,3600,3720,3700,50,false));
    assert(!z1_sleep_anchor(&g,10,3720,3700,10,true) && !g.seconds);
    assert(z1_sleep_anchor(&g,3600,3740,3700,10,false)==3740);
}
""")
