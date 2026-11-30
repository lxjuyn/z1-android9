# R7 Settings sound-page repair, 2026-11-30

## Evidence and cause

`mainline_recon/z1_boot_mainline_20261130_143730.log:12044` and `:12078`
record ART rejecting `AudioSwitchPreferenceController.findActiveDevice(int)`:
register `v4` has type `Conflict` where an integer is required. This prevents
`MediaOutputPreferenceController` and the sound page from loading at all.

The 2026-11-29 null guards jump from a missing A2DP/Headset profile to the next
route check. At that point `p1` (`v4`) already contains a profile reference, but
the hearing-aid route check still expects the original integer stream ID.
Assembly and APK signature verification do not detect this invalid type join.

This is separate from the speaker preference constructor register alias fixed
earlier on 2026-11-30. The installed `Settings.serial.apk` already contains that
constructor fix, but still contains the two bad profile branches.

The repair sends either missing selected profile directly to the existing
`return-object v0` (null). It changes only two branch displacements and the DEX
SHA-1/Adler-32 fields. Other Bluetooth null guards and speaker gain controls stay
in place. The source patch has the same two branch-target corrections.

## Reproduction and validation

```sh
python3 z1a9_gpt/scripts/z1deploy/speaker_settings/build_sound_fix.py \
  bridge_backups/products/products_ui_registerfix_20261130_135446/Settings.serial.apk \
  out/settings_sound_fix_20261130/reproduced
python3 -m unittest discover \
  -s z1a9_gpt/scripts/z1deploy/speaker_settings -p test_audio_switch_fix.py -v
python3 -m unittest discover -s z1a9_gpt/tests -p test_z1_speaker_smali.py -v
```

Two builds produced byte-identical signed APKs and patches. Four regression
tests use the archived shipped DEX and exercise the null branches, minimal edit,
hashes, repeated-patch rejection and shifted COPY/DATA patch reconstruction.
The existing constructor-register test also passes. The APK passes v3 signature,
expected platform certificate and zip alignment checks. These are host checks;
opening the sound page and toggling the gain on the board remain required.

| Artifact | Value |
|---|---|
| Base APK SHA-256 | `a9f8d0c286bf0ca40928ff4c42adeed238099da71aaa3b3cc6898b5035f3bda4` |
| Extracted old DEX SHA-256 | `327634b16d8c8ce94ba2c0c01e5d32a98a65528453959f75f52658194dab2ad0` |
| New APK SHA-256 | `a738dd209e3acbf929d8c4c34c2080c83afac3cc93849baf812b8641dbaf7af3` |
| New APK size | 49,697,541 bytes |
| Z1PT patch size | 6,366 bytes, gzip 3,310 bytes |
| Z1PT patch SHA-256 | `b871988baf4e47b0e952bed933f4778295e81395d4d4fbab47686bd54b3ecab4` |
| Combined basis SHA-256 | `ba9ab7f789db9380cb888ce1318f79bd0f598625891150e41d43cbe8598fa256` |

Build output is `out/settings_sound_fix_20261130/build_stored/`. A separate copy
including source and verification is archived in
`bridge_backups/products/products_settings_sound_fix_20261130_231139/`.

## UART deployment without flashing system

The new APK stores `classes.dex` uncompressed so the existing board-side
`z1_b32 patch` command can copy the extracted old DEX instead of transferring a
new compressed stream. Only the 6,366-byte patch needs UART transfer.

First verify the installed APK has the base hash above and preserve an original
copy with its metadata. On the board, extract its `classes.dex` using `unzip -p`
and verify the old DEX hash. Concatenate the original APK and extracted old DEX,
in that order, into a temporary basis file (52,279,560 bytes), verify its combined
hash, and use it as the first file argument to `z1_b32 patch`.

Verify the rebuilt APK has the new APK hash before installing. Preserve root
ownership, mode 0644 and the original SELinux label. Restart Settings and test
`android.settings.SOUND_SETTINGS`; collect crash log and foreground activity.
The main debugging session owns all serial access, installation and board tests.

Do not apply this patch directly against the APK alone: its COPY offsets expect
the concatenated basis. The existing native patcher does not enforce hashes;
the caller must enforce the base, DEX, combined-basis and resulting APK checks.
