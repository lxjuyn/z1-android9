# Z1 speaker loudness repair — 2026-11-29

Status: implemented, ARM builds and offline regressions passed; no flash or
acoustic/thermal acceptance performed. No commits were made. Existing unrelated
working-tree changes, including the MMC driver change, were retained.

## Verified gain chain

The board uses DAC -> HP Driver -> GPIO140 external amplifier. The internal
class-D `SPK_CON9` control is not the Z1 speaker loudness control.

Local Stock and LOS14/A7 ARM disassembly confirms:

| Evidence | Stock | A7 |
| --- | --- | --- |
| `ApplyAudioGain` | `0x75e94` | `0x7696c` |
| `ApplyExtAmpHeadPhoneGain` | `0x76118` | `0x76bf0` |
| `SetHeadPhoneGain` | `0x608bc` | `0x60860` |
| `MapDigitalHwGain` | `0x76d1c` | `0x777f4` |
| `audio_ver1_custom_default` VA | `0xa144` | `0xae20` |
| `ver1[552]` | 129 | 148 |
| Initial ADDA DL digital gain | `0xf000` | `0xf000` |

Inputs: `/tmp/z1_aud_cmp/stock_libaudio.so`, `stock_cust.so`,
`los14/system/lib/libaudio.primary.default.so`, `libaudiocustparam.so`.
Full disassembly, dynamic symbols and input SHA256s are archived in
`bridge_backups/products/products_audio_loudness_evidence_20261129_174304/`.

Stock initialization at `0x76fd8` loads the custom table byte and derives
integer attenuation `(152 - min(value, 152)) / 4`: Stock gives 5, A7 gives 1.
The full-volume external-amplifier branch calls `ApplyExtAmpHeadPhoneGain`;
`SetHeadPhoneGain` maps attenuation to `7 - clamp(att / 2, 0, 7)`.
The two channels occupy `AUDTOP_CON5` (`0x070a`) bits [14:12] and [10:8].
Thus Stock default gives `0x5500` (-4 dB relative to maximum), A7 gives
`0x7700` (maximum, 0 dB). `0x2200` is -10 dB. Register low bits `0x0014`
are preserved throughout gain changes.

Stock instructions `0x6388c–0x6389c` and A7 `0x63830–0x63840` initialize
`AFE_ADDA_DL_SRC2_CON1` (`0x010c`) to `0xf0000000`; the gain is [31:16].
`MapDigitalHwGain` instead computes `(252 - min(value, 252)) >> 2` and is
not that fixed ADDA gain. The mainline linear mixer range already spans
0..65535, with `DECLARE_TLV_DB_LINEAR(..., TLV_DB_GAIN_MUTE, 0)`.
Its default `0x203b` is about -18 dB; HAL must override it during speaker
playback. The AFE implementation already shadows/reapplies the chosen gain
in prepare, so no AFE source change was necessary.

These are binary defaults, not a claim that factory per-device NVRAM can
never override them. Stock `SetAmpGain` at `0x60838` writes class-D
`SPK_CON9` mask/value `0x0f00` (+17 dB); raising that unused amplifier would
not repair this external-amplifier path.

## Implemented profiles

| Profile | PCM | Playback Volume | Gain Switch | Boost Switch | AUDTOP_CON5 active target |
| --- | --- | --- | --- | --- | --- |
| Normal, property absent or 0 | Original samples | `0xffff` | 1 | 0 | `0x5514` |
| High, property exactly 1 | Up to 1.25x, peak limited | `0xffff` | 1 | 1 | `0x7714` |
| Wired or mixed speaker/wired route | Original samples | Saved pre-playback value | 0 | 0 | Headset baseline `0x2214` |

Normal removes the old unconditional `/2` (-6.02 dB) cut. Digital `0xffff`
is approximately +0.56 dB relative to the verified Stock `0xf000` baseline.
High adds 4 dB analog above Normal. Its additional digital gain is up to
1.94 dB, reduced uniformly for the entire PCM block and both channels when
positive/negative peaks would exceed INT16_MAX/INT16_MIN. Full-scale blocks
therefore keep unity digital gain and still receive the 4 dB analog increase.
The implementation computes peak limits with 64-bit intermediates and clamps
the final samples; it never changes the caller's PCM buffer. This is a simple
block peak limiter; gain can vary between blocks and it is not a studio-grade
lookahead compressor or a promise of distortion-free speaker mechanics.

The persisted property is read once per write under the stream mutex and used
for both mixer profile and PCM processing. Active mode changes need no restart
or vendor callback. High writes additionally recheck Headphone Switch so an
ACCDET pin transition before Android's routing callback bypasses digital boost.
There remains an unavoidable check-to-write interval; physical jack changes
and Android routing require board validation, while the codec independently
gates analog gain on the headphone pin.

The HAL snapshots Playback Volume, Gain Switch, Boost Switch and Headphone
Switch before changing anything, including wired-first playback. It clears
boost before transitions, selects the exclusive speaker/headphone pin state,
and preserves the snapshot across route changes. Standby/write failure restores
the snapshot. Failed restoration is retained and retried before later writes;
failed mixer updates do not consume PCM. Persistent hardware I/O failure on
final stream close is logged, not represented as successful restoration.

## Kernel and startup changes

`mt6323.c` retains the legacy Gain Switch and adds Boost Switch only on
`jbo,z1`. Boost alone cannot enable speaker gain. Active HP-driver startup and
headphone endpoint DAPM events re-evaluate the shared PGA; connected headphone
pins force headset baseline even if an older mixer client leaves boost enabled.

Removed writes to nonexistent MT6323 ZCD_CON1/ZCD_CON2 and the corresponding
nonfunctional Lineout Volume control. Headphone Volume now addresses actual
AUDTOP_CON5 stereo fields, 0..7 = -14..0 dB in 2 dB steps. SPK_CON9 remains
at conservative `0x0400` (+6 dB) for the independent internal class-D path.
The r8 startup mixer script now uses Headphone Volume 2 instead of invalid 18.

The old startup script enables both endpoints; HAL now explicitly sets
Headphone Switch=0 for speaker playback, essential for the codec protection
to permit Stock/High gain. Kernel, HAL and startup mixer script form a matched
update; an old codec without Boost Switch is refused by this HAL.

## Vendor XML artifacts

Deploy the three XMLs from `scripts/r5g_audio/` together to the active vendor
configuration directory, alongside the matching HAL/module update:

- `audio_policy_configuration.xml`: byte-identical to supplied backup;
  retains `speaker_drc_enabled="false"`. Enabling DRC without a compressor
  implementation does not establish a loudness fix.
- `default_volume_tables.xml`: preserves the existing global system curve;
  adds a speaker-specific curve shifted +6 dB, ending at `100,0`.
- `audio_policy_volumes.xml`: changes exactly speaker SYSTEM,
  ENFORCED_AUDIBLE and DTMF to that new curve. This file was recovered read-only
  from `out/r7_bt_nvram_gate_20261121_r3/system.img`, because the supplied
  backup/repository lacked the included mapping file.

Music, ring, alarm, notification, accessibility and TTS speaker curves already
reach 0 dB; they gain from the backend repair, not an extra XML boost. Wired
and earpiece curves remain unchanged. The original global `100,-600` explains
6 dB of UI/DTMF headroom loss only, not quiet media/ringtones/alarms.

## Build, regression and artifacts

- Required ARM object build passed:
  `make -C fork_linux ARCH=arm CROSS_COMPILE=arm-linux-gnueabihf- sound/soc/codecs/mt6323.o sound/soc/mediatek/mt6572/mt6572-afe-pcm.o`.
- Codec module built using `KBUILD_MODPOST_WARN=1` due to the tree's incomplete
  Module.symvers; missing sound-core symbol warnings are not a clean full-tree
  modpost verification. Vermagic: `7.0.0-rc7-z1+ SMP mod_unload ARMv7 p2v8`.
- `bash scripts/r5g_audio/build_r5g.sh` builds the softfp Android HAL with
  `-Werror` and `--no-undefined`, and archives HAL/object/source/XMLs plus
  readelf and SHA256 manifests into a fresh products directory.
- Host ARM32 tests under qemu cover live profiles, all 65,536 PCM16 values,
  near-rail stereo, immutable input, wired-first playback, malformed buffers,
  four-control snapshots, missing controls, failures and restoration retries.
- Audio pytest suite includes compiled production codec-callback tests,
  headphone handover and XML headroom/isolation checks.
- Both repository `git diff --check` commands passed.

Final test counts, paths and hashes are recorded below after final verification.

## Board acceptance still required

Install the matched codec module, HAL, startup mixer script and XML triple in
the paths actually loaded by the current image; this work does not alter any
boot/system image. Check runtime hashes before comparing sound. During active
playback verify `Playback Volume=65535`, Normal `AUDTOP_CON5=0x5514`, High
`0x7714`, and wired `0x2214`; toggle the persisted property in both directions
without reopening the stream. Confirm jack insertion/removal and standby
restore the four mixer states, with no speaker gain on the wired path.

Compare identical audio content and slider settings against Stock. Analog
maximum matches the verified A7 register setting, but external amplifier
clipping, speaker excursion, SPL and thermal safety cannot be established by
offline integer tests. Do not label acoustic parity or maximum-volume physical
safety as measured until that comparison is performed.

## Final verification record

- ARM/qemu HAL suite: **18/18 passed**, including policy capability checks.
  Log: `bridge_backups/products/products_audio_hal_20261129_174351_354lak/run.log`.
- Requested audio pytest glob: **18 passed**.
  Log: `bridge_backups/products/products_audio_loudness_evidence_20261129_174304/audio_pytest_final.log`.
  System Python lacked pytest; used the existing pytest/pluggy/iniconfig/
  packaging/pygments packages in `/home/lxj/.cache/uv/archive-v0/` via PYTHONPATH.
- Final HAL/XML archive:
  `bridge_backups/products/products_audio_loudness_20261129_174351_eaEhXO/`.
- Final codec/AFE products:
  `bridge_backups/products/products_audio_gain_kernel_final_20261129_174322/`.

| Final artifact | SHA256 |
| --- | --- |
| `scripts/r5g_audio/libaudio.primary.z1.so` (13,628 bytes) | `3fc2d96e91d57ff6ddeef7374700f16f4e74de926c85249bb96620a0f7c7c435` |
| `fork_linux/sound/soc/codecs/mt6323.o` | `0a364b35d21a09582ad1788aa5ebb525483a3f86b8ab971fc65e40897e112c6c` |
| `fork_linux/sound/soc/codecs/snd-soc-mt6323.ko` | `2741f5735d69d85a499399f392b715ce952c0d1ea610bdb2ccb00f8f66766ac3` |
| `fork_linux/sound/soc/mediatek/mt6572/mt6572-afe-pcm.o` | `d9d45b6650be171c1972554aebbc00f499f3d100d7a4d07b8e7752049b0251e5` |

Original codec/HAL/AFE backups in `bridge_backups/pre_fix_20261129_173530/`
were not overwritten. Additional pre-edit backups were created under
`pre_loudness_hal_20261129_174021/`,
`pre_audio_hal_tests_20261129_174047_317119/`,
`pre_audio_gain_extra_kernel_20261129_174146/`, and
`audio_policy_sources_20261129_174020_bbtxs09b/` inside `bridge_backups/`.
