"""Execute the production RTC FG callbacks and ADC latch reader with fault injection."""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[3]


def function(source, marker):
    start = source.index(marker)
    opening = source.index('{', start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


def test_rtc_fg_and_ocv_callbacks():
    rtc = (ROOT / 'fork_linux/drivers/rtc/rtc-mt6397.c').read_text()
    adc = (ROOT / 'fork_linux/drivers/iio/adc/mt6323-auxadc.c').read_text()
    funcs = '\n'.join(function(rtc, name) for name in (
        'static int mtk_rtc_write_trigger(', 'static int mt6323_rtc_fg_read(',
        'static int mt6323_rtc_fg_write('))
    funcs += '\n' + function(adc, 'static int mt6323_auxadc_read_boot_ocv(')
    harness = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <errno.h>
typedef uint8_t u8;
typedef uint32_t u32;
#define MT6323_RTC_AL_HOU 0x1c
#define MT6323_RTC_FG_MASK 0xff00u
#define MT6323_RTC_FG_MAX 100
#define FIELD_GET(mask, val) (((val) & (mask)) >> __builtin_ctz(mask))
#define FIELD_PREP(mask, val) (((val) << __builtin_ctz(mask)) & (mask))
#define RTC_BBPU 0
#define RTC_BBPU_CBUSY 0x40
#define MTK_RTC_POLL_DELAY_US 1
#define MTK_RTC_POLL_TIMEOUT 1
#define AUXADC_DATA_MASK 0x7fffu
#define IIO_VAL_INT 1
#define scoped_guard(kind, lock) for (bool once = true; once; once = false)
struct device { void *parent; };
struct rtc_device { struct device dev; };
struct rtc_data { unsigned int wrtgr; };
struct mt6397_rtc { int lock; void *regmap; unsigned int addr_base;
 struct rtc_data *data; struct rtc_device *rtc_dev; };
struct mt6323_auxadc { void *regmap; int lock; };
static int held, read_count, write_count, trigger_count;
static int fail_read, fail_write, poll_error, corrupt;
static unsigned int stored, adc_raw;
static void mutex_lock(int *lock) { (void)lock; assert(!held); held = 1; }
static void mutex_unlock(int *lock) { (void)lock; assert(held); held = 0; }
#define dev_err(...) ((void)0)
static int regmap_read(void *map, unsigned int reg, unsigned int *val)
{
 (void)map;
 if (reg == 0x100) { *val = adc_raw; return fail_read ? -EIO : 0; }
 assert(held); read_count++;
 if (read_count == fail_read) return -EIO;
 *val = stored ^ (corrupt && read_count == 2 ? 0x100 : 0);
 return 0;
}
static int regmap_write(void *map, unsigned int reg, unsigned int val)
{
 (void)map; assert(held); write_count++;
 if (write_count == fail_write) return -EIO;
 if (reg == 0x3c) { assert(val == 1); trigger_count++; }
 else { assert(reg == 0x1c); stored = val; }
 return 0;
}
#define regmap_read_poll_timeout(map, reg, data, cond, delay, timeout) poll_error
FUNCTIONS
static void reset(unsigned int value)
{
 stored = value; held = read_count = write_count = trigger_count = 0;
 fail_read = fail_write = poll_error = corrupt = 0;
}
int main(void)
{
 struct rtc_data data = { .wrtgr = 0x3c };
 struct mt6397_rtc rtc = { .data = &data };
 struct mt6323_auxadc adc = {};
 unsigned int byte, low, soc, raw;
 int out, ret;
 u8 value;
 for (byte = 0; byte < 256; byte++) {
  reset((byte << 8) | 0xa5); value = 0xee;
  ret = mt6323_rtc_fg_read(&rtc, 0, &value, 1);
  assert(ret == (byte >= 1 && byte <= 100 ? 0 : -ENODATA));
  if (!ret) assert(value == byte);
  assert(!held && write_count == 0);
 }
 for (low = 0; low < 256; low++) for (soc = 1; soc <= 100; soc++) {
  reset(0xff00 | low); value = soc;
  assert(!mt6323_rtc_fg_write(&rtc, 0, &value, 1));
  assert(stored == (soc << 8 | low));
  assert(trigger_count == 1 && read_count == 2 && !held);
 }
 for (byte = 0; byte < 256; byte++) {
  reset(0x1234); value = byte;
  ret = mt6323_rtc_fg_write(&rtc, 0, &value, 1);
  if (byte < 1 || byte > 100) assert(ret == -EINVAL && !write_count);
  else assert(!ret);
 }
 reset(0x1234); value = 59;
 assert(mt6323_rtc_fg_write(&rtc, 1, &value, 1) == -EINVAL);
 assert(mt6323_rtc_fg_read(&rtc, 0, &value, 2) == -EINVAL);
 for (int i = 1; i <= 2; i++) {
  reset(0x1234); fail_read = i; value = 59;
  assert(mt6323_rtc_fg_write(&rtc, 0, &value, 1) == -EIO && !held);
  reset(0x1234); fail_write = i; value = 59;
  assert(mt6323_rtc_fg_write(&rtc, 0, &value, 1) == -EIO && !held);
 }
 reset(0x1234); poll_error = -ETIMEDOUT; value = 59;
 assert(mt6323_rtc_fg_write(&rtc, 0, &value, 1) == -ETIMEDOUT && !held);
 reset(0x1234); corrupt = 1; value = 59;
 assert(mt6323_rtc_fg_write(&rtc, 0, &value, 1) == -EIO && !held);
 /* Exhaust the 15-bit ADC input with and without the status bit. */
 reset(0);
 for (raw = 0; raw < 65536; raw++) {
  int mv = ((raw & 0x7fff) * 7200 >> 15) + 8;
  adc_raw = raw; out = -1;
  ret = mt6323_auxadc_read_boot_ocv(&adc, 0x100, &out);
  assert(ret == (mv >= 2500 && mv <= 4450 ? IIO_VAL_INT : -ENODATA));
  assert(out == (ret == IIO_VAL_INT ? mv : -1));
 }
 adc_raw = 17622; fail_read = 1; out = -1;
 assert(mt6323_auxadc_read_boot_ocv(&adc, 0x100, &out) == -EIO && out == -1);
 return 0;
}
'''.replace('FUNCTIONS', funcs)
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / 'rtc_fg'
        subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                        '-Wno-unused-variable', '-x', 'c', '-', '-o', str(binary)],
                       input=harness, text=True, check=True)
        subprocess.run([str(binary)], check=True)
