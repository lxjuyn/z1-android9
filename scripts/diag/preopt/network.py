"""Fix only the disabled-bandwidth early return in Z1's exact Pie services.jar."""
import hashlib
import io
import struct
import sys
import zipfile
import zlib
from pathlib import Path


def patch(jar, profile):
    if hashlib.sha256(jar).hexdigest() != '0fc3480b3dd18e3c553f1f9c839f16eb12520dacce70d31c8b4675abaa2c1732':
        raise ValueError("Unexpected services.jar")
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(jar)) as src, zipfile.ZipFile(out, 'w') as dst:
        dex = bytearray(src.read('classes.dex'))
        body = bytearray(zlib.decompress(profile[17:]))
        if (profile[:9] != b'pro\x00010\x00\x01' or body[16:28] != b'services.jar'
                or struct.unpack_from('<I', body, 8)[0] != zlib.crc32(dex)):
            raise ValueError("Profile mismatch")
        # initService(CountDownLatch). Keep the latch in v10, use v4 for
        # Slog.w's tag and reuse the success path's countDown + finally.
        # The goto/16 ends immediately before the enabled branch, outside try.
        target, jump = 0x3e2a98, 0x3e2752
        if dex[target:target+6] != bytes.fromhex('6e1092d20a00'):
            raise ValueError("Unexpected epilogue")
        dex[0x3e273b] = 4
        dex[0x3e2746] = 0x34
        dex[0x3e2748:jump] = bytes(10)
        struct.pack_into('<Hh', dex, jump, 0x29, (target-jump)//2)
        dex[12:32] = hashlib.sha1(dex[32:]).digest()
        struct.pack_into('<I', dex, 8, zlib.adler32(dex[12:]))
        struct.pack_into('<I', body, 8, zlib.crc32(dex))
        for entry in src.infolist():
            dst.writestr(entry, dex if entry.filename == 'classes.dex' else src.read(entry))
    packed = zlib.compress(body, 1)
    return out.getvalue(), profile[:9] + struct.pack('<II', len(body), len(packed)) + packed


if __name__ == '__main__':
    root = Path(sys.argv[1]).resolve()
    if root == Path('/'):
        raise ValueError("Use a disposable extracted image")
    jar = root / 'system/framework/services.jar'
    prof = jar.with_suffix('.jar.prof')
    data, profile = patch(jar.read_bytes(), prof.read_bytes())
    jar.write_bytes(data)
    prof.write_bytes(profile)
