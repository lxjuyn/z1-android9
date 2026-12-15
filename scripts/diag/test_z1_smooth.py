"""Exercise both power policy and ART animation in the actual ARM mksh."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import test_z1_desktop as desk
import test_z1_idle as idle
from z1_smooth_build import contents, cpio, split_boot


@unittest.skipUnless(os.getenv("Z1_DESKTOP"), "select the sf or control directory")
class Smooth(unittest.TestCase):
    image = 'boot.img'
    run_loop = desk.Desktop.run_loop
    test_sag = desk.Desktop.test_sag_and_shutdown
    test_bad_sample = desk.Desktop.test_bad_sample_and_boot_completed_fallback
    test_blank = idle.Idle.test_blank_wake
    test_gpu_failure = idle.Idle.test_gpu_failure_does_not_block_cpu

    def test_limit(self):
        seq = [('boot', 'charging', 3980000)] * 3 + [('transition', 'charging', 3980000)]
        seq += [('desktop', 'charging', 3980000)] * 12
        seq += [('desktop', 'hot', 3800000), ('desktop', 'relax', 3980000)]
        self.assertEqual(self.run_loop(seq), [(806000,25)]*3 + [(1001000,15)]*13 + [(806000,15)]*2)

    def test_fault(self):
        for source in ('fault','overcurrent'):
            seq = [('desktop', 'charging', 3970000)]*5
            seq += [('desktop',source,3828000), ('desktop','charging','bad'),
                    ('desktop','charging',3980000)] + [('desktop','battery',3920000)]*3
            self.assertEqual(self.run_loop(seq)[5:], [(598000,50)]*3 + [(806000,15)]*2 + [(1001000,15)])
            self.assertEqual(self.shutdown, [])

    def test_movies(self):
        f = contents(*cpio(split_boot((desk.DEST/self.image).read_bytes())[-1]))
        if 'z1artwatch' in f:
            self.assertIn(b'exec /z1artwatch', f['z1_art_select.sh'])
            from test_z1_art_watch import run_movie_test
            run_movie_test()
            return
        with tempfile.TemporaryDirectory() as tmp:
            code = f['z1_art_select.sh'].decode().replace('/system/bin','/bin').replace('/dev/',tmp+'/')
            for mode in ('normal','opt'):
                (Path(tmp)/('z1'+mode+'.zip')).write_text('mock')
            stub = """
tick=0
getprop() {
    case "$1" in
        init.svc.bootanim) echo running ;;
        service.bootanim.exit) [ "$tick" -ge 26 ] && echo 1 ;;
    esac
}
pidof() { case " $ticks " in *" $tick "*) echo 42 ;; esac; }
sleep() { tick=$((tick+1)); }
setprop() { echo "$tick $*"; }
"""
            for ticks,expected in [('1 2 3 10 11 12 13 14 15 16 17',[]),
                    (' '.join(str(i) for i in range(26) if i!=10),
                     ['8 ctl.restart bootanim','10 ctl.restart bootanim'])]:
                result = subprocess.run(['unshare','-Urpf','--mount-proc','qemu-arm','-L',desk.GUEST,
                          desk.GUEST/'system/bin/sh','-c',stub+code], capture_output=True, text=True,
                          env=dict(os.environ,ticks=ticks),check=True,timeout=10)
                self.assertEqual(result.stdout.splitlines(), expected)
