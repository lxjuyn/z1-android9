"""Extend the Z1 20-second cover trial without rebuilding its kernel or animation."""
import argparse
import hashlib
import gzip
import struct
import tempfile
from pathlib import Path
import subprocess

from z1_reset_trials import change_end
from z1_prepare_recovery_boot import (contents, cpio, edit_rootfs, encode, make_image,
                                      replace_once, require, split_boot)

BASE = '355d3b7109c455fe289e07917abc205588bd7118232817f4eebc8ad0df435f32'
HERE = Path(__file__).resolve().parent


def tune_guard(src):
    # Both builders provide the same assembled R3 guard.
    src = '#!/system/bin/sh\n# Keep suspend blocked pending charger watchdog and PMIC wake tests.\n' + src[src.index('log() {'):]
    src = replace_once(src, 'if printf \'z1diag\'', 'if [ "$1" != --settings ]; then\nif printf \'z1diag\'')
    src = replace_once(src, 'fi\n\n# Preserve', 'fi\nfi\n\n# Preserve')
    a = src.index('        "$S" put system screen_off_timeout')
    b = src.index("        { printf", a)
    require('stay_on_while_plugged_in 7' in src[a:b], 'unexpected settings block')
    src = src[:a] + src[b:]
    src = replace_once(src, 'log "input devices:', (HERE/'z1_screen_defaults.sh').read_text() +
                       '\nlog "input devices:')
    for key, node in [('present', 'present'), ('vbat', 'voltage_now')]:
        src = replace_once(src, f'_{key}=$(cat "$_battery/{node}" 2>/dev/null)',
                           f'IFS= read -r _{key} 2>/dev/null < "$_battery/{node}"')
    # Only cache a GPU change if the write really reached a node.
    src = replace_once(src, '''        if [ -w "$d/polling_interval" ]; then
            checked_write "$d/polling_interval" "$_sgp_want" || return 1
        fi
        break
    done''', '''        [ -w "$d/polling_interval" ] || continue
        checked_write "$d/polling_interval" "$_sgp_want"
        return $?
    done
    return 1''')
    return src


def add_probe(root, cc):
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp)/'z1_sleep_probe'
        subprocess.run([str(cc), '-Os', '-Wall', '-Werror', '-s',
                        str(HERE/'z1_sleep_probe.c'), '-o', str(exe)], check=True)
        binary = exe.read_bytes()
    body, records = cpio(root)
    trailer = records[-1]
    require(trailer['name'] == 'TRAILER!!!' and 'z1_sleep_probe' not in contents(body, records),
            'unexpected archive')
    ino = max(r['fields'][0] for r in records) + 1
    name = b'z1_sleep_probe\0'
    fields = [ino, 0o100700, 0, 0, 1, 0, 0, 0, 0, 0, 0, len(name), 0]
    head = b'070701' + b''.join(b'%08x' % x for x in fields) + name
    entry = encode(head + bytes(-len(head) % 4), binary)
    pos = trailer['pos']
    gz = gzip.compress(body[:pos] + entry + body[pos:], compresslevel=9, mtime=0)
    return root[:4] + struct.pack('<I', len(gz)) + root[8:512] + gz, binary


def idle_policy(src):
    # Keep the intermediate desktop and movie builds byte reproducible.
    for key, node in [('charge_mode', 'charge_mode'), ('ac_online', 'online')]:
        src = replace_once(src, f'_{key}=$(cat "$_usb/{node}" 2>/dev/null)',
                           f'IFS= read -r _{key} 2>/dev/null < "$_usb/{node}"')
    for key, node in [('health', '"$_usb/health"'), ('status', '"$_usb/status"'),
                      ('cpu1', '/sys/devices/system/cpu/cpu1/online')]:
        src = replace_once(src, f'[ "$(cat {node} 2>/dev/null)" =',
                           f'IFS= read -r _{key} 2>/dev/null < {node} && [ "$_{key}" =')
    src = replace_once(src, 'run_load_guard() {', (HERE/'z1_screen_budget.sh').read_text() + '\n'
                       + 'run_load_guard() {\n    _off_ticks=0\n    _last_display=active')
    src = replace_once(src, '    _applied=\n    while true;', '''    _applied_cpu=
    _applied_gpu=
    _last_applied=
    _retry_gpu=0
    while true;''')
    # A missing devfreq attribute must not hold back CPU recovery or repeatedly
    # rewrite the CPU cap. Back off failed GPU writes, except on display changes.
    start = src.index('        if [ "$_applied" !=')
    end = src.index('        _last_phase=$_phase', start)
    src = src[:start] + '''        screen_budget
        if [ "$_applied_cpu" != "$_max" ]; then
            _applied_cpu=
            if set_cpu_max "$_max"; then _applied_cpu=$_max; fi
        fi
        if [ "$_applied_gpu" != "$_poll" ]; then
            if [ "$_retry_gpu" -gt 0 ] && [ "$_last_poll" = "$_poll" ]; then
                _retry_gpu=$((_retry_gpu - 1))
            else
                _applied_gpu=
                if set_gpu_poll "$_poll"; then
                    _applied_gpu=$_poll
                    _retry_gpu=0
                else
                    _retry_gpu=4
                fi
            fi
        fi
        _last_poll=$_poll
        _applied="${_applied_cpu:-na}/${_applied_gpu:-na}"
        if [ "$_last_phase" != "$_phase" ] || [ "$_next_mode" != "$_z1_pm_mode" ] ||
           [ "$_last_applied" != "$_applied" ]; then
            log "phase=$_phase power=$_next_mode source=$_source vbat=$_vbat applied=$_applied"
        fi
        _last_applied=$_applied
''' + src[end:]
    return replace_once(src, '[ -n "$_applied" ]', '[ "$_applied_cpu" = "$_max" ]')


def build(base, dest, cc):
    raw = base.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == BASE, 'wrong cover image')
    hdr, kh, kernel, dt, root = split_boot(raw)
    files = contents(*cpio(root))
    old = files['z1_pm_guard.sh'].decode()
    prefix = old[:old.index('# Sourced into the diagnostic power guard')]
    guard = tune_guard(prefix + idle_policy(old[len(prefix):]))
    subprocess.run(['sh', '-n'], input=guard, text=True, check=True)
    rc = files['init.z1.rc'].decode()
    rc = rc[:rc.index('# R3: never suspend')] + '# PMIC wake and charger suspend are unverified.\n' + rc[rc.index('# R3d:'):]
    package(hdr, kh, kernel, dt, root, files, guard, rc, {}, dest, cc)


def package(hdr, kh, kernel, dt, root, files, guard, rc, extra, dest, cc):
    rc += '''
# Explicit lab test only. init restores the guard even if the helper crashes.
service z1_sleep_probe /z1_sleep_probe
    disabled
    oneshot
    user root
    group root
    seclabel u:r:init:s0

on property:init.svc.z1_sleep_probe=stopped
    write /sys/power/wake_lock z1diag
'''
    edits = {**extra, 'z1_pm_guard.sh': guard.encode(), 'init.z1.rc': rc.encode()}
    new, binary = add_probe(edit_rootfs(root, edits), cc)
    edits['z1_sleep_probe'] = binary
    dtb, end = change_end(dt, root, new)
    image = make_image(hdr, kh, kernel, dtb, new)
    require(len(image) <= 6*1024*1024, 'boot too large')
    dest.mkdir(exist_ok=False)
    path = dest/'boot_desktop.img'
    path.write_bytes(image)
    check = path.read_bytes()
    require(check == image and split_boot(check)[2:] == (kernel, dtb, new), 'readback')
    require(contents(*cpio(new)) == {**files, **edits}, 'unexpected ramdisk edit')
    for name, data in edits.items():
        (dest/name).write_bytes(data)
    digest = hashlib.sha256(check).hexdigest()
    (dest/'SHA256SUMS').write_text(f'{digest}  {path.name}\n')
    print(path, len(image), digest, hex(end))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ('base', 'dest', 'cc'):
        cli.add_argument(key, type=Path)
    build(**vars(cli.parse_args()))
