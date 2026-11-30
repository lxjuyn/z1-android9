#!/system/bin/sh
# Single-policy MT6572 CPU cap experiment; no GPU, voltage or thermal writes.
# State is private data, never shell code. Keep it for idempotent recovery.
set -u
umask 077
CAP=1001000
POLICY=${Z1_CPU_POLICY:-/sys/devices/system/cpu/cpufreq/policy0}
PROC=${Z1_PROC_ROOT:-/proc}
STATE=${Z1_CPU_CAP_STATE:-/data/local/tmp/z1-cpu-cap-20261201}
FILE=$STATE/state
LOCK=$STATE/lock

fail() { printf 'Z1_CPU_CAP error=%s\n' "$*" >&2; exit 1; }
number() { case $1 in ''|*[!0-9]*) return 1;; esac; }
token() { case $1 in ''|*[!a-zA-Z0-9_-]*) return 1;; esac; }
read_current() {
    cmin=$(cat "$POLICY/scaling_min_freq") || return 1
    cmax=$(cat "$POLICY/scaling_max_freq") || return 1
    cgov=$(cat "$POLICY/scaling_governor") || return 1
    number "$cmin" && number "$cmax" && token "$cgov" &&
        [ "$cmin" -le "$cmax" ]
}
load() {
    [ -f "$FILE" ] && [ ! -L "$FILE" ] || return 1
    IFS=' ' read -r saved_boot omin omax ogov emin emax pending target phase extra < "$FILE" || return 1
    [ -z "$extra" ] && token "$saved_boot" && number "$omin" &&
        number "$omax" && token "$ogov" && number "$emin" &&
        number "$emax" && number "$target" || return 1
    [ "$omin" -le "$omax" ] && [ "$emin" -le "$emax" ] || return 1
    case $pending in none|min|max) ;; *) return 1;; esac
    case $phase in active|staged|restored) ;; *) return 1;; esac
}
save() {
    [ ! -L "$FILE.new" ] || return 1
    printf '%s %s %s %s %s %s %s %s %s\n' "$saved_boot" "$omin" "$omax" \
        "$ogov" "$emin" "$emax" "$pending" "$target" "$phase" > "$FILE.new" &&
        mv "$FILE.new" "$FILE"
}
# A pending journal entry accepts either the old or the intended value after an
# interrupted sysfs write. Everything else, including governor changes, refuses.
reconcile() {
    read_current || return 1
    [ "$cgov" = "$ogov" ] || return 1
    if [ "$cmin" = "$emin" ] && [ "$cmax" = "$emax" ]; then :
    elif [ "$pending" = min ] && [ "$cmin" = "$target" ] && [ "$cmax" = "$emax" ]; then
        emin=$cmin
    elif [ "$pending" = max ] && [ "$cmax" = "$target" ] && [ "$cmin" = "$emin" ]; then
        emax=$cmax
    else
        return 1
    fi
    if [ "$pending" != none ]; then pending=none; target=0; save || return 1; fi
}
write_field() {
    field=$1 value=$2
    reconcile || return 1
    case $field in
        min) [ "$emin" = "$value" ] && return 0;;
        max) [ "$emax" = "$value" ] && return 0;;
        *) return 1;;
    esac
    pending=$field; target=$value
    save || return 1
    printf '%s\n' "$value" > "$POLICY/scaling_${field}_freq" || return 1
    read_current || return 1
    [ "$cgov" = "$ogov" ] || return 1
    case $field in
        min) [ "$cmin" = "$value" ] && [ "$cmax" = "$emax" ] || return 1; emin=$cmin;;
        max) [ "$cmax" = "$value" ] && [ "$cmin" = "$emin" ] || return 1; emax=$cmax;;
    esac
    pending=none; target=0
    save
}
restore_values() {
    reconcile || return 1
    # Original max >= the test cap; restore max first if min had been lowered.
    write_field max "$omax" && write_field min "$omin" || return 1
    phase=restored
    save
}

case ${1:-} in apply|restore|status) action=$1;; *) fail 'usage: apply | status | restore';; esac
[ "$#" -eq 1 ] || fail 'one action required'
boot=$(cat "$PROC/sys/kernel/random/boot_id") || fail 'boot_id unavailable'
token "$boot" || fail 'invalid boot_id'
read_current || fail 'CPU policy unavailable or invalid'

if [ "$action" = status ]; then
    if [ ! -e "$FILE" ]; then
        printf 'Z1_CPU_CAP state=absent min=%s max=%s governor=%s\n' "$cmin" "$cmax" "$cgov"
        exit 0
    fi
    load || fail 'state corrupt'
    [ "$saved_boot" = "$boot" ] || fail 'state belongs to another boot; no changes made'
    matches=0
    if [ "$cgov" = "$ogov" ]; then
        if [ "$cmin" = "$emin" ] && [ "$cmax" = "$emax" ]; then matches=1
        elif [ "$pending" = min ] && [ "$cmin" = "$target" ] && [ "$cmax" = "$emax" ]; then matches=1
        elif [ "$pending" = max ] && [ "$cmax" = "$target" ] && [ "$cmin" = "$emin" ]; then matches=1
        fi
    fi
    printf 'Z1_CPU_CAP state=%s matches_expected=%s min=%s max=%s governor=%s original_min=%s original_max=%s original_governor=%s pending=%s\n' \
        "$phase" "$matches" "$cmin" "$cmax" "$cgov" "$omin" "$omax" "$ogov" "$pending"
    exit 0
fi

[ ! -L "$STATE" ] || fail 'state directory is a symlink'
mkdir -p "$STATE" || fail 'cannot create state directory'
mkdir "$LOCK" 2>/dev/null || fail 'busy or stale lock; inspect before retry'
trap 'rmdir "$LOCK" 2>/dev/null || :' 0
trap 'exit 130' 1 2 15

if [ -e "$FILE" ]; then
    load || fail 'state corrupt'
    [ "$saved_boot" = "$boot" ] || fail 'state belongs to another boot; no changes made'
    reconcile || fail 'CPU state changed externally or unreadable; refusing overwrite'
elif [ "$action" = restore ]; then
    printf 'Z1_CPU_CAP state=absent action=restore no_changes=1\n'
    exit 0
else
    read_current || fail 'CPU policy changed or unreadable'
    saved_boot=$boot; omin=$cmin; omax=$cmax; ogov=$cgov
    emin=$cmin; emax=$cmax; pending=none; target=0; phase=staged
fi

if [ "$action" = restore ]; then
    restore_values || fail 'restore incomplete; journal retained for retry'
    printf 'Z1_CPU_CAP state=restored min=%s max=%s governor=%s\n' "$emin" "$emax" "$ogov"
    exit 0
fi

available=$(cat "$POLICY/scaling_available_frequencies") || fail 'available frequencies missing'
found=0
for freq in $available; do [ "$freq" = "$CAP" ] && found=1; done
[ "$found" = 1 ] || fail '1001000 kHz is not an advertised frequency'
[ "$omax" -ge "$CAP" ] || fail 'original maximum is below test cap; refusing to raise it'
phase=staged
save || fail 'cannot save original state'
newmin=$omin
[ "$newmin" -le "$CAP" ] || newmin=$CAP
if write_field min "$newmin" && write_field max "$CAP"; then
    phase=active
    save || fail 'cap set but final journal update failed; use restore'
    printf 'Z1_CPU_CAP state=active min=%s max=%s governor=%s\n' "$emin" "$emax" "$ogov"
else
    if restore_values; then
        fail 'apply failed; original limits restored'
    fi
    fail 'apply failed; recovery journal retained; do not overwrite external changes'
fi
