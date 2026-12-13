#!/usr/bin/env python3
"""Build independent CPU and Bluetooth trials against the verified Z1 diagnostic boot."""
import argparse
import hashlib
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from z1_prepare_recovery_boot import (contents, cpio, dt_read, edit_rootfs,
                                      make_image, replace_once, require, split_boot)

BASE = "5faef80199ea2ddeb5ced46fcafb7ff1ade3abbec125aab44332da813eb3113b"
BT = "vendor.bluetooth-1-0"


def cpu_trial(stage):
    # The existing early and late writers both preserve a lower maximum.
    # Leave the <3.55 V path, backlight, GPU and boot_completed guard unchanged.
    return replace_once(stage, "\nCPU_CAP_KHZ=1001000\n", "\nCPU_CAP_KHZ=806000\n")


def bt_trial(rc):
    # Pie Stop() sets SVC_DISABLED, even if a service hasn't run yet.
    # Do not block class_start or withhold WMT from Wi-Fi. Bound the experiment
    # in case the Bluetooth framework is itself waiting for a HAL during boot.
    rc = replace_once(rc, "    class_start hal\n",
                      f"    stop {BT}\n    start z1_bt_deadline\n    class_start hal\n")
    return rc + f"""
service z1_bt_deadline /system/bin/sh -c "sleep 110 && setprop sys.z1.bt_release 1"
    disabled
    oneshot
    user root
    seclabel u:r:init:s0

on property:sys.boot_completed=1
    setprop sys.z1.bt_release 1

on property:sys.z1.bt_release=1
    stop z1_bt_deadline
    write /dev/kmsg "[z1bt] releasing Bluetooth HAL"
    start {BT}
"""


def change_end(dt, old, new):
    start = 0x84100000
    old_end = struct.pack(">I", start + len(old) - 512)
    end = start + len(new) - 512
    require(dt.count(old_end) == 1, "ambiguous initrd-end")
    changed = dt.replace(old_end, struct.pack(">I", end))
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "trial.dtb"
        p.write_bytes(changed)
        require(int(dt_read(p, "/chosen", "linux,initrd-start"), 16) == start, "start")
        require(int(dt_read(p, "/chosen", "linux,initrd-end"), 16) == end, "end")
    return changed, end


def build(base, dest):
    raw = base.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == BASE, "wrong diagnostic boot")
    header, kh, kernel, dt, root = split_boot(raw)
    body, entries = cpio(root)
    files = contents(body, entries)
    prior = {e["name"]: body[e["pos"]:e["file_end"]] for e in entries}
    dest.mkdir(exist_ok=False)
    hashes = []
    for tag, name, transform in (("cpu806", "z1stage_boot.sh", cpu_trial),
                                  ("bt_late", "init.rc", bt_trial)):
        data = transform(files[name].decode()).encode()
        if name.endswith(".sh"):
            subprocess.run(["sh", "-n"], input=data, check=True)
        new = edit_rootfs(root, {name: data})
        dtb, end = change_end(dt, root, new)
        image = make_image(header, kh, kernel, dtb, new)
        path = dest / f"boot_{tag}.img"
        path.write_bytes(image)
        readback = path.read_bytes()
        require(readback == image, "disk readback failed")
        _, _, z, d, r = split_boot(readback)
        require((z, d, r) == (kernel, dtb, new), "payload drift")
        b, recs = cpio(r)
        require(contents(b, recs) == {**files, name: data}, "unexpected changes")
        diff = [e["name"] for e in recs if prior[e["name"]] != b[e["pos"]:e["file_end"]]]
        require(diff == [name], "unrelated newc record changed")
        digest = hashlib.sha256(image).hexdigest()
        hashes.append(f"{digest}  {path.name}\n")
        print(path, len(image), digest, hex(end), diff)
    (dest / "SHA256SUMS").write_text("".join(hashes))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("base", type=Path)
    cli.add_argument("dest", type=Path)
    build(**vars(cli.parse_args()))
