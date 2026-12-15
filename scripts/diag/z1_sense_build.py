"""Build from the stock gauge candidate. Assemble Z1ArtOverlay.smali with smali -a 28."""
from pathlib import Path
import sys
from z1_interactive import (change_end, contents, cpio, make_image, repack, replace_once,
                            require, sha, split_boot)

OVERLAY = """# The watcher controls only its own layer. Bootanim stays running.
service z1_art_overlay /system/bin/timeout 300 /system/bin/app_process /system/bin Z1ArtOverlay
    disabled
    oneshot
    user system
    group system graphics
    setenv CLASSPATH /z1overlay.dex
    seclabel u:r:system_app:s0

on property:service.bootanim.exit=1
    stop z1_art_overlay

on property:sys.boot_completed=1
    stop z1_art_overlay

on property:init.svc.z1_art_select=stopped
    stop z1_art_overlay

"""


def build(base, products, dest):
    raw = base.read_bytes()
    require(sha(raw) == 'f80b9b4283721bdf1b43a857e8d9f5047e1434fa5c2942945e2a4f2d0a534797', 'base')
    hdr, kh, old, dt, root = split_boot(raw)
    files = contents(*cpio(root))
    rc = replace_once(files['init.z1.rc'].decode(),
                      '# An ART movie change also stops bootanim. Require a real exit request.\n',
                      OVERLAY)
    watch = (products / 'z1artwatch').read_bytes()
    dex = (products / 'z1overlay.dex').read_bytes()
    require(b'ctl.restart' not in watch and b'z1_art_overlay' in watch, 'watcher')
    require(dex.startswith(b'dex\n') and b'LZ1ArtOverlay;' in dex, 'overlay')
    dest.mkdir()
    new = repack(root, dest, {'init.z1.rc': rc.encode(), 'z1artwatch': watch},
                 {'z1overlay.dex': (0o100644, dex)})
    for name in ('z1_logpersist.sh', 'z1_pm_guard.sh'):
        (dest / name).write_bytes(files[name])
    dtb, end = change_end(dt, root, new)
    (dest / 'mt6572-z1.dtb').write_bytes(dtb)
    kernel = (products / 'zImage').read_bytes()
    require(kernel != old, 'old kernel')
    image = make_image(hdr, kh, kernel, dtb, new)
    require(len(image) <= 6*1024*1024 and image.startswith(b'ANDROID!'), 'layout')
    path = dest / 'boot.img'
    path.write_bytes(image)
    require(split_boot(path.read_bytes())[2:] == (kernel, dtb, new), 'payload')
    (dest / 'SHA256SUMS').write_text(sha(image)+'  boot.img\n')
    print(path, len(image), hex(end), sha(image))


if __name__ == '__main__':
    build(*map(Path, sys.argv[1:]))
