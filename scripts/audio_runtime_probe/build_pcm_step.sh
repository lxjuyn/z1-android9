#!/bin/sh
set -eu
BASE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(CDPATH= cd -- "$BASE/../../.." && pwd)
TOOLCHAIN="$ROOT/android-ndk-r26d/toolchains/llvm/prebuilt/linux-x86_64/bin"
OUT="$BASE/build"
ARCHIVE="$ROOT/bridge_backups/products/products_pcm_step_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$OUT" "$ARCHIVE"
FLAGS='-std=c11 -O2 -g0 -Wall -Wextra -Werror -Wconversion -Wshadow -Wformat=2 -D_FORTIFY_SOURCE=2'
${CC:-cc} $FLAGS -o "$OUT/pcm-step-host" "$BASE/pcm_step.c"
"$TOOLCHAIN/armv7a-linux-androideabi28-clang" $FLAGS -fPIE -pie -o "$OUT/pcm-step-arm" "$BASE/pcm_step.c"
"$TOOLCHAIN/llvm-strip" --strip-all "$OUT/pcm-step-arm"
cp "$BASE/pcm_step.c" "$BASE/build_pcm_step.sh" "$OUT/pcm-step-arm" "$OUT/pcm-step-host" "$ARCHIVE/"
file "$OUT/pcm-step-arm" | tee "$ARCHIVE/build.log"
readelf -h "$OUT/pcm-step-arm" >> "$ARCHIVE/build.log"
readelf -d "$OUT/pcm-step-arm" >> "$ARCHIVE/build.log"
(cd "$ARCHIVE" && sha256sum pcm_step.c build_pcm_step.sh pcm-step-arm pcm-step-host > SHA256SUMS)
printf 'ARCHIVE=%s\nARM=%s\n' "$ARCHIVE" "$OUT/pcm-step-arm"
