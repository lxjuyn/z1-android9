"""Power-only boot and optional matched VCN28 boot/system. Input OC-pause boot."""
from pathlib import Path
import shutil
import subprocess
import sys
from z1_interactive import (change_end, contents, cpio, make_image, repack,
                            replace_once, require, sha, split_boot)

BASE = '186223268016fd5dc3220c775fe079de54ffa444dcdee3467fefeeb2b9b43be9'
SYSTEM = '84e3c92c56fa94fad1c115b647567e37d053ad55008a8af4b197c6a3c76d8c8f'
OLD = 'd25d9af3d6af23ddbfc580f2edb49aa5147573f97adad8b02970f77b72ae8fad'
NEW = '7076884543862001a98e272bf7bbea7ad3faaf8170a70dfc1d9042db059308f1'

VERIFY = '''
fault_stopped() {
    IFS= read -r _confirm < "$_usb/charge_diag" || return 1
    case " $_confirm " in
        *" online=1 charging=0 pending=0 faults=0x"[1-9a-f]*" error=0 "*) ;;
        *) return 1 ;;
    esac
    IFS= read -r _us < "$_usb/status" && [ "$_us" = "Not charging" ]
}

check_shutdown() {
    _low_kind=none
    if [ "$_offline_low" = 1 ]; then
        _low_kind=battery
    elif [ "$_source" = fault ] && [ "$_ac_online" = 1 ] &&
         [ "$_valid" = 1 ] && [ "$_vbat" -lt 3350000 ] && fault_stopped; then
        _low_kind=stopped
    fi
    if [ "$_low_kind" != "$_last_low_kind" ]; then
        _low_count=0 _critical_count=0
        _last_low_kind=$_low_kind
    fi
    if [ "$_low_kind" = none ]; then
'''
CONFIRM = '''
        if [ "$_low_kind" = stopped ]; then
            [ "$_critical_count" -ge 5 ] || return
            if ! read_battery || [ "$_vbat" -ge 3350000 ] ||
               ! fault_stopped || ! IFS= read -r _online_now < "$_usb/online" ||
               [ "$_online_now" != 1 ]; then
                _low_count=0 _critical_count=0
                return
            fi
        elif ! _online_now=$(cat "$_usb/online" 2>/dev/null) || [ "$_online_now" != 0 ]; then
'''
FRAMES = r"""
        /F[\/ ]DEBUG/ && /pid: .*tid: .*name: / {
            native=($0 ~ />>> (\/system\/bin\/surfaceflinger|system_server|\/vendor\/bin\/hw\/android\.hardware\.[A-Za-z0-9.@_-]+) <<</)
            if (native && ++crashes<=6) {
                proc=$0
                sub(/^.*>>> /,"",proc)
                sub(/ <<<.*$/,"",proc)
                printf "<5>[z1native-%s] %s\n",src,proc
                fflush()
            }
        }
        native && crashes<=6 && /F[\/ ]DEBUG/ {
            if (match($0,/signal [0-9]+ \([A-Z]+\)/) ||
                match($0,/#0[0-4] pc [[:xdigit:]]+[ ]+\/(system|vendor)\/[a-zA-Z0-9_@.\/-]+/)) {
                printf "<5>[z1native-%s] %s\n",src,substr($0,RSTART,RLENGTH)
                fflush()
            }
        }
"""


def guard(text):
    text = replace_once(text, 'check_shutdown() {\n    if [ "$_offline_low" = 0 ]; then\n', VERIFY)
    text = replace_once(text, '        if ! _online_now=$(cat "$_usb/online" 2>/dev/null) || [ "$_online_now" != 0 ]; then\n', CONFIRM)
    text = replace_once(text, '        _fault_seen=0\n', '        _fault_seen=0 _fault_clear=0\n')
    return replace_once(text, 'if [ "$_health" = "Over current" ]; then _fault_seen=1; fi',
                        '''if [ "$_health" = "Over current" ]; then
            _fault_seen=1
        fi
        if [ "$_fault_seen" = 1 ] && [ "$_source" = charging ] && [ "$_healthy" = 1 ]; then
            if [ "$_fault_clear" = 1 ]; then
                _fault_seen=0 _fault_clear=0
            else
                _fault_clear=1
            fi
        else
            _fault_clear=0
        fi''')


def upgrade(text):
    require(text.count(OLD) == 2, 'unexpected WMT gates')
    return text.replace(OLD, NEW)


def system_image(base, module, dest):
    require(sha(base.read_bytes()) == SYSTEM and sha(module.read_bytes()) == NEW, 'system inputs')
    dst = dest/'system.img'
    shutil.copyfile(base, dst)

    def debug(cmd, write=False):
        return subprocess.check_output(['debugfs']+(['-w'] if write else [])+['-R', cmd, dst],
                                       stderr=subprocess.DEVNULL)
    require(b'Block size:               4096' in debug('stats'), 'system block size')
    script = '/bin/z1_linux7_radio_init.sh'
    ko = '/lib/modules/z1-radio/mtk_stp_wmt_soc.ko'
    require(sha(debug('cat '+ko)) == OLD, 'unexpected driver')
    for path, data in [(script, upgrade(debug('cat '+script).decode()).encode()),
                       (ko, module.read_bytes())]:
        meta = debug('stat '+path)
        blocks = list(map(int, debug('blocks '+path).split()))
        require(len(blocks) == (len(data)+4095)//4096 and len(set(blocks)) == len(blocks)
                and b'Type: regular' in meta and b'security.selinux' in meta, 'unexpected extents')
        # Same allocated blocks. Preserve ownership, mode and SELinux attributes.
        with dst.open('r+b') as out:
            for index, block in enumerate(blocks):
                out.seek(block*4096)
                out.write(data[index*4096:(index+1)*4096].ljust(4096, b'\0'))
        debug(f'set_inode_field {path} size {len(data)}', True)
        updated = debug('stat '+path)
        require(meta.splitlines()[0] == updated.splitlines()[0] and
                meta.split(b'Extended attributes:')[1] == updated.split(b'Extended attributes:')[1]
                and debug('cat '+path) == data, 'system verification')
    subprocess.run(['e2fsck', '-fn', dst], check=True)
    return sha(dst.read_bytes())


def build(base, kernel, dest, *pair):
    raw = base.read_bytes()
    require(sha(raw) == BASE, 'OC pause base')
    hdr, kh, old, dt, root = split_boot(raw)
    files = contents(*cpio(root))
    dest.mkdir()
    edits = {'z1_pm_guard.sh': guard(files['z1_pm_guard.sh'].decode()).encode()}
    for name in ('z1_logpersist.sh', 'z1_reset_probe.sh'):
        marker = '        /FATAL EXCEPTION IN SYSTEM PROCESS'
        edits[name] = replace_once(files[name].decode(), marker, FRAMES+marker).encode()
    if pair:
        k = 'z1_linux7_radio_init.sh'
        edits[k] = upgrade(files[k].decode()).encode()
    new = repack(root, dest, edits, {})
    dtb, end = change_end(dt, root, new)
    (dest/'mt6572-z1.dtb').write_bytes(dtb)
    zimage = kernel.read_bytes()
    require(zimage != old, 'unchanged kernel')
    image = make_image(hdr, kh, zimage, dtb, new)
    require(len(image) <= 6*1024*1024 and image.startswith(b'ANDROID!'), 'layout')
    path = dest/'boot.img'
    path.write_bytes(image)
    require(split_boot(path.read_bytes())[2:] == (zimage, dtb, new), 'payload')
    checks = sha(image)+'  boot.img\n'
    if pair:
        checks += system_image(*pair, dest)+'  system.img\n'
    (dest/'SHA256SUMS').write_text(checks)
    print(path, len(image), hex(end), checks)


if __name__ == '__main__':
    build(*map(Path, sys.argv[1:]))
