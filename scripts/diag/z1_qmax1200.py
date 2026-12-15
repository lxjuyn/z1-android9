"""Package a 1200 mAh OAM kernel built with z1_qmax1200.patch against the SF boot."""
import hashlib
from pathlib import Path
import subprocess
import sys

from z1_prepare_recovery_boot import dt_read, make_image, require, split_boot


def build(base, tree, dest):
    data = base.read_bytes()
    require(hashlib.sha256(data).hexdigest() ==
            '6ca428ba3d1ccd70bcdb2768c26bd9028475a94c1bf26b0a6ec44c7218dde57a', 'unexpected boot')
    header, kh, old, dt, ram = split_boot(data)
    kernel = (tree / 'arch/arm/boot/zImage').read_bytes()
    require(kernel != old, 'kernel not rebuilt')
    require((tree / 'include/config/kernel.release').read_text().strip() == '7.0.0-rc7-z1+',
            'module ABI mismatch')
    supply = tree / 'drivers/power/supply'
    source = supply / 'z1_battery_oam.h'
    require('#define Z1_OAM_QMAX_MAH 1200' in ' '.join(source.read_text().split()), 'Qmax')
    require((supply / 'generic-adc-battery.o').stat().st_mtime_ns >= source.stat().st_mtime_ns,
            'stale battery object')
    dest.mkdir()
    target = dest / 'mt6572-z1.dtb'
    target.write_bytes(dt)
    prop = 'charge-full-design-microamp-hours'
    require(int(dt_read(target, '/battery_data', prop), 16) == 1300000, 'old capacity')
    subprocess.run(['fdtput', '-t', 'i', target, '/battery_data', prop, '1200000'], check=True)
    new = target.read_bytes()
    require(new == dt.replace((1300000).to_bytes(4,'big'), (1200000).to_bytes(4,'big'), 1)
            and int(dt_read(target, '/battery_data', prop), 16) == 1200000, 'unexpected DT change')
    require(int(dt_read(target, '/chosen', 'linux,initrd-end'), 16) == 0x84100000 + len(ram)-512,
            'initrd bounds')
    path = dest / 'boot.img'
    path.write_bytes(make_image(header, kh, kernel, new, ram))
    image = path.read_bytes()
    require(split_boot(image)[2:] == (kernel, new, ram), 'payload readback')
    digest = hashlib.sha256(image).hexdigest()
    (dest / 'SHA256SUMS').write_text(digest + '  boot.img\n')
    print(len(image), digest)


if __name__ == '__main__':
    build(*map(Path, sys.argv[1:]))
