"""Decode Z1 vendor thermal estimates. Never use these as shunt readings."""
import csv
import hashlib
from pathlib import Path
import struct
import sys


def decode(blob):
    if hashlib.sha256(blob).hexdigest() != '3128816c91314be52586f45a592a1f642c8a80baabae3c08d19b451c755b2500':
        raise ValueError("expected the extracted Z1 stock kernel")
    base = 0xc0008000
    for domain, literal, start, count, fmt in (
            ('cpu', 0xc002b9b0, 0xc095f434, 14, '<4I'),
            ('gpu', 0xc002ecb8, 0xc095f620, 6, '<3I')):
        if struct.unpack_from('<I', blob, literal - base)[0] != start:
            raise ValueError('table reference mismatch')
        for index in range(count):
            addr = start + struct.calcsize(fmt) * index
            khz, mv, *cores, estimate = struct.unpack_from(fmt, blob, addr - base)
            yield domain, khz, mv, cores[0] if cores else '', estimate, hex(addr)


if __name__ == '__main__':
    writer = csv.writer(sys.stdout, lineterminator='\n')
    writer.writerow(('domain', 'kHz', 'mV', 'cpu_count', 'vendor_power_estimate', 'address'))
    writer.writerows(decode(Path(sys.argv[1]).read_bytes()))
