#!/system/bin/sh
# Read sysfs in this shell. Missing nodes must not look like zeroes.
exec 3>/dev/kmsg || exit 1
sample() {
    value=na
    if [ -r "$2" ]; then
        IFS= read -r value < "$2" || value=na
    fi
    row="$row $1=$value"
}
cpu=/sys/devices/system/cpu/cpufreq/policy0
gpu=/sys/class/devfreq/13010000.gpu
bat=/sys/class/power_supply/battery
# Stream only selected Android failure tags, without writing to /data.
if [ -x /system/bin/timeout ]; then
    /system/bin/timeout 160 /system/bin/logcat -b system -b main -b crash -v brief \
        ShutdownThread:I BatteryService:W PowerManagerService:W Watchdog:E \
        AndroidRuntime:E 'libc:F' '*:S' 2>/dev/null |
        while IFS= read -r msg; do
            printf '<5>[z1event] %.220s\n' "$msg" >&3
            count=$((count + 1))
            [ "$count" -lt 60 ] || break
        done &
fi
while read -r uptime rest < /proc/uptime && [ "${uptime%%.*}" -lt 180 ]; do
    row="[z1load] t=$uptime"
    sample cpu_khz "$cpu/scaling_cur_freq"
    sample cap_khz "$cpu/scaling_max_freq"
    sample gpu_hz "$gpu/cur_freq"
    sample gpu_max "$gpu/max_freq"
    sample bl /sys/class/leds/lcd-backlight/brightness
    sample soc "$bat/capacity"
    sample online /sys/class/power_supply/usb/online
    # Charger samples are invalid off USB. Only then request an ADC read.
    if [ "$value" != 1 ]; then
        sample voltage_uv "$bat/voltage_now"
    fi
    printf '<5>%s\n' "$row" >&3
    sleep 1
done
