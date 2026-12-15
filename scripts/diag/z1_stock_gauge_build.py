"""Replace only the kernel in the Z1 SOC trial image."""
import hashlib
from pathlib import Path
import sys

from z1_prepare_recovery_boot import cpio, contents, dt_read, make_image, require, split_boot


def build(base, tree, dest):
    data = base.read_bytes()
    require(hashlib.sha256(data).hexdigest() ==
            '3aecefc22184766a81f25cf077775067f99a9924d7f681e5368ace0b95ee78ac', 'base')
    header, kh, old, dt, ram = split_boot(data)
    kernel = (tree / 'arch/arm/boot/zImage').read_bytes()
    require(kernel != old, 'kernel unchanged')
    require((tree / 'include/config/kernel.release').read_text().strip() == '7.0.0-rc7-z1+',
            'module ABI')
    supply = tree / 'drivers/power/supply'
    for driver, headers in [('generic-adc-battery', ['z1_battery_seed', 'z1_soc_recovery', 'z1_battery_ui']),
                            ('z1_charger', ['z1_charge_policy'])]:
        obj = (supply / (driver + '.o')).stat().st_mtime_ns
        for source in [driver + '.c'] + [h + '.h' for h in headers]:
            require(obj >= (supply / source).stat().st_mtime_ns, 'stale ' + driver)
    dest.mkdir()
    target = dest / 'mt6572-z1.dtb'
    target.write_bytes(dt)
    require(int(dt_read(target, '/battery_data', 'charge-full-design-microamp-hours'), 16)
            == 1200000, 'capacity')
    require(int(dt_read(target, '/chosen', 'linux,initrd-end'), 16)
            == 0x84100000 + len(ram) - 512, 'initrd bounds')
    image = make_image(header, kh, kernel, dt, ram)
    require(image.startswith(b'ANDROID!') and len(image) <= 6*1024*1024, 'boot partition')
    require(split_boot(image)[2:] == (kernel, dt, ram), 'payload mismatch')
    files = contents(*cpio(ram))
    for name in ('z1_logpersist.sh', 'z1_pm_guard.sh'):
        (dest / name).write_bytes(files[name])
    (dest / 'boot.img').write_bytes(image)
    digest = hashlib.sha256(image).hexdigest()
    (dest / 'SHA256SUMS').write_text(digest + '  boot.img\n')
    print(len(image), digest)


if __name__ == '__main__':
    build(*map(Path, sys.argv[1:]))
