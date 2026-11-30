#!/bin/bash
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PROJECT=$(CDPATH= cd -- "$HERE/../../../.." && pwd)
ROOT=${Z1_WORKSPACE:-$(CDPATH= cd -- "$PROJECT/.." && pwd)}
NDK=${NDK:-"$ROOT/android-ndk-r26d"}
CC=${CC:-"$NDK/toolchains/llvm/prebuilt/linux-x86_64/bin/armv7a-linux-androideabi28-clang"}
OUT=${1:?usage: build_probe.sh <outdir>}
mkdir -p "$OUT"
"$CC" -fPIE -pie -O2 -Wall -Wextra -Werror \
    -I"$PROJECT/scripts/hal_stub" -o "$OUT/gps-init-probe" \
    "$HERE/gps_init_probe.c" -ldl
printf 'built %s (%s bytes)\n' "$OUT/gps-init-probe" "$(stat -c %s "$OUT/gps-init-probe")"
