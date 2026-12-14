# prepare() has validated the owner and mode of previous generations.
(
    [ -n "$keep1" ] && is_id "$keep1" && safe_dir "$base/$keep1" || exit 0
    cd "$base/$keep1" || exit 0
    exec 3>/dev/kmsg || exit 0
    printf '<5>[z1fw-prev] reading previous boot\n' >&3
    for file in kernel.early kernel.latest early.log log.0 log.1 log.2; do
        [ -f "$file" ] && [ ! -L "$file" ] || continue
        tail -c 1048576 "$file"
    done | trace_framework prev
) &
