"""Replace only the ramdisk PWM module on the verified cover or idle trial."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import tempfile

from z1_reset_trials import change_end
from z1_prepare_recovery_boot import contents, cpio, edit_rootfs, make_image, require, split_boot

BASES = {
    '69fad83ea4427be8ec84286fbbf26c5e7c0c88369ef9e7fbe96971b8b57973ac',
    '355d3b7109c455fe289e07917abc205588bd7118232817f4eebc8ad0df435f32',
    '10a6c17e08b473249c8bb8f2bc85715d5ffabcec0a66f983d55d5764d5c42dfa',
}
MODULE = 'z1_pwm1_backlight.ko'


def build(base, module, dest):
    raw = base.read_bytes()
    require(hashlib.sha256(raw).hexdigest() in BASES, 'unexpected baseline')
    hdr, kh, kernel, dt, root = split_boot(raw)
    files = contents(*cpio(root))
    with tempfile.TemporaryDirectory() as tmp:
        old = Path(tmp)/MODULE
        old.write_bytes(files[MODULE])
        for args in (['modinfo', '-F', 'vermagic'], ['modinfo', '-F', 'alias'],
                     ['arm-linux-gnueabihf-nm', '-u']):
            actual = subprocess.check_output([*args, module])
            require(actual and actual == subprocess.check_output([*args, old]), str(args))
    binary = module.read_bytes()
    require(binary != files[MODULE], 'unchanged module')
    new = edit_rootfs(root, {MODULE: binary})
    dtb, end = change_end(dt, root, new)
    image = make_image(hdr, kh, kernel, dtb, new)
    require(len(image) <= 6*1024*1024, 'partition overflow')
    dest.mkdir(exist_ok=False)
    target = dest/'boot.img'
    target.write_bytes(image)
    check = target.read_bytes()
    require(check == image and split_boot(check)[2:] == (kernel, dtb, new), 'readback')
    require(contents(*cpio(new)) == {**files, MODULE: binary}, 'ramdisk drift')
    digest = hashlib.sha256(check).hexdigest()
    (dest/'SHA256SUMS').write_text(f'{digest}  boot.img\n')
    print(target, len(check), hex(end), digest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('base', 'module', 'dest'):
        parser.add_argument(key, type=Path)
    build(**vars(parser.parse_args()))
