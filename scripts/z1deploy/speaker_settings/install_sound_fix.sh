#!/system/bin/sh
# Run explicitly on the device as root. No transfer, remount, restart or flash.
# prepare DIR [APK] [PATCHER] reconstructs only in DIR/state.
# apply/rollback DIR [APK] atomically replaces the one APK on an already RW system.
set -eu
fail() { printf 'Z1_SOUND_FIX_ERROR %s\n' "$*" >&2; exit 1; }
file_sha256() {
    digest=$(sha256sum "$1") || return 1
    digest=${digest%% *}
    case "$digest" in ''|*[!0-9a-f]*) return 1 ;; esac
    [ "${#digest}" -eq 64 ] || return 1
    printf '%s\n' "$digest"
}
check() { [ -f "$1" ] && [ ! -L "$1" ] && [ "$(file_sha256 "$1")" = "$2" ] || fail "hash/type mismatch: $1"; }
label() { context_line=$(ls -Zd "$1") || return 1; printf '%s\n' "${context_line%% *}"; }
space() {
    required=$2
    disk_rows=$(df -Pk "$1") || fail "cannot read free space: $1"
    read -r fs blocks used available rest <<EOF
${disk_rows#*
}
EOF
    case "$available" in ''|*[!0-9]*) fail "cannot read free space: $1" ;; esac
    [ "$available" -ge "$required" ] || fail "insufficient free KiB on $1: $available < $required"
}
old=a9f8d0c286bf0ca40928ff4c42adeed238099da71aaa3b3cc6898b5035f3bda4
new=a738dd209e3acbf929d8c4c34c2080c83afac3cc93849baf812b8641dbaf7af3
delta=b871988baf4e47b0e952bed933f4778295e81395d4d4fbab47686bd54b3ecab4
dex=327634b16d8c8ce94ba2c0c01e5d32a98a65528453959f75f52658194dab2ad0
basis=ba9ab7f789db9380cb888ce1318f79bd0f598625891150e41d43cbe8598fa256
mode=${1-status}
dir=${2-/data/local/tmp/z1stage/soundfix}
apk=${3-/system/priv-app/Settings/Settings.apk}
patcher=${4-/data/local/tmp/z1stage/z1_b32}
case "$mode" in status|prepare|apply|rollback) ;; *) fail 'mode must be status, prepare, apply or rollback' ;; esac
[ "$(id -u)" = 0 ] || fail 'root required'
[ -f "$apk" ] && [ ! -L "$apk" ] || fail 'APK must be an existing regular file'
if [ "$mode" = status ]; then
    live_hash=$(file_sha256 "$apk") || fail 'cannot hash live APK'
    printf 'Z1_SOUND_FIX_STATUS sha=%s metadata=%s label=%s\n' "$live_hash" "$(stat -c '%u:%g:%a' "$apk")" "$(label "$apk")"
    exit 0
fi
case "$dir:$apk:$patcher" in *'
'*) fail 'newline in path' ;; esac
[ -d "$dir" ] && [ ! -L "$dir" ] || fail 'create a private staging directory first'
state=$dir/state
if [ "$mode" = prepare ]; then
    check "$apk" "$old"
    check "$dir/Settings.soundfix.z1pt" "$delta"
    [ -x "$patcher" ] || fail 'native Z1PT patcher unavailable'
    [ "$(stat -c '%u:%g:%a' "$apk")" = 0:0:644 ] || fail 'unexpected APK owner/mode'
    context=$(label "$apk")
    case "$context" in u:object_r:*:s0) ;; *) fail 'unexpected/missing SELinux label' ;; esac
    # original + extracted DEX + combined basis + candidate, with reserve.
    space "$dir" 196608
    umask 077
    mkdir "$state" || fail 'state already exists; preserve it and use a fresh staging directory'
    cp -p "$apk" "$state/original.apk"
    check "$state/original.apk" "$old"
    printf '%s\n' "$context" > "$state/context"
    printf '%s\n' "$apk" > "$state/target"
    unzip -p "$state/original.apk" classes.dex > "$state/old.dex"
    check "$state/old.dex" "$dex"
    cat "$state/original.apk" "$state/old.dex" > "$state/basis"
    check "$state/basis" "$basis"
    "$patcher" patch "$state/basis" "$dir/Settings.soundfix.z1pt" "$state/candidate.apk"
    check "$state/candidate.apk" "$new"
    sync
    printf 'Z1_SOUND_FIX_PREPARED target=%s old=%s new=%s\n' "$apk" "$old" "$new"
    exit 0
fi
[ -d "$state" ] && [ ! -L "$state" ] || fail 'prepare must succeed first'
[ "$(cat "$state/target")" = "$apk" ] || fail 'target differs from prepared target'
context=$(cat "$state/context")
case "$context" in u:object_r:*:s0) ;; *) fail 'invalid saved context' ;; esac
check "$state/original.apk" "$old"
if [ "$mode" = apply ]; then
    check "$state/candidate.apk" "$new"
    expected=$old; wanted=$new; source=$state/candidate.apk
else
    expected=$new; wanted=$old; source=$state/original.apk
fi
if [ "$(file_sha256 "$apk")" = "$wanted" ]; then
    [ "$(stat -c '%u:%g:%a' "$apk")" = 0:0:644 ] && [ "$(label "$apk")" = "$context" ] || fail 'already installed but metadata differs'
    printf 'Z1_SOUND_FIX_UNCHANGED mode=%s sha=%s\n' "$mode" "$wanted"
    exit 0
fi
check "$apk" "$expected"
[ "$(stat -c '%u:%g:%a' "$apk")" = 0:0:644 ] && [ "$(label "$apk")" = "$context" ] || fail 'live metadata changed'
source_bytes=$(stat -c '%s' "$source") || fail 'cannot read source APK size'
case "$source_bytes" in ''|*[!0-9]*) fail 'invalid source APK size' ;; esac
# Keep room for the complete new file alongside the live APK, plus 4 MiB.
required_kib=$(( (source_bytes + 1023) / 1024 + 4096 ))
space "${apk%/*}" "$required_kib"
tmp=${apk}.z1sound.$$
[ ! -e "$tmp" ] && [ ! -L "$tmp" ] || fail 'temporary destination exists'
trap 'rm -f "$tmp"' EXIT
cp "$source" "$tmp" || fail 'cannot stage APK beside destination; check system mount state'
check "$tmp" "$wanted"
chown 0:0 "$tmp"
chmod 0644 "$tmp"
chcon "$context" "$tmp"
[ "$(stat -c '%u:%g:%a' "$tmp")" = 0:0:644 ] && [ "$(label "$tmp")" = "$context" ] || fail 'new APK metadata verification failed'
sync
check "$apk" "$expected"
mv -f "$tmp" "$apk"
sync
check "$apk" "$wanted"
printf 'Z1_SOUND_FIX_INSTALLED mode=%s sha=%s; restart Settings explicitly and collect crash log\n' "$mode" "$wanted"
