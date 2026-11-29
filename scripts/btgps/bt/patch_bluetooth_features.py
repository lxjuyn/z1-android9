#!/usr/bin/env python3
"""Backport feature-page validation into the exact cold-WMT Pie ELF, offline.

Does not edit an image. Requires the pinned d49256ef library and NDK r26d.
The existing optional BLE offload skip stays in place. No hard page cap remains.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile

BASE_SHA256 = 'd49256ef3a4cd9e30a2e70d53ef2a2560c21c5d031830ae927cfdec00c6dc81f'
TARGET_SHA256 = '9f77a003e3a3e2910012e78ac9e1b568991f148fb74913e01ab384c50d129f80'
VA_BIAS = 0x7000
ROOT = Path(__file__).resolve().parents[3]
SOURCES = ROOT / 'bluetooth/stack_compat'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def sections(data):
    if data[:7] != b'\x7fELF\x01\x01\x01' or struct.unpack_from('<H', data, 18)[0] != 40:
        raise ValueError('expected ARM ELF32 little endian')
    shoff = struct.unpack_from('<I', data, 32)[0]
    size, count, names_index = struct.unpack_from('<HHH', data, 46)
    headers = [struct.unpack_from('<10I', data, shoff+i*size) for i in range(count)]
    names = headers[names_index]
    strings = data[names[4]:names[4]+names[5]]
    return {strings[h[0]:].split(b'\0', 1)[0].decode(): h for h in headers}


def build(source: Path, output: Path, ndk: Path):
    data = source.read_bytes()
    if digest(data) != BASE_SHA256:
        raise ValueError('unexpected base SHA256: ' + digest(data))
    if output.exists():
        raise FileExistsError(output)
    bindir = ndk / 'toolchains/llvm/prebuilt/linux-x86_64/bin'
    with tempfile.TemporaryDirectory(prefix='z1-feature-') as wd:
        wd = Path(wd)
        common = [str(bindir/'clang'), '--target=armv7a-linux-androideabi28']
        subprocess.run(common + ['-mthumb', '-Oz', '-fno-stack-protector',
            '-fno-unwind-tables', '-fno-asynchronous-unwind-tables', '-ffreestanding',
            '-fno-builtin', '-Wall', '-Wextra', '-Werror', '-c',
            str(SOURCES/'feature_parser.c'), '-o', str(wd/'parser.o')], check=True)
        subprocess.run(common + ['-c', str(SOURCES/'feature_helpers.S'),
            '-o', str(wd/'helpers.o')], check=True)
        subprocess.run([str(bindir/'ld.lld'), '-T', str(SOURCES/'feature_layout.ld'),
            str(wd/'parser.o'), str(wd/'helpers.o'), '-o', str(wd/'patch.elf')], check=True)
        elf = (wd/'patch.elf').read_bytes()
    patch_sections = sections(elf)
    result = bytearray(data)
    changes = []
    def put(va, content, label):
        off = va - VA_BIAS
        old = data[off:off+len(content)]
        result[off:off+len(content)] = content
        changes.append(dict(label=label, va=hex(va), offset=hex(off),
            bytes=len(content), before_sha256=digest(old), after_sha256=digest(content)))
    # Remove obsolete CHECK code/literals only within verified function bounds.
    put(0x90f36, bytes.fromhex('00bf') * (0x22//2), 'clear old page-zero CHECK block')
    put(0x1125c8, bytes.fromhex('00bf') * (0xf0//2), 'replace old parser and literals')
    for name in ['.first', '.call_later', '.parser', '.release', '.later']:
        h = patch_sections[name]
        put(h[3], elf[h[4]:h[4]+h[5]], name)
    # Old EHABI describes a different stack frame. Mark just this function's
    # range cantunwind, rather than leave a misleading unwinder program.
    h = sections(data)['.ARM.exidx']
    found = False
    for off in range(h[4], h[4]+h[5], 8):
        word, unwind = struct.unpack_from('<II', data, off)
        displacement = word & 0x7fffffff
        if displacement & 0x40000000:
            displacement -= 0x80000000
        if h[3] + off - h[4] + displacement == 0x1125c8:
            if unwind != 0x8026adb0:
                raise ValueError('unexpected original parser unwind')
            struct.pack_into('<I', result, off+4, 1)
            changes.append(dict(label='parser EHABI cantunwind', offset=hex(off+4), bytes=4))
            found = True
    if not found:
        raise ValueError('parser unwind range missing')
    if digest(result) != TARGET_SHA256:
        raise ValueError('candidate digest differs; review compiler and generated instructions')
    assert len(result) == len(data)
    assert result[:52] == data[:52]
    # No ELF dependency, dynamic symbol, segment or relocation edits.
    for name in ['.rel.dyn', '.rel.plt', '.dynamic', '.dynsym', '.dynstr']:
        h = sections(data)[name]
        assert result[h[4]:h[4]+h[5]] == data[h[4]:h[4]+h[5]]
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as f:
        f.write(result)
    meta = dict(status='HOST_CANDIDATE_NOT_DEVICE_TESTED', base_sha256=BASE_SHA256,
        result_sha256=digest(result), changes=changes,
        source_sha256={p.name:digest(p.read_bytes()) for p in sorted(SOURCES.glob('feature_*'))},
        note='Original build-id retained; identify this candidate by SHA256, not build-id.')
    output.with_suffix(output.suffix+'.json').write_text(json.dumps(meta, indent=2)+'\n')
    output.with_suffix(output.suffix+'.patch.elf').write_bytes(elf)
    return meta


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('source', type=Path)
    ap.add_argument('output', type=Path)
    ap.add_argument('--ndk', type=Path, default=ROOT.parent/'android-ndk-r26d')
    args = ap.parse_args()
    print(json.dumps(build(args.source, args.output, args.ndk), indent=2))


if __name__ == '__main__':
    main()
