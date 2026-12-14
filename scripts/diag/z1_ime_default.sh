#!/system/bin/sh
# Android 9 ime operates on the foreground user. Provision owner once only.
target=com.sogou.ime.wear/com.sohu.inputmethod.sogou.ime.SogouIMS
legacy=com.sohu.inputmethod.sogou/.SogouIME
stamp=/data/local/tmp/.z1_ime_wear_v2
[ ! -e "$stamp" ] || exit 0
note() { log -t z1ime "$*"; }
current() { settings --user 0 get secure default_input_method; }
select_ime() {
    [ "$(am get-current-user)" = 0 ] || return 1
    ime list -a -s | grep -Fxq "$target" || return 1
    chosen=$(current) || return 1
    case "$chosen" in
        ""|null|"$legacy") ;;
        "$target") ime list -s | grep -Fxq "$target" && return 0 ;;
        */*) note "retaining previous input method"; return 0 ;;
        *) return 1 ;;
    esac
    ime enable "$target" >/dev/null || return 1
    ime list -s | grep -Fxq "$target" || return 1
    [ "$(am get-current-user)" = 0 ] || return 1
    chosen=$(current) || return 1
    case "$chosen" in
        ""|null|"$legacy") ime set "$target" >/dev/null || return 1 ;;
        "$target") ;;
        */*) return 0 ;;
        *) return 1 ;;
    esac
    [ "$(current)" = "$target" ]
}

for delay in 1 3 6 10; do
    sleep "$delay"
    if select_ime; then
        mkdir -m 700 "$stamp" || exit 1
        note "owner input method check completed"
        exit 0
    fi
done
note "input method unavailable, retry next boot"
exit 1
