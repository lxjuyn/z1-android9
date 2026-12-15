"""Pack Z1 Pie precompiled artifacts into a new ext4 system image."""
from pathlib import Path
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile

BASE = '538888cf14e7e8c60c7ab896ce43bf8737ed3540a1b831e8860dc67fd4ee6e92'
BOOT = '6ca428ba3d1ccd70bcdb2768c26bd9028475a94c1bf26b0a6ec44c7218dde57a'


def digest(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src, 'sha256').hexdigest()


def pack(base, boot, root, output, network):
    if digest(base) != BASE or digest(boot) != BOOT:
        raise ValueError('Wrong system or boot base')
    output.mkdir(parents=True, exist_ok=False)
    image = output.resolve() / 'system.img'
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        (tmp/'label').write_bytes(b'u:object_r:system_file:s0\0')
        shutil.copyfile(base, image)
        image.chmod(0o600)

        def debug(command, write=False):
            args = ['debugfs'] + (['-w'] if write else [])
            result = subprocess.run(args + ['-R', command, image], cwd=tmp,
                                    check=True, capture_output=True)
            if result.stderr.splitlines()[1:]:
                raise RuntimeError((command, result.stderr))
            return result.stdout

        def install(path, folder=False, replace=False):
            source = root / path.lstrip('/')
            if folder:
                debug('mkdir '+path, True)
            else:
                if replace:
                    debug('rm '+path, True)
                shutil.copyfile(source, tmp/'payload')
                debug('write payload '+path, True)
            mode, kind = ('040755', 'directory') if folder else ('0100644', 'regular')
            for field, value in [('mode', mode), ('uid', '0'), ('gid', '0')]:
                debug(f'set_inode_field {path} {field} {value}', True)
            debug(f'ea_set -f label {path} security.selinux', True)
            stat = debug('stat '+path).decode()
            if not (f'Type: {kind}' in stat and 'Mode:  '+mode[-4:] in stat
                    and re.search(r'User:\s+0\s+Group:\s+0', stat)
                    and r'u:object_r:system_file:s0\000' in stat):
                raise ValueError(stat)
            if not folder and debug('cat '+path) != source.read_bytes():
                raise ValueError(path)

        for app in ('SystemUI', 'Trebuchet', 'Settings'):
            parent = '/priv-app/'+app
            apk = f'{parent}/{app}.apk'
            if debug('cat '+apk) != (root/apk[1:]).read_bytes():
                raise ValueError(apk)
            install(parent+'/oat', True)
            install(parent+'/oat/arm', True)
            for ext in ('odex', 'vdex'):
                install(f'{parent}/oat/arm/{app}.{ext}')
        if network:
            for suffix in ('services.jar', 'services.jar.prof', 'oat/arm/services.art',
                           'oat/arm/services.odex', 'oat/arm/services.vdex'):
                install('/framework/'+suffix, replace=True)
        subprocess.run(['e2fsck', '-fn', image], check=True)
        (output/'SHA256SUMS').write_text(digest(image)+'  system.img\n')
        (output/'BOOT_SHA256').write_text(BOOT+'\n')


if __name__ == '__main__':
    if len(sys.argv) != 6 or sys.argv[-1] not in ('apps', 'network'):
        sys.exit('pack.py BASE BOOT EXTRACTED_SYSTEM NEW_DIRECTORY apps|network')
    pack(*map(Path, sys.argv[1:5]), sys.argv[5] == 'network')
