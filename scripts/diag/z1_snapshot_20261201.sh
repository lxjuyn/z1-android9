#!/system/bin/sh
# Read-only snapshot for #178/#179 comparisons. Output to stdout only.
set -u
SYS=${Z1_SYSFS_ROOT:-/sys}
PROC=${Z1_PROC_ROOT:-/proc}
PATH=${PATH:-/system/bin:/system/xbin}

read_value() {
    [ -r "$1" ] || return 0
    value=$(cat "$1" 2>/dev/null) || return 0
    printf 'Z1_SNAPSHOT %s=%s\n' "$2" "$value"
}
printf 'Z1_SNAPSHOT format=20261201 begin=1\n'
read_value "$PROC/sys/kernel/osrelease" kernel_release
if [ -r "$PROC/uptime" ]; then
    awk '{print "Z1_SNAPSHOT uptime_s=" $1}' "$PROC/uptime"
fi
if [ -r "$PROC/loadavg" ]; then
    awk '{print "Z1_SNAPSHOT load1=" $1 " load5=" $2 " load15=" $3}' "$PROC/loadavg"
fi
if [ -r "$PROC/meminfo" ]; then
    awk '/^(MemTotal|MemFree|MemAvailable|Buffers|Cached|SwapTotal|SwapFree|Dirty|Writeback):/ {print "Z1_SNAPSHOT mem_" $1 " " $2 " " $3}' "$PROC/meminfo"
fi
if [ -r "$PROC/stat" ]; then
    awk '/^cpu[0-9]* / {print "Z1_SNAPSHOT cpu_ticks " $0}' "$PROC/stat"
fi
if [ -r "$PROC/diskstats" ]; then
    awk '$3 == "mmcblk0" {print "Z1_SNAPSHOT emmc_stats " $0}' "$PROC/diskstats"
fi
for kind in cpu io memory; do read_value "$PROC/pressure/$kind" "pressure_$kind"; done

for dev in "$SYS"/class/power_supply/*; do
    [ -d "$dev" ] || continue
    name=${dev##*/}
    for attr in type status present online health capacity voltage_now current_now temp \
        charge_counter charge_full charge_full_design constant_charge_current \
        constant_charge_current_max input_current_limit constant_charge_voltage_max; do
        read_value "$dev/$attr" "power.$name.$attr"
    done
done
for zone in "$SYS"/class/thermal/thermal_zone*; do
    [ -d "$zone" ] || continue
    name=${zone##*/}
    for attr in type temp mode; do read_value "$zone/$attr" "thermal.$name.$attr"; done
    for trip in "$zone"/trip_point_*_temp "$zone"/trip_point_*_type "$zone"/trip_point_*_hyst; do
        read_value "$trip" "thermal.$name.${trip##*/}"
    done
done
for dev in "$SYS"/class/thermal/cooling_device*; do
    [ -d "$dev" ] || continue
    name=${dev##*/}
    for attr in type cur_state max_state; do read_value "$dev/$attr" "cooling.$name.$attr"; done
done
for dev in "$SYS"/devices/system/cpu/cpufreq/policy*; do
    [ -d "$dev" ] || continue
    name=${dev##*/}
    for attr in scaling_min_freq scaling_max_freq scaling_cur_freq scaling_governor \
        scaling_available_frequencies cpuinfo_min_freq cpuinfo_max_freq related_cpus; do
        read_value "$dev/$attr" "cpu.$name.$attr"
    done
done
for dev in "$SYS"/class/devfreq/*; do
    [ -d "$dev" ] || continue
    name=${dev##*/}
    case $name in *gpu*|*mali*|*lima*) ;; *) continue;; esac
    for attr in cur_freq min_freq max_freq governor available_frequencies; do
        read_value "$dev/$attr" "gpu.$name.$attr"
    done
done
for dev in "$SYS"/class/backlight/*; do
    [ -d "$dev" ] || continue
    name=${dev##*/}
    for attr in brightness actual_brightness max_brightness bl_power; do
        read_value "$dev/$attr" "backlight.$name.$attr"
    done
done
# Do not collect full properties, process names, app/window names, logs or GPS.
if command -v getprop >/dev/null 2>&1; then
    for key in sys.boot_completed init.svc.surfaceflinger ro.build.version.sdk; do
        printf 'Z1_SNAPSHOT prop.%s=%s\n' "$key" "$(getprop "$key" 2>/dev/null)"
    done
fi
if command -v dumpsys >/dev/null 2>&1 && command -v timeout >/dev/null 2>&1; then
    # Emit known counters/version, never the rest of the SF dump.
    timeout 8 dumpsys -t 6 SurfaceFlinger 2>/dev/null | awk '
        $1 == "z1hwc2_metrics" {
            count++;
            for (i=2; i<=NF; i++) {
                split($i, a, "=");
                if (a[1] == "version" && a[2] ~ /^[a-zA-Z0-9_.+-]+$/)
                    fields[a[1]]=a[2];
                if (a[1] ~ /^(opened_ms|frames|present_calls|present_ok|present_busy|present_error|present_skipped|commit_calls|commit_ok|commit_fail|device_only_frames|client_frames|copy_calls|copy_fail|copy_bytes|copy_wall_ns|copy_cpu_ns|acquire_waits|acquire_wait_fail|acquire_wait_ns|kms_waits|kms_wait_fail|kms_wait_ns|commit_wall_ns|vsync_callbacks|vsync_failures)$/ && a[2] ~ /^[0-9]+$/) {
                    fields[a[1]]=a[2]; counters++;
                }
            }
        }
        END {
            if (count != 1 || !counters) print "Z1_SNAPSHOT hwc.unavailable=1";
            else for (key in fields) print "Z1_SNAPSHOT hwc." key "=" fields[key];
        }'
else
    printf 'Z1_SNAPSHOT hwc.unavailable=1\n'
fi
printf 'Z1_SNAPSHOT end=1\n'
