#!/system/bin/sh
# Run synchronously before SurfaceFlinger. Only publish verified archives.
PATH=/system/bin
export PATH
base=/system/media/bootanimation.zip
opt=/system/media/bootanimation-optimizing.zip
/z1cover "$base" /dev/z1normal.zip || exit 1
ln -s /dev/z1normal.zip /dev/z1cover.zip || exit 1
trap 'rm -f /dev/z1movies.tmp' EXIT
cat "$opt" "$base" >/dev/z1movies.tmp || exit 1
/z1opt /dev/z1movies.tmp /dev/z1opt.zip
