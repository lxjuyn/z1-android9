# Added to the reset probe. No restart, debug property or settings writes.
trace_framework() {
    src=$1
    awk -v src="$src" '
        tolower($0) ~ /password|passwd|passphrase|authorization|bearer |token|cookie|private.key|secret|api.key|[?&]key=|[[:space:]]psk=|\/data\/(user|data)\// {next}
        /FATAL EXCEPTION IN SYSTEM PROCESS|FATAL EXCEPTION: system_server|system_server.*(died|killed|signal)|System server process .*has died|WATCHDOG KILLING|Zygote.*(exited|signal|died)|Fatal signal .*system_server|Abort message:|Failed to start service|SystemServer.*(Exception|Error)|AndroidRuntime.*(Exception|Error|Caused by:)|[[:space:]]at com.android.server\.|\[z1(data|artwatch|cover)\]/ {
            if (seen[$0]++) next
            printf "<5>[z1fw-%s] %.220s\n",src,$0
            fflush()
            if (++n >= 72) exit
        }' >&3
}
(
    # The launcher can be visible well before the first framework failure.
    timeout 660 logcat -b crash -b system -b main -v brief AndroidRuntime:E Watchdog:E Zygote:E Zygote64:E SystemServer:E ActivityManager:W libc:F DEBUG:F '*:S' 2>/dev/null |
        trace_framework live
) &
(
    for delay in 45 60 60 90 120; do
        sleep "$delay"
        row="[z1fw-state]"
        for key in sys.boot_completed init.svc.zygote init.svc.surfaceflinger init.svc.adbd sys.usb.config sys.usb.state sys.z1.ffs.mounted init.svc.z1_logpersist init.svc.z1_ime_default; do
            row="$row $key=$(getprop "$key")"
        done
        sample design "$bat/charge_full_design"
        sample temp "$bat/temp"
        sample blank /sys/class/leds/lcd-backlight/display_blank
        printf '<5>%s\n' "$row" >&3
    done
) &
