"""Drive the packaged Android power loop on simulated sysfs, without host writes."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

from test_z1_reset_trials import GUEST, ROOT
from z1_reset_trials import contents, cpio, split_boot

DEST = Path(os.environ.get("Z1_DESKTOP", ROOT / "out/z1_desktop_20261213_174347"))
CPU = "sys/devices/system/cpu/cpufreq/policy0/scaling_max_freq"
GPU = "sys/class/devfreq/13010000.gpu/polling_interval"
BAT = "sys/class/power_supply/battery"
USB = "sys/class/power_supply/usb"
STUB = r"""
log() { :; }
cat() { IFS= read -r line < "$1" || return 1; printf '%s\n' "$line"; }
getprop() {
    case "$1" in
        sys.boot_completed) [ "$phase" = desktop ] && echo 1 ;;
        service.bootanim.exit) [ "$phase" = transition ] && echo 1 ;;
    esac
}
setprop() { echo "$tick $*"; }
sleep() {
    echo "$tick $(cat "$cpu") $(cat "$gpu") $_source $1"
    advance
}
"""


class Desktop(unittest.TestCase):
    def run_loop(self, seq, gates=None, gpu_failure=False, samples=None):
        files = contents(*cpio(split_boot((DEST / getattr(self, 'image', 'boot_desktop.img')).read_bytes())[-1]))
        stage = files["z1stage_boot.sh"]
        self.assertIn(b'CPU_CAP_KHZ=806000', stage)
        script = files["z1_pm_guard.sh"].decode()
        body = (script[script.index("checked_write()"):script.index('if [ "$1" = --settings ]')]
                + script[script.index("set_gpu_poll()"):])
        body = body.replace("/sys/", "./sys/").replace("/proc/", "./proc/").replace("/system/bin/", "")
        gate = "sys/class/leds/lcd-backlight/display_blank"
        setup = [f"cpu={CPU}", f"gpu={GPU}", "tick=0", "advance() {",
                 "tick=$((tick+1))", "case $tick in"]
        for tick, (phase, source, voltage) in enumerate(seq, 1):
            charging = int(source == 'charging')
            online = int(source != "battery")
            diag = (f"mode=protect calibrated=1 online={online} charging={charging} pending=0 "
                    f"faults=0x0 error=0 last_policy={source} target_mv=4050 cv_code=24 valid=1 batsns_mv=3950")
            if samples:
                fields, temp = samples[tick-1]
                diag += ' ' + fields
                display_temp = f"echo {temp} > {USB}/temp"
            if source == 'fault':
                diag = diag.replace('faults=0x0', 'faults=0x8')
            health = 'Over current' if source == 'overcurrent' else 'Good'
            display = ":" if gates is None else f"echo {gates[tick-1]} > {gate}"
            setup += [f"{tick}) phase={phase}", display_temp if samples else ":", display, f"echo '{health}' > {USB}/health", f"echo {online} > {USB}/online",
                      f"echo '{diag}' > {USB}/charge_diag", f"echo {voltage} > {BAT}/voltage_now", ";;"]
        setup += ["*) exit 0 ;;", "esac", "}", "advance"]
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/gate).parent.mkdir(parents=True)
            for path, val in {CPU: 806000, GPU: 25, f"{USB}/health": "Good", f"{USB}/status": "Charging",
                              f"{USB}/charge_mode": "protect", f"{BAT}/present": 1, "proc/cmdline": ""}.items():
                p = Path(tmp) / path
                p.parent.mkdir(exist_ok=True, parents=True)
                p.write_text(str(val) + "\n")
            if gpu_failure:
                cpu1 = Path(tmp)/'sys/devices/system/cpu/cpu1/online'
                cpu1.parent.mkdir(parents=True)
                cpu1.write_text("0\n")
                body = body.replace('run_load_guard() {', """
set_gpu_poll() {
    echo "$tick" >> attempts
    if [ "$tick" -lt 5 ]; then return 1; fi
    checked_write "$gpu" "$1"
}
run_load_guard() {""").replace('_scm_want=$1', 'echo "$1" >> caps; _scm_want=$1')
            cmd = ["unshare", "-Urpf", "--mount-proc", "qemu-arm", "-L", GUEST, GUEST / "system/bin/sh"]
            subprocess.run(cmd + ["-n", DEST.resolve() / 'z1_pm_guard.sh'], check=True, timeout=15)
            result = subprocess.run(cmd + ["-c", STUB + "\n".join(setup) + "\n" + body],
                                    cwd=tmp, env={"PATH": "/usr/bin:/bin", "TMPDIR": tmp},
                                    timeout=20, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            if gpu_failure:
                self.cpu1 = cpu1.read_text().strip()
                self.attempts = (Path(tmp)/'attempts').read_text().split()
                self.caps = (Path(tmp)/'caps').read_text().split()
            states = [line.split() for line in result.stdout.splitlines() if 'sys.powerctl' not in line]
            self.assertEqual(len(states), len(seq), result.stdout)
            self.assertEqual([int(row[-1]) for row in states], [2 if x[0] == 'desktop' else 1 for x in seq])
            self.shutdown = [int(x.split()[0]) for x in result.stdout.splitlines() if 'shutdown,battery' in x]
            return [(int(x[1]), int(x[2])) for x in states]

    def test_transition_pause_and_unplug(self):
        seq = [('boot', 'charging', 3980000)] * 3 + [('transition', 'charging', 3980000)]
        seq += [('desktop', 'charging', 3980000)] * 4
        seq += [('desktop', 'hot', 3800000), ('desktop', 'relax', 3980000),
                ('desktop', 'battery', 3900000), ('desktop', 'battery', 3900000),
                ('desktop', 'battery', 3900000), ('desktop', 'battery', 3690000)]
        self.assertEqual(self.run_loop(seq), [(806000, 25)] * 3 + [(1001000, 15)] * 4 +
                         [(1300000, 15)] + [(806000, 15)] * 4 + [(1001000, 15), (806000, 15)])
        self.assertEqual(self.shutdown, [])

    def test_sag_and_shutdown(self):
        seq = [('desktop', 'charging', 3260000), ('desktop', 'hot', 3600000),
               ('desktop', 'battery', 3340000), ('desktop', 'battery', 3340000)]
        self.assertEqual(self.run_loop(seq), [(598000, 50)] * 4)
        self.assertEqual(self.shutdown, [4])

    def test_bad_sample_and_boot_completed_fallback(self):
        seq = [('boot', 'battery', 3900000)] * 3 + [('desktop', 'battery', 3900000),
                                                   ('desktop', 'battery', 'bad')]
        self.assertEqual(self.run_loop(seq), [(806000, 25)] * 3 + [(1001000, 15), (806000, 15)])
        self.assertEqual(self.shutdown, [])


if __name__ == "__main__":
    unittest.main()
