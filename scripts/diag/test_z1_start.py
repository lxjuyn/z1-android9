"""Exercise the exact ramdisk shell commands under Android's ARM mksh."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

from test_z1_art_data import GUEST
from z1_start_build import contents, cpio, split_boot


@unittest.skipUnless(os.getenv('Z1_ART_DATA'), 'select Z1 start image directory')
class Start(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(os.environ['Z1_ART_DATA'])/'boot.img'
        cls.files = contents(*cpio(split_boot(path.read_bytes())[-1]))

    def test_gate(self):
        rc = self.files['init.z1.rc'].decode()
        gate = 'on property:service.bootanim.exit=1 && property:init.svc.bootanim=stopped\n    start '
        stop = 'on property:sys.boot_completed=1\n    stop '
        if 'service z1_gap ' in rc:
            self.assertIn(gate+'z1_gap', rc)
            self.assertIn(stop+'z1_gap\n    stop z1_starting', rc)
            command = shlex.split(next(line for line in rc.splitlines() if line.startswith('service z1_gap ')))[-1]
            stub = 'sleep() { echo wait "$1"; }; getprop() { echo "$complete"; }; setprop() { echo "$@"; }; '
            for complete, output in [('1', ['wait 1']), ('', ['wait 1', 'ctl.start z1_starting'])]:
                result = subprocess.run(['unshare','-Urpf','--mount-proc','qemu-arm','-L',GUEST,
                                         GUEST/'system/bin/sh','-c',stub+command],
                                        env=dict(os.environ,complete=complete),
                                        text=True, capture_output=True, timeout=10)
                self.assertEqual(result.stdout.splitlines(), output, result.stderr)
        else:
            self.assertIn(gate+'z1_starting', rc)
            self.assertIn(stop+'z1_starting', rc)
        self.assertIn('/system/bin/timeout 35 ', rc)
        self.assertIn(b'sys.boot_completed', self.files['z1start.dex'])
        self.assertIn('安卓正在启动'.encode(), self.files['z1start.dex'])
        self.assertFalse(self.files['z1cover'] or self.files['z1opt'])
        self.assertIn(b'ln -s /system/media/bootanimation.zip', self.files['z1_prepare_movies.sh'])
        self.assertIn(b'ln -s /system/media/bootanimation-optimizing.zip', self.files['z1_prepare_movies.sh'])

    def test_udc(self):
        usb = self.files['init.z1.usb_debug.rc'].decode()
        commands = [shlex.split(line)[-1] for line in usb.splitlines() if 'sh -c ' in line]
        self.assertFalse(any('$' in cmd for cmd in commands))
        probe, confirm = [cmd for cmd in commands if 'musb-hdrc' in cmd]
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            def run(cmd):
                cmd = cmd.replace('/sys/class/udc', tmp).replace('/dev/usb-ffs/adb/ep0','ep0')
                cmd = cmd.replace('/config/usb_gadget/g1/UDC', 'UDC')
                result = subprocess.run(['unshare','-Urpf','--mount-proc','qemu-arm','-L',GUEST,
                                         GUEST/'system/bin/sh','-c','setprop() { echo "$@"; }; '+cmd],
                                        text=True, capture_output=True, timeout=10)
                return result.stdout.splitlines()
            self.assertEqual(run(probe), [])
            name = 'musb-hdrc.4.auto'
            (p/name).mkdir()
            self.assertEqual(run(probe), [])
            (p/'ep0').touch()
            self.assertEqual(run(probe), ['sys.usb.controller '+name,'sys.z1.ffs.mounted 1'])
            (p/'UDC').write_text('other\n')
            self.assertEqual(run(confirm), [])
            (p/'UDC').write_text(name+'\n')
            self.assertEqual(run(confirm), ['sys.usb.state adb'])
            (p/'musb-hdrc.5.auto').mkdir()
            self.assertEqual(run(probe), [])
            self.assertEqual(run(confirm), [])
