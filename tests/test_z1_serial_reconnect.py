"""Exercise the capture script with real PTYs and a hotplugged stable link."""
import os
from pathlib import Path
import pty
import signal
import subprocess
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/z1_capture_mainline.sh'


class CaptureReconnectTests(unittest.TestCase):
    def test_missing_port_hotplug_disconnect_and_reconnect(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            port = root / 'same-adapter'
            env = dict(os.environ, C3_PORT=str(port),
                       Z1_CAPTURE_PORT_KIND='ch340-uart',
                       Z1_CAPTURE_LOG_DIR=str(root),
                       Z1_CAPTURE_LOCK_FILE=str(root / 'lock'),
                       Z1_CAPTURE_PID_FILE=str(root / 'pid'))
            proc = subprocess.Popen(['bash', str(SCRIPT), '9'], env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            descriptors = []

            def wait_for(text):
                deadline = time.monotonic() + 4
                while time.monotonic() < deadline:
                    logs = list(root.glob('*.log'))
                    if logs and text in logs[0].read_text(errors='replace'):
                        return logs[0]
                    if proc.poll() is not None:
                        self.fail(f'capture exited early: {proc.communicate()}')
                    time.sleep(.03)
                self.fail(f'missing capture marker: {text}')

            try:
                wait_for('[cap] waiting')
                master1, slave1 = pty.openpty()
                descriptors.extend([master1, slave1])
                port.symlink_to(os.ttyname(slave1))
                wait_for('connected=1')
                time.sleep(.1)
                os.write(master1, b'BOOT_BEFORE_UNPLUG\n')
                wait_for('BOOT_BEFORE_UNPLUG')
                os.close(master1)
                descriptors.remove(master1)
                port.unlink()
                wait_for('[cap] disconnected')
                master2, slave2 = pty.openpty()
                descriptors.extend([master2, slave2])
                port.symlink_to(os.ttyname(slave2))
                wait_for('connected=2')
                time.sleep(.1)
                os.write(master2, b'BOOT_AFTER_REPLUG\n')
                log = wait_for('BOOT_AFTER_REPLUG')
                out, err = proc.communicate(timeout=12)
                self.assertEqual(proc.returncode, 0, (out, err))
                data = log.read_text(errors='replace')
                self.assertIn('baud=921600', data)
                self.assertEqual(data.count('capture_start='), 1)
                self.assertIn('capture_end=', data)
                self.assertFalse((root / 'pid').exists())
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGTERM)
                    proc.communicate(timeout=3)
                for fd in descriptors:
                    os.close(fd)

    def test_invalid_retry_rejected(self):
        result = subprocess.run(['bash', str(SCRIPT), '1'],
                                env=dict(os.environ, Z1_CAPTURE_RETRY_SECONDS='0'),
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('retry_seconds', result.stderr)


if __name__ == '__main__':
    unittest.main()
