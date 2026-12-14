"""Create a local Z1 Android 9 preinstall from an exact supplied APK and base."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

SYSTEM = '0438d8229fbe4959482d5d27570106934d9ea03a2f70a2d090f9576feb56bca8'
APK = '8d29b4dd9526b66d400598c112cb9a60c595f59c26fef2e8b401cf7414c5c090'
APP = '/app/SogouWear'
RC = '/etc/init/z1_speedup.rc'
SCRIPT = '/bin/z1_ime_default.sh'


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def build(base, apk, dest):
    check(digest(base) == SYSTEM and digest(apk) == APK, 'unrecognized input')
    dest.mkdir(exist_ok=False)
    image = (dest/'system.img').resolve()
    shutil.copyfile(base, image)
    image.chmod(0o600)

    def debug(command, work, write=False):
        out = subprocess.run(['debugfs'] + (['-w'] if write else []) +
                             ['-R', command, image], cwd=work, capture_output=True, check=True)
        check(not out.stderr.splitlines()[1:], (command, out.stderr))
        return out.stdout

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        script = Path(__file__).with_name('z1_ime_default.sh').read_bytes()
        subprocess.run(['sh', '-n'], input=script, check=True)
        rc = debug('cat '+RC, tmp).decode()
        # Obsolete post-boot debug dumps and redundant starts (the companion
        # boot stops statsd and incidentd two seconds later). Keep touch and ART.
        for service in ('z1_accept', 'z1_sf_dump', 'statsd', 'incidentd'):
            line = f'    start {service}\n'
            check(rc.count(line) == 1, service)
            rc = rc.replace(line, '')
        rc += '''
on property:sys.boot_completed=1
    start z1_ime_default

service z1_ime_default /system/bin/sh /system/bin/z1_ime_default.sh
    disabled
    oneshot
    user shell
    group shell
    seclabel u:r:shell:s0
'''
        files = {APP+'/SogouIME.apk': apk.read_bytes(), SCRIPT: script, RC: rc.encode()}
        with zipfile.ZipFile(apk) as z:
            check(not z.testzip(), 'corrupt APK')
            for member in z.namelist():
                if re.fullmatch(r'lib/armeabi-v7a/lib\w+\.so', member):
                    files[APP+'/lib/arm/'+Path(member).name] = z.read(member)
        check(len(files) == 7, 'unexpected native libraries')
        (tmp/'label').write_bytes(b'u:object_r:system_file:s0\0')
        for path in [APP, APP+'/lib', APP+'/lib/arm', *files]:
            directory = path not in files
            mode = '0755' if directory or path == SCRIPT else '0644'
            if directory:
                debug('mkdir '+path, tmp, True)
            else:
                if path == RC:
                    debug('rm '+path, tmp, True)
                (tmp/'payload').write_bytes(files[path])
                debug('write payload '+path, tmp, True)
            kind = '04' if directory else '010'
            debug(f'set_inode_field {path} mode {kind}{mode}', tmp, True)
            debug(f'ea_set -f label {path} security.selinux', tmp, True)
            stat = debug('stat '+path, tmp).decode()
            check('Type: '+('directory' if directory else 'regular') in stat
                  and 'Mode:  '+mode in stat and re.search(r'User:\s+0\s+Group:\s+0', stat)
                  and 'u:object_r:system_file:s0' in stat, stat)
            if not directory:
                check(debug('cat '+path, tmp) == files[path], path)
    check(image.stat().st_size == base.stat().st_size, 'image size changed')
    subprocess.run(['e2fsck', '-fn', image], check=True)
    info = subprocess.check_output(['dumpe2fs', '-h', image], text=True)
    free = int(re.search(r'Free blocks:\s+(\d+)', info)[1])
    size = int(re.search(r'Block size:\s+(\d+)', info)[1])
    sha = digest(image)
    (dest/'SHA256SUMS').write_text(f'{sha}  system.img\n')
    print(image, sha, free, 'free blocks', round(free*size/1048576, 2), 'MiB free')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('base', 'apk', 'dest'):
        parser.add_argument(key, type=Path)
    build(**vars(parser.parse_args()))
