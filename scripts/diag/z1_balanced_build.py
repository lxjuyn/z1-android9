"""Boot-only follow-up to z1_sense. Apply z1_balanced.patch to its kernel first."""
from pathlib import Path
import sys
from z1_interactive import (change_end, contents, cpio, make_image, repack, replace_once,
                            require, sha, split_boot)

# Keep the fault state visible. No boost, no changes to backlight or audio limits.
RECOVERY = """        # A latched overcurrent stops charging. Use only the live
        # driver budget plus a fresh terminal reading, never the trip voltage.
        if [ "$_source" = fault ] && [ "$_valid" = 1 ] &&
           [ "$_health" = "Over current" ] && [ "$_vbat" -ge 3670000 ] &&
           [ "$_vbat" -lt 4150000 ] && [ "$_phase" != boot ]; then
            case " $_diag " in
                *" calibrated=1 online=1 charging=0 pending=0 faults=0x8 error=0 last_policy=overcurrent "*" cpu_budget_khz=806000 "*)
                    _max=806000 _poll=15 ;;
            esac
        fi
"""


def build(base, kernel, dest):
    raw = base.read_bytes()
    require(sha(raw) == 'aadcc31dfe7ed4a1b3f8f94c98f4de0a0e71e50afe462cafbc8e53d1b9b73341', 'base')
    hdr, kh, old, dt, root = split_boot(raw)
    files = contents(*cpio(root))
    guard = replace_once(files['z1_pm_guard.sh'].decode(), '        screen_budget\n',
                         RECOVERY + '        screen_budget\n')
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
    (dest / 'SHA256SUMS').write_text(sha(image)+'  boot.img\n')
    print(path, len(image), hex(end), sha(image))


if __name__ == '__main__':
    build(*map(Path, sys.argv[1:]))
