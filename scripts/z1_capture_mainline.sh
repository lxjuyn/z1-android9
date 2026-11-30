#!/bin/bash
# 抓 mainline kernel 启动日志；同一 by-id 断线后自动重连并续写。
# C3 IDF 固件 UART1 固定 921600；PC 侧 USB CDC line coding 始终保持 115200。
# 用法: z1_capture_mainline.sh [max_seconds] [image]（默认 3600 秒）
set -u

MAX="${1:-3600}"
IMAGE="${2:-${Z1_IMAGE:-}}"
IMAGE_SHA256="${Z1_IMAGE_SHA256:-}"
LOG_DIR=${Z1_CAPTURE_LOG_DIR:-/home/lxj/claude/6572/mainline_recon}
LOCK_FILE=${Z1_CAPTURE_LOCK_FILE:-/tmp/z1_mainline_capture.lock}
PID_FILE=${Z1_CAPTURE_PID_FILE:-/tmp/z1_mainline_capture.pid}
RETRY_SECONDS=${Z1_CAPTURE_RETRY_SECONDS:-1}
PID_FILE_CREATED=0
LOG=
CAP_PID=
READER_STATUS=not-started

case "$MAX" in
    ''|*[!0-9]*) printf 'ERROR: max_seconds must be a positive integer\n' >&2; exit 2 ;;
esac
[ "$MAX" -gt 0 ] || { printf 'ERROR: max_seconds must be greater than zero\n' >&2; exit 2; }
case "$RETRY_SECONDS" in
    ''|*[!0-9]*|0) printf 'ERROR: retry_seconds must be a positive integer\n' >&2; exit 2 ;;
esac
[ "$RETRY_SECONDS" -le 60 ] || { printf 'ERROR: retry_seconds must be <= 60\n' >&2; exit 2; }

PORT="${C3_PORT:-}"
PORT_KIND=c3-usb-cdc
if [ -z "$PORT" ]; then
    link=
    for pat in 'usb-Espressif_USB_JTAG_serial_debug_unit_*' \
               'usb-GigaDevice_*' 'usb-1a86_*' 'usb-QinHeng_*'; do
        link=$(find /dev/serial/by-id -maxdepth 1 -type l -name "$pat" 2>/dev/null | head -n1)
        [ -n "$link" ] && break
    done
    [ -n "$link" ] && PORT=$link
fi
[ -n "$PORT" ] || {
    printf 'ERROR: USB serial port not found (Espressif / GigaDevice / 1a86 / QinHeng by-id)\n' >&2
    printf 'Available /dev/serial/by-id ports:\n' >&2
    ls -1 /dev/serial/by-id/ 2>/dev/null | sed 's/^/  /' >&2 || printf '  (none)\n' >&2
    exit 1
}
# Pin an explicit tty node to its stable identity when one exists. Never
# rediscover another adapter after disconnect (a gadget may take ttyUSB0).
if [ -c "$PORT" ] && [[ "$PORT" != /dev/serial/by-id/* ]]; then
    for link in /dev/serial/by-id/*; do
        if [ -L "$link" ] && [ "$(readlink -f "$link")" = "$(readlink -f "$PORT")" ]; then
            PORT=$link
            break
        fi
    done
fi
case "$PORT" in
    *usb-1a86_*|*usb-QinHeng_*|/dev/ttyUSB*) PORT_KIND=ch340-uart ;;
esac
if [ -n "${Z1_CAPTURE_PORT_KIND:-}" ]; then
    PORT_KIND=$Z1_CAPTURE_PORT_KIND
fi
case "$PORT_KIND" in
    c3-usb-cdc)
        HOST_BAUD=115200
        UART1_BAUD=921600
        ;;
    ch340-uart)
        # CH340 wire baud must match the current Z1 console.
        HOST_BAUD=921600
        UART1_BAUD=921600
        ;;
    *)
        printf 'ERROR: unsupported capture port kind: %s\n' "$PORT_KIND" >&2
        exit 1
        ;;
esac
# Z1_CAPTURE_BAUD 可覆盖旧镜像的抓取波特率；
# CH340 直连时 wire baud == console baud, 同步 UART1_BAUD。
if [ -n "${Z1_CAPTURE_BAUD:-}" ]; then
    HOST_BAUD=$Z1_CAPTURE_BAUD
    [ "$PORT_KIND" = ch340-uart ] && UART1_BAUD=$Z1_CAPTURE_BAUD
fi

if [ -n "$IMAGE" ]; then
    [ -f "$IMAGE" ] && [ -r "$IMAGE" ] || { printf 'ERROR: image is not a readable regular file: %s\n' "$IMAGE" >&2; exit 1; }
    IMAGE=$(readlink -f "$IMAGE")
    if [ -z "$IMAGE_SHA256" ]; then
        IMAGE_SHA256=$(sha256sum "$IMAGE") || { printf 'ERROR: cannot hash image: %s\n' "$IMAGE" >&2; exit 1; }
        IMAGE_SHA256=${IMAGE_SHA256%% *}
        IMAGE_HASH_SOURCE=computed
    else
        IMAGE_HASH_SOURCE=supplied
    fi
else
    IMAGE='<not-supplied>'
    IMAGE_SHA256='<not-supplied>'
    IMAGE_HASH_SOURCE=not-supplied
fi

if ! exec 9>"$LOCK_FILE"; then
    printf 'ERROR: cannot open capture lock: %s\n' "$LOCK_FILE" >&2
    exit 1
fi
if ! flock -n 9; then
    printf 'ERROR: another Z1 capture is already running\n' >&2
    exit 1
fi

cleanup() {
    local rc=$?
    trap - EXIT INT TERM HUP
    if [ -n "$CAP_PID" ] && kill -0 "$CAP_PID" 2>/dev/null; then
        # Reader runs in its own session; terminate timeout and tr together.
        kill -TERM -- "-$CAP_PID" 2>/dev/null || kill "$CAP_PID" 2>/dev/null || true
        wait "$CAP_PID" 2>/dev/null || true
    fi
    if [ -n "$LOG" ] && [ -e "$LOG" ]; then
        {
            printf 'capture_end=%s\n' "$(date -Is 2>/dev/null || date)"
            printf 'reader_status=%s\n' "$READER_STATUS"
            printf 'script_exit_status=%s\n' "$rc"
        } >&3 2>/dev/null || true
        exec 3>&- 2>/dev/null || true
    fi
    [ "$PID_FILE_CREATED" = 1 ] && rm -f "$PID_FILE"
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM HUP

if ! mkdir -p "$LOG_DIR"; then
    printf 'ERROR: cannot create log directory: %s\n' "$LOG_DIR" >&2
    exit 1
fi
LOG="$LOG_DIR/z1_boot_mainline_$(date +%Y%m%d_%H%M%S 2>/dev/null || echo boot).log"
if [ -e "$LOG" ]; then
    LOG="${LOG%.log}_$$.log"
fi
if ! exec 3>>"$LOG"; then
    printf 'ERROR: cannot open log: %s\n' "$LOG" >&2
    exit 1
fi

{
    printf 'capture_start=%s\n' "$(date -Is 2>/dev/null || date)"
    printf 'script=%s\n' "$0"
    printf 'max_seconds=%s\n' "$MAX"
    printf 'port=%s\n' "$PORT"
    printf 'port_kind=%s\n' "$PORT_KIND"
    printf 'bridge_usb_line_coding=%s\n' "$HOST_BAUD"
    printf 'bridge_uart1_baud=%s\n' "$UART1_BAUD"
    printf 'image=%s\n' "$IMAGE"
    printf 'image_sha256=%s\n' "$IMAGE_SHA256"
    printf 'image_hash_source=%s\n' "$IMAGE_HASH_SOURCE"
    printf '%s\n' 'capture_payload_begin'
} >&3 || { printf 'ERROR: cannot write capture metadata: %s\n' "$LOG" >&2; exit 1; }

PAYLOAD_BEGIN_BYTES=$(wc -c < "$LOG" 2>/dev/null || printf 0)
printf '%s\n' "$$" > "$PID_FILE" || { printf 'ERROR: cannot write PID file: %s\n' "$PID_FILE" >&2; exit 1; }
PID_FILE_CREATED=1
DEADLINE=$((SECONDS + MAX))
CONNECTIONS=0
WAITING=0
printf '[cap] watching: port=%s kind=%s host=%s UART1=%s log=%s max=%ss\n' "$PORT" "$PORT_KIND" "$HOST_BAUD" "$UART1_BAUD" "$LOG" "$MAX"
while [ "$SECONDS" -lt "$DEADLINE" ]; do
    if [ -c "$PORT" ] && stty -F "$PORT" "$HOST_BAUD" raw -echo -echoe -echok -echoctl -echoke 2>/dev/null; then
        CONNECTIONS=$((CONNECTIONS + 1))
        WAITING=0
        REMAINING=$((DEADLINE - SECONDS))
        [ "$REMAINING" -gt 0 ] || break
        printf '\n[cap] connected=%s port=%s target=%s baud=%s time=%s\n' "$CONNECTIONS" "$PORT" "$(readlink -f "$PORT")" "$HOST_BAUD" "$(date -Is)" >&3
        printf '[cap] ready: connection=%s port=%s baud=%s\n' "$CONNECTIONS" "$PORT" "$HOST_BAUD"
        # No drain: keep the first boot byte. Reopen on every attempt because
        # an fd from a removed USB adapter will never follow its replacement.
        setsid timeout --foreground "$REMAINING" stdbuf -o0 tr -d '\000' < "$PORT" >&3 2>&3 &
        CAP_PID=$!
        if wait "$CAP_PID"; then READER_STATUS=0; else READER_STATUS=$?; fi
        CAP_PID=
        [ "$SECONDS" -lt "$DEADLINE" ] || break
        printf '\n[cap] disconnected status=%s time=%s; waiting for same port\n' "$READER_STATUS" "$(date -Is)" >&3
    elif [ "$WAITING" = 0 ]; then
        printf '\n[cap] waiting port=%s time=%s\n' "$PORT" "$(date -Is)" >&3
        WAITING=1
    fi
    REMAINING=$((DEADLINE - SECONDS))
    [ "$REMAINING" -gt 0 ] || break
    DELAY=$RETRY_SECONDS
    [ "$DELAY" -le "$REMAINING" ] || DELAY=$REMAINING
    sleep "$DELAY"
done
TOTAL_BYTES=$(wc -c < "$LOG" 2>/dev/null || printf 0)
PAYLOAD_BYTES=$((TOTAL_BYTES - PAYLOAD_BEGIN_BYTES))
printf 'capture_payload_end\nreader_status=%s\npayload_bytes=%s\n' "$READER_STATUS" "$PAYLOAD_BYTES" >&3
printf '[cap] finished: reader_status=%s payload_bytes=%s log=%s\n' "$READER_STATUS" "$PAYLOAD_BYTES" "$LOG"

# A deadline is expected, including time spent waiting for reconnection.
# No serial command is sent or replayed by this capture-only loop.
exit 0
