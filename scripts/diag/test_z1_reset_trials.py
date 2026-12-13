"""Exercise the actual packed stage in a fake sysfs on both invocations."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

from z1_reset_trials import BT, contents, cpio, split_boot

ROOT = Path(__file__).resolve().parents[3]
TRIALS = Path(os.getenv("Z1_TRIALS", ROOT / "out/z1_reset_trials_20261213_174005"))
GUEST = ROOT / "out/z1_recovery_20261112_233945/android_shell_check/root"
STUBS = r"""
log() { printf '%s\n' "$*"; }
set_prop() { printf '%s\n' "$*"; }
cat() { IFS= read -r line < "$1" || return 1; printf '%s\n' "$line"; }
grep() {
    IFS= read -r freqs < "$3" || return 2
    for freq in $freqs; do [ "$freq" = "$2" ] && return 0; done
    return 1
}
RM=:
"""


def payload(name):
    return contents(*cpio(split_boot((TRIALS / name).read_bytes())[-1]))


class Trials(unittest.TestCase):
    def test_boot_limits(self):
        stage = payload("boot_cpu806.img")["z1stage_boot.sh"].decode()
        functions = stage[stage.index("CPU_CAP_KHZ="):stage.index("gpu_pm_policy()")]
        late = stage[stage.index("# --- 2c. CPU"):stage.index("gpu_pm_policy || :", stage.index("# --- 2c. CPU"))]
        for voltage, previous, expected in (
                ("4134000", 1300000, 806000), ("3900000", 1001000, 806000),
                ("3650000", 1001000, 806000), ("3549000", 1001000, 598000),
                (None, 1300000, 806000), ("bad", 1300000, 806000),
                ("4134000", 598000, 598000)):
            with self.subTest(voltage=voltage, previous=previous), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                cpu = root / "devices/system/cpu/cpu0/cpufreq"
                cpu.mkdir(parents=True)
                for key, val in {"scaling_available_frequencies": "598000 806000 1001000 1300000",
                                 "scaling_max_freq": previous, "scaling_min_freq": 598000,
                                 "scaling_available_governors": "ondemand schedutil",
                                 "scaling_governor": "ondemand", "scaling_driver": "mock",
                                 "scaling_cur_freq": expected}.items():
                    (cpu / key).write_text(f"{val}\n")
                if voltage is not None:
                    v = root / "class/power_supply/battery/voltage_now"
                    v.parent.mkdir(parents=True)
                    v.write_text(voltage + "\n")
                for test, marker in (("early_cpu_cap", "cpu_early"), (late, "cpufreq")):
                    code = (STUBS + f"STAGE={tmp}\n" + functions + "\n" + test).replace("/sys/", tmp + "/")
                    self.assertNotIn("/sys/", code)
                    result = subprocess.run(
                        ["unshare", "-Urpf", "--mount-proc", "qemu-arm", "-L", GUEST,
                         GUEST / "system/bin/sh", "-c", code],
                        text=True, capture_output=True, timeout=15, env=dict(os.environ, TMPDIR=tmp))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn(f"z1stage.{marker} ready", result.stdout)
                    self.assertEqual((cpu / "scaling_max_freq").read_text(), f"{expected}\n")

    def test_bt_deadline(self):
        files = payload("boot_bt_late.img")
        rc = files["init.rc"].decode()
        self.assertIn(f"stop {BT}\n    start z1_bt_deadline\n    class_start hal", rc)
        self.assertIn("sleep 110 && setprop sys.z1.bt_release 1", rc)
        self.assertIn("on property:sys.boot_completed=1\n    setprop sys.z1.bt_release 1", rc)
        self.assertIn(f"start {BT}\n", rc)
        self.assertIn(b"CPU_CAP_KHZ=1001000", files["z1stage_boot.sh"])


if __name__ == "__main__":
    unittest.main()
