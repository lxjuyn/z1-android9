"""Boot-only Z1 trials. The control and SF trial differ only in the SF property."""
from pathlib import Path
import hashlib
import subprocess
import sys
from z1_framework_build import (change_end, contents, cpio, edit_rootfs, make_image,
                                replace_once, require, split_boot)

BASE = 'bea630865d2f21555caf24b9cc978f3c48ce605a79273d9769eeaa2e591ba21e'


def guard(src):
    # Retain the low-voltage, BCL, screen-off and shutdown paths unchanged.
    start = src.index('        if [ "$_phase" = desktop ] && [ "$_desktop_ticks" -ge 4 ]')
    end = src.index('elif [ "$_vbat" -ge 3750000 ]', start)
    src = src[:start] + '        ' + src[end+2:]
    src = replace_once(src, '            ac_boost) _max=1300000; _poll=15 ;;\n', '')
    src = replace_once(src, '    # Discard the previous stability window', '''    # A latched fault may leave USB online and charge_diag stale.
    # Never use the stale voltage for power decisions or reset the latch.
    if [ "$_ac_online" = 0 ]; then
        _fault_seen=0
    elif [ "$_ac_online" = 1 ]; then
        case " $_diag " in
            *" faults=0 "*|*" faults=0x0 "*) ;;
            *" faults="*) _fault_seen=1 ;;
        esac
        if [ "$_health" = "Over current" ]; then _fault_seen=1; fi
    fi
    if [ "$_fault_seen" = 1 ]; then
        _source=fault
        _healthy=0
        _stable=0
        _prev_source=fault
        _prev_uv=0
        _next_mode=battery_low
        return
    fi
    # Discard the previous stability window''')
    src = replace_once(src, '    _source=unknown\n    _healthy=0',
                       '    _source=unknown\n    _diag= _health=\n    _healthy=0')
    start = src.index('log "input devices:')
    src = src[:start] + src[src.index('exit 0\nfi\nfor d in', start):]
    return src


def movies(src):
    # Ignore brief compiler bursts, including resolution/relocation probes.
    # Once shown, return as soon as no compiler remains. Never loop transitions.
    start = src.index('movie=normal')
    end = src.index('    if [ "$next" !=', start)
    src = src[:start] + '''movie=normal
active=0
while booting; do
    next=normal
    pids=$(pidof dex2oat dex2oatd 2>/dev/null)
    if [ -n "$pids" ]; then
        active=$((active+1))
        if [ "$active" -ge 9 ]; then next=opt; fi
    else
        active=0
    fi
''' + src[end:]
    return replace_once(src, '    fi\n    sleep 1\ndone',
                       '        [ "$movie" != normal ] || exit 0\n    fi\n    sleep 1\ndone')


def changes(files, sf):
    rc = files['init.z1.rc'].decode()
    rc = replace_once(rc, 'service z1_logpersist /system/bin/sh /z1_logpersist.sh\n',
                      'service z1_logpersist /system/bin/sh /z1_logpersist.sh\n    priority 12\n')
    # A brief exit gap used to start a whole VM only to kill it ~600ms later.
    rc = replace_once(rc, '    start z1_starting\n',
                      '    start z1_gap\n')
    rc = replace_once(rc, '    stop z1_starting\n', '''    stop z1_gap
    stop z1_starting

service z1_gap /system/bin/sh -c "sleep 1 && ! getprop sys.boot_completed | grep -qx 1 && setprop ctl.start z1_starting"
    disabled
    oneshot
    user root
    seclabel u:r:init:s0
''')
    log = files['z1_logpersist.sh'].decode()
    log = replace_once(log, 'if (NR % 16 == 0 || $2 != last)', 'if (NR % 16 == 0 || substr($2,1,8) != last)')
    log = replace_once(log, 'last=$2', 'last=substr($2,1,8)')
    log = replace_once(log, '    state >> "state.$slot"', '    if [ $((tick % 5)) -eq 0 ]; then state >> "state.$slot"; fi')
    log = replace_once(log, 'tick % 10', 'tick % 20')
    log = replace_once(log, 'tick % 30', 'tick % 60')
    # Do not recursively replay previous-kernel excerpts into new traces.
    log = replace_once(log, 'if (seen[$0]++) next', 'if (index($0,"[z1fw-prev]") || seen[$0]++) next')
    result = {'init.z1.rc': rc.encode(), 'z1_logpersist.sh': log.encode(),
              'z1_pm_guard.sh': guard(files['z1_pm_guard.sh'].decode()).encode(),
              'z1_art_select.sh': movies(files['z1_art_select.sh'].decode()).encode()}
    if sf:
        result['default.prop'] = replace_once(files['default.prop'].decode(),
            'debug.sf.disable_backpressure=1', 'debug.sf.disable_backpressure=0').encode()
    return result


def dynamic(src):
    extra = Path(__file__).with_name('z1_dynamic_ceiling.sh').read_text()
    src = replace_once(src, 'run_load_guard() {', extra + '\nrun_load_guard() {\n    _good_ticks=0\n    _last_charge_ms=0')
    return replace_once(src, '        screen_budget\n', '        screen_budget\n        dynamic_ceiling\n')


def build(path, out, variant="control"):
    raw = path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == BASE, 'unexpected base')
    h, kh, kernel, dt, root = split_boot(raw)
    files = contents(*cpio(root))
    require(variant in ('control', 'dynamic'), 'unknown variant')
    out.mkdir()
    for sf in (False, True):
        dest = out/('sf' if sf else 'control')
        dest.mkdir()
        edits = changes(files, sf)
        if variant == 'dynamic':
            edits['z1_pm_guard.sh'] = dynamic(edits['z1_pm_guard.sh'].decode()).encode()
        for name, data in edits.items():
            if name.endswith('.sh'):
                subprocess.run(['sh','-n'], input=data, check=True)
            (dest/name).write_bytes(data)
        new = edit_rootfs(root, edits)
        dtb, end = change_end(dt, root, new)
        image = make_image(h, kh, kernel, dtb, new)
        require(len(image) <= 6291456, 'oversize')
        p = dest/'boot.img'
        p.write_bytes(image)
        require(split_boot(p.read_bytes())[2:] == (kernel,dtb,new), 'readback')
        require(contents(*cpio(new)) == {**files,**edits}, 'archive drift')
        digest = hashlib.sha256(image).hexdigest()
        (dest/'SHA256SUMS').write_text(f'{digest}  boot.img\n')
        print(p, len(image), hex(end), digest)


if __name__ == '__main__':
    build(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:])
