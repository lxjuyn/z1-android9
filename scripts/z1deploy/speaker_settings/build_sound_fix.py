#!/usr/bin/env python3
"""Build the R7 sound-page fix and a small Z1PT UART deployment patch.

Usage: build_sound_fix.py BASE_APK OUTPUT_DIR [--tools ARCHIVE_DIRECTORY]
Uses the already archived AOSP platform test signing key; never copies keys.
"""
import argparse
import copy
import gzip
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import zipfile

from fix_audio_switch import repair


def sha(data):
    return hashlib.sha256(data).hexdigest()


def delta(old, new):
    """COPY/DATA records understood by z1_b32's patch command."""
    anchors = {}
    for i in range(0, len(old) - 31, 4096):
        anchors.setdefault(old[i:i + 32], i)
    patch = bytearray(b'Z1PT')
    cursor = literal = 0
    while cursor + 32 <= len(new):
        offset = anchors.get(new[cursor:cursor + 32])
        if offset is None:
            cursor += 1
            continue
        if literal < cursor:
            chunk = new[literal:cursor]
            patch += b'\x02' + struct.pack('<I', len(chunk)) + chunk
        length = 32
        limit = min(len(old) - offset, len(new) - cursor)
        while length + 4096 <= limit and old[offset + length:offset + length + 4096] == new[cursor + length:cursor + length + 4096]:
            length += 4096
        while length < limit and old[offset + length] == new[cursor + length]:
            length += 1
        patch += b'\x01' + struct.pack('<II', offset, length)
        cursor += length
        literal = cursor
    if literal < len(new):
        chunk = new[literal:]
        patch += b'\x02' + struct.pack('<I', len(chunk)) + chunk
    patch += b'\0'
    return bytes(patch)


def apply(old, patch):
    if patch[:4] != b'Z1PT':
        raise ValueError('bad patch magic')
    output = bytearray()
    pos = 4
    while patch[pos]:
        op = patch[pos]
        pos += 1
        if op == 1:
            offset, size = struct.unpack_from('<II', patch, pos)
            pos += 8
            output += old[offset:offset + size]
        elif op == 2:
            size = struct.unpack_from('<I', patch, pos)[0]
            pos += 4
            output += patch[pos:pos + size]
            pos += size
        else:
            raise ValueError('unknown patch op')
    return bytes(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--tools', type=Path, default=Path('/media/lxj/1e749c56-0693-6644-a595-1b45353bc925/z1-archive'))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    base = args.base.read_bytes()
    with zipfile.ZipFile(args.base) as source:
        old_dex = source.read('classes.dex')
        new_dex, branches = repair(old_dex)
        (args.output / 'classes.fixed.dex').write_bytes(new_dex)
        with zipfile.ZipFile(args.output / 'unsigned.apk', 'w') as dest:
            for info in source.infolist():
                if info.filename == 'classes.dex':
                    # Keep DEX uncompressed so UART patching can COPY the old
                    # extracted DEX instead of retransmitting a deflate stream.
                    info = copy.copy(info)
                    info.compress_type = zipfile.ZIP_STORED
                    dest.writestr(info, new_dex)
                else:
                    dest.writestr(info, source.read(info))
    tools = args.tools
    root = tools / 'r7-speaker-ui.s0sI7K'
    zipalign = root / 'tools/usr/lib/android-sdk/build-tools/debian/zipalign'
    env = dict(os.environ)
    env['LD_LIBRARY_PATH'] = ':'.join(str(root / p) for p in (
        'tools/usr/lib', 'tools/usr/lib/x86_64-linux-gnu/android',
        'tools/usr/lib/android-sdk/build-tools/debian'))
    subprocess.run([str(zipalign), '-f', '4', str(args.output / 'unsigned.apk'), str(args.output / 'aligned.apk')], env=env, check=True)
    java = tools / 'settings-fix-jre/usr/lib/jvm/java-17-openjdk-amd64/bin/java'
    sign = [str(java), '-jar', str(tools / 'settings-fix-apksigner/usr/share/java/apksigner.jar')]
    apk = args.output / 'Settings.soundfix.apk'
    subprocess.run(sign + ['sign', '--key', str(root / 'platform.pk8'), '--cert', str(root / 'platform.x509.pem'),
                          '--min-sdk-version', '28', '--v1-signing-enabled', 'false', '--v2-signing-enabled', 'false',
                          '--v3-signing-enabled', 'true', '--v4-signing-enabled', 'false', '--out', str(apk), str(args.output / 'aligned.apk')], check=True)
    verification = subprocess.check_output(sign + ['verify', '--verbose', '--print-certs', str(apk)], text=True)
    if 'c8a2e9bccf597c2fb6dc66bee293fc13f2fc47ec77bc6b2b0d52c11f51192ab8' not in verification:
        raise ValueError('unexpected signing certificate')
    (args.output / 'verification.txt').write_text(verification)
    subprocess.run([str(zipalign), '-c', '4', str(apk)], env=env, check=True)
    new = apk.read_bytes()
    # Device: unzip -p BASE_APK classes.dex > old.dex; cat BASE_APK old.dex > basis
    # Then run the existing z1_b32 patch command against basis. Both base hashes
    # below must be verified before applying; verify output hash before install.
    basis = base + old_dex
    patch = delta(basis, new)
    if apply(basis, patch) != new:
        raise ValueError('delta did not reproduce signed APK')
    (args.output / 'Settings.soundfix.z1pt').write_bytes(patch)
    (args.output / 'Settings.soundfix.z1pt.gz').write_bytes(gzip.compress(patch, mtime=0))
    manifest = dict(base=str(args.base.resolve()), base_sha256=sha(base), apk_sha256=sha(new), apk_bytes=len(new),
                    old_dex_sha256=sha(old_dex), new_dex_sha256=sha(new_dex), branches=branches,
                    patch_basis='concatenate base APK bytes, then its extracted classes.dex bytes',
                    patch_basis_sha256=sha(basis), patch_basis_bytes=len(basis),
                    patch_sha256=sha(patch), patch_bytes=len(patch), compressed_patch_bytes=(args.output / 'Settings.soundfix.z1pt.gz').stat().st_size,
                    validation='APK v3 signature, expected certificate, zipalign, byte-identical delta roundtrip; board verification pending')
    (args.output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(json.dumps(manifest, indent=2))


if __name__ == '__main__':
    main()
