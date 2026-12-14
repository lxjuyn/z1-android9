"""Exercise the boot-time owner selection in the Android ARM shell."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_z1_reset_trials import GUEST

CODE = Path(__file__).with_name('z1_ime_default.sh').read_text()
TARGET = 'com.sogou.ime.wear/com.sohu.inputmethod.sogou.ime.SogouIMS'
STUB = r'''
am() { echo "$owner"; }
settings() { echo "$selected"; }
ime() {
    case "$1" in
        list)
            if [ "$2" = -a ]; then
                [ "$found" = yes ] && echo "$target"
            elif [ "$enabled" = yes ]; then
                echo "$target"
            fi ;;
        enable) echo enable >> writes; enabled=yes ;;
        set) echo set >> writes; [ "$works" = yes ] && selected=$2 ;;
    esac
    return 0
}
log() { :; }
sleep() { :; }
'''


class InputMethod(unittest.TestCase):
    def exercise(self, expect, selected='null', owner='0', found='yes', works='yes',
                 enabled='no', previous=False):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp)/'.z1_ime_wear_v2'
            if previous:
                marker.mkdir()
            cmd = ['unshare', '-Urpf', '--mount-proc', 'qemu-arm', '-L', GUEST,
                   GUEST/'system/bin/sh', '-c', STUB + CODE.replace('/data/local/tmp/', './')]
            result = subprocess.run(cmd, cwd=tmp, timeout=10, capture_output=True,
                                    env=dict(PATH='/usr/bin:/bin', TMPDIR=tmp,
                                             selected=selected, owner=owner, found=found,
                                             works=works, enabled=enabled))
            self.assertEqual(result.returncode, expect, result.stderr)
            self.assertEqual(marker.exists(), expect == 0)
            p = Path(tmp)/'writes'
            return p.read_text().splitlines() if p.exists() else []

    def test_first_boot(self):
        self.assertEqual(self.exercise(0), ['enable', 'set'])
        self.assertEqual(self.exercise(0, selected=TARGET, enabled='yes'), [])

    def test_upgrade(self):
        self.assertEqual(self.exercise(0, selected='com.sohu.inputmethod.sogou/.SogouIME'),
                         ['enable', 'set'])

    def test_keep_choice(self):
        self.assertEqual(self.exercise(0, selected='other/.IME'), [])
        self.assertEqual(self.exercise(0, previous=True), [])

    def test_unavailable(self):
        self.assertEqual(self.exercise(1, found='no'), [])
        self.assertEqual(self.exercise(1, owner='10'), [])
        self.assertEqual(self.exercise(1, works='no'), ['enable', 'set']*4)
