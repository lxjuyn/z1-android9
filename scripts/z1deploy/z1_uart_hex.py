#!/usr/bin/env python3
"""Write lowercase-only hex frames to the Z1 console; read an existing capture.

No serial reads, stty changes or automatic command retries are performed.
Only read-only root-result queries may be repeated after transport noise.
The wire excludes uppercase letters AND 'w', including all encoded paths.
Examples:
  Z1LOG=<capture> python3 z1_uart_hex.py --cmd 'id'
  Z1LOG=<capture> python3 z1_uart_hex.py --rootcmd - < repair.sh
  Z1LOG=<capture> python3 z1_uart_hex.py payload.bin remote-name
Only --dry-run is safe without an already running append-only capture reader.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time


DEFAULT_STAGE = "/data/local/tmp/z1stage"
MAX_RESULT_BYTES = 4 * 1024 * 1024


class TransportError(RuntimeError):
    pass


class FrameError(TransportError):
    """A damaged or missing frame; repeating a read-only query may recover."""


class WireNoise(TransportError):
    """A rejected sample, never a reason to repeat a dispatched command."""

    def __init__(self, message, *, checksum=None):
        super().__init__(message)
        self.checksum = checksum


def hex_string(value: bytes) -> str:
    return "".join(f"\\x{x:02x}" for x in value)


def assign(name: str, value: str) -> str:
    return f"{name}=$(printf '{hex_string(os.fsencode(value))}')"


def token() -> str:
    return "z1h" + secrets.token_hex(12)


def parse_frame(data: bytes, tag: str):
    """Accept only complete standalone lines, never echoed source substrings."""
    lines = data.split(b"\n")[:-1]
    lines = [line.rstrip(b"\r") for line in lines]
    begin, end = (f"{tag}_{suffix}".encode() for suffix in ("begin", "end"))
    if begin not in lines:
        return None
    first = lines.index(begin)
    if end not in lines[first + 1:]:
        return None
    last = lines.index(end, first + 1)
    if begin in lines[first + 1:last]:
        raise FrameError("duplicate begin marker")
    pattern = re.compile(re.escape(tag.encode()) + rb"_rc=([0-9]{1,3})")
    records = [(i, pattern.fullmatch(line)) for i, line in enumerate(lines[first + 1:last])]
    rc = [(i, m) for i, m in records if m]
    if len(rc) != 1:
        raise FrameError("missing or ambiguous frame status")
    index, match = rc[0]
    # The status must be the last nonempty line before the closing marker.
    body = lines[first + 1:last]
    if any(body[index + 1:]):
        raise FrameError("data after frame status")
    code = int(match.group(1))
    if code > 255:
        raise FrameError("invalid frame status")
    return b"\n".join(body[:index]), code


class Writer:
    def __init__(self, device, capture, *, stage=DEFAULT_STAGE, timeout=30,
                 chunk_bytes=64, send_bytes=16, send_delay=.004, eol="lf"):
        self.device, self.capture = str(device), Path(capture)
        self.stage, self.timeout = stage, timeout
        self.chunk_bytes, self.send_bytes, self.send_delay = chunk_bytes, send_bytes, send_delay
        self.eol = b"\n" if eol == "lf" else b"\r"
        self.fd = self.lock_fd = None
        self.capture_identity = None
        self.capture_size = None

    def __enter__(self):
        cs = self.capture.stat()
        if not stat.S_ISREG(cs.st_mode):
            raise TransportError("capture must be an existing regular append-only file")
        self.capture_identity = (cs.st_dev, cs.st_ino)
        self.capture_size = cs.st_size
        if not stat.S_ISCHR(os.stat(self.device).st_mode):
            raise TransportError("device must be a character device")
        digest = hashlib.sha256(os.fsencode(os.path.realpath(self.device))).hexdigest()[:24]
        lock = f"/tmp/z1_uart_hex_{digest}.lock"
        self.lock_fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.fd = os.open(self.device, os.O_WRONLY | os.O_NOCTTY)
        except BaseException:
            os.close(self.lock_fd)
            self.lock_fd = None
            raise
        return self

    def __exit__(self, *_):
        if self.fd is not None:
            os.close(self.fd)
        if self.lock_fd is not None:
            os.close(self.lock_fd)

    def _capture_stat(self):
        cs = self.capture.stat()
        if (cs.st_dev, cs.st_ino) != self.capture_identity:
            raise TransportError("capture replaced; refusing stale receipts")
        if cs.st_size < self.capture_size:
            raise TransportError("capture truncated; refusing stale receipts")
        self.capture_size = cs.st_size
        return cs

    def send(self, line: str):
        wire = line.encode("ascii")
        if re.search(rb"[A-Zw]", wire) or b"\n" in wire or b"\r" in wire:
            raise TransportError("internal error: wire contains forbidden characters")
        if len(wire) > 3000:
            raise TransportError("wire line too long for console")
        wire += self.eol
        for offset in range(0, len(wire), self.send_bytes):
            part = memoryview(wire[offset:offset + self.send_bytes])
            while part:
                count = os.write(self.fd, part)
                if not count:
                    raise TransportError("short serial write")
                part = part[count:]
            if self.send_delay:
                time.sleep(self.send_delay)

    def frame(self, command: str, *, timeout=None, max_output=MAX_RESULT_BYTES,
              deadline=None):
        tag = token()
        offset = self._capture_stat().st_size
        line = (f"t={tag}; printf '\\n%s_begin\\n' \"$t\"; " + command +
                "; r=$?; printf '\\n%s_rc=%s\\n%s_end\\n' \"$t\" \"$r\" \"$t\"")
        if deadline is not None and time.monotonic() >= deadline:
            raise FrameError("query deadline expired; not replaying")
        self.send(line)
        if deadline is None:
            deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        while True:
            if self._capture_stat().st_size < offset:
                raise TransportError("capture truncated; refusing stale receipts")
            with self.capture.open("rb") as stream:
                cs = os.fstat(stream.fileno())
                if (cs.st_dev, cs.st_ino) != self.capture_identity:
                    raise TransportError("capture replaced; refusing stale receipts")
                stream.seek(offset)
                data = stream.read(max_output + 1)
            if len(data) > max_output:
                raise FrameError("frame output exceeded its bounded limit")
            parsed = parse_frame(data, tag)
            if parsed is not None:
                return parsed
            if time.monotonic() >= deadline:
                raise FrameError(f"no complete receipt for {tag}; state unknown, not replaying")
            time.sleep(min(.03, max(0, deadline - time.monotonic())))

    def checked(self, command: str):
        data, code = self.frame(command)
        if code:
            raise TransportError(f"remote transport step exited {code}: " + data.decode(errors="replace"))
        return data

    @staticmethod
    def digest(data):
        values = re.findall(rb"^([0-9a-f]{64})[ \t]+[^\n]+$", data, re.M)
        if len(values) != 1:
            raise TransportError("missing or ambiguous checksum readback")
        return values[0].decode()

    def upload(self, payload: bytes) -> str:
        """Stage immutable bytes; a corrupted or unacknowledged upload never dispatches."""
        path = self.stage + "/" + token() + ".tmp"
        self.checked(assign("q", self.stage) + "; " + assign("p", path) +
                     '; mkdir -p "$q" && : > "$p"')
        cumulative = hashlib.sha256()
        for offset in range(0, len(payload), self.chunk_bytes):
            chunk = payload[offset:offset + self.chunk_bytes]
            cumulative.update(chunk)
            result = self.checked(f"printf '{hex_string(chunk)}' >> \"$p\" && sha256sum \"$p\"")
            if self.digest(result) != cumulative.hexdigest():
                raise TransportError(f"checksum mismatch after byte {offset + len(chunk)}; not dispatched")
        result = self.checked('sha256sum "$p"')
        if self.digest(result) != hashlib.sha256(payload).hexdigest():
            raise TransportError("final checksum mismatch; not dispatched")
        return path

    def command(self, payload: bytes):
        self.upload(payload)
        # sh isolates marker variables from arbitrary operator script variables.
        # Deliberately no replay or cleanup execution on a missing receipt.
        return self.frame('sh "$p"')

    def push(self, payload: bytes, destination: str, mode: str):
        self.upload(payload)
        self.checked(assign("d", destination) + f'; chmod {mode} "$p" && mv -f "$p" "$d"')
        result = self.checked('sha256sum "$d"')
        if self.digest(result) != hashlib.sha256(payload).hexdigest():
            raise TransportError("installed file checksum mismatch; state unknown")
        return result

    @staticmethod
    def unhex(data: bytes, limit: int) -> bytes:
        # Reject corrupted wire bytes before decoding, including non-ASCII and
        # marker text. od's spaces and newlines are the only permitted padding.
        if not re.fullmatch(rb"[0-9a-f \t\r\n]*", data):
            raise WireNoise("invalid hex root result; not replaying")
        compact = re.sub(rb"[ \t\r\n]", b"", data)
        if len(compact) > 2 * limit:
            raise TransportError("oversized hex root result; not replaying")
        if len(compact) % 2:
            raise WireNoise("invalid hex root result; not replaying")
        return bytes.fromhex(compact.decode("ascii"))

    @staticmethod
    def root_trailer(data: bytes):
        if not data.endswith(b"\n"):
            return None
        trailer = data[:-1].rsplit(b"\n", 1)[-1]
        match = re.fullmatch(rb"###RC=([0-9]{1,3}) ###DONE", trailer)
        if match is None:
            return None
        status = int(match.group(1))
        if status > 255:
            raise TransportError("invalid root status")
        return trailer, status

    def _root_readback_once(self, receipt: bytes, trailer: bytes, deadline: float,
                            expected_checksum=None):
        # Reopen one pinned inode for each pass, so a concurrent rename cannot
        # mix two published files. Cap even a concurrently growing file, and
        # hash before and after the transfer to detect truncation or mutation.
        command = (assign("l", "-L") + '; (s=$(stat "$l" -c %s /proc/self/fd/3) && '
                   f'if test "$s" -le {MAX_RESULT_BYTES}; then '
                   'sha256sum < /proc/self/fd/3 && '
                   f'head -c {MAX_RESULT_BYTES + 1} /proc/self/fd/3 | '
                   'od -v "$a" -tx1 | tr -d \' \\n\'; '
                   'printf \'\\n\'; sha256sum < /proc/self/fd/3; '
                   'else printf \'oversize\\n\'; exit 1; fi) 3< "$o"')
        # Hex doubles the bounded result; the extra allowance covers receipts,
        # checksums and the echoed command, rather than relaxing the raw limit.
        data, code = self.frame(command, max_output=2 * MAX_RESULT_BYTES + 8192,
                                deadline=deadline)
        if code:
            raise TransportError("root result readback failed; dispatched once, not replaying")
        records = data.splitlines()
        checksum = re.compile(rb"([0-9a-f]{64})  -")
        hashes = [match.group(1) for line in records
                  if (match := checksum.fullmatch(line)) is not None]
        # A detected remote mutation is fatal even if the same sample also has
        # interleaved noise. Never hide it by retrying a malformed envelope.
        if len(hashes) == 2 and hashes[0] != hashes[1]:
            raise TransportError("root result changed during readback; not replaying")
        observed = hashes[0] if len(hashes) == 2 else None
        if observed is not None and expected_checksum not in (None, observed):
            raise TransportError("root result changed between readbacks; not replaying")
        if len(records) != 3:
            raise WireNoise("missing or ambiguous root readback; not replaying", checksum=observed)
        before, after = checksum.fullmatch(records[0]), checksum.fullmatch(records[2])
        if before is None or after is None:
            raise WireNoise("missing or ambiguous root checksum; not replaying")
        try:
            result = self.unhex(records[1], MAX_RESULT_BYTES)
        except WireNoise as error:
            error.checksum = before.group(1)
            raise
        if hashlib.sha256(result).hexdigest().encode() != before.group(1):
            raise WireNoise("root result checksum mismatch; not replaying", checksum=before.group(1))
        final = self.root_trailer(result)
        if (not result.startswith(receipt + b"\n") or final is None or
                final[0] != trailer):
            raise TransportError("root result receipt or trailer changed; not replaying")
        return result, final[1]

    def root_readback(self, receipt: bytes, trailer: bytes, deadline: float):
        # This repeats only immutable result reads, each with a fresh nonce.
        # Upload and ln dispatch are deliberately outside the retry boundary.
        expected_checksum = None
        for attempt in range(3):
            try:
                return self._root_readback_once(receipt, trailer, deadline, expected_checksum)
            except (FrameError, WireNoise) as error:
                if isinstance(error, WireNoise) and error.checksum is not None:
                    expected_checksum = error.checksum
                if attempt == 2 or time.monotonic() >= deadline:
                    raise TransportError("root readback noise exhausted its read-only "
                                         "attempts/deadline; dispatched once, not replaying") from error

    def root_command(self, payload: bytes):
        receipt = token() + "_receipt"
        script = f"printf '%s\\n' '{receipt}'\n".encode() + payload
        if not script.endswith(b"\n"):
            script += b"\n"
        self.upload(script)
        # ln is atomic and refuses an already queued cmd.sh. It cannot replace
        # another request, unlike mv -f. Rootd claims the stable inode once.
        self.checked(assign("c", self.stage + "/cmd.sh") + "; " +
                     assign("d", self.stage + "/cmd.run") +
                     '; test ! -e "$d" && test ! -e "$c" && ln "$p" "$c"')
        self.checked(assign("o", self.stage + "/out.txt") + "; " + assign("a", "-An"))
        expected = receipt.encode() + b"\n"
        # Read only a fixed prefix and suffix. Stale output, a huge first/last
        # line and an unfinished current result never traverse the UART.
        probe = (f'if test -f "$o" && test "$(head -c {len(expected)} "$o" | '
                 'od -v "$a" -tx1 | tr -d \' \\n\')" = '
                 f"'{expected.hex()}'; then tail -c 64 \"$o\" | od -v \"$a\" -tx1; "
                 "else printf 'pending\\n'; fi")
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                # A missing probe receipt must not consume a long root wait.
                # The absolute operation deadline never resets on a retry.
                result, code = self.frame(probe, max_output=4096,
                                          deadline=min(deadline, time.monotonic() + 2))
                if code == 0 and result.strip() != b"pending":
                    suffix = self.unhex(result, 4096)
                    if len(suffix) > 64:
                        raise WireNoise("oversized root probe sample")
                    completed = self.root_trailer(suffix)
                    if completed is not None:
                        break
            except (FrameError, WireNoise):
                # Do not filter arbitrary stdout into an apparently valid
                # sample. Reject all of it and issue a new read-only query.
                pass
            if time.monotonic() >= deadline:
                raise TransportError("root result missing for this receipt; dispatched once, not replaying")
            time.sleep(min(.2, max(0, deadline - time.monotonic())))
        return self.root_readback(receipt.encode(), completed[0], deadline)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--cmd")
    action.add_argument("--rootcmd")
    parser.add_argument("file", nargs="?", type=Path)
    parser.add_argument("destination", nargs="?")
    parser.add_argument("--device", default=os.environ.get("Z1DEV", "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0"))
    parser.add_argument("--log", default=os.environ.get("Z1LOG"))
    parser.add_argument("--stage", default=DEFAULT_STAGE)
    parser.add_argument("--wait", type=float, default=30)
    parser.add_argument("--chunk-bytes", type=int, default=64)
    parser.add_argument("--send-bytes", type=int, default=16)
    parser.add_argument("--send-delay", type=float, default=.004)
    parser.add_argument("--eol", choices=("lf", "cr"), default="lf")
    parser.add_argument("--mode", default="0644")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    command = args.cmd if args.cmd is not None else args.rootcmd
    if command is not None:
        if args.file or args.destination:
            parser.error("commands do not accept file arguments")
        payload = sys.stdin.buffer.read() if command == "-" else command.encode() + b"\n"
        destination = None
    else:
        if args.file is None:
            parser.error("provide --cmd, --rootcmd, or a local file")
        payload = args.file.read_bytes()
        destination = args.destination or args.file.name
        if not destination.startswith("/"):
            if destination in (".", "..") or "/" in destination:
                parser.error("relative destination must be a single filename")
            destination = args.stage.rstrip("/") + "/" + destination
        if destination in (args.stage + "/cmd.sh", args.stage + "/cmd.run"):
            parser.error("use --rootcmd instead of directly publishing daemon commands")
    if not re.fullmatch("0?[0-7]{3}", args.mode):
        parser.error("mode must contain only permission bits, e.g. 0644 or 0755")
    if not args.stage.startswith("/") or not 1 <= args.chunk_bytes <= 256 or not 1 <= args.send_bytes <= 256:
        parser.error("absolute stage and chunk/send sizes 1..256 required")
    if args.wait <= 0 or args.send_delay < 0:
        parser.error("positive wait and nonnegative send-delay required")
    if args.dry_run:
        print(f"bytes={len(payload)} sha256={hashlib.sha256(payload).hexdigest()} destination={destination!r}; device unopened")
        return 0
    if not args.log:
        parser.error("--log or Z1LOG must identify an active append-only capture")
    try:
        with Writer(args.device, args.log, stage=args.stage.rstrip("/"), timeout=args.wait,
                    chunk_bytes=args.chunk_bytes, send_bytes=args.send_bytes,
                    send_delay=args.send_delay, eol=args.eol) as writer:
            if args.rootcmd is not None:
                result, status = writer.root_command(payload)
            elif args.cmd is not None:
                result, status = writer.command(payload)
            else:
                result, status = writer.push(payload, destination, args.mode), 0
        sys.stdout.buffer.write(result + b"\n")
        return status
    except (TransportError, OSError) as error:
        print(f"z1_uart_hex: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
