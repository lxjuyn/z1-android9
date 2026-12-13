#!/usr/bin/env python3
"""Read CH340 only, storing exact UART bytes and per-read host monotonic times."""
import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import select
import subprocess
import time

PORT = "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0"


def record(port, seconds, base, image):
    with open("/tmp/z1_mainline_capture.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with open(str(base) + ".bin", "xb", buffering=0) as raw, \
                open(str(base) + ".tsv", "x", buffering=1) as times:
            print("# expected_image_sha256", hashlib.sha256(image.read_bytes()).hexdigest(),
                  "start_unix_ns", time.time_ns(), file=times)
            print("# monotonic_ns offset bytes", file=times)
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                try:
                    with open(port, "rb", buffering=0) as uart:
                        subprocess.run(["stty", "921600", "raw", "-echo"], stdin=uart,
                                       check=True)
                        print("# connected", time.monotonic_ns(), port, file=times)
                        while time.monotonic() < end:
                            if not select.select([uart], [], [], 0.2)[0]:
                                continue
                            data = os.read(uart.fileno(), 4096)
                            stamp = time.monotonic_ns()
                            if not data:
                                break
                            offset = raw.tell()
                            raw.write(data)
                            print(stamp, offset, len(data), file=times)
                except (OSError, subprocess.CalledProcessError) as exc:
                    if isinstance(exc, OSError) and exc.errno not in (2, 5, 6, 19):
                        raise
                    print("# disconnected", time.monotonic_ns(), exc, file=times)
                time.sleep(0.2)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("image", type=Path)
    cli.add_argument("base", type=Path)
    cli.add_argument("--seconds", type=int, default=360)
    args = cli.parse_args()
    record(PORT, args.seconds, args.base, args.image)
