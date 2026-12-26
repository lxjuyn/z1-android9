"""Build Z1 unthrottled charging, smoothness, and s2idle power-saving boot.img.

Based on out/z1_supply_20261215_173541/pair2/boot.img so the VCN28-matched
z1_linux7_radio_init.sh remains identical for the already-flashed system.img.
"""
from pathlib import Path
import subprocess
import sys
import tempfile
from z1_interactive import (change_end, contents, cpio, make_image, repack,
                            replace_once, require, sha, split_boot)

BASE_SHA = '25e89228cbaf5e12afc230d340ac746ddf784930a18af2b496fb5d5bc030bdb9'

OLD_HEADROOM = '''headroom_ok() {
    [ "$_phase" = desktop ] && [ "$_display" = active ] && [ "$_off_ticks" = 0 ] &&
        [ "$_next_mode" = battery_high ] && [ "$_max" = 1001000 ] &&
        [ "$_source" = charging ] && [ "$_stable" -ge 4 ] &&
        [ "$_vbat" -ge 3850000 ] && [ "$_vbat" -lt 4150000 ] || return 1
    case " $_diag " in
        *" calibrated=1 "*" esr_grade=good two_wire=0 "*) ;;
        *) return 1 ;;
    esac
    # No driver permission, no boost. A QoS cap may still override this.
    case " $_diag " in
        *" cpu_budget_khz=1300000 "*) ;;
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
}'''

NEW_HEADROOM = '''headroom_ok() {
    [ "$_phase" = desktop ] && [ "$_display" = active ] && [ "$_off_ticks" = 0 ] &&
        [ "$_next_mode" = battery_high ] && [ "$_max" = 1001000 ] || return 1
    if [ "$_source" = charging ]; then
        _ir_mohm=250
        for _pair in $_diag; do
            case $_pair in
                est_ir_mohm=*) _ir_mohm=${_pair#*=} ;;
            esac
        done
        case $_ir_mohm in ''|*[!0-9]*) _ir_mohm=250 ;; esac
        [ "$_ir_mohm" -ge 120 ] || _ir_mohm=120
        [ "$_ir_mohm" -le 1200 ] || _ir_mohm=1200
        _ir_uv=$((_ir_mohm * 450))
        [ "$_ir_uv" -le 350000 ] || _ir_uv=350000
        _hr_floor=$((3680000 + _ir_uv))
        [ "$_hr_floor" -le 4030000 ] || _hr_floor=4030000
        [ "$_vbat" -ge "$_hr_floor" ] && [ "$_vbat" -lt 4250000 ] || return 1
    elif [ "$_source" = battery ]; then
        [ "$_stable" -ge 3 ] && [ "$_vbat" -ge 3780000 ] && [ "$_vbat" -lt 4350000 ] || return 1
    else
        return 1
    fi
    # Follow kernel cpu_budget_khz=1300000 permission; remove dead esr_grade gate.
    case " $_diag " in
        *" cpu_budget_khz=1300000 "*) ;;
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
    for _val in "$_ntc" "$_die" "$_pmic"; do
        case $_val in ''|*[!0-9]*|0*|??????????*) return 1 ;; esac
    done
    [ "$_ntc" -gt 120 ] && [ "$_ntc" -lt 380 ] &&
        [ "$_die" -lt 58000 ] && [ "$_pmic" -lt 50000 ]
}'''

OLD_STAGGER = '''log "wave 1: 6620_launcher + radio finish"
setprop ctl.start z1_6620 || true
nice -n 19 /system/bin/sh /z1_radio_finish.sh >/dev/null 2>&1 || true'''

NEW_STAGGER = '''log "wave 1: 6620_launcher + radio finish"
_stagger_cap=
_stagger_online=
_stagger_vbat=
IFS= read -r _stagger_online 2>/dev/null < /sys/class/power_supply/usb/online || _stagger_online=1
IFS= read -r _stagger_vbat 2>/dev/null < /sys/class/power_supply/battery/voltage_now || _stagger_vbat=4000000
case $_stagger_vbat in ''|*[!0-9]*) _stagger_vbat=4000000 ;; esac
if [ "$_stagger_online" = 0 ] && [ "$_stagger_vbat" -lt 3580000 ] &&
   [ -w /sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq ]; then
    IFS= read -r _stagger_cap 2>/dev/null < /sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq || _stagger_cap=
    printf '806000\\n' > /sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq 2>/dev/null || true
    log "low-battery wave 1 CPU cap 806000 (vbat=$_stagger_vbat)"
fi
setprop ctl.start z1_6620 || true
nice -n 19 /system/bin/sh /z1_radio_finish.sh >/dev/null 2>&1 || true
if [ -n "$_stagger_cap" ] && [ "$_stagger_cap" -gt 806000 ] &&
   [ -w /sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq ]; then
    printf '%s\\n' "$_stagger_cap" > /sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq 2>/dev/null || true
fi'''


def patch_pm_guard(text):
    text = replace_once(
        text,
        '''    if [ "$_vbat" -lt 3680000 ] || [ "$_healthy" != 1 ] || [ "$_source" != "$_prev_source" ] ||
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
        if [ "$_vbat" -ge 3750000 ] ||
             { [ "$_z1_pm_mode" = battery_high ] && [ "$_vbat" -ge 3680000 ]; }; then
            _next_mode=battery_high
        fi
    elif [ "$_source" = battery ] &&
         { [ "$_vbat" -ge 3800000 ] ||
           { [ "$_z1_pm_mode" = battery_high ] && [ "$_vbat" -ge 3750000 ]; }; }; then
        _next_mode=battery_high
    fi''',
        '''    if [ "$_vbat" -lt 3560000 ] || [ "$_healthy" != 1 ] || [ "$_source" != "$_prev_source" ] ||
       [ $((_prev_uv - _vbat)) -ge 150000 ]; then
        _stable=0
    elif [ "$_stable" -lt 6 ]; then
        _stable=$((_stable + 1))
    fi
    _prev_source=$_source
    _prev_uv=$_vbat
    if [ "$_vbat" -lt 3500000 ] ||
       { [ "$_z1_pm_mode" = battery_low ] && [ "$_vbat" -lt 3560000 ]; }; then
        _stable=0
        _next_mode=battery_low
        return
    fi
    if [ "$_source" = charging ]; then
        _ir_mohm=250
        for _pair in $_diag; do
            case $_pair in
                est_ir_mohm=*) _ir_mohm=${_pair#*=} ;;
            esac
        done
        case $_ir_mohm in ''|*[!0-9]*) _ir_mohm=250 ;; esac
        [ "$_ir_mohm" -ge 120 ] || _ir_mohm=120
        [ "$_ir_mohm" -le 1200 ] || _ir_mohm=1200
        _ir_uv=$((_ir_mohm * 450))
        [ "$_ir_uv" -le 350000 ] || _ir_uv=350000
        _c_low=$((3500000 + _ir_uv))
        _c_hi=$((3620000 + _ir_uv))
        _c_hys=$((3560000 + _ir_uv))
        if [ "$_vbat" -lt "$_c_low" ]; then
            _stable=0
            _next_mode=battery_low
            return
        fi
        if [ "$_phase" = boot ] || [ "$_stable" -lt 2 ]; then return; fi
        if [ "$_vbat" -ge "$_c_hi" ] ||
             { [ "$_z1_pm_mode" = battery_high ] && [ "$_vbat" -ge "$_c_hys" ]; }; then
            _next_mode=battery_high
        fi
    elif [ "$_source" = battery ]; then
        if [ "$_phase" = boot ] || [ "$_stable" -lt 2 ]; then return; fi
        if [ "$_vbat" -ge 3620000 ] ||
           { [ "$_z1_pm_mode" = battery_high ] && [ "$_vbat" -ge 3560000 ]; }; then
            _next_mode=battery_high
        fi
    fi'''
    )
    text = replace_once(
        text,
        '''    if [ "$_off_ticks" -ge 2 ]; then
        _display=blank
        if [ "$_max" -gt 806000 ]; then _max=806000; fi
        _poll=50
    fi
    # Poll less often on blank. Keep checking the actual parameter so
    # a failed write or a reloaded touch module recovers on the next pass.
    _touch=/sys/module/z1_cst836u/parameters/poll_ms
    _interval=10
    if [ "$_display" = blank ]; then _interval=60; fi
    if [ -w "$_touch" ] && IFS= read -r _cur < "$_touch" && [ "$_cur" != "$_interval" ]; then
        checked_write "$_touch" "$_interval" || :
    fi
    if [ "$_display" != "$_last_display" ]; then
        log "display=$_display cpu_limit=$_max gpu_poll=$_poll"
        _delay=5000
        if [ "$_display" = blank ]; then _delay=1000; fi''',
        '''    if [ "$_off_ticks" -ge 2 ]; then
        _display=blank
        if [ "$_max" -gt 598000 ]; then _max=598000; fi
        _poll=100
    fi
    # Poll less often on blank. Keep checking the actual parameter so
    # a failed write or a reloaded touch module recovers on the next pass.
    _touch=/sys/module/z1_cst836u/parameters/poll_ms
    _interval=8
    if [ "$_display" = blank ]; then _interval=100; fi
    if [ -w "$_touch" ] && IFS= read -r _cur < "$_touch" && [ "$_cur" != "$_interval" ]; then
        checked_write "$_touch" "$_interval" || :
    fi
    _gpu_min=/sys/class/devfreq/13010000.gpu/min_freq
    _want_gmin=26000000
    if [ "$_display" = active ] && [ "$_phase" = desktop ] && [ "${_sag:-0}" != 1 ]; then
        _want_gmin=416000000
    fi
    if [ -w "$_gpu_min" ] && IFS= read -r _cur < "$_gpu_min" && [ "$_cur" != "$_want_gmin" ]; then
        printf '%s\\n' "$_want_gmin" > "$_gpu_min" 2>/dev/null || :
    fi
    _su_rl=/sys/devices/system/cpu/cpufreq/schedutil/rate_limit_us
    _want_rl=2000
    if [ "$_display" = blank ]; then _want_rl=20000; fi
    if [ -w "$_su_rl" ] && IFS= read -r _cur < "$_su_rl" && [ "$_cur" != "$_want_rl" ]; then
        printf '%s\\n' "$_want_rl" > "$_su_rl" 2>/dev/null || :
    fi
    if [ "$_display" != "$_last_display" ]; then
        log "display=$_display cpu_limit=$_max gpu_poll=$_poll"
        _delay=5000
        if [ "$_display" = blank ]; then _delay=500; fi'''
    )
    text = replace_once(text, OLD_HEADROOM, NEW_HEADROOM)
    text = replace_once(
        text,
        '''    if [ "$_display" != blank ] || [ "$_ac_online" != 0 ] ||
       [ "$_source" != battery ] || [ "$_healthy" != 1 ] ||
       [ "$_offline_low" != 0 ] || [ "$_vbat" -lt 3800000 ]; then
        _idle_ticks=0
        return
    fi
    _idle_ticks=$((${_idle_ticks:-0} + 1))
    if [ "$_idle_ticks" -eq 16 ]; then
        setprop ctl.start z1_sleep_probe
    elif [ "$_idle_ticks" -ge 150 ]; then
        _idle_ticks=0
    fi''',
        '''    if [ "$_display" != blank ] || [ "$_ac_online" != 0 ] ||
       [ "$_source" != battery ] || [ "$_healthy" != 1 ] ||
       [ "$_offline_low" != 0 ] || [ "$_vbat" -lt 3350000 ]; then
        _idle_ticks=0
        return
    fi
    _idle_ticks=$((${_idle_ticks:-0} + 1))
    if [ "$_idle_ticks" -eq 5 ]; then
        setprop ctl.start z1_sleep_probe
    elif [ "$_idle_ticks" -ge 15 ]; then
        _idle_ticks=0
    fi''',
    )
    text = replace_once(
        text,
        '''        if [ "$_vbat" -lt 3580000 ] ||
           { [ "$_vbat" -lt 3650000 ] && [ "$((${_sag_prev:-0} - _vbat))" -ge 150000 ]; }; then
            if [ "${_sag:-0}" != 1 ]; then
                log "sag previous=${_sag_prev:-0} now=$_vbat source=$_source"
            fi
            _sag=1 _good_ticks=0 _stable=0 _recover=0
        elif [ "${_sag:-0}" = 1 ]; then
            if [ "$_vbat" -ge 3620000 ]; then''',
        '''        if [ "$_vbat" -lt 3500000 ] ||
           { [ "$_vbat" -lt 3580000 ] && [ "$((${_sag_prev:-0} - _vbat))" -ge 150000 ]; }; then
            if [ "${_sag:-0}" != 1 ]; then
                log "sag previous=${_sag_prev:-0} now=$_vbat source=$_source"
            fi
            _sag=1 _good_ticks=0 _stable=0 _recover=0
        elif [ "${_sag:-0}" = 1 ]; then
            if [ "$_vbat" -ge 3580000 ]; then'''
    )
    text = replace_once(
        text,
        '                    if [ "$_vbat" -lt 3450000 ]; then _offline_low=1; fi ;;',
        '                    if [ "$_vbat" -lt 3350000 ]; then _offline_low=1; fi ;;',
    )
    text = replace_once(
        text,
        '''    elif [ "$_source" = fault ] && [ "$_ac_online" = 1 ] &&
         [ "$_valid" = 1 ] && [ "$_vbat" -lt 3350000 ] && fault_stopped; then''',
        '''    elif [ "$_source" = fault ] && [ "$_ac_online" = 1 ] &&
         [ "$_valid" = 1 ] && [ "$_vbat" -lt 3250000 ] && fault_stopped; then''',
    )
    text = replace_once(
        text,
        '    if [ "$_vbat" -lt 3350000 ]; then\n        _critical_count=$((_critical_count + 1))',
        '    if [ "$_vbat" -lt 3250000 ]; then\n        _critical_count=$((_critical_count + 1))',
    )
    text = replace_once(
        text,
        '            if ! read_battery || [ "$_vbat" -ge 3350000 ] ||',
        '            if ! read_battery || [ "$_vbat" -ge 3250000 ] ||',
    )
    return text


def patch_reset_probe(text):
    return replace_once(
        text,
        '''    printf '<5>%s\\n' "$row" >&3
    sleep 1
done''',
        '''    printf '<5>%s\\n' "$row" >&3
    if IFS= read -r _rb 2>/dev/null < /sys/class/leds/lcd-backlight/display_blank && [ "$_rb" = 1 ]; then
        sleep 30
    else
        sleep 5
    fi
done'''
    )


def patch_usb_debug_rc():
    return '''# Z1 boot USB gadget: MTP + passwordless boot-time ADB over configfs functionfs.
on post-fs-data
    mkdir /data/misc/adb 02750 system shell
    restorecon_recursive /data/misc/adb
    mkdir /config/usb_gadget/g1 0770 root root
    write /config/usb_gadget/g1/idVendor 0x18d1
    write /config/usb_gadget/g1/idProduct 0x4ee2
    mkdir /config/usb_gadget/g1/strings/0x409 0770 root root
    write /config/usb_gadget/g1/strings/0x409/serialnumber Z1A9USB
    write /config/usb_gadget/g1/strings/0x409/manufacturer JBO
    write /config/usb_gadget/g1/strings/0x409/product Z1
    mkdir /config/usb_gadget/g1/configs/b.1 0770 root root
    mkdir /config/usb_gadget/g1/configs/b.1/strings/0x409 0770 root root
    write /config/usb_gadget/g1/configs/b.1/strings/0x409/configuration mtp_adb
    mkdir /config/usb_gadget/g1/functions/ffs.adb 0770 root root
    mkdir /config/usb_gadget/g1/functions/ffs.mtp 0770 root root
    mkdir /dev/usb-ffs 0755 root root
    mkdir /dev/usb-ffs/adb 0770 shell shell
    mount functionfs adb /dev/usb-ffs/adb uid=2000,gid=2000,rmode=0770,fmode=0660
    mkdir /dev/usb-ffs/mtp 0770 mtp mtp
    mount functionfs mtp /dev/usb-ffs/mtp uid=1024,gid=1024,rmode=0770,fmode=0660
    setprop sys.usb.configfs 1
    setprop sys.usb.ffs.ready 0

# Default to mtp,adb on first boot with this image; preserve later user choices.
on property:ro.persistent_properties.ready=true && property:ro.secure=1
    setprop service.adb.tcp.port 0
    exec u:r:init:s0 root root -- /system/bin/sh -c "getprop persist.z1.usb.migrated_v2 | grep -qx 1 || { setprop persist.sys.usb.config mtp,adb && setprop persist.z1.usb.migrated_v2 1; }"
    setprop sys.usb.config ${persist.sys.usb.config}
    exec u:r:init:s0 root root -- /system/bin/sh -c "cd /sys/class/udc && [ -d musb-hdrc.*.auto ] && [ -e /dev/usb-ffs/adb/ep0 ] && setprop sys.usb.controller \\"$(echo musb-hdrc.*.auto)\\" && setprop sys.z1.ffs.mounted 1"

service adbd /system/bin/adbd
    class core
    socket adbd stream 660 system system
    disabled
    seclabel u:r:adbd:s0

on property:sys.usb.config=adb && property:sys.z1.ffs.mounted=1
    setprop service.adb.tcp.port 0
    start adbd

on property:sys.usb.ffs.ready=1 && property:sys.usb.config=adb && property:sys.z1.ffs.mounted=1 && property:init.svc.adbd=running
    write /config/usb_gadget/g1/idProduct 0x4ee7
    write /config/usb_gadget/g1/configs/b.1/strings/0x409/configuration adb
    rm /config/usb_gadget/g1/configs/b.1/f1
    rm /config/usb_gadget/g1/configs/b.1/f2
    symlink /config/usb_gadget/g1/functions/ffs.adb /config/usb_gadget/g1/configs/b.1/f1
    write /config/usb_gadget/g1/UDC ${sys.usb.controller}
    exec u:r:init:s0 root root -- /system/bin/sh -c "cd /sys/class/udc && ctrl=\\"$(echo musb-hdrc.*.auto)\\" && grep -Fxq \\"$ctrl\\" /config/usb_gadget/g1/UDC && setprop sys.usb.state adb"

on property:sys.usb.config=mtp && property:sys.z1.ffs.mounted=1
    stop adbd
    write /config/usb_gadget/g1/idProduct 0x4ee1
    write /config/usb_gadget/g1/configs/b.1/strings/0x409/configuration mtp
    rm /config/usb_gadget/g1/configs/b.1/f1
    rm /config/usb_gadget/g1/configs/b.1/f2
    symlink /config/usb_gadget/g1/functions/ffs.mtp /config/usb_gadget/g1/configs/b.1/f1
    write /config/usb_gadget/g1/UDC ${sys.usb.controller}
    exec u:r:init:s0 root root -- /system/bin/sh -c "cd /sys/class/udc && ctrl=\\"$(echo musb-hdrc.*.auto)\\" && grep -Fxq \\"$ctrl\\" /config/usb_gadget/g1/UDC && setprop sys.usb.state mtp"

on property:sys.usb.config=mtp,adb && property:sys.z1.ffs.mounted=1
    setprop service.adb.tcp.port 0
    start adbd

on property:sys.usb.ffs.ready=1 && property:sys.usb.config=mtp,adb && property:sys.z1.ffs.mounted=1 && property:init.svc.adbd=running
    write /config/usb_gadget/g1/idProduct 0x4ee2
    write /config/usb_gadget/g1/configs/b.1/strings/0x409/configuration mtp_adb
    rm /config/usb_gadget/g1/configs/b.1/f1
    rm /config/usb_gadget/g1/configs/b.1/f2
    symlink /config/usb_gadget/g1/functions/ffs.mtp /config/usb_gadget/g1/configs/b.1/f1
    symlink /config/usb_gadget/g1/functions/ffs.adb /config/usb_gadget/g1/configs/b.1/f2
    write /config/usb_gadget/g1/UDC ${sys.usb.controller}
    exec u:r:init:s0 root root -- /system/bin/sh -c "cd /sys/class/udc && ctrl=\\"$(echo musb-hdrc.*.auto)\\" && grep -Fxq \\"$ctrl\\" /config/usb_gadget/g1/UDC && setprop sys.usb.state mtp,adb"

on property:sys.usb.config=none && property:sys.z1.ffs.mounted=1
    exec u:r:init:s0 root root -- /system/bin/sh -c "echo > /config/usb_gadget/g1/UDC"
    stop adbd
    setprop sys.usb.ffs.ready 0
    rm /config/usb_gadget/g1/configs/b.1/f1
    rm /config/usb_gadget/g1/configs/b.1/f2
    setprop sys.usb.state none

on property:init.svc.adbd=stopped
    setprop sys.usb.ffs.ready 0

on property:init.svc.adbd=restarting
    setprop sys.usb.ffs.ready 0
'''


def patch_default_prop(text):
    text = replace_once(text, 'ro.adb.secure=1', 'ro.adb.secure=0')
    text = replace_once(text, 'persist.sys.usb.config=adb', 'persist.sys.usb.config=mtp,adb')
    return text


def patch_logpersist(text):
    text = replace_once(
        text,
        "    printf '%s\\n' \"$((first + 1))\" > order || return 1",
        "    printf '%s\\n' \"$((first + 1))\" > order || return 1\n    printf '%s\\n' \"$boot\" > \"$base/LATEST\" && chown 0:2000 \"$base/LATEST\" && chmod 640 \"$base/LATEST\" || true",
    )
    text = replace_once(
        text,
        '    timeout 300 logcat -b all -v threadtime | awk "$redact"\'',
        '    logcat -b all -v threadtime | awk "$redact"\'',
    )
    text = replace_once(
        text,
        '''    if [ $((tick % 60)) -eq 0 ]; then
        dmesg | snapshot kernel.latest 262144
        crashes
    fi
    tick=$((tick+1))
    [ "$tick" -lt 300 ] || exit 0''',
        '''    if [ $((tick % 30)) -eq 0 ]; then
        dmesg | snapshot kernel.latest 262144
        crashes
    fi
    tick=$((tick+1))''',
    )
    return text


def patch_dtb_otg(dtb):
    with tempfile.NamedTemporaryFile(suffix='.dtb') as f:
        f.write(dtb)
        f.flush()
        subprocess.run(['fdtput', '-t', 's', f.name, '/soc/usb@11100000', 'dr_mode', 'otg'], check=True)
        dr_mode = subprocess.check_output(['fdtget', f.name, '/soc/usb@11100000', 'dr_mode'], text=True).strip()
        require(dr_mode == 'otg', f'expected dr_mode=otg, got {dr_mode}')
        accdet = subprocess.check_output(['fdtget', f.name, '/sound', 'mediatek,accdet'], text=True).strip()
        require(accdet != '', 'missing /sound mediatek,accdet')
        return Path(f.name).read_bytes()


def build(base, kernel, sleep_probe, dest):
    raw = base.read_bytes()
    require(sha(raw) == BASE_SHA, 'pair2 base sha mismatch')
    hdr, kh, old, dt, root = split_boot(raw)
    files = contents(*cpio(root))
    dest.mkdir(parents=True, exist_ok=False)
    pm_guard = patch_pm_guard(files['z1_pm_guard.sh'].decode()).encode()
    stagger = replace_once(files['z1_stagger_boot.sh'].decode(), OLD_STAGGER, NEW_STAGGER).encode()
    reset_probe = patch_reset_probe(files['z1_reset_probe.sh'].decode()).encode()
    init_rc = replace_once(
        files['init.z1.rc'].decode(),
        'write /proc/sys/vm/swappiness 100',
        'write /proc/sys/vm/swappiness 60',
    ).encode()
    default_prop = patch_default_prop(files['default.prop'].decode()).encode()
    usb_debug_rc = patch_usb_debug_rc().encode()
    logpersist = patch_logpersist(files['z1_logpersist.sh'].decode()).encode()
    probe_bin = sleep_probe.read_bytes()
    require(probe_bin != files['z1_sleep_probe'], 'sleep probe unchanged')
    edits = {
        'z1_pm_guard.sh': pm_guard,
        'z1_stagger_boot.sh': stagger,
        'z1_reset_probe.sh': reset_probe,
        'init.z1.rc': init_rc,
        'default.prop': default_prop,
        'init.z1.usb_debug.rc': usb_debug_rc,
        'z1_logpersist.sh': logpersist,
        'z1_sleep_probe': probe_bin,
    }
    new = repack(root, dest, edits, {})
    dtb, end = change_end(dt, root, new)
    dtb = patch_dtb_otg(dtb)
    (dest / 'mt6572-z1.dtb').write_bytes(dtb)
    zimage = kernel.read_bytes()
    require(zimage != old, 'zImage unchanged')
    image = make_image(hdr, kh, zimage, dtb, new)
    require(len(image) <= 6 * 1024 * 1024 and image.startswith(b'ANDROID!'), 'boot.img layout')
    path = dest / 'boot.img'
    path.write_bytes(image)
    require(split_boot(path.read_bytes())[2:] == (zimage, dtb, new), 'boot.img readback')
    (dest / 'SHA256SUMS').write_text(sha(image) + '  boot.img\n')
    print(path, len(image), hex(end), sha(image))


if __name__ == '__main__':
    build(*map(Path, sys.argv[1:]))
