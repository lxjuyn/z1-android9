"""Add the charger QoS handshake to the verified Z1 sleep boot."""
from pathlib import Path
import sys

from z1_interactive import (sha, split_boot, contents, cpio, change_end, make_image,
                            require, repack, replace_once)


def build(base, zimage, dest):
    raw = base.read_bytes()
    require(sha(raw) == 'f75b92ed3a787bb2f2974d4a7a1e5fd79c482397f5208587325a5a19e31fd478', 'base')
    hdr, kh, old, dt, root = split_boot(raw)
    files = contents(*cpio(root))
    guard = replace_once(files['z1_pm_guard.sh'].decode(),
                         '    _die= _pmic= _elapsed=', '''    # No driver permission, no boost. A QoS cap may still override this.
    case " $_diag " in
        *" cpu_budget_khz=1300000 "*) ;;
        *) return 1 ;;
    esac
    _die= _pmic= _elapsed=''')
    guard = replace_once(guard, '        _standby_last=$_display/$_ac_online',
                         '        _standby_last=$_display/$_ac_online/$_source/$_applied')
    guard = replace_once(guard, '"$_standby_last" = "$_display/$_ac_online"',
                         '"$_standby_last" = "$_display/$_ac_online/$_source/$_applied"')
    guard = replace_once(guard, ' applied=$_applied gpu=$gpu',
                         ' source=$_source applied=$_applied gpu=$gpu')
    # A logcat/awk failure must not take down the separate bounded snapshots.
    log = replace_once(files['z1_logpersist.sh'].decode(),
                       'if ! kill -0 "$writer" 2>/dev/null; then',
                       'if [ -n "$writer" ] && ! kill -0 "$writer" 2>/dev/null; then')
    log = replace_once(log, '            wait "$writer" 2>/dev/null\n            exit 1',
                       '''            wait "$writer" 2>/dev/null
            echo "log stream exited rc=$?" >> "state.$slot"
            writer=''')
    dest.mkdir()
    new = repack(root, dest, {'z1_pm_guard.sh':guard.encode(),
                              'z1_logpersist.sh':log.encode()}, {})
    dtb, end = change_end(dt, root, new)
    (dest/'mt6572-z1.dtb').write_bytes(dtb)
    kernel = zimage.read_bytes()
    require(kernel != old, 'old kernel')
    image = make_image(hdr, kh, kernel, dtb, new)
    require(len(image) <= 6*1024*1024 and image.startswith(b'ANDROID!'), 'layout')
    path = dest/'boot.img'
    path.write_bytes(image)
    require(split_boot(path.read_bytes())[2:] == (kernel, dtb, new), 'payload')
    (dest/'SHA256SUMS').write_text(sha(image)+'  boot.img\n')
    print(path, len(image), hex(end), sha(image))


if __name__ == '__main__':
    build(*map(Path, sys.argv[1:]))
