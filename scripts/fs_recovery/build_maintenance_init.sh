#!/usr/bin/env bash
# Offline only: builds and tests a PID1 binary, never builds/flashes boot.img.
set -euo pipefail
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
workspace=$(cd -- "$script_dir/../../.." && pwd)
stamp=$(date +%Y%m%d_%H%M%S)
output=${1:-"$workspace/out/fs_maintenance_init_$stamp"}
archive="$workspace/bridge_backups/products/products_fs_maintenance_init_$stamp"
if [[ -e "$output" ]]; then
    printf 'Refusing to overwrite existing output: %s\n' "$output" >&2
    exit 2
fi
mkdir -p -- "$output" "$archive"
exec > >(tee "$output/build.log") 2>&1
printf 'Source: %s\nOutput: %s\nArchive: %s\n' "$script_dir" "$output" "$archive"
arm-linux-gnueabihf-gcc --version | head -1
arm-linux-gnueabihf-gcc -std=gnu11 -Os -static -s \
    -ffunction-sections -fdata-sections -Wl,--gc-sections -Wl,--build-id=none \
    -Wall -Wextra -Werror "$script_dir/z1_maintenance_init.c" \
    -o "$output/z1_maintenance_init.arm"
# Archive immediately, before any later test can fail.
cp -p -- "$output/z1_maintenance_init.arm" "$archive/"
cp -p -- "$script_dir/z1_maintenance_init.c" "$archive/"
(cd -- "$archive" && sha256sum z1_maintenance_init.arm > SHA256SUMS)
sha256sum "$output/z1_maintenance_init.arm"
stat -c 'ARM bytes: %s' "$output/z1_maintenance_init.arm"
file "$output/z1_maintenance_init.arm" | tee "$output/file.txt"
arm-linux-gnueabihf-readelf -h -l "$output/z1_maintenance_init.arm" > "$output/readelf.txt"
if rg -q 'INTERP|DYNAMIC' "$output/readelf.txt"; then
    printf 'FAIL: binary is not standalone static ELF\n' >&2
    exit 1
fi
gcc -std=gnu11 -Os -Wall -Wextra -Werror -Wno-unused-function \
    "$script_dir/test_z1_maintenance_init.c" -o "$output/host_test"
"$output/host_test" > "$output/host_test.log" 2>&1
tail -1 "$output/host_test.log"
nm -u "$output/host_test" > "$output/host_test.undefined.txt"
if rg -q ' U (mount|mknod|lstat|fstat|statfs|mkdir|open|ioctl|setsid|tcsetpgrp|dup2|chdir|execve|waitpid)(@|$)' \
    "$output/host_test.undefined.txt"; then
    printf 'FAIL: host test contains an unstubbed privileged operation\n' >&2
    exit 1
fi
gcc -std=gnu11 -O1 -g -Wall -Wextra -Werror -Wno-unused-function \
    -fsanitize=address,undefined -fno-omit-frame-pointer \
    "$script_dir/test_z1_maintenance_init.c" -o "$output/host_test_sanitized"
"$output/host_test_sanitized" > "$output/host_test_sanitized.log" 2>&1
tail -1 "$output/host_test_sanitized.log"
qemu-arm -strace "$output/z1_maintenance_init.arm" --help > "$output/qemu_help.log" 2>&1
qemu-arm -strace "$output/z1_maintenance_init.arm" --self-check > "$output/qemu_self_check.log" 2>&1
set +e
qemu-arm -strace "$output/z1_maintenance_init.arm" > "$output/qemu_non_pid1.log" 2>&1
rc=$?
set -e
if [[ "$rc" != 2 ]]; then
    printf 'FAIL: non-PID1 returned %s instead of 2\n' "$rc" >&2
    exit 1
fi
if rg -n '^[0-9]+ (mount|mknod|mknodat|execve|ioctl)\(' "$output"/qemu_*.log; then
    printf 'FAIL: harmless QEMU invocation reached a privileged operation\n' >&2
    exit 1
fi
cp -p -- "$script_dir/test_z1_maintenance_init.c" "$script_dir/build_maintenance_init.sh" "$output/"
cp -p -- "$output"/*.log "$output"/*.txt "$archive/"
printf 'PASS: host faults, ASAN/UBSAN, static ARM ELF and harmless QEMU guards.\n'
