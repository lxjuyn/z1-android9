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
                 stale_result=False, drop_result=False, root_delay=.08,
                 incomplete_result=False):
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
        self.root_delay, self.incomplete_result = root_delay, incomplete_result
        self.root_transform = self.before_readback = self.capture_transform = None
        self.probes, self.readbacks = 0, 0
        self.wire, self.dispatched, self.dispatch_tag = [], 0, None
        if stale_result:
            data = (stale_result if isinstance(stale_result, bytes) else
                    b"stale_receipt\nfalse_success\n###RC=0 ###DONE\n")
            (self.stage / "out.txt").write_bytes(data)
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
                if b'tail -c 64 "$o"' in line:
                    self.probes += 1
                if b'3< "$o"' in line:
                    self.readbacks += 1
                    if self.before_readback:
                        self.before_readback(self)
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
            if self.capture_transform:
                line = self.capture_transform(line)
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
                result = subprocess.run(["bash", str(claimed)], capture_output=True)
                data = (result.stdout + result.stderr +
                        f"###RC={result.returncode} ###DONE\n".encode())
                if self.root_transform:
                    data = self.root_transform(data)
                if self.incomplete_result:
                    # Includes a plausible trailer inside the unfinished body.
                    # The final line still cannot complete the current request.
                    (self.stage / "out.txt").write_bytes(
                        result.stdout + b"###RC=0 ###DONE\nstill running\n")
                # Let host polls see old or current but unfinished output.
                time.sleep(self.root_delay)
                if not self.drop_result:
                    temp = self.stage / "out.tmp"
                    temp.write_bytes(data)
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

    def test_huge_stale_output_is_not_transmitted_on_each_poll(self):
        stale = b"stale_receipt\n" + b"oldw_result" * (600 * 1024) + b"\n###RC=0 ###DONE\n"
        session = Session(root=True, stale_result=stale, root_delay=.65)
        try:
            result = session.run(["--rootcmd", "echo ROOTw_OK"], wait=2)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"ROOTw_OK", result.stdout)
            self.assertNotIn(b"oldw_result", session.log.read_bytes())
            self.assertGreaterEqual(session.probes, 3)
            self.assertEqual(session.readbacks, 1)
            self.assertLess(session.log.stat().st_size, 30000)
            self.assertEqual(session.dispatched, 1)
        finally:
            session.close()

    def test_current_unfinished_output_is_only_probed(self):
        session = Session(root=True, incomplete_result=True, drop_result=True)
        try:
            result = session.run(["--rootcmd", "echo CURRENTw_PENDING"], wait=.45)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"dispatched once, not replaying", result.stderr)
            self.assertEqual(session.readbacks, 0)
            self.assertGreaterEqual(session.probes, 2)
            self.assertEqual(session.dispatched, 1)
        finally:
            session.close()

    def test_unfinished_current_output_then_atomic_completion(self):
        session = Session(root=True, incomplete_result=True, root_delay=.45)
        try:
            result = session.run(["--rootcmd", "echo CURRENTw_DONE; exit 17"], wait=1)
            self.assertEqual(result.returncode, 17, result.stderr)
            self.assertIn(b"CURRENTw_DONE", result.stdout)
            self.assertNotIn(b"still running", result.stdout)
            self.assertEqual(session.readbacks, 1)
            self.assertEqual(session.dispatched, 1)
        finally:
            session.close()

    def test_root_binary_result_survives_corrupting_literal_w_console(self):
        session = Session(root=True)
        session.capture_transform = lambda line: line.replace(b"w", b"\xff")
        try:
            data = bytes(range(256)) + b"UpperwW\x00\xff\n"
            command = "printf '" + module.hex_string(data) + "'"
            result = session.run(["--rootcmd", command], wait=2)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(data, result.stdout)
            self.assertEqual(session.readbacks, 1)
            for line in session.wire:
                self.assertIsNone(re.search(rb"[A-Zw]", line), line)
        finally:
            session.close()

    def test_corrupt_root_receipt_cannot_complete(self):
        session = Session(root=True)
        session.root_transform = lambda data: b"bad_receipt\n" + data.split(b"\n", 1)[1]
        try:
            result = session.run(["--rootcmd", "echo ROOTw_OK"])
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(session.readbacks, 0)
            self.assertEqual(session.dispatched, 1)
        finally:
            session.close()

    def test_result_replaced_or_truncated_after_completed_probe_is_rejected(self):
        for change in ("replace", "truncate"):
            with self.subTest(change=change):
                session = Session(root=True)
                def mutate(current):
                    path = current.stage / "out.txt"
                    if change == "replace":
                        other = current.stage / "replacement"
                        other.write_bytes(b"wrong_receipt\nfalse_success\n###RC=0 ###DONE\n")
                        other.replace(path)
                    else:
                        path.write_bytes(path.read_bytes()[:-5])
                session.before_readback = mutate
                try:
                    result = session.run(["--rootcmd", "echo ROOTw_OK"], wait=1)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(b"receipt or trailer changed", result.stderr)
                    self.assertEqual(session.readbacks, 1)
                    self.assertEqual(session.dispatched, 1)
                finally:
                    session.close()

    def test_bad_hex_is_requeried_but_different_remote_checksums_are_fatal(self):
        for corruption in ("hex", "checksum", "non_ascii"):
            with self.subTest(corruption=corruption):
                session = Session(root=True)
                changed = []
                def mutate(line):
                    if session.readbacks and not changed:
                        if corruption == "checksum" and re.fullmatch(rb"[0-9a-f]{64}  -\n", line):
                            changed.append(True)
                            return (b"0" if line[:1] != b"0" else b"1") + line[1:]
                        if corruption != "checksum" and re.fullmatch(rb"[0-9a-f]{100,}\n", line):
                            changed.append(True)
                            return ((b"\xff" if corruption == "non_ascii" else
                                     b"0" if line[:1] != b"0" else b"1") + line[1:])
                    return line
                session.capture_transform = mutate
                try:
                    result = session.run(["--rootcmd", "echo ROOTw_RESULT_PADDING_PADDING"], wait=1)
                    if corruption == "checksum":
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(b"changed during readback", result.stderr)
                        self.assertEqual(session.readbacks, 1)
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertIn(b"ROOTw_RESULT_PADDING_PADDING", result.stdout)
                        self.assertEqual(session.readbacks, 2)
                    self.assertNotIn(b"UnicodeDecodeError", result.stderr)
                    self.assertTrue(changed)
                    self.assertEqual(session.dispatched, 1)
                finally:
                    session.close()

    def test_capture_replaced_or_truncated_aborts_without_replay(self):
        for change in ("replace", "truncate"):
            with self.subTest(change=change):
                session = Session(root=True)
                def mutate(current):
                    if change == "replace":
                        other = current.directory / "replacement.log"
                        other.write_bytes(current.log.read_bytes())
                        other.replace(current.log)
                    else:
                        current.log.write_bytes(b"")
                session.before_readback = mutate
                try:
                    result = session.run(["--rootcmd", "echo ROOTw_OK"], wait=1)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(b"capture " + change.encode(), result.stderr)
                    self.assertEqual(session.dispatched, 1)
                    self.assertEqual(session.readbacks, 1)
                finally:
                    session.close()

    def test_oversized_current_result_has_no_full_readback(self):
        session = Session(root=True)
        session.root_transform = lambda data: (data.split(b"\n", 1)[0] + b"\n" +
                                               b"x" * module.MAX_RESULT_BYTES +
                                               b"\n###RC=0 ###DONE\n")
        try:
            result = session.run(["--rootcmd", "echo ROOTw_OK"], wait=1)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"readback failed", result.stderr)
            self.assertLess(session.log.stat().st_size, 30000)
            self.assertEqual(session.dispatched, 1)
            self.assertEqual(session.readbacks, 1)
        finally:
            session.close()

    def test_exact_4_mib_result_is_fetched_once_and_byte_exact(self):
        session = Session(root=True)
        expected = []
        def make_boundary(data):
            prefix = data.split(b"\n", 1)[0] + b"\n"
            suffix = b"\n###RC=0 ###DONE\n"
            body = b"wW\x00\xff" * ((module.MAX_RESULT_BYTES - len(prefix) - len(suffix)) // 4)
            body += b"x" * (module.MAX_RESULT_BYTES - len(prefix) - len(suffix) - len(body))
            expected.append(prefix + body + suffix)
            return expected[0]
        session.root_transform = make_boundary
        try:
            result = session.run(["--rootcmd", "echo ROOTw_OK"], wait=5)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(expected[0]), module.MAX_RESULT_BYTES)
            self.assertEqual(result.stdout, expected[0] + b"\n")
            self.assertEqual(session.dispatched, 1)
            self.assertEqual(session.readbacks, 1)
        finally:
            session.close()

    def test_in_place_mutation_during_result_transfer_is_rejected(self):
        session = Session(root=True)
        session.root_transform = lambda data: (data.split(b"\n", 1)[0] + b"\n" +
                                               b"x" * (512 * 1024) +
                                               b"\n###RC=0 ###DONE\n")
        changed = []
        def mutate(line):
            if (session.readbacks and not changed and
                    re.fullmatch(rb"[0-9a-f]{64}  -\n", line)):
                changed.append(True)
                (session.stage / "out.txt").write_bytes(b"truncated mid-transfer\n")
            return line
        session.capture_transform = mutate
        try:
            result = session.run(["--rootcmd", "echo ROOTw_OK"], wait=2)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"changed during readback", result.stderr)
            self.assertTrue(changed)
            self.assertEqual(session.dispatched, 1)
            self.assertEqual(session.readbacks, 1)
        finally:
            session.close()

    def test_corrupt_probe_hex_is_rejected_then_queried_with_fresh_nonce(self):
        session = Session(root=True)
        changed = []
        def mutate(line):
            if (session.probes and not session.readbacks and not changed and
                    re.fullmatch(rb"(?: [0-9a-f]{2}){1,16}\n", line)):
                changed.append(True)
                return b"\xff" + line[1:]
            return line
        session.capture_transform = mutate
        try:
            result = session.run(["--rootcmd", "echo ROOTw_OK"], wait=1)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"ROOTw_OK", result.stdout)
            self.assertTrue(changed)
            self.assertEqual(session.dispatched, 1)
            self.assertEqual(session.readbacks, 1)
            probes = [line.split(b";", 1)[0] for line in session.wire
                      if b'tail -c 64 "$o"' in line]
            self.assertGreaterEqual(len(probes), 2)
            self.assertEqual(len(set(probes)), len(probes))
        finally:
            session.close()

    def test_kernel_noise_in_pending_probe_and_frame_status_is_requeried(self):
        for location in ("pending", "probe", "frame_status"):
            with self.subTest(location=location):
                session = Session(root=True, root_delay=.35)
                changed = []
                def mutate(line):
                    if session.probes and not session.readbacks and not changed:
                        target = ((location == "pending" and line == b"pending\n") or
                                  (location == "probe" and
                                   re.fullmatch(rb"(?: [0-9a-f]{2}){1,16}\n", line)) or
                                  (location == "frame_status" and b"_rc=0\n" in line))
                        if target:
                            changed.append(True)
                            return line + b"[ 247.013] kernel: interrupted query\n"
                    return line
                session.capture_transform = mutate
                try:
                    result = session.run(["--rootcmd", "echo ROOTw_OK"], wait=1.5)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(b"ROOTw_OK", result.stdout)
                    self.assertNotIn(b"interrupted query", result.stdout)
                    self.assertTrue(changed)
                    self.assertEqual(session.dispatched, 1)
                    self.assertEqual(session.readbacks, 1)
                    self.assertGreaterEqual(session.probes, 2)
                finally:
                    session.close()

    def test_persistent_probe_noise_expires_absolute_deadline_without_dispatch_replay(self):
        session = Session(root=True)
        def mutate(line):
            if session.probes and not session.readbacks and (line == b"pending\n" or
                    re.fullmatch(rb"(?: [0-9a-f]{2}){1,16}\n", line)):
                return line + b"[ 221.001] kernel: repeated probe noise\n"
            return line
        session.capture_transform = mutate
        try:
            started = time.monotonic()
            result = session.run(["--rootcmd", "echo ROOTw_OK"], wait=.55)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"dispatched once, not replaying", result.stderr)
            self.assertLess(time.monotonic() - started, 2)
            self.assertGreaterEqual(session.probes, 2)
            self.assertEqual(session.readbacks, 0)
            self.assertEqual(session.dispatched, 1)
        finally:
            session.close()

    def test_result_hex_and_frame_noise_retry_at_most_three_fresh_reads(self):
        session = Session(root=True)
        changed = []
        def mutate(line):
            if session.readbacks == 1 and b"_rc=0\n" in line:
                changed.append("frame")
                return line + line
            if session.readbacks == 2 and re.fullmatch(rb"[0-9a-f]{100,}\n", line):
                changed.append("hex")
                return line[:20] + b"[ 247.9] kernel: hex interrupted\n" + line[20:]
            return line
        session.capture_transform = mutate
        try:
            result = session.run(["--rootcmd", "echo ROOTw_RESULT_PADDING_PADDING"], wait=2)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(b"ROOTw_RESULT_PADDING_PADDING", result.stdout)
            self.assertEqual(changed, ["frame", "hex"])
            self.assertEqual(session.readbacks, 3)
            self.assertEqual(session.dispatched, 1)
            reads = [line.split(b";", 1)[0] for line in session.wire if b'3< "$o"' in line]
            self.assertEqual(len(set(reads)), 3)
        finally:
            session.close()

    def test_persistent_result_noise_stops_after_three_reads(self):
        session = Session(root=True)
        def mutate(line):
            if session.readbacks and re.fullmatch(rb"[0-9a-f]{100,}\n", line):
                return line[:20] + b"[ 221.1] kernel: persistent noise\n" + line[20:]
            return line
        session.capture_transform = mutate
        try:
            result = session.run(["--rootcmd", "echo ROOTw_RESULT_PADDING_PADDING"], wait=3)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"read-only attempts/deadline", result.stderr)
            self.assertEqual(session.readbacks, 3)
            self.assertEqual(session.dispatched, 1)
        finally:
            session.close()

    def test_root_mutation_with_extra_wire_noise_is_still_immediately_fatal(self):
        session = Session(root=True)
        session.root_transform = lambda data: (data.split(b"\n", 1)[0] + b"\n" +
                                               b"x" * (512 * 1024) +
                                               b"\n###RC=0 ###DONE\n")
        changed = []
        def mutate(line):
            if (session.readbacks and not changed and
                    re.fullmatch(rb"[0-9a-f]{64}  -\n", line)):
                changed.append(True)
                (session.stage / "out.txt").write_bytes(b"changed remotely\n")
                return line + b"[ 247.9] kernel: noise accompanies remote mutation\n"
            return line
        session.capture_transform = mutate
        try:
            result = session.run(["--rootcmd", "echo ROOTw_OK"], wait=2)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"changed during readback", result.stderr)
            self.assertTrue(changed)
            self.assertEqual(session.readbacks, 1)
            self.assertEqual(session.dispatched, 1)
        finally:
            session.close()

    def test_valid_remote_checksum_cannot_change_between_noisy_readbacks(self):
        session = Session(root=True)
        changed = []
        def mutate(line):
            if session.readbacks == 1 and re.fullmatch(rb"[0-9a-f]{100,}\n", line):
                changed.append(True)
                return b"\xff" + line[1:]
            return line
        def replace_on_retry(current):
            if current.readbacks == 2:
                path = current.stage / "out.txt"
                path.write_bytes(path.read_bytes().replace(b"ROOTw_RESULT", b"ALTERED_RESULT"))
        session.capture_transform = mutate
        session.before_readback = replace_on_retry
        try:
            result = session.run(["--rootcmd", "echo ROOTw_RESULT_PADDING_PADDING"], wait=2)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"changed between readbacks", result.stderr)
            self.assertTrue(changed)
            self.assertEqual(session.readbacks, 2)
            self.assertEqual(session.dispatched, 1)
        finally:
            session.close()

    def test_malformed_frame_status_stays_fail_closed(self):
        tag = "z1h123"
        for body in (b"", b"z1h123_rc=0\nz1h123_rc=0\n", b"z1h123_rc=999\n",
                     b"z1h123_rc=0\nextra\n"):
            with self.subTest(body=body), self.assertRaises(module.TransportError):
                module.parse_frame(b"z1h123_begin\n" + body + b"z1h123_end\n", tag)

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
