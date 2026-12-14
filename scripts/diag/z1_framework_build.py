"""Add bounded framework failure traces to the 1300 mAh boot only."""
import hashlib
from pathlib import Path
import subprocess
import sys
from z1_reset_trials import change_end
from z1_prepare_recovery_boot import contents, cpio, edit_rootfs, make_image, replace_once, require, split_boot

HERE = Path(__file__).resolve().parent
BASE = '6be1c15b62d148acd31a6a77370405cf8463f7b39c7929cdaaabf30a603b5831'


def build(base, dest):
    raw = base.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == BASE, 'unknown boot')
    h, kh, k, dt, root = split_boot(raw)
    old = contents(*cpio(root))
    trace = (HERE/'z1_framework_trace.sh').read_text()
    prev = (HERE/'z1_framework_previous.sh').read_text()
    functions = trace[:trace.index('\n(\n')]
    probe = replace_once(old['z1_reset_probe.sh'].decode(), '# Stream only', trace + '\n# Stream only')
    probe += '\n# Keep init from reaping the trace children after the 180s load probe.\nwait\n'
    log = replace_once(old['z1_logpersist.sh'].decode(), 'prepare || exit 1\nstream\n',
                       functions + '\nprepare || exit 1\nstream\n' + prev)
    edits = {'z1_reset_probe.sh': probe.encode(), 'z1_logpersist.sh': log.encode()}
    for script in edits.values():
        subprocess.run(['sh','-n'], input=script, check=True)
    new = edit_rootfs(root, edits)
    dtb, end = change_end(dt, root, new)
    image = make_image(h,kh,k,dtb,new)
    require(len(image) <= 6291456 and contents(*cpio(new)) == {**old, **edits}, 'drift')
    dest.mkdir()
    p = dest/'boot.img'
    p.write_bytes(image)
    require(split_boot(p.read_bytes())[2:] == (k,dtb,new), 'readback')
    digest = hashlib.sha256(image).hexdigest()
    (dest/'SHA256SUMS').write_text(f'{digest}  boot.img\n')
    print(p, digest, len(image), hex(end))


if __name__ == '__main__':
    build(Path(sys.argv[1]), Path(sys.argv[2]))
