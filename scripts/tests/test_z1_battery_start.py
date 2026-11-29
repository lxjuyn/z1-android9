"""Exercise production gab_z1_oam_start with the stock Z1 voltage profile."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

from test_z1_battery_persistence import function

SUPPLY = Path(__file__).resolve().parents[3] / 'fork_linux/drivers/power/supply'


def test_production_oam_start():
    source = (SUPPLY / 'generic-adc-battery.c').read_text()
    start = function(source, 'static int gab_z1_oam_start(')
    harness = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include "z1_battery_profile.h"
#include "z1_battery_seed.h"
#define Z1_OAM_START_SAMPLES 5
#define dev_info(dev, fmt, ...) ((void)printf(fmt, __VA_ARGS__))
#define dev_warn_ratelimited(dev, fmt, ...) ((void)printf(fmt, __VA_ARGS__))
struct power_supply { int dev; };
struct iio_channel { int unused; };
struct gab {
 struct power_supply *psy;
 struct iio_channel *boot_ocv;
 int rtc_soc, boot_mode;
 bool seed_reliable;
 struct z1_oam_state oam;
};
static int sample_mv, sample_error, boot_mv, boot_error, rtc, supplied;
static int sample_calls, boot_calls, rtc_calls;
static int gab_z1_sample_vbat(struct gab *bat, int count, int *mv)
{
 assert(bat && count == 5); sample_calls++;
 if (sample_error) return sample_error;
 *mv = sample_mv; return 0;
}
static int power_supply_am_i_supplied(struct power_supply *psy)
{
 assert(psy); return supplied;
}
static int iio_read_channel_processed(struct iio_channel *channel, int *mv)
{
 assert(channel); boot_calls++;
 if (boot_error) return boot_error;
 *mv = boot_mv; return 0;
}
static int gab_z1_read_rtc_soc(struct gab *bat)
{
 assert(bat); rtc_calls++; return rtc;
}
FUNCTION
static struct power_supply psy;
static struct iio_channel channel;
static void reset(struct gab *bat)
{
 memset(bat, 0, sizeof(*bat));
 bat->psy = &psy; bat->boot_ocv = &channel; bat->boot_mode = 0;
 sample_mv = 3538; boot_mv = 4080; rtc = -ENODATA; supplied = 1;
 sample_error = boot_error = 0;
 sample_calls = boot_calls = rtc_calls = 0;
}
int main(void)
{
 struct gab bat;
 int mv, online;
 reset(&bat);
 assert(gab_z1_oam_start(&bat, &mv, &online) == 0);
 assert(bat.oam.initialized && 100 - bat.oam.d5 == 60);
 assert(bat.seed_reliable && mv == 3538 && online == 1);
 assert(sample_calls == 1 && boot_calls == 1 && rtc_calls == 1);
 /* A live terminal collapse must not reject an independent raw4080 latch. */
 for (int terminal = 3300; terminal <= 3582; terminal += 47) {
  reset(&bat); sample_mv = terminal;
  assert(gab_z1_oam_start(&bat, &mv, &online) == 0);
  assert(100 - bat.oam.d5 == 60 && bat.seed_reliable);
 }
 /* RTC recovery works even when the latch is invalid/unreadable after restart. */
 const int terminal[] = {3461, 3538, 3582, 4290};
 const int modes[] = {0, 8, 9};
 for (unsigned int i = 0; i < sizeof(terminal) / sizeof(terminal[0]); i++) {
  for (unsigned int j = 0; j < sizeof(modes) / sizeof(modes[0]); j++) {
   reset(&bat); sample_mv = terminal[i]; boot_mv = 0; rtc = 59;
   bat.boot_mode = modes[j];
   assert(gab_z1_oam_start(&bat, &mv, &online) == 0);
   assert(100 - bat.oam.d5 == 59 && bat.seed_reliable);
   reset(&bat); sample_mv = terminal[i]; boot_error = -ETIMEDOUT; rtc = 59;
   assert(gab_z1_oam_start(&bat, &mv, &online) == 0);
   assert(100 - bat.oam.d5 == 59 && bat.seed_reliable);
  }
 }
 for (int edge = 1; edge <= 100; edge += 99) {
  reset(&bat); boot_mv = 0; rtc = edge;
  assert(gab_z1_oam_start(&bat, &mv, &online) == 0);
  assert(100 - bat.oam.d5 == edge && bat.seed_reliable);
 }
 /* The actual caller, not only the seed helper, rejects invalid RTC bytes. */
 const int invalid_rtc[] = {-ENODATA, -EIO, 0, 101, 127, 255};
 for (unsigned int i = 0; i < sizeof(invalid_rtc) / sizeof(invalid_rtc[0]); i++) {
  reset(&bat); rtc = invalid_rtc[i];
  assert(gab_z1_oam_start(&bat, &mv, &online) == 0);
  assert(100 - bat.oam.d5 == 60 && bat.seed_reliable);
 }
 const int invalid_ocv[] = {0, 907, 2999, 4451, 7207};
 for (unsigned int i = 0; i < sizeof(invalid_ocv) / sizeof(invalid_ocv[0]); i++) {
  reset(&bat); boot_mv = invalid_ocv[i]; rtc = 59;
  assert(gab_z1_oam_start(&bat, &mv, &online) == 0);
  assert(100 - bat.oam.d5 == 59 && bat.seed_reliable);
 }
 /* Missing latch and RTC still provide terminal capacity, not endless ENODATA. */
 reset(&bat); boot_error = -EIO; sample_mv = 3800;
 assert(gab_z1_oam_start(&bat, &mv, &online) == 0);
 assert(100 - bat.oam.d5 == 100 - z1_oam_by_voltage(&z1_oam_stock_profile, 3800, false));
 assert(!bat.seed_reliable && mv == 3800);
 /* An unavailable supplier is retried before consuming the boot latch or RTC. */
 reset(&bat); supplied = -ENODEV;
 assert(gab_z1_oam_start(&bat, &mv, &online) == -ENODEV);
 assert(!bat.oam.initialized && boot_calls == 0 && rtc_calls == 0);
 supplied = 1;
 assert(gab_z1_oam_start(&bat, &mv, &online) == 0);
 assert(bat.oam.initialized && 100 - bat.oam.d5 == 60);
 reset(&bat); sample_error = -ERANGE;
 assert(gab_z1_oam_start(&bat, &mv, &online) == -ERANGE);
 assert(!bat.oam.initialized && boot_calls == 0 && rtc_calls == 0);
 /* Unplugged valid OCV uses no charger correction. */
 reset(&bat); supplied = 0; boot_mv = 3880;
 assert(gab_z1_oam_start(&bat, &mv, &online) == 0);
 assert(100 - bat.oam.d5 == 60 && online == 0);
 return 0;
}
'''
    with tempfile.TemporaryDirectory(prefix='z1_battery_start_') as temp:
        path = Path(temp)
        (path / 'linux').mkdir()
        (path / 'linux/array_size.h').write_text(
            '#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))\n')
        c_file = path / 'start.c'
        c_file.write_text(harness.replace('FUNCTION', start))
        exe = path / 'start'
        subprocess.run(shlex.split(os.environ.get('HOSTCC', 'cc')) + [
            '-std=gnu11', '-Wall', '-Wextra', '-Werror',
            '-I', str(path), '-I', str(SUPPLY), str(c_file), '-o', str(exe)
        ], check=True)
        subprocess.run([str(exe)], check=True)
