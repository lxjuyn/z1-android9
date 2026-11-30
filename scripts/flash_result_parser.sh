#!/bin/bash
# Pure log predicates: no device access. Contracts: mtk_da_handler.py da_w/da_erase.
mtk_normalize_output() {
  printf '%s\n' "$1" | tr '\r' '\n' | sed $'s/\033\\[[0-9;]*[A-Za-z]//g'
}

mtk_output_failed() {
  mtk_normalize_output "$1" | grep -qiE '(fail(ed|ure)?|USBError|Traceback|Exception|(^|[^[:alnum:]_])error([^[:alnum:]_]|$)|timed out|timeout|aborted|disconnect|no device|nothing connected|no preloader|not (found|detected)|couldn.t|cannot|can.t)'
}

mtk_output_connected() {
  local out wait_hint hint_lines
  out=$(mtk_normalize_output "$1")
  # The pinned client may omit the Power-off line while waiting. Require at
  # least one complete connection instruction and ONLY known whole hint lines.
  # Neither progress dots nor an informational Hint/fuse/reset line is enough.
  wait_hint="(Power off the phone before connecting\.|For brom mode, press and hold vol up, vol dwn, or all hw buttons and connect usb\.|For preloader mode, don['’]t press any hw button and connect usb\.|No device found\. Please reconnect\.)"
  hint_lines="($wait_hint|Port - Hint:|If it is already connected and on, hold power for 10 seconds to reset\.|fuse library not installed)"
  if printf '%s\n' "$out" | grep -qE "^[[:space:]]*$wait_hint[[:space:]]*$" &&
     ! printf '%s\n' "$out" | grep -qvE "^[[:space:].]*$|^[[:space:]]*$hint_lines[[:space:]]*$"; then
    return 1
  fi
  # Transfer/DA output is not whitelisted: it always wins over later hints.
  # Unknown, empty and truncated output is not proof that no destructive I/O
  # occurred. Do not let a loose 'no preloader'/'please reconnect' substring
  # override unknown output (DA may say 'No preloader given' after connecting).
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
