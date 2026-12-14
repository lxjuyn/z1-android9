#!/usr/bin/env python3
"""Backport the idle trial to the exact Z1 14:34:09 boot, retaining its kernel."""
import argparse
import hashlib
from pathlib import Path
import subprocess

from z1_desktop_build import guard
from z1_idle_build import idle_policy, package, tune_guard
from z1_prepare_recovery_boot import contents, cpio, replace_once, require, split_boot

BASE = '2c9b4092d83daab1142b5519073cc7c15d0ca4bf3f367f7ce1afe4aba9b7684d'


def policy(old):
    src = guard(old)
    pos = src.index('# Sourced into the diagnostic power guard')
    src = tune_guard(src[:pos] + idle_policy(src[pos:]))
    return add_telemetry(src)


def add_telemetry(src):
    log = Path(__file__).with_name('z1_standby_log.sh').read_text()
    src = replace_once(src, 'run_load_guard() {', log + '\nrun_load_guard() {')
    src = replace_once(src, '            check_shutdown\n',
                       '            standby_sample tick\n            check_shutdown\n')
    src = replace_once(src, '        if /system/bin/setprop sys.powerctl shutdown,battery',
                       '        standby_sample low_voltage\n        if /system/bin/setprop sys.powerctl shutdown,battery')
    src = replace_once(src, 'if [ "$_phase" = desktop ]; then sync_charge_mode; fi',
                       '''if [ "$_phase" = desktop ] &&
           { [ "$_ac_online" != 0 ] || [ "$_last_display" != blank ]; }; then
            sync_charge_mode
        fi''')
    src = replace_once(src, '&& [ -w /sys/devices/system/cpu/cpu1/online ]',
                       '&& [ "$_display" = active ] && [ -w /sys/devices/system/cpu/cpu1/online ]')
    subprocess.run(['sh', '-n'], input=src, text=True, check=True)
    return src


def build(base, dest, cc):
    raw = base.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == BASE, 'expected 14:34:09 boot')
    h, kh, kernel, dt, root = split_boot(raw)
    files = contents(*cpio(root))
    pm = policy(files['z1_pm_guard.sh'].decode())
    rc = files['init.z1.rc'].decode()
    rc = rc[:rc.index('# Independent diagnostic transport')] + rc[rc.index('# Display takeover after'):]
    rc = rc[:rc.index('# R3: never suspend')] + rc[rc.index('# R3d:'):]
    rc = rc[:rc.index('    start z1_heartbeat')] + rc[rc.index('    # 2026-11-03: these five'):]
    rc = replace_once(rc, '    start z1_rootd\n', '''    mkdir /data/z1standby 0750 root shell
''')
    rc = replace_once(rc, '    exec_background u:r:init:s0 root root -- /system/bin/sh /z1_pm_guard.sh\n',
                      '''    start z1_load_guard
    exec_background u:r:init:s0 root root -- /system/bin/sh /z1_pm_guard.sh --settings
''')
    rc += '''
service z1_load_guard /system/bin/sh /z1_pm_guard.sh --policy
    class core
    disabled
    user root
    group shell root
    seclabel u:r:init:s0
'''
    network = files['init.z1.network.rc'].decode()
    for action in ('start z1_diag_onboot',
                   'exec_background u:r:init:s0 root root -- /system/bin/sh /system/bin/z1_audio_probe.sh'):
        network = replace_once(network, 'on property:sys.boot_completed=1\n    ' + action + '\n', '')
    package(h, kh, kernel, dt, root, files, pm, rc,
            {'init.z1.network.rc': network.encode()}, dest, cc)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('base', 'dest', 'cc'):
        cli.add_argument(name, type=Path)
    build(**vars(cli.parse_args()))
