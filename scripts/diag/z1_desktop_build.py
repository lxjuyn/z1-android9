#!/usr/bin/env python3
"""Create a boot-only Z1 candidate with one CPU policy owner across desktop entry."""
import hashlib
from pathlib import Path
import subprocess
import sys

from z1_reset_trials import BASE, change_end, cpu_trial
from z1_prepare_recovery_boot import (contents, cpio, edit_rootfs, make_image,
                                      replace_once, require, split_boot)


def guard(src):
    policy = Path(__file__).with_name("z1_desktop_policy.sh").read_text()
    # Retain the verified BCL and shutdown code, keep settings off the control loop.
    prefix = src[:src.index("for p in /sys/")]
    gpu = src[src.index("for d in /sys/class/devfreq/"):src.index("S=/system/bin/settings")]
    settings = src[src.index("S=/system/bin/settings"):src.index("set_gpu_poll()")]
    helpers = src[src.index("set_gpu_poll()"):src.index("select_power_mode()")]
    safety = src[src.index("apply_bcl_audio_bl()"):src.index("while true; do")]
    return (prefix + 'if [ "$1" = --settings ]; then\n' + settings + 'exit 0\nfi\n'
            + gpu + helpers + safety + policy + "\nrun_load_guard\n")


def build(base, dest):
    raw = base.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == BASE, "unexpected boot")
    hdr, kh, kernel, dt, root = split_boot(raw)
    b, recs = cpio(root)
    files = contents(b, recs)
    rc = replace_once(files["init.z1.rc"].decode(), "/z1_pm_guard.sh\n",
                      "/z1_pm_guard.sh --settings\n")
    rc = replace_once(rc, "    wait_for_prop z1stage.status ready\n",
                      "    wait_for_prop z1stage.status ready\n    start z1_load_guard\n")
    rc += """
service z1_load_guard /system/bin/sh /z1_pm_guard.sh --policy
    class core
    disabled
    user root
    group root
    seclabel u:r:init:s0
"""
    edits = {"z1stage_boot.sh": cpu_trial(files["z1stage_boot.sh"].decode()).encode(),
             "z1_pm_guard.sh": guard(files["z1_pm_guard.sh"].decode()).encode(),
             "init.z1.rc": rc.encode()}
    for name, data in edits.items():
        if name.endswith(".sh"):
            subprocess.run(["sh", "-n"], input=data, check=True)
    new = edit_rootfs(root, edits)
    dtb, end = change_end(dt, root, new)
    image = make_image(hdr, kh, kernel, dtb, new)
    dest.mkdir(exist_ok=False)
    path = dest / "boot_desktop.img"
    path.write_bytes(image)
    check = path.read_bytes()
    _, _, z, d, r = split_boot(check)
    require(check == image and (z, d, r) == (kernel, dtb, new), "image drift")
    b2, recs2 = cpio(r)
    require(contents(b2, recs2) == {**files, **edits}, "content drift")
    prior = {e["name"]: b[e["pos"]:e["file_end"]] for e in recs}
    diff = {e["name"] for e in recs2 if prior[e["name"]] != b2[e["pos"]:e["file_end"]]}
    require(diff == edits.keys(), "record drift")
    for name, data in {**edits, "mt6572-z1.dtb": dtb, "rootfs.mtk": new}.items():
        (dest / name).write_bytes(data)
    hashes = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
                     for p in sorted(dest.iterdir()))
    (dest / "SHA256SUMS").write_text(hashes)
    print(path, len(image), hex(end), hashlib.sha256(check).hexdigest())


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))
