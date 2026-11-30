"""PTY transport and a real shell; no physical serial device is opened."""
import os
from pathlib import Path
import pty
import select
import subprocess
import tempfile
import threading
import time
import tty
import unittest

SOURCE = Path(__file__).with_name('z1push.sh')


class Session:
    def __init__(self, corrupt=False, lose_dispatch_receipt=False, root_rc=None):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.stage = self.root / 'stage'
        self.stage.mkdir()
        self.log = self.root / 'capture.log'
        self.log.touch()
        script = SOURCE.read_text().replace('STAGE=/data/local/tmp/z1stage', 'STAGE=' + str(self.stage))
        self.script = self.root / 'z1push.sh'
        self.script.write_text(script)
        self.master, self.slave = pty.openpty()
        tty.setraw(self.slave)
        self.output = self.log.open('ab', buffering=0)
        self.shell = subprocess.Popen(['bash', '--noprofile', '--norc'], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.stop = False
        self.corrupt = corrupt
        self.corrupted = False
        self.in_heredoc = False
        self.dispatched = 0
        self.lose = lose_dispatch_receipt
        self.dispatch_tag = None
        self.current_tag = None
        self.root_rc = root_rc
        self.uploads = 0
        self.threads = [threading.Thread(target=self.input, daemon=True),
                        threading.Thread(target=self.capture, daemon=True),
                        threading.Thread(target=self.daemon, daemon=True)]
        for thread in self.threads:
            thread.start()

    def input(self):
        pending = b''
        while not self.stop:
            if not select.select([self.master], [], [], .05)[0]:
                continue
            try:
                data = os.read(self.master, 4096)
            except OSError:
                return
            pending += data
            while b'\n' in pending:
                line, pending = pending.split(b'\n', 1)
                text = line.decode()
                if text.startswith('T='):
                    self.current_tag = text.split(';')[0][2:]
                if text.startswith('cat > '):
                    self.in_heredoc = True
                    self.uploads += 1
                elif text.startswith('Z1SCRIPT_EOF'):
                    self.in_heredoc = False
                elif self.in_heredoc and self.corrupt and not self.corrupted:
                    line = line.replace(b'power_supply', b'por_supply')
                    self.corrupted = True
                if text.startswith('. ') and '.shellcmd.tmp' in text:
                    self.dispatched += 1
                    self.dispatch_tag = self.current_tag
                # Echo can contain the END marker text but is never a receipt.
                self.output.write(b'ECHO ' + line + b'\r\n')
                self.shell.stdin.write(line + b'\n')
                self.shell.stdin.flush()

    def capture(self):
        while not self.stop:
            line = self.shell.stdout.readline()
            if not line:
                return
            if self.lose and self.dispatch_tag and line.strip() == (self.dispatch_tag + '_END').encode():
                continue
            self.output.write(line)

    def daemon(self):
        while not self.stop:
            cmd = self.stage / 'cmd.sh'
            if self.root_rc is not None and cmd.exists():
                claimed = self.stage / 'cmd.run'
                try:
                    cmd.rename(claimed)
                except FileNotFoundError:
                    continue
                result = subprocess.run(['bash', str(claimed)], capture_output=True)
                out = result.stdout + f'###RC={self.root_rc} ###DONE\n'.encode()
                (self.stage / 'out.txt').write_bytes(out)
                claimed.unlink()
                self.dispatched += 1
            time.sleep(.01)

    def run(self, args, keep_echo='1'):
        env = {**os.environ, 'Z1DEV': os.ttyname(self.slave), 'Z1LOG': str(self.log),
               'Z1NO_STTY': '1', 'Z1_KEEP_ECHO': keep_echo, 'Z1SEND_SLEEP': '0',
               'Z1LINE_SLEEP': '0.002', 'Z1POLL': '0.01'}
        return subprocess.run(['bash', str(self.script), '--wait', '1', *args],
                              env=env, capture_output=True, text=True, timeout=15)

    def close(self):
        self.stop = True
        self.shell.terminate()
        self.shell.wait()
        self.shell.stdin.close()
        self.shell.stdout.close()
        os.close(self.master)
        os.close(self.slave)
        for thread in self.threads:
            thread.join(timeout=.5)
        self.output.close()
        self.temp.cleanup()


class ReliableTransportTests(unittest.TestCase):
    def test_checksum_retry_before_command_and_nonzero_rc_warning(self):
        s = Session(corrupt=True)
        try:
            r = s.run(['--cmd', 'echo power_supply; false'])
            self.assertEqual(r.returncode, 0, r.stderr + s.log.read_text())
            self.assertIn('power_supply', r.stdout)
            self.assertIn('remote command exited 1', r.stderr)
            self.assertIn('retry corrupt unexecuted script', r.stderr)
            self.assertEqual(s.uploads, 2)
            self.assertEqual(s.dispatched, 1)
        finally:
            s.close()

    def test_missing_dispatch_receipt_never_replays_command(self):
        s = Session(lose_dispatch_receipt=True)
        try:
            r = s.run(['--retries', '3', '--cmd', 'echo power_supply'])
            self.assertNotEqual(r.returncode, 0, r.stderr)
            self.assertEqual(s.dispatched, 1)
            self.assertEqual(s.uploads, 1)
        finally:
            s.close()

    def test_root_rc_is_checked(self):
        for rc in (0, 7):
            s = Session(root_rc=rc)
            try:
                r = s.run(['--rootcmd', 'echo root_test'])
                self.assertEqual(r.returncode, 0 if rc == 0 else 1, r.stderr + s.log.read_text())
                self.assertEqual(s.dispatched, 1)
                self.assertIn(f'###RC={rc} ###DONE', r.stdout)
            finally:
                s.close()

    def test_echo_handshake_in_real_shell(self):
        s = Session()
        try:
            # stty is the board-facing boundary; no host terminal setting is changed.
            s.shell.stdin.write(b'stty() { return 0; }\n')
            s.shell.stdin.flush()
            r = s.run(['--cmd', 'echo handshake_ok'], keep_echo='0')
            self.assertEqual(r.returncode, 0, r.stderr + s.log.read_text())
            self.assertIn('handshake_ok', r.stdout)
            log = s.log.read_text()
            self.assertIn('set +o emacs; set +o vi;', log)
            self.assertEqual(s.dispatched, 1)
        finally:
            s.close()

    def test_repeated_requests_leave_normalized_console(self):
        s = Session()
        try:
            settings = s.root / 'stty_calls'
            s.shell.stdin.write(('stty() { printf "%s\\n" "$*" >> ' + str(settings) + '; }\n').encode())
            s.shell.stdin.flush()
            for value in ('first_request', 'second_request'):
                result = s.run(['--cmd', 'echo ' + value], keep_echo='0')
                self.assertEqual(result.returncode, 0, result.stderr + s.log.read_text())
                self.assertIn(value, result.stdout)
            calls = settings.read_text().splitlines()
            self.assertEqual(len(calls), 2, calls)
            for call in calls:
                self.assertEqual(call.split()[0], '-echo')
                self.assertIn('-inlcr', call.split())
                self.assertIn('-igncr', call.split())
                self.assertIn('icrnl', call.split())
            self.assertEqual(s.dispatched, 2)
        finally:
            s.close()

    def test_safe_ping_retry_only(self):
        prefix = SOURCE.read_text().split('# argument parsing')[0]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'test.sh'
            path.write_text(prefix + r"""
RETRIES=1
count=0
send_marker_block() { count=$((count + 1)); [ "$count" = 2 ]; }
ping_device 0
[ "$count" = 2 ] || exit 11
""")
            r = subprocess.run(['bash', str(path)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('retry safe ping', r.stderr)

    def test_echo_and_stale_markers_cannot_satisfy_wait(self):
        prefix = SOURCE.read_text().split('# argument parsing')[0]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            log = root / 'log'
            log.write_text('z1tag_END\n')
            harness = prefix + '\nLOG=$1; POLL=0.01\noff=$(log_size)\n' + '''
printf 'echo z1tag_END\\n' >> "$LOG"
if wait_end_marker z1tag 0 "$off"; then exit 8; fi
printf 'z1tag_END\\n' >> "$LOG"
wait_end_marker z1tag 0 "$off" || exit 9
printf 'echo z1tag_BEGIN\\nspoof\\necho z1tag_END\\n' | extract_stream z1tag && exit 10
printf 'z1tag_BEGIN\\nreal\\nz1tag_END\\n' | extract_stream z1tag
'''
            script = root / 'test.sh'
            script.write_text(harness)
            result = subprocess.run(['bash', str(script), str(log)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, 'real\n')


if __name__ == '__main__':
    unittest.main()
