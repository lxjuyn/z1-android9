"""Run the actual installer with archived APK/delta and native host patcher.

Only root identity and SELinux operations are mocked; filesystem/hash/unzip/
COPY-DATA reconstruction and atomic rename execute normally in a temp dir.
"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
BASE = ROOT / 'bridge_backups/products/products_ui_registerfix_20261130_135446/Settings.serial.apk'
PAYLOAD = ROOT / 'out/settings_sound_fix_20261130/build_stored/Settings.soundfix.z1pt'
PATCHER = ROOT / 'out/settings_sound_fix_20261130/z1_b32_host'
OLD = 'a9f8d0c286bf0ca40928ff4c42adeed238099da71aaa3b3cc6898b5035f3bda4'
NEW = 'a738dd209e3acbf929d8c4c34c2080c83afac3cc93849baf812b8641dbaf7af3'
MOCK = '''#!/usr/bin/env python3
import os,sys,pathlib,subprocess
name=pathlib.Path(sys.argv[0]).name
if os.environ.get('FAIL')==name: sys.exit(9)
if name=='id': print('0')
elif name=='stat':
    if sys.argv[2]=='%s': print(pathlib.Path(sys.argv[-1]).stat().st_size)
    else: print('0:0:'+subprocess.check_output(['/usr/bin/stat','-c','%a',sys.argv[-1]],text=True).strip())
elif name=='ls': print('u:object_r:system_file:s0 '+sys.argv[-1])
elif name=='df':
    if os.environ.get('LOW_SPACE')=='1': print('Filesystem 1024-blocks Used Available Capacity Mounted on\\nfixture 100 99 1 99% /')
    elif os.environ.get('AVAILABLE_KIB'): print('Filesystem 1024-blocks Used Available Capacity Mounted on\\nfixture 999999 0 '+os.environ['AVAILABLE_KIB']+' 0% /')
    else: sys.exit(subprocess.call(['/usr/bin/df']+sys.argv[1:]))
elif name in ('chcon','chown','sync'): pass
else: sys.exit(99)
'''


class InstallerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not all(p.exists() for p in (BASE, PAYLOAD, PATCHER)):
            raise unittest.SkipTest('archived sound fix/native patcher required')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.p = Path(self.temp.name)
        self.stage = self.p / 'stage'; self.stage.mkdir()
        self.bin = self.p / 'bin'; self.bin.mkdir()
        self.apk = self.p / 'Settings.apk'; shutil.copyfile(BASE, self.apk); self.apk.chmod(0o644)
        shutil.copyfile(PAYLOAD, self.stage / PAYLOAD.name)
        for cmd in ('id', 'stat', 'ls', 'chcon', 'chown', 'sync', 'df'):
            f = self.bin / cmd; f.write_text(MOCK); f.chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.bin)+':'+os.environ['PATH'], FAIL='')

    def run_mode(self, mode, expected=0):
        result = subprocess.run(['bash', str(HERE/'install_sound_fix.sh'), mode, str(self.stage),
                                 str(self.apk), str(PATCHER)], env=self.env, text=True, capture_output=True)
        if expected == 0:
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout+result.stderr)
        return result

    def digest(self):
        return hashlib.sha256(self.apk.read_bytes()).hexdigest()

    def test_prepare_apply_repeat_and_rollback(self):
        self.run_mode('status')
        self.assertFalse((self.stage/'state').exists())
        self.run_mode('prepare')
        self.assertEqual(self.digest(), OLD)
        self.run_mode('apply')
        self.assertEqual(self.digest(), NEW)
        self.assertIn('UNCHANGED', self.run_mode('apply').stdout)
        self.run_mode('rollback')
        self.assertEqual(self.digest(), OLD)
        self.assertIn('UNCHANGED', self.run_mode('rollback').stdout)

    def test_corrupt_delta_rejected_before_backup(self):
        (self.stage/PAYLOAD.name).write_bytes(b'bad')
        self.run_mode('prepare', 1)
        self.assertFalse((self.stage/'state').exists())
        self.assertEqual(self.digest(), OLD)

    def test_metadata_failure_keeps_live_apk(self):
        self.run_mode('prepare')
        self.env['FAIL'] = 'chcon'
        self.run_mode('apply', 1)
        self.assertEqual(self.digest(), OLD)
        self.assertEqual(list(self.p.glob('Settings.apk.z1sound.*')), [])

    def test_changed_candidate_rejected(self):
        self.run_mode('prepare')
        candidate = self.stage/'state/candidate.apk'
        with candidate.open('ab') as f: f.write(b'corruption')
        self.run_mode('apply', 1)
        self.assertEqual(self.digest(), OLD)
        self.run_mode('prepare', 1)

    def test_changed_live_rejected(self):
        self.run_mode('prepare')
        with self.apk.open('ab') as f: f.write(b'external-change')
        changed = self.digest()
        self.run_mode('apply', 1)
        self.assertEqual(self.digest(), changed)

    def test_rollback_does_not_depend_on_candidate_cache(self):
        self.run_mode('prepare')
        self.run_mode('apply')
        (self.stage/'state/candidate.apk').unlink()
        self.run_mode('rollback')
        self.assertEqual(self.digest(), OLD)

    def test_space_guard_precedes_scratch_and_live_writes(self):
        self.env['LOW_SPACE'] = '1'
        self.run_mode('prepare', 1)
        self.assertFalse((self.stage/'state').exists())
        self.env['LOW_SPACE'] = '0'
        self.run_mode('prepare')
        self.env['LOW_SPACE'] = '1'
        self.run_mode('apply', 1)
        self.assertEqual(self.digest(), OLD)
        self.assertEqual(list(self.p.glob('Settings.apk.z1sound.*')), [])

    def test_apply_space_fits_file_plus_reserve(self):
        self.run_mode('prepare')
        size = (self.stage/'state/candidate.apk').stat().st_size
        needed = (size + 1023) // 1024 + 4096
        self.env['AVAILABLE_KIB'] = str(needed - 1)
        self.run_mode('apply', 1)
        self.assertEqual(self.digest(), OLD)
        self.env['AVAILABLE_KIB'] = str(needed)
        self.run_mode('apply')
        self.assertEqual(self.digest(), NEW)
        self.env['AVAILABLE_KIB'] = '56504'  # actual #178 free KiB
        self.run_mode('rollback')
        self.assertEqual(self.digest(), OLD)

    def test_installer_does_not_depend_on_awk(self):
        awk = self.bin/'awk'
        awk.write_text('#!/bin/sh\nexit 139\n'); awk.chmod(0o755)
        self.assertIn(OLD, self.run_mode('status').stdout)
        self.run_mode('prepare')
        self.run_mode('apply')
        self.assertEqual(self.digest(), NEW)
        self.run_mode('rollback')
        self.assertEqual(self.digest(), OLD)

    def test_status_rejects_failed_or_malformed_hash(self):
        sha = self.bin/'sha256sum'
        sha.write_text('#!/bin/sh\nexit 9\n'); sha.chmod(0o755)
        self.run_mode('status', 1)
        self.assertEqual(self.digest(), OLD)
        sha.write_text('#!/bin/sh\nprintf "bad-hash  file\\n"\n')
        self.run_mode('status', 1)


if __name__ == '__main__':
    unittest.main()
