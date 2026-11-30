"""Real-shell PTY tests. Input is case-folded and every literal 'w' is lost."""
import importlib.util
import os
from pathlib import Path
import pty
import re
import select
import subprocess
import sys
import tempfile
import threading
import time
import tty
import unittest


SOURCE = Path(__file__).with_name("z1_uart_hex.py")
spec = importlib.util.spec_from_file_location("z1_uart_hex", SOURCE)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class Session:
    def __init__(self, *, corrupt=False, lose_dispatch=False, root=False,
                 stale_result=False, drop_result=False):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.stage = self.directory / "stageWithw"
        self.stage.mkdir()
        self.log = self.directory / "capture.log"
        self.log.touch()
        self.master, self.slave = pty.openpty()
        tty.setraw(self.slave)
        self.output = self.log.open("ab", buffering=0)
        self.shell = subprocess.Popen(["bash", "--noprofile", "--norc"],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT)
        self.stop = False
        self.corrupt, self.corrupted = corrupt, False
        self.lose_dispatch, self.root_enabled = lose_dispatch, root
        self.drop_result = drop_result
        self.wire, self.dispatched, self.dispatch_tag = [], 0, None
        if stale_result:
            (self.stage / "out.txt").write_text("stale_receipt\nfalse_success\n###RC=0 ###DONE\n")
        self.threads = [threading.Thread(target=self.input, daemon=True),
                        threading.Thread(target=self.capture, daemon=True),
                        threading.Thread(target=self.daemon, daemon=True)]
        for thread in self.threads:
            thread.start()

    def input(self):
        pending = b""
        while not self.stop:
            if not select.select([self.master], [], [], .02)[0]:
                continue
            try:
                pending += os.read(self.master, 65536)
            except OSError:
                return
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                self.wire.append(line)
                # Actual regression boundary: uppercase folding and lost 'w'.
                line = line.lower().replace(b"w", b"")
                if (b'; sh "$p";' in line or b'&& ln "$p" "$c";' in line):
                    self.dispatched += 1
                    self.dispatch_tag = line.split(b";", 1)[0][2:]
                if self.corrupt and not self.corrupted:
                    match = re.search(rb"printf '(\\x[0-9a-f]{2})", line)
                    if match and b'>> "$p"' in line:
                        i = match.start(1) + 3
                        line = line[:i] + (b"0" if line[i:i + 1] != b"0" else b"1") + line[i + 1:]
                        self.corrupted = True
                # Echo contains marker source text; it must never be a receipt.
                self.output.write(b"echo " + line + b"\r\n")
                self.shell.stdin.write(line + b"\n")
                self.shell.stdin.flush()

    def capture(self):
        while not self.stop:
            line = self.shell.stdout.readline()
            if not line:
                return
            if (self.lose_dispatch and self.dispatch_tag and
                    line.strip() == self.dispatch_tag + b"_end"):
                continue
            self.output.write(line)

    def daemon(self):
        while not self.stop:
            cmd = self.stage / "cmd.sh"
            if self.root_enabled and cmd.exists():
                claimed = self.stage / "cmd.run"
                try:
                    cmd.rename(claimed)
                except FileNotFoundError:
                    continue
                # Let the first host poll encounter the deliberately stale result.
                time.sleep(.08)
                result = subprocess.run(["bash", str(claimed)], capture_output=True)
                if not self.drop_result:
                    temp = self.stage / "out.tmp"
                    temp.write_bytes(result.stdout + result.stderr +
                                     f"###RC={result.returncode} ###DONE\n".encode())
                    temp.replace(self.stage / "out.txt")
                claimed.unlink()
            time.sleep(.01)

    def run(self, arguments, wait=.5):
        return subprocess.run([sys.executable, str(SOURCE),
                               "--device", os.ttyname(self.slave), "--log", str(self.log),
                               "--stage", str(self.stage), "--wait", str(wait),
                               "--send-bytes", "256", "--send-delay", "0", *arguments],
                              capture_output=True, timeout=20)

    def close(self):
        self.stop = True
        self.shell.terminate()
        self.shell.wait(timeout=2)
        self.shell.stdin.close()
        self.shell.stdout.close()
        os.close(self.master)
        os.close(self.slave)
        for thread in self.threads:
            thread.join(timeout=.5)
        self.output.close()
        self.temp.cleanup()


class HexTransportTests(unittest.TestCase):
    def test_casefold_and_lost_w_preserve_exact_binary_and_path(self):
        session = Session()
        try:
            data = bytes(range(256)) + b"UPPERlowerwW\x00\xff\n"
            path = session.directory / "input.bin"
            path.write_bytes(data)
            result = session.run([str(path), "UpperWithw.bin"])
            self.assertEqual(result.returncode, 0, result.stderr + session.log.read_bytes())
            self.assertEqual((session.stage / "UpperWithw.bin").read_bytes(), data)
            self.assertTrue(session.wire)
            for line in session.wire:
                self.assertIsNone(re.search(rb"[A-Zw]", line), line)
                self.assertNotIn(b"stty", line)
        finally:
            session.close()

    def test_shell_script_case_and_remote_status(self):
        session = Session()
        try:
            for command, status in (("printf '%s\\n' 'UPPERwW'", 0), ("printf bad; exit 7", 7)):
                result = session.run(["--cmd", command])
                self.assertEqual(result.returncode, status, result.stderr + session.log.read_bytes())
            self.assertEqual(session.dispatched, 2)
            self.assertIn(b"UPPERwW", session.log.read_bytes())
        finally:
            session.close()

    def test_corrupt_chunk_never_dispatches(self):
        session = Session(corrupt=True)
        try:
            result = session.run(["--cmd", "echo MUST_NOT_RUN"])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"checksum mismatch", result.stderr)
            self.assertTrue(session.corrupted)
            self.assertEqual(session.dispatched, 0)
        finally:
            session.close()

    def test_missing_shell_dispatch_receipt_never_replays(self):
        session = Session(lose_dispatch=True)
        try:
            counter = session.stage / "counter"
            result = session.run(["--cmd", f"printf x >> '{counter}'"])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"not replaying", result.stderr)
            self.assertEqual(session.dispatched, 1)
            self.assertEqual(counter.read_bytes(), b"x")
        finally:
            session.close()

    def test_root_receipt_binding_and_authoritative_rc(self):
        for command, status in (("echo ROOTw_OK", 0), ("echo ROOTw_FAIL; exit 9", 9)):
            session = Session(root=True, stale_result=True)
            try:
                result = session.run(["--rootcmd", command], wait=1)
                self.assertEqual(result.returncode, status, result.stderr + session.log.read_bytes())
                self.assertIn(f"###RC={status} ###DONE".encode(), result.stdout)
                self.assertNotIn(b"false_success", result.stdout)
                self.assertEqual(session.dispatched, 1)
            finally:
                session.close()

    def test_lost_root_dispatch_receipt_is_not_replayed(self):
        session = Session(root=True, lose_dispatch=True)
        try:
            counter = session.stage / "counter"
            result = session.run(["--rootcmd", f"printf x >> '{counter}'"])
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(session.dispatched, 1)
            self.assertEqual(counter.read_bytes(), b"x")
        finally:
            session.close()

    def test_lost_root_result_cannot_accept_stale_success(self):
        session = Session(root=True, stale_result=True, drop_result=True)
        try:
            result = session.run(["--rootcmd", "echo ROOTw_OK"])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"dispatched once, not replaying", result.stderr)
            self.assertEqual(session.dispatched, 1)
        finally:
            session.close()

    def test_full_line_markers_and_new_capture_offset(self):
        tag = "z1h123"
        self.assertIsNone(module.parse_frame(b"echo z1h123_begin\necho z1h123_end\n", tag))
        self.assertIsNone(module.parse_frame(b"z1h123_begin\nz1h123_rc=0\nz1h123_end", tag))
        self.assertEqual(module.parse_frame(b"z1h123_begin\nreal\nz1h123_rc=0\nz1h123_end\n", tag), (b"real", 0))
        # Even a matching preexisting frame is ignored: each frame starts at
        # its own capture byte offset before the one write.
        session = Session(lose_dispatch=True)
        old_token = module.token
        try:
            with module.Writer(os.ttyname(session.slave), session.log,
                               stage=str(session.stage), timeout=.1,
                               send_bytes=256, send_delay=0) as writer:
                module.token = lambda: tag
                session.output.write(b"z1h123_begin\nstale\nz1h123_rc=0\nz1h123_end\n")
                session.dispatch_tag = tag.encode()
                with self.assertRaises(module.TransportError):
                    writer.frame(":")
        finally:
            module.token = old_token
            session.close()


if __name__ == "__main__":
    unittest.main()
