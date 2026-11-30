#!/usr/bin/env python3
"""Execute the Android ARM probe, adapter and timeout fixtures under qemu."""
import argparse
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[4]
WORKSPACE = Path(os.environ.get("Z1_WORKSPACE", PROJECT.parent))


def run(command, **kwargs):
    return subprocess.run(list(map(str, command)), check=True, **kwargs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    args = parser.parse_args()
    ndk = Path(os.environ.get("NDK", WORKSPACE / "android-ndk-r26d"))
    cc = ndk / "toolchains/llvm/prebuilt/linux-x86_64/bin/armv7a-linux-androideabi28-clang"
    qemu = shutil.which(os.environ.get("QEMU", "qemu-arm-static"))
    assert qemu and args.image.is_file() and cc.is_file()
    with tempfile.TemporaryDirectory(prefix="z1-gps-probe-test-") as directory:
        root = Path(directory)
        for name in ("system/bin", "system/lib", "vendor/lib/hw"):
            (root / name).mkdir(parents=True)
        paths = ["/bin/linker"] + [f"/lib/{name}" for name in
                 ("libc.so", "libc++.so", "libdl.so", "liblog.so", "libm.so",
                  "libstdc++.so", "libcutils.so", "libhardware.so", "libvndksupport.so", "libxlog.so")]
        for source in paths:
            target = root / ("system" + source)
            result = run(["debugfs", "-R", f"dump {source} {target}", args.image],
                         capture_output=True, text=True)
            assert target.is_file() and target.stat().st_size, result.stdout + result.stderr
        run(["bash", HERE.parent / "build_probe.sh", root])
        common = [cc, "-shared", "-fPIC", "-O2", "-Wall", "-Wextra", "-Werror",
                  "-I" + str(PROJECT / "scripts/hal_stub")]
        run(common + ["-Wl,-soname,gps.z1stock.so", "-o", root / "vendor/lib/hw/gps.z1stock.so",
                      HERE / "mock_probe_stock.c"])
        run(common + ["-fvisibility=hidden", "-Wl,-soname,gps.default.so", "-o",
                      root / "vendor/lib/hw/gps.default.so", HERE.parent / "gps_adapter.c", "-ldl", "-llog"])
        prefix = [qemu, "-L", str(root), str(root / "gps-init-probe")]
        cases = 0

        def check(options, rc=0, present=(), absent=(), env=None):
            nonlocal cases
            begin = time.monotonic()
            result = subprocess.run(prefix + options, env={**os.environ, **(env or {})},
                                    capture_output=True, text=True, timeout=7)
            elapsed = time.monotonic() - begin
            assert result.returncode == rc, (options, result.returncode, result.stderr)
            for value in present:
                assert value in result.stderr, (value, result.stderr)
            for value in absent:
                assert value not in result.stderr, (value, result.stderr)
            child = re.search(r"supervisor=child pid=(\d+)", result.stderr)
            if child:
                assert not Path(f"/proc/{child[1]}").exists(), result.stderr
            cases += 1
            print(f"PASS case={cases} rc={rc} elapsed={elapsed:.3f} options={options} env={env}")
            return result.stderr

        check([], present=["phase=complete stage=load rc=0"], absent=["phase=init"])
        check(["--stage", "init"], present=["callback=create_thread", "callback=request_utc",
              "callback=worker event=exit", "phase=cleanup event=exit"], absent=["phase=start"])
        check(["--stage", "start", "--hold-ms", "0"],
              present=["phase=start event=exit rc=0", "phase=stop event=exit rc=0"])
        for phase, enter in (("interface", "open"), ("init", "init"), ("worker", "init"),
                             ("position_mode", "position_mode"), ("start", "start"),
                             ("stop", "stop"), ("cleanup", "cleanup")):
            log = check(["--stage", "start", "--hold-ms", "0", "--timeout-ms", "500"],
                        rc=124, present=[f"phase={enter} event=enter", "supervisor=timeout", "diagnostic="],
                        absent=[f"phase={enter} event=exit"], env={"Z1_PROBE_HANG": phase})
            if phase == "worker":
                assert log.count("/comm") >= 2, log
        for phase, rc in (("init", 20), ("position_mode", 21), ("start", 22), ("stop", 23)):
            check(["--stage", "start", "--hold-ms", "0"], rc=rc,
                  present=[f"phase={phase} event=exit rc=-7"], env={"Z1_PROBE_FAIL": phase})
        check(["--stage", "init"], rc=128 + signal.SIGKILL, env={"Z1_PROBE_CRASH": "init"})
        check(["--hal", "/does-not-exist.so"], rc=10, present=["phase=dlopen event=error"])
        check(["--stage", "bogus"], rc=2, absent=["supervisor=start"])
        check(["--timeout-ms", "-1"], rc=2, absent=["supervisor=start"])

        # Cancellation must not leave the child (including its blocked workers) alive.
        process = subprocess.Popen(prefix + ["--stage", "init"],
                                   env={**os.environ, "Z1_PROBE_HANG": "worker"},
                                   stderr=subprocess.PIPE, text=True)
        time.sleep(0.3)
        process.terminate()
        _, log = process.communicate(timeout=5)
        assert process.returncode == 128 + signal.SIGTERM, log
        child = re.search(r"supervisor=child pid=(\d+)", log)
        assert child and not Path(f"/proc/{child[1]}").exists(), log
        cases += 1
        print(f"PASS case={cases} external SIGTERM reaped blocked worker")
        # Replace only the temporary fixtures, then load the actual selected
        # system's ELF chain. Never call real legacy init on the host.
        for name in ("gps.default.so", "gps.z1stock.so"):
            target = root / "vendor/lib/hw" / name
            target.unlink()
            result = run(["debugfs", "-R", f"dump /vendor/lib/hw/{name} {target}", args.image],
                         capture_output=True, text=True)
            assert target.is_file() and target.stat().st_size, result.stdout + result.stderr
        check(["--stage", "load"], present=["phase=complete stage=load rc=0"],
              absent=["phase=init"])
        print(f"PASS: {cases} Android ARM isolated probe cases; no hardware exercised")


if __name__ == "__main__":
    # Android 9's 32-bit bionic mutex owner field cannot represent large PIDs.
    # Put both the supervisor and /proc assertions in the same PID namespace.
    if not os.environ.get("Z1_GPS_PROBE_PIDNS"):
        support = subprocess.run(["unshare", "-Urpf", "--mount-proc", "true"],
                                 capture_output=True)
        if support.returncode == 0:
            sys.exit(subprocess.run(["unshare", "-Urpf", "--mount-proc", sys.executable,
                                     "-B", __file__, *sys.argv[1:]],
                                    env={**os.environ, "Z1_GPS_PROBE_PIDNS": "1"}).returncode)
    main()
