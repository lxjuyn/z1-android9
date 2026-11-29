#!/usr/bin/env python3
"""Guard empty unlink and absent vendor in the exact R7 Pie Bluetooth HIDL ELF.

These guards cover before-init and sequential repeated close. They do not
serialize a concurrent Initialize/Shutdown; that requires full HAL validation.
"""
import argparse
import hashlib
import json
from pathlib import Path

BASE_SHA256 = 'fc701a7209388765c382104e9d85e08bdc92a9af8dfcea8140266c51e4d7e14d'
SITES = [(0x4a32, bytes.fromhex('78b1'), bytes.fromhex('18b1')),
         (0x5e58, bytes.fromhex('70b1'), bytes.fromhex('68b1'))]


def build(source, output):
    data = bytearray(source.read_bytes())
    if hashlib.sha256(data).hexdigest() != BASE_SHA256:
        raise ValueError('unexpected HIDL base SHA256')
    for offset, before, after in SITES:
        if data[offset:offset+2] != before:
            raise ValueError('unexpected instruction at '+hex(offset))
        data[offset:offset+2] = after
    with output.open('xb') as dest:
        dest.write(data)
    meta = dict(base_sha256=BASE_SHA256, result_sha256=hashlib.sha256(data).hexdigest(),
        status='HOST_CANDIDATE_NOT_DEVICE_TESTED', changes=[dict(offset=hex(o),
            before=b.hex(), after=a.hex()) for o,b,a in SITES])
    output.with_suffix(output.suffix+'.json').write_text(json.dumps(meta,indent=2)+'\n')
    return meta


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('source',type=Path);ap.add_argument('output',type=Path)
    args=ap.parse_args()
    print(json.dumps(build(args.source,args.output),indent=2))
