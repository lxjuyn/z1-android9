"""Set Z1_DESKTOP to the new trial directory. All device nodes are synthetic."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import test_z1_desktop as desktop

HERE = Path(__file__).resolve().parent


@unittest.skipUnless(os.getenv('Z1_DESKTOP'), 'set Z1_DESKTOP to idle build')
class Idle(unittest.TestCase):
    run_loop = desktop.Desktop.run_loop

    def test_blank_wake(self):
        seq = [('desktop', 'battery', 3950000)] * 9
        self.assertEqual(self.run_loop(seq, [0,0,0,1,1,0,1,1,'unknown']),
                         [(806000,15)]*2 + [(1001000,15)]*2 + [(806000,50),
                          (1001000,15), (1001000,15), (806000,50), (1001000,15)])

    def test_blank_preserves_low_and_shutdown(self):
        seq = [('desktop','charging',3980000)]*6 + [('desktop','battery',3300000)]*2
        values = self.run_loop(seq, [0,0,0,0,1,1,1,1])
        self.assertEqual(values[-4:], [(1300000,15),(806000,50),(598000,50),(598000,50)])
        self.assertEqual(self.shutdown, [8])

    def test_gpu_failure_does_not_block_cpu(self):
        seq = [('desktop', 'battery', 3950000)] * 6
        values = self.run_loop(seq, gpu_failure=True)
        self.assertEqual(self.attempts, ['1', '6'])
        self.assertEqual(self.caps, ['806000', '1001000'])
        self.assertEqual(self.cpu1, '1')
        self.assertEqual(values[2:5], [(1001000, 25)] * 3)
        self.assertEqual(values[-1], (1001000, 15))

    def test_probe_disabled(self):
        rc = (desktop.DEST/'init.z1.rc').read_text()
        self.assertIn('service z1_sleep_probe /z1_sleep_probe\n    disabled\n    oneshot', rc)
        self.assertNotIn('start z1_sleep_probe', rc)
        self.assertIn('init.svc.z1_sleep_probe=stopped\n    write /sys/power/wake_lock z1diag', rc)

    def test_migration(self):
        guard = (desktop.DEST/'z1_pm_guard.sh').read_text()
        policy = (HERE/'z1_screen_defaults.sh').read_text()
        self.assertIn(policy, guard)
        self.assertNotIn('put system screen_off_timeout 7200000', guard)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            tool = p/'settings'
            tool.write_text('#!/bin/sh\ncase $1 in get) cat "$3";; put) echo "$4" > "$3";; esac\n')
            tool.chmod(0o700)
            def apply(timeout, plugged):
                a, b = p/'screen_off_timeout', p/'stay_on_while_plugged_in'
                a.write_text(str(timeout))
                b.write_text(str(plugged))
                subprocess.run(['sh','-c', 'S=./settings\nlog() { :; }\n' +
                                policy.replace('/data/system/', './')], cwd=p, check=True)
                return int(a.read_text()), int(b.read_text())
            self.assertEqual(apply(7200000, 7), (60000, 0))
            self.assertEqual(apply(7200000, 7), (7200000, 7))
            for marker in p.glob('z1_screen_v1_*'):
                marker.unlink()
            self.assertEqual(apply(120000, 1), (120000, 1))


class Preflight(unittest.TestCase):
    def test_veto(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            def put(name, value):
                f = tmp/name
                f.parent.mkdir(exist_ok=True, parents=True)
                f.write_text(value+'\n')
            diag = 'mode=protect online=0 charging=0 pending=0 faults=0 error=0 valid=0'
            defaults = {
                'sys/class/power_supply/battery/voltage_now':'3900000',
                'sys/class/power_supply/battery/present':'1',
                'sys/class/power_supply/usb/online':'0',
                'sys/class/power_supply/usb/charge_diag':diag,
                'sys/class/rtc/rtc0/device/power/wakeup':'enabled',
                'sys/class/leds/lcd-backlight/display_blank':'1',
                'sys/power/mem_sleep':'[s2idle]', 'sys/power/wake_lock':'z1diag'}
            for k,v in defaults.items():
                put(k,v)
            src = tmp/'check.c'
            src.write_text('#define main probe_main\n#include "z1_sleep_probe.c"\n'
                           '#undef main\nint main(void) { return ready() ? 0 : 1; }\n')
            exe = tmp/'check'
            subprocess.run(['cc','-Wall','-Werror',f'-DROOT="{tmp}"','-I', HERE,src,'-o',exe], check=True)
            self.assertEqual(subprocess.run([exe]).returncode,0)
            for name,bad in zip(defaults, ['3300000','0','1',diag.replace('pending=0','pending=1'),
                                           'disabled','0','s2idle [deep]','AudioMix z1diag']):
                put(name,bad)
                self.assertEqual(subprocess.run([exe]).returncode,1,name)
                put(name,defaults[name])
