"""Combine the 20s cover, compiler detection and pre-mount ext4 repair on Z1."""
import argparse
import gzip
import hashlib
import io
from pathlib import Path
import struct
import subprocess
import zipfile
import zlib

from PIL import Image
from z1_cover import MOVIE, offset, change_end, cpio, contents, encode, make_image, replace_once, require, split_boot

HERE = Path(__file__).resolve().parent
BASE = '2f8a55153b208eb24c40c43a7a453c99cc0d1ba9280ea60b75a9a9d0bc567337'
OPT = 'd9cb0217a6b484f83fcf1ad3c00bbc4d8a50d819dead7ec0d6c88656833c3ece'


def templates(normal, opt, dest):
    raw = opt + normal
    a = zipfile.ZipFile(io.BytesIO(opt))
    b = zipfile.ZipFile(io.BytesIO(normal))
    require(a.testzip() is None and b.testzip() is None, 'damaged media')
    # The optimizing clip runs at 15 fps. Use every fourth 60 fps frame
    # for the centered normal tail, retaining its duration and aspect.
    frames = sorted(n for n in b.namelist() if n.startswith('part1/') and n.endswith('.png'))[::4]
    require(len(frames) == 30, 'unexpected frame count')
    out = io.BytesIO()
    sources = {}
    with zipfile.ZipFile(out, 'w') as z:
        z.writestr(zipfile.ZipInfo('desc.txt'), '240 320 15\np 1 0 part0\np 0 0 part1\nc 10 0 tail\n')
        for name in a.namelist():
            if name.endswith('.png'):
                z.writestr(zipfile.ZipInfo(name), a.read(name))
                sources[name] = offset(opt, a.getinfo(name))
        for i, name in enumerate(frames):
            dst = f'tail/{i:04d}.png'
            z.writestr(zipfile.ZipInfo(dst), b.read(name))
            sources[dst] = len(opt) + offset(normal, b.getinfo(name))
        z.writestr(zipfile.ZipInfo('tail/trim.txt'), '240x80+0+120\n'*30)
    full = out.getvalue()
    (dest/'expected.zip').write_bytes(full)
    buf = bytearray(full)
    runs = []
    with zipfile.ZipFile(out) as z:
        for name, start in sources.items():
            item = z.getinfo(name)
            pos, n = offset(full, item), item.file_size
            require(full[pos:pos+n] == raw[start:start+n], 'frame mismatch')
            buf[pos:pos+n] = bytes(n)
            runs.append('{%d,%d,%d}' % (pos, start, n))
    (dest/'movie.h').write_text(f'''#define INPUT_SIZE {len(raw)}
#define INPUT_CRC {zlib.crc32(raw)}u
#define OUTPUT_CRC {zlib.crc32(full)}u
static const unsigned spans[][3] = {{ {','.join(runs)} }};
static unsigned char movie[] = {{ {','.join(map(str, buf))} }};
''')
    im = Image.open(io.BytesIO(a.read('part1/00000.png')))
    require(im.size == (240, 320) and im.mode == 'RGB', 'unexpected panel')
    pixels = b''.join(struct.pack('<H', (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3))
                      for r,g,b in im.getdata())
    (dest/'frame.h').write_text('static const unsigned char frame[] = {' +
                                ','.join(map(str, pixels)) + '};\n')


def startup(old):
    rc = replace_once(old['init.z1.rc'].decode(), '    mount_all /fstab.z1\n',
                      '    mount_all /fstab.z1.start\n    wait /dev/block/mmcblk0p6 20\n')
    start = rc.index('    # No mount changes.')
    end = rc.index('\n', rc.index('    exec ', start))
    rc = rc[:start] + '''    exec u:r:init:s0 root root -- /system/bin/sh /z1_prepare_movies.sh
    start z1_art_select''' + rc[end:]
    rc = replace_once(rc, 'on property:init.svc.bootanim=stopped\n',
                      'on property:init.svc.bootanim=stopped && property:sys.boot_completed=1\n')
    rc = replace_once(rc, '    rm /dev/z1cover.zip\n', '''    rm /dev/z1cover.zip
    rm /dev/z1normal.zip
    rm /dev/z1opt.zip
''')
    rc += '''
service z1_art_select /system/bin/sh /z1_art_select.sh
    disabled
    oneshot
    user root
    group root readproc
    seclabel u:r:init:s0
'''
    # Pie fs_mgr can run -y even without the check flag. Leave p6 entirely
    # out of mount_all. Retain the original fstab for vold and swapon_all.
    rows = [line for line in old['fstab.z1'].decode().splitlines()
            if line.startswith('/dev/block/mmcblk0p')]
    require([r.split()[1] for r in rows] == ['/system','/cache','/data'] and
            rows[2].split()[:4] == ['/dev/block/mmcblk0p6','/data','ext4','noatime,nosuid,nodev'],
            'wrong storage layout')
    stage = old['z1stage_boot.sh'].decode()
    # Existing /cache policy is independent of the new /data path.
    stage = replace_once(stage, 'prepare_fs() (   # <mountpoint> <blockdev>', '''prepare_data() (
    dev=/dev/block/mmcblk0p6
    [ "$(mount_record /data)" = absent ] && device_unmounted "$dev" || exit 1
    /z1data
    rc=$?
    case "$rc" in
        0) ;;
        2) set_prop z1stage.fsck reboot-required; exit 2 ;;
        *) log "data check failed rc=$rc, no mount"; exit 1 ;;
    esac
    "$MOUNT" -t ext4 -o rw,nosuid,nodev,noatime "$dev" /data || exit 1
    record=$(mount_record /data) || exit 1
    set -- $record
    [ "$#" -eq 2 ] && [ "$1" = "$dev" ] && mount_is_writable "$2"
)

prepare_fs() (   # <mountpoint> <blockdev>''')
    stage = replace_once(stage, '            prepare_fs "${_fs_pair%%:*}" "${_fs_pair#*:}"',
                         '''            case "$_fs_pair" in
                /data:*) prepare_data ;;
                /cache:*) prepare_fs /cache /dev/block/mmcblk0p5 ;;
                *) exit 1 ;;
            esac''')
    return {'init.z1.rc':rc.encode(), 'z1stage_boot.sh':stage.encode()}, ('\n'.join(rows[:2])+'\n').encode()


def pack(root, dest):
    body, records = cpio(root)
    old = contents(body, records)
    edits, early = startup(old)
    extra = {'fstab.z1.start': (0o100644,early)}
    for n in ('z1_prepare_movies.sh','z1_art_select.sh'):
        extra[n] = (0o100755,(HERE/n).read_bytes())
    for n in ('z1opt','z1data'):
        extra[n] = (0o100700,(dest/n).read_bytes())
    return repack(root, dest, edits, extra)


def repack(root, dest, edits, extra):
    body, records = cpio(root)
    old = contents(body, records)
    require(not extra.keys() & old.keys(), 'duplicate')
    ino = max(r['fields'][0] for r in records)
    parts = []
    for r in records:
        name = r['name']
        if name == 'TRAILER!!!':
            for path,(mode,data) in extra.items():
                ino += 1
                n = path.encode() + b'\0'
                fields = [ino,mode,0,0,1,0,0,0,0,0,0,len(n),0]
                head = b'070701' + b''.join(b'%08x' % x for x in fields) + n
                parts.append(encode(head + bytes(-len(head)%4), data))
        parts.append(encode(body[r['pos']:r['hdr_end']], edits[name]) if name in edits
                     else body[r['pos']:r['file_end']])
    parts.append(body[records[-1]['file_end']:])
    gz = gzip.compress(b''.join(parts), compresslevel=9, mtime=0)
    new = root[:4] + struct.pack('<I',len(gz)) + root[8:512] + gz
    buf, rr = cpio(new)
    files = contents(buf, rr)
    require(files == {**old,**edits,**{k:v for k,(_,v) in extra.items()}}, 'archive drift')
    for r in rr:
        if r['name'] in extra:
            require(r['fields'][1] == extra[r['name']][0], 'mode')
    for name in edits.keys() | extra.keys():
        if name.endswith('.sh'):
            subprocess.run(['sh','-n'], input=files[name], check=True)
        if name.endswith(('.sh','.rc','.start')):
            (dest/name).write_bytes(files[name])
    return new


def build(base, system, cc, dest):
    raw = base.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == BASE, 'wrong boot')
    dest.mkdir(exist_ok=False)
    media = []
    for name, digest in [('bootanimation', MOVIE), ('bootanimation-optimizing', OPT)]:
        p = dest/(name+'.zip')
        subprocess.run(['debugfs','-R',f'dump media/{name}.zip {p}',system],check=True)
        media.append(p.read_bytes())
        require(hashlib.sha256(media[-1]).hexdigest() == digest, 'wrong movie')
    templates(*media, dest)
    for source, target in [('z1_cover.c','z1opt'), ('z1_data_check.c','z1data')]:
        subprocess.run([cc,'-Os','-Wall','-Werror','-I',dest,HERE/source,'-lz','-s',
                        '-o',dest/target],check=True)
    h,kh,kernel,dt,root = split_boot(raw)
    new = pack(root, dest)
    dtb, end = change_end(dt,root,new)
    image = make_image(h,kh,kernel,dtb,new)
    require(len(image) <= 6*1024*1024, 'too large')
    path = dest/'boot.img'
    path.write_bytes(image)
    require(split_boot(path.read_bytes())[2:] == (kernel,dtb,new), 'readback')
    digest = hashlib.sha256(image).hexdigest()
    (dest/'SHA256SUMS').write_text(f'{digest}  boot.img\n')
    print(path,len(image),digest,hex(end))


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    for key in ('base','system','cc','dest'):
        cli.add_argument(key,type=Path)
    build(**vars(cli.parse_args()))
