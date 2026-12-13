#!/system/bin/sh
# Both ZIPs include the ordinary 20s transition. Never restart during exit.
PATH=/system/bin
export PATH
booting() {
    [ "$(getprop service.bootanim.exit)" != 1 ] &&
        [ "$(getprop sys.boot_completed)" != 1 ] &&
        [ -z "$(getprop sys.powerctl)" ]
}
[ -s /dev/z1normal.zip ] && [ -s /dev/z1opt.zip ] || exit 0
movie=normal
while booting; do
    next=normal
    pids=$(pidof dex2oat dex2oatd patchoat 2>/dev/null)
    [ -n "$pids" ] && next=opt
    if [ "$next" != "$movie" ] && booting; then
        ln -s "/dev/z1$next.zip" /dev/z1next || exit 1
        mv -f /dev/z1next /dev/z1cover.zip || exit 1
        movie=$next
        printf '<6>[z1artwatch] movie=%s compiler=%s\n' "$movie" "$pids" >/dev/kmsg
        if [ "$(getprop init.svc.bootanim)" = running ] && booting; then
            setprop ctl.restart bootanim || exit 1
        fi
    fi
    sleep 1
done
