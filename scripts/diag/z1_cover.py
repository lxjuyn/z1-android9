"""Build a Z1 desktop trial using the 17:44 boot and stock animation ZIP."""
import argparse
import gzip
import hashlib
import io
from pathlib import Path
import struct
import subprocess
import zipfile
import zlib

from z1_reset_trials import change_end
from z1_prepare_recovery_boot import (contents, cpio, encode, make_image,
                                      replace_once, require, split_boot)

HERE = Path(__file__).resolve().parent
BASE = '8bc5b818884a91b1f7549e1a35846ee5aecbfba37de5fb7a92f9342c304d8717'
MOVIE = '7f4daea7f6ec7100e5505cd4bee7230f3f229664ac8c6de1d1beb9011fe42f56'


def offset(data, item):
    start = item.header_offset
    names, extra = struct.unpack_from('<HH', data, start + 26)
    return start + 30 + names + extra


def template(raw, dest):
    require(hashlib.sha256(raw).hexdigest() == MOVIE, 'wrong animation')
    source = zipfile.ZipFile(io.BytesIO(raw))
    desc = replace_once(source.read('desc.txt').decode(), 'c 0 0 part1\n',
                        'c 0 0 part1\nc 10 0 part5\n')
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        for item in source.infolist():
            name = item.filename
            if name.endswith('/'):
                continue
            data = source.read(name)
            z.writestr(zipfile.ZipInfo(name), desc.encode() if name == 'desc.txt' else data)
            if name.startswith('part1/'):
                z.writestr(zipfile.ZipInfo('part5/' + name[6:]), data)
    full = out.getvalue()
    buf = bytearray(full)
    runs = []
    with zipfile.ZipFile(out) as z:
        require(z.testzip() is None and desc.startswith('240 80 60\n'), 'bad movie')
        require(sum(n.startswith('part5/') for n in z.namelist()) == 120, 'frame count')
        for item in z.infolist():
            if item.filename == 'desc.txt':
                continue
            old = source.getinfo(item.filename.replace('part5/', 'part1/'))
            a, b, n = offset(full, item), offset(raw, old), item.file_size
            require(len(raw[b:b+n]) == n and full[a:a+n] == raw[b:b+n], 'frame mismatch')
            runs.append('{%d,%d,%d}' % (a, b, n))
            buf[a:a+n] = bytes(n)
    header = f'''#define INPUT_SIZE {len(raw)}
#define INPUT_CRC {zlib.crc32(raw)}u
#define OUTPUT_CRC {zlib.crc32(full)}u
static const unsigned spans[][3] = {{ {','.join(runs)} }};
static unsigned char movie[] = {{ {','.join(map(str, buf))} }};
'''
    (dest/'movie.h').write_text(header)
    return full


def inject(root, binary):
    body, records = cpio(root)
    old = contents(body, records)
    rc = replace_once(old['init.z1.rc'].decode(), '    start z1_load_guard\n',
                      '''    start z1_load_guard
    start z1_ntc_sample
    # No mount changes. Only publish a complete, validated file.
    exec u:r:init:s0 root root -- /system/bin/sh -c "/z1cover /system/media/bootanimation.zip /dev/z1cover.tmp && mv /dev/z1cover.tmp /dev/z1cover.zip && echo '[z1cover] +1200 frames' > /dev/kmsg"
''')
    rc += '''
service z1_ntc_sample /system/bin/sh /z1_ntc_sample.sh
    disabled
    oneshot
    user root
    group root
    seclabel u:r:init:s0

on property:service.bootanim.exit=1
    write /dev/kmsg "[z1cover] exit requested"

on property:init.svc.bootanim=stopped
    write /dev/kmsg "[z1cover] animation stopped"
    rm /dev/z1cover.zip
'''
    extra = {'z1cover': (0o100755, binary),
             'z1_ntc_sample.sh': (0o100755, (HERE/'z1_ntc_sample.sh').read_bytes()),
             'oem/media': (0o40755, b''),
             'oem/media/bootanimation.zip': (0o120777, b'/dev/z1cover.zip')}
    require('oem' in old and not extra.keys() & old.keys(), 'layout changed')
    ino = max(r['fields'][0] for r in records)
    parts = []
    for r in records:
        name = r['name']
        if name == 'TRAILER!!!':
            for path, (mode, data) in extra.items():
                ino += 1
                n = path.encode() + b'\0'
                fields = [ino, mode, 0, 0, 2 if mode == 0o40755 else 1,
                          0, 0, 0, 0, 0, 0, len(n), 0]
                head = b'070701' + b''.join(b'%08x' % x for x in fields) + n
                parts.append(encode(head + bytes(-len(head) % 4), data))
        parts.append(encode(body[r['pos']:r['hdr_end']], rc.encode())
                     if name == 'init.z1.rc' else body[r['pos']:r['file_end']])
    parts.append(body[records[-1]['file_end']:])
    gz = gzip.compress(b''.join(parts), compresslevel=9, mtime=0)
    new = root[:4] + struct.pack('<I', len(gz)) + root[8:512] + gz
    b, rr = cpio(new)
    require(contents(b, rr) == {**old, 'init.z1.rc': rc.encode(),
                                **{p: v for p, (_, v) in extra.items()}}, 'bad archive')
    for r in rr:
        if r['name'] in extra:
            require(r['fields'][1] == extra[r['name']][0], 'mode')
    return new


def build(base, movie, cc, dest):
    raw = base.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == BASE, 'wrong desktop image')
    dest.mkdir(exist_ok=False)
    expected = template(movie.read_bytes(), dest)
    (dest/'expected.zip').write_bytes(expected)
    exe = dest/'z1cover'
    subprocess.run([str(cc), '-Os', '-Wall', '-Werror', '-I', str(dest),
                    str(HERE/'z1_cover.c'), '-lz', '-s', '-o', str(exe)], check=True)
    hdr, kh, kernel, dt, root = split_boot(raw)
    new = inject(root, exe.read_bytes())
    dtb, end = change_end(dt, root, new)
    image = make_image(hdr, kh, kernel, dtb, new)
    require(len(image) <= 6*1024*1024, 'boot too large')
    path = dest/'boot.img'
    path.write_bytes(image)
    require(split_boot(path.read_bytes())[2:] == (kernel, dtb, new), 'readback')
    digest = hashlib.sha256(image).hexdigest()
    (dest/'SHA256SUMS').write_text(f'{digest}  boot.img\n')
    print(path, len(image), digest, hex(end))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ('base', 'movie', 'cc', 'dest'):
        cli.add_argument(key, type=Path)
    build(**vars(cli.parse_args()))
