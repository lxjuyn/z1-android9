#!/usr/bin/env python3
"""Build only from the archived 14:34 Android 9 Z1 boot and matching system."""
from pathlib import Path
import argparse
import gzip
import hashlib
import struct
import subprocess

from z1_reset_trials import change_end
from z1_prepare_recovery_boot import (contents, cpio, encode, make_image,
                                      replace_once, require, split_boot)

HERE = Path(__file__).resolve().parent
BASE = '2c9b4092d83daab1142b5519073cc7c15d0ca4bf3f367f7ce1afe4aba9b7684d'
SYSTEM = '0438d8229fbe4959482d5d27570106934d9ea03a2f70a2d090f9576feb56bca8'


def modify_rc(src):
    for start, end in (('# Persistent properties are loaded', '# R3e (A8-6):'),
                       ('# Independent diagnostic transport', '# Display takeover after'),
                       ('# Root command daemon for the serial-console operator', None)):
        pos = src.index(start)
        src = src[:pos] + (src[src.index(end, pos):] if end else '')
    src = replace_once(src, 'import /init.z1.network.rc',
                      'import /init.z1.network.rc\nimport /init.z1.usb_debug.rc')
    src = replace_once(src, '    start z1_rootd\n', '')
    src = replace_once(src, '    start z1_logpersist\n', '')
    src = replace_once(src, 'on post-fs-data\n    # Install before', '''on post-fs-data
    start z1_logpersist
    mkdir /dev/z1art 0755 root root
    start z1_art_watch
    # Install before''')
    src = replace_once(src, '    group root system sdcard_rw',
                      '    group root log shell\n    oneshot')
    return src.rstrip() + '''

service z1_art_watch /system/bin/sh /z1_art_watch.sh
    class core
    user root
    group root log readproc
    disabled
    oneshot
    seclabel u:r:init:s0
'''


def inject(root):
    body, records = cpio(root)
    files = contents(body, records)
    prop = replace_once(files['default.prop'].decode(), 'ro.adb.secure=0', 'ro.adb.secure=1')
    prop = replace_once(prop, 'persist.sys.usb.config=none', 'persist.sys.usb.config=adb')
    require('ro.secure=1\n' in prop and 'adb_keys' not in files, 'unexpected ADB defaults')
    stage = replace_once(files['z1stage_boot.sh'].decode(),
                         'for _svc in z1_logcat_relay z1_acm_log z1_logpersist z1_sf_dump',
                         'for _svc in z1_sf_dump')
    edits = {'init.z1.rc': modify_rc(files['init.z1.rc'].decode()).encode(),
             'default.prop': prop.encode(), 'z1stage_boot.sh': stage.encode(),
             'z1_logpersist.sh': (HERE/'z1_userdata_log.sh').read_bytes()}
    extra = {'init.z1.usb_debug.rc': (0o100644, (HERE/'init.z1.usb_debug.rc').read_bytes()),
             'z1_art_watch.sh': (0o100755, (HERE/'z1_art_watch.sh').read_bytes()),
             'oem/media': (0o40755, b''),
             'oem/media/bootanimation.zip': (0o120777, b'/dev/z1art/active.zip')}
    require('oem' in files and not (extra.keys() & files.keys()), 'unexpected hierarchy')
    ino = max(r['fields'][0] for r in records)
    parts = []
    prior = {}
    for r in records:
        name = r['name']
        prior[name] = body[r['pos']:r['file_end']]
        if name == 'TRAILER!!!':
            for path, (mode, data) in extra.items():
                ino += 1
                n = path.encode() + b'\0'
                fields = [ino, mode, 0, 0, 2 if mode == 0o40755 else 1,
                          0, 0, 0, 0, 0, 0, len(n), 0]
                head = b'070701' + b''.join(b'%08x' % x for x in fields) + n
                parts.append(encode(head + bytes(-len(head) % 4), data))
        parts.append(encode(body[r['pos']:r['hdr_end']], edits[name])
                     if name in edits else prior[name])
    parts.append(body[records[-1]['file_end']:])
    gz = gzip.compress(b''.join(parts), compresslevel=9, mtime=0)
    new = root[:4] + struct.pack('<I', len(gz)) + root[8:512] + gz
    b, rr = cpio(new)
    require(contents(b, rr) == {**files, **edits, **{p: v for p, (_, v) in extra.items()}},
            'content mismatch')
    for r in rr:
        name = r['name']
        if name in extra:
            require(r['fields'][1] == extra[name][0], 'bad newc mode')
        elif name not in edits:
            require(prior[name] == b[r['pos']:r['file_end']], 'unrelated record changed')
    return new


def build(base, system, dest):
    raw = base.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == BASE, 'wrong baseline')
    with system.open('rb') as stream:
        require(hashlib.file_digest(stream, 'sha256').hexdigest() == SYSTEM, 'wrong system')
    hdr, kh, z, dt, root = split_boot(raw)
    new = inject(root)
    dtb, end = change_end(dt, root, new)
    image = make_image(hdr, kh, z, dtb, new)
    dest.mkdir(exist_ok=False)
    path = dest/'boot.img'
    path.write_bytes(image)
    check = path.read_bytes()
    require(check == image and split_boot(check)[2:] == (z, dtb, new), 'readback mismatch')
    for k, v in contents(*cpio(new)).items():
        if k in ('z1stage_boot.sh', 'z1_logpersist.sh', 'z1_art_watch.sh'):
            subprocess.run(['sh', '-n'], input=v, check=True)
    digest = hashlib.sha256(check).hexdigest()
    (dest/'SHA256SUMS').write_text(f'{digest}  boot.img\n')
    print(path, len(image), digest, hex(end))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ('base', 'system', 'dest'):
        cli.add_argument(arg, type=Path)
    build(**vars(cli.parse_args()))
