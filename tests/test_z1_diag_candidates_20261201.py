#!/usr/bin/env python3
"""Run the production shell tools against isolated sysfs/proc fixtures."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
DIAG = ROOT / "scripts/diag"


class DiagnosticCandidates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="z1-diag-host-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.base.chmod(0o777)
        self.sys = self.base / "sys"
        self.proc = self.base / "proc"
        self.policy = self.sys / "devices/system/cpu/cpufreq/policy0"
        self.state = self.base / "state"
        self.cap = self.base / "cap.sh"
        self.snapshot = self.base / "snapshot.sh"
        shutil.copy2(DIAG / "z1_cpu_cap_20261201.sh", self.cap)
        shutil.copy2(DIAG / "z1_snapshot_20261201.sh", self.snapshot)
        self.put(self.proc / "sys/kernel/random/boot_id", "boot-a")
        self.put(self.policy / "scaling_min_freq", "598000", writable=True)
        self.put(self.policy / "scaling_max_freq", "1300000", writable=True)
        self.put(self.policy / "scaling_governor", "performance", writable=True)
        self.put(self.policy / "scaling_available_frequencies", "598000 1001000 1300000")
        self.env = dict(os.environ, Z1_SYSFS_ROOT=str(self.sys),
                        Z1_PROC_ROOT=str(self.proc), Z1_CPU_POLICY=str(self.policy),
                        Z1_CPU_CAP_STATE=str(self.state))

    def put(self, path, value, writable=False):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value + "\n")
        path.chmod(0o666 if writable else 0o644)

    def shell(self, script, *args, ok=True):
        # Dropping host root makes real read-only fixture permissions effective.
        kwargs = {"user": 65534, "group": 65534} if os.geteuid() == 0 else {}
        result = subprocess.run(["sh", str(script), *args], env=self.env,
                                capture_output=True, text=True, timeout=12,
                                **kwargs)
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def run_cap(self, action, **kwargs):
        return self.shell(self.cap, action, **kwargs)

    def limits(self):
        return tuple((self.policy / name).read_text().strip() for name in
                     ("scaling_min_freq", "scaling_max_freq", "scaling_governor"))

    def test_apply_restore_and_reapply_are_idempotent(self):
        self.assertIn("state=absent", self.run_cap("status").stdout)
        self.assertFalse(self.state.exists())
        self.run_cap("restore")
        self.run_cap("apply")
        self.assertEqual(self.limits(), ("598000", "1001000", "performance"))
        saved = (self.state / "state").read_text()
        self.run_cap("apply")
        self.assertEqual((self.state / "state").read_text(), saved)
        self.assertIn("original_max=1300000", self.run_cap("status").stdout)
        self.run_cap("restore")
        self.assertEqual(self.limits(), ("598000", "1300000", "performance"))
        self.run_cap("restore")
        self.run_cap("apply")
        self.run_cap("restore")
        self.assertEqual(self.limits(), ("598000", "1300000", "performance"))

    def test_high_min_is_lowered_and_fully_restored(self):
        self.put(self.policy / "scaling_min_freq", "1300000", writable=True)
        self.run_cap("apply")
        self.assertEqual(self.limits(), ("1001000", "1001000", "performance"))
        self.run_cap("restore")
        self.assertEqual(self.limits(), ("1300000", "1300000", "performance"))

    def test_no_unadvertised_cap_or_frequency_raise(self):
        self.put(self.policy / "scaling_available_frequencies", "598000 1300000")
        self.run_cap("apply", ok=False)
        self.assertEqual(self.limits(), ("598000", "1300000", "performance"))
        self.assertFalse((self.state / "state").exists())
        self.put(self.policy / "scaling_available_frequencies", "598000 1001000 1300000")
        self.put(self.policy / "scaling_max_freq", "598000", writable=True)
        self.run_cap("apply", ok=False)
        self.assertEqual(self.limits(), ("598000", "598000", "performance"))

    def test_external_governor_and_limits_are_not_overwritten(self):
        self.run_cap("apply")
        for field, value in (("scaling_governor", "schedutil"),
                             ("scaling_min_freq", "600000"),
                             ("scaling_max_freq", "900000")):
            original = (self.policy / field).read_text().strip()
            self.put(self.policy / field, value, writable=True)
            before = self.limits()
            self.assertIn("matches_expected=0", self.run_cap("status").stdout)
            self.run_cap("restore", ok=False)
            self.run_cap("apply", ok=False)
            self.assertEqual(self.limits(), before)
            self.put(self.policy / field, original, writable=True)
        self.run_cap("restore")

    def test_cross_boot_rejected_without_writes(self):
        self.run_cap("apply")
        saved = (self.state / "state").read_bytes()
        self.put(self.proc / "sys/kernel/random/boot_id", "boot-b")
        for action in ("status", "apply", "restore"):
            self.run_cap(action, ok=False)
        self.assertEqual((self.state / "state").read_bytes(), saved)
        self.assertEqual(self.limits(), ("598000", "1001000", "performance"))

    def test_write_failure_rolls_back_prior_min_change(self):
        self.put(self.policy / "scaling_min_freq", "1300000", writable=True)
        (self.policy / "scaling_max_freq").chmod(0o444)
        result = self.run_cap("apply", ok=False)
        self.assertIn("original limits restored", result.stderr)
        self.assertEqual(self.limits(), ("1300000", "1300000", "performance"))
        self.assertIn("state=restored", self.run_cap("status").stdout)

    def test_restore_failure_retains_journal_and_can_retry(self):
        self.put(self.policy / "scaling_min_freq", "1300000", writable=True)
        self.run_cap("apply")
        (self.policy / "scaling_min_freq").chmod(0o444)
        self.run_cap("restore", ok=False)
        self.assertEqual(self.limits(), ("1001000", "1300000", "performance"))
        self.assertIn("pending=min", self.run_cap("status").stdout)
        (self.policy / "scaling_min_freq").chmod(0o666)
        self.run_cap("restore")
        self.assertEqual(self.limits(), ("1300000", "1300000", "performance"))

    def test_interrupted_write_journal_accepts_old_or_new_value(self):
        self.run_cap("apply")
        for current in ("1001000", "1300000"):
            self.put(self.policy / "scaling_max_freq", current, writable=True)
            (self.state / "state").write_text(
                "boot-a 598000 1300000 performance 598000 1001000 max 1300000 active\n")
            self.run_cap("restore")
            self.assertEqual(self.limits(), ("598000", "1300000", "performance"))

    def test_lock_and_corrupt_state_are_rejected(self):
        self.run_cap("apply")
        (self.state / "lock").mkdir()
        self.run_cap("restore", ok=False)
        (self.state / "lock").rmdir()
        (self.state / "state").write_text("not a shell script; do not execute\n")
        self.run_cap("restore", ok=False)
        self.assertEqual(self.limits(), ("598000", "1001000", "performance"))

    def test_snapshot_is_read_only_and_filters_private_dump_data(self):
        self.put(self.proc / "sys/kernel/osrelease", "7.0.0-rc7-z1+")
        self.put(self.proc / "uptime", "123.45 12.34")
        self.put(self.proc / "loadavg", "0.10 0.20 0.30 1/55 8888")
        self.put(self.proc / "meminfo", "MemTotal: 1000 kB\nPrivateMetric: 1")
        self.put(self.sys / "class/power_supply/battery/voltage_now", "3800000")
        self.put(self.sys / "class/thermal/thermal_zone0/temp", "42000")
        self.put(self.sys / "class/thermal/cooling_device0/cur_state", "1")
        self.put(self.sys / "class/devfreq/13040000.gpu/cur_freq", "416000000")
        self.put(self.sys / "class/backlight/z1/brightness", "102")
        binary = self.base / "bin"
        self.put(binary / "dumpsys", "#!/bin/sh\necho 'PrivateWindow my.private.app device_id=SECRET'\necho 'z1hwc2_metrics version=r7.candidate-1 opened_ms=10 frames=50 copy_bytes=123 secret=SECRET'\necho 'account=SECRET'")
        self.put(binary / "getprop", "#!/bin/sh\necho 1")
        (binary / "dumpsys").chmod(0o755)
        (binary / "getprop").chmod(0o755)
        self.env["PATH"] = str(binary) + ":/usr/bin:/bin"
        before = {p: p.read_bytes() for tree in (self.sys, self.proc)
                  for p in tree.rglob("*") if p.is_file()}
        result = self.shell(self.snapshot)
        for field in ("power.battery.voltage_now=3800000", "thermal.thermal_zone0.temp=42000",
                      "cooling.cooling_device0.cur_state=1", "gpu.13040000.gpu.cur_freq=416000000",
                      "backlight.z1.brightness=102", "hwc.frames=50", "hwc.copy_bytes=123",
                      "hwc.version=r7.candidate-1"):
            self.assertIn(field, result.stdout)
        for private in ("SECRET", "PrivateWindow", "my.private.app", "boot-a", "8888", "PrivateMetric"):
            self.assertNotIn(private, result.stdout)
        self.assertFalse(self.state.exists())
        self.assertEqual(before, {p: p.read_bytes() for tree in (self.sys, self.proc)
                                 for p in tree.rglob("*") if p.is_file()})

    def test_snapshot_explicit_missing_or_ambiguous_hwc(self):
        binary = self.base / "bin"
        self.env["PATH"] = str(binary) + ":/usr/bin:/bin"
        for payload in ("z1hwc2_metrics unavailable=present_in_progress",
                        "z1hwc2_metrics frames=1\nz1hwc2_metrics frames=2",
                        "private unrelated output"):
            self.put(binary / "dumpsys", "#!/bin/sh\ncat <<'EOF'\n" + payload + "\nEOF")
            (binary / "dumpsys").chmod(0o755)
            output = self.shell(self.snapshot).stdout
            self.assertIn("hwc.unavailable=1", output)
            self.assertNotIn("hwc.frames=", output)

    def hwc_dump(self, payload):
        binary = self.base / "bin"
        self.put(binary / "dumpsys", "#!/bin/sh\ncat <<'EOF'\n" + payload + "\nEOF")
        (binary / "dumpsys").chmod(0o755)
        self.env["PATH"] = str(binary) + ":/usr/bin:/bin"
        return binary

    def hwc_lines(self, output):
        return [line for line in output.splitlines()
                if line.startswith("Z1_SNAPSHOT hwc.")]

    def test_snapshot_preserves_u64_counters_as_exact_strings(self):
        self.hwc_dump(
            "  z1hwc2_metrics\tversion=r7.candidate-1+test opened_ms=4294967296 "
            "frames=18446744073709551615 copy_bytes=9223372036854775808 "
            "copy_cpu_ns=00000000004294967296 commit_wall_ns=18446744073709551614")
        self.assertEqual(set(self.hwc_lines(self.shell(self.snapshot).stdout)), {
            "Z1_SNAPSHOT hwc.version=r7.candidate-1+test",
            "Z1_SNAPSHOT hwc.opened_ms=4294967296",
            "Z1_SNAPSHOT hwc.frames=18446744073709551615",
            "Z1_SNAPSHOT hwc.copy_bytes=9223372036854775808",
            "Z1_SNAPSHOT hwc.copy_cpu_ns=00000000004294967296",
            "Z1_SNAPSHOT hwc.commit_wall_ns=18446744073709551614",
        })

    def test_snapshot_rejects_malformed_values_and_unknown_fields(self):
        self.hwc_dump(
            "PrivateWindow SECRET\n"
            "z1hwc2_metrics frames=42 version=private/version opened_ms=-1 "
            "present_calls=+4 present_ok=1.0 present_busy=0x10 present_error=1e9 "
            "present_skipped= commit_calls=5=SECRET copy_bytes=123/SECRET "
            "copy_wall_ns=123SECRET copy_cpu_ns=5\tkms_waits=43 "
            "unknown=123 account=SECRET\n"
            "device_id=SECRET")
        result = self.shell(self.snapshot)
        self.assertEqual(set(self.hwc_lines(result.stdout)), {
            "Z1_SNAPSHOT hwc.frames=42",
            "Z1_SNAPSHOT hwc.copy_cpu_ns=5",
            "Z1_SNAPSHOT hwc.kms_waits=43",
        })
        self.assertNotIn("SECRET", result.stdout + result.stderr)

    def test_snapshot_requires_a_valid_counter(self):
        for fields in ("", "version=r7", "frames=", "frames=1=SECRET",
                       "frames=-1 copy_bytes=NaN", "account=123 version=bad/version"):
            with self.subTest(fields=fields):
                self.hwc_dump("z1hwc2_metrics " + fields)
                result = self.shell(self.snapshot)
                self.assertEqual(self.hwc_lines(result.stdout),
                                 ["Z1_SNAPSHOT hwc.unavailable=1"])
                self.assertNotIn("SECRET", result.stdout + result.stderr)

    def test_snapshot_rejects_all_fields_when_metrics_lines_are_multiple(self):
        for payload in (
                "z1hwc2_metrics frames=123 version=r7\n  z1hwc2_metrics frames=456",
                "\tz1hwc2_metrics unavailable=busy\nz1hwc2_metrics frames=123",
                "z1hwc2_metrics frames=123\nz1hwc2_metrics",
        ):
            with self.subTest(payload=payload):
                self.hwc_dump(payload)
                self.assertEqual(self.hwc_lines(self.shell(self.snapshot).stdout),
                                 ["Z1_SNAPSHOT hwc.unavailable=1"])

    def test_snapshot_ignores_metrics_lookalikes_and_wildcards(self):
        self.hwc_dump(
            "PrivateWindow z1hwc2_metrics frames=123\n"
            "z1hwc2_metrics_suffix frames=456\n"
            "z1hwc2_metrics=frames=789")
        self.assertEqual(self.hwc_lines(self.shell(self.snapshot).stdout),
                         ["Z1_SNAPSHOT hwc.unavailable=1"])
        # A token must not become valid by expanding to a matching filename.
        (self.base / "version=SECRET").touch()
        self.hwc_dump("z1hwc2_metrics frames=1 version=* account=SECRET")
        runner = self.base / "snapshot-in-fixture.sh"
        self.put(runner, '#!/bin/sh\ncd "$Z1_PROC_ROOT/.." || exit 1\nexec sh ./snapshot.sh')
        self.assertEqual(self.hwc_lines(self.shell(runner).stdout),
                         ["Z1_SNAPSHOT hwc.frames=1"])

    def test_snapshot_hwc_never_calls_complex_awk(self):
        binary = self.hwc_dump("z1hwc2_metrics frames=18446744073709551615")
        real_awk = shutil.which("awk")
        self.assertIsNotNone(real_awk)
        self.put(binary / "awk", "#!/bin/sh\n"
                 "case $1 in\n"
                 "  *z1hwc2*|*split*|*fields*) echo COMPLEX_AWK_FORBIDDEN >&2; exit 139 ;;\n"
                 "esac\nexec " + real_awk + ' "$@"')
        (binary / "awk").chmod(0o755)
        # Demonstrate that the guard would reject the old HWC parser.
        rejected = subprocess.run([str(binary / "awk"),
                                   'BEGIN { fields["frames"]=1 }'],
                                  capture_output=True, text=True)
        self.assertEqual(rejected.returncode, 139)
        self.put(self.proc / "uptime", "123.45 12.34")
        self.put(self.proc / "loadavg", "0.10 0.20 0.30 1/55 8888")
        self.put(self.proc / "meminfo", "MemTotal: 1000 kB")
        self.put(self.proc / "stat", "cpu  1 2 3 4\ncpu0 1 2 3 4")
        self.put(self.proc / "diskstats", "179 0 mmcblk0 1 2 3 4")
        result = self.shell(self.snapshot)
        for field in ("uptime_s=123.45", "load1=0.10", "mem_MemTotal: 1000 kB",
                      "cpu_ticks cpu0 1 2 3 4", "emmc_stats 179 0 mmcblk0 1 2 3 4",
                      "hwc.frames=18446744073709551615"):
            self.assertIn(field, result.stdout)
        self.assertNotIn("COMPLEX_AWK_FORBIDDEN", result.stdout + result.stderr)

    def test_snapshot_without_timeout_does_not_dump_surfaceflinger(self):
        binary = self.hwc_dump("z1hwc2_metrics frames=123")
        for command in ("sh", "cat", "grep"):
            (binary / command).symlink_to(shutil.which(command))
        self.env["PATH"] = str(binary)
        self.assertEqual(self.hwc_lines(self.shell(self.snapshot).stdout),
                         ["Z1_SNAPSHOT hwc.unavailable=1"])

    def test_snapshot_bounds_surfaceflinger_dump(self):
        binary = self.hwc_dump("")
        self.put(binary / "dumpsys", "#!/bin/sh\n"
                 'test "$*" = "-t 6 SurfaceFlinger" || exit 99\n'
                 "printf 'PrivateWindow SECRET\\n'\nexec sleep 30")
        (binary / "dumpsys").chmod(0o755)
        started = time.monotonic()
        result = self.shell(self.snapshot)
        self.assertGreaterEqual(time.monotonic() - started, 7)
        self.assertEqual(self.hwc_lines(result.stdout),
                         ["Z1_SNAPSHOT hwc.unavailable=1"])
        self.assertIn("Z1_SNAPSHOT end=1", result.stdout)
        self.assertNotIn("SECRET", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
