#!/usr/bin/env python3
"""Build a pinned boot-only experiment; never connect to or flash a device.

Input JSON: base_boot {path, sha256}, zimage {path, sha256}, optional
replacements {cpio_name: {path, sha256, old_sha256}}, and experiment text.
Paths are relative to the input JSON. Existing outputs are never overwritten.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile

import z1_prepare_recovery_boot as boot


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pinned(spec, parent):
    data = (parent / spec['path']).read_bytes()
    boot.require(sha(data) == spec['sha256'], 'input hash mismatch: ' + spec['path'])
    return data


def construct(spec, parent, work):
    raw = pinned(spec['base_boot'], parent)
    header, kh, _, dtb, rootfs = boot.split_boot(raw)
    zimage = pinned(spec['zimage'], parent)
    boot.require(len(zimage) >= 48, 'short zImage')
    boot.require(struct.unpack_from('<I', zimage, 0x24)[0] == 0x016f2818,
                 'bad ARM zImage magic')
    boot.require(struct.unpack_from('<I', zimage, 0x2c)[0] == len(zimage),
                 'zImage length mismatch (must not include DTB)')
    old_body, old_records = boot.cpio(rootfs)
    old = boot.contents(old_body, old_records)
    replacements = {}
    for name, entry in spec.get('replacements', {}).items():
        boot.require(name in old, 'replacement name absent: ' + name)
        boot.require(sha(old[name]) == entry['old_sha256'], 'old record hash mismatch: ' + name)
        replacements[name] = pinned(entry, parent)
        boot.require(replacements[name] != old[name], 'replacement is unchanged: ' + name)
    updated = boot.edit_rootfs(rootfs, replacements) if replacements else rootfs
    dt = work / 'appended.dtb'
    dt.write_bytes(dtb)
    start = int(boot.dt_read(dt, '/chosen', 'linux,initrd-start'), 16)
    old_end = boot.dt_read(dt, '/chosen', 'linux,initrd-end')
    boot.require(start == 0x84100000, 'unexpected initrd start')
    boot.require(int(old_end, 16) == start + len(rootfs) - 512, 'base initrd-end mismatch')
    end = start + len(updated) - 512
    if updated != rootfs:
        subprocess.run(['fdtput', '-t', 'x', str(dt), '/chosen', 'linux,initrd-end', f'{end:x}'], check=True)
    new_dt = dt.read_bytes()
    undo = work / 'dtb-undo-check'
    undo.write_bytes(new_dt)
    subprocess.run(['fdtput', '-t', 'x', str(undo), '/chosen', 'linux,initrd-end', old_end], check=True)
    boot.require(undo.read_bytes() == dtb, 'DTB changed beyond initrd-end')
    undo.unlink()
    image = boot.make_image(header, kh, zimage, new_dt, updated)
    _, _, check_zi, check_dt, check_rd = boot.split_boot(image)
    boot.require((check_zi, check_dt, check_rd) == (zimage, new_dt, updated), 'packed payload mismatch')
    new_body, new_records = boot.cpio(check_rd)
    new = boot.contents(new_body, new_records)
    boot.require(list(old) == list(new), 'cpio names/order changed')
    changed = sorted(n for n in old if old[n] != new[n])
    boot.require(changed == sorted(replacements), 'unexpected cpio content changes')
    for a, b in zip(old_records, new_records):
        af, bf = list(a['fields']), list(b['fields'])
        af[6] = bf[6] = 0  # newc filesize; all other metadata is invariant
        boot.require(af == bf, 'cpio metadata changed: ' + a['name'])
        if a['name'] not in replacements:
            boot.require(old_body[a['pos']:a['file_end']] == new_body[b['pos']:b['file_end']],
                         'unmodified record changed: ' + a['name'])
    return image, zimage, new_dt, updated, {
        'status': 'HOST_VERIFIED_NOT_FLASHED', 'experiment': spec['experiment'],
        'base_boot_sha256': sha(raw), 'boot_sha256': sha(image),
        'boot_bytes': len(image), 'partition_limit_bytes': boot.LIMIT,
        'headroom_bytes': boot.LIMIT-len(image), 'zimage_sha256': sha(zimage),
        'dtb_sha256': sha(new_dt), 'rootfs_sha256': sha(updated),
        'initrd_start': hex(start), 'initrd_end': hex(end),
        'dtb_changed_properties': [] if new_dt == dtb else ['/chosen/linux,initrd-end'],
        'cpio_changed_records': changed,
        'replacement_hashes': {n: sha(new[n]) for n in changed},
        'system_image_written': False, 'board_tested': False,
    }


def build(inputs, output):
    inputs, output = Path(inputs).resolve(), Path(output).resolve()
    boot.require(not output.exists(), 'output already exists')
    spec = json.loads(inputs.read_text())
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.boot-candidate-', dir=output.parent) as td:
        work = Path(td)
        first = construct(spec, inputs.parent, work)
        second = construct(spec, inputs.parent, work)
        boot.require(first == second, 'two builds differ')
        image, zi, dt, rd, report = first
        report['two_builds_byte_identical'] = True
        report['builder_sha256'] = sha(Path(__file__).read_bytes())
        report['helper_sha256'] = sha(Path(boot.__file__).read_bytes())
        for name, data in [('boot.img', image), ('zImage', zi), ('appended.dtb', dt), ('rootfs.bin', rd),
                           ('rollback.boot.img', pinned(spec['base_boot'], inputs.parent))]:
            (work / name).write_bytes(data)
        (work / 'input-pins.json').write_text(json.dumps(spec, indent=2) + '\n')
        (work / 'manifest.json').write_text(json.dumps(report, indent=2) + '\n')
        (work / 'SHA256SUMS').write_text(''.join(f'{sha(p.read_bytes())}  {p.name}\n'
            for p in sorted(work.iterdir()) if p.is_file()))
        os.rename(work, output)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.inputs, args.output), indent=2))
