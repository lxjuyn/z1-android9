"""Exercise the real shipped DEX, its register-type repair and UART delta."""
import hashlib
from pathlib import Path
import struct
import sys
import unittest
import zipfile
import zlib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from fix_audio_switch import method_code, repair
from build_sound_fix import apply, delta

WORKSPACE = HERE.parents[3]
BASE = WORKSPACE / 'bridge_backups/products/products_ui_registerfix_20261130_135446/Settings.serial.apk'


class DeltaTests(unittest.TestCase):
    def test_shifted_copy_and_changed_literals(self):
        old = bytes(range(256)) * 257
        new = b'ZIP header' + old[4096:50000] + b'new signing block' + old[10000:]
        patch = delta(old, new)
        self.assertEqual(apply(old, patch), new)
        self.assertLess(len(patch), 9000)


@unittest.skipUnless(BASE.is_file(), 'archived shipped APK unavailable')
class ShippedDexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with zipfile.ZipFile(BASE) as apk:
            cls.dex = apk.read('classes.dex')

    def test_missing_profiles_return_null_without_rejoining_integer_path(self):
        fixed, changes = repair(self.dex)
        start = method_code(fixed) + 16
        self.assertEqual([(pc, before) for pc, before, after in changes], [(26, 33), (48, 55)])
        for pc, before, after in changes:
            opcode, displacement = struct.unpack_from('<Hh', fixed, start + pc * 2)
            self.assertEqual(opcode, 0x0438)  # if-eqz v4 (p1)
            self.assertEqual(pc + displacement, after)
            self.assertEqual(struct.unpack_from('<H', fixed, start + after * 2)[0], 0x0011)
            self.assertNotEqual(after, before)

    def test_no_other_code_or_metadata_changes(self):
        fixed, changes = repair(self.dex)
        start = method_code(fixed) + 16
        allowed = set(range(8, 32))
        for pc, before, after in changes:
            allowed.update((start + (pc + 1) * 2, start + (pc + 1) * 2 + 1))
        self.assertEqual(len(fixed), len(self.dex))
        self.assertTrue(all(i in allowed for i, (a, b) in enumerate(zip(self.dex, fixed)) if a != b))
        self.assertEqual(fixed[12:32], hashlib.sha1(fixed[32:]).digest())
        self.assertEqual(struct.unpack_from('<I', fixed, 8)[0], zlib.adler32(fixed[12:]) & 0xffffffff)

    def test_already_repaired_dex_is_rejected(self):
        fixed, _ = repair(self.dex)
        with self.assertRaisesRegex(ValueError, 'expected two unsafe null branches'):
            repair(fixed)


if __name__ == '__main__':
    unittest.main()
