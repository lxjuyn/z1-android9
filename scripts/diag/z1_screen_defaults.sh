# One-time migration of the old debug defaults, independent of animator scale.
# Leave explicit user values alone. Keep each successful migration across reboots.
migrate_screen_default() {
    _marker=/data/system/z1_screen_v1_$2
    [ ! -e "$_marker" ] || return 0
    _old=$("$S" get "$1" "$2" 2>/dev/null) || return 1
    case $_old in
        "$3")
            "$S" put "$1" "$2" "$4" 2>/dev/null || return 1
            [ "$("$S" get "$1" "$2" 2>/dev/null)" = "$4" ] || return 1
            log "migrated $2 from $3 to $4" ;;
        null) : ;;
        ''|*[!0-9]*) return 1 ;;
    esac
    (umask 077; : > "$_marker")
}
if [ -x "$S" ]; then
    migrate_screen_default system screen_off_timeout 7200000 60000 || log "timeout migration deferred"
    migrate_screen_default global stay_on_while_plugged_in 7 0 || log "stay-on migration deferred"
fi
