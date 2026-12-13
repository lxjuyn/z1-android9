#!/system/bin/sh
# Started once by init as root after /data mounts. No app directories, command
# lines, environ, full tombstones, property dumps, or global sync.
PATH=/system/bin
LC_ALL=C
export PATH LC_ALL
umask 027
base=/data/z1logs
safe_dir() {
    [ -d "$1" ] && [ ! -L "$1" ] &&
        [ "$(stat -c '%u:%g:%a' "$1")" = 0:2000:750 ]
}
make_dir() {
    mkdir -m 700 "$1" && chown 0:2000 "$1" && chmod 750 "$1"
}
space_ok() {
    df -k /data | awk 'END { if ($4 ~ /^[0-9]+$/ && $4 >= 65536) exit 0; exit 1 }'
}
is_id() {
    case "$1" in
        *[!a-f0-9-]*) return 1 ;;
        ????????-????-????-????-????????????) return 0 ;;
    esac
    return 1
}
prepare() {
    grep -q ' /data ' /proc/mounts && space_ok || return 1
    read -r boot < /proc/sys/kernel/random/boot_id && is_id "$boot" || return 1
    if [ ! -e "$base" ]; then make_dir "$base" || return 1; fi
    cd "$base" && safe_dir . && [ ! -L "$base" ] || return 1
    # A new directory is also the exclusive per-boot claim. Never append
    # through any pre-existing file or directory, even on service restart.
    [ ! -e "$boot" ] && [ ! -L "$boot" ] || return 1
    # Numeric generations survive an RTC reset. Prune only our own directories.
    keep1= keep2= first=0 second=0
    for dir in *; do
        [ "$dir" != '*' ] || continue
        is_id "$dir" && safe_dir "$dir" && [ -f "$dir/order" ] &&
            [ ! -L "$dir/order" ] && read -r n < "$dir/order" || return 1
        case "$n" in ''|0*|*[!0-9]*) return 1 ;; esac
        [ "${#n}" -le 9 ] || return 1
        if [ "$n" -gt "$first" ]; then
            keep2=$keep1 second=$first keep1=$dir first=$n
        elif [ "$n" -gt "$second" ]; then
            keep2=$dir second=$n
        fi
    done
    for dir in *; do
        [ "$dir" != '*' ] && [ "$dir" != "$keep1" ] && [ "$dir" != "$keep2" ] || continue
        is_id "$dir" && safe_dir "$dir" && rm -rf "./$dir" || return 1
    done
    make_dir "$boot" && cd "$boot" || return 1
    printf '%s\n' "$((first + 1))" > order || return 1
    for f in early.log log.0 log.1 log.2 state.0 state.1 kernel.early pstore; do
        : > "$f" || return 1
    done
    chown 0:2000 ./* && chmod 640 ./*
}

# Drop common credential-bearing lines before any writer touches /data.
redact='{
    if (tolower($0) ~ /password|passwd|passphrase|authorization|bearer |token|cookie|private.key|secret|api.key|[?&]key=|[[:space:]]psk=|\/data\/(user|data)\//) next
}'
snapshot() {
    # Read only a bounded suffix. Atomic rename retains the previous sample.
    tail -c "$2" | awk "$redact"'{print}' > .snapshot &&
        chown 0:2000 .snapshot && chmod 640 .snapshot && mv -f .snapshot "$1"
}
stream() {
    # Keep first 512 KiB plus 3 x 1 MiB rotating. Flush userspace buffers
    # regularly; no fsync of unrelated files. No subprocess per message.
    logcat -b all -v threadtime | awk "$redact"'
    {
        if (length($0) > 8192) next
        line=$0
        size=length(line)+1
        if (early+size <= 524288) print line >> "early.log"
        early+=size
        if (path == "" || bytes+size > 1048576) {
            if (path) close(path)
            path="log." (part++ % 3)
            bytes=0
        }
        print line > path
        bytes+=size
        if (NR % 16 == 0 || $2 != last) {
            fflush(path)
            if (early <= 524288) fflush("early.log")
            last=$2
        }
    }' &
    writer=$!
}
crashes() {
    for kind in tombstones anr; do
        case $kind in
            tombstones) set -- /data/tombstones/tombstone_* ;;
            anr) set -- /data/anr/anr_* /data/anr/traces.txt ;;
        esac
        recent=
        for f do
            [ -f "$f" ] && [ ! -L "$f" ] || continue
            if [ -z "$recent" ] || [ "$f" -nt "$recent" ]; then recent=$f; fi
        done
        [ -n "$recent" ] || continue
        # No registers, heap, intents, exception messages or raw ANR text.
        { head -c 16384 "$recent"; tail -c 65536 "$recent"; } |
            grep -E '^(signal [0-9]|pid: [0-9]|----- pid |----- end |[[:space:]]*#[0-9]+ pc |[[:space:]]*at (android|java|com.android)\.)' |
            snapshot "$kind" 24576
    done
}
state() {
    read -r up rest < /proc/uptime
    printf 'up=%s ' "$up"
    cpu=/sys/devices/system/cpu/cpufreq/policy0
    for node in /sys/class/power_supply/usb/charge_diag /sys/class/power_supply/battery/voltage_now \
        "$cpu/scaling_cur_freq" "$cpu/scaling_max_freq" \
        /sys/devices/system/cpu/cpu1/online /sys/class/devfreq/*gpu/cur_freq \
        /sys/class/leds/lcd-backlight/brightness /proc/loadavg; do
        [ -r "$node" ] && read -r val < "$node" && printf '%s=%s ' "${node##*/}" "$val"
    done
    printf '\n'
}
prepare || exit 1
stream
trap 'kill "$writer" 2>/dev/null; exit 0' TERM INT
dmesg | snapshot kernel.early 262144
for f in /sys/fs/pstore/console-ramoops* /sys/fs/pstore/dmesg-ramoops*; do
    [ -f "$f" ] && cat "$f"
done | snapshot pstore 262144
tick=0 slot=0
while :; do
    if [ $((tick % 10)) -eq 0 ]; then
        space_ok || { kill "$writer"; exit 0; }
        if ! kill -0 "$writer" 2>/dev/null; then
            wait "$writer" 2>/dev/null
            exit 1
        fi
        if [ "$(stat -c %s "state.$slot")" -ge 524288 ]; then
            slot=$((1-slot))
            : > "state.$slot"
        fi
        {
            grep -E '^(MemAvailable|MemFree|SwapFree|Dirty|Writeback):' /proc/meminfo
            ps -A -o PID,PPID,STAT,RSS,NAME | grep -E 'dex2oat|patchoat|installd|zygote|system_server|surfaceflinger|bootanim|systemui|trebuchet' | head -n 32
        } >> "state.$slot"
    fi
    state >> "state.$slot"
    if [ $((tick % 30)) -eq 0 ]; then
        dmesg | snapshot kernel.latest 262144
        crashes
    fi
    tick=$((tick+1))
    if [ "$tick" -lt 300 ]; then sleep 1; else sleep 5; fi
done
