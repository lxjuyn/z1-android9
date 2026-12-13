"""Check the packed Z1 image and test its policies using synthetic inputs only."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest
import zipfile

from test_z1_reset_trials import ROOT
from z1_art_data import HERE, contents, cpio, split_boot

DEST = os.getenv('Z1_ART_DATA')
GUEST = Path(os.getenv('Z1_ARM_GUEST', ROOT/'out/z1_firstboot_20261213_182725/guest'))


@unittest.skipUnless(DEST, 'set Z1_ART_DATA to z1_art_data.py output directory')
class Combined(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = Path(DEST).resolve()
        cls.files = contents(*cpio(split_boot((cls.out/'boot.img').read_bytes())[-1]))

    def run_arm(self, *args, **opts):
        return subprocess.run(['unshare','-Urpf','--mount-proc','qemu-arm','-L',GUEST,
                               *args], timeout=12, capture_output=True, text=True, **opts)

    def test_movies(self):
        with tempfile.TemporaryDirectory() as tmp:
            for opt in [False, True]:
                name = 'z1opt' if opt else 'z1cover'
                path = Path(tmp)/name
                path.write_bytes(self.files[name])
                path.chmod(0o700)
                src = Path(tmp)/'input'
                base = (self.out/'bootanimation.zip').read_bytes()
                src.write_bytes(((self.out/'bootanimation-optimizing.zip').read_bytes()
                                 if opt else b'') + base)
                dst = Path(tmp)/(name+'.zip')
                p = self.run_arm(path,src,dst)
                self.assertEqual(p.returncode,0,p.stderr)
                with zipfile.ZipFile(dst) as z:
                    self.assertIsNone(z.testzip())
                    desc = z.read('desc.txt').decode().splitlines()
                    fps = int(desc[0].split()[2])
                    tail = 'tail' if opt else 'part5'
                    self.assertIn('c 10 0 '+tail, desc)
                    frames = [n for n in z.namelist() if n.startswith(tail+'/') and n.endswith('.png')]
                    self.assertEqual(len(frames)*10, fps*20)
                    if opt:
                        self.assertEqual(desc[1:3], ['p 1 0 part0','p 0 0 part1'])
                        self.assertEqual(len(z.read('tail/trim.txt').splitlines()),len(frames))

    def simulate(self, ticks, running='running'):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for label in ('opt','normal'):
                (d/f'z1{label}.zip').write_text('mock')
            (d/'z1cover.zip').symlink_to(d/'z1normal.zip')
            script = self.files['z1_art_select.sh'].decode().replace('/system/bin','/bin')
            script = script.replace('/dev/',tmp+'/')
            stubs = '''
tick=0
getprop() {
    case "$1" in
        init.svc.bootanim) echo "$running" ;;
        service.bootanim.exit) [ "$tick" -ge 7 ] && echo 1 ;;
    esac
}
pidof() { case " $ticks " in *" $tick "*) echo 42 ;; esac; }
sleep() { tick=$((tick+1)); }
setprop() { echo "$tick $*"; }
'''
            p = self.run_arm(GUEST/'system/bin/sh','-c',stubs+script,
                             env=dict(os.environ,ticks=ticks,running=running))
            self.assertEqual(p.returncode,0,p.stderr)
            return p.stdout.splitlines(), os.readlink(d/'z1cover.zip').split('/')[-1]

    def test_no_art(self):
        self.assertEqual(self.simulate(''),([], 'z1normal.zip'))

    def test_repeated_art_and_exit(self):
        self.assertEqual(self.simulate('1 2 5 6'),(['1 ctl.restart bootanim',
            '3 ctl.restart bootanim','5 ctl.restart bootanim'], 'z1opt.zip'))
        self.assertEqual(self.simulate('2 3','stopped'),([], 'z1normal.zip'))

    def test_storage(self):
        rc = self.files['init.z1.rc'].decode()
        self.assertIn('mount_all /fstab.z1.start\n',rc)
        self.assertNotIn(b'mmcblk0p6',self.files['fstab.z1.start'])
        self.assertIn('sys.boot_completed=1\n    write /dev/kmsg "[z1cover] animation stopped"',rc)
        stage = self.files['z1stage_boot.sh'].decode()
        code = stage[stage.index('mount_is_writable()'):stage.index('fs_needs_repair()')]
        code += stage[stage.index('prepare_data()'):stage.index('prepare_fs()')]
        code = code.replace('/z1data','checker')
        stubs = '''
MOUNT=mount_mock
mount_record() { echo "$state"; }
device_unmounted() { [ "$busy" = no ]; }
checker() { echo checked; return "$result"; }
mount_mock() { echo mounted; state="/dev/block/mmcblk0p6 $mode"; }
set_prop() { :; }
log() { :; }
'''
        for state,busy,result,mode,rc,actions in [
            ('absent','no',0,'rw',0,['checked','mounted']),
            ('absent','no',0,'ro',1,['checked','mounted']),
            ('absent','no',2,'rw',2,['checked']),
            ('absent','no',8,'rw',1,['checked']),
            ('absent','yes',0,'rw',1,[]),
            ('/dev/other rw','no',0,'rw',1,[])]:
            p = self.run_arm(GUEST/'system/bin/sh','-c',stubs+code+'\nprepare_data',
                             env=dict(os.environ,state=state,busy=busy,result=str(result),mode=mode))
            self.assertEqual((p.returncode,p.stdout.splitlines()),(rc,actions),p.stderr)

    def test_superblock(self):
        code = '''
#define main z1main
#include "z1_data_check.c"
#undef main
#include <assert.h>
int main(void) {
    unsigned char sb[1024] = {0};
    uint64_t bytes = 33554432;
    assert(inspect(sb,bytes)==BLOCK);
    sb[56]=0x53; sb[57]=0xef; sb[58]=1; sb[96]=0x42; sb[24]=2; sb[5]=32;
    assert(inspect(sb,bytes)==0);
    assert(inspect(sb,bytes-1)==BLOCK);
    sb[96]=0x46;
    assert(inspect(sb,bytes)==REPAIR);
    sb[96]=0x42; sb[58]=2;
    assert(inspect(sb,bytes)==REPAIR);
    sb[58]=0;
    assert(inspect(sb,bytes)==REPAIR);
    sb[58]=1; sb[96]=0x4a;
    assert(inspect(sb,bytes)==BLOCK);
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'check'
            subprocess.run(['cc','-Wall','-Werror','-I',HERE,'-I',self.out,'-x','c','-','-o',exe],
                           text=True,input=code,check=True)
            subprocess.run([exe],check=True)
