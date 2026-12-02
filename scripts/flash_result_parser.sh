#!/bin/bash
# Pure log predicates: no device access. Contracts: mtk_da_handler.py da_w/da_erase.
mtk_normalize_output() {
  printf '%s\n' "$1" | tr '\r' '\n' | sed $'s/\033\\[[0-9;]*[A-Za-z]//g'
}

mtk_output_failed() {
  local out line started=0 pending=0
  local retry='^Preloader - (\[LIB\]: )?Status: Handshake failed, retrying\.\.\.$'
  local detected='^[.]*Port - Device detected :\)$'
  local transfer='^Main - Handling da commands|^(DaHandler|DA_handler|DALegacy|DAXFlash|DAXML) - (Uploading|Writing|Reading|Dumping)|(^|[^[:alnum:]_])(Read|Write):|^(Wrote |Dumped |Formatted sector )'
  local failed='fail(ed|ure)?|usberror|traceback|exception|(^|[^[:alnum:]_])error([^[:alnum:]_]|$)|timed out|timeout|aborted|disconnect|no device|nothing connected|no preloader|not (found|detected)|couldn.t|cannot|can.t'
  out=$(mtk_normalize_output "$1") || return 0
  while IFS= read -r line; do
    line="${line#"${line%%[![:space:]]*}"}"
    line="${line%"${line##*[![:space:]]}"}"
    # An initialization retry is recoverable only before DA/I/O and after a
    # subsequent complete handshake. A later detection cannot erase I/O faults.
    if [[ "$line" =~ $transfer ]]; then
      [ "$pending" -eq 0 ] || return 0
      started=1
    fi
    if [[ "$line" =~ $retry ]]; then
      [ "$started" -eq 0 ] || return 0
      pending=1
    elif [[ "${line,,}" =~ $failed ]]; then
      return 0
    elif [ "$started" -eq 0 ] && [[ "$line" =~ $detected ]]; then
      pending=0
    fi
  done <<< "$out"
  [ "$pending" -ne 0 ]
}

mtk_output_connected() {
  local out line wait_hint hint_lines wait_seen=0 logger_prefix=0
  local retry='^Preloader - (\[LIB\]: )?Status: Handshake failed, retrying\.\.\.$'
  out=$(mtk_normalize_output "$1")
  # The pinned client may omit the Power-off line while waiting. Require at
  # least one complete connection instruction and ONLY known whole hint lines.
  # Neither progress dots nor an informational Hint/fuse/reset line is enough.
  wait_hint="(Power off the phone before connecting\.|For brom mode, press and hold vol up, vol dwn, or all hw buttons and connect usb\.|For preloader mode, don['’]t press any hw button and connect usb\.|No device found\. Please reconnect\.)"
  hint_lines="(Port - Hint:|If it is already connected and on, hold power for 10 seconds to reset\.|fuse library not installed|Preloader - Status: Waiting for PreLoader VCOM, please reconnect mobile/iot device to brom mode)"
  while IFS= read -r line; do
    line="${line#"${line%%[![:space:]]*}"}"
    line="${line%"${line##*[![:space:]]}"}"
    # ColorFormatter prints the logger name on a separate line before ERROR.
    # Only a complete name/retry pair is a known hint; a lone name is unknown.
    if [ "$logger_prefix" -eq 1 ]; then
      [[ "$line" =~ $retry ]] || return 0
      logger_prefix=0
    elif [ "$line" = Preloader ]; then
      logger_prefix=1
      continue
    fi
    if [[ "$line" =~ ^$wait_hint$ ]]; then
      wait_seen=1
    elif [[ "$line" =~ ^$hint_lines$ || "$line" =~ $retry || "$line" =~ ^[.]*$ ]]; then
      :
    else
      return 0
    fi
  done <<< "$out"
  # Transfer/DA output is not whitelisted: it always wins over later hints.
  # Unknown, empty and truncated output is not proof that no destructive I/O
  # occurred. Do not let a loose 'no preloader'/'please reconnect' substring
  # override unknown output (DA may say 'No preloader given' after connecting).
  [ "$wait_seen" -eq 1 ] && [ "$logger_prefix" -eq 0 ] && return 1
  return 0
}

mtk_write_succeeded() {
  local out="$1" rc="$2" expected="$3" last prefix rest
  [ "$rc" -eq 0 ] || return 1
  mtk_output_failed "$out" && return 1
  last=$(mtk_normalize_output "$out" | sed '/^[[:space:]]*$/d' | tail -n 1)
  prefix="Wrote $expected to sector "
  [[ "$last" == "$prefix"* ]] || return 1
  rest=${last#"$prefix"}
  [[ "$rest" =~ ^[0-9]+\ with\ sector\ count\ [1-9][0-9]*\.$ ]]
}

mtk_erase_succeeded() {
  local out="$1" rc="$2" last
  [ "$rc" -eq 0 ] || return 1
  mtk_output_failed "$out" && return 1
  last=$(mtk_normalize_output "$out" | sed '/^[[:space:]]*$/d' | tail -n 1)
  [[ "$last" =~ ^Formatted\ sector\ [0-9]+\ with\ sector\ count\ [1-9][0-9]*\.$ ]]
}
