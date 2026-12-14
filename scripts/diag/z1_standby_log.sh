# Run inside the existing two-second guard. No separate wake timer.
_standby_dir=/data/z1standby
# Android 9 init lacks the rename action. Rotate once per boot.
if [ -d "$_standby_dir" ] && [ ! -L "$_standby_dir" ]; then
    (
        umask 027
        cd "$_standby_dir" || exit 0
        [ ! -L boot_id ] && [ ! -L current.log ] && [ ! -L previous.log ] || exit 0
        read -r boot < /proc/sys/kernel/random/boot_id || exit 0
        old=
        if [ -f boot_id ]; then read -r old < boot_id; fi
        if [ -n "$boot" ] && [ "$old" != "$boot" ]; then
            if [ -f current.log ]; then mv -f current.log previous.log || exit 0; fi
            echo "$boot" > boot_id
        fi
    ) 2>/dev/null || :
fi
_standby_ticks=0
_standby_rows=0
_standby_last=
standby_sample() {
    [ -d "$_standby_dir" ] && [ ! -L "$_standby_dir" ] || return 0
    _event=$1
    if [ "$_event" = tick ]; then
        if [ "$_standby_last" = "$_display/$_ac_online" ] && [ "$_standby_ticks" -gt 1 ]; then
            _standby_ticks=$((_standby_ticks - 1))
            return 0
        fi
        [ "$_standby_rows" -lt 1000 ] || return 0
        _standby_ticks=150
        _standby_last=$_display/$_ac_online
    fi
    _standby_rows=$((_standby_rows + 1))
    (
        umask 027
        cd "$_standby_dir" || exit 0
        [ ! -L current.log ] || exit 0
        read -r up idle < /proc/uptime || exit 0
        read -r soc < "$_battery/capacity" || soc=na
        read -r ok < /sys/power/suspend_stats/success || ok=na
        read -r fail < /sys/power/suspend_stats/fail || fail=na
        read -r gpu < /sys/class/devfreq/13010000.gpu/device/power/runtime_status || gpu=na
        echo "up=$up idle=$idle event=$_event screen=$_display usb=$_ac_online uv=$_vbat soc=$soc applied=$_applied gpu=$gpu suspend=$ok fail=$fail" >> current.log
    ) 2>/dev/null || :
}
