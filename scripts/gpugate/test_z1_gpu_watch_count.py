"""Run the real counter and daemon comparison with fake kernel log readers.

Only lima_errs(), the baseline assignment and the comparison are extracted.
The whole daemon is never sourced, so tests cannot write markers or /dev/kmsg.
The Android runner uses the archived device mksh under QEMU in a PID namespace;
grep remains the host executable, while dmesg is always a harmless shell stub.
"""
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SOURCE = Path(os.environ.get("Z1_GPU_WATCH_SOURCE", str(HERE / "z1_gpu_watch.sh")))
MKSH_SHA256 = "77fe8e17219ddd2b8387df84fdede19b30ecf705491a47b66224cb57782d6fe8"


class CounterCases:
    @classmethod
    def helpers(cls):
        source = SOURCE.read_text()
        function = re.search(r"^lima_errs\(\) \{\n.*?^\}", source, re.M | re.S)
        baseline = re.search(r"^base=\$\(lima_errs\)$", source, re.M)
        comparison = re.search(
            r'^    now=\$\(lima_errs\)\n    if \[ "\$now" -ge '
            r'\$\(\(base \+ K_LIMA_ERR\)\) \]; then\n.*?^    fi$',
            source, re.M | re.S,
        )
        if not function or not baseline or not comparison:
            raise AssertionError("Cannot find production function and daemon call sites")
        return function[0], baseline[0], comparison[0]

    def run_counter(self, before="", after=None, *, read_rc=0, grep_stub=None,
                    no_dmesg=False, no_grep=False):
        function, baseline, comparison = self.helpers()
        if after is None:
            after = before
        with tempfile.TemporaryDirectory(prefix="z1-gpu-count-") as tmp:
            # Omit dmesg/grep in these cases, but keep printf: Android mksh
            # invokes the external toybox applet rather than a printf builtin.
            path = tmp if no_dmesg or no_grep else "/usr/bin:/bin"
            Path(tmp, "printf").symlink_to(shutil.which("printf") or "/usr/bin/printf")
            dmesg = "" if no_dmesg else f"""
dmesg() {{
    case "$phase" in
        base) printf '%s' {shlex.quote(before)} ;;
        now) printf '%s' {shlex.quote(after)} ;;
    esac
    return {read_rc}
}}
"""
            grep = "" if grep_stub is None else "grep() { " + grep_stub + "; }\n"
            code = f"""
PATH={shlex.quote(path)}
{dmesg}
{grep}
{function}
trip() {{ printf 'TRIPPED\\n'; }}
K_LIMA_ERR=5
phase=base
{baseline}
phase=now
{comparison}
printf 'RESULT=%s,%s\\n' "$base" "$now"
"""
            env = dict(os.environ, TMPDIR=tmp, ENV="/dev/null")
            return subprocess.run(self.runner + ["-c", code], env=env,
                                  text=True, capture_output=True, timeout=15)

    def assert_count(self, result, before, after=None, *, trip=False):
        if after is None:
            after = before
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = ("TRIPPED\n" if trip else "") + f"RESULT={before},{after}\n"
        self.assertEqual(result.stdout, expected, result.stderr)
        self.assertEqual(result.stderr, "")

    def test_no_match_keeps_daemon_arithmetic_alive(self):
        self.assert_count(self.run_counter("normal boot\nother irq\n"), 0)

    def test_empty_log_is_one_zero(self):
        self.assert_count(self.run_counter(), 0)

    def test_one_matching_line(self):
        self.assert_count(self.run_counter("lima: gp error irq state=4000\n"), 1)

    def test_count_is_matching_lines_and_delta_trips(self):
        before = "gp error irq twice gp error irq\n"
        after = before + "not an error\n" + "gp error irq\n" * 5
        self.assert_count(self.run_counter(before, after), 1, 6, trip=True)

    def test_below_threshold_does_not_trip(self):
        self.assert_count(self.run_counter("gp error irq\n", "gp error irq\n" * 5),
                          1, 5)

    def test_dmesg_failure_is_zero(self):
        self.assert_count(self.run_counter(read_rc=1), 0)

    def test_dmesg_partial_output_on_failure_is_not_a_valid_sample(self):
        self.assert_count(self.run_counter("gp error irq\n" * 6, read_rc=5), 0)

    def test_missing_dmesg(self):
        self.assert_count(self.run_counter(no_dmesg=True), 0)

    def test_missing_grep(self):
        self.assert_count(self.run_counter("gp error irq\n", no_grep=True), 0)

    def test_grep_error_discards_even_numeric_output(self):
        self.assert_count(self.run_counter("gp error irq\n",
                          grep_stub="printf '9\\n'; return 2"), 0)

    def test_malformed_grep_success_cannot_break_arithmetic(self):
        for value in ("", "bad", "0\n0\n", " 0\n", "-1\n", "08\n"):
            with self.subTest(value=value):
                self.assert_count(self.run_counter(grep_stub=
                    "printf '%s' " + shlex.quote(value) + "; return 0"), 0)


class HostShellCounterTest(CounterCases, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner = ["/bin/sh"]


class AndroidMkshCounterTest(CounterCases, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qemu = shutil.which(os.environ.get("QEMU_ARM", "qemu-arm"))
        unshare = shutil.which("unshare")
        guest = Path(os.environ.get("Z1_ANDROID_MKSH_ROOT", str(
            ROOT / "out/z1_recovery_20261112_233945/android_shell_check/root")))
        shell = guest / "system/bin/sh"
        if not qemu or not unshare or not shell.is_file():
            raise unittest.SkipTest("QEMU, user/PID namespaces and archived Android mksh required")
        if hashlib.sha256(shell.read_bytes()).hexdigest() != MKSH_SHA256:
            raise AssertionError("Android mksh fixture is not the device R7 shell")
        # Android's legacy bionic has a 16-bit PID limit. A user/PID namespace
        # makes the QEMU guest deterministic even on a host with larger PIDs.
        cls.runner = [unshare, "--user", "--map-root-user", "--pid", "--fork",
                      qemu, "-L", str(guest), str(shell)]
        probe = subprocess.run(cls.runner + ["-c", ":"], text=True,
                               capture_output=True, timeout=15)
        if probe.returncode:
            raise unittest.SkipTest("Android namespace runner unavailable: " + probe.stderr.strip())


if __name__ == "__main__":
    print(f"source={SOURCE}\nsha256={hashlib.sha256(SOURCE.read_bytes()).hexdigest()}",
          flush=True)
    unittest.main(verbosity=2)
