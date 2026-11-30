#!/usr/bin/env python3
"""Build an R7 boot-only update from SHA256-pinned inputs; never flash.

JSON keys: base_boot and zimage are {path, sha256}; replacements is a list of
{target, path, sha256} for existing regular ramdisk records. Paths are relative
to the JSON file. The base is fixed to the verified 2026-11-29 comprehensive
boot. Default is preflight only; --build requires a new --output directory.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import z1_prepare_recovery_boot as boot

WORKSPACE = SCRIPTS.parent.parent
BASE_BOOT = WORKSPACE / 'out/r7_comprehensive_20261129/boot.img'
BASE_SHA256 = '0de8a97ebbd15d7dab2e25418863cb6398b38cbdd3f9d81294274b040f78847d'


def pinned(entry, root):
    """Snapshot regular input bytes and verify the caller's hash pin."""
    boot.require(isinstance(entry, dict), 'input must be a hash-pinned object')
    path = Path(entry['path'])
    if not path.is_absolute():
        path = root / path
    boot.require(not path.is_symlink() and path.is_file(), f'not a regular input: {path}')
    expected = entry['sha256']
    boot.require(isinstance(expected, str) and re.fullmatch('[0-9a-f]{64}', expected),
                 'invalid SHA256 pin')
    data = path.read_bytes()
    boot.require(boot.sha(data) == expected, f'SHA256 mismatch: {path}')
    return path.resolve(), data


def check_zimage(data):
    boot.require(len(data) >= 48 and data[36:40] == bytes.fromhex('18286f01'),
                 'invalid ARM zImage magic')
    start, end = struct.unpack_from('<II', data, 40)
    boot.require(start == 0 and end == len(data), 'zImage length/header mismatch')


def check_boot_id(header, kernel_header, zimage, dtb, rootfs):
    digest = hashlib.sha1()
    for part in (kernel_header + zimage + dtb, rootfs, b''):
        digest.update(part)
        digest.update(struct.pack('<I', len(part)))
    boot.require(header[576:608] == digest.digest() + bytes(12), 'Android boot ID mismatch')


def check_targets(rootfs, replacements):
    body, records = boot.cpio(rootfs)
    existing = {r['name']: r for r in records}
    for name in replacements:
        boot.require(name in existing, 'missing replacement record: ' + name)
        boot.require(stat.S_ISREG(existing[name]['fields'][1]), 'replacement not regular: ' + name)
    return body, records


def load_plan(path):
    spec = json.loads(path.read_text())
    base_path, base = pinned(spec['base_boot'], path.parent)
    boot.require(base_path == BASE_BOOT.resolve() and boot.sha(base) == BASE_SHA256,
                 'base_boot must be the verified 2026-11-29 comprehensive boot')
    _, zimage = pinned(spec['zimage'], path.parent)
    check_zimage(zimage)
    replacements = {}
    entries = spec.get('replacements', [])
    boot.require(isinstance(entries, list), 'replacements must be a list')
    for entry in entries:
        name = entry['target']
        boot.require(isinstance(name, str) and name not in replacements, 'invalid/duplicate target')
        _, replacements[name] = pinned(entry, path.parent)
    sections = boot.split_boot(base)
    check_zimage(sections[2])
    check_boot_id(*sections)
    check_targets(sections[4], replacements)
    return spec, base, zimage, replacements


def update_rootfs(rootfs, replacements):
    body, records = check_targets(rootfs, replacements)
    old = boot.contents(body, records)
    changed = {name: data for name, data in replacements.items() if data != old[name]}
    updated = boot.edit_rootfs(rootfs, changed) if changed else rootfs
    new_body, new_records = boot.cpio(updated)
    boot.require(boot.contents(new_body, new_records) == old | changed, 'cpio content mismatch')
    boot.require(len(records) == len(new_records), 'cpio record count changed')
    for before, after in zip(records, new_records):
        name = before['name']
        boot.require(name == after['name'], 'cpio order changed')
        if name in changed:
            a, b = list(before['fields']), list(after['fields'])
            a[6] = b[6]  # Content replacement may change only the filesize field.
            boot.require(a == b and stat.S_ISREG(b[1]), 'cpio metadata changed: ' + name)
            old_header = bytearray(body[before['pos']:before['hdr_end']])
            new_header = bytearray(new_body[after['pos']:after['hdr_end']])
            old_header[54:62] = new_header[54:62]
            boot.require(old_header == new_header, 'cpio header/name padding changed: ' + name)
        else:
            boot.require(body[before['pos']:before['file_end']] ==
                         new_body[after['pos']:after['file_end']],
                         'untouched cpio record changed: ' + name)
    boot.require(body[records[-1]['file_end']:] == new_body[new_records[-1]['file_end']:],
                 'cpio trailing padding changed')
    boot.require(rootfs[:4] == updated[:4] and rootfs[8:512] == updated[8:512],
                 'MTK ROOTFS header changed beyond length')
    return updated, sorted(changed)


def build_image(base, zimage, replacements):
    header, kh, _, original_dt, rootfs = boot.split_boot(base)
    check_zimage(zimage)
    updated, changed = update_rootfs(rootfs, replacements)
    with tempfile.TemporaryDirectory(prefix='z1-boot-only-dtb-') as td:
        dt = Path(td) / 'appended.dtb'
        dt.write_bytes(original_dt)
        start = int(boot.dt_read(dt, '/chosen', 'linux,initrd-start'), 16)
        boot.require(start == 0x84100000, 'unexpected LK initrd start')
        old_end = boot.dt_read(dt, '/chosen', 'linux,initrd-end')
        end = start + len(updated) - 512
        subprocess.run(['fdtput', '-t', 'x', str(dt), '/chosen', 'linux,initrd-end', f'{end:x}'], check=True)
        new_dt = dt.read_bytes()
        # Reversing this property must recover every byte of the base DTB.
        subprocess.run(['fdtput', '-t', 'x', str(dt), '/chosen', 'linux,initrd-end', old_end], check=True)
        boot.require(dt.read_bytes() == original_dt, 'DTB changed beyond initrd-end')
    image = boot.make_image(header, kh, zimage, new_dt, updated)
    sections = boot.split_boot(image)
    check_boot_id(*sections)
    boot.require(sections[2:] == (zimage, new_dt, updated), 'packed payload readback mismatch')
    expected_header = bytearray(header)
    expected_header[8:12] = sections[0][8:12]
    expected_header[16:20] = sections[0][16:20]
    expected_header[576:608] = sections[0][576:608]
    boot.require(bytes(expected_header) == sections[0], 'Android header changed beyond sizes/ID')
    expected_kh = bytearray(kh)
    expected_kh[4:8] = sections[1][4:8]
    boot.require(bytes(expected_kh) == sections[1], 'MTK KERNEL header changed beyond length')
    info = dict(sha256=boot.sha(image), bytes=len(image), headroom_bytes=boot.LIMIT - len(image),
                zimage_sha256=boot.sha(zimage), dtb_sha256=boot.sha(new_dt),
                dtb_changed_properties=['/chosen/linux,initrd-end'] if new_dt != original_dt else [],
                initrd_start=hex(start), initrd_end=hex(end), rootfs_body_bytes=len(updated) - 512,
                rootfs_sha256=boot.sha(updated), cpio_changed_records=changed,
                ramdisk_replacements={name: boot.sha(data) for name, data in sorted(replacements.items())})
    return image, new_dt, updated, info


def checksums(directory):
    files = sorted(p for p in directory.rglob('*') if p.is_file() and p.name != 'SHA256SUMS')
    listing = ''.join(f'{boot.sha(p.read_bytes())}  {p.relative_to(directory)}\n' for p in files)
    (directory / 'SHA256SUMS').write_text(listing)
    for line in listing.splitlines():
        expected, name = line.split('  ', 1)
        boot.require(boot.sha((directory / name).read_bytes()) == expected, 'published hash mismatch: ' + name)


def execute(spec_path, output, archive):
    output, archive = output.resolve(), archive.resolve()
    boot.require(not output.exists() and not archive.exists(), 'output/archive already exists')
    boot.require(output != archive and output not in archive.parents and archive not in output.parents,
                 'output/archive overlap')
    spec, base, zimage, replacements = load_plan(spec_path)
    first = build_image(base, zimage, replacements)
    second = build_image(base, zimage, replacements)
    boot.require(first == second, 'boot build is not deterministic')
    image, dtb, rootfs, info = first
    manifest = dict(status='HOST_VERIFIED_NOT_FLASHED', inputs=spec, boot=info,
                    deterministic_double_build=True,
                    builder_sha256=boot.sha(Path(__file__).read_bytes()),
                    helpers={name: boot.sha((SCRIPTS / name).read_bytes()) for name in
                             ('z1_prepare_recovery_boot.py', 'z1_ramdisk_edit.py')},
                    needs_board_validation=['boot partition readback', 'cold boot', 'updated ramdisk payloads'])
    # New directories only. The base and all supplied input files stay untouched.
    output.parent.mkdir(parents=True, exist_ok=True)
    archive.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.z1-boot-only-', dir=output.parent) as td:
        work = Path(td)
        for name, data in [('boot.img', image), ('appended.dtb', dtb), ('rootfs.bin', rootfs), ('zImage', zimage)]:
            (work / name).write_bytes(data)
        (work / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
        payload_dir = work / 'inputs'
        payload_dir.mkdir()
        for index, (name, data) in enumerate(sorted(replacements.items())):
            (payload_dir / f'{index:03d}.payload').write_bytes(data)
        checksums(work)
        # Archive first, immediately after successful build/readback checks.
        # Keep the archive if publishing the working copy later fails.
        shutil.copytree(work, archive)
        checksums(archive)
        os.rename(work, output)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--build', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--archive', type=Path)
    args = parser.parse_args()
    try:
        if not args.build:
            spec, base, zimage, replacements = load_plan(args.manifest)
            print(json.dumps(dict(status='PREFLIGHT_PASSED_NOT_BUILT', base_sha256=boot.sha(base),
                                  zimage_sha256=boot.sha(zimage), targets=sorted(replacements)), indent=2))
            return
        boot.require(args.output is not None, '--output required for --build')
        archive = args.archive or WORKSPACE / 'bridge_backups/products' / (
            'products_r7_boot_only_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
        print(json.dumps(execute(args.manifest, args.output, archive), indent=2))
        print('ARCHIVE', archive)
    except (KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f'boot-only build failed: {exc}\n')


if __name__ == '__main__':
    main()
