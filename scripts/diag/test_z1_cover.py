"""Run with Z1_COVER_MOVIE pointing at the stock /system/media/bootanimation.zip."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

from z1_cover import HERE, template

MOVIE = os.environ.get('Z1_COVER_MOVIE')


@unittest.skipUnless(MOVIE, 'needs OEM Android 9 animation')
class CoverTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.path = Path(temp.name)
        cls.expected = template(Path(MOVIE).read_bytes(), cls.path)
        cls.exe = cls.path/'cover'
        subprocess.run(['cc', '-Wall', '-Werror', '-I', temp.name, str(HERE/'z1_cover.c'),
                        '-lz', '-o', cls.exe], check=True)

    def test_render(self):
        out = self.path/'test.zip'
        subprocess.run([self.exe, MOVIE, out], check=True)
        self.assertEqual(out.read_bytes(), self.expected)
        with zipfile.ZipFile(out) as z:
            self.assertIsNone(z.testzip())
            desc = z.read('desc.txt').decode()
            self.assertIn('c 0 0 part1\nc 10 0 part5\nc 1 0 part2', desc)
            frames = [n for n in z.namelist() if n.startswith('part5/')]
            self.assertEqual(len(frames)*10, 20*int(desc.splitlines()[0].split()[2]))
            for n in frames:
                self.assertEqual(z.read(n), z.read(n.replace('part5/', 'part1/')))

    def test_bad_media(self):
        src, dst = self.path/'damaged', self.path/'missing'
        data = Path(MOVIE).read_bytes()
        for invalid in [data[:-1], data + b'x', b'x' + data[1:]]:
            src.write_bytes(invalid)
            self.assertEqual(subprocess.run([self.exe, src, dst]).returncode, 3)
            self.assertFalse(dst.exists())

    def test_existing(self):
        out = self.path/'existing'
        out.write_bytes(b'keep')
        self.assertNotEqual(subprocess.run([self.exe, MOVIE, out]).returncode, 0)
        self.assertEqual(out.read_bytes(), b'keep')


if __name__ == '__main__':
    unittest.main()
