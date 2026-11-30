"""Exercise the production boot builder against the archived flashed boot."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'scripts'))
import z1_build_boot_candidate as candidate


class BootCandidateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = REPO.parent / 'out/r7_boot_hotfix_20261130/boot.img'
        if not cls.base.exists():
            raise unittest.SkipTest('archived flashed #178 boot required')
        cls.raw = cls.base.read_bytes()
        if candidate.sha(cls.raw) != 'eee33a8babca3b24035cd42fe07c3d0a0be370d97370fd4c4415e43e7af2d268':
            raise AssertionError('archived baseline is not the flashed boot')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        _, _, zi, _, rd = candidate.boot.split_boot(self.raw)
        (self.work / 'zImage').write_bytes(zi)
        self.records = candidate.boot.contents(*candidate.boot.cpio(rd))
        self.spec = {'experiment': 'host test only',
                     'base_boot': {'path': str(self.base), 'sha256': candidate.sha(self.raw)},
                     'zimage': {'path': 'zImage', 'sha256': candidate.sha(zi)}}

    def construct(self, spec=None):
        return candidate.construct(spec or self.spec, self.work, self.work)

    def test_control_roundtrip_is_exact_baseline(self):
        self.assertEqual(self.construct()[0], self.raw)

    def test_hal_replacement_only_changes_record_and_initrd_end(self):
        name = 'z1_audio.primary.mt6572.so'
        payload = self.records[name] + b'candidate-test'
        (self.work / 'hal.so').write_bytes(payload)
        self.spec['replacements'] = {name: {'path': 'hal.so', 'sha256': candidate.sha(payload),
                                          'old_sha256': candidate.sha(self.records[name])}}
        result = self.construct()
        self.assertEqual(result[-1]['cpio_changed_records'], [name])
        self.assertEqual(result[-1]['dtb_changed_properties'], ['/chosen/linux,initrd-end'])
        self.assertEqual(self.construct(), result)

    def test_wrong_hashes_and_missing_record_fail(self):
        for key in ('base_boot', 'zimage'):
            spec = copy.deepcopy(self.spec)
            spec[key]['sha256'] = '0' * 64
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                self.construct(spec)
        spec = copy.deepcopy(self.spec)
        spec['replacements'] = {'nonexistent': {}}
        with self.assertRaisesRegex(ValueError, 'name absent'):
            self.construct(spec)
        spec['replacements'] = {'z1stage_boot.sh': {'old_sha256': '0' * 64}}
        with self.assertRaisesRegex(ValueError, 'old record hash mismatch'):
            self.construct(spec)

    def test_oversize_image_rejected(self):
        zi = bytearray((self.work / 'zImage').read_bytes())
        zi += bytes(2 * 1024 * 1024)
        candidate.struct.pack_into('<I', zi, 0x2c, len(zi))
        (self.work / 'zImage').write_bytes(zi)
        self.spec['zimage']['sha256'] = candidate.sha(zi)
        with self.assertRaisesRegex(ValueError, 'exceeds 6 MiB'):
            self.construct()

    def test_atomic_publish_and_existing_output_preserved(self):
        inputs = self.work / 'pins.json'
        inputs.write_text(json.dumps(self.spec))
        output = self.work / 'published'
        report = candidate.build(inputs, output)
        self.assertTrue(report['two_builds_byte_identical'])
        self.assertEqual((output / 'rollback.boot.img').read_bytes(), self.raw)
        candidate.subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=output, check=True,
                                 stdout=candidate.subprocess.DEVNULL)
        with self.assertRaisesRegex(ValueError, 'output already exists'):
            candidate.build(inputs, output)
        self.assertEqual((output / 'boot.img').read_bytes(), self.raw)


if __name__ == '__main__':
    unittest.main()
