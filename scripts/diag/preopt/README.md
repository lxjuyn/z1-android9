# Z1 Android 9 startup comparison

The Dec 14 14:06 capture shows two SystemUI service ANRs with ART verification
on the UI thread and a separate NetworkPolicy timeout 30.47 s after the
disabled-bandwidth warning. The apps image precompiles three packages. The
network image additionally fixes the missed latch signal on that early return.
It does not implement bandwidth accounting. Both require the exact boot and
system bases checked in pack.py. No userdata wipe or boot changes.

Use a fresh disposable working directory with trusted inputs. Set P to this
directory's absolute source path, S and B to absolute base image paths.
Requires Linux user namespaces, static qemu-arm, e2fsprogs, Python 3.11 and smali.

```bash
set -eu
cp "$P"/{env,run} .
mkdir -p root/{proc,sys,dev,system,data/dalvik-cache/arm,data/local/tmp}
cp /usr/bin/qemu-arm-static root/q
debugfs -R "rdump / $PWD/root/system" "$S"
bash "$P/apps"
python3 "$P/pack.py" "$S" "$B" root/system apps apps
python3 "$P/network.py" root
bash "$P/services"
cp root/data/local/tmp/services.{art,odex,vdex} root/system/framework/oat/arm/
python3 "$P/pack.py" "$S" "$B" root/system network network
```

For each output repeat the extraction in a new workspace using the generated
image. Unprivileged rdump can warn about changing ownership. Check for any
other errors. Inspect the image itself for metadata, not the host copy.

```bash
smali assemble -a 28 "$P"/*.smali -o root/data/local/tmp/check.dex
bash "$P/check"
```

Both readbacks passed e2fsck and returned zero from ART for all four paths
under QEMU. Class loading is tested without initialization. Hardware testing
must check package dexopt state, NetworkPolicy timeout, SystemUI ANRs, time
to interactive lock screen and launcher, and any reset independently.
