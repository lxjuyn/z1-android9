"""Verify the shipped boot-only variant and exercise the animation state machine."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

from z1_firstboot import contents, cpio, split_boot

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
IMAGE = Path(os.environ.get('Z1_FIRSTBOOT', ROOT/'out/z1_firstboot_20261213_182725/release/boot.img'))


class FirstBoot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = contents(*cpio(split_boot(IMAGE.read_bytes())[-1]))

    def test_owners(self):
        f = self.files
        rc = f['init.z1.rc'].decode()
        self.assertIn('import /init.z1.usb_debug.rc', rc)
        for unwanted in ('start z1_rootd', 'start z1_acm_log', 'service z1_acm_log',
                         'start z1_logcat_relay', 'setprop persist.sys.usb.config none'):
            self.assertNotIn(unwanted, rc)
        self.assertIn('on post-fs-data\n    start z1_logpersist', rc)
        self.assertNotIn(b'z1_logpersist', f['z1stage_boot.sh'])
        for name, source in [('z1_logpersist.sh', 'z1_userdata_log.sh'),
                             ('z1_art_watch.sh', 'z1_art_watch.sh'),
                             ('init.z1.usb_debug.rc', 'init.z1.usb_debug.rc')]:
            self.assertEqual(f[name], (HERE/source).read_bytes())
        self.assertEqual(f['oem/media/bootanimation.zip'], b'/dev/z1art/active.zip')

    def test_usb(self):
        p = self.files['default.prop'].splitlines()
        for key in (b'ro.secure=1', b'ro.adb.secure=1', b'persist.sys.usb.config=adb'):
            self.assertIn(key, p)
        self.assertNotIn('adb_keys', self.files)
        usb = self.files['init.z1.usb_debug.rc'].decode()
        self.assertIn('socket adbd stream 660 system system', usb)
        self.assertIn('setprop service.adb.tcp.port 0', usb)
        self.assertLess(usb.index('mount functionfs'), usb.index('start adbd'))
        self.assertLess(usb.index('sys.usb.ffs.ready=1'), usb.index('write /config/usb_gadget/g1/UDC'))
        for line in usb.splitlines():
            if 'sh -c ' in line:
                command = shlex.split(line)[-1].replace('$$', '$')
                subprocess.run(['sh', '-n', '-c', command], check=True)

    def simulate(self, limit, active, running=True):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p/'opt').write_bytes(b'zip')
            code = self.files['z1_art_watch.sh'].decode()
            code = (code.replace('/system/bin', '/bin').replace('/dev/kmsg', '/dev/null')
                    .replace('/dev/z1art', tmp)
                    .replace('/system/media/bootanimation-optimizing.zip', str(p/'opt')))
            stubs = """
tick=0
getprop() {
    case "$1" in
        sys.boot_completed) [ "$tick" -ge "$limit" ] && echo 1 ;;
        init.svc.bootanim) echo "$running" ;;
    esac
}
log() { echo "$*"; }
pidof() { if [ "$tick" -lt "$active_until" ]; then echo 101; else return 1; fi; }
setprop() { echo "$*"; }
sleep() { tick=$((tick+1)); }
"""
            output = subprocess.check_output(['sh', '-c', stubs + code], timeout=4, text=True,
                                             env=dict(os.environ, limit=str(limit), active_until=str(active),
                                                      running='running' if running else 'stopped'))
            self.assertFalse((p/'active.zip').is_symlink())
            return output

    def test_normal(self):
        self.assertNotIn('ctl.restart', self.simulate(20, 0))

    def test_compiler_until_desktop(self):
        self.assertEqual(self.simulate(10, 15).count('ctl.restart bootanim'), 1)

    def test_compiler_then_stalled(self):
        out = self.simulate(40, 3)
        self.assertIn('movie=normal', out)
        self.assertEqual(out.count('ctl.restart bootanim'), 2)

    def test_before_surfaceflinger(self):
        self.assertNotIn('ctl.restart', self.simulate(8, 3, False))


if __name__ == '__main__':
    unittest.main()
