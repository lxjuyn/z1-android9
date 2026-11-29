"""Run production battery persistence and reboot callbacks against mocked NVMEM."""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]
SUPPLY = ROOT / 'fork_linux/drivers/power/supply'


def function(source, marker):
    start = source.index(marker)
    opening = source.index('{', start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


def test_production_persistence_and_reboot():
    source = (SUPPLY / 'generic-adc-battery.c').read_text()
    funcs = '\n'.join(function(source, name) for name in (
        'static void gab_z1_save_rtc_soc(', 'static void gab_z1_flush(',
        'static int gab_z1_reboot('))
    harness = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <errno.h>
#include "z1_battery_seed.h"
typedef uint8_t u8;
#define READ_ONCE(value) (value)
#define WRITE_ONCE(value, new) ((value) = (new))
#define NOTIFY_DONE 0
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define dev_warn_ratelimited(...) ((void)0)
struct delayed_work { int unused; };
struct nvmem_cell { int unused; };
struct notifier_block { int unused; };
struct gab {
 struct nvmem_cell *rtc_fg;
 int rtc_soc, last_capacity;
 bool seed_reliable, stopping, work_ready;
 unsigned int good_samples;
 struct delayed_work oam_work, bat_work;
 struct notifier_block reboot_nb;
};
static struct gab *active;
static int writes, cancellations, result, saved, index_event;
static char events[8];
static int nvmem_cell_write(struct nvmem_cell *cell, const void *data, size_t len)
{
 assert(cell && len == 1); writes++; saved = *(const u8 *)data;
 events[index_event++] = 'W';
 return result;
}
static void cancel_delayed_work_sync(struct delayed_work *work)
{
 assert(active && active->stopping);
 assert(work == &active->oam_work || work == &active->bat_work);
 cancellations++; events[index_event++] = work == &active->oam_work ? 'C' : 'B';
}
FUNCTIONS
static struct nvmem_cell cell;
static void reset(struct gab *bat)
{
 memset(bat, 0, sizeof(*bat));
 bat->rtc_fg = &cell; bat->rtc_soc = 59; bat->last_capacity = 59;
 bat->seed_reliable = true; bat->work_ready = true;
 active = bat; writes = cancellations = index_event = 0;
 result = 1; saved = -1; memset(events, 0, sizeof(events));
}
int main(void)
{
 struct gab bat;
 reset(&bat);
 gab_z1_save_rtc_soc(&bat, 59, false);
 assert(writes == 0 && bat.rtc_soc == 59);
 gab_z1_save_rtc_soc(&bat, 60, false);
 assert(writes == 1 && saved == 60 && bat.rtc_soc == 60);
 reset(&bat);
 gab_z1_save_rtc_soc(&bat, 59, true);
 assert(writes == 1 && saved == 59 && bat.rtc_soc == 59);
 /* Provider failure includes failed WRTGR/readback: never advance the cache. */
 for (int i = 0; i < 4; i++) {
  const int failures[] = { -EIO, -ETIMEDOUT, 0, 2 };
  reset(&bat); result = failures[i];
  gab_z1_save_rtc_soc(&bat, 60, true);
  assert(writes == 1 && bat.rtc_soc == 59);
  result = 1;
  gab_z1_save_rtc_soc(&bat, 60, false);
  assert(writes == 2 && bat.rtc_soc == 60);
 }
 for (int soc = -2; soc <= 102; soc++) {
  reset(&bat);
  gab_z1_save_rtc_soc(&bat, soc, true);
  if (soc < 0 || soc > 100) assert(!writes && bat.rtc_soc == 59);
  else assert(writes == 1 && saved == (soc ? soc : 1));
 }
 /* Three successful observations qualify an initially uncertain seed. */
 for (unsigned int good = 0; good <= 3; good++) {
  reset(&bat); bat.seed_reliable = false; bat.good_samples = good;
  gab_z1_save_rtc_soc(&bat, 60, true);
  assert(writes == (good >= 3 ? 1 : 0));
 }
 reset(&bat); bat.rtc_fg = NULL;
 gab_z1_save_rtc_soc(&bat, 60, true); assert(!writes);
 /* Restart2 and normal shutdown use cached UI, after stopping/draining work. */
 reset(&bat);
 assert(gab_z1_reboot(&bat.reboot_nb, 0, "z1-charger-normal") == NOTIFY_DONE);
 assert(bat.stopping && cancellations == 2 && writes == 1 && saved == 59);
 assert(!strcmp(events, "CBW"));
 reset(&bat); bat.last_capacity = -1;
 gab_z1_flush(&bat);
 assert(cancellations == 2 && !writes && bat.rtc_soc == 59);
 reset(&bat); bat.seed_reliable = false; bat.good_samples = 2;
 gab_z1_flush(&bat);
 assert(cancellations == 2 && !writes && bat.rtc_soc == 59);
 reset(&bat); result = -EIO;
 gab_z1_flush(&bat);
 assert(!strcmp(events, "CBW") && bat.rtc_soc == 59);
 return 0;
}
'''.replace('FUNCTIONS', funcs)
    # No ADC/read-property stubs exist: adding a fresh sample to these callbacks
    # becomes a compilation failure, including on reboot's fragile power path.
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / 'battery_persistence'
        subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                        '-Wno-unused-parameter', '-I', str(SUPPLY),
                        '-x', 'c', '-', '-o', str(binary)],
                       input=harness, text=True, check=True)
        subprocess.run([str(binary)], check=True)
