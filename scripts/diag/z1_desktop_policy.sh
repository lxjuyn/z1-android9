# Sourced into the diagnostic power guard by z1_desktop_build.py.
# CPU/GPU policy only. Do not change the charger or the shutdown counters.
select_load() {
    _next_mode=battery_safe
    _offline_low=0
    _source=unknown
    _healthy=0
    _valid=0
    if [ "$_dummy_boot" = 0 ] &&
       _charge_mode=$(cat "$_usb/charge_mode" 2>/dev/null) &&
       valid_charge_mode "$_charge_mode"; then
        if [ "$_phase" = desktop ]; then sync_charge_mode; fi
        if read_battery; then
            _valid=1
            case $_ac_online in
                0)
                    _source=battery
                    _healthy=1
                    if [ "$_vbat" -lt 3450000 ]; then _offline_low=1; fi ;;
                1)
                    _source=paused
                    # usb/status alone also reports Charging during RELAX.
                    if IFS= read -r _diag < "$_usb/charge_diag" &&
                       [ "$(cat "$_usb/health" 2>/dev/null)" = Good ] &&
                       [ "$(cat "$_usb/status" 2>/dev/null)" = Charging ]; then
                        case " $_diag " in
                            *" online=1 charging=1 pending=0 faults=0 error=0 last_policy=charging "*" valid=1 "*|\
                            *" online=1 charging=1 pending=0 faults=0x0 error=0 last_policy=charging "*" valid=1 "*)
                                _source=charging
                                _healthy=1 ;;
                        esac
                    fi ;;
            esac
        fi
    fi

    # Discard the previous stability window after unplug, pause or fast sag.
    if [ "$_valid" = 0 ]; then
        _stable=0
        _prev_uv=0
        _prev_source=unknown
        if [ "$_z1_pm_mode" = battery_low ] || [ "$_z1_pm_mode" = init ]; then _next_mode=battery_low; fi
        return
    fi
    if [ "$_vbat" -lt 3680000 ] || [ "$_healthy" != 1 ] || [ "$_source" != "$_prev_source" ] ||
       [ $((_prev_uv - _vbat)) -ge 150000 ]; then
        _stable=0
    elif [ "$_stable" -lt 6 ]; then
        _stable=$((_stable + 1))
    fi
    _prev_source=$_source
    _prev_uv=$_vbat
    if [ "$_vbat" -lt 3620000 ] ||
       { [ "$_z1_pm_mode" = battery_low ] && [ "$_vbat" -lt 3670000 ]; }; then
        _stable=0
        _next_mode=battery_low
        return
    fi
    if [ "$_phase" = boot ] || [ "$_stable" -lt 2 ]; then return; fi
    if [ "$_source" = charging ]; then
        if [ "$_phase" = desktop ] && [ "$_desktop_ticks" -ge 4 ] &&
           [ "$_stable" -ge 4 ] && [ "$_vbat" -lt 4200000 ] &&
           { [ "$_z1_pm_mode" = battery_high ] || [ "$_z1_pm_mode" = ac_boost ]; } &&
           { [ "$_vbat" -ge 3850000 ] ||
             { [ "$_z1_pm_mode" = ac_boost ] && [ "$_vbat" -ge 3780000 ]; }; }; then
            _next_mode=ac_boost
        elif [ "$_vbat" -ge 3750000 ] ||
             { [ "$_z1_pm_mode" = battery_high ] && [ "$_vbat" -ge 3680000 ]; }; then
            _next_mode=battery_high
        fi
    elif [ "$_source" = battery ] &&
         { [ "$_vbat" -ge 3800000 ] ||
           { [ "$_z1_pm_mode" = battery_high ] && [ "$_vbat" -ge 3750000 ]; }; }; then
        _next_mode=battery_high
    fi
}

run_load_guard() {
    _stable=0
    _prev_uv=0
    _prev_source=unknown
    _desktop_ticks=0
    _phase=boot
    _last_phase=
    _applied=
    while true; do
        if [ "$_phase" != desktop ]; then
            if [ "$(/system/bin/getprop sys.boot_completed)" = 1 ]; then
                _phase=desktop
            elif [ "$(/system/bin/getprop service.bootanim.exit)" = 1 ]; then
                _phase=transition
            else
                _phase=boot
            fi
        fi
        if [ "$_phase" = desktop ] && [ "$_desktop_ticks" -lt 4 ]; then
            _desktop_ticks=$((_desktop_ticks + 1))
        fi
        _ac_online=$(cat "$_usb/online" 2>/dev/null) || _ac_online=unknown
        _vbat=unknown
        select_load
        case $_next_mode in
            battery_low) _max=598000; _poll=50 ;;
            battery_high) _max=1001000; _poll=15 ;;
            ac_boost) _max=1300000; _poll=15 ;;
            *) _max=806000; _poll=25 ;;
        esac
        # Keep devfreq dynamic but responsive at the desktop boundary.
        if [ "$_phase" != boot ] && [ "$_next_mode" = battery_safe ]; then _poll=15; fi
        if [ "$_phase" = boot ]; then
            # Respect any lower ceiling imposed during staging.
            if IFS= read -r _existing < /sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq &&
               [ "$_existing" = 598000 ]; then _max=598000; fi
        fi
        if [ "$_applied" != "$_max/$_poll" ]; then
            if set_cpu_max "$_max" && set_gpu_poll "$_poll"; then
                _applied="$_max/$_poll"
            else
                _applied=
            fi
        fi
        if [ "$_last_phase" != "$_phase" ] || [ "$_next_mode" != "$_z1_pm_mode" ] ||
           [ -z "$_applied" ]; then
            log "phase=$_phase power=$_next_mode source=$_source vbat=$_vbat applied=$_applied"
        fi
        _last_phase=$_phase
        _z1_pm_mode=$_next_mode
        if [ "$_phase" != boot ] && [ "$_stable" -ge 2 ] && [ -n "$_applied" ] &&
           [ "$_next_mode" != battery_low ] && [ -w /sys/devices/system/cpu/cpu1/online ] &&
           [ "$(cat /sys/devices/system/cpu/cpu1/online 2>/dev/null)" = 0 ]; then
            checked_write /sys/devices/system/cpu/cpu1/online 1 || true
        fi
        if [ "$_phase" = desktop ]; then
            apply_bcl_audio_bl
            check_shutdown
            sleep 2
        else
            sleep 1
        fi
    done
}
