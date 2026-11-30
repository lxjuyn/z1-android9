"""Real R7 boot readback and rejected-input tests for boot-only iteration."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/z1deploy'))
import z1_build_r7_boot_only as build


class PinTests(unittest.TestCase):
    def test_wrong_hash_and_symlink_are_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            (work / 'payload').write_bytes(b'regular payload')
            pin = dict(path='payload', sha256=build.boot.sha(b'regular payload'))
            self.assertEqual(build.pinned(pin, work)[1], b'regular payload')
            with self.assertRaisesRegex(ValueError, 'SHA256 mismatch'):
                build.pinned(pin | dict(sha256='0' * 64), work)
            (work / 'link').symlink_to(work / 'payload')
            with self.assertRaisesRegex(ValueError, 'not a regular input'):
                build.pinned(pin | dict(path='link'), work)


@unittest.skipUnless(build.BASE_BOOT.is_file(), 'verified 11/29 boot fixture absent')
class RealBootTests(unittest.TestCase):
    def test_roundtrip_preserves_dtb_metadata_and_all_other_cpio_records(self):
        base = build.BASE_BOOT.read_bytes()
        _, _, zimage, old_dt, rootfs = build.boot.split_boot(base)
        old_body, old_records = build.boot.cpio(rootfs)
        old = build.boot.contents(old_body, old_records)
        target = 'z1_audio_probe.sh'
        replacement = old[target] + b'\n# boot-only regression replacement\n'
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            (work / 'zImage').write_bytes(zimage)
            (work / 'replacement').write_bytes(replacement)
            spec = dict(base_boot=dict(path=str(build.BASE_BOOT), sha256=build.BASE_SHA256),
                        zimage=dict(path='zImage', sha256=build.boot.sha(zimage)),
                        replacements=[dict(target=target, path='replacement', sha256=build.boot.sha(replacement))])
            plan = work / 'plan.json'
            plan.write_text(json.dumps(spec))
            _, pinned_base, pinned_zimage, replacements = build.load_plan(plan)
            first = build.build_image(pinned_base, pinned_zimage, replacements)
            second = build.build_image(pinned_base, pinned_zimage, replacements)
            self.assertEqual(first, second)
            image, dtb, updated, info = first
            self.assertLessEqual(len(image), 6 * 1024 * 1024)
            self.assertEqual(build.boot.split_boot(image)[2:], (zimage, dtb, updated))
            self.assertEqual(info['cpio_changed_records'], [target])
            self.assertEqual(int(info['initrd_end'], 16), 0x84100000 + len(updated) - 512)
            new_body, new_records = build.boot.cpio(updated)
            self.assertEqual(build.boot.contents(new_body, new_records), old | {target: replacement})
            for before, after in zip(old_records, new_records):
                self.assertEqual(before['name'], after['name'])
                before_fields, after_fields = list(before['fields']), list(after['fields'])
                before_fields[6] = after_fields[6]
                self.assertEqual(before_fields, after_fields)
                if before['name'] != target:
                    self.assertEqual(old_body[before['pos']:before['file_end']],
                                     new_body[after['pos']:after['file_end']])
            original_path, new_path = work / 'original.dtb', work / 'new.dtb'
            original_path.write_bytes(old_dt)
            new_path.write_bytes(dtb)
            original_end = build.boot.dt_read(original_path, '/chosen', 'linux,initrd-end')
            subprocess.run(['fdtput', '-t', 'x', str(new_path), '/chosen', 'linux,initrd-end', original_end], check=True)
            self.assertEqual(new_path.read_bytes(), old_dt)
            self.assertEqual(build.BASE_BOOT.read_bytes(), base)
            output, archive = work / 'output', work / 'archive'
            manifest = build.execute(plan, output, archive)
            self.assertTrue(manifest['deterministic_double_build'])
            self.assertEqual((output / 'boot.img').read_bytes(), image)
            self.assertEqual((archive / 'boot.img').read_bytes(), image)
            self.assertEqual((output / 'SHA256SUMS').read_bytes(), (archive / 'SHA256SUMS').read_bytes())
            with self.assertRaisesRegex(ValueError, 'output/archive already exists'):
                build.execute(plan, output, archive)

    def test_nonregular_and_missing_records_cannot_be_replaced(self):
        rootfs = build.boot.split_boot(build.BASE_BOOT.read_bytes())[4]
        with self.assertRaisesRegex(ValueError, 'replacement not regular: product'):
            build.update_rootfs(rootfs, {'product': b'not a symlink anymore'})
        with self.assertRaisesRegex(ValueError, 'missing replacement record'):
            build.update_rootfs(rootfs, {'nonexistent': b'new file'})

    def test_noop_preserves_entire_boot_and_bad_zimage_is_rejected(self):
        base = build.BASE_BOOT.read_bytes()
        _, _, zimage, _, _ = build.boot.split_boot(base)
        self.assertEqual(build.build_image(base, zimage, {})[0], base)
        with self.assertRaisesRegex(ValueError, 'invalid ARM zImage magic'):
            build.build_image(base, b'not a kernel', {})


if __name__ == '__main__':
    unittest.main()
