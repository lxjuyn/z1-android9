"""Regression check for the Android system selected for callback ABI testing."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import build_offline_candidate as candidate


class ReachedAbiTest(Exception):
    """Stop the build before the ramdisk and ext4 packaging steps."""


class CandidateSelectionTest(unittest.TestCase):
    def test_custom_base_is_used_for_callback_abi_test(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            inputs = {}
            for name in ('stock', 'gpsdrv', 'prep', 'custom.boot', 'custom.system'):
                path = root / name
                path.write_bytes(name.encode())
                inputs[name] = path
            boot = inputs['custom.boot']
            system = inputs['custom.system']
            self.assertNotEqual(system, candidate.BASE_SYSTEM)

            def checked_run(command, **_):
                path = Path(command[0])
                if path.name == 'run_arm_qemu.sh':
                    self.assertEqual(command, [candidate.HERE / 'test/run_arm_qemu.sh', system])
                    raise ReachedAbiTest
                if path.name == 'readelf':
                    return ('Library soname: [gps.z1stock.so]\n'
                            'Shared library: [libxlog.so]\ngps__get_gps_interface\n'
                            'Library soname: [gps.default.so]\n GLOBAL HMI\n')
                if path.name in ('patchelf', 'build.sh'):
                    return None
                self.fail(f'unexpected command: {command}')

            with patch.multiple(
                candidate, run=checked_run,
                STOCK_HAL=inputs['stock'], STOCK_HAL_SHA=candidate.sha_file(inputs['stock']),
                GPSDRV=inputs['gpsdrv'], GPSDRV_SHA=candidate.sha_file(inputs['gpsdrv']),
                PREP=inputs['prep'], PREP_SHA=candidate.sha_file(inputs['prep']),
            ):
                with self.assertRaises(ReachedAbiTest):
                    candidate.build(root / 'candidate', base_boot=boot,
                                    base_boot_sha=candidate.sha_file(boot),
                                    base_system=system,
                                    base_system_sha=candidate.sha_file(system))


@unittest.skipUnless(shutil.which('mke2fs') and shutil.which('debugfs'),
                     'requires real ext4/debugfs tools')
class CandidateFileTypeTest(unittest.TestCase):
    def test_identical_payload_and_permissions_require_regular_inode(self):
        """Reproduce debugfs mode 0644 clearing S_IFREG despite valid readback."""
        with tempfile.TemporaryDirectory(prefix='gps-inode-contract-') as scratch:
            root = Path(scratch)
            image = root / 'small.ext4'
            with image.open('wb') as stream:
                stream.truncate(16 * 1024 * 1024)
            subprocess.run(['mke2fs', '-q', '-t', 'ext4', '-F', str(image)],
                           check=True, capture_output=True)
            payload = root / 'payload'
            payload.write_bytes(b'GPS inode contract\x00same payload\n')
            label = 'u:object_r:same_process_hal_file:s0'

            def debugfs(command, write=False):
                return candidate.run(['debugfs', *(['-w'] if write else []),
                                      '-R', command, image], stdout=False)

            debugfs(f'write {payload} /gps.default.so', write=True)
            debugfs('set_inode_field /gps.default.so uid 0', write=True)
            debugfs('set_inode_field /gps.default.so gid 0', write=True)
            debugfs(f'ea_set /gps.default.so security.selinux {label}', write=True)
            spec = ('/gps.default.so', candidate.sha_file(payload), '0644', 0, 0, label)
            for mode, valid in (('0100644', True), ('0644', False)):
                with self.subTest(mode=mode):
                    debugfs(f'set_inode_field /gps.default.so mode {mode}', write=True)
                    # Same file, contents, permission bits, owner and xattr in
                    # both cases. The file type alone determines acceptance.
                    stat = debugfs('stat /gps.default.so')
                    self.assertRegex(stat, r'Mode:\s+0644\b')
                    self.assertRegex(stat, r'User:\s+0\s+Group:\s+0\b')
                    self.assertIn(label, debugfs('ea_list /gps.default.so'))
                    dump = root / ('readback-' + mode)
                    debugfs(f'dump /gps.default.so {dump}')
                    self.assertEqual(dump.read_bytes(), payload.read_bytes())
                    if valid:
                        candidate.debugfs_verify(image, spec)
                    else:
                        self.assertNotRegex(stat, r'Type:\s+regular\b')
                        with self.assertRaisesRegex(ValueError, 'file type mismatch'):
                            candidate.debugfs_verify(image, spec)


if __name__ == '__main__':
    unittest.main()
