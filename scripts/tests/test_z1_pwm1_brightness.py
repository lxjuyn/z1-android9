"""Exercise the production PWM1 callbacks after the deployed HAL's scaling.

Only mocked MMIO is used. The legacy six-level range must fail the positive
luminance contract, even though its own FIFO arithmetic is internally valid.
"""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[2] / "drivers/z1_pwm1_backlight/z1_pwm1_backlight.c"


def body(source, name):
    match = re.search(r"^static [^;{}]*\b" + name + r"\([^;{}]*\)\s*\{.*?^\}",
                      source, re.M | re.S)
    if not match:
        raise AssertionError("missing production function: " + name)
    return match.group(0)


class Pwm1BrightnessTests(unittest.TestCase):
    def test_hal_range_preserves_positive_light_and_mmio_scope(self):
        source = SOURCE.read_text()
        constants = "\n".join(re.findall(r"^#define (?:ENABLE|CHANNEL|DATA0|DATA1|LEVELS)\s+[^\n]+", source, re.M))
        functions = "\n\n".join(body(source, name) for name in
                                 ("enable_channel", "pulse_count", "fifo_data", "apply_locked",
                                  "set_brightness", "get_brightness"))
        harness = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define BIT(n) (1u << (n))
#define DIV_ROUND_UP(a,b) (((a)+(b)-1)/(b))
#define lower_32_bits(x) ((uint32_t)(x))
#define upper_32_bits(x) ((uint32_t)((x)>>32))
#define READ_ONCE(x) (x)
#define LED_OFF 0
#define EIO 5
#define led_brightness brightness_enum
enum brightness_enum { brightness_off = 0 };
typedef uint32_t u32;
typedef uint64_t u64;
struct led_classdev { void *dev; };
struct z1_bl {
    struct led_classdev led;
    unsigned char *base;
    int lock;
    u64 factory_data;
    unsigned int factory_high, requested;
    bool blank;
};
#define container_of(p,t,m) ((t *)((char *)(p) - offsetof(t,m)))
#define spin_lock_irqsave(lock,flags) do { (void)(lock); (flags)=0; } while (0)
#define spin_unlock_irqrestore(lock,flags) do { (void)(lock); (void)(flags); } while (0)
#define dev_err_ratelimited(...) assert(!"unexpected readback failure")
static uint32_t registers[0x100/4];
static unsigned writes;
static u32 readl(void *ptr) { return *(u32 *)ptr; }
static void writel(u32 value, void *ptr) {
    ptrdiff_t offset = (unsigned char *)ptr - (unsigned char *)registers;
    assert(offset == 0x00 || offset == 0x70 || offset == 0x74);
    *(u32 *)ptr = value;
    ++writes;
}
/* CONSTANTS */
/* FUNCTIONS */
static void check_range(u64 factory, unsigned high, u64 emitted_mask) {
    struct z1_bl bl = { .base=(unsigned char *)registers,
        .factory_data=factory, .factory_high=high };
    unsigned previous = 0;
    for (unsigned luminance=0; luminance<=255; ++luminance) {
        memset(registers, 0x5a, sizeof(registers));
        registers[ENABLE/4] = 0xa5;
        writes = 0;
        /* Exact deployed light HAL contract: floor(luminance * max / 255). */
        unsigned scaled = luminance * LEVELS / 255;
        set_brightness(&bl.led, (enum brightness_enum)scaled);
        assert((registers[ENABLE/4] & ~CHANNEL) == (0xa5 & ~CHANNEL));
        assert(get_brightness(&bl.led) == scaled);
        if (!luminance) {
            assert(!(registers[ENABLE/4] & CHANNEL));
            assert(registers[DATA0/4] == 0x5a5a5a5a);
            assert(registers[DATA1/4] == 0x5a5a5a5a);
            continue;
        }
        assert(scaled > 0);
        assert(registers[ENABLE/4] & CHANNEL);
        u64 data = registers[DATA0/4] | ((u64)registers[DATA1/4] << 32);
        unsigned active = __builtin_popcountll(data & emitted_mask);
        assert(active > 0 && active <= high && active >= previous);
        unsigned original = DIV_ROUND_UP(high * scaled, LEVELS);
        assert(active <= original);
        if (high != 32) assert(active == original);
        if (high == 32) assert(active <= previous + 1);
        assert(!(data & ~factory));
        assert((data & ~emitted_mask) == (factory & ~emitted_mask));
        assert(writes <= 3);
        if (luminance == 255) assert(data == factory && active == high);
        previous = active;
    }
    /* OFF while blanked is a HAL notification; preserve the wake level. */
    bl.requested = LEVELS / 2;
    bl.blank = true;
    writes = 0;
    set_brightness(&bl.led, (enum brightness_enum)0);
    assert(bl.requested == LEVELS / 2 && get_brightness(&bl.led) == 0);
    assert(!(registers[ENABLE/4] & CHANNEL));
    bl.blank = false;
    assert(apply_locked(&bl) == 0);
    assert(registers[ENABLE/4] & CHANNEL);
    assert(get_brightness(&bl.led) == LEVELS / 2);
    /* Explicit unblanked zero remains off across a later gate cycle. */
    set_brightness(&bl.led, (enum brightness_enum)0);
    bl.blank = true; assert(apply_locked(&bl) == 0);
    bl.blank = false; assert(apply_locked(&bl) == 0);
    assert(!bl.requested && !(registers[ENABLE/4] & CHANNEL));
}
int main(void) {
    assert(pulse_count(32, 0) == 0);
    /* Pie slider positions 0, 25, 50, 75, 90 and 100 percent. */
    assert(pulse_count(32, 10) == 1);
    assert(pulse_count(32, 13) == 1);
    assert(pulse_count(32, 15) == 2);
    assert(pulse_count(32, 30) == 3);
    assert(pulse_count(32, 75) == 5);
    assert(pulse_count(32, 153) == 11);
    assert(pulse_count(32, 255) == 32);
    /* Runtime LK control=0x3f01 => STOP=31: upper data bits are ignored. */
    check_range(UINT64_C(0x020f969bffffffff), 32, UINT64_C(0xffffffff));
    check_range(UINT64_C(0xffffffffffffffff), 64, UINT64_MAX);
    check_range(UINT64_C(0x5555555555555555), 32, UINT64_MAX);
    puts("PASS 3 FIFO patterns x 256 HAL luminance values, MMIO scope and OFF/wake");
    return 0;
}
'''
        harness = harness.replace("/* CONSTANTS */", constants).replace("/* FUNCTIONS */", functions)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "test.c").write_text(harness)
            subprocess.run(["gcc", "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
                            str(path / "test.c"), "-o", str(path / "test")], check=True)
            subprocess.run([str(path / "test")], check=True)


if __name__ == "__main__":
    unittest.main()
