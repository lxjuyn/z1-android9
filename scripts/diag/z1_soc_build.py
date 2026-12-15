"""Boot-only Z1 trial for the 1200 mAh OAM and independent sag guard."""
from pathlib import Path
import sys

from z1_interactive import (sha, split_boot, contents, cpio, change_end, make_image,
                            require, repack, replace_once)


SAG = r'''
# One owner for the user max request. Never raise a pre-existing lower cap.
sag_budget() {
    _node=/sys/class/devfreq/13010000.gpu/max_freq
    if [ "$_valid" = 1 ]; then
        if [ "$_vbat" -lt 3580000 ] ||
           { [ "$_vbat" -lt 3650000 ] && [ "$((${_sag_prev:-0} - _vbat))" -ge 150000 ]; }; then
            if [ "${_sag:-0}" != 1 ]; then
                log "sag previous=${_sag_prev:-0} now=$_vbat source=$_source"
            fi
            _sag=1 _good_ticks=0 _stable=0 _recover=0
        elif [ "${_sag:-0}" = 1 ]; then
            if [ "$_vbat" -ge 3620000 ]; then
                _recover=$((_recover+1))
                if [ "$_recover" -ge 2 ]; then _sag=0; fi
            else
                _recover=0
            fi
        fi
        _sag_prev=$_vbat
    else
        _recover=0 _sag_prev=0
    fi
    if [ "${_sag:-0}" = 1 ]; then
        _max=598000 _poll=50 _good_ticks=0 _stable=0
        if [ "${_gpu_capped:-0}" = 0 ] && [ -w "$_node" ] &&
           IFS= read -r _prior < "$_node" && [ "$_prior" = 416000000 ]; then
            if printf '26000000\n' > "$_node" 2>/dev/null; then
                _gpu_capped=1
                log "sag gpu request=26000000"
            fi
        fi
    elif [ "${_gpu_capped:-0}" = 1 ] &&
         IFS= read -r _prior 2>/dev/null < "$_node"; then
        if [ "$_prior" != 26000000 ]; then
            _gpu_capped=0
        elif printf '0\n' > "$_node" 2>/dev/null; then
            _gpu_capped=0
            log "sag gpu request released"
        fi
    fi
    return 0
}
'''


def build(base, zimage, dest):
    raw = base.read_bytes()
    require(sha(raw) == '26351458e227130df1ace09af97c069c2ff7ca7f359bcabd9dfae2b8b9b4dec6', 'base')
    hdr, kh, old, dt, root = split_boot(raw)
    files = contents(*cpio(root))
    guard = replace_once(files['z1_pm_guard.sh'].decode(), 'run_load_guard() {',
                         SAG + '\nrun_load_guard() {')
    guard = replace_once(guard, '        dynamic_ceiling\n', '        dynamic_ceiling\n        sag_budget\n')
    dest.mkdir()
    (dest/'z1_logpersist.sh').write_bytes(files['z1_logpersist.sh'])
    new = repack(root, dest, {'z1_pm_guard.sh': guard.encode()}, {})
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
