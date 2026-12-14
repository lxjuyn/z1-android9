"""Exercise bounded standby telemetry without touching device paths."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class Standby(unittest.TestCase):
    def test_rotation_edges_and_shutdown(self):
        src = Path(__file__).with_name('z1_standby_log.sh').read_text()
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src = src.replace("/data/z1standby", str(root/"logs")).replace("/proc/", d+"/proc/")
            src = src.replace("/sys/class/", d+"/sys/class/").replace("/sys/power/", d+"/sys/power/")
            logs = root/'logs'
            logs.mkdir()
            boot = root/'proc/sys/kernel/random/boot_id'
            boot.parent.mkdir(parents=True)
            boot.write_text('A\n')
            (root/'proc/uptime').write_text('200 340\n')
            (root/'capacity').write_text('31\n')

            def run(commands):
                subprocess.run(['sh', '-c', src + f'\n_battery={d} _display=blank _ac_online=0 _vbat=3710000\n'
                                + commands], cwd=root, check=True)
                return (logs/'current.log').read_text().splitlines()

            rows = run('''standby_sample tick
                for i in $(seq 149); do standby_sample tick; done
                standby_sample tick
                _display=active
                standby_sample tick
                _standby_rows=1000
                _ac_online=1
                standby_sample tick
                standby_sample low_voltage''')
            self.assertEqual(len(rows), 4)
            self.assertIn('screen=blank usb=0 uv=3710000 soc=31', rows[0])
            self.assertIn('screen=active', rows[2])
            self.assertIn('event=low_voltage', rows[3])
            self.assertEqual(len(run('standby_sample tick')), 5)
            boot.write_text('B\n')
            self.assertEqual(len(run('standby_sample tick')), 1)
            self.assertEqual(len((logs/'previous.log').read_text().splitlines()), 5)
