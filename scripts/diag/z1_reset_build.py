#!/usr/bin/env python3
"""Package the isolated Z1 diagnostic build. Never change the source boot."""
from pathlib import Path
import hashlib
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from z1_prepare_recovery_boot import (contents, cpio, dt_read, make_image,
                                      replace_once, require, split_boot)

BASE = "3a253bd02ebf0f6f4d40b2289b2f05307c948eb5b8d69393f632be03c79fff6d"
PROBE = "z1_reset_probe.sh"


def build(base, tree, dest):
    raw = base.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == BASE, "unexpected boot baseline")
    hdr, kh, _, dt, old = split_boot(raw)
    z = (tree / "arch/arm/boot/zImage").read_bytes()
    require((tree / "include/config/kernel.release").read_text().strip()
            == "7.0.0-rc7-z1+", "wrong module ABI")
    kernel = (tree / "arch/arm/boot/Image").read_bytes()
    for marker in (b"[z1adc]", b"[z1prev]"):
        require(marker in kernel, "missing kernel probe")
    original = contents(*cpio(old))
    require(PROBE not in original, "duplicate probe")
    rc = replace_once(original["init.z1.rc"].decode(), "    start z1_heartbeat\n",
                      "    start z1_heartbeat\n"
                      "    exec_background u:r:init:s0 root root log -- "
                      "/system/bin/sh /z1_reset_probe.sh\n").encode()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "old").write_bytes(old)
        (tmp / "rc").write_bytes(rc)
        subprocess.run([sys.executable, str(HERE.parent / "z1_ramdisk_edit.py"),
                        str(tmp / "old"), str(tmp / "new"), "--replace",
                        f"init.z1.rc={tmp / 'rc'}", "--add", f"{PROBE}={HERE / PROBE}",
                        "--mode", f"{PROBE}=0755"], check=True)
        root = (tmp / "new").read_bytes()
        path = tmp / "dtb"
        path.write_bytes(dt)
        start = int(dt_read(path, "/chosen", "linux,initrd-start"), 16)
        require(start == 0x84100000, "bad initrd start")
        end = start + len(root) - 512
        before = subprocess.check_output(["dtc", "-q", "-I", "dtb", "-O", "dts", path])
        subprocess.run(["fdtput", "-t", "x", path, "/chosen", "linux,initrd-end",
                        f"{end:x}"], check=True)
        after = subprocess.check_output(["dtc", "-q", "-I", "dtb", "-O", "dts", path])
        require([x for x in before.splitlines() if b"linux,initrd-end" not in x] ==
                [x for x in after.splitlines() if b"linux,initrd-end" not in x], "DT drift")
        image = make_image(hdr, kh, z, path.read_bytes(), root)
        _, _, zz, dd, rr = split_boot(image)
        require((zz, dd, rr) == (z, path.read_bytes(), root), "payload mismatch")
        require(int(dt_read(path, "/chosen", "linux,initrd-end"), 16) == end, "DT end")
        body, records = cpio(rr)
        require(contents(body, records) == {**original, "init.z1.rc": rc,
                PROBE: (HERE / PROBE).read_bytes()}, "unexpected ramdisk changes")
        require(next(r for r in records if r["name"] == PROBE)["fields"][1]
                == 0o100755, "bad probe mode")
        dest.mkdir(exist_ok=False)
        for name, data in (("boot_reset_diag.img", image), ("mt6572-z1.dtb", dd),
                           ("rootfs.mtk", rr), ("zImage", zz)):
            (dest / name).write_bytes(data)
            require((dest / name).read_bytes() == data, "disk readback")
            print(hashlib.sha256(data).hexdigest(), name, len(data))
        print("initrd-end", hex(end), "free", 6 * 1024 * 1024 - len(image))


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
