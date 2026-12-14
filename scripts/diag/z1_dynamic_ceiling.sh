# Source text embedded in the boot guard. Only schedutil chooses actual rates.
headroom_ok() {
    [ "$_phase" = desktop ] && [ "$_display" = active ] && [ "$_off_ticks" = 0 ] &&
        [ "$_next_mode" = battery_high ] && [ "$_max" = 1001000 ] &&
        [ "$_source" = charging ] && [ "$_stable" -ge 4 ] &&
        [ "$_vbat" -ge 3850000 ] && [ "$_vbat" -lt 4150000 ] || return 1
    case " $_diag " in
        *" calibrated=1 "*" esr_grade=good two_wire=0 "*) ;;
        *) return 1 ;;
    esac
    _die= _pmic= _elapsed=
    for _pair in $_diag; do
        case $_pair in
            cpu_mc=*) _die=${_pair#*=} ;;
            pmic_mc=*) _pmic=${_pair#*=} ;;
            charge_ms=*) _elapsed=${_pair#*=} ;;
        esac
    done
    IFS= read -r _ntc < "$_usb/temp" || return 1
    for _val in "$_ntc" "$_die" "$_pmic" "$_elapsed"; do
        case $_val in ''|*[!0-9]*|0*|??????????*) return 1 ;; esac
    done
    [ "$_ntc" -gt 120 ] && [ "$_ntc" -lt 350 ] &&
        [ "$_die" -lt 55000 ] && [ "$_pmic" -lt 48000 ] &&
        [ "$_elapsed" -gt "$_last_charge_ms" ]
}
dynamic_ceiling() {
    if headroom_ok; then
        _last_charge_ms=$_elapsed
        if [ "$_good_ticks" -lt 4 ]; then _good_ticks=$((_good_ticks+1)); fi
        case $_good_ticks in
            2|3) _max=1209000 ;;
            4) _max=1300000 ;;
        esac
    else
        _good_ticks=0
        if [ "$_ac_online" = 0 ]; then _last_charge_ms=0; fi
    fi
}
