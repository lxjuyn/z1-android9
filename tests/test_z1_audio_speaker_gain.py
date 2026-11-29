"""Execute the production MT6323 speaker gain callbacks with a fake PMIC."""
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
CODEC = ROOT / 'fork_linux/sound/soc/codecs/mt6323.c'


def function(source, name):
    start = source.index('static ', source.index(name) - 24)
    brace = source.index('{', start)
    depth = 1
    end = brace + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


def test_production_speaker_gain_callbacks(tmp_path):
    source = CODEC.read_text()
    constants = '\n'.join(re.findall(
        r'^#define (?:AUDTOP_CON5_HP_GAIN_MASK|Z1_HP_GAIN_\w+)\s+[^\n]+',
        source, re.M))
    callbacks = '\n'.join(function(source, name) for name in (
        'z1_hp_gain', 'z1_headphone_event', 'z1_profile_put', 'z1_gain_put',
        'z1_boost_put'))
    harness = r'''
#include <assert.h>
#include <stdbool.h>
#include <string.h>
#define AUDTOP_CON(n) (0x700 + 2 * (n))
#define WRITE_ONCE(x, v) ((x) = (v))
struct mt6323_codec_priv {
    bool z1_hp_active, z1_speaker_gain, z1_speaker_boost;
    void *regmap;
};
struct snd_soc_component { void *card; struct mt6323_codec_priv *priv; };
struct snd_soc_dapm_widget { struct snd_soc_component *dapm; };
struct snd_kcontrol { struct snd_soc_component *comp; };
struct snd_ctl_elem_value { struct { struct { long value[1]; } integer; } value; };
static bool headphone, locked;
static int pmic = 0x2214, fail_write;
static struct snd_soc_component *snd_kcontrol_chip(struct snd_kcontrol *c)
{ return c->comp; }
static struct mt6323_codec_priv *snd_soc_component_get_drvdata(struct snd_soc_component *c)
{ return c->priv; }
static struct snd_soc_component *snd_soc_component_to_dapm(struct snd_soc_component *c)
{ return c; }
static struct snd_soc_component *snd_soc_dapm_to_component(struct snd_soc_component *c)
{ return c; }
static bool snd_soc_dapm_get_pin_status(struct snd_soc_component *c, const char *pin)
{ assert(locked); assert(!strcmp(pin, "Headphone")); return headphone; }
static bool of_machine_is_compatible(const char *name)
{ return !strcmp(name, "jbo,z1"); }
static void snd_soc_dapm_mutex_lock(void *card) { assert(!locked); locked = true; }
static void snd_soc_dapm_mutex_unlock(void *card) { assert(locked); locked = false; }
static int regmap_update_bits(void *map, int reg, unsigned mask, unsigned value)
{
    assert(locked); assert(reg == AUDTOP_CON(5)); assert(mask == 0x7700);
    if (fail_write) return -5;
    pmic = (pmic & ~mask) | (value & mask);
    return 0;
}
'''
    main = r'''
int main(void)
{
    struct mt6323_codec_priv priv = { .z1_hp_active = true };
    struct snd_soc_component comp = { .priv = &priv };
    struct snd_kcontrol ctl = { .comp = &comp };
    struct snd_soc_dapm_widget widget = { .dapm = &comp };
    struct snd_ctl_elem_value val = {0};
    /* Legacy Normal remains Stock, High adds +4 dB, every write keeps bias. */
    val.value.integer.value[0] = 1;
    assert(z1_gain_put(&ctl, &val) == 1 && pmic == 0x5514);
    assert(z1_boost_put(&ctl, &val) == 1 && pmic == 0x7714);
    val.value.integer.value[0] = 0;
    assert(z1_boost_put(&ctl, &val) == 1 && pmic == 0x5514);
    /* Failed writes cannot publish a new software setting. */
    fail_write = 1; val.value.integer.value[0] = 1;
    assert(z1_boost_put(&ctl, &val) == -5 && !priv.z1_speaker_boost);
    fail_write = 0;
    assert(z1_boost_put(&ctl, &val) == 1 && pmic == 0x7714);
    /* Jack handover is guarded even if an old client leaves High requested. */
    headphone = true; locked = true;
    assert(z1_headphone_event(&widget, &ctl, 0) == 0 && pmic == 0x2214);
    locked = false;
    val.value.integer.value[0] = 0;
    assert(z1_boost_put(&ctl, &val) == 1 && pmic == 0x2214);
    val.value.integer.value[0] = 1;
    assert(z1_boost_put(&ctl, &val) == 1 && pmic == 0x2214);
    headphone = false; locked = true;
    assert(z1_headphone_event(&widget, &ctl, 0) == 0 && pmic == 0x7714);
    locked = false;
    /* Boost alone cannot bypass the legacy speaker-mode gate. */
    val.value.integer.value[0] = 0;
    assert(z1_gain_put(&ctl, &val) == 1 && pmic == 0x2214);
    /* Unpowered changes are deferred, with no depop/idle register writes. */
    priv.z1_hp_active = false; val.value.integer.value[0] = 1;
    assert(z1_gain_put(&ctl, &val) == 1 && pmic == 0x2214);
    assert(!locked);
    return 0;
}
'''
    path = tmp_path / 'speaker_gain.c'
    path.write_text(harness + '\n' + constants + '\n' + callbacks + '\n' + main)
    binary = tmp_path / 'speaker_gain'
    subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                    '-Wno-unused-parameter', str(path), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)


def test_mt6323_gain_controls_use_real_pga_registers():
    source = CODEC.read_text()
    assert not re.search(r'^#define ZCD_CON[12]\b', source, re.M)
    assert 'SOC_DOUBLE_TLV("Headphone Volume", AUDTOP_CON(5), 12, 8, 7, 0,' in source
    assert 'SOC_SINGLE_BOOL_EXT("Z1 Speaker Boost Switch"' in source
    route = (ROOT / 'z1a9_gpt/scripts/r8_audio/z1_audio_route.sh').read_text()
    assert 'set_one "Headphone Volume" 2' in route
