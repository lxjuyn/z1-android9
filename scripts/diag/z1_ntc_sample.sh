#!/system/bin/sh
# Read cached driver samples only. Never change charge mode or ADC settings.
i=0
while [ "$i" -lt 18 ]; do
    if IFS= read -r diag < /sys/class/power_supply/usb/charge_diag; then
        printf '<6>[z1ntc] %s\n' "$diag" >/dev/kmsg
    fi
    i=$((i+1))
    sleep 10
done
