# PCM operation boundary probe

Build with `./build_pcm_step.sh`. Uses the existing NDK r26d compiler targeting
Android API 28, producing `build/pcm-step-arm` and archiving both builds and
sources under the outer workspace's `bridge_backups/products/`.

Run as root through an already captured console. Default invocation performs
only PCM open and close. Each invocation makes one attempt; it does not retry,
change mixer routes/gains, read registers, or recover failed PCM operations.

```
./pcm-step-arm
./pcm-step-arm --stage hw
./pcm-step-arm --stage sw
./pcm-step-arm --stage prepare
./pcm-step-arm --stage write
./pcm-step-arm --stage start
./pcm-step-arm --stage stop
```

Each explicit stage includes all earlier stages. Choose one maximum stage for
a controlled comparison. These examples are alternatives, not a shell loop or
an instruction to continue after reset. Card and device default to 0; override
with `--card N --device N` (0..255).

Fixed format: 48000 Hz, stereo S16_LE, 1024-frame periods, four periods,
16384-byte buffer matching the MT6572 playback SRAM limit. `write` queues one
period of zeros using nonblocking WRITEI_FRAMES. SW_PARAMS start_threshold is
4097 frames, above the whole buffer, preventing a successful write from
implicitly starting DMA. `start` uses the explicit START ioctl; `stop` uses
DROP, not DRAIN. No wait or further refill follows START.

Every exit closes PCM. In particular, the `start` maximum closes immediately
and CLOSE can itself invoke stop/teardown. `stop` isolates explicit DROP before
CLOSE. HW_PARAMS and PREPARE can themselves activate ASoC/DAPM state: a BEFORE
marker followed by reset localizes the operation boundary, not a particular
register or driver. Closing any partially configured stream can also execute
cleanup callbacks.

Markers contain a per-process monotonic-time run ID, sequence, operation,
BEFORE/AFTER/ERROR, return value and errno. They are flushed to stderr and
written to `/dev/kmsg` before advancing. If kmsg is unavailable the tool says
so and retains stderr markers. A WRITE ioctl can succeed while its embedded
transfer result is negative or short; WRITE_RESULT validates exactly 1024
frames and aborts before START otherwise. Any operation failure stops progress
and still marks CLOSE. There is no automatic ioctl retry on EINTR.

Host verification: `python3 tests/test_pcm_step.py` from `z1a9_gpt/`. It compiles
the production source with substituted open/ioctl/close functions, verifies all
seven maximum stages, six failure boundaries, silent sample contents,
16384-byte HW_PARAMS, suppressed auto-start, short-write rejection and invalid
arguments without accessing a device. Neither host tests nor successful ARM
build establish a board reset cause.
