#!/system/bin/sh
# /oem/media/bootanimation.zip points here via an immutable ramdisk link.
# Never replace an animation that BootAnimation already has mapped.
PATH=/system/bin
export PATH
opt=/system/media/bootanimation-optimizing.zip
active=/dev/z1art/active.zip
note() {
    printf '<6>[z1artwatch] %s\n' "$*" >/dev/kmsg 2>/dev/null
    log -t z1artwatch "$*" 2>/dev/null
}
booting() {
    [ "$(getprop sys.boot_completed)" != 1 ] &&
        [ "$(getprop service.bootanim.exit)" != 1 ] &&
        [ -z "$(getprop sys.powerctl)" ]
}
switch_movie() {
    if [ "$1" = optimizing ]; then
        ln -s "$opt" "$active" || return 1
    else
        rm -f "$active" || return 1
    fi
    note "movie=$1"
    # If SurfaceFlinger hasn't started bootanim yet, it will pick up the link.
    if [ "$(getprop init.svc.bootanim)" = running ] && booting; then
        setprop ctl.restart bootanim || note "animation restart failed"
    fi
}
[ -s "$opt" ] && [ -d /dev/z1art ] || exit 0
shown=0
idle=0
while booting; do
    # One switch per boot. A gap between packages is not completion.
    if pids=$(pidof dex2oat dex2oatd patchoat 2>/dev/null) && [ -n "$pids" ]; then
        idle=0
        if [ "$shown" = 0 ]; then
            note "compiler active pid=$pids"
            switch_movie optimizing || exit 1
            shown=1
        fi
    elif [ "$shown" = 1 ]; then
        idle=$((idle + 1))
        if [ "$idle" -ge 12 ]; then
            note "compiler idle; returning to standard animation"
            switch_movie normal
            exit 0
        fi
    fi
    sleep 1
done
if [ "$shown" = 1 ]; then rm -f "$active"; fi
note "watch ended shown=$shown"
