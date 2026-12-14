#!/usr/bin/env python3
"""Package the isolated reset-diagnostic tree with z1_pack_ntc.patch applied."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess

from z1_art_data import repack
from z1_standby import add_telemetry
from z1_reset_trials import change_end
from z1_prepare_recovery_boot import contents, cpio, dt_read, make_image, replace_once, require, split_boot

HERE = Path(__file__).resolve().parent
BOOT = '5c87e79f031bac1b918fae71b58c3f94547634a614ae3dbfbab41885fe0a8885'
SYSTEM = 'ae5f8425bd1321f72c350c8e75aa0fb7f2c66a3605aa4fa9a513d8494c6910f0'


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def ramdisk(root, dest):
    f = contents(*cpio(root))
    rc = f['init.z1.rc'].decode()
    for begin, end in [('# Persistent properties are loaded', '# R3e (A8-6):'),
                       ('# Independent diagnostic transport', '# Display takeover after'),
                       ('# Root command daemon for the serial-console operator', 'service z1_load_guard')]:
        a = rc.index(begin)
        rc = rc[:a] + rc[rc.index(end, a):]
    rc = replace_once(rc, 'import /init.z1.network.rc',
                      'import /init.z1.network.rc\nimport /init.z1.usb_debug.rc')
    for name in ('z1_rootd', 'z1_heartbeat'):
        rc = replace_once(rc, '    start ' + name + '\n', '')
    rc = replace_once(rc, '    start z1_load_guard', '''    mkdir /data/z1standby 0750 root shell
    start z1_load_guard
    start z1_logpersist''')
    rc = replace_once(rc, '    group root system sdcard_rw', '    group root log shell\n    oneshot')
    start = rc.index('service z1_load_guard ')
    rc = rc[:start] + rc[start:].replace('    group root\n', '    group shell root\n', 1)
    prop = replace_once(f['default.prop'].decode(), 'ro.adb.secure=0', 'ro.adb.secure=1')
    prop = replace_once(prop, 'persist.sys.usb.config=none', 'persist.sys.usb.config=adb')
    require('ro.secure=1\n' in prop and 'adb_keys' not in f, 'ADB authentication')
    pm = add_telemetry(f['z1_pm_guard.sh'].decode())
    pm = replace_once(pm, '        echo "up=$up', '''        read -r temp < "$_battery/temp" || temp=na
        read -r design < "$_battery/charge_full_design" || design=na
        echo "temp_dC=$temp design_uah=$design up=$up''')
    log = (HERE/'z1_userdata_log.sh').read_text()
    log = replace_once(log, '    logcat -b all', '    timeout 300 logcat -b all')
    log = replace_once(log, '    if [ "$tick" -lt 300 ]; then sleep 1; else sleep 5; fi',
                       '    [ "$tick" -lt 300 ] || exit 0\n    sleep 1')
    log = replace_once(log, 'for node in /sys/class/power_supply/usb/charge_diag',
                       'for node in /sys/class/power_supply/battery/temp /sys/class/power_supply/battery/charge_full_design /sys/class/power_supply/usb/charge_diag')
    edits = {'init.z1.rc': rc.encode(), 'default.prop': prop.encode(),
             'z1_logpersist.sh': log.encode(), 'z1_pm_guard.sh': pm.encode()}
    extra = {'init.z1.usb_debug.rc': (0o100644, (HERE/'init.z1.usb_debug.rc').read_bytes())}
    return repack(root, dest, edits, extra)


def build(base, tree, dest):
    require(digest(base/'boot.img') == BOOT and digest(base/'system.img') == SYSTEM, 'wrong inputs')
    require((tree/'include/config/kernel.release').read_text().strip() == '7.0.0-rc7-z1+', 'ABI')
    uncompressed = (tree/'arch/arm/boot/Image').read_bytes()
    for token in (b'Z1 pack design=', b'charge paused %d mV', b'[z1prev]', b'[z1adc]'):
        require(token in uncompressed, 'missing kernel marker')
    z = (tree/'arch/arm/boot/zImage').read_bytes()
    h, kh, _, dt, old = split_boot((base/'boot.img').read_bytes())
    dest.mkdir()
    new = ramdisk(old, dest)
    dt, end = change_end(dt, old, new)
    for mah, name in [(1300,'boot.img'), (1200,'boot_stock1200.img')]:
        target = dest/f'{mah}.dtb'
        target.write_bytes(dt)
        prop = 'charge-full-design-microamp-hours'
        require(int(dt_read(target, '/battery_data', prop),16) == 800000, 'old design')
        args = dt_read(target, '/chosen', 'bootargs', 's')
        require('z1_charger.mode=protect' in args and 'allow_2wire' not in args, 'charger defaults')
        subprocess.run(['fdtput','-t','i',target,'/battery_data',prop,str(mah*1000)], check=True)
        require(int(dt_read(target, '/battery_data',prop),16) == mah*1000 and
                int(dt_read(target,'/chosen','linux,initrd-end'),16) == end, 'DT check')
        require(dt.replace((800000).to_bytes(4,'big'),(mah*1000).to_bytes(4,'big'),1)
                == target.read_bytes(), 'unrelated DT change')
        image = make_image(h,kh,z,target.read_bytes(),new)
        require(len(image)<=6291456 and image.startswith(b'ANDROID!'), 'boot size or magic')
        path = dest/name
        path.write_bytes(image)
        require(split_boot(path.read_bytes())[2:] == (z,target.read_bytes(),new), 'boot readback')
        print(name, len(image), digest(path), hex(end))
    shutil.copy2(base/'system.img', dest/'system.img')
    require(digest(dest/'system.img') == SYSTEM, 'system copy')
    (dest/'SHA256SUMS').write_text(''.join(f'{digest(p)}  {p.name}\n' for p in sorted(dest.glob('*.img'))))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ('base','tree','dest'):
        cli.add_argument(arg,type=Path)
    build(**vars(cli.parse_args()))
