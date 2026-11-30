"""Run production DAC/MIC events and check the shared analog reference."""
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def function(source, name):
    match = re.search(r'static (?:int|void) ' + name + r'\([^;]+?\)\s*\{', source)
    start = match.start()
    end = source.index('{', start) + 1
    depth = 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


def test_duplex_reference_survives_either_stream_closing(tmp_path):
    source = (ROOT / 'fork_linux/sound/soc/codecs/mt6323.c').read_text()
    macros = '\n'.join(line for line in source.splitlines()
                       if line.startswith('#define ') and not line.endswith('\\'))
    stubs = r'''
#include <assert.h>
#include <stdbool.h>
#define BIT(n) (1u << (n))
#define GENMASK(h,l) (((~0u) << (l)) & ((~0u) >> (31-(h))))
#define SND_SOC_DAPM_PRE_PMU 1
#define SND_SOC_DAPM_POST_PMD 2
struct regmap { unsigned int regs[65536]; };
struct mutex { bool held; };
struct mt6323_codec_priv {
 struct regmap *regmap; struct mutex newif_lock;
 unsigned int mic_rate, mic_mux; bool mic_pwr, dl_pwr;
};
struct snd_soc_component { struct mt6323_codec_priv *priv; };
struct snd_soc_dapm_widget { struct snd_soc_component *dapm; };
struct snd_kcontrol { int unused; };
#define snd_soc_component_get_drvdata(c) ((c)->priv)
#define snd_soc_dapm_to_component(d) (d)
static void mutex_lock(struct mutex *m) { assert(!m->held); m->held = true; }
static void mutex_unlock(struct mutex *m) { assert(m->held); m->held = false; }
static int regmap_read(struct regmap *m, unsigned a, unsigned *v)
{ *v = m->regs[a]; return 0; }
static int regmap_write(struct regmap *m, unsigned a, unsigned v)
{ m->regs[a] = v; return 0; }
static int regmap_update_bits(struct regmap *m, unsigned a, unsigned mask, unsigned v)
{ m->regs[a] = (m->regs[a] & ~mask) | (v & mask); return 0; }
'''
    callbacks = '\n'.join(function(source, name) for name in (
        'mt6323_top_trigger', 'mt6323_mic_mux_apply',
        'mt6323_mic_event', 'mt6323_dac_event'))
    checks = r'''
int main(void) {
 /* Both opening orders, then either closing order, with realistic idle. */
 for (int mic_first = 0; mic_first < 2; ++mic_first)
 for (int mic_closes_first = 0; mic_closes_first < 2; ++mic_closes_first) {
  struct regmap map = {0};
  struct mt6323_codec_priv p = { .regmap = &map, .mic_rate = 48000 };
  struct snd_soc_component comp = { .priv = &p };
  struct snd_soc_dapm_widget w = { .dapm = &comp };
  map.regs[0x700] = 0x6010;
  if (mic_first) mt6323_mic_event(&w, 0, SND_SOC_DAPM_PRE_PMU);
  mt6323_dac_event(&w, 0, SND_SOC_DAPM_PRE_PMU);
  if (!mic_first) mt6323_mic_event(&w, 0, SND_SOC_DAPM_PRE_PMU);
  assert((map.regs[0x700] & 0x7800) == 0x7800);
  assert(p.mic_pwr && p.dl_pwr && !p.newif_lock.held);
  if (mic_closes_first) {
   mt6323_mic_event(&w, 0, SND_SOC_DAPM_POST_PMD);
   assert(!p.mic_pwr && p.dl_pwr);
   assert((map.regs[0x700] & 0x7f80) == 0x7000);
   mt6323_dac_event(&w, 0, SND_SOC_DAPM_POST_PMD);
  } else {
   unsigned mic_bits = map.regs[0x700] & 0x7fef;
   mt6323_dac_event(&w, 0, SND_SOC_DAPM_POST_PMD);
   assert(p.mic_pwr && !p.dl_pwr);
   assert((map.regs[0x700] & 0x7fef) == mic_bits);
   assert((map.regs[0x700] & 0x7800) == 0x7800);
   /* A new playback stream must likewise leave live MIC bits intact. */
   mt6323_dac_event(&w, 0, SND_SOC_DAPM_PRE_PMU);
   mt6323_dac_event(&w, 0, SND_SOC_DAPM_POST_PMD);
   assert((map.regs[0x700] & 0x7fef) == mic_bits);
   mt6323_mic_event(&w, 0, SND_SOC_DAPM_POST_PMD);
  }
  assert((map.regs[0x700] & 0x7f80) == 0x6000);
  assert(!p.mic_pwr && !p.dl_pwr && !p.newif_lock.held);
  /* Playback-only, shared by HP/speaker/earpiece and non-Z1 machines. */
  mt6323_dac_event(&w, 0, SND_SOC_DAPM_PRE_PMU);
  assert((map.regs[0x700] & 0x7000) == 0x7000);
  mt6323_dac_event(&w, 0, SND_SOC_DAPM_POST_PMD);
  assert((map.regs[0x700] & 0x7000) == 0x6000);
 }
 return 0;
}
'''
    path = tmp_path / 'duplex.c'
    path.write_text(stubs + macros + '\n' + callbacks + checks)
    binary = tmp_path / 'duplex'
    subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                    '-Wno-unused-parameter', str(path), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
