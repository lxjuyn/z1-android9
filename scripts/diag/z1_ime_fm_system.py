"""Patch SogouWear IME (nop vendor setEnableOverScroll) and install FM assets into Z1 system.img."""
import base64
import hashlib
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import zipfile
import zlib

BASE_SYSTEM_SHA = '92a449254fa23513166f1e9d406f01b4fbd33e512b925a617d2080a577101941'
SOGOU_APK_SHA = '8d29b4dd9526b66d400598c112cb9a60c595f59c26fef2e8b401cf7414c5c090'
CALL_OFFSET = 811088
CALL_BYTES = bytes.fromhex('6e200815a100')
PATCH_BYTES = b'\x00' * 6


def sha256_file(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def check(cond, msg):
    if not cond:
        raise ValueError(msg)


def patch_dex(dex_bytes):
    dex = bytearray(dex_bytes)
    check(dex[CALL_OFFSET:CALL_OFFSET + 6] == CALL_BYTES,
          f'unexpected bytes at {CALL_OFFSET}: {dex[CALL_OFFSET:CALL_OFFSET + 6].hex()}')
    dex[CALL_OFFSET:CALL_OFFSET + 6] = PATCH_BYTES
    dex[12:32] = hashlib.sha1(dex[32:]).digest()
    dex[8:12] = struct.pack('<I', zlib.adler32(dex[12:]) & 0xffffffff)
    return bytes(dex)


def verify_dex(dex):
    check(dex[12:32] == hashlib.sha1(dex[32:]).digest(), 'DEX SHA-1 mismatch')
    check(struct.unpack_from('<I', dex, 8)[0] == (zlib.adler32(dex[12:]) & 0xffffffff),
          'DEX Adler-32 mismatch')
    check(dex[CALL_OFFSET:CALL_OFFSET + 6] == PATCH_BYTES, 'DEX patch missing')
    check(CALL_BYTES not in dex, 'remaining setEnableOverScroll call bytes')


def b64_sha256(data):
    return base64.b64encode(hashlib.sha256(data).digest()).decode('ascii')


def wrap_line(line):
    out = []
    while len(line.encode('utf-8')) > 70:
        cut = 70
        while len(line[:cut].encode('utf-8')) > 70:
            cut -= 1
        out.append(line[:cut])
        line = ' ' + line[cut:]
    out.append(line)
    return '\r\n'.join(out)


def sign_v1_apk(entries, out_path, work_dir):
    manifest_parts = ['Manifest-Version: 1.0\r\nCreated-By: Z1Local\r\n\r\n']
    sf_entries = []
    for name, data, compress_type in entries:
        digest = b64_sha256(data)
        sec = (wrap_line(f'Name: {name}') + '\r\n'
               f'SHA-256-Digest: {digest}\r\n\r\n')
        manifest_parts.append(sec)
        sf_entries.append((name, b64_sha256(sec.encode('utf-8'))))

    manifest_bytes = ''.join(manifest_parts).encode('utf-8')
    sf_parts = [
        'Signature-Version: 1.0\r\n'
        'Created-By: Z1Local\r\n'
        f'SHA-256-Digest-Manifest: {b64_sha256(manifest_bytes)}\r\n\r\n'
    ]
    for name, sec_digest in sf_entries:
        sf_parts.append(
            wrap_line(f'Name: {name}') + '\r\n'
            f'SHA-256-Digest: {sec_digest}\r\n\r\n'
        )
    sf_bytes = ''.join(sf_parts).encode('utf-8')

    key = work_dir / 'key.pem'
    cert = work_dir / 'cert.pem'
    sf_file = work_dir / 'CERT.SF'
    rsa_file = work_dir / 'CERT.RSA'
    sf_file.write_bytes(sf_bytes)
    subprocess.run([
        'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
        '-keyout', str(key), '-out', str(cert), '-days', '3650',
        '-subj', '/CN=Z1Local',
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run([
        'openssl', 'cms', '-sign', '-signer', str(cert), '-inkey', str(key),
        '-in', str(sf_file), '-out', str(rsa_file), '-outform', 'DER',
        '-binary', '-noattr', '-md', 'sha256',
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run([
        'openssl', 'cms', '-verify', '-inform', 'DER', '-in', str(rsa_file),
        '-content', str(sf_file), '-noverify', '-out', '/dev/null',
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rsa_bytes = rsa_file.read_bytes()

    with zipfile.ZipFile(out_path, 'w') as zout:
        for name, data, compress_type in entries:
            zi = zipfile.ZipInfo(name)
            zi.compress_type = compress_type
            zi.external_attr = 0o100644 << 16
            zout.writestr(zi, data)
        for name, data in (
            ('META-INF/MANIFEST.MF', manifest_bytes),
            ('META-INF/CERT.SF', sf_bytes),
            ('META-INF/CERT.RSA', rsa_bytes),
        ):
            zi = zipfile.ZipInfo(name)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o100644 << 16
            zout.writestr(zi, data)


def build_patched_sogou(src_apk, dst_apk, work_dir):
    check(sha256_file(src_apk) == SOGOU_APK_SHA, 'unexpected SogouWear APK SHA256')
    entries = []
    with zipfile.ZipFile(src_apk, 'r') as zin:
        for info in zin.infolist():
            if info.filename.startswith('META-INF/'):
                continue
            data = zin.read(info.filename)
            if info.filename == 'classes.dex':
                data = patch_dex(data)
                verify_dex(data)
            ctype = zipfile.ZIP_STORED if (
                info.filename == 'resources.arsc' or info.filename.endswith('.so')
            ) else info.compress_type
            entries.append((info.filename, data, ctype))
    sign_v1_apk(entries, dst_apk, work_dir)
    with zipfile.ZipFile(dst_apk, 'r') as zchk:
        check(not zchk.testzip(), 'patched APK zip CRC error')
        verify_dex(zchk.read('classes.dex'))
    print('PATCHED_APK_OK', dst_apk, dst_apk.stat().st_size, sha256_file(dst_apk))


def main():
    root = Path('.')
    base_sys = root / 'out/z1_supply_20261215_173541/pair2/system.img'
    src_apk = root / '搜狗输入法-手表定制版-2.8.200.2305261048.apk'
    fm_dir = root / 'out/z1_media_stage/fm/factory_4.4'
    dest = root / 'out/z1_ime_fm_20261226'
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)

    check(sha256_file(base_sys) == BASE_SYSTEM_SHA, 'unexpected base system.img SHA256')

    patched_apk = dest / 'SogouIME_patched.apk'
    out_sys = (dest / 'system.img').resolve()

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        build_patched_sogou(src_apk, patched_apk, tmp)
        shutil.copyfile(base_sys, out_sys)
        out_sys.chmod(0o600)

        def debug(command, write=False):
            res = subprocess.run(
                ['debugfs'] + (['-w'] if write else []) + ['-R', command, str(out_sys)],
                cwd=tmp, capture_output=True, check=True,
            )
            return res.stdout

        fm_apk = fm_dir / 'app/FMRadio.apk'
        has_fm_dex = False
        with zipfile.ZipFile(fm_apk, 'r') as zfm:
            has_fm_dex = 'classes.dex' in zfm.namelist()
        print('FM_APK_HAS_DEX', has_fm_dex)

        dirs = ['/etc/fmr']
        files = {
            '/app/SogouWear/SogouIME.apk': patched_apk.read_bytes(),
            '/etc/fmr/mt6627_fm_cust.cfg': (fm_dir / 'etc_fmr/mt6627_fm_cust.cfg').read_bytes(),
            '/lib/libfmcust.so': (fm_dir / 'lib/libfmcust.so').read_bytes(),
            '/lib/libfmjni.so': (fm_dir / 'lib/libfmjni.so').read_bytes(),
            '/lib/libfmmt6627.so': (fm_dir / 'lib/libfmmt6627.so').read_bytes(),
        }
        if has_fm_dex:
            dirs.extend(['/app/FMRadio', '/app/FMRadio/lib', '/app/FMRadio/lib/arm'])
            files['/app/FMRadio/FMRadio.apk'] = fm_apk.read_bytes()
            files['/app/FMRadio/lib/arm/libfmjni.so'] = (fm_dir / 'lib/libfmjni.so').read_bytes()

        (tmp / 'label').write_bytes(b'u:object_r:system_file:s0\0')

        for d in dirs:
            st = debug(f'stat {d}').decode(errors='ignore')
            if 'Type: directory' not in st:
                debug(f'mkdir {d}', write=True)
            debug(f'set_inode_field {d} mode 040755', write=True)
            debug(f'ea_set -f label {d} security.selinux', write=True)
            st = debug(f'stat {d}').decode(errors='ignore')
            check('Type: directory' in st and 'Mode:  0755' in st and
                  'u:object_r:system_file:s0' in st, f'bad dir stat {d}: {st}')

        for path, data in files.items():
            (tmp / 'payload').write_bytes(data)
            st_old = debug(f'stat {path}').decode(errors='ignore')
            if 'Type: regular' in st_old:
                debug(f'rm {path}', write=True)
            debug(f'write payload {path}', write=True)
            debug(f'set_inode_field {path} mode 0100644', write=True)
            debug(f'ea_set -f label {path} security.selinux', write=True)
            st = debug(f'stat {path}').decode(errors='ignore')
            check('Type: regular' in st and 'Mode:  0644' in st and
                  re.search(r'User:\s+0\s+Group:\s+0', st) and
                  'u:object_r:system_file:s0' in st, f'bad file stat {path}: {st}')
            check(debug(f'cat {path}') == data, f'readback mismatch {path}')

    check(out_sys.stat().st_size == base_sys.stat().st_size, 'system.img size changed')
    subprocess.run(['e2fsck', '-fn', str(out_sys)], check=True)
    sys_sha = sha256_file(out_sys)
    apk_sha = sha256_file(patched_apk)
    (dest / 'SHA256SUMS').write_text(f'{sys_sha}  system.img\n{apk_sha}  SogouIME_patched.apk\n')
    print('SYSTEM_IMG_OK', out_sys, out_sys.stat().st_size, sys_sha)


if __name__ == '__main__':
    main()
