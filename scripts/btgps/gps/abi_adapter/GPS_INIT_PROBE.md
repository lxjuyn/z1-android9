# GPS initialization probe (2026-12-01)

The R7 GNSS service remains gated. Android 9's `IGnss::setCallback` calls
the legacy `GpsInterface::init` synchronously. The saved watchdog trace does
not identify whether the original hang was in Binder callbacks, `mnld`, or
driver I/O. Do not enable the GNSS service or VINTF entry to run this probe.

`gps-init-probe` loads the existing adapter in a child process with local
callbacks. Its supervisor imposes a total deadline on loading, initialization,
start, stop, cleanup and close. Each boundary has monotonic timestamps and an
entry/exit marker. On timeout it collects up to 64 threads' comm/wchan/syscall/
kernel stack, then kills its own process group. Diagnostic reads have a separate
300 ms budget, followed by at most 100 ms to reap a killed diagnostic helper.
Probe child reaping has a 500 ms budget; uninterruptible kernel I/O is
reported explicitly rather than claimed to be stopped. SIGINT/SIGTERM also
terminate the child. Exiting or hanging the probe cannot release a borrowed
callback table while leaving its vendor worker executing in system_server.

Default mode is `load`: it does **not** invoke legacy init or explicitly start
`mnld`. It still calls vendor open/get_interface/close, which may have side
effects; this is not guaranteed to be a purely read-only operation.
`init` adds legacy initialization and cleanup. `start` additionally requests
standalone periodic mode, starts, waits briefly, stops, and cleans up. A failed
init exits the child without assuming that cleanup is valid. Library code is
never unloaded while opaque vendor workers might still be running.

Build and offline tests, from the project repository:

```sh
bash scripts/btgps/gps/abi_adapter/build_probe.sh /tmp/z1-gps-probe
python3 -B scripts/btgps/gps/abi_adapter/test/test_probe_qemu.py /absolute/system.img
```

The test uses the selected image's Android linker and libraries, runs the real
ARM adapter against a factory-layout fixture with actual pthread callbacks,
and injects hangs at seven boundaries, returned errors, process death, and
external cancellation. It finally loads the selected image's actual adapter
and stock HAL **without invoking real init**. The test enters a PID namespace
when available because 32-bit Android 9 bionic cannot use PIDs above 65535.

## Small-file deployment when power and console are available

Only the ~16 KiB probe needs uploading. There is no system image update, bind
mount or GNSS registration. Vendor entry points may still have side effects.
Use the existing single UART capture and its `Z1LOG`/`Z1DEV` environment.

```sh
scripts/z1deploy/z1push.sh --mode 0755 /absolute/gps-init-probe gps-init-probe
scripts/z1deploy/z1push.sh --rootcmd '/data/local/tmp/z1stage/gps-init-probe --stage load --timeout-ms 10000 > /data/local/tmp/z1stage/gps-load.log 2>&1; r=$?; cat /data/local/tmp/z1stage/gps-load.log; exit "$r"'
```

After reviewing `load`, keep the framework GNSS service gated, confirm no
other GPS client is active, and check the existing `/dev/stpgps` and `mnld`
transport contract. If transport is missing, diagnose it first; this probe
does not install modules, change DAC/SELinux, or create sockets. The actual
factory init may itself request `ctl.start mnld`. Init-owned `mnld` is not a
child of the probe and is not killed by the supervisor.

The two explicit runtime stages are:

```sh
/data/local/tmp/z1stage/gps-init-probe --stage init --timeout-ms 10000 > /data/local/tmp/z1stage/gps-init.log 2>&1
/data/local/tmp/z1stage/gps-init-probe --stage start --hold-ms 1000 --timeout-ms 15000 > /data/local/tmp/z1stage/gps-start.log 2>&1
```

Run these separately, reviewing the first result before advancing. Exit 124
means timeout; 10–13 mean load/interface failure; 20–24 mean init/mode/start/
stop/close failure; signal termination returns 128 + signal where the Android
runtime preserves the signal. Other child exit codes are passed through.
Return 0 means only that the requested calls returned, never that GPS fixed.

## Interpretation limits

- This probes the legacy HAL path outside Binder. A successful init narrows
  the fault search but does not clear the HIDL callback/watchdog problem.
- UTC and wakelock callbacks are logged only: no NTP/time injection or actual
  wake lock is provided. Run short probes while the device is awake. A hang
  after a UTC request must be interpreted with this difference in mind.
- Callback counts and boundaries are logged without location coordinates or
  raw NMEA. No locations are synthesized. These tests do not prove a satellite
  fix, antenna quality, `/dev/stpgps` traffic, or GNSS framework acceptance.
- `/proc` stack/syscall access can be denied; errno is recorded. QEMU task
  evidence describes emulated test workers, not actual board vendor stacks.
- Existing `mnld` state and hardware changes performed by the HAL are not
  rolled back by killing this child. WMT/GPS hardware resources may remain
  active, and vendor children that leave the process group cannot be reclaimed
  by this supervisor. Restore the prior daemon and hardware state after a
  board experiment. Never run concurrently with framework GNSS clients.

Source: [AOSP Android 9 Gnss.cpp](https://android.googlesource.com/platform/hardware/interfaces/+/android-9.0.0_r61/gnss/1.0/default/Gnss.cpp#424).
