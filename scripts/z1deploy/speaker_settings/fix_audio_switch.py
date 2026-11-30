#!/usr/bin/env python3
"""Repair R7's two profile-null branches without reassembling its whole DEX.

The original guard rejoined a path that still treated p1 as an integer stream,
although the profile lookup had replaced p1 with a reference. ART rejects the
entire controller class before SoundSettings can open. A missing selected
profile must return no active Bluetooth device instead.

This modifies only the two signed 16-bit branch displacements and DEX hashes.
The APK still needs zip alignment and signing after replacing classes.dex.
"""
import argparse
import hashlib
from pathlib import Path
import struct
import zlib


def uleb(data, offset):
    value = shift = 0
    while True:
        byte = data[offset]
        offset += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, offset
        shift += 7


def method_code(data):
    """Find AudioSwitchPreferenceController.findActiveDevice(I) by DEX tables."""
    u32 = lambda off: struct.unpack_from('<I', data, off)[0]
    strings = []
    for i in range(u32(56)):
        off = u32(u32(60) + i * 4)
        _, off = uleb(data, off)
        # Only ASCII descriptors/names are compared; unrelated MUTF-8 strings
        # may contain encoded NULs or surrogate pairs.
        strings.append(data[off:data.index(0, off)].decode('utf-8', errors='replace'))
    types = [strings[u32(u32(68) + i * 4)] for i in range(u32(64))]
    class_name = 'Lcom/android/settings/sound/AudioSwitchPreferenceController;'
    wanted = []
    for i in range(u32(88)):
        cls, proto, name = struct.unpack_from('<HHI', data, u32(92) + i * 8)
        if types[cls] == class_name and strings[name] == 'findActiveDevice':
            _, ret, params = struct.unpack_from('<III', data, u32(76) + proto * 12)
            if types[ret] == 'Landroid/bluetooth/BluetoothDevice;' and params and u32(params) == 1:
                if types[struct.unpack_from('<H', data, params + 4)[0]] == 'I':
                    wanted.append(i)
    if len(wanted) != 1:
        raise ValueError('expected one findActiveDevice(I) method')
    for i in range(u32(96)):
        base = u32(100) + i * 32
        if types[u32(base)] != class_name:
            continue
        pos = u32(base + 24)
        counts = []
        for _ in range(4):
            count, pos = uleb(data, pos)
            counts.append(count)
        for _ in range(sum(counts[:2])):
            _, pos = uleb(data, pos)
            _, pos = uleb(data, pos)
        for count in counts[2:]:
            index = 0
            for _ in range(count):
                delta, pos = uleb(data, pos)
                index += delta
                _, pos = uleb(data, pos)
                code, pos = uleb(data, pos)
                if index == wanted[0]:
                    return code
    raise ValueError('method has no code item')


def repair(data):
    result = bytearray(data)
    code = method_code(data)
    registers, ins, outs, tries, debug, size = struct.unpack_from('<HHHHII', data, code)
    if (registers, ins, size) != (5, 2, 106):
        raise ValueError(f'unrecognized R7 code item: registers={registers}, ins={ins}, size={size}')
    start = code + 16
    words = struct.unpack_from(f'<{size}H', data, start)
    if words[-1] != 0x0011:  # return-object v0 (the null initialized at entry)
        raise ValueError('expected final return-object v0')
    # if-eqz p1 == if-eqz v4 in this five-register/two-parameter method.
    # Only the A2DP/Headset guards jump to the fallthrough at 0x21/0x37.
    changed = []
    for pc, word in enumerate(words[:-1]):
        if word == 0x0438:
            target = pc + struct.unpack('<h', struct.pack('<H', words[pc + 1]))[0]
            if target in (0x21, 0x37):
                struct.pack_into('<h', result, start + 2 * (pc + 1), size - 1 - pc)
                changed.append((pc, target, size - 1))
    if len(changed) != 2:
        raise ValueError(f'expected two unsafe null branches; found {changed}')
    result[12:32] = hashlib.sha1(result[32:]).digest()
    struct.pack_into('<I', result, 8, zlib.adler32(result[12:]) & 0xffffffff)
    return bytes(result), changed


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    output, changes = repair(args.input.read_bytes())
    args.output.write_bytes(output)
    print('branches', changes)
    print('sha256', hashlib.sha256(output).hexdigest())
