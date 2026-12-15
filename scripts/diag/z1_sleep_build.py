"""Package the one-second UI and battery-only s2idle on the interactive boot."""
import sys
from pathlib import Path
from z1_interactive import sha, split_boot, contents, cpio, change_end, make_image, require, repack, replace_once

IDLE = """
# Existing two-second guard owns scheduling. First try after ~30s of blank,
# retry at most every five minutes. Never force a suspend from userspace.
schedule_idle() {
    if [ "$_display" != blank ] || [ "$_ac_online" != 0 ] ||
       [ "$_source" != battery ] || [ "$_healthy" != 1 ] ||
       [ "$_offline_low" != 0 ] || [ "$_vbat" -lt 3800000 ]; then
        _idle_ticks=0
        return
    fi
    _idle_ticks=$((${_idle_ticks:-0} + 1))
    if [ "$_idle_ticks" -eq 16 ]; then
        setprop ctl.start z1_sleep_probe
    elif [ "$_idle_ticks" -ge 150 ]; then
        _idle_ticks=0
    fi
}
"""


def build(base, products, dest):
    raw = base.read_bytes()
    require(sha(raw) == 'adb816ec6496f47abc6c3ea806d281114cbeee3fc965cbe3aa1612c1bde822c6', 'base')
    hdr, kh, old, dt, root = split_boot(raw)
    files = contents(*cpio(root))
    rc = replace_once(files['init.z1.rc'].decode(), '# Explicit lab test only.',
                      '# Guarded battery-only sleep after sustained blank.')
    guard = replace_once(files['z1_pm_guard.sh'].decode(), 'run_load_guard() {', IDLE+'\nrun_load_guard() {')
    guard = replace_once(guard, '            check_shutdown\n', '            check_shutdown\n            schedule_idle\n')
    guard = replace_once(guard, '# Keep suspend blocked pending charger watchdog and PMIC wake tests.',
                         '# Only the guarded s2idle helper may release z1diag.')
    edits = {'init.z1.rc':rc.encode(), 'z1_pm_guard.sh':guard.encode(),
             'z1_art_select.sh':b'#!/system/bin/sh\nexec /z1artwatch\n'}
    for name in ('z1data','z1_sleep_probe'):
        edits[name] = (products/name).read_bytes()
        require(edits[name] != files[name], name)
    dest.mkdir()
    new = repack(root,dest,edits,{'z1artwatch':(0o100755,(products/'z1artwatch').read_bytes())})
    dtb,end = change_end(dt,root,new)
    (dest/'mt6572-z1.dtb').write_bytes(dtb)
    kernel = (products/'zImage').read_bytes()
    require(kernel != old,'unmodified kernel')
    image = make_image(hdr,kh,kernel,dtb,new)
    path = dest/'boot.img'
    path.write_bytes(image)
    require(split_boot(path.read_bytes())[2:] == (kernel, dtb, new),'readback')
    (dest/'SHA256SUMS').write_text(sha(image)+'  boot.img\n')
    print(path, len(image), hex(end), sha(image))


if __name__ == '__main__':
    build(*map(Path,sys.argv[1:]))
