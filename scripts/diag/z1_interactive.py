"""Build a boot-only trial for the Z1 preoptimized Pie system."""
from pathlib import Path
import hashlib
import subprocess
import sys

from z1_art_data import repack
from z1_prepare_recovery_boot import cpio, contents, dt_read, make_image, replace_once, require, split_boot
from z1_reset_trials import change_end


def sha(data):
    return hashlib.sha256(data).hexdigest()


def changes(files, system):
    def system_script(name, digest):
        raw = subprocess.check_output(['debugfs','-R','cat '+name,system])
        require(sha(raw) == digest, name)
        return raw.decode()

    touch = system_script('/bin/z1_touch_load.sh',
        '44dd2e81fec26b09d5afef70b6fc7224fbf8486fe461cd42b2450b1aae8e3394')
    audio = system_script('/vendor/bin/z1_audio_route.sh',
        'fd3ec4278a45fd3596187c33851b332634755361e523675404e4aa94d35d848d')
    # Preserve the original fallback if early input registration failed.
    touch = replace_once(touch, '#!/system/bin/sh\n', '''#!/system/bin/sh
if [ -d /sys/module/z1_cst836u ]; then
    for input in /sys/class/input/input*/name; do
        if IFS= read -r name < "$input" && [ "$name" = z1_cst836u ]; then exit 0; fi
    done
fi
''')
    # Keep all mixer writes in order. Omit debug dumps after successful setup.
    audio = replace_once(audio, 'count=$(tinymix', '[ "$failures" -eq 0 ] && exit 0\ncount=$(tinymix')
    audio = replace_once(audio, '    log "set [', '    [ "$rc" -eq 0 ] || log "set [')
    rc = replace_once(files['init.z1.rc'].decode(), '    start z1_load_guard\n', '''    mount none /z1_touch_retry.sh /system/bin/z1_touch_load.sh bind
    mount none /z1_audio_quiet.sh /system/vendor/bin/z1_audio_route.sh bind
    start z1_load_guard
''')
    # Warm only the two read-only files. Never start HOME or unlock users.
    rc += """
on property:z1stage.status=ready
    start z1_home_cache

service z1_home_cache /system/bin/sh /z1_home_cache.sh
    disabled
    oneshot
    priority 15
    user system
    group system
    seclabel u:r:init:s0
"""
    warm = """#!/system/bin/sh
p=/system/priv-app/Trebuchet
sleep 22
[ "$(getprop sys.boot_completed)" != 1 ] || exit 0
for f in "$p/oat/arm/Trebuchet.odex" "$p/Trebuchet.apk"; do
    [ -r "$f" ] || continue
    [ "$(getprop service.bootanim.exit)" != 1 ] || break
    dd if="$f" of=/dev/null bs=65536 count=96 2>/dev/null
done
"""
    early = replace_once(files['z1_touch_load.sh'].decode(), 'poll_ms=10 ', 'poll_ms=10 log_raw=0 ')
    guard = replace_once(files['z1_pm_guard.sh'].decode(), '    if [ "$_display" != "$_last_display" ]; then',
                         '''    # Poll less often on blank. Keep checking the actual parameter so
    # a failed write or a reloaded touch module recovers on the next pass.
    _touch=/sys/module/z1_cst836u/parameters/poll_ms
    _interval=10
    if [ "$_display" = blank ]; then _interval=60; fi
    if [ -w "$_touch" ] && IFS= read -r _cur < "$_touch" && [ "$_cur" != "$_interval" ]; then
        checked_write "$_touch" "$_interval" || :
    fi
    if [ "$_display" != "$_last_display" ]; then''')
    guard = replace_once(guard, '_standby_ticks=150', '''_standby_ticks=150
        if [ "$_display" = blank ]; then _standby_ticks=450; fi''')
    # Idle GPU earlier only after the panel has been confirmed blank.
    guard = replace_once(guard, '        _last_display=$_display', '''        _delay=5000
        if [ "$_display" = blank ]; then _delay=1000; fi
        for _gpu_pm in /sys/class/devfreq/*13010000*/device/power/autosuspend_delay_ms; do
            if [ -w "$_gpu_pm" ]; then checked_write "$_gpu_pm" "$_delay" || :; fi
        done
        _last_display=$_display''')
    edits = {'init.z1.rc':rc.encode(), 'z1_pm_guard.sh':guard.encode(),
             'z1_touch_load.sh':early.encode()}
    extra = {name:(0o100755, body.encode()) for name, body in
             [('z1_touch_retry.sh',touch), ('z1_audio_quiet.sh',audio), ('z1_home_cache.sh',warm)]}
    return edits, extra


def build(base, system, products, dest):
    raw = base.read_bytes()
    require(sha(raw) == '9b99a8b6703301c1f6aac6035d8c56c499ae765dd704a9aa7fd138ee85ea2f4a','base')
    with system.open('rb') as src:
        require(hashlib.file_digest(src,'sha256').hexdigest() ==
                '84e3c92c56fa94fad1c115b647567e37d053ad55008a8af4b197c6a3c76d8c8f','system')
    hdr, kh, old, dt, root = split_boot(raw)
    files = contents(*cpio(root))
    edits, extra = changes(files, system)
    dest.mkdir()
    module = 'z1_pwm1_backlight.ko'
    before = dest / ('old_'+module)
    before.write_bytes(files[module])
    for cmd in (['modinfo','-F','vermagic'],['modinfo','-F','alias'],['arm-linux-gnueabihf-nm','-u']):
        expected = subprocess.check_output([*cmd, before])
        require(expected and expected == subprocess.check_output([*cmd,products/module]), str(cmd))
    before.unlink()
    for name in (module,'z1data'):
        edits[name] = (products/name).read_bytes()
        require(edits[name] != files[name],name)
    rebuilt = repack(root,dest,edits,extra)
    dtb,end = change_end(dt,root,rebuilt)
    target = dest/'mt6572-z1.dtb'
    target.write_bytes(dtb)
    require(int(dt_read(target,'/battery_data','charge-full-design-microamp-hours'),16)==1200000,'capacity')
    kernel = (products/'zImage').read_bytes()
    require(old != kernel, 'unchanged kernel')
    img = make_image(hdr,kh,kernel,dtb,rebuilt)
    path = dest/'boot.img'
    path.write_bytes(img)
    require(split_boot(path.read_bytes())[2:] == (kernel, dtb, rebuilt),'readback')
    (dest/'SHA256SUMS').write_text(sha(img)+'  boot.img\n')
    print(path,len(img),hex(end),sha(img))


if __name__ == '__main__':
    build(*map(Path,sys.argv[1:]))
