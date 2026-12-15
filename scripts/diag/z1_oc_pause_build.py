"""Apply z1_oc_pause.patch after charge_trace. Keep hardware faults out of the CPU gate."""
from pathlib import Path
import sys
from z1_interactive import (change_end, contents, cpio, make_image, repack, replace_once,
                            require, sha, split_boot)


def build(base, kernel, dest):
    raw = base.read_bytes()
    require(sha(raw) == '9f02a5b3f59f56773a6d5d30430a280babf94b394b235a10b98ab5f3b93930cc', 'trace base')
    hdr, kh, old, dt, root = split_boot(raw)
    files = contents(*cpio(root))
    guard = replace_once(files['z1_pm_guard.sh'].decode(),
                         'faults=0x8 error=0 last_policy=overcurrent',
                         'faults=0x10 error=0 last_policy=overcurrent')
    dest.mkdir()
    new = repack(root, dest, {'z1_pm_guard.sh': guard.encode()}, {})
    (dest / 'z1_logpersist.sh').write_bytes(files['z1_logpersist.sh'])
    dtb, end = change_end(dt, root, new)
    (dest / 'mt6572-z1.dtb').write_bytes(dtb)
    zimage = kernel.read_bytes()
    require(zimage != old, 'unchanged kernel')
    image = make_image(hdr, kh, zimage, dtb, new)
    require(len(image) <= 6*1024*1024 and image.startswith(b'ANDROID!'), 'layout')
    path = dest / 'boot.img'
    path.write_bytes(image)
    require(split_boot(path.read_bytes())[2:] == (zimage, dtb, new), 'payload')
    files['z1_pm_guard.sh'] = guard.encode()
    require(contents(*cpio(new)) == files, 'ramdisk changes')
    (dest / 'SHA256SUMS').write_text(sha(image)+'  boot.img\n')
    print(path, len(image), hex(end), sha(image))


if __name__ == '__main__':
    build(*map(Path, sys.argv[1:]))
