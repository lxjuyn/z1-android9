"""Remove the fixed movie tail and bridge the Android 9 boot completion gap.

Assemble Z1Starting.smali with smali assemble -a 28 -o z1start.dex.
Run z1_start_build.py verified-framework-boot.img z1start.dex new-directory.
"""
from pathlib import Path
import hashlib
import sys
from z1_art_data import repack
from z1_framework_build import (change_end, contents, cpio, make_image, replace_once,
                                require, split_boot)

HERE = Path(__file__).resolve().parent
BASE = '3ec32f3404568c79888754bd5ef7d434694324717de58498d1af2998f04dc7a4'
PREPARE = b"""#!/system/bin/sh
# Stock media on system. No generated 20-second suffix on either movie.
ln -s /system/media/bootanimation.zip /dev/z1normal.zip || exit 1
ln -s /dev/z1normal.zip /dev/z1cover.zip || exit 1
ln -s /system/media/bootanimation-optimizing.zip /dev/z1opt.zip
"""
START = """
# An ART movie change also stops bootanim. Require a real exit request.
on property:service.bootanim.exit=1 && property:init.svc.bootanim=stopped
    start z1_starting

on property:sys.boot_completed=1
    stop z1_starting

service z1_starting /system/bin/timeout 35 /system/bin/app_process /system/bin Z1Starting
    disabled
    oneshot
    user system
    group system graphics
    setenv CLASSPATH /z1start.dex
    seclabel u:r:system_app:s0
"""
SAMPLE = """    # A latched charger stops refreshing charge_diag. Read the independent
    # battery channel even if the USB cable is still connected.
    sample voltage_uv "$bat/voltage_now"
    sample temp_dC "$bat/temp"
    sample usb_health /sys/class/power_supply/usb/health
    sample usb_status /sys/class/power_supply/usb/status
    sample blank /sys/class/leds/lcd-backlight/display_blank
"""


def build(base, dex, dest):
    raw = base.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == BASE, 'wrong boot')
    code = dex.read_bytes()
    require(code.startswith(b'dex\n') and b'LZ1Starting;' in code and
            hashlib.sha1(code[32:]).digest() == code[12:32], 'starting dex')
    h, kh, k, dt, root = split_boot(raw)
    f = contents(*cpio(root))
    select = replace_once(f['z1_art_select.sh'].decode(), 'Both ZIPs include the ordinary 20s transition.',
                          'Both links target the original system movies.')
    probe = replace_once(f['z1_reset_probe.sh'].decode(), '-lt 180 ]; do', '-lt 900 ]; do')
    probe = probe[:probe.index('    # Charger samples')] + SAMPLE + probe[probe.index("    printf '<5>%s",probe.index('    # Charger samples')):]
    probe = probe.replace('180s load probe','900s load probe').replace('timeout 160 ', 'timeout 900 ')
    # Keep the original CPIO record order. Empty retired executable slots.
    edits = {'z1cover': b'', 'z1opt': b'', 'z1_prepare_movies.sh': PREPARE,
             'init.z1.rc': f['init.z1.rc'] + START.encode(),
             'z1_art_select.sh': select.encode(), 'z1_reset_probe.sh': probe.encode(),
             'init.z1.usb_debug.rc': (HERE/'init.z1.usb_debug.rc').read_bytes()}
    dest.mkdir()
    new = repack(root, dest, edits, {'z1start.dex': (0o100644, code)})
    dtb, end = change_end(dt, root, new)
    image = make_image(h, kh, k, dtb, new)
    require(len(image) <= 6291456, 'boot size')
    path = dest/'boot.img'
    path.write_bytes(image)
    require(split_boot(path.read_bytes())[2:] == (k, dtb, new), 'boot readback')
    digest = hashlib.sha256(image).hexdigest()
    (dest/'SHA256SUMS').write_text(f'{digest}  boot.img\n')
    print(path, digest, len(image), hex(end))


if __name__ == '__main__':
    build(*map(Path, sys.argv[1:]))
