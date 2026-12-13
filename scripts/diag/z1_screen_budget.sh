# HWC uses a separate blank gate. Brightness may stay positive while off.
# Debounce OFF only. A missing or unreadable gate must not pin a waking UI.
screen_budget() {
    _gate=/sys/class/leds/lcd-backlight/display_blank
    if [ "$_phase" = desktop ] && [ -r "$_gate" ] &&
       IFS= read -r _blank < "$_gate" && [ "$_blank" = 1 ]; then
        if [ "$_off_ticks" -lt 2 ]; then _off_ticks=$((_off_ticks + 1)); fi
    else
        _off_ticks=0
    fi
    _display=active
    if [ "$_off_ticks" -ge 2 ]; then
        _display=blank
        if [ "$_max" -gt 806000 ]; then _max=806000; fi
        _poll=50
    fi
    if [ "$_display" != "$_last_display" ]; then
        log "display=$_display cpu_limit=$_max gpu_poll=$_poll"
        _last_display=$_display
    fi
}
