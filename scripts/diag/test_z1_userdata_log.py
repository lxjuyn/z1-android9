"""Exercise the real shell functions using synthetic logs and isolated data."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import uuid

SCRIPT = Path(__file__).with_name('z1_userdata_log.sh')
CODE = SCRIPT.read_text().split('\nprepare || exit')[0]


class PersistTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.base = self.root / 'z1logs'
        self.code = (CODE.replace('PATH=/system/bin', 'PATH=/usr/bin:/bin')
                     .replace('/data/z1logs', str(self.base))
                     .replace('0:2000', f'{os.getuid()}:{os.getgid()}')
                     .replace('/proc/sys/kernel/random/boot_id', str(self.root / 'id'))
                     .replace('/proc/mounts', str(self.root / 'mounts')))
        self.root.joinpath('mounts').write_text('dev /data ext4 rw 0 0\n')

    def run_sample(self, boot, action=':', ok=True, free=100000, logs=''):
        self.root.joinpath('id').write_text(boot + '\n')
        self.root.joinpath('input').write_text(logs)
        code = self.code + f"""
df() {{ echo disk 200000 100000 {free} 50% /data; }}
logcat() {{ cat ../../input; }}
prepare || exit 42
{action}
"""
        p = subprocess.run(['sh', '-c', code], cwd=self.root, text=True,
                           input=logs, capture_output=True, timeout=12)
        self.assertEqual(p.returncode, 0 if ok else 42, p.stderr)
        return self.base / boot

    def test_retention_and_access(self):
        ids = [str(uuid.uuid4()) for _ in range(5)]
        for boot in ids:
            path = self.run_sample(boot)
            self.assertEqual(path.stat().st_mode & 0o777, 0o750)
            self.assertEqual((path / 'log.0').stat().st_mode & 0o777, 0o640)
        self.assertEqual(set(ids[-3:]), {p.name for p in self.base.iterdir()})
        self.run_sample(ids[-1], ok=False)

    def test_reject_unsafe(self):
        boot = str(uuid.uuid4())
        self.run_sample(boot, ok=False, free=65535)
        self.run_sample('../outside', ok=False)
        self.assertFalse(self.base.exists())
        target = self.root / 'outside'
        target.mkdir(mode=0o750)
        self.base.symlink_to(target)
        self.run_sample(boot, ok=False)
        self.assertFalse(list(target.iterdir()))

    def test_rotation(self):
        data = 'first\npassword=hidden\n' + ('x' * 4095 + '\n') * 1024 + 'last\n'
        path = self.run_sample(str(uuid.uuid4()), 'stream; wait "$writer"', logs=data)
        early = (path / 'early.log').read_text()
        self.assertTrue(early.startswith('first\n'))
        self.assertNotIn('hidden', early)
        self.assertLessEqual(len(early), 524288)
        parts = list(path.glob('log.*'))
        self.assertEqual(len(parts), 3)
        self.assertTrue(all(0 < p.stat().st_size <= 1048576 for p in parts))
        self.assertTrue(any('last' in p.read_text() for p in parts))

    def test_snapshot(self):
        path = self.run_sample(str(uuid.uuid4()), 'snapshot kernel.latest 64',
                               logs='P' * 800 + '\nBearer hidden\nend\n')
        log = path / 'kernel.latest'
        self.assertTrue(log.read_text().endswith('end\n'))
        self.assertNotIn('hidden', log.read_text())
        self.assertLessEqual(log.stat().st_size, 64)
        self.assertEqual(log.stat().st_mode & 0o777, 0o640)


if __name__ == '__main__':
    unittest.main()
